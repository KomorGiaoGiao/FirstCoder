from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from firstcoder.agent.loop import AgentLoop
from firstcoder.agent.session import AgentSession
from firstcoder.context.manager import ContextWindowTrigger
from firstcoder.context.store import JsonlSessionStore
from firstcoder.planning.projection import ready_task_ids
from firstcoder.providers.base import ChatProvider
from firstcoder.providers.types import ChatRequest, ChatResponse, ChatStreamEvent, ToolCall
from firstcoder.tools.view import create_view_tool
from firstcoder.agent.loop_limits import AgentLoopLimits
from firstcoder.context.manager import ContextWindowManager
from firstcoder.planning.service import TaskPlanService
from firstcoder.planning.reducer import TaskPlanCommandError
from firstcoder.runtime.cancellation import CancellationToken


def response(content: str | dict, *, calls=()) -> ChatResponse:
    return ChatResponse(provider="fake", model="model", content=json.dumps(content) if isinstance(content, dict) else content,
                        tool_calls=list(calls), finish_reason="tool_calls" if calls else "stop")


def plan(*, cyclic=False) -> dict:
    return {"tasks": [
        {"id": "inspect", "content": "Inspect the implementation", "depends_on": ["fix"] if cyclic else [],
         "acceptance_criteria": ["Identify the implementation and its current behavior"], "verification": ["Read implementation.txt"]},
        {"id": "fix", "content": "Fix the observed behavior", "depends_on": ["inspect"],
         "acceptance_criteria": ["The observed defect is fixed"], "verification": ["Run the relevant checks"]},
    ]}


def verdict(task_id="inspect", decision="candidate_complete", evidence="Read implementation.txt:1 and checked the actual behavior", next_step="Advance to the next ready task", blocker_key="") -> dict:
    return dict(task_id=task_id, decision=decision, evidence=evidence, next_step=next_step, blocker_key=blocker_key)


@dataclass
class Provider(ChatProvider):
    responses: list[ChatResponse]
    requests: list[ChatRequest] = field(default_factory=list)
    name = "fake"
    model = "model"

    def complete(self, request):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("Unexpected provider request")
        return self.responses.pop(0)

    async def astream(self, request):
        result = self.complete(request)
        if result.content:
            yield ChatStreamEvent(kind="text_delta", text=result.content)
        yield ChatStreamEvent(kind="message_completed", response=result)


class Compactor:
    def __init__(self, session, *, fail=False):
        self.session = session
        self.fail = fail
        self.switches = []

    def compact_if_needed(self, request):
        if request.trigger == ContextWindowTrigger.TASK_HASH_CHANGED:
            self.switches.append(request)
            assert any(task.status == "completed" for task in request.view.task_plan.tasks)
        return SimpleNamespace(status="failed" if self.fail else "success", reason="test", view=request.view)


def setup(tmp_path, responses, **kwargs):
    store = JsonlSessionStore(tmp_path / "data")
    session = AgentSession.create(store=store, session_id="goal_test", agents_md="")
    provider = Provider(responses)
    compactor = Compactor(session)
    loop = AgentLoop(session=session, provider=provider, context_manager=compactor, **kwargs)
    return session, provider, compactor, loop


def test_goal_runs_dag_with_independent_evaluation_and_switch_after_each_pass(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspection evidence"), response(verdict()),
                                                        response("Fix evidence"), response(verdict("fix"))])
    result = loop._run_user_turn_sync("/goal Fix the observed defect")
    graph = session.rebuild_view().task_plan
    assert graph is not None, "The planner must create a canonical DAG"
    assert graph.mode == "dag"
    assert [task.status for task in graph.tasks] == ["completed", "completed"]
    assert len(compactor.switches) == 2
    assert compactor.switches[0].view.task_plan.tasks[1].status == "pending"
    assert "Inspection evidence" in json.dumps([m.content for m in provider.requests[2].messages])
    assert provider.requests[2].messages[0].content != provider.requests[1].messages[0].content
    assert "complete" in result.content.lower()
    assert session.rebuild_view().metadata["goal"]["status"] == "complete"


