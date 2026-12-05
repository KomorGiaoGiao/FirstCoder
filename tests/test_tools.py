"""工具层 registry 和通用行为测试。"""

from __future__ import annotations

import pytest

from firstcoder.agent.processes import ProcessManager
from firstcoder.agent.runtime_capabilities import (
    AgentRuntimeCapabilities,
    benchmark_task_is_complex,
)
from firstcoder.providers.types import ToolDefinition
from firstcoder.tools import ToolRegistry, create_builtin_registry
from firstcoder.tools.edit import create_edit_tool
from firstcoder.tools.fetch import create_fetch_tool
from firstcoder.tools.glob import create_glob_tool
from firstcoder.tools.grep import create_grep_tool
from firstcoder.tools.ls import create_ls_tool
from firstcoder.tools.tree import create_tree_tool
from firstcoder.tools.view import create_view_tool
from firstcoder.tools.write import create_write_tool
from firstcoder.tools.delete import create_delete_tool
from firstcoder.tools.apply_patch import create_apply_patch_tool
from firstcoder.tools.diagnostics import create_diagnostics_tool
from firstcoder.tools.python_exec import create_python_exec_tool
from firstcoder.tools.shell import create_shell_tool
from firstcoder.tools.task_boundary import create_task_boundary_tool
from firstcoder.tools.think import create_think_tool
from firstcoder.tools.read_multi import create_read_multi_tool
from firstcoder.tools.ask_user import create_ask_user_tool
from firstcoder.tools.session_registry import create_session_tool_registry
from firstcoder.tools.task_create import create_task_create_tool
from firstcoder.tools.task_list import create_task_list_tool
from firstcoder.tools.task_revise import create_task_revise_tool
from firstcoder.tools.task_update import create_task_update_tool
from firstcoder.tools.types import Tool, make_text_result
from firstcoder.tools.git_log import create_git_log_tool
from firstcoder.tools.git_diff import create_git_diff_tool
from firstcoder.tools.git_status import create_git_status_tool
from firstcoder.tools.web_search import create_web_search_tool


def test_builtin_tool_descriptions_are_agent_facing_english(tmp_path):
    registry = create_builtin_registry(
        tmp_path,
        include_mutation_tools=True,
        include_execution_tools=True,
        include_network_tools=True,
    )
    descriptions = {definition.name: definition.description for definition in registry.definitions()}

    assert descriptions["Read"].startswith("Read a UTF-8 text file")
    assert "Use this instead of shell commands like cat" in descriptions["Read"]
    assert descriptions["Grep"].startswith("Search file contents")
    assert "literal text" in descriptions["Grep"]
    assert "apply_patch" not in descriptions
    assert "prefer Edit" in descriptions["Write"]
    assert descriptions["Bash"].startswith("Run a shell command")
    assert "Prefer dedicated tools" in descriptions["Bash"]
    assert "evidence returned to the model" in descriptions["diagnostics"]


def test_builtin_registry_contains_read_only_tools(tmp_path):
    registry = create_builtin_registry(tmp_path)

    assert registry.names() == ['ListDir', 'Read', 'Grep', 'Glob', 'tree', 'git_status', 'git_diff', 'git_log', 'diagnostics', 'think', 'read_multi', 'ask_user', 'ToolSearch']
    assert [definition.name for definition in registry.definitions()] == [name for name in registry.names() if name not in {"tree", "git_log", "read_multi"}]
    assert [tool.name for tool in registry.tools()] == registry.names()


def test_builtin_registry_can_hide_ask_user_for_noninteractive_runs(tmp_path):
    registry = create_builtin_registry(tmp_path, include_ask_user=False)

    assert "ask_user" not in registry.names()
    assert registry.names() == ['ListDir', 'Read', 'Grep', 'Glob', 'tree', 'git_status', 'git_diff', 'git_log', 'diagnostics', 'think', 'read_multi', 'ToolSearch']


