"""Host-owned DAG scheduling with independent evaluations and a compaction barrier."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, replace
from uuid import uuid4

import anyio

from firstcoder.agent.goal_roles import EVALUATOR_PROMPT, PLANNER_PROMPT, GoalRoleRunner
from firstcoder.agent.session import AgentSession
from firstcoder.context.identity import stable_json_hash
from firstcoder.context.task_boundary import TaskBoundaryService
from firstcoder.planning.goal import GoalError, GoalState, GoalVerdict, parse_goal_plan
from firstcoder.planning.projection import ready_task_ids
from firstcoder.planning.service import TaskPlanService

GOAL_RESTRICTED_TOOLS = frozenset({"task_create", "task_update", "task_revise", "task_boundary", "delegate"})
EVALUATOR_MAX_ATTEMPTS = 3


class GoalController:
    def __init__(self, *, session: AgentSession, roles: GoalRoleRunner | None = None,
                 compact: Callable | None = None, check_running: Callable[[], None] = lambda: None) -> None:
        self.session = session
        self.roles = roles
        self.compact = compact
        self.check_running = check_running
        self.state = GoalState.from_dict(session.rebuild_view().metadata.get("goal"))

    @property
    def active(self) -> bool:
        return self.state is not None and self.state.status == "active"

    @property
    def owns_graph(self) -> bool:
        return self.state is not None and self.state.status in {"planning", "active", "paused"}

    def _service(self) -> TaskPlanService:
        return TaskPlanService(store=self.session.store, writer=self.session.writer, goal_id=self.state.id)

    def _save(self) -> None:
        self.session.writer.append_event("session_metadata_updated", {"goal": self.state.to_dict()})

    def pause(self, reason: str) -> str:
        if self.owns_graph:
            self.state.status = "paused"
            self.state.message = reason
            self._save()
        return self.report()

    def report(self) -> str:
        if self.state is None or self.state.status == "cleared":
            return "No goal. Usage: /goal <objective>"
        lines = [f"Goal {self.state.status}: {self.state.objective}"]
        if self.state.message:
            lines.append(self.state.message)
        graph = self.session.rebuild_view().task_plan
        if graph is not None:
            lines.extend(f"{task.id}: {task.status} (depends on: {', '.join(task.depends_on) or '-'})" for task in graph.tasks)
        return "\n".join(lines)

    def control(self, argument: str) -> str | None:
        if argument == "status":
            return self.report()
        if argument == "pause":
            return self.pause("Paused by user; /goal resume continues this node.")
        if argument == "clear":
            if self.owns_graph:
                service = self._service()
                graph = service.current()
                if graph:
                    service.update(expected_revision=graph.revision, updates=[{"id": t.id, "status": "cancelled"}
                                   for t in graph.tasks if t.status not in {"completed", "cancelled"}])
                self.state.status = "cleared"
                self._save()
            return "Goal cleared."
        return None

    async def prepare(self, content: str) -> str | None:
        parts = content.strip().split(maxsplit=1)
        if not parts or parts[0] != "/goal":
            return None
        argument = parts[1].strip() if len(parts) == 2 else "status"
        output = self.control(argument)
        if output is not None:
            return output
        if argument == "resume":
            if not self.owns_graph:
                return self.report()
            self.state.status = "active" if self.state.tasks else "planning"
            self.state.message = ""
            self.state.step_rounds = self.state.gap_count = self.state.blocker_count = 0
            self.state.gap_fingerprint = self.state.blocker_key = ""
            self._save()
        else:
            if len(argument) > 16_384:
                return "Goal objective must be at most 16384 characters."
            if self.owns_graph:
                return self.report() + "\nUse /goal resume or /goal clear before starting another goal."
            graph = self.session.rebuild_view().task_plan
            if graph and any(t.status not in {"completed", "cancelled"} for t in graph.tasks):
                return "Finish the current task plan before starting a goal."
            self.state = GoalState(id=uuid4().hex, objective=argument)
            self._save()
        try:
            if not self.state.tasks:
                await self._plan()
            if self.active:
                await self.advance()
        except GoalError as error:
            return self.pause(str(error))
        return None if self.active else self.report()

    async def _plan(self) -> None:
        if self.roles is None:
            raise GoalError("Goal role runner is unavailable")
        error_text = ""
        for _ in range(2):
            try:
                raw = await self.roles.run(PLANNER_PROMPT, {"objective": self.state.objective,
                    "project_instructions": self.session.agents_md, "format_error": error_text}, purpose="goal_planner")
                self.state.tasks = parse_goal_plan(raw)
                self._save()
                self._ensure_graph()
                self.state.status = "active"
                self._save()
                return
            except GoalError as error:
                error_text = str(error)
        raise GoalError(f"Planner output rejected: {error_text}")

    def _ensure_graph(self) -> None:
        service = self._service()
        graph = service.current()
        contracts = self.state.tasks
        if self.state.plan_revision is None:
            self.state.plan_revision = graph.revision + 1 if graph else 1
            self._save()
        if graph and graph.revision >= self.state.plan_revision and graph.mode == "dag" and [(t.id, t.content, t.depends_on) for t in graph.tasks] == [(t.id, t.content, t.depends_on) for t in contracts]:
            return
        if graph and (graph.revision >= self.state.plan_revision or any(t.status not in {"completed", "cancelled"} for t in graph.tasks)):
            raise GoalError("Goal graph no longer matches its immutable contract")
        service.create(mode="dag", expected_revision=graph.revision if graph else 0,
                       tasks=[{"id": task.id, "content": task.content, "depends_on": list(task.depends_on)} for task in contracts], start_new_plan=graph is not None)

    async def advance(self) -> None:
        self.check_running()
        self._ensure_graph()
        if self.state.pending_switch:
            await self._finish_switch()
        self.check_running()
        service = self._service()
        graph = service.current()
        if self.state.current_task_id:
            current = next(t for t in graph.tasks if t.id == self.state.current_task_id)
            if current.status == "in_progress":
                return
            if current.status == "pending":
                service.update(expected_revision=graph.revision, updates=[{"id": current.id, "status": "in_progress"}])
                return
            raise GoalError("Current goal node has an unexpected status")
        ready = ready_task_ids(graph)
        if not ready:
            if not all(t.status == "completed" for t in graph.tasks):
                raise GoalError("No ready node in the goal graph")
            self.state.status = "complete"
            self.state.message = "All nodes passed independent evaluation and switch compaction."
            self._save()
            return
        self.state.current_task_id = ready[0]
        self.state.step_rounds = self.state.gap_count = self.state.blocker_count = 0
        self.state.gap_fingerprint = self.state.blocker_key = self.state.message = ""
        self._save()
        service.update(expected_revision=graph.revision, updates=[{"id": ready[0], "status": "in_progress"}])

    def instruction(self) -> str | None:
        if not self.active or not self.state.current_task_id:
            return None
        task = next(task for task in self.state.tasks if task.id == self.state.current_task_id)
        return "Execute only the current goal node. The host owns the graph and evaluates completion; do not call task mutation or task_boundary tools.\n" + json.dumps({
            "objective": self.state.objective, "current_node": asdict(task),
            "accepted_evidence": self.state.evidence, "evaluation_feedback": self.state.message,
        }, ensure_ascii=False)

    async def evaluate(self, basis_message_id: str) -> None:
        self.check_running()
        task = next(task for task in self.state.tasks if task.id == self.state.current_task_id)
        view = self.session.rebuild_view()
        # Bound evidence to this node's actual execution context, including tool outcomes.
        messages = []
        remaining = 48_000
        for message in reversed(view.messages):
            if not any(part.metadata.get("task_hash") == self.session.runtime_state.active_task_hash for part in message.parts):
                continue
            item = {"id": message.id, "role": message.role,
                    "parts": [{"kind": part.kind, "content": part.content[:8192],
                               "metadata": {key: value for key, value in part.metadata.items() if key in {"ok", "tool_name", "tool_call_id"}}}
                              for part in message.parts]}
            size = len(json.dumps(item))
            if size > remaining:
                break
            messages.append(item)
            remaining -= size
            if len(messages) == 24:
                break
        inputs = {"objective": self.state.objective, "node": asdict(task), "basis_message_id": basis_message_id,
                  "execution": list(reversed(messages)), "accepted_evidence": self.state.evidence}
        format_error = ""
        for _ in range(EVALUATOR_MAX_ATTEMPTS):
            raw = await self.roles.run(EVALUATOR_PROMPT, {**inputs, "format_error": format_error}, purpose="goal_evaluator")
            try:
                verdict = GoalVerdict.parse(raw, task_id=task.id)
            except GoalError as error:
                format_error = str(error)
            else:
                break
        else:
            raise GoalError(f"Evaluator output rejected after {EVALUATOR_MAX_ATTEMPTS} attempts: {format_error}")
        self.state.rounds += 1
        self.state.step_rounds += 1
        evaluation = {"goal_id": self.state.id, "basis_message_id": basis_message_id, **asdict(verdict)}
        self.state.message = f"{verdict.evidence}\nNext: {verdict.next_step}"
        if verdict.decision == "candidate_complete":
            self.state.evidence[task.id] = verdict.evidence
            self.state.pending_switch = task.id
            self.state.switch_basis = basis_message_id
            self._save()
            self.session.writer.append_event("goal_step_evaluated", evaluation)
            await self.advance()
            return
        if verdict.decision == "blocked":
            self.state.blocker_count = self.state.blocker_count + 1 if self.state.blocker_key == verdict.blocker_key else 1
            self.state.blocker_key = verdict.blocker_key
            self.state.gap_count = 0
        else:
            fingerprint = stable_json_hash({"evidence": verdict.evidence.casefold().strip(), "next_step": verdict.next_step.casefold().strip()})
            self.state.gap_count = self.state.gap_count + 1 if fingerprint == self.state.gap_fingerprint else 1
            self.state.gap_fingerprint = fingerprint
            self.state.blocker_count = 0
        self._save()
        self.session.writer.append_event("goal_step_evaluated", evaluation)
        if self.state.gap_count >= 2 or self.state.blocker_count >= 3 or self.state.step_rounds >= 10:
            self.pause("Evaluation retry limit reached. " + self.state.message)

    async def _finish_switch(self) -> None:
        task_id = self.state.pending_switch
        basis = self.state.switch_basis
        already_compacted = any(event.type == "goal_switch_completed" and event.payload.get("goal_id") == self.state.id
                                and event.payload.get("task_id") == task_id and event.payload.get("basis_message_id") == basis
                                for event in self.session.store.list_events(self.session.session_id))
        if already_compacted:
            self.state.pending_switch = self.state.switch_basis = self.state.current_task_id = None
            self._save()
            return
        if task_id not in self.state.evidence or basis not in self.session.known_message_ids:
            raise GoalError("Accepted node is missing its evidence or message anchor")
        service = self._service()
        graph = service.current()
        task = next(task for task in graph.tasks if task.id == task_id)
        if task.status != "completed":
            service.update(expected_revision=graph.revision, updates=[{"id": task_id, "status": "completed"}])
        boundary = TaskBoundaryService(required_stable_count=1, known_message_ids=self.session.known_message_ids)
        target_hash = boundary.candidate_hash(session_id=self.session.session_id, basis_message_id=basis)
        if self.session.runtime_state.active_task_hash != target_hash:
            observation = boundary.observe(self.session.runtime_state, decision="new", basis_message_id=basis)
            self.session.writer.append_task_boundary_observation(replace(observation, confirmation_reason=f"goal_step_passed:{self.state.id}:{task_id}"))
        self.check_running()
        result = await anyio.to_thread.run_sync(self.compact) if self.compact else None
        self.check_running()
        if result is None or result.status != "success":
            raise GoalError(f"Switch compaction failed: {getattr(result, 'reason', 'context manager unavailable')}")
        self.session.writer.append_event("goal_switch_completed", {"goal_id": self.state.id, "task_id": task_id, "basis_message_id": basis})
        self.state.pending_switch = self.state.switch_basis = self.state.current_task_id = None
        self._save()
