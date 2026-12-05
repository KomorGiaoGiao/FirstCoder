"""Activate deferred definitions using the current registry context."""
from firstcoder.tools.types import Tool, ToolContext, make_text_result


def create_tool_search() -> Tool:
    async def handler(args: dict, context: ToolContext):
        return make_text_result("ToolSearch", context.search_tools(args["query"]) if context.search_tools else "当前没有工具搜索服务。")
    return Tool("ToolSearch", "Search and activate deferred tools by name or capability; use the returned schema on the next call.",
                {"type": "object", "properties": {"query": {"type": "string", "minLength": 1}},
                 "required": ["query"], "additionalProperties": False}, "read", handler)
