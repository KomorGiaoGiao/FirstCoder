"""工具定义、可见性、校验和异步派发的唯一注册表。"""
from __future__ import annotations

import json
from copy import deepcopy
from difflib import get_close_matches
from typing import Any, Callable

import anyio

from firstcoder.permissions.types import PermissionDecisionKind
from firstcoder.providers.types import ToolDefinition
from firstcoder.tools.schema import parse_schema
from firstcoder.tools.types import Tool, ToolContext, ToolResult, make_error_result


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None, *, permission_manager=None) -> None:
        self._tools: dict[str, Tool] = {}
        self._activated: set[str] = set()
        self.permission_manager = permission_manager
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"工具已存在：{tool.name}")
        self._tools[tool.name] = tool

    def definitions(self, *, mode: str = "normal", lang: str = "zh",
                    predicate: Callable[[Tool], bool] | None = None) -> list[ToolDefinition]:
        return [ToolDefinition(t.name, t.description_en if lang == "en" and t.description_en else t.description,
                               deepcopy(t.schema)) for t in self._tools.values()
                if self.is_visible(t.name, mode=mode) and (predicate is None or predicate(t))]

    def is_visible(self, name: str, *, mode: str = "normal") -> bool:
        tool = self.get(name)
        return bool(tool and (not tool.should_defer or name in self._activated)
                    and (mode != "plan" or (tool.capability not in {"write", "exec"} and not name.startswith("mcp__"))))

    def search_and_activate(self, query: str) -> str:
        query = query.strip().casefold()
        if not query:
            return "请提供搜索关键词。"
        hits = [t for t in self.tools() if t.should_defer and
                (query in t.name.casefold() or query in t.description.casefold())]
        self.activate([t.name for t in hits])
        return "\n\n".join(f"{t.name}: {t.description}\n参数: {json.dumps(t.schema, ensure_ascii=False)}" for t in hits) or "没有匹配的延迟工具。"

    def activate(self, names) -> None:
        self._activated.update(name for name in names if name in self._tools)

    def reset_mcp_visibility(self) -> None:
        self._activated.difference_update({name for name in self._activated if name.startswith("mcp__")})

    def names(self) -> list[str]:
        return list(self._tools)

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def validate(self, name: str, arguments: dict[str, Any] | str | None, *, mode: str = "normal") -> dict[str, Any]:
        tool = self.get(name)
        if tool is None:
            names = self.names()
            suggestions = get_close_matches(name, names, n=1, cutoff=0.3)
            if "exec" in name.casefold() and "Bash" in names:
                suggestions = ["Bash"]
            hint = f"；建议使用 {suggestions[0]}" if suggestions else ""
            raise ValueError(f"未知工具：{name}{hint}。可用工具：{', '.join(names)}")
        if mode == "plan" and (tool.capability in {"write", "exec"} or name.startswith("mcp__")):
            raise ValueError(f"plan 模式不允许调用 {name}。")
        if not self.is_visible(name, mode=mode):
            raise ValueError(f"{name} 尚未激活；先用 ToolSearch 搜索该工具，再按完整参数调用。")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ValueError("工具参数不是合法对象")
        try:
            return parse_schema(tool.schema, arguments)
        except ValueError as exc:
            raise ValueError(f"{exc}。{name} 接受的参数: {json.dumps(tool.schema, ensure_ascii=False)}") from exc

    def preflight(self, name: str, arguments=None, *, context: ToolContext | None = None):
        if self.permission_manager is None:
            return None
        try:
            args = self.validate(name, arguments, mode=context.mode if context else "normal")
        except ValueError:
            return None
        tool = self._tools[name]
        if tool.permission is None:
            return None
        from firstcoder.tools.permission_requests import permission_request_for_tool
        from firstcoder.permissions.types import PermissionDecision, PermissionRequest
        try:
            request = permission_request_for_tool(tool, args)
            request = self.permission_manager.normalize_request(request)
            decision = self.permission_manager.preflight(request)
        except ValueError as exc:
            request = PermissionRequest(id=f"perm_{name}_invalid", action=tool.permission.action,
                                        target="", reason=str(exc), metadata={"tool_name": name, "arguments": args})
            decision = PermissionDecision(kind=PermissionDecisionKind.DENY, reason=str(exc))
        return tool, args, request, decision

    async def dispatch(self, name: str, arguments, context: ToolContext, *, authorized: bool = False) -> ToolResult:
        try:
            args = self.validate(name, arguments, mode=context.mode)
        except ValueError as exc:
            return make_error_result(name, str(exc), execution_outcome="not_started")
        if not authorized and (preflight := self.preflight(name, args, context=context)) is not None:
            _, _, request, decision = preflight
            from firstcoder.tools.permission_results import make_permission_confirmation_result, make_permission_denied_result
            if decision.kind == PermissionDecisionKind.DENY:
                return make_permission_denied_result(tool_name=name, request=request, decision=decision)
            if decision.kind == PermissionDecisionKind.ASK:
                return make_permission_confirmation_result(tool_name=name, request=request,
                    confirmation=self.permission_manager.build_confirmation(request))
        context.check_cancelled()
        try:
            result = await self._tools[name].handler(args, context)
            if result.ok and name == "mcp_tool_search":
                payload = result.data.get("mcp_tool_search", {})
                names = payload.get("activated_tools", []) if isinstance(payload, dict) else []
                self.activate(n for n in names if isinstance(n, str) and n.startswith("mcp__"))
            return result
        except Exception as exc:
            from firstcoder.runtime.cancellation import AgentCancelledError
            if isinstance(exc, AgentCancelledError):
                raise
            return make_error_result(name, f"工具执行失败：{exc}",
                **({"execution_outcome": "unknown"} if self._tools[name].persistent_effect else {}))

    def execute(self, name: str, arguments=None, *, authorized: bool = False, context: ToolContext | None = None) -> ToolResult:
        from firstcoder.runtime.cancellation import current_cancellation_token
        ctx = context or ToolContext(cancellation_token=current_cancellation_token(), search_tools=self.search_and_activate)
        async def run():
            return await self.dispatch(name, arguments, ctx, authorized=authorized)
        return anyio.run(run)
