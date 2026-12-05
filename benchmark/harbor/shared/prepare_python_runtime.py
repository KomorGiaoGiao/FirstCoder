"""为 Python-less Harbor 容器准备 Linux x86_64 Python 3.11 runtime。"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import Mapping
from urllib.request import Request, urlopen


RELEASE_API = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"
DEFAULT_OUTPUT = Path.home() / ".cache" / "firstcoder-harbor" / "python-runtime-linux-amd64"


def select_python_runtime_asset(
    release: Mapping[str, object],
    *,
    python_version: str = "3.11",
) -> dict[str, str]:
    """Select the newest stripped CPython install-only release for Linux x86_64."""

    pattern = re.compile(
        rf"^cpython-{re.escape(python_version)}\.(?P<patch>\d+)\+\d+-"
        r"x86_64-unknown-linux-gnu-install_only_stripped\.tar\.gz$"
    )
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Python runtime release has no asset list.")

    matches: list[tuple[int, dict[str, str]]] = []
    for value in assets:
        if not isinstance(value, dict):
            continue
        name = value.get("name")
        download_url = value.get("browser_download_url")
        if not isinstance(name, str) or not isinstance(download_url, str):
            continue
        match = pattern.fullmatch(name)
        if match:
            matches.append((int(match.group("patch")), {"name": name, "browser_download_url": download_url}))
    if not matches:
        raise ValueError(f"No Linux x86_64 CPython {python_version} runtime asset was found.")
    return max(matches, key=lambda item: item[0])[1]


def extract_python_runtime_archive(archive_path: str | Path, output_dir: str | Path) -> Path:
    """Safely extract a python-build-standalone archive into its relocatable root."""

    archive = Path(archive_path)
    output = Path(output_dir).expanduser().resolve()
    if output.exists():
        raise FileExistsError(f"Python runtime output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".firstcoder-python-runtime-", dir=output.parent) as temp_name:
        staging = Path(temp_name)
        with tarfile.open(archive, "r:gz") as bundle:
            members = bundle.getmembers()
            _validate_archive_members(members)
            runtime_members = [
                member
                for member in members
                if member.name == "python"
                or member.name.startswith(("python/bin/", "python/lib/", "python/include/"))
            ]
            if hasattr(tarfile, "data_filter"):
                bundle.extractall(staging, members=runtime_members, filter="data")
            else:
                bundle.extractall(staging, members=runtime_members)

        runtime_root = staging / "python"
        _validate_runtime(runtime_root)
        runtime_root.rename(output)
    return output


def prepare_python_runtime(
    output_dir: str | Path = DEFAULT_OUTPUT,
    *,
    python_version: str = "3.11",
) -> Path:
    output = Path(output_dir).expanduser().resolve()
    if output.exists():
        _validate_runtime(output)
        return output

    request = Request(RELEASE_API, headers={"Accept": "application/vnd.github+json"})
    with urlopen(request, timeout=30) as response:
        release = json.load(response)
    asset = select_python_runtime_asset(release, python_version=python_version)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".firstcoder-python-download-", dir=output.parent) as temp_name:
        temp_dir = Path(temp_name)
        archive_path = temp_dir / asset["name"]
        with urlopen(asset["browser_download_url"], timeout=120) as response:
            with archive_path.open("wb") as archive_file:
                shutil.copyfileobj(response, archive_file)
        extract_python_runtime_archive(archive_path, temp_dir / "runtime")
        (temp_dir / "runtime").rename(output)
    return output


def _validate_archive_members(members: list[tarfile.TarInfo]) -> None:
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "python":
            raise ValueError("Python runtime archive contains a path outside the Python root.")
        if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
            raise ValueError("Python runtime archive contains an unsupported file type.")
        if member.issym():
            target = PurePosixPath(member.linkname)
            resolved = posixpath.normpath((path.parent / target).as_posix())
            if target.is_absolute() or resolved != "python" and not resolved.startswith("python/"):
                raise ValueError("Python runtime archive contains a link outside the Python root.")
        if member.islnk():
            target = PurePosixPath(member.linkname)
            if target.is_absolute() or ".." in target.parts or not target.parts or target.parts[0] != "python":
                raise ValueError("Python runtime archive contains a link outside the Python root.")


def _validate_runtime(runtime_root: Path) -> None:
    required = (
        runtime_root / "bin" / "python3.11",
        runtime_root / "lib" / "python3.11" / "venv" / "__init__.py",
        runtime_root / "lib" / "python3.11" / "ensurepip" / "__init__.py",
    )
    if any(not path.is_file() for path in required):
        raise ValueError("Python runtime is incomplete; expected Python 3.11 with venv and ensurepip.")
    if not required[0].stat().st_mode & 0o111:
        raise ValueError("Python runtime bin/python3.11 is not executable.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载并准备 Harbor Linux x86_64 Python runtime")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--python-version", default="3.11")
    args = parser.parse_args(argv)
    output = prepare_python_runtime(args.output, python_version=args.python_version)
    print(f"Python {args.python_version} Linux x86_64 runtime ready: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
