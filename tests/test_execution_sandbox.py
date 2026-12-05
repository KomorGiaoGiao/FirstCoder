"""ExecutionSandbox tests."""

from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

import pytest

from firstcoder.utils.execution_sandbox import ExecutionSandbox
from firstcoder.utils.sandbox_access import SandboxAccess, SandboxAccessMode


def test_execution_sandbox_filters_sensitive_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("SESSION_TOKEN", "token")
    monkeypatch.setenv("NORMAL_FLAG", "keep")

    sandbox = ExecutionSandbox(tmp_path)

    env = sandbox.build_env()

    assert env["PATH"] == "/usr/bin"
    assert env["LANG"] == "en_US.UTF-8"
    assert env["NORMAL_FLAG"] == "keep"
    assert "OPENAI_API_KEY" not in env
    assert "SESSION_TOKEN" not in env


def test_execution_sandbox_extra_env_cannot_reintroduce_sensitive_keys(tmp_path):
    sandbox = ExecutionSandbox(tmp_path)

    env = sandbox.build_env(extra_env={"CUSTOM": "1", "API_TOKEN": "secret"})

    assert env["CUSTOM"] == "1"
    assert "API_TOKEN" not in env


def test_execution_sandbox_resolves_cwd_inside_root(tmp_path):
    (tmp_path / "pkg").mkdir()
    sandbox = ExecutionSandbox(tmp_path)

    assert sandbox.resolve_cwd("pkg") == tmp_path / "pkg"


def test_execution_sandbox_rejects_cwd_outside_root(tmp_path):
    sandbox = ExecutionSandbox(tmp_path)

    result = sandbox.run(["echo", "hi"], cwd=Path(".."))

    assert result.ok is False
    assert "超出项目目录" in result.error


def test_execution_sandbox_unrestricted_allows_cwd_outside_root(tmp_path):
    access = SandboxAccess(SandboxAccessMode.UNRESTRICTED)
    sandbox = ExecutionSandbox(tmp_path, access=access)

    assert sandbox.resolve_cwd(Path("..")) == tmp_path.parent.resolve()


@pytest.mark.parametrize("tool_name", ["Bash", "process_start"])
def test_approved_command_runs_without_os_filesystem_sandbox(tmp_path, tool_name):
    """已批准命令直接运行；保留 cwd 校验，不施加子进程文件写入策略。"""
    from firstcoder.agent.processes import ProcessManager
    from firstcoder.tools.builtin import create_builtin_registry
    manager = ProcessManager(log_root=tmp_path / "logs")
    registry = create_builtin_registry(tmp_path, include_execution_tools=True, process_manager=manager)
    with tempfile.TemporaryDirectory(prefix="firstcoder-direct-command-", dir=Path.home()) as outside:
        marker = Path(outside) / "result.txt"
        code = f"from pathlib import Path; Path({str(marker)!r}).write_text('done'); print('ready', flush=True)"
        argv = [sys.executable, "-c", code]
        command = subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)
        arguments = {"command": command}
        if tool_name == "process_start":
            arguments.update(ready_pattern="ready", ready_timeout_seconds=2)
        try:
            result = registry.execute(tool_name, arguments)
            assert result.ok, result.content
            assert marker.read_text() == "done"
        finally:
            for managed in manager.list():
                manager.stop(managed.id)
