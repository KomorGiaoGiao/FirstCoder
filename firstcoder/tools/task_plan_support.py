"""Shared model-facing formatting for task-plan mutation tools."""

from __future__ import annotations

from collections.abc import Callable

from firstcoder.planning.reducer import TaskPlanCommandError, TaskPlanRevisionConflict
from firstcoder.planning.service import TaskPlanMutation
from firstcoder.planning.snapshot import format_task_plan_snapshot
from firstcoder.tools.types import ToolResult, make_error_result, make_text_result


def execute_task_plan_mutation(
    tool_name: str,
    mutate: Callable[[], TaskPlanMutation],
    *,
    command_error_message: Callable[[TaskPlanCommandError], str] | None = None,
) -> ToolResult:
    try:
        mutation = mutate()
    except TaskPlanRevisionConflict as error:
        return make_error_result(
            tool_name,
            f"Revision conflict: expected {error.expected}, actual {error.actual}. " "Call task_list, then retry with the latest revision.",
            expected_revision=error.expected,
            actual_revision=error.actual,
        )
    except TaskPlanCommandError as error:
        message = command_error_message(error) if command_error_message is not None else str(error)
        return make_error_result(tool_name, message)

    return make_text_result(
        tool_name,
        format_task_plan_snapshot(mutation.plan, mutation.projection),
        revision=mutation.plan.revision,
        changed=mutation.changed,
        changes=[dict(change) for change in mutation.changes],
        snapshot=mutation.plan.to_dict(),
        projection=mutation.projection,
    )