def test_benchmark_entry_runs_goal_with_independent_evaluation_and_compaction(tmp_path, monkeypatch):
    import firstcoder.cli as cli
    from firstcoder.agent.runtime_capabilities import AgentRuntimeCapabilities

    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspection evidence"),
        response(verdict()), response("Fix evidence"), response(verdict("fix"))],
        runtime_capabilities=AgentRuntimeCapabilities.benchmark("Fix the observed defect"))
    app = SimpleNamespace(
        current_session=SimpleNamespace(session=session, set_permission_mode=session.set_permission_mode),
        chat_runner=SimpleNamespace(run_user_turn=loop._run_user_turn_sync),
    )
    monkeypatch.setattr(cli, "create_cli_app", lambda config: app)
    output = cli.run_benchmark_turn(cli.CliConfig(project_root=tmp_path, data_root=tmp_path / "data",
        session_id=session.session_id, message="Fix the observed defect", benchmark=True))

    state = session.rebuild_view().metadata.get("goal")
    assert state is not None, "Benchmark tasks must enter the Goal planner automatically"
    assert state["objective"] == "Fix the observed defect" and state["status"] == "complete"
    assert all(task.status == "completed" for task in session.rebuild_view().task_plan.tasks)
    assert len(provider.requests) == 5 and len(compactor.switches) == 2
    assert "complete" in output.lower()


def test_benchmark_goal_roles_inherit_benchmark_rules_without_execution_history(tmp_path):
    session, provider, _, loop = setup(tmp_path, [response(plan()), response("Inspection evidence"),
        response(verdict()), response("Fix evidence"), response(verdict("fix"))])
    session.set_benchmark_task("Fix the observed defect")
    loop._run_user_turn_sync("/goal Fix the observed defect")

    for index in (0, 2, 4):
        request = provider.requests[index]
        instructions = "\n".join(message.content for message in request.messages if message.role == "system")
        assert "Do not inspect, modify, disable, delete, or weaken verifier files" in instructions
        assert not any(message.role in {"assistant", "tool"} for message in request.messages)
    assert json.loads(provider.requests[0].messages[-1].content)["objective"] == "Fix the observed defect"


def test_failed_evaluation_retries_same_node_without_switching(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt"),
        response(verdict(decision="continue", evidence="No implementation evidence", next_step="Read implementation.txt")),
        response("Inspected the real implementation"), response(verdict()), response("Fixed"), response(verdict("fix"))])
    loop._run_user_turn_sync("/goal Fix it")
    assert len(compactor.switches) == 2
    assert "Read implementation.txt" in provider.requests[3].messages[1].content or any("Read implementation.txt" in m.content for m in provider.requests[3].messages)
    events = session.store.list_events(session.session_id)
    decisions = [e.payload["decision"] for e in events if e.type == "goal_step_evaluated"]
    assert decisions == ["continue", "candidate_complete", "candidate_complete"]


def test_cyclic_planner_output_pauses_without_executing(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan(cyclic=True)), response(plan(cyclic=True))])
    result = loop._run_user_turn_sync("/goal Fix it")
    assert session.rebuild_view().task_plan is None
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert "paused" in result.content.lower()
    assert not compactor.switches


def test_compaction_failure_blocks_downstream_and_resume_does_not_rerun_accepted_node(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspected"), response(verdict())])
    compactor.fail = True
    loop._run_user_turn_sync("/goal Fix it")
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert [t.status for t in session.rebuild_view().task_plan.tasks] == ["completed", "pending"]

    resumed = AgentSession.resume(store=session.store, session_id=session.session_id, agents_md="")
    next_provider = Provider([response("Fixed after compaction"), response(verdict("fix"))])
    next_compactor = Compactor(resumed)
    AgentLoop(session=resumed, provider=next_provider, context_manager=next_compactor)._run_user_turn_sync("/goal resume")
    assert resumed.rebuild_view().metadata["goal"]["status"] == "complete"
    assert len(next_provider.requests) == 2
    assert len(next_compactor.switches) == 2


@pytest.mark.parametrize("streaming", [False, True])
def test_goal_main_model_cannot_complete_or_rewire_host_graph(tmp_path, streaming):
    import anyio
    call = ToolCall(id="forged", name="task_update", arguments={"expected_revision": 2, "updates": [{"id": "fix", "status": "completed"}]})
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("", calls=[call]), response("Inspection"),
                                                       response(verdict()), response("Fix"), response(verdict("fix"))])
    result = anyio.run(lambda: loop.run_user_turn("/goal Fix it", streaming=streaming))
    results = [p for m in session.rebuild_view().messages for p in m.parts if p.kind == "tool_result"]
    assert results and results[0].metadata["ok"] is False
    assert len(compactor.switches) == 2
    assert session.rebuild_view().metadata["goal"]["status"] == "complete"


