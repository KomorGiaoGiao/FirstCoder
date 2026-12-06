from types import SimpleNamespace

from firstcoder.app.goal_commands import GoalCommandHandler
from firstcoder.app.runtime import AgentChatRunner, CurrentSessionState
from firstcoder.agent.session import AgentSession
from firstcoder.context.store import JsonlSessionStore


def test_goal_command_controls_do_not_invoke_model_and_start_uses_chat_worker(tmp_path):
    session = AgentSession.create(store=JsonlSessionStore(tmp_path), session_id="goal_commands", agents_md="")
    handler = GoalCommandHandler(session=session, runner=SimpleNamespace(is_running=False))
    assert handler.handle("/goal Fix it").action == {"type": "submit_chat", "text": "/goal Fix it"}
    assert handler.handle("/goal resume").action["text"] == "/goal resume"
    assert "No goal" in handler.handle("/goal status").output
    assert handler.handle("/goal pause").action is None
    assert handler.handle("/goal clear").output == "Goal cleared."
    assert not handler.handle("/goals").handled


def test_running_goal_can_be_cancelled_but_new_goals_are_not_queued_as_guidance(tmp_path):
    session = AgentSession.create(store=JsonlSessionStore(tmp_path), session_id="goal_commands", agents_md="")
    runner = AgentChatRunner(current_session=CurrentSessionState(session), provider=None)
    token = runner._begin_cancellable_turn()
    handler = GoalCommandHandler(session=session, runner=runner)
    assert handler.handle("/goal New objective").action is None
    assert not token.is_cancelled
    assert "requested" in handler.handle("/goal pause").output
    assert token.is_cancelled
