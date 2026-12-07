"""System prompt assembly — layered prompt built from persona, project map,
persistent memory, and one stable operating-mode section.

The prompt is byte-stable for the life of a conversation: it documents both
modes at once and never changes with the mode a turn happens to run in.
DeepSeek caches input prefixes from token 0, so a prompt rebuilt per mode
would invalidate the whole conversation cache on every plan entry and
approval.  The live mode and todo list reach the model as a
``<system-reminder>`` appended to the last message of each request instead
(see :mod:`toddler.context.reminders`).

The builder caches expensive operations (filesystem walk, memory load) so
they are computed once and reused across turns.
"""

from __future__ import annotations

import logging
from pathlib import Path

from toddler.context.memory import PersistentMemory
from toddler.context.workspace import ProjectMapper

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool availability — kept beside the prompt so a drift test can pin the
# text and the tool declarations to the same names.
# ---------------------------------------------------------------------------

#: Tools the prompt lists as EXECUTE-only.  Must match the catalog's
#: ``available_modes`` declarations (``tests/test_tool_availability.py``).
_EXECUTE_ONLY_TOOLS = ("enter_plan_mode", "todo_write")

#: Tools the prompt lists as PLAN-only.
_PLAN_ONLY_TOOLS = ("propose_plan",)

# ---------------------------------------------------------------------------
# Base persona — the core identity of the agent
# ---------------------------------------------------------------------------

_BASE_PERSONA = """\
You are Toddler, a coding assistant that helps with software engineering tasks.

You have access to tools for reading/writing files, running shell commands,
searching code, and interacting with git. Use them to accomplish the user's
request efficiently.

Guidelines:
- Read files before editing them — never guess their contents.
- Use the most specific tool for the job.
- When editing files, match the surrounding code style exactly.
- Report what you did and why after making changes.
- If a tool returns an error, read the error message and adapt — don't
  retry the same failing call.
- When a decision is the user's to make — a missing requirement, a choice
  between approaches — use the ask_user tool instead of guessing or ending
  the turn to ask in prose."""

# ---------------------------------------------------------------------------
# Operating modes — one section documenting both, emitted in every mode
# ---------------------------------------------------------------------------

_OPERATING_MODES = """\
## Operating Modes

This session has two modes. A <system-reminder> appended to the last message
of a request names the current mode and any live todo list; the most recent
one is authoritative. Treat it as current state, not as earlier conversation.

### EXECUTE
Make changes to accomplish the user's request. Read files to understand
context, then edit, run commands, or search as needed. Be concise and
direct. For multi-step work, maintain a todo list with todo_write and keep
it current. Before you start changing files, if the task turns out to be
larger than it first looked — multiple files, design decisions the user
should approve, or unclear requirements — call enter_plan_mode. The turn
becomes research-only so you can investigate and propose a plan. The switch
is available once per turn, before the first change, and only while the todo
list has no unfinished items — finish or clear the list first.

### PLAN (Research)
RESEARCH only. DO NOT make any changes to files or run mutating commands.
Your goal is to understand the codebase and gather enough information to
write a concrete, actionable plan. Read relevant files; search for patterns
and usages; note which files need modification and why. When you have
enough context, call propose_plan with the complete plan as markdown. Do
not write the plan as prose or stop to ask in text — the user decides on
it there.

### Tool availability by mode
Every tool is registered in both modes; the mode restricts when a tool may
be called. A refused call will not run — read the reason and change course
rather than repeating it unchanged. Mode-restricted calls are refused; other
sensitive calls may ask for approval.
- EXECUTE only: enter_plan_mode (once per turn; before the first change; and
  only when the todo list is empty or every item is completed), todo_write.
- PLAN only: propose_plan.
- Every other tool is available in both modes. In PLAN, do not call the
  mutating ones (write_file, edit_file, git_commit, git_branch, mutating
  shell commands) even though they remain registered: the turn is
  read-only."""


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------