@pytest.mark.parametrize("bad", ["not json", {"task_id": "wrong"}, verdict("fix"), verdict(decision="bogus"),
                                 verdict(decision=["continue"]), verdict(decision="blocked", blocker_key="")])
def test_invalid_verdict_pauses_without_completing_or_compacting(tmp_path, bad):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt"),
                                                       *[response(bad) for _ in range(3)]])
    loop._run_user_turn_sync("/goal Fix it")
    view = session.rebuild_view()
    state = view.metadata["goal"]
    assert state["status"] == "paused"
    assert "Evaluator output rejected after 3 attempts" in state["message"]
    assert state["rounds"] == state["step_rounds"] == 0
    assert not state["evidence"] and state["pending_switch"] is None
    assert [t.status for t in view.task_plan.tasks] == ["in_progress", "pending"]
    assert len(provider.requests) == 5
    assert not any(e.type in {"goal_step_evaluated", "goal_switch_completed"}
                   for e in session.store.list_events(session.session_id))
    assert not compactor.switches


@pytest.mark.parametrize("streaming", [False, True])
def test_invalid_evaluator_output_retries_same_evidence_before_switching(tmp_path, streaming):
    import anyio
    (tmp_path / "implementation.txt").write_text("actual implementation", encoding="utf-8")
    read = ToolCall(id="main-read", name="Read", arguments={"path": "implementation.txt"})
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("", calls=[read]),
        response("Inspection evidence"), response("not json"), response(verdict("fix")), response(verdict()),
        response("Fix evidence"), response(verdict("fix"))], tools=[create_view_tool(tmp_path)])
    complete = provider.complete

    def check_unaccepted(request):
        if 3 <= len(provider.requests) <= 5:
            state = session.rebuild_view().metadata["goal"]
            assert state["rounds"] == state["step_rounds"] == 0
            assert state["current_task_id"] == "inspect" and not state["evidence"]
            assert state["pending_switch"] is None and not compactor.switches
        return complete(request)

    provider.complete = check_unaccepted
    anyio.run(lambda: loop.run_user_turn("/goal Fix it", streaming=streaming))
    inputs = [json.loads(request.messages[1].content) for request in provider.requests[3:6]]
    errors = [item.pop("format_error", "") for item in inputs]
    assert errors[0] == ""
    assert "valid JSON" in errors[1]
    assert "task_id does not match" in errors[2]
    assert inputs[0] == inputs[1] == inputs[2]
    assert "Inspection evidence" in json.dumps(inputs[0]["execution"])
    assert "actual implementation" in json.dumps(inputs[0]["execution"])
    assert len(provider.requests) == 8
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "complete" and state["rounds"] == 2
    assert len(compactor.switches) == 2
    assert len([e for e in session.store.list_events(session.session_id) if e.type == "goal_step_evaluated"]) == 2


@pytest.mark.parametrize("decision,count,key", [("continue", 2, ""), ("blocked", 3, "missing_credential")])
def test_repeated_evaluation_gap_or_blocker_pauses(tmp_path, decision, count, key):
    responses = [response(plan())]
    for _ in range(count):
        responses.extend([response("Attempt"), response(verdict(decision=decision, blocker_key=key))])
    session, provider, compactor, loop = setup(tmp_path, responses)
    loop._run_user_turn_sync("/goal Fix it")
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and state["step_rounds"] == count
    assert not compactor.switches


