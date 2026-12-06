"""Route explicit goal runs through the normal chat worker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from firstcoder.agent.goal_controller import GoalController
from firstcoder.app.commands import CommandResult
from firstcoder.planning.goal import GoalError


@dataclass(slots=True)
class GoalCommandHandler:
    session: Any
    runner: Any

    def handle(self, text: str) -> CommandResult:
        parts = text.strip().split(maxsplit=1)
        if not parts or parts[0] != "/goal":
            return CommandResult(handled=False)
        argument = parts[1].strip() if len(parts) == 2 else "status"
        session = getattr(self.session, "session", self.session)
        try:
            controller = GoalController(session=session)
            if argument == "status":
                return CommandResult(handled=True, output=controller.report())
            if self.runner.is_running:
                if argument == "pause":
                    self.runner.cancel_current_turn()
                    return CommandResult(handled=True, output="Goal pause requested.")
                return CommandResult(handled=True, output="The current turn is running. Use /goal pause before changing the goal.")
            if argument in {"pause", "clear"}:
                if session.pending_permission_execution is not None:
                    return CommandResult(handled=True, output="Resolve the pending tool permission before changing the goal.")
                return CommandResult(handled=True, output=controller.control(argument) or "")
            return CommandResult(handled=True, action={"type": "submit_chat", "text": text})
        except GoalError as error:
            return CommandResult(handled=True, output=f"Goal state error: {error}")
