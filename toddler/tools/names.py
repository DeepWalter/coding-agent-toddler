"""Tool names shared without importing the tool modules.

A module that needs a tool's name as data — the availability policy keys
its refusals by it — imports the name from here.  Importing ``plan`` or
``todo`` for the constant would run their catalog registration early and
change the serialized tool order the provider's prefix cache depends on.

The tool modules import these names and re-export them, so
``from toddler.tools.plan import PROPOSE_PLAN_NAME`` keeps working.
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
