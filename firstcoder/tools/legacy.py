"""Exact translation for persisted pending calls, never ordinary model dispatch."""
from __future__ import annotations
from copy import deepcopy
import sys
import os
import shlex
import subprocess
from firstcoder.providers.types import ToolCall

LEGACY_PENDING_NAMES = {"view": "Read", "ls": "ListDir", "grep": "Grep", "glob": "Glob",
                        "write": "Write", "edit": "Edit", "shell": "Bash"}


def translate_pending_call(call: ToolCall) -> ToolCall:
    arguments = deepcopy(call.arguments)
    name = LEGACY_PENDING_NAMES.get(call.name, call.name)
    if call.name == "python_exec" and isinstance(arguments, dict) and isinstance(arguments.get("code"), str):
        code = arguments.pop("code")
        if os.name == "nt":
            import base64
            encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
            code = f"import base64;exec(compile(base64.b64decode('{encoded}'),'<string>','exec'))"
        argv = [sys.executable, "-c", code]
        arguments["command"] = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        name = "Bash"
    return ToolCall(id=call.id, name=name, arguments=arguments)
