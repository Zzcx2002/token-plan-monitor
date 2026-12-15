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
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import (
    MtimeDirCache,
    codex_date_prefixes,
    default_agent_log_roots,
    is_unsafe_path,
)
from ..core.atomic_io import atomic_write_json
from ..core.models import datetime_from_iso
from .log_scan_state import CursorLRU, content_fingerprint, merge_cursor_entries
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    TokenUsageBreakdown,
)
from .pricing import ModelPriceRule, estimate_cost

logger = logging.getLogger(__name__)

CLAUDE_LOG_ACCOUNT_ID = "local_claude_log"
CODEX_LOG_ACCOUNT_ID = "local_codex_log"
ANTIGRAVITY_LOG_ACCOUNT_ID = "local_antigravity_log"
LOCAL_LOG_ACCOUNT_IDS = frozenset((
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    ANTIGRAVITY_LOG_ACCOUNT_ID,
))
MAX_FILES_PER_ROOT = 200
MAX_READ_BYTES_PER_FILE = 1024 * 1024
MAX_PERSISTED_CURSORS = 1000
MAX_TRACKED_CURSORS = MAX_PERSISTED_CURSORS
_DIR_CACHE_TTL_SECONDS = 15.0
_FULL_CODEX_SCAN_SECONDS = 60.0


@dataclass
class _FileCursor:
    mtime_ns: int
    offset: int
    last_model: str = ""
    last_total_tokens: int = -1


