"""Invoke a handler directly when testing its business behavior."""
import anyio
from firstcoder.tools.types import Tool, ToolContext


def run_tool(tool: Tool, **arguments):
    return anyio.run(tool.handler, arguments, ToolContext())


def permissioned_registry(registry, manager):
    registry.permission_manager = manager
    return registry
