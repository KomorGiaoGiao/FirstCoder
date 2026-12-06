"""Harbor installed-agent adapter for FirstCoder.

The adapter stages only the local FirstCoder package into each task container,
then runs one non-interactive ``--benchmark`` turn in Harbor's task workdir.
The CLI starts fresh tasks through the shared Goal planner/evaluator workflow.
It intentionally does not inspect verifier files or inject benchmark-specific
hints into the task instruction.
"""

from __future__ import annotations

import base64
import json
import math
import shutil
import shlex
from pathlib import Path
from typing import Final, override

from harbor.agents.installed.base import BaseInstalledAgent, with_prompt_template
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from firstcoder.input.attachments import extract_explicit_image_references


_AGENT_ROOT: Final = "/opt/firstcoder-agent"
_REMOTE_SOURCE_DIR: Final = "/installed-agent/firstcoder-src"
_SESSION_ROOT: Final = "/tmp/firstcoder-harbor-sessions"
_CONFIG_ROOT: Final = "/tmp/firstcoder-harbor-config"
_PYTHON_RUNTIME_DIR: Final = "/opt/firstcoder-python-runtime"
# Download cache for pip/uv. Bind-mount a host directory here (Harbor
# ``--mounts``) so FirstCoder's dependencies download once and are reused
# across trials and containers instead of being fetched for every task.
_CACHE_DIR: Final = "/opt/firstcoder-cache"
_CACHE_RUNTIME_DIR: Final = f"{_CACHE_DIR}/python-runtime-linux-amd64"
_WHEELHOUSE_DIR: Final = "/opt/firstcoder-wheelhouse"
_DEFAULT_PACKAGE: Final = (
    "https://github.com/KomorGiaoGiao/FirstCoder/archive/refs/heads/main.zip"
)


