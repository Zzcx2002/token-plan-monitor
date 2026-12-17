"""Read-only incremental SQLite token reader for MiMo Code and OpenCode sessions.

Queries finalized assistant ``message`` rows (zero prompt/message body stored)
and tracks per-DB ``(mtime, size, wal_mtime, wal_size, watermark_ms, seen_ids)`` cursors.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.agent_log_common import is_unsafe_path
from ..core.orca_discovery import (
    OrcaSessionIndex,
    open_sqlite_readonly,
    sqlite_mtime_signature,
)
from .log_line_parsers import (
    MIMOCODE_LOG_ACCOUNT_ID,
    OPENCODE_LOG_ACCOUNT_ID,
    non_neg,
    parse_log_timestamp,
)
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    MeteredLedgerEvent,
    TokenUsageBreakdown,
)
from .pricing import ModelPriceRule, estimate_cost

_MAX_ROWS_PER_POLL = 500
_MAX_SEEN_AT_WATERMARK = 128
_MAX_PENDING_IDS = 64
_STALE_UNFINISHED_MS = 30 * 60 * 1000


@dataclass
class SqliteDbCursor:
    mtime_ns: int = 0
    size: int = 0
    wal_mtime_ns: int = 0
    wal_size: int = 0
    last_time_updated_ms: int = 0
    seen_ids: tuple[str, ...] = ()
    last_id: str = ""
    pending_ids: tuple[str, ...] = ()

    def signature(self) -> tuple[int, int, int, int]:
        return (self.mtime_ns, self.size, self.wal_mtime_ns, self.wal_size)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mtime_ns": self.mtime_ns,
            "size": self.size,
            "wal_mtime_ns": self.wal_mtime_ns,
            "wal_size": self.wal_size,
            "last_time_updated_ms": self.last_time_updated_ms,
            "seen_ids": list(self.seen_ids),
            "last_id": self.last_id,
            "pending_ids": list(self.pending_ids),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> SqliteDbCursor | None:
        if not isinstance(raw, dict):
            return None
        mtime_ns = raw.get("mtime_ns")
        size = raw.get("size")
        wal_mtime = raw.get("wal_mtime_ns", 0)
        wal_size = raw.get("wal_size", 0)
        last_ms = raw.get("last_time_updated_ms", 0)
        seen_raw = raw.get("seen_ids")
        last_id_raw = raw.get("last_id", "")
        pending_raw = raw.get("pending_ids")
        if (
            not isinstance(mtime_ns, int) or isinstance(mtime_ns, bool) or mtime_ns < 0
            or not isinstance(size, int) or isinstance(size, bool) or size < 0
            or not isinstance(wal_mtime, int) or isinstance(wal_mtime, bool) or wal_mtime < 0
            or not isinstance(wal_size, int) or isinstance(wal_size, bool) or wal_size < 0
            or not isinstance(last_ms, int) or isinstance(last_ms, bool) or last_ms < 0
        ):
            return None
        seen = tuple(
            s for s in (seen_raw or ()) if isinstance(s, str) and s
        )[-_MAX_SEEN_AT_WATERMARK:]
        last_id = last_id_raw if isinstance(last_id_raw, str) else ""
        pending = tuple(
            s for s in (pending_raw or ()) if isinstance(s, str) and s
        )[-_MAX_PENDING_IDS:]
        return cls(
            mtime_ns=mtime_ns,
            size=size,
            wal_mtime_ns=wal_mtime,
            wal_size=wal_size,
            last_time_updated_ms=last_ms,
            seen_ids=seen,
            last_id=last_id,
            pending_ids=pending,
        )


def _extract_tokens(data: dict[str, Any]) -> TokenUsageBreakdown | None:
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None
    in_tok = non_neg(tokens.get("input", 0))
    out_tok = non_neg(tokens.get("output", 0))
    reasoning = non_neg(tokens.get("reasoning", 0))
    cache = tokens.get("cache")
    if isinstance(cache, dict):
        cache_read = non_neg(cache.get("read", 0))
        cache_write = non_neg(cache.get("write", 0))
    else:
        cache_read = 0
        cache_write = 0
    if in_tok + out_tok + reasoning + cache_read + cache_write == 0:
        return None
    return TokenUsageBreakdown(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reasoning_tokens=reasoning,
        requests=1,
        reasoning_included_in_output=False,
    )


class SqliteSessionTokenReader:
    """Incrementally polls ``mimocode.db`` / ``opencode.db`` for finalized assistant turns."""

    def __init__(self) -> None:
        self._cursors: dict[Path, SqliteDbCursor] = {}

    def load_cursors(self, raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        for raw_path, info in raw.items():
            if not isinstance(raw_path, str):
                continue
            parsed = SqliteDbCursor.from_dict(info)
            if parsed is not None:
                self._cursors[Path(raw_path)] = parsed

    def dump_cursors(self) -> dict[str, dict[str, Any]]:
        return {str(p): cur.to_dict() for p, cur in self._cursors.items()}

    def snapshot_cursors(self) -> dict[Path, SqliteDbCursor]:
        return {p: SqliteDbCursor(**cur.__dict__) for p, cur in self._cursors.items()}

    def restore_cursors(self, snap: dict[Path, SqliteDbCursor]) -> None:
        self._cursors = {p: SqliteDbCursor(**cur.__dict__) for p, cur in snap.items()}

    def poll_db(
        self,
        db_path: Path,
        *,
        kind: str,
        overrides: tuple[ModelPriceRule, ...],
        orca_index: OrcaSessionIndex | None = None,
        root_is_orca: bool = False,
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        """Poll one SQLite session database for new assistant token events."""
        if is_unsafe_path(db_path):
            return [], False
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return [], False

        cur = self._cursors.get(db_path)
        if cur is not None and cur.signature() == sig:
            return [], False

        conn = open_sqlite_readonly(db_path)
        if conn is None:
            return [], False

        prev_ms = cur.last_time_updated_ms if cur is not None else 0
        prev_last_id = cur.last_id if cur is not None else ""
        prev_seen = set(cur.seen_ids) if cur is not None else set()
        prev_pending = cur.pending_ids[:_MAX_PENDING_IDS] if cur is not None else ()
        pending_rows: list[tuple[str, str, int, int, str, str | None]] = []
        rows: list[tuple[str, str, int, int, str, str | None]] = []

        def _row_tuple(raw_row: tuple[Any, ...]) -> tuple[str, str, int, int, str, str | None]:
            return (
                str(raw_row[0]),
                str(raw_row[1] or ""),
                int(raw_row[2] or 0),
                int(raw_row[3] or 0),
                str(raw_row[4] or ""),
                str(raw_row[5]) if isinstance(raw_row[5], str) and raw_row[5] else None,
            )

        try:
            base_select = (
                "SELECT m.id, m.session_id, COALESCE(m.time_created, 0), COALESCE(m.time_updated, 0), "
                "m.data, s.directory FROM message m LEFT JOIN session s ON s.id = m.session_id "
            )
            if prev_pending:
                ph = ",".join("?" for _ in prev_pending)
                pending_sql = f"{base_select}WHERE m.id IN ({ph}) ORDER BY m.time_updated ASC, m.id ASC"
                pending_rows = [_row_tuple(r) for r in conn.execute(pending_sql, prev_pending)]
            if prev_last_id:
                main_sql = (
                    f"{base_select}WHERE (m.time_updated > ? OR (m.time_updated = ? AND m.id > ?)) "
                    "ORDER BY m.time_updated ASC, m.id ASC LIMIT ?"
                )
                rows = [_row_tuple(r) for r in conn.execute(main_sql, (prev_ms, prev_ms, prev_last_id, _MAX_ROWS_PER_POLL))]
            else:
                main_sql = f"{base_select}WHERE m.time_updated >= ? ORDER BY m.time_updated ASC, m.id ASC LIMIT ?"
                rows = [_row_tuple(r) for r in conn.execute(main_sql, (prev_ms, _MAX_ROWS_PER_POLL))]
        except sqlite3.Error:
            return [], False
        finally:
            conn.close()

        hit_limit = len(rows) >= _MAX_ROWS_PER_POLL
        events: list[MeteredLedgerEvent] = []
        emitted_ids: set[str] = set()
        next_pending: list[str] = []
        max_scanned_ms = prev_ms
        max_scanned_id = prev_last_id
        seen_at_max: list[str] = list(prev_seen)

        account_id = MIMOCODE_LOG_ACCOUNT_ID if kind == "mimo_code" else OPENCODE_LOG_ACCOUNT_ID
        id_prefix = "mc-" if kind == "mimo_code" else "oc-"
        default_model = "mimo" if kind == "mimo_code" else "opencode"
        db_is_orca = root_is_orca or (orca_index is not None and orca_index.is_orca_managed_path(db_path))
        latest_db_ms = max(
            [prev_ms, *(r[3] for r in pending_rows), *(r[3] for r in rows)],
            default=prev_ms,
        )

        def _process_row(row: tuple[str, str, int, int, str, str | None], *, advance_cursor: bool) -> None:
            nonlocal max_scanned_ms, max_scanned_id, seen_at_max
            msg_id, session_id, time_created, time_updated, data_raw, directory = row
            if advance_cursor:
                if time_updated > max_scanned_ms:
                    max_scanned_ms = time_updated
                    max_scanned_id = msg_id
                    seen_at_max = [msg_id]
                elif time_updated == max_scanned_ms:
                    if msg_id > max_scanned_id:
                        max_scanned_id = msg_id
                    if msg_id not in seen_at_max:
                        seen_at_max.append(msg_id)
                if not prev_last_id and time_updated == prev_ms and msg_id in prev_seen:
                    return
            if msg_id in emitted_ids:
                return
            try:
                data = json.loads(data_raw)
            except (TypeError, json.JSONDecodeError):
                return
            if not isinstance(data, dict) or str(data.get("role") or "").strip().lower() != "assistant":
                return

            raw_time = data.get("time")
            time_obj: dict[str, Any] = raw_time if isinstance(raw_time, dict) else {}
            completed_raw = time_obj.get("completed")
            finished = bool(data.get("finish")) or (
                isinstance(completed_raw, (int, float)) and not isinstance(completed_raw, bool) and completed_raw > 0
            )
            if not finished:
                if (latest_db_ms - time_updated) <= _STALE_UNFINISHED_MS and msg_id not in next_pending:
                    next_pending.append(msg_id)
                return

            usage = _extract_tokens(data)
            if usage is None:
                return

            model = str(data.get("modelID") or data.get("model") or default_model).strip() or default_model
            ts: datetime = parse_log_timestamp(completed_raw or time_updated or time_created)
            event_id = id_prefix + hashlib.sha256(msg_id.encode("utf-8")).hexdigest()[:16]

            host: str | None = "orca" if db_is_orca else None
            if host is None and orca_index is not None:
                if (
                    orca_index.lookup_by_native_id(kind, session_id) is not None
                    or (directory is not None and orca_index.is_orca_managed_path(Path(directory)))
                ):
                    host = "orca"

            est = estimate_cost(
                METERED_PROVIDER_OPENAI_COMPAT,
                model,
                usage,
                ts,
                overrides=overrides,
                fallback_currency="USD",
            )
            emitted_ids.add(msg_id)
            events.append(
                MeteredLedgerEvent(
                    event_id=event_id,
                    timestamp=ts,
                    account_id=account_id,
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
                    request_id=msg_id[:128],
                    host=host,
                )
            )

        for p_row in pending_rows:
            _process_row(p_row, advance_cursor=False)
        for m_row in rows:
            _process_row(m_row, advance_cursor=True)

        stored_sig = (0, 0, 0, 0) if hit_limit else sig
        self._cursors[db_path] = SqliteDbCursor(
            mtime_ns=stored_sig[0],
            size=stored_sig[1],
            wal_mtime_ns=stored_sig[2],
            wal_size=stored_sig[3],
            last_time_updated_ms=max_scanned_ms,
            seen_ids=tuple(seen_at_max[-_MAX_SEEN_AT_WATERMARK:]),
            last_id=max_scanned_id,
            pending_ids=tuple(next_pending[-_MAX_PENDING_IDS:]),
        )
        return events, True
