"""Base tool abstractions — the tool ABC and its call/result types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from toddler.tools.builtin._names import EXPANSION_MARK
from toddler.tools.policy import ActionType, Permission, RiskLevel
from toddler.tools.prompts import (
    ALLOW_CALL_TITLE,
    DEFAULT_SINGLE_CHOICES,
    ContentFormat,
    PromptChoices,
    ToolCallPrompt,
)
from toddler.tools.reach import PathReach
from toddler.tools.utils import display_path, expand_path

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
    persisted transcript, and ``analyze_call`` read, so the param must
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


@dataclass(frozen=True)
class CallAnalysis:
    """What a tool knows about one call before it runs.

    The single answer the gate, the lock table, and the refusal message
    read: the inherent permission, the path reach, and the sentence that
    explains an inherent ban, if the call has one.  Built once per call
    by :meth:`BaseTool.analyze_call`.
    """

    permission: Permission
    reach: PathReach = field(default_factory=PathReach)
    forbidden_reason: str | None = None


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
    * ``backgroundable`` (default: False)
    * ``require_description_parameter`` (default: True)

    A tool that touches files declares them in ``path_params`` (or overrides
    ``analyze_call``) so the gate can place the call.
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
    #: :meth:`analyze_call`.  A tool whose paths sit in arguments of
    #: another shape — ``Shell``, reading them out of its command string
    #: — overrides that method instead of declaring these.
    path_params: tuple[str, ...] = ()

    #: The inherent permission this tool's calls need — a ``SAFE`` read
    #: unless the tool does more.  A tool that classifies per call
    #: (``Shell``, reading the command string, or ``WriteFile``,
    #: checking whether the target is new) overrides
    #: :meth:`analyze_call` instead.
    permission: Permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: Whether :meth:`execute` accepts the prepared :class:`CallAnalysis`
    #: as a private ``call_analysis`` keyword injected by the manager.  A
    #: tool whose execution order depends on its own analysis — ``Shell``
    #: refusing a banned construct without re-parsing — opts in; it is
    #: never a model argument and never appears in the schema.
    accepts_call_analysis: bool = False

    #: Whether a running call may be moved to the background while it
    #: executes, letting the loop continue with the next call in the same
    #: assistant message.  Off by default: a tool opts in when its work
    #: can outlive the call without racing later calls on shared state —
    #: the read-only tools and ``Shell``.  Control tools that mutate
    #: ``AgentState``, pure-interaction tools (a call waiting at a gate
    #: cannot be detached), and fast local mutators (file writes, git
    #: commit/branch) stay ``False``.
    backgroundable: bool = False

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

        A tool that sets :attr:`accepts_call_analysis` receives the
        prepared :class:`CallAnalysis` as a keyword-only
        ``call_analysis: CallAnalysis | None = None``.  It is injected
        from :class:`~toddler.tools.manager.ToolDecision`, so the tool
        does not parse the call a second time; a direct call without one
        falls back to analyzing on its own.
        """
        ...

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def analyze_call(self, **kwargs) -> CallAnalysis:
        """Classify one invocation: permission, path reach, ban reason.

        The single answer the gate and the lock table read — computed
        once per call, when it is prepared.  Default: the static
        :attr:`permission` and the paths named by :attr:`path_params` —
        a ``WRITE`` action writes them and any other action reads them.
        A spelling still carrying a shell expansion is not a path anyone
        can place and is reported unresolved on its side; unusable input
        is skipped, as a classifier must not raise on model-authored
        arguments.  A tool that classifies per call overrides this.
        """
        return CallAnalysis(
            permission=self.permission,
            reach=self._reach_for_permission(self.permission, kwargs),
        )

    def _reach_for_permission(
        self, permission: Permission, kwargs: dict,
    ) -> PathReach:
        """The default reach for *kwargs* under *permission*.

        ``path_params`` are placed on the write side for a ``WRITE``
        action and the read side otherwise; a value carrying the shell
        expansion mark goes to that side's unresolved tokens instead.
        """
        reading = permission.action is not ActionType.WRITE
        read: list[Path] = []
        write: list[Path] = []
        unresolved_read: list[str] = []
        unresolved_write: list[str] = []
        for name in self.path_params:
            raw = kwargs.get(name)
            path = expand_path(raw)
            if path is None:
                continue
            if EXPANSION_MARK in str(raw):
                if reading:
                    unresolved_read.append(str(raw))
                else:
                    unresolved_write.append(str(raw))
                continue
            if reading:
                read.append(path)
            else:
                write.append(path)
        return PathReach(
            read=tuple(read),
            write=tuple(write),
            unresolved_read=tuple(unresolved_read),
            unresolved_write=tuple(unresolved_write),
        )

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
        for the same reason :func:`expand_path` refuses it: a classifier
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
