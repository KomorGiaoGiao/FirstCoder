"""工具层共享类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import anyio

from firstcoder.providers.types import ToolDefinition

if TYPE_CHECKING:
    from firstcoder.permissions.types import PermissionAction
    from firstcoder.runtime.cancellation import CancellationToken


@dataclass(slots=True)
class ToolResult:
    """一次工具执行后的结构化结果。

    agent 后续会把这个结果转换成 `role="tool"` 的消息，再发回模型。
    `content` 是给模型看的主要文本，`data` 保留结构化信息，方便 UI 展示。
    """

    name: str
    ok: bool
    content: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


Capability = Literal["read", "write", "exec", "plan", "network"]


@dataclass(slots=True)
class ToolContext:
    """当前调用绑定的目录、取消状态和服务；不进入 provider schema。"""

    workspace_root: Path = field(default_factory=Path.cwd)
    cwd: Path | None = None
    cancellation_token: CancellationToken | None = None
    search_tools: Callable[[str], str] | None = None
    call_id: str | None = None
    mode: str = "normal"

    def check_cancelled(self) -> None:
        if self.cancellation_token is not None:
            self.cancellation_token.raise_if_cancelled()


@dataclass(slots=True)
class ToolPermissionSpec:
    """工具的程序侧权限声明。

    这个声明不进入模型可见 schema，只给权限 wrapper 用来构造
    `PermissionRequest`。支持从工具参数中取 target/cwd。
    """

    action: PermissionAction
    target_arg: str | None = None
    target_value: str | None = None
    target_builder: Callable[[dict[str, Any]], str] | None = None
    cwd_arg: str | None = None
    reason: str = ""
    allow_always: bool = True
    allow_auto: bool = True


@dataclass(slots=True)
class Tool:
    """RuoCun 风格工具契约：schema、能力声明与异步处理器。"""

    name: str
    description: str
    schema: dict[str, Any]
    capability: Capability
    handler: Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]
    description_en: str | None = None
    should_defer: bool = False
    persistent_effect: bool = False
    permission: ToolPermissionSpec | None = None

    @property
    def definition(self) -> ToolDefinition:
        """仅在 provider 边界转换为传输类型。"""
        return ToolDefinition(name=self.name, description=self.description, parameters=self.schema)

    @classmethod
    def from_function(
        cls,
        definition: ToolDefinition,
        function: Callable[..., ToolResult],
        permission: ToolPermissionSpec | None = None,
        *,
        capability: Capability | None = None,
        persistent_effect: bool | None = None,
    ) -> Tool:
        """把同步业务服务适配为异步 handler，不保留第二套执行接口。"""
        async def handler(arguments: dict[str, Any], context: ToolContext) -> ToolResult:
            context.check_cancelled()
            from firstcoder.runtime.cancellation import cancellation_context
            def run() -> ToolResult:
                with cancellation_context(context.cancellation_token):
                    result = function(**arguments)
                    result.name = definition.name
                    return result
            return await anyio.to_thread.run_sync(run)

        effect_names = {"task_create", "task_update", "task_revise", "task_boundary", "load_skill",
                        "process_stop", "background_cancel", "think", "ask_user"}
        if capability is None:
            if definition.name in {"write", "edit", "delete", "apply_patch", "Write", "Edit"}:
                capability = "write"
            elif definition.name in {"shell", "python_exec", "Bash", "diagnostics", "process_start", "delegate"} or definition.name.startswith("mcp__"):
                capability = "exec"
            elif definition.name in {"fetch", "web_search"}:
                capability = "network"
            elif definition.name in effect_names:
                capability = "plan"
            else:
                capability = "read"
        effect = capability in {"write", "exec"} or definition.name in effect_names
        return cls(definition.name, definition.description, definition.parameters, capability,
                   handler, persistent_effect=effect if persistent_effect is None else persistent_effect,
                   permission=permission)


def make_error_result(name: str, message: str, **data: Any) -> ToolResult:
    """创建统一的失败结果，避免各工具重复拼接错误结构。"""

    return ToolResult(name=name, ok=False, content=message, data=data, error=message)


def make_text_result(name: str, content: str, **data: Any) -> ToolResult:
    """创建统一的成功文本结果。"""

    return ToolResult(name=name, ok=True, content=content, data=data)