def test_each_tool_has_its_own_module():
    assert create_ls_tool.__module__ == "firstcoder.tools.ls"
    assert create_view_tool.__module__ == "firstcoder.tools.view"
    assert create_grep_tool.__module__ == "firstcoder.tools.grep"
    assert create_glob_tool.__module__ == "firstcoder.tools.glob"
    assert create_tree_tool.__module__ == "firstcoder.tools.tree"
    assert create_git_status_tool.__module__ == "firstcoder.tools.git_status"
    assert create_git_diff_tool.__module__ == "firstcoder.tools.git_diff"
    assert create_write_tool.__module__ == "firstcoder.tools.write"
    assert create_edit_tool.__module__ == "firstcoder.tools.edit"
    assert create_delete_tool.__module__ == "firstcoder.tools.delete"
    assert create_fetch_tool.__module__ == "firstcoder.tools.fetch"
    assert create_web_search_tool.__module__ == "firstcoder.tools.web_search"
    assert create_apply_patch_tool.__module__ == "firstcoder.tools.apply_patch"
    assert create_diagnostics_tool.__module__ == "firstcoder.tools.diagnostics"
    assert create_python_exec_tool.__module__ == "firstcoder.tools.python_exec"
    assert create_shell_tool.__module__ == "firstcoder.tools.shell"
    assert create_task_boundary_tool.__module__ == "firstcoder.tools.task_boundary"
    assert create_think_tool.__module__ == "firstcoder.tools.think"
    assert create_read_multi_tool.__module__ == "firstcoder.tools.read_multi"
    assert create_ask_user_tool.__module__ == "firstcoder.tools.ask_user"
    assert create_task_create_tool.__module__ == "firstcoder.tools.task_create"
    assert create_task_update_tool.__module__ == "firstcoder.tools.task_update"
    assert create_task_revise_tool.__module__ == "firstcoder.tools.task_revise"
    assert create_task_list_tool.__module__ == "firstcoder.tools.task_list"
    assert create_git_log_tool.__module__ == "firstcoder.tools.git_log"


def test_builtin_registry_can_include_mutation_tools_when_explicitly_enabled(tmp_path):
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    assert registry.names() == ['ListDir', 'Read', 'Grep', 'Glob', 'tree', 'git_status', 'git_diff', 'git_log', 'diagnostics', 'think', 'read_multi', 'ask_user', 'Write', 'Edit', 'ToolSearch']


def test_builtin_registry_can_include_network_tools_when_explicitly_enabled(tmp_path):
    registry = create_builtin_registry(tmp_path, include_network_tools=True)

    assert registry.names() == ['ListDir', 'Read', 'Grep', 'Glob', 'tree', 'git_status', 'git_diff', 'git_log', 'diagnostics', 'think', 'read_multi', 'ask_user', 'fetch', 'web_search', 'ToolSearch']


def test_builtin_registry_can_keep_fetch_while_hiding_web_search(tmp_path):
    registry = create_builtin_registry(
        tmp_path,
        include_network_tools=True,
        include_web_search=False,
    )

    assert "fetch" in registry.names()
    assert "web_search" not in registry.names()


def test_builtin_registry_can_include_execution_tools_when_explicitly_enabled(tmp_path):
    registry = create_builtin_registry(tmp_path, include_execution_tools=True)

    assert registry.names() == ['ListDir', 'Read', 'Grep', 'Glob', 'tree', 'git_status', 'git_diff', 'git_log', 'diagnostics', 'think', 'read_multi', 'ask_user', 'Bash', 'ToolSearch']


def test_builtin_registry_includes_process_tools_when_manager_is_supplied(tmp_path):
    manager = ProcessManager(log_root=tmp_path / ".firstcoder" / "processes")
    registry = create_builtin_registry(
        tmp_path,
        include_execution_tools=True,
        process_manager=manager,
    )

    assert registry.names()[-6:] == ['Bash', 'process_start', 'process_status', 'process_logs', 'process_stop', 'ToolSearch']


