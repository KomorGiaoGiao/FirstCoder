"""Write and Edit tool behavior."""

from __future__ import annotations

from firstcoder.tools import create_builtin_registry


def test_write_creates_utf8_file_inside_root(tmp_path):
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Write", {"path": "notes/todo.txt", "content": "你好\n"})

    assert result.ok is True
    assert (tmp_path / "notes" / "todo.txt").read_text(encoding="utf-8") == "你好\n"
    assert result.data["path"] == "notes/todo.txt"
    assert result.data["bytes_written"] > 0
    assert result.data["created"] is True
    assert result.data["changed"] is True
    assert result.data["no_op"] is False


def test_write_reports_diff_when_overwriting_existing_file(tmp_path):
    target = tmp_path / "todo.txt"
    target.write_text("old\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Write", {"path": "todo.txt", "content": "new\n"})

    assert result.ok is True
    assert result.data["changed"] is True
    assert result.data["no_op"] is False
    assert "--- a/todo.txt" in result.content
    assert "-old" in result.content
    assert "+new" in result.content


def test_write_reports_noop_without_rewriting_identical_content(tmp_path):
    target = tmp_path / "todo.txt"
    target.write_text("same\n", encoding="utf-8")
    before = target.stat().st_mtime_ns
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Write", {"path": "todo.txt", "content": "same\n"})

    assert result.ok is True
    assert result.data["changed"] is False
    assert result.data["no_op"] is True
    assert result.data["diff"] == ""
    assert "内容未变化" in result.content
    assert target.stat().st_mtime_ns == before


def test_write_rejects_missing_parent_when_create_dirs_is_false(tmp_path):
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute(
        "Write",
        {"path": "missing/todo.txt", "content": "x", "create_dirs": False},
    )

    assert result.ok is False
    assert result.error == "父目录不存在：missing"


def test_write_rejects_existing_file_when_overwrite_is_false(tmp_path):
    target = tmp_path / "todo.txt"
    target.write_text("old", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Write", {"path": "todo.txt", "content": "new", "overwrite": False})

    assert result.ok is False
    assert result.error == "文件已存在且 overwrite 为 False：todo.txt"
    assert target.read_text(encoding="utf-8") == "old"


def test_write_rejects_paths_outside_root(tmp_path):
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Write", {"path": "../outside.txt", "content": "secret"})

    assert result.ok is False
    assert "超出项目目录" in result.error


def test_edit_replaces_unique_text_inside_root(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("print('old')\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "app.py", "old": "old", "new": "new"})

    assert result.ok is True
    assert target.read_text(encoding="utf-8") == "print('new')\n"
    assert result.data["replacements"] == 1
    assert result.data["changed"] is True
    assert result.data["no_op"] is False
    assert "-print('old')" in result.content
    assert "+print('new')" in result.content


def test_edit_reports_noop_when_replacement_is_identical(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("print('same')\n", encoding="utf-8")
    before = target.stat().st_mtime_ns
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute(
        "Edit",
        {"path": "app.py", "old": "same", "new": "same"},
    )

    assert result.ok is True
    assert result.data["changed"] is False
    assert result.data["no_op"] is True
    assert result.data["diff"] == ""
    assert "内容未变化" in result.content
    assert target.stat().st_mtime_ns == before


def test_edit_missing_match_suggests_refreshing_file_context(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("current\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute(
        "Edit",
        {"path": "app.py", "old": "stale", "new": "new"},
    )

    assert result.ok is False
    assert "Read" in result.error
    assert "Grep" in result.error


def test_edit_rejects_empty_old_text(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("print('old')\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "app.py", "old": "", "new": "new"})

    assert result.ok is False
    assert result.error == "old 不能为空"


def test_edit_rejects_paths_outside_root(tmp_path):
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "../outside.txt", "old": "x", "new": "y"})

    assert result.ok is False
    assert "超出项目目录" in result.error


def test_edit_rejects_ambiguous_text_without_replace_all(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("old\nold\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "app.py", "old": "old", "new": "new"})

    assert result.ok is False
    assert result.error == "匹配内容出现 2 次；请提供更精确的 old，或启用 replace_all"


def test_edit_can_replace_all_matches_when_enabled(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("old\nold\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "app.py", "old": "old", "new": "new", "replace_all": True})

    assert result.ok is True
    assert target.read_text(encoding="utf-8") == "new\nnew\n"
    assert result.data["replacements"] == 2


def test_edit_fails_when_old_text_spans_multiple_lines(tmp_path):
    """edit 的 old 参数若跨行出现多次，由于 text.count(old) 按子串计数，仍可能匹配。"""
    target = tmp_path / "app.py"
    target.write_text("line1\nline2\nline3\nline1\nline2\nline3\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    # 跨两行的 old 文本出现了 2 次，因此默认应该拒绝
    result = registry.execute("Edit", {"path": "app.py", "old": "line1\nline2", "new": "A\nB"})

    assert result.ok is False
    assert "出现 2 次" in result.error


def test_edit_can_replace_multiline_old_when_unique(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("line1\nline2\nline3\n", encoding="utf-8")
    registry = create_builtin_registry(tmp_path, include_mutation_tools=True)

    result = registry.execute("Edit", {"path": "app.py", "old": "line1\nline2", "new": "A\nB"})

    assert result.ok is True
    assert target.read_text(encoding="utf-8") == "A\nB\nline3\n"
    assert result.data["replacements"] == 1
