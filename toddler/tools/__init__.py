"""Tool system — base abstractions, registry, executor, manager, and tools.

Importing the tool modules below is load-bearing: each tool class registers
itself with ``@TOOL_CATALOG.register()`` at definition time, which is
what makes it available to :func:`create_default_registry`.  Every catalog
tool ships in every session's registry — mode differences are enforced by
the availability policy, never by adding or removing tools, so the
serialized tool list stays stable for the provider's prefix cache.
"""

from toddler.tools.base import AgentMode, BaseTool, ToolCall, ToolResult
from toddler.tools.executor import (
    CheckpointCallback,
    ToolExecutor,
)
from toddler.tools.files import EditFile, ReadFile, WriteFile
from toddler.tools.git import GitBranch, GitCommit, GitDiff, GitLog, GitStatus
from toddler.tools.manager import (
    CallEffect,
    DirectCall,
    ImmediateCall,
    PausedCall,
    PreparedCall,
    ToolAvailabilityPolicy,
    ToolDecision,
    ToolManager,
)
from toddler.tools.pause import PendingApproval
from toddler.tools.plan import (
    ENTER_PLAN_MODE_NAME,
    EnterPlanModeTool,
    Plan,
    ProposePlanTool,
)
from toddler.tools.policy import (
    Decision,
    FileScope,
    FileScopePolicy,
    Permission,
)
from toddler.tools.prompts import (
    AnswerVerdict,
    ChoiceLevel,
    ChoiceType,
    PromptAnswer,
    PromptChoice,
    PromptChoices,
    Question,
    QuestionChoice,
    QuestionValidationError,
    ToolCallPrompt,
)
from toddler.tools.question import QuestionTool
from toddler.tools.registry import TOOL_CATALOG, ToolRegistry
from toddler.tools.search import Glob, Grep
from toddler.tools.shell import Shell
from toddler.tools.todo import (
    TodoItem,
    TodoState,
    TodoStatus,
    TodoWriteTool,
)

__all__ = [
    # Base
    "AgentMode",
    "BaseTool",
    "ToolCallPrompt",
    "ChoiceLevel",
    "ChoiceType",
    "PromptAnswer",
    "PromptChoice",
    "PromptChoices",
    "AnswerVerdict",
    "Question",
    "QuestionChoice",
    "QuestionValidationError",
    "Decision",
    "FileScope",
    "FileScopePolicy",
    "Permission",
    "ToolCall",
    "ToolResult",
    # Registry
    "ToolRegistry",
    "TOOL_CATALOG",
    "HIDDEN_TOOL_NAMES",
    # Executor
    "ToolExecutor",
    "CheckpointCallback",
    # Manager
    "CallEffect",
    "DirectCall",
    "ImmediateCall",
    "PausedCall",
    "PreparedCall",
    "ToolAvailabilityPolicy",
    "ToolDecision",
    "ToolManager",
    # Pause
    "PendingApproval",
    # File tools
    "ReadFile",
    "WriteFile",
    "EditFile",
    # Search tools
    "Grep",
    "Glob",
    # Shell
    "Shell",
    # Plan
    "ENTER_PLAN_MODE_NAME",
    "EnterPlanModeTool",
    "Plan",
    "ProposePlanTool",
    # Questions
    "QuestionTool",
    # Todos
    "TodoItem",
    "TodoState",
    "TodoStatus",
    "TodoWriteTool",
    # Git tools
    "GitStatus",
    "GitDiff",
    "GitLog",
    "GitCommit",
    "GitBranch",
    # Factory
    "create_default_registry",
]


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------

#: Tool names no front-end draws a call row for: what the tool does reaches
#: the user as an event or a print of its own, so a row would say it a
#: second time.
#:
#: Derived from :attr:`~toddler.tools.base.BaseTool.visible` after the
#: imports above have registered every tool — the catalog is empty while
#: ``registry`` is being imported, which is why this constant waits until
#: the whole package is built.
HIDDEN_TOOL_NAMES = frozenset(
    tool.name for tool in TOOL_CATALOG.list_all() if not tool.visible
)


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_default_registry(
    *,
    scope_policy: FileScopePolicy | None = None,
) -> ToolRegistry:
    """Return a :class:`ToolRegistry` holding every catalog tool.

    The tool modules above register themselves at import time (each class
    decorates itself with ``@TOOL_CATALOG.register()``), so this factory
    has no list to keep in sync — define a tool, import its module, and it
    is here.  Nothing is filtered: the registry is the same 15 tools in
    every mode and every turn, which is what keeps the provider's prefix
    cache warm.  Whether a call may run is the availability policy's
    question, not the registry's.

    Every call builds new instances: the caller owns the registry it gets,
    free to add or drop a tool without reaching the definitions or any
    other session.  *scope_policy* is the session's, handed to each tool so
    it can place the files a call names; a tool that never receives one
    falls back to the working directory.

    Parameters
    ----------
    scope_policy:
        Where this session's workspace and restricted paths are.  Built
        by :class:`~toddler.session.manager.SessionManager`, which owns
        the working directory the tools run in.
    """
    registry = ToolRegistry(name="default")
    for definition in TOOL_CATALOG.list_all():
        registry.register(type(definition)(scope_policy=scope_policy))
    return registry