class FirstCoderHarborAgent(BaseInstalledAgent):
    """Run the current FirstCoder checkout as a Harbor installed agent.

    ``source_dir`` is deliberately the default installation source.  It lets a
    local benchmark exercise the exact checkout under development, including
    uncommitted prompt or context changes, without uploading the user's whole
    repository, virtualenv, session data, or configuration files.  ``package``
    is an explicit fallback for callers that cannot stage a local checkout.
    """

    def __init__(
        self,
        *args,
        max_tool_rounds: int | str = 90,
        max_turn_seconds: float | str = 1800,
        reasoning_effort: str | None = None,
        supports_vision: bool | str = True,
        source_dir: str | Path | None = None,
        package: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._max_tool_rounds = _positive_int(max_tool_rounds, "max_tool_rounds")
        self._max_turn_seconds = _positive_float(max_turn_seconds, "max_turn_seconds")
        self._reasoning_effort = _optional_nonblank(reasoning_effort, "reasoning_effort")
        self._supports_vision = _bool_value(supports_vision, "supports_vision")
        self._source_dir = (
            Path(source_dir).expanduser().resolve()
            if source_dir is not None
            else _default_source_dir()
        )
        self._package = package

    @staticmethod
    @override
    def name() -> str:
        return "firstcoder"

    @override
    def get_version_command(self) -> str | None:
        return (
            f"{shlex.quote(_venv_python())} -c "
            "\"from importlib.metadata import version; print(version('firstcoder'))\""
        )

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        """Install FirstCoder into an isolated venv inside the task container."""

        install_spec = await self._prepare_install_spec(environment)
        agent_user = str(environment.default_user or "root")
        quoted_user = shlex.quote(agent_user)
        await self.exec_as_root(
            environment,
            command=(
                "set -euo pipefail; "
                f"mkdir -p {shlex.quote(_AGENT_ROOT)} {shlex.quote(_AGENT_ROOT + '/bin')} "
                f"{shlex.quote(_CACHE_DIR)} {shlex.quote(_WHEELHOUSE_DIR)}; "
                f"chown -R {quoted_user}:{quoted_user} {shlex.quote(_AGENT_ROOT)}; "
                # The cache may be a shared bind mount; only fix ownership of the
                # mount point itself so a pre-populated host cache is left intact.
                f"chown {quoted_user}:{quoted_user} {shlex.quote(_CACHE_DIR)}"
            ),
        )
        await self.exec_as_root(
            environment,
            command=self._python_setup_command(),
        )
        await self.exec_as_agent(
            environment,
            command=_install_command(install_spec),
        )

    @with_prompt_template
    @override
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        """Run one FirstCoder benchmark turn in Harbor's configured workdir."""

        del context  # FirstCoder persists its own local benchmark transcript.
        resume_session = instruction.startswith("The tests are correct. Do not modify the tests.")
        attachments = (
            []
            if resume_session
            else await self._resolve_instruction_image_paths(instruction, environment)
        )
        command = self._run_command(
            instruction,
            session_id=environment.session_id,
            resume_session=resume_session,
            attachments=attachments,
        )
        await self.exec_as_agent(
            environment,
            command=command,
            # Harbor overlays AgentConfig.env after this per-command environment,
            # so users may explicitly override this default in a job config.
            env={"FIRSTCODER_DISABLE_GLOBAL_SKILLS": "1"},
        )

    async def _prepare_install_spec(self, environment: BaseEnvironment) -> str:
        """Stage a minimal local source tree, or return an explicit package spec."""

        if self._package is not None:
            return self._package

        staged = self._stage_local_source()
        await self.exec_as_root(
            environment,
            command=(
                "set -euo pipefail; "
                f"rm -rf {shlex.quote(_REMOTE_SOURCE_DIR)}; "
                f"mkdir -p {shlex.quote(_REMOTE_SOURCE_DIR)}"
            ),
        )
        await environment.upload_dir(staged, _REMOTE_SOURCE_DIR)
        agent_user = str(environment.default_user or "root")
        quoted_user = shlex.quote(agent_user)
        await self.exec_as_root(
            environment,
            command=(
                f"chown -R {quoted_user}:{quoted_user} "
                f"{shlex.quote(_REMOTE_SOURCE_DIR)}"
            ),
        )
        return _REMOTE_SOURCE_DIR

    async def _resolve_instruction_image_paths(
        self,
        instruction: str,
        environment: BaseEnvironment,
    ) -> list[str]:
        """在任务容器中解析题面明确引用且实际存在的工作区图片。

        Harbor 的任务文件只存在于容器内，主机 adapter 不能安全假设 `/app` 的内容。
        因此这里只在题面出现图片路径字面量时启动一次轻量探测，并复用 FirstCoder 自身
        的附件校验逻辑。缺失的输出示例不会被附加，工作区外路径也会被忽略。
        """

        if not extract_explicit_image_references(instruction):
            return []
        result = await self.exec_as_agent(
            environment,
            command=_attachment_discovery_command(instruction),
        )
        try:
            paths = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise RuntimeError("FirstCoder Harbor attachment discovery returned invalid JSON") from exc
        if not isinstance(paths, list) or any(not isinstance(path, str) for path in paths):
            raise RuntimeError("FirstCoder Harbor attachment discovery returned invalid paths")
        return paths

    def _stage_local_source(self) -> Path:
        """Create the minimal host-side package tree copied into a task image."""

        source = self._source_dir
        if source is None:
            raise ValueError(
                "No local FirstCoder source directory is available. Pass "
                "source_dir=... or package=... to FirstCoderHarborAgent."
            )
        package_dir = source / "firstcoder"
        required = (source / "pyproject.toml", source / "README.md", package_dir)
        missing = [str(path) for path in required if not path.exists()]
        if missing:
            raise ValueError(
                "FirstCoder source directory is incomplete; missing " + ", ".join(missing)
            )

        staged = self.logs_dir / "firstcoder-source"
        if staged.exists():
            shutil.rmtree(staged)
        staged.mkdir(parents=True)
        shutil.copy2(source / "pyproject.toml", staged / "pyproject.toml")
        shutil.copy2(source / "README.md", staged / "README.md")
        shutil.copytree(package_dir, staged / "firstcoder", ignore=_ignore_source_artifacts)
        return staged

    def _run_command(
        self,
        instruction: str,
        *,
        session_id: str,
        resume_session: bool = False,
        attachments: list[str] | None = None,
    ) -> str:
        """运行 agent 并将会话副本导出为 Harbor 可收集的日志文件。"""

        safe_session_id = _session_id(session_id)
        session_path = f"{_SESSION_ROOT}/sessions/{safe_session_id}.jsonl"

        effort = f"--reasoning-effort {shlex.quote(self._reasoning_effort)} " if self._reasoning_effort else ""
        resume = "--resume-session " if resume_session else ""
        attachment_args = "".join(
            f"--attachment {shlex.quote(path)} " for path in (attachments or [])
        )
        return (
            "set -o pipefail; "
            f"{_catalog_bootstrap_command(supports_vision=self._supports_vision)}"
            f"{_tls_env_command()}"
            f"XDG_CONFIG_HOME={shlex.quote(_CONFIG_ROOT)} "
            f"{shlex.quote(_venv_python())} -m firstcoder "
            "--benchmark --project . "
            "--model \"${FIRSTCODER_PROVIDER_NAME}/${FIRSTCODER_MODEL}\" "
            f"--data-root {shlex.quote(_SESSION_ROOT)} "
            f"--session-id {shlex.quote(safe_session_id)} "
            f"{resume}"
            f"--max-tool-rounds {self._max_tool_rounds} "
            f"--max-turn-seconds {_format_number(self._max_turn_seconds)} "
            f"{effort}"
            f"{attachment_args}"
            f"--message {shlex.quote(instruction)} "
            "2>&1 | tee /logs/agent/firstcoder.txt; "
            'FIRSTCODER_EXIT="${PIPESTATUS[0]}"; '
            f"if [ -f {shlex.quote(session_path)} ]; then "
            f"  if ! cp {shlex.quote(session_path)} /logs/agent/firstcoder-session.jsonl; then "
            '    echo "warning: failed to export FirstCoder benchmark session" >&2; '
            "  fi; "
            "fi; "
            'exit "$FIRSTCODER_EXIT"'
        )


    @staticmethod
    def _python_setup_command(
        runtime_dir: str | Path = _PYTHON_RUNTIME_DIR,
        cache_runtime_dir: str | Path = _CACHE_RUNTIME_DIR,
    ) -> str:
        """Ensure FirstCoder has an isolated Python 3.11+ runtime across task images."""

        runtime_python = shlex.quote(str(Path(runtime_dir) / "bin" / "python3.11"))
        cache_runtime_python = shlex.quote(
            str(Path(cache_runtime_dir) / "bin" / "python3.11")
        )
        return """set -euo pipefail
AGENT_ROOT=/opt/firstcoder-agent
RUNTIME_PYTHON=__RUNTIME_PYTHON__
if [ ! -x "$RUNTIME_PYTHON" ] && [ -x __CACHE_RUNTIME_PYTHON__ ]; then
  RUNTIME_PYTHON=__CACHE_RUNTIME_PYTHON__
fi
find_python() {
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && \\
       "$candidate" -c "import sys; raise SystemExit(sys.version_info < (3, 11))"; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}
has_venv() {
  venv_probe="$(mktemp -d)"
  "$1" -m venv "$venv_probe/test-venv" >/dev/null 2>&1 && \\
    "$venv_probe/test-venv/bin/python" -m pip --version >/dev/null 2>&1
  status=$?
  rm -rf "$venv_probe"
  return "$status"
}
# System package installs share upstream mirrors across concurrent trials, so
# retry with backoff to absorb transient apt/apk/dnf failures (e.g. apt exit 100).
retry() {
  attempt=1
  until "$@"; do
    if [ "$attempt" -ge 3 ]; then
      echo "FirstCoder Harbor agent: command failed after $attempt attempts: $*" >&2
      return 1
    fi
    echo "FirstCoder Harbor agent: attempt $attempt failed, retrying: $*" >&2
    sleep "$((attempt * 5))"
    attempt=$((attempt + 1))
  done
}
if [ -x "$RUNTIME_PYTHON" ] && \\
   "$RUNTIME_PYTHON" -c "import sys; raise SystemExit(sys.version_info < (3, 11))" && \\
   has_venv "$RUNTIME_PYTHON"; then
  echo "FirstCoder Harbor agent: using mounted Python runtime $RUNTIME_PYTHON" >&2
  exit 0
fi
PYTHON_BIN="$(find_python || true)"
PACKAGE_MANAGER="unsupported"
if command -v apt-get >/dev/null 2>&1; then
  PACKAGE_MANAGER="apt-get"
elif command -v apk >/dev/null 2>&1; then
  PACKAGE_MANAGER="apk"
elif command -v dnf >/dev/null 2>&1; then
  PACKAGE_MANAGER="dnf"
elif command -v yum >/dev/null 2>&1; then
  PACKAGE_MANAGER="yum"
fi
install_system_python() {
  case "$PACKAGE_MANAGER" in
    apt-get)
      retry sh -c 'apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates'
      ;;
    apk)
      retry apk add --no-cache python3 py3-pip
      ;;
    dnf)
      retry dnf install -y python3 python3-pip
      ;;
    yum)
      retry yum install -y python3 python3-pip
      ;;
    *)
      echo "FirstCoder Harbor agent cannot bootstrap Python 3.11 or newer: no supported package manager is available." >&2
      exit 64
      ;;
  esac
}
install_python_venv() {
  case "$PACKAGE_MANAGER" in
    apt-get)
      retry sh -c 'apt-get update && apt-get install -y --no-install-recommends python3-venv'
      ;;
    apk)
      retry apk add --no-cache py3-pip
      ;;
    dnf)
      retry dnf install -y python3-pip
      ;;
    yum)
      retry yum install -y python3-pip
      ;;
    *)
      return 1
      ;;
  esac
}
if [ -n "$PYTHON_BIN" ] && ! has_venv "$PYTHON_BIN"; then
  if install_python_venv && has_venv "$PYTHON_BIN"; then
    exit 0
  fi
fi
if [ -n "$PYTHON_BIN" ] && has_venv "$PYTHON_BIN"; then
  exit 0
fi
if [ -z "$PYTHON_BIN" ] && ! command -v python3 >/dev/null 2>&1; then
  install_system_python
  PYTHON_BIN="$(find_python || true)"
  if [ -n "$PYTHON_BIN" ] && has_venv "$PYTHON_BIN"; then
    exit 0
  fi
fi
install_uv() {
  if [ -x "$AGENT_ROOT/bin/uv" ]; then
    return 0
  fi
  if command -v curl >/dev/null 2>&1; then
    retry sh -c 'curl -LsSf https://astral.sh/uv/install.sh | UV_UNMANAGED_INSTALL="'"$AGENT_ROOT"'/bin" sh'
  elif command -v wget >/dev/null 2>&1; then
    retry sh -c 'wget -qO- https://astral.sh/uv/install.sh | UV_UNMANAGED_INSTALL="'"$AGENT_ROOT"'/bin" sh'
  else
    echo "FirstCoder Harbor agent needs curl or wget to install uv." >&2
    exit 64
  fi
}
install_uv
retry "$AGENT_ROOT/bin/uv" python install 3.11
PYTHON_BIN="$("$AGENT_ROOT/bin/uv" python find 3.11)"
if [ -z "$PYTHON_BIN" ] || ! has_venv "$PYTHON_BIN"; then
  echo "FirstCoder Harbor agent requires Python 3.11+ with venv and pip after bootstrap." >&2
  exit 64
fi
""".replace("__RUNTIME_PYTHON__", runtime_python).replace(
            "__CACHE_RUNTIME_PYTHON__", cache_runtime_python
        )


def _tls_env_command() -> str:
    """为没有系统 CA 的任务镜像提供标准信任根，保留显式证书配置。"""

    lookup = shlex.quote("import certifi; print(certifi.where())")
    return (
        'if [ -z "${SSL_CERT_FILE:-}" ]; then '
        f'SSL_CERT_FILE="$({shlex.quote(_venv_python())} -c {lookup})"; '
        'export SSL_CERT_FILE; fi; '
    )


def _catalog_bootstrap_command(*, supports_vision: bool = True) -> str:
    script = _catalog_bootstrap_script(supports_vision=supports_vision)
    return (
        f"XDG_CONFIG_HOME={shlex.quote(_CONFIG_ROOT)} "
        f"{shlex.quote(_venv_python())} - <<'PY'\n{script}PY\n"
    )


def _catalog_bootstrap_script(*, supports_vision: bool = True) -> str:
    """生成可独立执行的 Harbor 模型目录初始化脚本。"""

    vision_literal = "true" if supports_vision else "false"
    return rf"""import json
import os

required = ("FIRSTCODER_PROVIDER_NAME", "FIRSTCODER_MODEL", "FIRSTCODER_BASE_URL")
missing = [name for name in required if not os.environ.get(name)]
if missing:
    raise SystemExit("missing Harbor model configuration: " + ", ".join(missing))
provider = os.environ["FIRSTCODER_PROVIDER_NAME"]
model = os.environ["FIRSTCODER_MODEL"]
ref = provider + "/" + model
quote = json.dumps
config = (
    "default_model = " + quote(ref) + "\n"
    + "[providers." + quote(provider) + "]\n"
    + 'type = "openai-compatible"\n'
    + "base_url = " + quote(os.environ["FIRSTCODER_BASE_URL"]) + "\n"
    + 'api_key_env = "FIRSTCODER_API_KEY"\n'
    + "parallel_tool_calls = true\n"
    + "[models." + quote(ref) + "]\n"
    + "vision = {vision_literal}\n"
)
root = os.environ.get("XDG_CONFIG_HOME", "/tmp/firstcoder-harbor-config")
path = os.path.join(root, "firstcoder", "config.toml")
os.makedirs(os.path.dirname(path), exist_ok=True)
open(path, "w", encoding="utf-8").write(config)
"""


def _attachment_discovery_command(instruction: str) -> str:
    encoded = base64.b64encode(instruction.encode("utf-8")).decode("ascii")
    script = (
        "import base64, json; "
        "from pathlib import Path; "
        "from firstcoder.input.attachments import resolve_explicit_image_references; "
        f"text = base64.b64decode({encoded!r}).decode('utf-8'); "
        "paths = resolve_explicit_image_references(text, workspace_root=Path.cwd()); "
        "print(json.dumps([str(path) for path in paths]))"
    )
    return f"{shlex.quote(_venv_python())} -c {shlex.quote(script)}"


def _default_source_dir() -> Path | None:
    root = Path(__file__).resolve().parents[3]
    return root if (root / "pyproject.toml").is_file() else None


def _ignore_source_artifacts(_directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name == "__pycache__" or name.endswith((".pyc", ".pyo"))
    }


def _install_command(install_spec: str) -> str:
    quoted_root = shlex.quote(_AGENT_ROOT)
    quoted_cache = shlex.quote(_CACHE_DIR)
    quoted_wheelhouse = shlex.quote(_WHEELHOUSE_DIR)
    quoted_spec = shlex.quote(install_spec)
    return (
        "set -euo pipefail; "
        f"AGENT_ROOT={quoted_root}; "
        f"CACHE_DIR={quoted_cache}; "
        f"WHEELHOUSE_DIR={quoted_wheelhouse}; "
        'UV_BIN="$AGENT_ROOT/bin/uv"; '
        'PYTHON_BIN=""; '
        f'RUNTIME_PYTHON={shlex.quote(_PYTHON_RUNTIME_DIR + "/bin/python3.11")}; '
        f'if [ ! -x "$RUNTIME_PYTHON" ]; then RUNTIME_PYTHON={shlex.quote(_CACHE_RUNTIME_DIR + "/bin/python3.11")}; fi; '
        'if [ -x "$RUNTIME_PYTHON" ]; then PYTHON_BIN="$RUNTIME_PYTHON"; fi; '
        'if [ -z "$PYTHON_BIN" ] && [ -x "$UV_BIN" ]; then PYTHON_BIN="$("$UV_BIN" python find 3.11)"; fi; '
        'for candidate in python3.12 python3.11 python3; do '
        '  [ -n "$PYTHON_BIN" ] && break; '
        '  if command -v "$candidate" >/dev/null 2>&1 && '
        '     "$candidate" -c "import sys; raise SystemExit(sys.version_info < (3, 11))"; then '
        '    PYTHON_BIN="$(command -v "$candidate")"; break; '
        '  fi; '
        'done; '
        'if [ -z "$PYTHON_BIN" ]; then '
        '  echo "FirstCoder Harbor agent requires Python 3.11 or newer in the task image." >&2; exit 64; '
        'fi; '
        # The download cache is shared across concurrent trials; retry the
        # install with backoff so a single flaky fetch does not error the trial.
        'mkdir -p "$CACHE_DIR"; '
        'PIP_FIND_LINKS_ARGS=""; '
        'PIP_INDEX_ARGS=""; '
        'if find "$WHEELHOUSE_DIR" -maxdepth 1 -type f -print -quit 2>/dev/null | grep -q .; then '
        '  PIP_FIND_LINKS_ARGS="--find-links $WHEELHOUSE_DIR"; '
        '  export PIP_FIND_LINKS="$WHEELHOUSE_DIR" UV_FIND_LINKS="$WHEELHOUSE_DIR"; '
        'fi; '
        'if [ "${FIRSTCODER_WHEELHOUSE_ONLY:-0}" = "1" ]; then '
        '  if [ -z "$PIP_FIND_LINKS_ARGS" ]; then '
        '    echo "FIRSTCODER_WHEELHOUSE_ONLY=1 requires a non-empty /opt/firstcoder-wheelhouse mount." >&2; exit 65; '
        '  fi; '
        '  PIP_INDEX_ARGS="--no-index"; export PIP_NO_INDEX=1 UV_NO_INDEX=1; '
        'fi; '
        'install_deps() { '
        '  if [ -x "$UV_BIN" ]; then '
        '    "$UV_BIN" venv "$AGENT_ROOT/.venv" --python "$PYTHON_BIN" --clear; '
        '    "$UV_BIN" pip install --python "$AGENT_ROOT/.venv/bin/python" --cache-dir "$CACHE_DIR" '
        '      $PIP_INDEX_ARGS $PIP_FIND_LINKS_ARGS '
        f"{quoted_spec}; "
        '  else '
        '    "$PYTHON_BIN" -m venv "$AGENT_ROOT/.venv" --clear; '
        '    "$AGENT_ROOT/.venv/bin/python" -m pip install --cache-dir "$CACHE_DIR" '
        '      $PIP_INDEX_ARGS $PIP_FIND_LINKS_ARGS '
        f"{quoted_spec}; "
        '  fi; '
        '}; '
        'attempt=1; '
        'until install_deps; do '
        '  if [ "$attempt" -ge 3 ]; then '
        '    echo "FirstCoder Harbor agent failed to install dependencies after $attempt attempts." >&2; '
        '    exit 1; '
        '  fi; '
        '  echo "FirstCoder dependency install attempt $attempt failed; retrying." >&2; '
        '  sleep "$((attempt * 5))"; '
        '  attempt=$((attempt + 1)); '
        'done'
    )


def _venv_python() -> str:
    return f"{_AGENT_ROOT}/.venv/bin/python"


def _positive_int(value: int | str, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed


def _positive_float(value: float | str, name: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive number") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError(f"{name} must be a positive number")
    return parsed


def _format_number(value: float) -> str:
    return format(value, "g")


def _optional_nonblank(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-blank string")
    return value.strip()


def _bool_value(value: bool | str, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    raise ValueError(f"{name} must be a boolean")


def _session_id(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "._-" else "_" for char in value)
    return safe or "harbor-task"