def test_independent_roles_can_read_actual_workspace(tmp_path):
    (tmp_path / "implementation.txt").write_text("actual implementation", encoding="utf-8")
    read = ToolCall(id="read", name="Read", arguments={"path": "implementation.txt"})
    session, provider, compactor, loop = setup(tmp_path, [response("", calls=[read]), response(plan()),
        response("Inspection"), response("", calls=[read]), response(verdict()), response("Fixed"), response(verdict("fix"))],
        tools=[create_view_tool(tmp_path)])
    loop._run_user_turn_sync("/goal Fix it")
    assert session.rebuild_view().metadata["goal"]["status"] == "complete"
    for index in (1, 4):
        assert "actual implementation" in provider.requests[index].messages[-1].content
        assert provider.requests[index].messages[-1].role == "tool"
    assert all(definition.name == "Read" for definition in provider.requests[0].tools)
    assert all("actual implementation" not in p.content for m in session.rebuild_view().messages for p in m.parts)


def test_evaluator_cannot_execute_write_tools(tmp_path):
    from firstcoder.tools.write import create_write_tool
    call = ToolCall(id="bad", name="Write", arguments={"path": "should_not_exist", "content": "bad"})
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt"), response("", calls=[call])],
                                               tools=[create_write_tool(tmp_path)])
    loop._run_user_turn_sync("/goal Fix it")
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert not (tmp_path / "should_not_exist").exists()
    assert not compactor.switches


def test_branching_dag_only_runs_ready_nodes_and_keeps_contract_after_switch(tmp_path):
    graph = plan()
    graph["tasks"][1]["depends_on"] = []
    graph["tasks"].append({"id": "verify", "content": "Verify both branches", "depends_on": ["inspect", "fix"],
                           "acceptance_criteria": ["Both branches work together"], "verification": ["Inspect both outputs"]})
    session, provider, compactor, loop = setup(tmp_path, [response(graph), response("Inspected"), response(verdict()),
        response("Fixed"), response(verdict("fix")), response("Verified"), response(verdict("verify"))])
    loop._run_user_turn_sync("/goal Fix it")
    assert len(compactor.switches) == 3
    assert [t.status for t in compactor.switches[1].view.task_plan.tasks] == ["completed", "completed", "pending"]
    instruction = next(m.content for m in provider.requests[5].messages if '"current_node"' in m.content)
    assert '"id": "verify"' in instruction and "Both branches work together" in instruction
    assert "Read implementation.txt:1" in instruction


def test_real_compaction_pipeline_runs_after_each_evaluation_pass(tmp_path):
    session, provider, _, loop = setup(tmp_path, [response(plan()), response("Inspected " * 1000), response(verdict()),
                                                response("Fixed"), response(verdict("fix"))])
    loop.context_manager = ContextWindowManager(store=session.store)
    loop._run_user_turn_sync("/goal Fix it")
    events = session.store.list_events(session.session_id)
    switches = [e for e in events if e.type == "task_boundary_observed" and e.payload["confirmation_reason"].startswith("goal_step_passed:")]
    compressions = [e for e in events if e.type == "compaction_completed" and e.payload["trigger"] == "task_hash_changed"]
    assert len(switches) == len(compressions) == 2
    assert session.rebuild_view().metadata["goal"]["status"] == "complete"
    assert compressions[0].payload["event"]["changed_parts"] > 0
    next_instruction = next(m.content for m in provider.requests[3].messages if '"current_node"' in m.content)
    assert '"id": "fix"' in next_instruction and "Read implementation.txt:1" in next_instruction


def test_provider_call_budget_includes_planner_and_evaluator(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt")],
                                               limits=AgentLoopLimits(max_provider_calls=2))
    result = loop._run_user_turn_sync("/goal Fix it")
    assert result.response.finish_reason == "provider_call_limit"
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert len(provider.requests) == 2 and not compactor.switches


@pytest.mark.parametrize("max_calls", [3, 4])
def test_evaluator_format_retries_respect_provider_call_budget(tmp_path, max_calls):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt"),
                                                       response("not json"), response("not json")],
                                               limits=AgentLoopLimits(max_provider_calls=max_calls))
    result = loop._run_user_turn_sync("/goal Fix it")
    assert result.response.finish_reason == "provider_call_limit"
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and state["rounds"] == 0
    assert len(provider.requests) == max_calls and not compactor.switches


