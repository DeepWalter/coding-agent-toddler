"""ToolRegistry tests — instance registration, the ``@register()``
decorator, and the definition-time catalog the built-ins decorate into."""

from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

import pytest

import toddler.tools.builtin as builtin
from toddler.tools import create_default_registry, hidden_tool_names
from toddler.tools.base import BaseTool, ToolResult
from toddler.tools.builtin import load_builtin_tools
from toddler.tools.builtin.files import ReadFile
from toddler.tools.builtin.plan import ProposePlanTool
from toddler.tools.builtin.todo import TodoWriteTool
from toddler.tools.prompts import (
    ChoiceLevel,
    ChoiceType,
    PromptChoice,
    QuestionValidationError,
)
from toddler.tools.registry import TOOL_CATALOG, ToolRegistry

# The catalog is populated when a registry is built; these tests inspect the
# definitions directly, so load the built-in modules the same way.
load_builtin_tools()

#: Every tool the catalog registers, in registry order.  Spelled out rather
#: than derived from the catalog: adding a tool without registering it (or
#: removing one that is still registered) has to fail here.  The order is
#: pinned too — it is the order of the serialized tools block, which is
#: part of the provider's cached prefix.
CATALOG_NAMES = [
    "read_file", "write_file", "edit_file",
    "git_status", "git_diff", "git_log", "git_commit", "git_branch",
    "enter_plan_mode", "propose_plan", "ask_user", "grep", "glob",
    "shell", "todo_write",
]

#: Every tool the factory hands a session.  All of them: mode differences
#: are enforced by the availability policy, never by filtering — a changing
#: tools block would invalidate the prefix cache.
BUILTIN_NAMES = list(CATALOG_NAMES)


class EchoTool(BaseTool):
    """Minimal concrete tool — parameterless, so it is decorator-ready."""

    name = "echo"
    description = "Echo the given text back."
    parameters = {
        "type": "object",
        "properties": {"text": {"type": "string"}},
    }

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=str(kwargs.get("text", "")),
        )


# ---------------------------------------------------------------------------
# Instance registration
# ---------------------------------------------------------------------------


class TestInstanceRegistration:

    def test_registering_an_instance_makes_it_lookupable(self):
        registry = ToolRegistry()
        tool = EchoTool()

        registry.register(tool)

        assert registry.get("echo") is tool
        assert "echo" in registry
        assert len(registry) == 1
        assert registry.list_names() == ["echo"]
        assert registry.list_all() == [tool]

    def test_a_duplicate_name_is_rejected(self):
        registry = ToolRegistry()
        registry.register(EchoTool())

        with pytest.raises(ValueError, match="already registered"):
            registry.register(EchoTool())

    def test_a_duplicate_names_the_registry_holding_the_tool(self):
        registry = ToolRegistry(name="catalog")
        registry.register(EchoTool())

        with pytest.raises(ValueError, match="in 'catalog'"):
            registry.register(EchoTool())

    def test_the_name_defaults_to_tools_and_is_settable(self):
        assert ToolRegistry().name == "tools"
        assert ToolRegistry(name="session").name == "session"

    def test_the_repr_carries_the_name_and_the_count(self):
        registry = ToolRegistry(name="session")
        registry.register(EchoTool())

        assert repr(registry) == "ToolRegistry(name='session', tools=1)"

    def test_deregistering_frees_the_name(self):
        registry = ToolRegistry()
        tool = EchoTool()
        registry.register(tool)

        assert registry.deregister("echo") is tool
        assert "echo" not in registry
        assert registry.deregister("echo") is None

    def test_a_class_is_rejected_with_a_pointer_to_the_decorator(self):
        """Passing a class would register something no instance backs."""
        registry = ToolRegistry()

        with pytest.raises(TypeError, match="not the class"):
            registry.register(EchoTool)


# ---------------------------------------------------------------------------
# Decorator registration
# ---------------------------------------------------------------------------


