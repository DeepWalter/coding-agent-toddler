"""Plan models and the plan-mode tools.

The plan is markdown: the ``propose_plan`` tool's arguments carry a short
title and the plan body, and the session presents it for the user's
decision.  ``enter_plan_mode`` switches a running execution turn into the
research phase that ends in that decision.  Progress during execution is
the general todo list, not part of the plan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from toddler.tools.base import (
    AgentMode,
    BaseTool,
    ToolResult,
    _no_turn_state,
)
from toddler.tools.policy import Permission, PermissionMode
from toddler.tools.prompts import (
    ChoiceLevel,
    ChoiceType,
    ContentFormat,
    PromptChoice,
    PromptChoices,
)
from toddler.tools.registry import TOOL_CATALOG

if TYPE_CHECKING:
    from toddler.agent.state import AgentState

__all__ = [
    "ENTER_PLAN_MODE_NAME",
    "PROPOSE_PLAN_NAME",
    "EnterPlanModeTool",
    "Plan", "PlanValidationError", "ProposePlanTool",
]

#: Name of the plan-mode activation tool.
ENTER_PLAN_MODE_NAME = "enter_plan_mode"

#: Name of the plan-proposal tool.
PROPOSE_PLAN_NAME = "propose_plan"


class PlanValidationError(ValueError):
    """A model-authored plan that cannot be presented or executed.

    Raised while parsing a ``propose_plan`` call; the loop turns the
    message into the call's failed tool result so the model can repair the
    plan instead of the user receiving a malformed card.
    """


def _single_line(text: str) -> str:
    """Collapse whitespace and newlines in *text* to single spaces.

    The title renders as a one-line label in the card and the plan line,
    so a multi-line value would break both.
    """
    return " ".join(text.split())


@dataclass
class Plan:
    """A markdown execution plan proposed by the agent.

    Parameters
    ----------
    title:
        Short title for the card and the tab.
    markdown:
        The plan body, written for the user to read.
    """

    title: str
    markdown: str

    @classmethod
    def from_arguments(cls, parameters: dict) -> Plan:
        """Build a plan from a ``propose_plan`` call's arguments.

        Raises :class:`PlanValidationError` for a plan the user cannot
        read.
        """
        raw_title = parameters.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raise PlanValidationError("title must be a non-empty string.")
        markdown = parameters.get("plan_markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            raise PlanValidationError(
                "plan_markdown must be a non-empty string."
            )
        return cls(
            title=_single_line(raw_title),
            markdown=markdown.strip(),
        )


@TOOL_CATALOG.register()
class EnterPlanModeTool(BaseTool):
    """Switch a running execution turn into plan mode.

    ``READ`` and drawn: the call runs immediately and reads as an ordinary
    tool row, since switching the turn is the model's own move — the
    user's decision point stays the later ``propose_plan`` gate.  A
    successful call swaps the turn into ``PLAN``; the availability policy
    caps it at one entry per turn and refuses it while todos are
    unfinished.
    """

    name = ENTER_PLAN_MODE_NAME
    description = (
        "Switch this turn into plan mode: research the codebase and present "
        "a plan with propose_plan for the user's approval instead of making "
        "changes. Use when a task turns out to be larger than it first "
        "looked — multiple files, design decisions, or unclear requirements. "
        "Call it on its own, before editing. Available in EXECUTE mode only, "
        "once per turn, before the first change, and only while the todo "
        "list has no unfinished items."
    )
    parameters = {"type": "object", "properties": {}}

    #: Planning is entered from execution, not from within planning.
    available_modes = frozenset({AgentMode.EXECUTE})

    #: The call takes no arguments — the model's rationale is the prose
    #: around it, not a schema field.
    require_description_parameter = False

    @property
    def permission(self) -> Permission:
        """The switch is the model's own move; the plan gate is the
        user's decision."""
        return Permission.READ

    async def execute(
        self, *, agent_state: AgentState | None = None,
    ) -> ToolResult:
        """Switch the turn into PLAN and return the research contract."""
        if agent_state is None:
            return _no_turn_state(self.name)
        # The availability check has already established EXECUTE mode, a
        # spent-or-unspent cycle, and no open todos.  Mutate last: the
        # state changes only because this call succeeded.  The gating pin
        # to MANUAL is part of the same update.
        agent_state.enter_plan()
        agent_state.plan_entries += 1
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=(
                "Plan mode is active. Do not make changes. Research with the "
                "read/search tools; when you have enough context, call "
                "propose_plan with the complete plan for the user's approval."
            ),
        )


