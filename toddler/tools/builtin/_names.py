"""Tool names shared without importing the tool modules.

A module that needs a tool's name as data — the availability policy keys
its refusals by it — imports the name from here.  Importing ``plan`` or
``todo`` for the constant would register that tool as an import side
effect, outside :func:`~toddler.tools.create_default_registry`.

The leading underscore keeps discovery out: :func:`load_builtin_tools`
skips private modules, and this module holds no tool definitions.

The built-in tool modules import these names and re-export them, so
``from toddler.tools.builtin.plan import PROPOSE_PLAN_NAME`` keeps working.
"""

from __future__ import annotations

__all__ = [
    "ENTER_PLAN_MODE_NAME",
    "PROPOSE_PLAN_NAME",
    "TODO_TOOL_NAME",
]

#: Name of the plan-mode activation tool.
ENTER_PLAN_MODE_NAME = "enter_plan_mode"

#: Name of the plan-proposal tool.
PROPOSE_PLAN_NAME = "propose_plan"

#: Name of the todo-list tool.
TODO_TOOL_NAME = "todo_write"
