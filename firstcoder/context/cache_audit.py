"""Session-scoped provider cache usage and request-prefix diagnostics."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from firstcoder.context.identity import stable_json_hash
from firstcoder.context.models import utc_now_iso
from firstcoder.providers.types import ChatRequest, ChatResponse
from firstcoder.session.redaction import redact_text

_PREFIX_DIMENSIONS = ("provider", "model", "system", "tools", "tail")
_TTL_HINT_MS = 5 * 60 * 1000
_CACHE_BUST_MIN_PROMPT = 4_000
_CACHE_BUST_MIN_RATIO = 0.5

logger = logging.getLogger(__name__)


class CacheAuditRecorder:
    """Persist actual provider usage and compare adjacent request prefixes."""

    def __init__(
        self,
        *,
        store: Any,
        session_id: str,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.store = store
        self.session_id = session_id
        self.path = Path(store.root) / "cache_audit" / f"{session_id}.jsonl"
        self.enabled = _audit_enabled(env)
        self._lock = threading.RLock()
        self._previous: dict[str, dict[str, Any]] = {}
        if self.enabled:
            self._restore_latest_events()

    def record(
        self,
        request: ChatRequest,
        response: ChatResponse,
        *,
        provider: str,
        purpose: str,
        turn: int,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        now_ms = time.time_ns() // 1_000_000
        model = response.model or provider
        components = _request_components(request, provider=provider, model=model)
        fingerprints = {name: stable_json_hash(value, length=16) for name, value in components.items()}
        usage = response.usage
        input_tokens = usage.input_tokens if usage is not None else None
        hit_tokens = usage.cache_hit_tokens if usage is not None else None
        miss_tokens = usage.cache_miss_tokens if usage is not None else None
        write_tokens = usage.cache_write_tokens if usage is not None else None
        if miss_tokens is None and hit_tokens is not None and input_tokens is not None:
            miss_tokens = max(0, input_tokens - hit_tokens)
        ratio = hit_tokens / input_tokens if hit_tokens is not None and input_tokens and input_tokens > 0 else None

        with self._lock:
            previous = self._previous.get(purpose)
            changed = [
                name for name in _PREFIX_DIMENSIONS
                if previous is not None and previous["fingerprints"].get(name) != fingerprints[name]
            ]
            delta: dict[str, dict[str, Any]] = {}
            if previous is not None and previous.get("components") is not None:
                for name in changed:
                    if name in {"provider", "model"}:
                        continue
                    delta[name] = _divergence(
                        previous["components"][name],
                        components[name],
                    )
            message_delta = None
            if previous is not None:
                previous_messages = (previous.get("components") or {}).get("messages")
                if previous_messages is not None:
                    message_delta = _divergence(previous_messages, components["messages"])
                    message_delta["relation"] = (
                        "append" if _is_message_append(previous_messages, components["messages"]) else "rewrite"
                    )

            main_previous = self._previous.get("main")
            messages_vs_main = None
            if purpose == "summary" and main_previous is not None:
                main_messages = (main_previous.get("components") or {}).get("messages")
                if main_messages is not None:
                    messages_vs_main = _divergence(main_messages, components["messages"])
                    messages_vs_main["from_length"] = len(main_messages)
                    messages_vs_main["to_length"] = len(components["messages"])

            idle_ms = now_ms - int(previous["timestamp_ms"]) if previous is not None else None
            cache_bust = None
            previous_ratio = previous.get("ratio") if previous is not None else None
            if (
                ratio is not None
                and previous_ratio is not None
                and previous.get("provider") == provider
                and previous.get("model") == model
                and input_tokens is not None
                and input_tokens >= _CACHE_BUST_MIN_PROMPT
                and previous_ratio >= _CACHE_BUST_MIN_RATIO
                and previous_ratio - ratio >= _CACHE_BUST_MIN_RATIO
            ):
                cache_bust = {
                    "from_ratio": previous_ratio,
                    "to_ratio": ratio,
                    "prompt_tokens": input_tokens,
                    "changed": changed,
                }
                logger.warning(
                    "[cache] hit ratio dropped from %.0f%% to %.0f%% for %s (%s)",
                    previous_ratio * 100,
                    ratio * 100,
                    model,
                    ",".join(changed) or "request prefix unchanged",
                )

            ttl_suspected = bool(
                ratio is not None
                and ratio < 0.3
                and input_tokens is not None
                and input_tokens >= _CACHE_BUST_MIN_PROMPT
                and previous is not None
                and not any(name in changed for name in ("provider", "model", "system", "tools"))
                and idle_ms is not None
                and idle_ms > _TTL_HINT_MS
                and previous.get("provider") == provider
                and previous.get("model") == model
            )
            event_payload: dict[str, Any] = {
                "schema_version": 1,
                "request_id": stable_json_hash(
                    {"session_id": self.session_id, "purpose": purpose, "turn": turn, "ts": now_ms},
                    length=24,
                ),
                "provider": provider,
                "model": model,
                "purpose": purpose,
                "turn": turn,
                "input_tokens": input_tokens,
                "output_tokens": usage.output_tokens if usage is not None else None,
                "cache_hit_tokens": hit_tokens,
                "cache_miss_tokens": miss_tokens,
                "cache_write_tokens": write_tokens,
                "cache_hit_ratio": ratio,
                "usage_reported": usage is not None,
                "cache_usage_reported": any(value is not None for value in (hit_tokens, miss_tokens, write_tokens)),
                "fingerprints": fingerprints,
                "changed": changed,
                "delta": delta,
                "message_delta": message_delta,
                "messages_vs_main": messages_vs_main,
                "idle_ms": idle_ms,
                "ttl_suspected": ttl_suspected,
                "cache_bust": cache_bust,
                "timestamp_ms": now_ms,
                "created_at": utc_now_iso(),
            }
            self._previous[purpose] = {
                "provider": provider,
                "model": model,
                "fingerprints": fingerprints,
                "components": components,
                "ratio": ratio,
                "timestamp_ms": now_ms,
            }
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(event_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                    file.write("\n")
            except OSError:
                logger.debug("cache audit write failed", exc_info=True)
        return event_payload

    def _restore_latest_events(self) -> None:
        try:
            events = load_cache_audit_events(self.store.root, self.session_id)
        except OSError:
            return
        for event in events:
            payload = event
            purpose = payload.get("purpose")
            fingerprints = payload.get("fingerprints")
            timestamp_ms = payload.get("timestamp_ms")
            if (
                not isinstance(purpose, str)
                or not isinstance(fingerprints, dict)
                or not isinstance(timestamp_ms, int)
            ):
                continue
            self._previous[purpose] = {
                "provider": payload.get("provider"),
                "model": payload.get("model"),
                "fingerprints": fingerprints,
                "components": None,
                "ratio": payload.get("cache_hit_ratio"),
                "timestamp_ms": timestamp_ms,
            }


def load_cache_audit_events(root: str | Path, session_id: str) -> list[dict[str, Any]]:
    path = Path(root) / "cache_audit" / f"{session_id}.jsonl"
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                records.append(payload)
    return records


def format_cache_audit_report(events: Sequence[Mapping[str, Any]], *, session_id: str, limit: int = 30) -> str:
    records = list(events)
    if not records:
        return f"Cache audit is empty for session {session_id}."

    grouped: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"requests": 0, "input": 0, "output": 0, "hit": 0, "miss": 0, "write": 0, "known_hit": 0}
    )
    for item in records:
        key = (str(item.get("provider") or "unknown"), str(item.get("model") or "unknown"))
        totals = grouped[key]
        totals["requests"] += 1
        totals["input"] += _nonnegative_int(item.get("input_tokens"))
        totals["output"] += _nonnegative_int(item.get("output_tokens"))
        totals["hit"] += _nonnegative_int(item.get("cache_hit_tokens"))
        totals["miss"] += _nonnegative_int(item.get("cache_miss_tokens"))
        totals["write"] += _nonnegative_int(item.get("cache_write_tokens"))
        totals["known_hit"] += int(item.get("cache_hit_tokens") is not None)

    lines = [f"Cache audit · session {session_id}", f"Requests: {len(records)}"]
    for (provider, model), totals in sorted(grouped.items()):
        ratio = totals["hit"] / totals["input"] if totals["known_hit"] and totals["input"] else None
        ratio_text = f"{ratio:.1%}" if ratio is not None else "unknown"
        lines.append(
            f"{provider}/{model}: input {totals['input']}, hit {totals['hit']} ({ratio_text}), "
            f"miss {totals['miss']}, cache writes {totals['write']}, output {totals['output']}"
        )

    recent = records[-limit:]
    lines.append(f"Recent requests: {len(recent)} of {len(records)}")
    for item in recent:
        ratio = item.get("cache_hit_ratio")
        ratio_text = f"{ratio:.0%}" if isinstance(ratio, int | float) else "unknown"
        input_tokens = item.get("input_tokens")
        hit_tokens = item.get("cache_hit_tokens")
        miss_tokens = item.get("cache_miss_tokens")
        row = (
            f"t{item.get('turn', '?')} {item.get('purpose', 'main')} {item.get('model', 'unknown')} "
            f"input={input_tokens if input_tokens is not None else '?'} "
            f"hit={hit_tokens if hit_tokens is not None else '?'} "
            f"miss={miss_tokens if miss_tokens is not None else '?'} ratio={ratio_text}"
        )
        flags = list(item.get("changed") or [])
        if item.get("cache_bust"):
            flags.append("cache-bust")
        if item.get("ttl_suspected"):
            flags.append("possible-TTL-expiry")
        if flags:
            row += " flags=" + "/".join(flags)
        lines.append(row)
        delta = item.get("delta") or {}
        for dimension, value in delta.items():
            if isinstance(value, dict):
                lines.append(
                    f"  {dimension}: firstDiffAt={value.get('first_diff_at')} "
                    f"{value.get('from_length')}->{value.get('to_length')} sample={value.get('sample', '')!r}"
                )
        message_delta = item.get("message_delta")
        if isinstance(message_delta, dict):
            lines.append(
                f"  messages: {message_delta.get('relation')} firstDiffAt={message_delta.get('first_diff_at')} "
                f"sample={message_delta.get('sample', '')!r}"
            )
        messages_vs_main = item.get("messages_vs_main")
        if isinstance(messages_vs_main, dict):
            lines.append(
                f"  messages vs main: firstDiffAt={messages_vs_main.get('first_diff_at')} "
                f"{messages_vs_main.get('from_length')}->{messages_vs_main.get('to_length')} "
                f"sample={messages_vs_main.get('sample', '')!r}"
            )
    lines.append("Possible TTL expiry is a local idle-time heuristic, not a provider-confirmed cause.")
    return "\n".join(lines)


def _audit_enabled(env: Mapping[str, str] | None) -> bool:
    values = os.environ if env is None else env
    specific = values.get("FIRSTCODER_CACHE_AUDIT")
    if specific == "0":
        return False
    if specific == "1":
        return True
    return values.get("FIRSTCODER_AUDIT") != "0"


def _request_components(request: ChatRequest, *, provider: str, model: str) -> dict[str, str]:
    messages = [asdict(message) for message in request.messages]
    systems = [message for message in messages if message.get("role") == "system"]
    tail = messages[-1:] if messages else []
    return {
        "provider": provider,
        "model": model,
        "system": _compact_json(systems),
        "tools": _compact_json([asdict(tool) for tool in request.tools]),
        "tail": _compact_json(tail),
        "messages": _compact_json(messages),
    }


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _divergence(previous: str, current: str) -> dict[str, Any]:
    left = previous.encode("utf-16-le", errors="surrogatepass")
    right = current.encode("utf-16-le", errors="surrogatepass")
    byte_offset = 0
    common_limit = min(len(left), len(right))
    while byte_offset < common_limit and left[byte_offset:byte_offset + 2] == right[byte_offset:byte_offset + 2]:
        byte_offset += 2
    offset = byte_offset // 2
    sample = right[byte_offset:byte_offset + 320].decode("utf-16-le", errors="surrogatepass")
    return {
        "first_diff_at": offset,
        "from_length": len(left) // 2,
        "to_length": len(right) // 2,
        "sample": redact_text(sample)[:160],
    }


def _is_message_append(previous: str, current: str) -> bool:
    if not previous.endswith("]") or not current.endswith("]"):
        return False
    prefix = previous[:-1]
    return current.startswith(prefix + ",") or current == previous


def _nonnegative_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
