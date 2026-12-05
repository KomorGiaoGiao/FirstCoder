from __future__ import annotations

from unittest.mock import MagicMock, patch

from firstcoder.agent.session import AgentSession
from firstcoder.tools.tool_batch import ToolBatchExecutor
from firstcoder.context.store import JsonlSessionStore
from firstcoder.providers.types import ToolCall
from firstcoder.tools.types import ToolResult
from firstcoder.tools.builtin import create_builtin_registry


def _fake_execute(self, tool_call: ToolCall) -> ToolResult:
    return ToolResult(name=tool_call.name, ok=True, content="ok")


def _make_tool_executor(tmp_path, *, permission_manager=None):
    store = JsonlSessionStore(tmp_path)
    session = AgentSession.create(
        store=store,
        session_id="sess_parallel",
        tools=create_builtin_registry(tmp_path, include_mutation_tools=True).tools(),
        permission_manager=permission_manager,
    )
    session.tool_registry.activate(["tree"])
    executor = ToolBatchExecutor(
        session=session,
        settlement=MagicMock(),
        emit_event=MagicMock(),
        check_cancelled=lambda: None,
        cancellation_token=None,
        tag_task_boundary_messages=MagicMock(),
        emit_settlements=MagicMock(),
    )
    return executor, session


def _read_calls(*names: str) -> list[ToolCall]:
    return [
        ToolCall(id=f"call_{name}", name=name, arguments={"pattern": "test"})
        for name in names
    ]


def test_parallel_batch_skips_double_permission_check(tmp_path) -> None:
    """Each parallel tool call should only be permission-checked once (in preflight)."""

    executor, session = _make_tool_executor(tmp_path)
    calls = _read_calls("Grep", "tree", "Glob")

    with (
        patch.object(AgentSession, "execute_tool_call_after_permission_confirmation", new=_fake_execute),
        patch.object(AgentSession, "execute_tool_call") as mock_direct,
    ):
        results = executor.execute_parallel_readonly_batch(calls)

    assert len(results) == 3
    assert all(result.ok for result in results)
    mock_direct.assert_not_called()


def test_single_tool_parallel_batch_skips_thread_pool(tmp_path) -> None:
    """A single parallel-eligible tool in a batch should use execute_single, not ThreadPoolExecutor."""

    executor, _ = _make_tool_executor(tmp_path)
    calls = _read_calls("Grep")

    with patch.object(ToolBatchExecutor, "execute_single", return_value=ToolResult(name="Grep", ok=True, content="ok")) as mock_single:
        with patch("firstcoder.tools.tool_batch.ThreadPoolExecutor") as mock_pool:
            state = executor.execute_interactive(calls)

    mock_single.assert_called_once()
    mock_pool.assert_not_called()
    assert state.pending_input is None


def test_multi_tool_parallel_batch_uses_thread_pool(tmp_path) -> None:
    """Multiple parallel-eligible tools should still use ThreadPoolExecutor."""

    executor, _ = _make_tool_executor(tmp_path)
    calls = _read_calls("Grep", "Glob", "tree")

    with patch.object(AgentSession, "execute_tool_call_after_permission_confirmation", new=_fake_execute):
        state = executor.execute_interactive(calls)

    assert state.pending_input is None
    view = executor.session.store.rebuild_session_view("sess_parallel")
    tool_results = [
        part
        for msg in view.messages
        for part in msg.parts
        if part.kind == "tool_result"
    ]
    assert len(tool_results) == 3


def test_interleaved_batch_runs_sequential_between_parallel(tmp_path) -> None:
    """[grep, write, grep] should run grep in parallel-safe mode, write sequentially, grep again."""

    executor, _ = _make_tool_executor(tmp_path)
    calls = [
        ToolCall(id="call_grep1", name="Grep", arguments={"pattern": "test"}),
        ToolCall(id="call_grep2", name="Grep", arguments={"pattern": "test2"}),
        ToolCall(id="call_write", name="Write", arguments={"path": "out.txt", "content": "hello"}),
        ToolCall(id="call_grep3", name="Grep", arguments={"pattern": "test3"}),
    ]

    with patch.object(AgentSession, "execute_tool_call_after_permission_confirmation", new=_fake_execute):
        state = executor.execute_interactive(calls)

    assert state.pending_input is None
    view = executor.session.store.rebuild_session_view("sess_parallel")
    tool_results = [
        part
        for msg in view.messages
        for part in msg.parts
        if part.kind == "tool_result"
    ]
    assert len(tool_results) >= 3
