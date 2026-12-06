import anyio
import pytest
from firstcoder.tools.registry import ToolRegistry
from firstcoder.tools.types import Tool, ToolContext, make_text_result


def make_tool(name="Read", capability="read", **metadata):
    async def handler(args, ctx):
        return make_text_result(name, args["path"])
    return Tool(name, "读取文件", {"type": "object", "properties": {"path": {"type": "string"}},
                              "required": ["path"], "additionalProperties": False},
                capability, handler, **metadata)


def test_async_context_dispatch():
    registry = ToolRegistry([make_tool()])
    result = anyio.run(registry.dispatch, "Read", {"path": "a.py"}, ToolContext())
    assert result.ok and result.content == "a.py"


def test_unknown_tool_suggests_without_running_alias():
    registry = ToolRegistry([make_tool("Bash", "exec")])
    result = registry.execute("python3_exec", {})
    assert not result.ok and "Bash" in result.error


def test_deferred_activation_and_plan_mode():
    registry = ToolRegistry([make_tool(), make_tool("ExtraRead", should_defer=True), make_tool("Write", "write")])
    assert [d.name for d in registry.definitions(mode="plan")] == ["Read"]
    assert not registry.execute("ExtraRead", {"path": "x"}).ok
    assert "ExtraRead" in registry.search_and_activate("ExtraRead")
    assert [d.name for d in registry.definitions(mode="plan")] == ["Read", "ExtraRead"]


@pytest.mark.parametrize("arguments", [{}, {"path": 4}, {"path": "a", "cwd": "/tmp"}])
def test_bad_arguments_never_reach_handler(arguments):
    assert not ToolRegistry([make_tool()]).execute("Read", arguments).ok


def test_builtin_surface_has_only_canonical_core_tools(tmp_path):
    from firstcoder.tools.builtin import create_builtin_registry
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True, include_execution_tools=True)
    names = {d.name for d in registry.definitions()}
    assert {"Read", "Write", "Edit", "Glob", "Grep", "ListDir", "Bash", "ToolSearch"} <= names
    assert not {"view", "ls", "shell", "python_exec", "apply_patch", "delete"} & names
    assert "tree" not in names
    assert registry.execute("ToolSearch", {"query": "tree"}).ok
    assert "tree" in {d.name for d in registry.definitions()}


def test_effect_call_is_journaled_and_not_replayed_after_resume(tmp_path):
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall
    calls = []
    async def effect(args, context):
        calls.append(context.call_id)
        return make_text_result("Effect", "done")
    tool = Tool("Effect", "effect", {"type": "object"}, "write", effect, persistent_effect=True)
    store = JsonlSessionStore(tmp_path)
    session = AgentSession.create(store=store, session_id="effects", tools=[tool])
    call = ToolCall("effect_1", "Effect", {})
    assert session.execute_tool_call(call).ok
    resumed = AgentSession.resume(store=store, session_id="effects", tools=[tool])
    assert resumed.execute_tool_call(call).ok
    assert calls == ["effect_1"]
    kinds = [e.type for e in store.list_events("effects")]
    assert kinds.count("tool_execution_intent") == kinds.count("tool_execution_finished") == 1


def test_invalid_arguments_do_not_ask_permission_or_write_intent(tmp_path):
    from unittest.mock import Mock
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall
    from firstcoder.tools.write import create_write_tool
    store = JsonlSessionStore(tmp_path / "state")
    session = AgentSession.create(store=store, session_id="invalid", tools=[create_write_tool(tmp_path)])
    session.tool_registry.permission_manager = Mock()
    assert not session.execute_tool_call(ToolCall("bad", "Write", {"path": 42})).ok
    session.tool_registry.permission_manager.preflight.assert_not_called()
    assert "tool_execution_intent" not in [e.type for e in store.list_events("invalid")]


