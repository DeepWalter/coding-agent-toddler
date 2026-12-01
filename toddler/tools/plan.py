"""Plan models and the ``propose_plan`` tool.

The plan is markdown: the tool's arguments carry a short title and the
plan body, and the session presents it for the user's decision.  Progress
during execution is the general todo list, not part of the plan.
"""

from __future__ import annotations

from dataclasses import dataclass

from toddler.tools.base import BaseTool, ToolResult
from toddler.tools.policy import Permission
from toddler.tools.prompts import ContentFormat
from toddler.tools.registry import TOOL_CATALOG

__all__ = [
    "PROPOSE_PLAN_NAME",
    "Plan", "PlanValidationError", "ProposePlanTool",
]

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
class ProposePlanTool(BaseTool):
    """Present a markdown plan for the user to approve.

    ``INTERACT``: the loop pauses on the call with an ordinary approval
    gate, and the plan markdown rides the prompt's content.  The call runs
    only when the user approves it; its result tells the model to execute
    the plan and keep a todo list.  Registered for plan turns only.
    """

    name = PROPOSE_PLAN_NAME
    description = (
        "Present a complete execution plan when you have finished "
        "researching and the user should decide whether to proceed. "
        "Write the plan for the user to read: context, the approach, "
        "ordered steps, the files involved, risks, and how to verify the "
        "work.  Be concrete and specific to this codebase.  Do not write "
        "the plan as prose in your reply — call this tool instead."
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

    #: Registered for plan turns by the session, never handed to every
    #: session.
    in_default_registry = False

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

    async def execute(
        self, title: object, plan_markdown: object,
    ) -> ToolResult:
        """Return the approval ack after the user granted the call.

        The plan body stays in the assistant's own call; the ack carries
        the execution contract and the todo_list instruction.
        """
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