class TestRegisterDecorator:

    def test_the_decorated_class_is_returned_unchanged(self):
        registry = ToolRegistry()

        @registry.register()
        class Local(EchoTool):
            name = "local"

        # Still the class as written — and what got registered is an
        # instance of it.
        assert issubclass(Local, BaseTool)
        assert Local.__module__ == __name__
        assert type(registry.get("local")) is Local

    def test_the_registered_tool_is_an_instance(self):
        registry = ToolRegistry()

        @registry.register()
        class Local(EchoTool):
            name = "local"

        tool = registry.get("local")
        assert isinstance(tool, Local)
        assert tool is not Local

    def test_a_decorated_tool_reaches_the_api_schemas(self):
        registry = ToolRegistry()

        @registry.register()
        class Local(EchoTool):
            name = "local"

        names = [s["function"]["name"] for s in registry.to_api_schemas()]
        assert names == ["local"]

    def test_a_duplicate_name_is_rejected_at_definition_time(self):
        registry = ToolRegistry()
        registry.register(EchoTool())

        with pytest.raises(ValueError, match="already registered"):

            @registry.register()
            class AlsoEcho(EchoTool):
                pass

    def test_a_tool_needing_arguments_cannot_be_decorated(self):
        """The decorator constructs with no arguments by design — stateful
        tools are registered explicitly instead."""
        registry = ToolRegistry()

        with pytest.raises(TypeError):

            @registry.register()
            class Configured(EchoTool):
                name = "configured"

                def __init__(self, required_setting: str) -> None:
                    self._setting = required_setting


# ---------------------------------------------------------------------------
# The built-in catalog
# ---------------------------------------------------------------------------


class TestHiddenToolNames:
    """Which calls the front-ends draw a row for is a tool's own
    declaration, read off the catalog — not a name list either of them
    carries."""

    def test_the_todo_tool_declares_itself_invisible(self):
        """Its effect arrives as a frame of its own — the todo list — so a
        row for the call would repeat it.  The plan is the opposite: its
        call *is* the record, so it draws a card."""
        assert TodoWriteTool.visible is False
        assert ProposePlanTool.visible is True
        assert "todo_write" in hidden_tool_names()
        assert "propose_plan" not in hidden_tool_names()

    def test_a_tool_that_declares_nothing_is_drawn(self):
        assert "shell" not in hidden_tool_names()
        assert "read_file" not in hidden_tool_names()

    def test_the_set_cannot_drift_from_the_declarations(self):
        """A name listed by hand, or a declaration the set ignores, both
        fail."""
        declared = {
            tool.name for tool in TOOL_CATALOG.list_all() if not tool.visible
        }
        assert declared == hidden_tool_names()

    def test_hidden_is_not_the_same_question_as_shipped(self):
        """Two declarations, two questions: what the front-ends draw, and
        what a session is handed.  ``todo_write`` is hidden but shipped —
        every tool ships, so the tools block stays stable."""
        assert set(hidden_tool_names()) == {"todo_write"}
        assert "todo_write" in create_default_registry()


class TestDefaultRegistry:

    def test_the_catalog_names_itself(self):
        assert TOOL_CATALOG.name == "catalog"

    def test_the_factory_names_what_it_builds(self):
        assert create_default_registry().name == "default"

    def test_the_catalog_holds_every_tool_defined(self):
        assert TOOL_CATALOG.list_names() == CATALOG_NAMES

    def test_the_factory_hands_out_every_catalog_tool(self):
        assert create_default_registry().list_names() == BUILTIN_NAMES

    def test_the_factory_preserves_the_catalog_order(self):
        """The serialized order is part of the cached prefix — pin it."""
        names = [
            tool.name for tool in create_default_registry().list_all()
        ]
        assert names == BUILTIN_NAMES

    def test_each_call_builds_its_own_instances(self):
        first = create_default_registry()
        second = create_default_registry()

        assert first is not second
        assert first.get("shell") is not second.get("shell")

    def test_mutating_a_session_registry_leaves_the_catalog_intact(self):
        """Session-tool churn and test doubles must not reach the
        definitions the next session is built from."""
        registry = create_default_registry()

        registry.deregister("shell")
        registry.register(EchoTool())

        assert create_default_registry() is not TOOL_CATALOG
        assert TOOL_CATALOG.list_names() == CATALOG_NAMES


