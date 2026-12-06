"""Trusted previews for direct local file mutations."""

from __future__ import annotations

import pytest

from firstcoder.providers.types import ToolCall
from firstcoder.tools.review import build_prewrite_review


@pytest.mark.parametrize("name", ["apply_patch", "delete"])
def test_retired_tools_do_not_support_prewrite_review(tmp_path, name) -> None:
    review = build_prewrite_review(
        tmp_path,
        ToolCall(id="retired", name=name, arguments={}),
    )

    assert review.error == f"工具 {name} 不支持写前预览"
    assert review.files == ()


def test_write_review_describes_new_file_without_writing(tmp_path) -> None:
    review = build_prewrite_review(
        tmp_path,
        ToolCall(
            id="call_write",
            name="Write",
            arguments={"path": "notes/todo.txt", "content": "first\nsecond\n"},
        ),
    )

    assert review.ok is True
    assert review.summary.created_files == 1
    assert review.summary.added_lines == 2
    assert review.files[0].operation == "create"
    assert review.files[0].path == "notes/todo.txt"
    assert "+first" in review.files[0].diff
    assert not (tmp_path / "notes" / "todo.txt").exists()


def test_edit_review_reports_replacement_without_writing(tmp_path) -> None:
    target = tmp_path / "app.py"
    target.write_text("value = 'old'\n", encoding="utf-8")

    review = build_prewrite_review(
        tmp_path,
        ToolCall(
            id="call_edit",
            name="Edit",
            arguments={"path": "app.py", "old": "'old'", "new": "'new'"},
        ),
    )

    assert review.ok is True
    assert review.summary.modified_files == 1
    assert review.summary.removed_lines == 1
    assert review.summary.added_lines == 1
    assert "-value = 'old'" in review.files[0].diff
    assert "+value = 'new'" in review.files[0].diff
    assert target.read_text(encoding="utf-8") == "value = 'old'\n"


def test_edit_review_rejects_non_unique_replacement(tmp_path) -> None:
    (tmp_path / "app.py").write_text("old\nold\n", encoding="utf-8")

    review = build_prewrite_review(
        tmp_path,
        ToolCall(
            id="call_edit",
            name="Edit",
            arguments={"path": "app.py", "old": "old", "new": "new"},
        ),
    )

    assert review.ok is False
    assert review.error == "匹配内容出现 2 次；请提供更精确的 old，或启用 replace_all"


def test_review_supports_each_direct_mutation_tool_but_not_shell(tmp_path) -> None:
    (tmp_path / "app.py").write_text("old\n", encoding="utf-8")
    calls = [
        ToolCall(id="Write", name="Write", arguments={"path": "new.txt", "content": "new\n"}),
        ToolCall(id="Edit", name="Edit", arguments={"path": "app.py", "old": "old", "new": "new"}),
    ]

    assert all(build_prewrite_review(tmp_path, call).ok for call in calls)
    shell_review = build_prewrite_review(
        tmp_path,
        ToolCall(id="Bash", name="Bash", arguments={"command": "printf changed > app.py"}),
    )
    assert shell_review.ok is False
    assert shell_review.error == "工具 Bash 不支持写前预览"
