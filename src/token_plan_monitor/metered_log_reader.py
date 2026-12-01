"""Passive read-only incremental reader for local Coding Agent session JSONL logs.

Reads token usage records without requiring proxy configuration:
- Claude Code: ``~/.claude/projects/**/*.jsonl``
- Codex: ``~/.codex/sessions/**/*.jsonl``

Maintains in-memory ``(mtime_ns, byte_offset)`` cursors, never writes or locks
agent files, and strips all message/prompt text immediately during parsing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .metered_models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    TokenUsageBreakdown,
)
from .metered_pricing import ModelPriceRule, estimate_cost
from .models import datetime_from_iso

CLAUDE_LOG_ACCOUNT_ID = "local_claude_log"
CODEX_LOG_ACCOUNT_ID = "local_codex_log"
MAX_FILES_PER_ROOT = 200
MAX_READ_BYTES_PER_FILE = 1024 * 1024


@dataclass
class _FileCursor:
    mtime_ns: int
    offset: int


class MeteredLogReader:
    """Incrementally tails Claude Code and Codex JSONL session logs for token usage."""

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
    ) -> None:
        home = Path.home()
        self.claude_root = claude_root or (home / ".claude" / "projects")
        self.codex_root = codex_root or (home / ".codex" / "sessions")
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._cursors: dict[Path, _FileCursor] = {}

    def poll(self, config: MeteredLogReaderConfig) -> list[MeteredLedgerEvent]:
        if not config.enabled:
            return []
        overrides = self._pricing_overrides()
        events: list[MeteredLedgerEvent] = []
        if config.claude_enabled:
            events.extend(self._scan_root(self.claude_root, kind="claude", overrides=overrides))
        if config.codex_enabled:
            events.extend(self._scan_root(self.codex_root, kind="codex", overrides=overrides))
        return events

    def _scan_root(
        self,
        root: Path,
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
    ) -> list[MeteredLedgerEvent]:
        if not root.is_dir():
            return []
        try:
            candidates = sorted(
                root.rglob("*.jsonl"),
                key=lambda p: p.stat().st_mtime_ns if p.exists() else 0,
                reverse=True,
            )[:MAX_FILES_PER_ROOT]
        except OSError:
            return []

        events: list[MeteredLedgerEvent] = []
        for path in candidates:
            try:
                st = path.stat()
            except OSError:
                continue
            cursor = self._cursors.get(path)
            if cursor is not None and cursor.mtime_ns == st.st_mtime_ns and cursor.offset >= st.st_size:
                continue
            start_offset = 0
            if cursor is not None and cursor.offset <= st.st_size:
                start_offset = cursor.offset
            try:
                with path.open("rb") as handle:
                    handle.seek(start_offset)
                    chunk = handle.read(MAX_READ_BYTES_PER_FILE)
                    new_offset = handle.tell()
            except OSError:
                continue
            # Only advance up to the last complete newline so partial lines aren't dropped
            last_nl = chunk.rfind(b"\n")
            if last_nl < 0:
                continue
            complete = chunk[: last_nl + 1]
            consumed_offset = start_offset + len(complete)
            self._cursors[path] = _FileCursor(mtime_ns=st.st_mtime_ns, offset=min(consumed_offset, new_offset))

            for line_no, raw_line in enumerate(complete.decode("utf-8", errors="replace").splitlines()):
                if not raw_line.strip():
                    continue
                ev = (
                    _parse_claude_line(raw_line, path=path, offset_hint=start_offset + line_no, overrides=overrides)
                    if kind == "claude"
                    else _parse_codex_line(raw_line, path=path, offset_hint=start_offset + line_no, overrides=overrides)
                )
                if ev is not None:
                    events.append(ev)
        return events


def _parse_claude_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
) -> MeteredLedgerEvent | None:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    message = obj.get("message")
    if not isinstance(message, dict):
        return None
    usage_obj = message.get("usage")
    if not isinstance(usage_obj, dict):
        return None

    in_tok = _non_neg(usage_obj.get("input_tokens", 0))
    out_tok = _non_neg(usage_obj.get("output_tokens", 0))
    cache_read = _non_neg(usage_obj.get("cache_read_input_tokens", 0))
    cache_write = _non_neg(usage_obj.get("cache_creation_input_tokens", 0))
    if in_tok + out_tok + cache_read + cache_write == 0:
        return None

    model = str(message.get("model") or "claude").strip()
    ts = _parse_log_timestamp(obj.get("timestamp"))
    raw_id = obj.get("requestId") or obj.get("uuid") or f"{path.name}:{offset_hint}"
    event_id = "cl-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        requests=1,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
    )


def _parse_codex_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
) -> MeteredLedgerEvent | None:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else obj
    usage_obj: dict[str, Any] | None = None
    if isinstance(payload.get("info"), dict) and isinstance(payload["info"].get("last_token_usage"), dict):
        usage_obj = payload["info"]["last_token_usage"]
    elif isinstance(payload.get("usage"), dict):
        usage_obj = payload["usage"]
    elif obj.get("type") == "token_count" and isinstance(obj.get("usage"), dict):
        usage_obj = obj["usage"]

    if not isinstance(usage_obj, dict):
        return None

    in_tok = _non_neg(usage_obj.get("input_tokens", usage_obj.get("prompt_tokens", 0)))
    cached = _non_neg(usage_obj.get("cached_input_tokens", usage_obj.get("cache_read_input_tokens", 0)))
    if cached > 0 and cached <= in_tok:
        in_tok -= cached
    out_tok = _non_neg(usage_obj.get("output_tokens", usage_obj.get("completion_tokens", 0)))
    reasoning = _non_neg(usage_obj.get("reasoning_output_tokens", usage_obj.get("reasoning_tokens", 0)))
    if in_tok + out_tok + cached + reasoning == 0:
        return None

    model = str(payload.get("model") or obj.get("model") or "gpt-5").strip()
    ts = _parse_log_timestamp(obj.get("timestamp") or payload.get("timestamp"))
    raw_id = obj.get("id") or payload.get("id") or f"{path.name}:{offset_hint}:{ts.isoformat()}"
    event_id = "cx-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cached,
        reasoning_tokens=reasoning,
        requests=1,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=CODEX_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model=model,
        usage=usage,
        estimated_cost=est.cost,
        cache_saved_cost=est.cache_saved,
        currency=est.currency,
        pricing_rule_id=est.rule_id,
        status_code=200,
        latency_ms=0,
        source="local_log",
    )


def _parse_log_timestamp(raw: Any) -> datetime:
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime_from_iso(raw)
            if parsed is not None:
                return parsed
        except ValueError:
            pass
    return datetime.now(UTC)


def _non_neg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
