"""Tool system — base abstractions, registry, executor, manager, and tools.

Tool definitions live in :mod:`toddler.tools.builtin`; importing a module
there registers its classes with ``@TOOL_CATALOG.register()`` at definition
time.  :func:`create_default_registry` discovers and imports every such
module, so importing this package stays free of tool definitions and a new
tool registers without a list to update.  Every catalog tool ships in every
session's registry — mode differences are enforced by the availability
policy, never by adding or removing tools, so the serialized tool list stays
stable for the provider's prefix cache.
"""

from toddler.tools.base import AgentMode, BaseTool, ToolCall, ToolResult
from toddler.tools.builtin import load_builtin_tools
from toddler.tools.executor import (
    CheckpointCallback,
    ToolExecutor,
)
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
from toddler.tools.registry import TOOL_CATALOG, ToolRegistry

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
    # Visibility
    "hidden_tool_names",
    # Factory
    "create_default_registry",
    "load_builtin_tools",
]


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------


def hidden_tool_names() -> frozenset[str]:
    """Tool names no front-end draws a call row for.

    What the tool does reaches the user as an event or a print of its own,
    so a row would say it a second time.  The names are read off each
    tool's :attr:`~toddler.tools.base.BaseTool.visible` declaration.

    Computed on demand: the catalog is populated when a session's registry
    is built by :func:`create_default_registry`, not at import.  Both
    front-ends ask while handling events, after that registry exists.
    """
    return frozenset(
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

    Every module under ``builtin/`` is discovered and imported first (each
    class then decorates itself with ``@TOOL_CATALOG.register()``), so this
    factory has no list to keep in sync — add a module under ``builtin/``
    and it is here.  The registry orders tools canonically, so the
    serialized tools block is the same in every process regardless of import
    order.  Nothing is filtered: the registry is the same 15 tools in every
    mode and every turn, which is what keeps the provider's prefix cache
    warm.  Whether a call may run is the availability policy's question, not
    the registry's.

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
    load_builtin_tools()
    registry = ToolRegistry(name="default")
    for definition in TOOL_CATALOG.list_all():
        registry.register(type(definition)(scope_policy=scope_policy))
    return registry
