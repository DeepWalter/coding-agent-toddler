"""Tool names and shared marks, without importing the tool modules.

A module that needs a tool's name as data — the availability policy keys
its refusals by it — imports the name from here.  Importing ``plan`` or
``todo`` for the constant would register that tool as an import side
effect, outside :func:`~toddler.tools.create_default_registry`.  The same
goes for a mark the tool boundary reads off a tool's arguments, such as
the shell's expansion mark.

The leading underscore keeps discovery out: :func:`load_builtin_tools`
skips private modules, and this module holds no tool definitions.

The built-in tool modules import these names and re-export them, so
``from toddler.tools.builtin.plan import PROPOSE_PLAN_NAME`` keeps working.
"""

from __future__ import annotations

__all__ = [
    "ENTER_PLAN_MODE_NAME",
    "EXPANSION_MARK",
    "PROPOSE_PLAN_NAME",
    "TODO_TOOL_NAME",
]

#: Name of the plan-mode activation tool.
ENTER_PLAN_MODE_NAME = "enter_plan_mode"

#: What the shell expands at run time.  A word still carrying it is not a
#: path anyone can place — the shell would open something other than the
#: spelling.  ``Shell`` reports such words verbatim in ``get_scope_paths``,
#: and :meth:`~toddler.tools.policy.FileScopePolicy.classify` reads one as
#: external, so the call asks instead of being assumed local.
EXPANSION_MARK = "$"

#: Name of the plan-proposal tool.
PROPOSE_PLAN_NAME = "propose_plan"

#: Name of the todo-list tool.
TODO_TOOL_NAME = "todo_write"