@pytest.mark.parametrize(
    ("task", "complex_task"),
    [
        ("Change the title in README.md and verify it.", False),
        ("1. Configure the server\n2. Start the daemon\n3. Verify SSH readiness", True),
        ("Compile the repository and fix the integration tests.", True),
    ],
)
def test_benchmark_runtime_capabilities_route_simple_and_complex_tasks(
    task: str,
    complex_task: bool,
) -> None:
    capabilities = AgentRuntimeCapabilities.benchmark(task)

    assert benchmark_task_is_complex(task) is complex_task
    assert capabilities.allow_user_input is False
    assert capabilities.expose_think_tool is False
    assert capabilities.expose_web_search_tool is False
    assert capabilities.enable_delegate_tool is complex_task
    assert capabilities.expose_planning_tools is complex_task
    assert capabilities.enable_process_tools is True
    assert "fetch" in capabilities.background_tool_names
    assert "web_search" not in capabilities.background_tool_names


def test_builtin_tool_definitions_are_generated_from_function_signatures(tmp_path):
    registry = create_builtin_registry(tmp_path)
    definitions = {definition.name: definition for definition in registry.definitions()}

    assert definitions["Read"].parameters == {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "offset": {"type": "integer"},
            "limit": {"type": "integer"},
        },
        "required": ["path"],
        "additionalProperties": False,
    }
    assert definitions["Grep"].parameters["required"] == ["pattern"]
    assert definitions["Glob"].parameters["required"] == ["pattern"]


def test_registry_returns_error_for_unknown_tool():
    registry = ToolRegistry()

    result = registry.execute("missing_tool", {})

    assert result.ok is False
    assert result.error.startswith("未知工具：missing_tool")


@pytest.mark.parametrize(
    ("arguments", "expected_fragment"),
    [
        ({}, "缺少必需参数: path"),
        ({"path": "README.md", "cwd": "/tmp"}, "不支持的参数: cwd"),
        ({"path": 42}, "参数 path 类型错误"),
    ],
)
def test_registry_validates_tool_arguments_before_execution(arguments, expected_fragment):
    calls = []

    def execute(path: str):
        calls.append(path)
        return make_text_result("read", path)

    registry = ToolRegistry(
        [
            Tool.from_function(
                definition=ToolDefinition(
                    name="read",
                    description="read",
                    parameters={
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                ),
                function=execute,
            )
        ]
    )

    result = registry.execute("read", arguments)

    assert result.ok is False
    assert expected_fragment in result.error
    assert calls == []


def test_session_registry_adds_four_authoritative_task_plan_tools(tmp_path):
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.context.writer import SessionEventWriter

    store = JsonlSessionStore(tmp_path)
    writer = SessionEventWriter(store=store, session_id="sess_plan")
    registry = create_session_tool_registry(
        session_id="sess_plan",
        archive_root=tmp_path,
        store=store,
        writer=writer,
    )

    for name in ("task_create", "task_update", "task_revise", "task_list", "load_skill"):
        assert name in registry.names()
    descriptions = {definition.name: definition.description for definition in registry.definitions()}
    assert "stable task ID" in descriptions["task_update"]
    assert "wording" in descriptions["task_revise"]


@pytest.mark.parametrize(
    "reserved_name",
    ["task_create", "task_update", "task_revise", "task_list", "retrieve_archive", "load_skill"],
)
def test_session_registry_rejects_supplied_task_plan_tool_override(
    tmp_path,
    reserved_name: str,
) -> None:
    supplied = Tool.from_function(
        definition=ToolDefinition(
            name=reserved_name,
            description="fake",
            parameters={"type": "object", "properties": {}},
        ),
        function=lambda: make_text_result(reserved_name, "fake"),
    )

    with pytest.raises(ValueError, match="reserved"):
        create_session_tool_registry(
            session_id="sess_plan",
            tools=[supplied],
            archive_root=tmp_path,
        )