@pytest.mark.parametrize("finish_reason", ["interrupted", "turn_timeout"])
def test_evaluator_format_retry_can_be_cancelled_or_timed_out(tmp_path, finish_reason):
    token = CancellationToken()
    now = [0]
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt"),
                                                       response("not json"), response("not json")],
        cancellation_token=token, clock=lambda: now[0], limits=AgentLoopLimits(max_turn_seconds=1))
    complete = provider.complete

    def stop_retry(request):
        result = complete(request)
        if len(provider.requests) == 4:
            if finish_reason == "interrupted":
                token.cancel()
            else:
                now[0] = 2
        return result

    provider.complete = stop_retry
    result = loop._run_user_turn_sync("/goal Fix it")
    assert result.response.finish_reason == finish_reason
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and state["rounds"] == 0 and not state["evidence"]
    assert len(provider.requests) == 4 and not compactor.switches


def test_cancellation_during_compaction_preserves_pending_switch(tmp_path):
    token = CancellationToken()
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspection"), response(verdict())], cancellation_token=token)
    compact = compactor.compact_if_needed
    def cancel(request):
        result = compact(request)
        if request.trigger == ContextWindowTrigger.TASK_HASH_CHANGED:
            token.cancel()
        return result
    compactor.compact_if_needed = cancel
    loop._run_user_turn_sync("/goal Fix it")
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and state["pending_switch"] == "inspect"
    assert [t.status for t in session.rebuild_view().task_plan.tasks] == ["completed", "pending"]
    assert len(provider.requests) == 3


def test_goal_graph_is_protected_at_service_boundary_and_clear_releases_it(tmp_path):
    session, provider, _, loop = setup(tmp_path, [response(plan()), response("Attempt"),
                                               *[response("malformed") for _ in range(3)]])
    loop._run_user_turn_sync("/goal Fix it")
    service = TaskPlanService(store=session.store, writer=session.writer)
    with pytest.raises(TaskPlanCommandError, match="controller owns"):
        service.update(expected_revision=service.current().revision, updates=[{"id": "fix", "status": "completed"}])
    count = len(provider.requests)
    assert "paused" in loop._run_user_turn_sync("/goal status").content
    loop._run_user_turn_sync("/goal clear")
    assert len(provider.requests) == count
    assert all(t.status == "cancelled" for t in service.current().tasks)


def test_new_goal_with_same_contract_starts_a_fresh_graph(tmp_path):
    responses = [response(plan()), response("Inspected"), response(verdict()), response("Fixed"), response(verdict("fix"))]
    session, provider, compactor, loop = setup(tmp_path, list(responses))
    loop._run_user_turn_sync("/goal Fix it")
    previous_id = session.rebuild_view().metadata["goal"]["id"]
    provider.responses.extend(responses)
    loop._run_user_turn_sync("/goal Do it again")
    assert len(compactor.switches) == 4
    assert session.rebuild_view().metadata["goal"]["id"] != previous_id


def test_plain_chat_does_not_invoke_goal_roles(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response("Hello")])
    assert loop._run_user_turn_sync("Hello").content == "Hello"
    assert len(provider.requests) == 1 and "goal" not in session.rebuild_view().metadata
    assert not compactor.switches


def test_ten_distinct_failed_evaluations_pause_current_node(tmp_path):
    responses = [response(plan())]
    for index in range(10):
        responses.extend([response(f"Attempt {index}"), response(verdict(decision="continue", evidence=f"Remaining gap {index}"))])
    session, provider, compactor, loop = setup(tmp_path, responses)
    loop._run_user_turn_sync("/goal Fix it")
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and state["step_rounds"] == 10
    assert not compactor.switches


def test_invalid_planner_can_repair_its_output(tmp_path):
    session, provider, _, loop = setup(tmp_path, [response("bad json"), response(plan()), response("Inspection"), response(verdict()),
                                                response("Fixed"), response(verdict("fix"))])
    loop._run_user_turn_sync("/goal Fix it")
    assert session.rebuild_view().metadata["goal"]["status"] == "complete"
    assert "valid JSON" in provider.requests[1].messages[1].content


