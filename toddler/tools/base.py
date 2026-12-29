"""Base tool abstractions — the tool ABC and its call/result types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from toddler.tools.policy import (
    ActionType,
    Permission,
    RiskLevel,
    display_path,
    expand_path,
)
from toddler.tools.prompts import (
    ALLOW_CALL_TITLE,
    DEFAULT_SINGLE_CHOICES,
    ContentFormat,
    PromptChoices,
    ToolCallPrompt,
)

# ---------------------------------------------------------------------------
# Operating modes a tool can declare itself available in
# ---------------------------------------------------------------------------


class AgentMode(StrEnum):
    """The operating mode a tool call runs in.

    ``EXECUTE`` is the ordinary execution mode; ``PLAN`` is the
    research-only planning phase that ends in a ``propose_plan``
    decision.
    """

    EXECUTE = "execute"
    PLAN = "plan"


#: Every mode — what a tool available throughout declares.
ALL_MODES = frozenset(AgentMode)

# ---------------------------------------------------------------------------
# Call description — a parameter tool schemas carry unless the tool opts out
# ---------------------------------------------------------------------------

#: Key of the call-description parameter — injected by
#: :meth:`BaseTool.to_api_schema` into every schema but those of a tool
#: that declares ``require_description_parameter = False``.
CALL_DESCRIPTION_PARAM = "description"

#: Schema for that parameter — injected into the schema of every tool
#: that carries one, so one wording governs them all.
#: Copied per call: the dict is shared, and one downstream mutation would
#: corrupt the wording for every tool at once.
CALL_DESCRIPTION_PROPERTY = {
    "type": "string",
    "description": (
        "One line stating what this specific call does, in terms of the "
        "values you chose — e.g. \"replace the hardcoded session timeout "
        "in auth.py\". Not a restatement of the parameters."
    ),
}

#: Appended to the description of every tool that carries the parameter, at
#: schema time, so the model is told how to fill it wherever it reads such a
#: tool's schema.
CALL_DESCRIPTION_USAGE = (
    f"Always set '{CALL_DESCRIPTION_PARAM}' to a concise, precise line "
    "describing what this particular call does."
)


def _reject_declared_call_description(parameters: dict) -> None:
    """Raise when a tool declares the call-description property itself.

    Forbidden to every tool, opted out or not: the executor strips the
    key before ``execute`` and the panels hide it from the arguments, so
    a declaration that collides would silently lose its value.
    """
    if CALL_DESCRIPTION_PARAM in parameters.get("properties", {}):
        raise ValueError(
            f"A tool may not declare its own '{CALL_DESCRIPTION_PARAM}' "
            f"property — the base class owns that key."
        )


def _with_call_description(parameters: dict) -> dict:
    """Return *parameters* plus the required call-description property.

    Every level is rebuilt — a tool's ``parameters`` is a class attribute
    shared by all instances, so an in-place edit would mutate it for good
    (and grow ``required`` by one entry per call).  The property is placed
    first so the model emits it first, which is the order the panels render
    the arguments in.
    """
    _reject_declared_call_description(parameters)
    return {
        **parameters,
        "properties": {
            CALL_DESCRIPTION_PARAM: dict(CALL_DESCRIPTION_PROPERTY),
            **parameters.get("properties", {}),
        },
        # Not every tool declares a ``required`` list of its own —
        # synthesized here so the param is required on those too.
        "required": [CALL_DESCRIPTION_PARAM, *parameters.get("required", [])],
    }


def _without_call_description(parameters: dict) -> dict:
    """Return *parameters* as they ship for a tool that carries no
    call-description param.

    Nothing is merged, but the copy is still owed: ``parameters`` is a
    class attribute shared by every instance, and the provider holds on
    to the schema it is handed.  The same levels are rebuilt as
    :func:`_with_call_description` rebuilds, so both paths hand out
    schemas of the same shape.
    """
    _reject_declared_call_description(parameters)
    return {
        **parameters,
        "properties": dict(parameters.get("properties", {})),
        "required": list(parameters.get("required", [])),
    }


def execution_params(params: dict) -> dict:
    """Return a copy of *params* without the call-description param.

    A tool's ``execute`` takes its own arguments only.  The copy matters:
    ``call.parameters`` is the same object the tool-call events, the
    persisted transcript, and ``get_permission`` read, so the param must
    survive in it.
    """
    return {
        k: v for k, v in params.items() if k != CALL_DESCRIPTION_PARAM
    }


# ---------------------------------------------------------------------------
# Tool call / result
# ---------------------------------------------------------------------------


@dataclass
class ToolCall:
    """A parsed tool-call request from the LLM."""

    tool_id: str
    tool_name: str
    parameters: dict


@dataclass
class ToolResult:
    """The outcome of executing a tool.

    A tool fills in everything but ``tool_id``: it never sees the call
    id, so the executor stamps it on the way out.
    """

    tool_name: str
    success: bool
    output: str
    tool_id: str = ""  # stamped by the executor — a tool never sees it
    checkpoint_id: str | None = None   # set when a checkpoint was created
    error: str | None = None
    metadata: dict = field(default_factory=dict)


def _no_turn_state(tool_name: str) -> ToolResult:
    """The failed result a control tool returns without the agent state.

    A control tool acts on the live agent, so a direct call with no
    ``agent_state`` — a bare test, a direct executor caller — cannot do
    its job.  The refusal names the supported path rather than silently
    doing nothing.
    """
    return ToolResult(
        tool_name=tool_name,
        success=False,
        output="",
        error=(
            f"{tool_name} acts on the current agent turn, and this call "
            f"was made without one. Run it through the agent loop."
        ),
    )


# ---------------------------------------------------------------------------
# BaseTool ABC
# ---------------------------------------------------------------------------


class BaseTool(ABC):
    """Abstract base for every tool in the agent's toolbox.

    Subclasses must provide:
    - ``name`` (str)
    - ``description`` (str)
    - ``parameters`` (JSON Schema dict)
    - ``execute(**kwargs)`` → ToolResult

    They MAY set:

    * ``permission`` (default: ``(ActionType.READ, RiskLevel.SAFE)``)
    * ``available_modes`` (default: every mode)
    * ``visible`` (default:True)
    * ``backgroundable`` (default: True)
    * ``require_description_parameter`` (default: True)

    A tool that touches files declares them in ``path_params`` (or overrides
    ``get_scope_paths``) so the gate can place the call.
    """

    name: str
    description: str
    parameters: dict  # JSON Schema for the tool's input

    #: Whether :meth:`to_api_schema` injects the call-description
    #: parameter.  A tool whose arguments already say what the call does —
    #: ``read_file`` names the file, ``todo_write`` the whole list — sets
    #: this ``False``, and its schema carries the tool's own parameters
    #: alone.
    require_description_parameter: bool = True

    #: The operating modes a call to this tool is allowed in.  Every tool
    #: is registered in every mode — the registry is byte-stable so the
    #: provider's prefix cache survives mode changes — and this
    #: declaration, read by the availability policy, is what refuses a
    #: call made in the wrong one.
    available_modes: frozenset[AgentMode] = ALL_MODES

    #: Whether the console draws a card for calls to this tool.  A tool
    #: whose effect already reaches the browser as a frame of its own —
    #: ``todo_write``, whose list arrives as ``todo_update`` —
    #: sets this ``False``, so the console says it once rather than twice.
    #: The call is still made, executed, and stored in the transcript;
    #: only its card is withheld.
    visible: bool = True

    #: Parameters naming a file or directory the call touches, for
    #: :meth:`get_scope_paths`.  A tool whose paths sit in arguments of
    #: another shape — ``Shell``, reading them out of its command string
    #: — overrides that method instead of declaring these.
    path_params: tuple[str, ...] = ()

    #: The inherent permission this tool's calls need — a ``SAFE`` read
    #: unless the tool does more.  A tool that classifies per call
    #: (``Shell``, reading the command string) overrides
    #: :meth:`get_permission` instead.
    permission: Permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: Whether a running call may be moved to the background while it
    #: executes, letting the loop continue with the next call in the same
    #: assistant message.  Only currently executing calls are eligible:
    #: a call waiting at a permission or question gate cannot be detached,
    #: so pure-interaction tools keep the default.  Control tools that
    #: mutate ``AgentState`` set this ``False`` so their ordering cannot
    #: race with later calls; fast local mutators (file writes, git
    #: commit/branch) opt out too, since they have no async tail and
    #: concurrent mutations to one path/repo would race.
    backgroundable: bool = True

    @abstractmethod
    async def execute(self, **kwargs) -> ToolResult:
        """Execute the tool with the given keyword arguments.

        ``kwargs`` is the deserialized JSON Schema properties — e.g.
        ``path="/foo/bar.txt"`` for a ReadFile tool.

        Every concrete tool also accepts a keyword-only
        ``agent_state: AgentState | None = None`` — the agent's live
        state, injected by
        :meth:`~toddler.tools.manager.ToolManager.execute`.  A tool
        acts on external state (files, shell) or internal state (the
        agent) or both; the parameter makes that one contract.  Only
        the control tools (``enter_plan_mode``, ``propose_plan``,
        ``todo_write``) read or write it, and only they have to handle
        ``None`` — a direct call with no turn — by returning
        :func:`_no_turn_state`.  Tools that ignore it are untouched.

        A tool whose gate offers the ``APPROVE_AUTO`` row also accepts a
        keyword-only ``permission_mode: PermissionMode | None = None``.
        The loop fills it only when a granted pause chose that row; the
        tool applies it to the agent state as part of the same
        execution.  It is not a model argument and never appears in the
        schema or the stored call.
        """
        ...

    # ------------------------------------------------------------------
    # Permission
    # ------------------------------------------------------------------

    def get_permission(self, **kwargs) -> Permission:  # noqa: ARG002
        """Resolve the inherent permission for a specific invocation.

        The answer pairs the call's :class:`~toddler.tools.policy.ActionType`
        with the :class:`~toddler.tools.policy.RiskLevel` it carries.  Most
        tools answer with their static ``permission`` attribute, but
        tools like ``Shell`` that need to inspect the parameters (e.g.
        the command string) can override this method to classify per
        call.  How far the call reaches — its file scope — is not the
        tool's to declare: the permission manager places it and elevates
        the risk.

        The loop's gate always calls this method (not the attribute
        directly) so that dynamic classification works transparently.
        """
        return self.permission

    def forbidden_reason(self, **kwargs) -> str | None:  # noqa: ARG002
        """Why this call is refused outright, or ``None`` if it is not.

        A call is refused outright when its inherent risk is
        :attr:`~toddler.tools.policy.RiskLevel.FORBIDDEN`; the permission
        manager turns that risk into
        :attr:`~toddler.tools.policy.Decision.DENY` and asks this for the
        sentence that tells the model what was banned.  Most tools have
        no forbidden form and keep the default; tools that classify per
        call (``Shell``) read it out of the same analysis that produced
        the risk.
        """
        return None

    # ------------------------------------------------------------------
    # File paths
    # ------------------------------------------------------------------

    def get_scope_paths(self, **kwargs) -> list[Path]:
        """The paths this invocation would touch.

        Default: whatever :attr:`path_params` names.  Overridden where
        the paths are not plain parameters — ``Shell`` reads them out of
        the command string — because only the tool knows what base its
        arguments resolve against.

        The paths are named as they were given, not resolved: the
        permission manager places them against the session's workspace
        and restricted list, and a refusal reads better when it names the
        path the caller used than the one the filesystem knows it by.

        For a mutating call these paths are also the default mutation-lock
        targets: the tool manager resolves them and serializes calls whose
        paths overlap.  A path covers its subtree, so a tool whose reach is a
        tree (a git repository, a shell working directory) reports the
        directory itself.
        """
        paths: list[Path] = []
        for name in self.path_params:
            path = expand_path(kwargs.get(name))
            if path is not None:
                paths.append(path)
        return paths

    def get_lock_paths(self, **kwargs) -> list[Path] | None:
        """The paths a call reserves in the lock table.

        Empty list means no lock is needed (a non-mutating call); ``None``
        means unknown reach, which reserves exclusively.  A mutating call
        with concrete scope paths returns them.  A tool with a richer
        analysis (``Shell``) overrides this for complete/incomplete reach.
        """
        if not self.get_permission(**kwargs).is_mutating:
            return []
        paths = self.get_scope_paths(**kwargs)
        return paths or None

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_api_schema(self) -> dict:
        """Return the OpenAI tool-compatible schema dict.

        The call-description parameter and its usage line are merged in
        here (see :data:`CALL_DESCRIPTION_PARAM` and
        :data:`CALL_DESCRIPTION_USAGE`), so both hold by construction
        rather than by each tool remembering them — unless the tool
        declares :attr:`require_description_parameter` ``False``, and is
        handed back the parameters it declared.  Either way the tool's own
        ``parameters`` declaration is left untouched.

        Example::

            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file from disk",
                    "parameters": {"type": "object", "properties": {...}}
                }
            }
        """
        description = self.description.rstrip()
        if self.require_description_parameter:
            parameters = _with_call_description(self.parameters)
            description = f"{description} {CALL_DESCRIPTION_USAGE}"
        else:
            parameters = _without_call_description(self.parameters)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": description,
                "parameters": parameters,
            },
        }

    def summarize_call(self, **kwargs) -> str:
        """One-line summary of the call for display / logging.

        Default: ``"tool_name(key=val, ...)"``.
        """
        args = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
        return f"{self.name}({args})"

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """The gate card's title for this call.

        Default: :data:`ALLOW_CALL_TITLE`.  A tool whose call reads better
        named for what it is — a file to read, a command to run —
        overrides this rather than the whole prompt.
        """
        return ALLOW_CALL_TITLE

    def _prompt_content(self, **kwargs) -> str | None:  # noqa: ARG002
        """The call's own body, for a card that boxes one, or ``None``.

        Default: ``None``.  Only a tool whose call *is* a body — ``Shell``,
        whose command is the thing being approved — hands one over.
        """
        return None

    def _prompt_content_format(self, **kwargs) -> ContentFormat:  # noqa: ARG002
        """How a front-end should render :meth:`_prompt_content`.

        Default: plain text, shown verbatim.  A tool whose body is a
        document written to be read — ``propose_plan`` — returns
        ``"markdown"`` so each surface can render it instead of boxing it
        as a code block.
        """
        return "plain"

    def _prompt_choices(self, **kwargs) -> PromptChoices:  # noqa: ARG002
        """The rows the pause offers, or the questions it asks.

        Default: the ordinary approve/deny/feedback gate
        (:data:`DEFAULT_SINGLE_CHOICES`).  A tool varies the wording or
        drops a row by overriding this; an ask-user tool returns a
        ``QUESTION`` payload instead.
        """
        return DEFAULT_SINGLE_CHOICES

    def _prompt_description(self, **kwargs) -> str | None:
        """The call's own line about what it does, or ``None``.

        In order:

        1. the ``description`` parameter the model wrote, where the tool's
           schema carries one — the call's own words, which is what the
           user is being asked to approve;
        2. otherwise the display path of the first path parameter the call
           actually set, spelled by :func:`display_path`: a call that
           names a file is about that file, and the path is the only thing
           that says which one;
        3. otherwise :meth:`summarize_call`, so a call declaring neither
           still names itself rather than drawing a card that says nothing
           at all.

        An argument of the wrong shape — the model sent a number where a
        path belongs — falls through to the next tier rather than raising,
        for the same reason :func:`_expand_path` refuses it: a classifier
        runs on model-authored arguments, and a value the tool cannot use
        must not take the turn down at the gate that offers to run it.
        """
        described = kwargs.get(CALL_DESCRIPTION_PARAM)
        if described and str(described).strip():
            return str(described).strip()
        for name in self.path_params:
            if not kwargs.get(name):
                continue
            try:
                return str(display_path(kwargs[name]))
            except (TypeError, RuntimeError, ValueError):
                continue
        try:
            return self.summarize_call(**kwargs)
        except (TypeError, RuntimeError, ValueError):
            # Summary too — the tool's name is the last thing the call can
            # be named by, and a card that says only that is still a card
            # the user can answer.
            return self.name

    def build_call_prompt(self, **kwargs) -> ToolCallPrompt:
        """The prompt the gate card renders for this call.

        Assembled from the ``_prompt_*`` helpers, so a tool with
        something to say about one part overrides that helper and leaves
        the others alone.

        A sibling of :meth:`summarize_call`, not a replacement: that one
        is still the line the checkpoint callback writes down, and the
        one
        :meth:`~toddler.tools.policy.PermissionManager.blocked_message`
        quotes in a refusal.
        """
        return ToolCallPrompt(
            title=self._prompt_title(**kwargs),
            content=self._prompt_content(**kwargs),
            description=self._prompt_description(**kwargs),
            choices=self._prompt_choices(**kwargs),
            content_format=self._prompt_content_format(**kwargs),
        )