@pytest.mark.parametrize(("name", "arguments"), [
    ("write", {"path": "a.txt", "content": "retired"}),
    ("python_exec", {"code": "print('retired')"}),
    ("apply_patch", {"patch": "*** Begin Patch\n*** Add File: a.txt\n+retired\n*** End Patch"}),
    ("delete", {"path": "a.txt"}),
])
def test_resume_does_not_restore_retired_tool_calls(tmp_path, name, arguments):
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall, ChatResponse
    from firstcoder.tools.builtin import create_builtin_registry
    store = JsonlSessionStore(tmp_path / "state")
    tools = create_builtin_registry(tmp_path, include_mutation_tools=True, include_execution_tools=True).tools()
    session = AgentSession.from_project(store=store, session_id="retired", project_root=tmp_path, tools=tools)
    session.append_user_message("write")
    call = ToolCall("retired_call", name, arguments)
    session.append_assistant_response(ChatResponse(provider="fake", model="fake", content="", tool_calls=[call]))

    assert session.restore_pending_permission_execution() is None
    assert not session.execute_tool_call(call).ok
    assert not (tmp_path / "a.txt").exists()


def test_resume_restores_canonical_pending_call_without_translation(tmp_path):
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall, ChatResponse
    from firstcoder.tools.write import create_write_tool
    store = JsonlSessionStore(tmp_path / "state")
    session = AgentSession.from_project(store=store, session_id="current", project_root=tmp_path, tools=[create_write_tool(tmp_path)])
    session.append_user_message("write")
    session.append_assistant_response(ChatResponse(provider="fake", model="fake", content="",
        tool_calls=[ToolCall("write_1", "Write", {"path": "a.txt", "content": "current"})]))
    pending = session.restore_pending_permission_execution()
    assert pending.tool_call.name == "Write"
    assert not (tmp_path / "a.txt").exists()
    result = session.execute_tool_call_after_permission_confirmation(pending.tool_call)
    session.append_tool_result(tool_call=pending.tool_call, result=result)
    assert (tmp_path / "a.txt").read_text() == "current"
    message = session.rebuild_view().messages[-1]
    assert message.parts[0].metadata["tool_name"] == "Write"


def test_plan_dispatch_rejects_effect_even_after_activation():
    registry = ToolRegistry([make_tool("Write", "write", should_defer=True)])
    registry.activate(["Write"])
    result = anyio.run(registry.dispatch, "Write", {"path": "x"}, ToolContext(mode="plan"))
    assert not result.ok and "plan" in result.error


def test_unfinished_effect_intent_never_replays(tmp_path):
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.identity import stable_json_hash
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall
    calls = []
    async def effect(args, context):
        calls.append(context.call_id)
        return make_text_result("Effect", "done")
    tool = Tool("Effect", "effect", {"type": "object"}, "write", effect, persistent_effect=True)
    store = JsonlSessionStore(tmp_path)
    session = AgentSession.create(store=store, session_id="unfinished", tools=[tool])
    session.writer.append_event("tool_execution_intent", {
        "tool_call_id": "effect_1", "tool_name": "Effect", "arguments": {},
        "fingerprint": stable_json_hash({"name": "Effect", "arguments": {}}),
    })
    resumed = AgentSession.resume(store=store, session_id="unfinished", tools=[tool])
    result = resumed.execute_tool_call(ToolCall("effect_1", "Effect", {}))
    assert not result.ok and result.data["execution_outcome"] == "unknown"
    assert calls == []


def test_reused_effect_id_cannot_change_arguments(tmp_path):
    from firstcoder.agent.session import AgentSession
    from firstcoder.context.store import JsonlSessionStore
    from firstcoder.providers.types import ToolCall
    session = AgentSession.create(store=JsonlSessionStore(tmp_path), session_id="conflict",
                                  tools=[make_tool("Write", "write", persistent_effect=True)])
    assert session.execute_tool_call(ToolCall("same", "Write", {"path": "a"})).ok
    result = session.execute_tool_call(ToolCall("same", "Write", {"path": "b"}))
    assert not result.ok and "ID" in result.error