def test_hidden_role_checks_turn_timeout_before_executing(tmp_path):
    now = [0]
    session, provider, compactor, loop = setup(tmp_path, [response(plan())], clock=lambda: now[0], limits=AgentLoopLimits(max_turn_seconds=1))
    complete = provider.complete
    def delayed(request):
        result = complete(request)
        now[0] = 2
        return result
    provider.complete = delayed
    result = loop._run_user_turn_sync("/goal Fix it")
    assert result.response.finish_reason == "turn_timeout"
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert session.rebuild_view().task_plan is None
    assert not compactor.switches


def test_cancelling_planner_does_not_create_graph(tmp_path):
    token = CancellationToken()
    session, provider, compactor, loop = setup(tmp_path, [response(plan())], cancellation_token=token)
    complete = provider.complete
    def cancelled(request):
        result = complete(request)
        token.cancel()
        return result
    provider.complete = cancelled
    result = loop._run_user_turn_sync("/goal Fix it")
    assert result.response.finish_reason == "interrupted"
    assert session.rebuild_view().metadata["goal"]["status"] == "paused"
    assert session.rebuild_view().task_plan is None


def test_evaluator_provider_error_pauses_goal_without_accepting_node(tmp_path):
    from firstcoder.providers.errors import ProviderError, ProviderErrorKind
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Attempt")])
    complete = provider.complete
    def fail_evaluation(request):
        if len(provider.requests) == 2:
            raise ProviderError(ProviderErrorKind.NETWORK_ERROR, "network unavailable")
        return complete(request)
    provider.complete = fail_evaluation
    with pytest.raises(ProviderError):
        loop._run_user_turn_sync("/goal Fix it")
    state = session.rebuild_view().metadata["goal"]
    assert state["status"] == "paused" and not state["evidence"]
    assert not compactor.switches


def test_resume_after_durable_compaction_marker_does_not_compact_that_node_again(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspection"), response(verdict())])
    append = session.writer.append_event
    def crash_after_marker(event_type, payload):
        result = append(event_type, payload)
        if event_type == "goal_switch_completed":
            raise RuntimeError("simulated interruption after durable marker")
        return result
    session.writer.append_event = crash_after_marker
    with pytest.raises(RuntimeError, match="durable marker"):
        loop._run_user_turn_sync("/goal Fix it")
    resumed = AgentSession.resume(store=session.store, session_id=session.session_id, agents_md="")
    next_compactor = Compactor(resumed)
    next_provider = Provider([response("Fixed"), response(verdict("fix"))])
    AgentLoop(session=resumed, provider=next_provider, context_manager=next_compactor)._run_user_turn_sync("/goal resume")
    assert resumed.rebuild_view().metadata["goal"]["status"] == "complete"
    assert len(next_compactor.switches) == 1


def test_goal_can_replace_a_completed_linear_plan(tmp_path):
    session, provider, compactor, loop = setup(tmp_path, [response(plan()), response("Inspection"), response(verdict()),
                                                        response("Fixed"), response(verdict("fix"))])
    service = TaskPlanService(store=session.store, writer=session.writer)
    service.create(mode="linear", expected_revision=0, tasks=[{"id": "old", "content": "Old task", "status": "completed"}])
    loop._run_user_turn_sync("/goal Fix it")
    assert service.current().mode == "dag" and len(compactor.switches) == 2
    assert [t.id for t in service.current().tasks] == ["inspect", "fix"]


def test_goal_roles_respect_selected_model_options_and_tool_capability(tmp_path):
    from firstcoder.providers.types import MainRequestOptions, ProviderCapabilities
    options = MainRequestOptions(temperature=0.2, extra_body={"reasoning_effort": "low"})
    session, provider, _, loop = setup(tmp_path, [response(plan()), response("Inspection"), response(verdict()),
                                                response("Fixed"), response(verdict("fix"))], request_options=options,
                                     tools=[create_view_tool(tmp_path)])
    provider.capabilities = ProviderCapabilities(supports_tools=False)
    loop._run_user_turn_sync("/goal Fix it")
    for request in provider.requests:
        assert request.temperature == 0.2
        assert request.extra_body == {"reasoning_effort": "low"}
        assert not request.tools