class MeteredLogReader:
    """Incrementally tails Claude Code and Codex JSONL session logs for token usage."""

    def __init__(
        self,
        *,
        claude_root: Path | None = None,
        codex_root: Path | None = None,
        antigravity_root: Path | None = None,
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
        cursor_path: Path | None = None,
    ) -> None:
        default_claude, default_codex, default_antigravity = default_agent_log_roots()
        self.claude_root = claude_root or default_claude
        self.codex_root = codex_root or default_codex
        self.antigravity_root = antigravity_root or default_antigravity
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._cursor_path = cursor_path
        self._cursors: CursorLRU[_FileCursor] = CursorLRU(MAX_TRACKED_CURSORS)
        self._dir_cache: dict[tuple[str, Path], tuple[int, float, list[Path]]] = {}
        self._mtime_dir_cache = MtimeDirCache()
        self._last_codex_full_scan: float = -1.0
        self._codex_root_mtime_ns: int = -1
        self._cursors_dirty: bool = False
        self._load_cursors()

    def _set_cursor(self, path: Path, cursor: _FileCursor) -> None:
        self._cursors.touch(path, cursor)

    def _load_cursors(self) -> None:
        if self._cursor_path is None:
            return
        try:
            raw = json.loads(self._cursor_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        entries = raw.get("cursors")
        if not isinstance(entries, dict):
            return
        # Persisted payload is newest-mtime first; insert oldest first so LRU
        # eviction (if the disk cap exceeds MAX_TRACKED_CURSORS) drops oldest.
        for raw_path, info in reversed(list(entries.items())):
            if not isinstance(raw_path, str) or not isinstance(info, dict):
                continue
            mtime_ns = info.get("mtime_ns")
            offset = info.get("offset")
            if (
                isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool) and mtime_ns >= 0
                and isinstance(offset, int) and not isinstance(offset, bool) and offset >= 0
            ):
                last_model = info.get("last_model")
                last_total = info.get("last_total_tokens")
                self._set_cursor(
                    Path(raw_path),
                    _FileCursor(
                        mtime_ns=mtime_ns,
                        offset=offset,
                        last_model=last_model if isinstance(last_model, str) else "",
                        last_total_tokens=(
                            last_total
                            if isinstance(last_total, int) and not isinstance(last_total, bool)
                            else -1
                        ),
                    ),
                )

    def _save_cursors(self) -> None:
        if self._cursor_path is None:
            return
        current = {
            str(p): {
                "mtime_ns": cur.mtime_ns,
                "offset": cur.offset,
                "last_model": cur.last_model,
                "last_total_tokens": cur.last_total_tokens,
            }
            for p, cur in self._cursors.items()
        }
        payload = {
            "v": 1,
            "cursors": merge_cursor_entries(self._cursor_path, current, MAX_PERSISTED_CURSORS),
        }
        try:
            atomic_write_json(
                self._cursor_path,
                payload,
                indent=None,
                separators=(",", ":"),
                fsync=False,
            )
        except OSError:
            logger.warning("Could not persist log reader cursors")

    def poll(
        self,
        config: MeteredLogReaderConfig,
        *,
        commit: bool = True,
    ) -> list[MeteredLedgerEvent]:
        if not config.enabled:
            return []
        overrides = self._pricing_overrides()
        events: list[MeteredLedgerEvent] = []
        dirty = False
        if config.claude_enabled:
            evs, d1 = self._scan_root(self.claude_root, kind="claude", overrides=overrides)
            events.extend(evs)
            dirty = dirty or d1
        if config.codex_enabled:
            evs, d2 = self._scan_root(self.codex_root, kind="codex", overrides=overrides)
            events.extend(evs)
            dirty = dirty or d2
        if config.antigravity_enabled:
            evs, d3 = self._scan_antigravity_root(self.antigravity_root, overrides=overrides)
            events.extend(evs)
            dirty = dirty or d3
        if dirty:
            self._cursors_dirty = True
            if commit:
                self.commit_cursors()
        return events

    def commit_cursors(self) -> None:
        """Persist updated cursors to disk when dirty."""
        if self._cursors_dirty:
            self._save_cursors()
            self._cursors_dirty = False

    def snapshot_cursors(self) -> OrderedDict[Path, _FileCursor]:
        """Return a shallow copy of in-memory cursors for rollback on persist failure."""
        return self._cursors.snapshot()

    def restore_cursors(self, snapshot: OrderedDict[Path, _FileCursor]) -> None:
        """Restore in-memory cursors after a failed downstream event persist."""
        self._cursors.restore(snapshot)
        self._cursors_dirty = False

    def _scan_antigravity_root(
        self,
        root: Path,
        *,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        """Scan only ``<conv_id>/.system_generated/logs/transcript.jsonl`` (never transcript_full.jsonl)."""
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return [], False
            root_st = root.stat()
            now_mono = time.monotonic()
            cached = self._dir_cache.get(("antigravity", root))
            stat_pairs: list[tuple[Path, os.stat_result]] = []
            if cached is not None and cached[0] == root_st.st_mtime_ns and (now_mono - cached[1]) < _DIR_CACHE_TTL_SECONDS:
                for transcript in cached[2]:
                    try:
                        if (
                            is_unsafe_path(transcript.parent.parent.parent)
                            or is_unsafe_path(transcript.parent.parent)
                            or is_unsafe_path(transcript.parent)
                            or is_unsafe_path(transcript)
                            or not transcript.is_file()
                        ):
                            continue
                        stat_pairs.append((transcript, transcript.stat()))
                    except OSError:
                        continue
            else:
                cached_paths: list[Path] = []
                for entry in root.iterdir():
                    try:
                        if is_unsafe_path(entry) or not entry.is_dir():
                            continue
                        sys_gen = entry / ".system_generated"
                        logs_dir = sys_gen / "logs"
                        transcript = logs_dir / "transcript.jsonl"
                        if (
                            is_unsafe_path(sys_gen)
                            or is_unsafe_path(logs_dir)
                            or is_unsafe_path(transcript)
                            or not transcript.is_file()
                        ):
                            continue
                        cached_paths.append(transcript)
                        stat_pairs.append((transcript, transcript.stat()))
                    except OSError:
                        continue
                self._dir_cache[("antigravity", root)] = (root_st.st_mtime_ns, now_mono, cached_paths)
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(candidates, kind="antigravity", overrides=overrides)

    def _scan_root(
        self,
        root: Path,
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        try:
            if not root.is_dir() or is_unsafe_path(root):
                return [], False
            root_st = root.stat()
            now_mono = time.monotonic()
            prefixes: tuple[str, ...] | None = None
            if kind == "codex":
                if (
                    self._last_codex_full_scan >= 0.0
                    and (
                        self._codex_root_mtime_ns == root_st.st_mtime_ns
                        or (now_mono - self._last_codex_full_scan) < _FULL_CODEX_SCAN_SECONDS
                    )
                ):
                    prefixes = codex_date_prefixes(datetime.now(UTC))
                else:
                    self._last_codex_full_scan = now_mono
                    self._codex_root_mtime_ns = root_st.st_mtime_ns
            stat_pairs = self._mtime_dir_cache.walk_jsonl(root, allowed_date_prefixes=prefixes)
            stat_pairs.sort(key=lambda pair: pair[1].st_mtime_ns, reverse=True)
            candidates = stat_pairs[:MAX_FILES_PER_ROOT]
        except OSError:
            return [], False
        return self._scan_candidates(candidates, kind=kind, overrides=overrides)

    def _scan_candidates(
        self,
        candidates: list[tuple[Path, os.stat_result]],
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
    ) -> tuple[list[MeteredLedgerEvent], bool]:

        events: list[MeteredLedgerEvent] = []
        dirty = False
        for path, st in candidates:
            cursor = self._cursors.get(path)
            if cursor is not None and cursor.mtime_ns == st.st_mtime_ns and cursor.offset >= st.st_size:
                continue
            start_offset = 0
            last_model = ""
            last_total = -1
            if cursor is not None and cursor.offset <= st.st_size:
                start_offset = cursor.offset
                last_model = cursor.last_model
                last_total = cursor.last_total_tokens
            try:
                with path.open("rb") as handle:
                    handle.seek(start_offset)
                    chunk = handle.read(MAX_READ_BYTES_PER_FILE)
                    new_offset = handle.tell()
                    last_nl = chunk.rfind(b"\n")
                    if last_nl < 0:
                        if len(chunk) < MAX_READ_BYTES_PER_FILE:
                            continue
                        skipped_to = start_offset + len(chunk)
                        while True:
                            more = handle.read(MAX_READ_BYTES_PER_FILE)
                            if not more:
                                break
                            nl_idx = more.find(b"\n")
                            if nl_idx >= 0:
                                skipped_to += nl_idx + 1
                                break
                            skipped_to += len(more)
                        logger.warning(
                            "Skipped oversized log line (>%d bytes) in %s",
                            MAX_READ_BYTES_PER_FILE,
                            path.name,
                        )
                        self._set_cursor(
                            path,
                            _FileCursor(
                                mtime_ns=st.st_mtime_ns,
                                offset=skipped_to,
                                last_model=last_model,
                                last_total_tokens=last_total,
                            ),
                        )
                        dirty = True
                        continue
            except OSError:
                continue

            complete = chunk[: last_nl + 1]
            consumed_offset = start_offset + len(complete)

            fallback_ts = datetime.fromtimestamp(st.st_mtime, tz=UTC)
            line_offset = start_offset
            for raw_bytes in complete[:-1].split(b"\n"):
                line_len = len(raw_bytes) + 1
                raw_line = raw_bytes.decode("utf-8", errors="replace").rstrip("\r")
                if raw_line.strip():
                    if kind == "claude":
                        ev = _parse_claude_line(
                            raw_line,
                            path=path,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_ts=fallback_ts,
                        )
                    elif kind == "antigravity":
                        conv_id = path.parent.parent.parent.name
                        ev = _parse_antigravity_line(
                            raw_line,
                            path=path,
                            conv_id=conv_id,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_ts=fallback_ts,
                        )
                    else:
                        ev, last_model, last_total = _parse_codex_line_with_state(
                            raw_line,
                            path=path,
                            offset_hint=line_offset,
                            overrides=overrides,
                            fallback_model=last_model,
                            last_total_tokens=last_total,
                            fallback_ts=fallback_ts,
                        )
                    if ev is not None:
                        events.append(ev)
                line_offset += line_len
            self._set_cursor(
                path,
                _FileCursor(
                    mtime_ns=st.st_mtime_ns,
                    offset=min(consumed_offset, new_offset),
                    last_model=last_model,
                    last_total_tokens=last_total,
                ),
            )
            dirty = True
        return events, dirty


def _parse_claude_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_ts: datetime | None = None,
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
    ts = _parse_log_timestamp(obj.get("timestamp"), fallback_ts=fallback_ts)
    explicit_id = obj.get("requestId") or obj.get("uuid")
    raw_id = explicit_id or f"{path.name}:{content_fingerprint(line)}"
    event_id = "cl-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    # Association keys on the RAW upstream request id: the proxy stores the
    # response header value verbatim, so hashing here would break the match.
    # The deterministic offset fallback is not a real request id.
    request_id = str(explicit_id).strip() or None if explicit_id else None
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        requests=1,
        reasoning_included_in_output=False,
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
        request_id=request_id,
    )


def _parse_codex_line_with_state(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_model: str = "",
    last_total_tokens: int = -1,
    fallback_ts: datetime | None = None,
) -> tuple[MeteredLedgerEvent | None, str, int]:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None, fallback_model, last_total_tokens
    if not isinstance(obj, dict):
        return None, fallback_model, last_total_tokens

    raw_payload = obj.get("payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else obj
    raw_model = payload.get("model") or obj.get("model")
    if isinstance(raw_model, str) and raw_model.strip():
        updated_model = raw_model.strip()
    else:
        updated_model = fallback_model

    usage_obj: dict[str, Any] | None = None
    info_obj = payload.get("info")
    if isinstance(info_obj, dict) and isinstance(info_obj.get("last_token_usage"), dict):
        usage_obj = info_obj["last_token_usage"]
    elif isinstance(payload.get("usage"), dict):
        usage_obj = payload["usage"]
    elif obj.get("type") == "token_count" and isinstance(obj.get("usage"), dict):
        usage_obj = obj["usage"]

    if not isinstance(usage_obj, dict):
        return None, updated_model, last_total_tokens

    cur_total = -1
    if isinstance(info_obj, dict) and isinstance(info_obj.get("total_token_usage"), dict):
        tot_u = info_obj["total_token_usage"]
        tot_val = _non_neg(tot_u.get("total_tokens", 0))
        if tot_val == 0:
            tot_val = (
                _non_neg(tot_u.get("input_tokens", 0))
                + _non_neg(tot_u.get("output_tokens", 0))
                + _non_neg(tot_u.get("reasoning_output_tokens", 0))
            )
        if tot_val > 0:
            if tot_val == last_total_tokens:
                return None, updated_model, last_total_tokens
            cur_total = tot_val

    in_tok = _non_neg(usage_obj.get("input_tokens", usage_obj.get("prompt_tokens", 0)))
    cached = _non_neg(usage_obj.get("cached_input_tokens", usage_obj.get("cache_read_input_tokens", 0)))
    for details_key in ("input_tokens_details", "prompt_tokens_details"):
        details = usage_obj.get(details_key)
        if isinstance(details, dict):
            cached = max(cached, _non_neg(details.get("cached_tokens", 0)))
    if cached > 0 and cached <= in_tok:
        in_tok -= cached
    out_tok = _non_neg(usage_obj.get("output_tokens", usage_obj.get("completion_tokens", 0)))
    reasoning = _non_neg(usage_obj.get("reasoning_output_tokens", usage_obj.get("reasoning_tokens", 0)))
    if in_tok + out_tok + cached + reasoning == 0:
        return None, updated_model, (cur_total if cur_total >= 0 else last_total_tokens)

    model = updated_model or "unknown"
    ts = _parse_log_timestamp(obj.get("timestamp") or payload.get("timestamp"), fallback_ts=fallback_ts)
    next_total = cur_total if cur_total >= 0 else last_total_tokens
    # Codex rollouts carry an explicit response id; synthesized offsets/totals do not.
    explicit_id = obj.get("id") or payload.get("id")
    raw_id = explicit_id or (
        f"{path.name}:tot:{cur_total}" if cur_total >= 0 else f"{path.name}:{content_fingerprint(line)}"
    )
    event_id = "cx-" + hashlib.sha256(str(raw_id).encode("utf-8")).hexdigest()[:16]
    request_id = str(explicit_id) if explicit_id else None
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cached,
        reasoning_tokens=reasoning,
        requests=1,
        reasoning_included_in_output=True,
    )
    est = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        model,
        usage,
        ts,
        overrides=overrides,
        fallback_currency="USD",
    )
    ev = MeteredLedgerEvent(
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
        request_id=request_id,
    )
    return ev, updated_model, next_total