@TOOL_CATALOG.register()
class ProposePlanTool(BaseTool):
    """Present a markdown plan for the user to approve.

    ``INTERACT``: the loop pauses on the call with an ordinary approval
    gate, and the plan markdown rides the prompt's content.  The call runs
    only when the user approves it; its result tells the model to execute
    the plan and keep a todo list.  Available in PLAN mode only.
    """

    name = PROPOSE_PLAN_NAME
    description = (
        "Present a complete execution plan when you have finished "
        "researching and the user should decide whether to proceed. "
        "Write the plan for the user to read: context, the approach, "
        "ordered steps, the files involved, risks, and how to verify the "
        "work.  Be concrete and specific to this codebase.  Do not write "
        "the plan as prose in your reply — call this tool instead. "
        "Available in PLAN mode only."
    )
    parameters = {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "Short title for the plan.",
            },
            "plan_markdown": {
                "type": "string",
                "description": (
                    "The complete plan as markdown. Use headings and an "
                    "ordered list of steps; include files, risks, and "
                    "verification."
                ),
            },
        },
        "required": ["title", "plan_markdown"],
    }

    #: title and plan_markdown are the whole call — no call-description
    #: param.
    require_description_parameter = False

    #: The proposal belongs to the research phase.
    available_modes = frozenset({AgentMode.PLAN})

    #: Its gate offers the run-automatic row, so a granted call may carry
    #: the injected gating mode; this tool applies it in ``execute``.
    handles_permission_choice = True

    @property
    def permission(self) -> Permission:
        """Input, not risk: the pause is the user's plan decision."""
        return Permission.INTERACT

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """The pause asks for a decision on the plan, not an approval."""
        return "Approve this plan?"

    def _prompt_content(self, **kwargs) -> str | None:
        """The plan itself — the card's body."""
        return Plan.from_arguments(kwargs).markdown

    def _prompt_content_format(self, **kwargs) -> ContentFormat:  # noqa: ARG002
        """The plan is a document to read, not a command to run."""
        return "markdown"

    def _prompt_description(self, **kwargs) -> str | None:
        """The plan's short title, for the card's one-line summary."""
        return Plan.from_arguments(kwargs).title

    def _prompt_choices(self, **kwargs) -> PromptChoices:  # noqa: ARG002
        """The plan gate's rows, including the run-automatic approval.

        ``APPROVE_AUTO`` only marks the row: the loop resolves it into a
        :class:`PermissionMode` and injects that into this call, and
        :meth:`execute` applies it together with the mode flip.
        """
        return PromptChoices(
            type=ChoiceType.SINGLE,
            data=(
                PromptChoice("Approve", ChoiceLevel.APPROVE),
                PromptChoice(
                    "Approve and run automatic",
                    ChoiceLevel.APPROVE_AUTO,
                ),
                PromptChoice("Deny", ChoiceLevel.DENY),
                PromptChoice(
                    "Tell Toddler what to do instead",
                    ChoiceLevel.FEEDBACK,
                ),
            ),
        )

    async def execute(
        self, title: object, plan_markdown: object, *,
        agent_state: AgentState | None = None,
        permission_mode: PermissionMode | None = None,
    ) -> ToolResult:
        """Return the approval ack after the user granted the call.

        The plan body stays in the assistant's own call; the ack carries
        the execution contract and the todo_list instruction.

        The state changes only after validation succeeds, so a malformed
        plan leaves the turn in PLAN and gating untouched.  The mode flip
        to EXECUTE and the granted gating mode (``AUTO`` from the
        run-automatic row, else ``None``) are applied in one update —
        one logical change, one notification.
        """
        if agent_state is None:
            return _no_turn_state(self.name)
        try:
            plan = Plan.from_arguments(
                {"title": title, "plan_markdown": plan_markdown},
            )
        except PlanValidationError as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=(
                    f"Invalid propose_plan call: {exc} "
                    "Send the complete corrected plan."
                ),
            )
        agent_state.update(
            mode=AgentMode.EXECUTE,
            permission_mode=permission_mode,
        )
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=(
                f"The user approved this plan: {plan.title}. Execute it "
                "now, in order. Maintain a todo list with todo_write and "
                "keep it current. If a step cannot be completed as written, "
                "stop and explain rather than deviating."
            ),
        )

    def summarize_call(self, **kwargs) -> str:
        raw = kwargs.get("title")
        title = " ".join(str(raw).split()) if raw else "(untitled plan)"
        return f"propose_plan({title!r})"
