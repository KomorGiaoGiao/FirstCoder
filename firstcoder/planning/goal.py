"""Immutable goal contracts and strict planner/evaluator output validation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

from firstcoder.planning.models import Task, TaskPlan, TaskPlanError
from firstcoder.planning.validation import validate_plan


class GoalError(ValueError):
    """A goal role or persisted contract cannot be used safely."""


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 16_384:
        raise GoalError(f"{name} must be a nonempty string of at most 16384 characters")
    return value.strip()


def _strings(value: object, name: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 32 or (not value and not allow_empty):
        raise GoalError(f"{name} must be a list with {'0' if allow_empty else '1'} to 32 items")
    return tuple(_text(item, name) for item in value)


def _object(raw: str, keys: set[str]) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (ValueError, TypeError) as error:
        raise GoalError("Return exactly one valid JSON object") from error
    if not isinstance(value, dict) or set(value) != keys:
        raise GoalError(f"Required fields: {', '.join(sorted(keys))}")
    return value


@dataclass(frozen=True, slots=True)
class GoalTask:
    id: str
    content: str
    depends_on: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    verification: tuple[str, ...]

    @classmethod
    def from_dict(cls, value: object) -> GoalTask:
        keys = {"id", "content", "depends_on", "acceptance_criteria", "verification"}
        if not isinstance(value, dict) or set(value) != keys:
            raise GoalError("Each task requires id, content, depends_on, acceptance_criteria, verification")
        return cls(_text(value["id"], "id"), _text(value["content"], "content"),
                   _strings(value["depends_on"], "depends_on", allow_empty=True),
                   _strings(value["acceptance_criteria"], "acceptance_criteria"),
                   _strings(value["verification"], "verification"))

    def task(self, order: int) -> Task:
        return Task(id=self.id, content=self.content, depends_on=self.depends_on, order=order)


def parse_goal_plan(raw: str) -> tuple[GoalTask, ...]:
    value = _object(raw, {"tasks"})["tasks"]
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        raise GoalError("A goal requires 1 to 32 tasks")
    tasks = tuple(GoalTask.from_dict(item) for item in value)
    try:
        validate_plan(TaskPlan(mode="dag", revision=1, tasks=tuple(task.task(i) for i, task in enumerate(tasks))))
    except TaskPlanError as error:
        raise GoalError(str(error)) from error
    return tasks


@dataclass(frozen=True, slots=True)
class GoalVerdict:
    task_id: str
    decision: str
    evidence: str
    next_step: str
    blocker_key: str

    @classmethod
    def parse(cls, raw: str, *, task_id: str) -> GoalVerdict:
        value = _object(raw, {"task_id", "decision", "evidence", "next_step", "blocker_key"})
        if value["task_id"] != task_id:
            raise GoalError("Evaluator task_id does not match the executing node")
        if not isinstance(value["decision"], str) or value["decision"] not in {"continue", "candidate_complete", "blocked"}:
            raise GoalError("Unknown goal evaluation decision")
        key = value["blocker_key"]
        if not isinstance(key, str) or len(key) > 200:
            raise GoalError("blocker_key must be a short string")
        if value["decision"] == "blocked":
            if not key or not all(c.isascii() and (c.islower() or c.isdigit() or c == "_") for c in key):
                raise GoalError("A blocked decision requires a stable lowercase snake_case blocker_key")
        elif key:
            raise GoalError("blocker_key must be empty unless blocked")
        return cls(task_id, value["decision"], _text(value["evidence"], "evidence"),
                   _text(value["next_step"], "next_step"), key)


@dataclass(slots=True)
class GoalState:
    id: str
    objective: str
    status: str = "planning"
    tasks: tuple[GoalTask, ...] = ()
    current_task_id: str | None = None
    pending_switch: str | None = None
    switch_basis: str | None = None
    plan_revision: int | None = None
    rounds: int = 0
    step_rounds: int = 0
    gap_fingerprint: str = ""
    gap_count: int = 0
    blocker_key: str = ""
    blocker_count: int = 0
    message: str = ""
    evidence: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def from_dict(cls, value: object) -> GoalState | None:
        if value is None or value == {}:
            return None
        if not isinstance(value, dict):
            raise GoalError("Invalid saved goal state")
        data = dict(value)
        data["id"] = _text(data.get("id"), "goal id")
        data["objective"] = _text(data.get("objective"), "objective")
        if not isinstance(data.get("status"), str) or data["status"] not in {"planning", "active", "paused", "complete", "cleared"}:
            raise GoalError("Invalid saved goal status")
        raw_tasks = data.get("tasks", [])
        if not isinstance(raw_tasks, list):
            raise GoalError("Invalid saved goal tasks")
        data["tasks"] = tuple(GoalTask.from_dict(item) for item in raw_tasks)
        if data["tasks"]:
            parse_goal_plan(json.dumps({"tasks": [asdict(task) for task in data["tasks"]]}))
        ids = {task.id for task in data["tasks"]}
        for key in ("current_task_id", "pending_switch"):
            if data.get(key) is not None and (not isinstance(data[key], str) or data[key] not in ids):
                raise GoalError(f"Invalid saved {key}")
        for key in ("gap_fingerprint", "blocker_key", "message"):
            if not isinstance(data.get(key, ""), str):
                raise GoalError(f"Invalid saved {key}")
        if data.get("pending_switch") and not isinstance(data.get("switch_basis"), str):
            raise GoalError("Pending switch requires a message anchor")
        for key in ("rounds", "step_rounds", "gap_count", "blocker_count"):
            number = data.get(key, 0)
            if type(number) is not int or number < 0:
                raise GoalError(f"Invalid saved {key}")
        if data.get("plan_revision") is not None and (type(data["plan_revision"]) is not int or data["plan_revision"] < 1):
            raise GoalError("Invalid saved plan_revision")
        evidence = data.get("evidence", {})
        if not isinstance(evidence, dict) or any(key not in ids or not isinstance(text, str) for key, text in evidence.items()):
            raise GoalError("Invalid saved evidence")
        try:
            return cls(**data)
        except TypeError as error:
            raise GoalError("Invalid saved goal fields") from error
