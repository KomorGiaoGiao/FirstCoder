"""工具参数校验；基于 RuoCun tools/schema.py（MIT，见 THIRD-PARTY-NOTICES）。"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any


def parse_schema(schema: dict[str, Any], arguments: Any) -> dict[str, Any]:
    _validate(schema, arguments, "(root)")
    if not isinstance(arguments, dict):
        raise ValueError("工具参数不是合法对象")
    return deepcopy(arguments)


def _validate(schema: dict[str, Any], value: Any, field: str) -> None:
    for combinator in ("anyOf", "oneOf"):
        if combinator in schema:
            matches = 0
            for branch in schema[combinator]:
                try:
                    _validate(branch, value, field)
                except ValueError:
                    continue
                matches += 1
            if not matches or (combinator == "oneOf" and matches != 1):
                raise ValueError(f"参数 {field} 类型错误: 不符合 {combinator}")
    kinds = {
        "null": value is None, "object": isinstance(value, dict), "array": isinstance(value, list),
        "string": isinstance(value, str), "boolean": isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
    }
    expected = schema.get("type")
    if expected and not any(kinds.get(kind, False) for kind in (expected if isinstance(expected, list) else [expected])):
        raise ValueError(f"参数 {field} 类型错误: 需要 {expected}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"参数 {field} 必须是有限数值")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"参数 {field} 必须是 {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        raise ValueError(f"参数 {field} 必须是 {schema['const']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                raise ValueError(f"缺少必需参数: {name}")
        unknown = [name for name in value if name not in props]
        additional = schema.get("additionalProperties", True)
        if unknown and additional is False:
            raise ValueError(f"不支持的参数: {', '.join(unknown)}")
        for name, item in value.items():
            child = name if field == "(root)" else f"{field}.{name}"
            if name in props:
                _validate(props[name], item, child)
            elif isinstance(additional, dict):
                _validate(additional, item, child)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            raise ValueError(f"参数 {field} 数量无效")
        for i, item in enumerate(value):
            _validate(schema.get("items", {}), item, f"{field}.{i}")
    if isinstance(value, str):
        length = len(value.encode("utf-16-le", errors="surrogatepass")) // 2
        if length < schema.get("minLength", 0) or length > schema.get("maxLength", length):
            raise ValueError(f"参数 {field} 长度无效")
    if kinds["number"] and (value < schema.get("minimum", value) or value > schema.get("maximum", value)):
        raise ValueError(f"参数 {field} 超出范围")