def _parse_codex_line(
    line: str,
    *,
    path: Path,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
) -> MeteredLedgerEvent | None:
    ev, _, _ = _parse_codex_line_with_state(
        line, path=path, offset_hint=offset_hint, overrides=overrides
    )
    return ev


def _parse_antigravity_line(
    line: str,
    *,
    path: Path,
    conv_id: str,
    offset_hint: int,
    overrides: tuple[ModelPriceRule, ...],
    fallback_ts: datetime | None = None,
) -> MeteredLedgerEvent | None:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("type") != "PLANNER_RESPONSE":
        return None
    if str(obj.get("status") or "").strip().upper() != "DONE":
        return None

    in_tok = _non_neg(obj.get("input_tokens", 0))
    out_tok = _non_neg(obj.get("output_tokens", 0))
    cache_read = _non_neg(obj.get("cache_read_tokens", 0))
    if in_tok + out_tok + cache_read == 0:
        return None

    model = str(obj.get("model") or "").strip() or "antigravity"
    ts = _parse_log_timestamp(obj.get("created_at"), fallback_ts=fallback_ts)
    step_idx = obj.get("step_index")
    if isinstance(step_idx, int) and not isinstance(step_idx, bool):
        raw_id = f"antigravity:{conv_id}:{step_idx}"
    else:
        raw_id = f"antigravity:{path}:{content_fingerprint(line)}"
    event_id = "agy_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:24]
    usage = TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        requests=1,
        reasoning_included_in_output=False,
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
        account_id=ANTIGRAVITY_LOG_ACCOUNT_ID,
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


def _parse_log_timestamp(raw: Any, *, fallback_ts: datetime | None = None) -> datetime:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val > 1e12:
            val /= 1000.0
        if val > 0:
            try:
                return datetime.fromtimestamp(val, tz=UTC)
            except (OverflowError, OSError, ValueError):
                pass
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime_from_iso(raw)
            if parsed is not None:
                return parsed
        except ValueError:
            pass
    return fallback_ts if fallback_ts is not None else datetime.now(UTC)


def _non_neg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
