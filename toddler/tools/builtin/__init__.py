"""Built-in tools — the definitions every session's registry ships.

This package is discovered, not listed: :func:`load_builtin_tools` imports
every module it contains, and each module's tool classes register
themselves with ``@TOOL_CATALOG.register()`` at definition time.  Adding a
tool is a new module here — there is no list to keep in sync.  The loader
is called by :func:`~toddler.tools.create_default_registry`, so a new
module is picked up the next time a session's registry is built.

Import order does not reach the wire: every ordered view of
:class:`~toddler.tools.registry.ToolRegistry` is sorted canonically, so
the serialized tools block stays stable whatever order the filesystem
enumerates modules in.

The constants shared with the tool boundary live in ``_names`` and are
re-exported here, so a caller that needs one as data imports it from this
package rather than reaching into a private module — without importing
the tool module that defines it.

This package holds definitions only.  The registry, executor, manager,
and policy live one level up: they run the tools, and are not tools
themselves.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from toddler.tools.builtin._names import (
    ENTER_PLAN_MODE_NAME,
    EXPANSION_MARK,
    PROPOSE_PLAN_NAME,
    TODO_TOOL_NAME,
)

__all__ = [
    "ENTER_PLAN_MODE_NAME",
    "EXPANSION_MARK",
    "PROPOSE_PLAN_NAME",
    "TODO_TOOL_NAME",
    "load_builtin_tools",
]


def load_builtin_tools() -> list[ModuleType]:
    """Import every tool module in this package and return them.

    Modules are discovered with :func:`pkgutil.iter_modules` and imported
    in the order the filesystem enumerates them.  Registration order is
    not observable — every ordered registry view sorts canonically — and
    importing an already imported module is a no-op, so a second call
    neither re-registers nor reorders the catalog.

    Private modules (names starting with ``_``) are skipped: they are
    helpers, not tool definitions.
    """
    modules = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        modules.append(importlib.import_module(f"{__name__}.{info.name}"))
    return modules