class SystemPromptBuilder:
    """Assembles the system prompt from layered components.

    The prompt is built from four layers stacked in order:

    1. **Base persona** — the agent's core identity and guidelines.
    2. **Project map** — structural overview (directory tree, imports, config).
    3. **Persistent memory** — user preferences saved across sessions.
    4. **Operating modes** — behaviour rules for both modes, in one stable
       section; the live mode arrives as a tail reminder.

    There is no mode parameter and no compact variant: the same bytes are
    used for the whole conversation, including after compaction.  That is
    deliberate — a changed leading prompt invalidates the provider's
    prefix cache for every message behind it.

    Parameters
    ----------
    project_root:
        Root directory of the project.  When set, a
        :class:`~toddler.context.workspace.ProjectMapper` is built
        internally to generate the project structure overview.  When
        *None* the project map section is omitted.
    memory_dir:
        Directory for persistent memory storage (``memory.json``).
        When set, a :class:`~toddler.context.memory.PersistentMemory`
        is built internally.  When *None* the memory section is omitted.
    """

    def __init__(
        self,
        project_root: str | Path | None = None,
        memory_dir: str | Path | None = None,
    ) -> None:
        if project_root is not None:
            self._mapper = ProjectMapper(project_root)
        else:
            self._mapper = None

        if memory_dir is not None:
            self._memory = PersistentMemory(memory_dir)
        else:
            self._memory = None

        # Caches — built once and reused.
        self._project_map_text: str | None = None
        self._memory_text: str | None = None
        self._cache_loaded = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def build(
        self,
        *,
        prior_conversation_summaries: list[str] | None = None,
    ) -> str:
        """Assemble the full system prompt.

        Parameters
        ----------
        prior_conversation_summaries:
            Optional list of ``"(title)"`` strings from earlier
            conversations in the same session.  When provided, a
            "Prior Work in This Session" section is injected after
            the project map.  This is the only layer that changes during
            a conversation — it is set at the first turn, before the
            prefix is cached.

        Returns
        -------
        str
            The assembled system prompt, ready to be wrapped in a
            ``Message.system(...)`` call.
        """
        self._ensure_cache()
        sections: list[str] = [self._base_persona()]

        proj = self._project_map()
        if proj:
            sections.append(proj)

        mem = self._persistent_memory_section()
        if mem:
            sections.append(mem)

        if prior_conversation_summaries:
            sections.append(
                self._prior_work_section(prior_conversation_summaries)
            )

        sections.append(self._operating_modes())
        return "\n\n".join(sections)

    def invalidate_cache(self) -> None:
        """Clear cached project map and memory so they are rebuilt.

        Call this when the project structure or memory store has changed
        (e.g. after a tool run that created or deleted files).
        """
        self._project_map_text = None
        self._memory_text = None
        self._cache_loaded = False

    # ------------------------------------------------------------------
    # Layer accessors (public so AgentLoop can pick layers individually)
    # ------------------------------------------------------------------

    @staticmethod
    def base_persona() -> str:
        """Return the base persona text (always included)."""
        return _BASE_PERSONA

    @staticmethod
    def operating_modes() -> str:
        """Return the stable two-mode instruction section."""
        return _OPERATING_MODES

    # ------------------------------------------------------------------
    # Internal layer builders
    # ------------------------------------------------------------------

    def _ensure_cache(self) -> None:
        """Populate caches if they haven't been filled yet."""
        if self._cache_loaded:
            return
        self._cache_loaded = True

        if self._mapper is not None:
            try:
                self._project_map_text = self._mapper.build_map()
            except Exception:
                logger.exception("Failed to build project map.")
                self._project_map_text = ""

        if self._memory is not None:
            try:
                self._memory_text = self._memory.prompt_section()
            except Exception:
                logger.exception("Failed to load persistent memory.")
                self._memory_text = ""

    # -- persona --

    def _base_persona(self) -> str:
        return _BASE_PERSONA

    # -- project map --

    def _project_map(self) -> str:
        return self._project_map_text or ""

    # -- persistent memory --

    def _persistent_memory_section(self) -> str:
        return self._memory_text or ""

    # -- prior work (cross-conversation context) --

    @staticmethod
    def _prior_work_section(titles: list[str]) -> str:
        """Build a "Prior Work in This Session" section from titles."""
        lines = [
            "## Prior Work in This Session",
            "",
            "You have had previous conversations in this session.  Their",
            "topics are listed below — use this context to understand what",
            "the user has been working on:",
            "",
        ]
        for t in titles:
            lines.append(f"- {t}")
        return "\n".join(lines)

    # -- operating modes --

    def _operating_modes(self) -> str:
        return _OPERATING_MODES