class TestCanonicalOrder:
    """Registration order is not serialization order: the registry sorts
    by defining module, and every ordered view agrees."""

    def test_registration_order_does_not_decide_any_view(self):
        registry = ToolRegistry()
        registry.register(TodoWriteTool())
        registry.register(ReadFile())

        assert registry.list_names() == ["read_file", "todo_write"]
        assert [tool.name for tool in registry.list_all()] == [
            "read_file", "todo_write",
        ]
        assert [
            schema["function"]["name"]
            for schema in registry.to_api_schemas()
        ] == ["read_file", "todo_write"]


class TestBuiltinDiscovery:
    """The builtin package finds its tool modules itself — adding a module
    is enough, there is no import list to update."""

    def test_every_tool_module_is_loaded(self):
        loaded = {
            module.__name__.rsplit(".", 1)[-1]
            for module in load_builtin_tools()
        }
        root = Path(builtin.__file__).parent
        on_disk: set[str] = set()
        for path in root.iterdir():
            if path.is_dir() and (path / "__init__.py").is_file():
                name = path.name
            elif path.is_file() and path.suffix == ".py":
                name = path.stem
            else:
                continue
            if name != "__init__" and not name.startswith("_"):
                on_disk.add(name)
        assert loaded == on_disk

    def test_private_modules_are_skipped(self):
        """Helpers such as ``_names`` are imported by their callers, not
        discovered as tool definitions."""
        loaded = {
            module.__name__.rsplit(".", 1)[-1]
            for module in load_builtin_tools()
        }
        assert "_names" not in loaded

    def test_loading_again_neither_registers_nor_reorders(self):
        before = [tool.name for tool in TOOL_CATALOG.list_all()]
        load_builtin_tools()
        assert [tool.name for tool in TOOL_CATALOG.list_all()] == before


# ---------------------------------------------------------------------------
# The execution-state contract
# ---------------------------------------------------------------------------


def test_every_catalog_tool_accepts_the_agent_state_keyword():
    """A tool that acts on the turn receives the turn state uniformly;
    the signature keeps a future tool from forgetting the contract."""
    for tool in TOOL_CATALOG.list_all():
        parameters = inspect.signature(tool.execute).parameters
        assert "agent_state" in parameters, tool.name
        agent_state = parameters["agent_state"]
        assert agent_state.kind is inspect.Parameter.KEYWORD_ONLY, tool.name
        assert agent_state.default is None, tool.name


def test_the_permission_choice_contract_matches_the_gate_rows():
    """A tool offering the run-automatic row accepts the mode keyword
    the loop injects; no other tool does."""
    for tool in TOOL_CATALOG.list_all():
        try:
            choices = tool._prompt_choices()
        except QuestionValidationError:
            # An ask-user tool's promise needs its call's questions; it
            # never offers approval rows.
            choices = None
        offers_auto = (
            choices is not None
            and choices.type is ChoiceType.SINGLE
            and any(
                isinstance(row, PromptChoice)
                and row.level is ChoiceLevel.APPROVE_AUTO
                for row in choices.data
            )
        )
        parameters = inspect.signature(tool.execute).parameters
        if offers_auto:
            assert "permission_mode" in parameters, tool.name
            param = parameters["permission_mode"]
            assert param.kind is inspect.Parameter.KEYWORD_ONLY, tool.name
            assert param.default is None, tool.name
        else:
            assert "permission_mode" not in parameters, tool.name


def test_importing_the_tools_does_not_import_the_agent_package():
    """``tools`` must not import ``agent`` at runtime — the loop state is
    a TYPE_CHECKING annotation, and the dependency direction is
    agent -> tools alone."""
    result = subprocess.run(
        [
            sys.executable, "-c",
            "import sys; import toddler.tools; "
            "assert 'toddler.agent' not in sys.modules",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
