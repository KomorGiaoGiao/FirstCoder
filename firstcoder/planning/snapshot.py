"""稳定的模型可见任务清单，供工具结果和压缩后的状态快照共用。"""

from __future__ import annotations

from firstcoder.planning.models import TaskPlan
from firstcoder.planning.projection import ordered_tasks, project_plan


def format_task_plan_snapshot(plan: TaskPlan, projection: dict[str, object] | None = None) -> str:
    """返回完整清单；版本号由持久化计划决定，不依赖请求轮次。"""

    projection = projection if projection is not None else project_plan(plan)
    lines = [f"Task plan revision {plan.revision} ({plan.mode})", ""]
    for task in ordered_tasks(plan):
        details: list[str] = []
        if task.owner:
            details.append(f"owner={task.owner}")
        if task.depends_on:
            details.append(f"depends_on={','.join(task.depends_on)}")
        suffix = f" ({'; '.join(details)})" if details else ""
        lines.append(f"- {task.id} [{task.status}]: {task.content}{suffix}")
    lines.extend(
        [
            "",
            f"Ready task IDs: {_format_task_ids(projection.get('ready_task_ids'))}",
            f"Blocked task IDs: {_format_task_ids(projection.get('blocked_task_ids'))}",
        ]
    )
    return "\n".join(lines)


def _format_task_ids(value: object) -> str:
    if not isinstance(value, list) or not value:
        return "none"
    return ", ".join(str(task_id) for task_id in value)
