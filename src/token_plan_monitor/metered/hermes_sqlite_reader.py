"""Read-only incremental SQLite token reader for Hermes ``state.db``."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..core.agent_log_common import is_unsafe_path
from ..core.orca_discovery import OrcaSessionIndex, open_sqlite_readonly, sqlite_mtime_signature
from .log_line_parsers import non_neg, parse_log_timestamp
from .log_sources import HERMES_LOG_ACCOUNT_ID
from .models import METERED_PROVIDER_OPENAI_COMPAT, METERED_RETENTION_DAYS, MeteredLedgerEvent, TokenUsageBreakdown
from .pricing import ModelPriceRule, estimate_cost

MAX_HERMES_PK_CURSORS = 2000
_LOCALHOST_HOSTS = frozenset(("127.0.0.1", "localhost"))
_Watermark = tuple[int, int, int, int, int, int]
_HermesRow = tuple[str, str, str, str, str, str, int, int, int, int, int, int, Any, str]


def is_local_proxy_base_url(base_url: str, proxy_ports: Collection[int]) -> bool:
    """Return True when ``base_url`` targets localhost/127.0.0.1 on one of ``proxy_ports``."""
    raw = (base_url or "").strip()
    if not raw or not proxy_ports:
        return False
    parsed = urlparse(raw)
    if (parsed.hostname or "").strip().lower() not in _LOCALHOST_HOSTS:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    return port is not None and port in proxy_ports


@dataclass
class HermesDbCursor:
    mtime_ns: int = 0
    size: int = 0
    wal_mtime_ns: int = 0
    wal_size: int = 0
    watermarks: OrderedDict[str, _Watermark] = field(default_factory=OrderedDict)

    def signature(self) -> tuple[int, int, int, int]:
        return (self.mtime_ns, self.size, self.wal_mtime_ns, self.wal_size)

    def set_watermark(self, key: str, values: _Watermark) -> None:
        self.watermarks[key] = values
        self.watermarks.move_to_end(key)
        while len(self.watermarks) > MAX_HERMES_PK_CURSORS:
            self.watermarks.popitem(last=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mtime_ns": self.mtime_ns, "size": self.size, "wal_mtime_ns": self.wal_mtime_ns,
            "wal_size": self.wal_size, "watermarks": {k: list(v) for k, v in self.watermarks.items()},
        }

    @classmethod
    def from_dict(cls, raw: Any) -> HermesDbCursor | None:
        if not isinstance(raw, dict):
            return None
        vals = (raw.get("mtime_ns", 0), raw.get("size", 0), raw.get("wal_mtime_ns", 0), raw.get("wal_size", 0))
        if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in vals):
            return None
        wm: OrderedDict[str, _Watermark] = OrderedDict()
        if isinstance(raw.get("watermarks"), dict):
            for k, arr in raw["watermarks"].items():
                if (
                    isinstance(k, str) and isinstance(arr, (list, tuple)) and len(arr) == 6
                    and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in arr)
                ):
                    wm[k] = (arr[0], arr[1], arr[2], arr[3], arr[4], arr[5])
                    if len(wm) > MAX_HERMES_PK_CURSORS:
                        wm.popitem(last=False)
        return cls(vals[0], vals[1], vals[2], vals[3], wm)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(r[1]).lower() for r in conn.execute(f"PRAGMA table_info({table})") if len(r) > 1 and r[1]}
    except sqlite3.Error:
        return set()


def _col(cols: set[str], *names: str, prefix: str = "") -> str:
    return next((f"{prefix}{n}" for n in names if n in cols), "NULL")


def _normalize_row(r: tuple[Any, ...]) -> _HermesRow:
    return (
        str(r[0] or "").strip(), str(r[1] or "").strip(), str(r[2] or "").strip(),
        str(r[3] or "").strip(), str(r[4] or "").strip(), str(r[5] or "").strip(),
        non_neg(r[6]), non_neg(r[7]), non_neg(r[8]), non_neg(r[9]), non_neg(r[10]), non_neg(r[11]),
        r[12], str(r[13] or "").strip(),
    )


class HermesSqliteTokenReader:
    """Incrementally reads Hermes ``state.db`` counters via per-PK high-water marks."""

    def __init__(self) -> None:
        self._cursors: dict[Path, HermesDbCursor] = {}

    def load_cursors(self, raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        for raw_path, info in raw.items():
            if isinstance(raw_path, str) and (parsed := HermesDbCursor.from_dict(info)) is not None:
                self._cursors[Path(raw_path)] = parsed

    def dump_cursors(self) -> dict[str, dict[str, Any]]:
        return {str(p): cur.to_dict() for p, cur in self._cursors.items()}

    def snapshot_cursors(self) -> dict[Path, HermesDbCursor]:
        return {p: HermesDbCursor(c.mtime_ns, c.size, c.wal_mtime_ns, c.wal_size, OrderedDict(c.watermarks)) for p, c in self._cursors.items()}

    def restore_cursors(self, snap: dict[Path, HermesDbCursor]) -> None:
        self._cursors = {p: HermesDbCursor(c.mtime_ns, c.size, c.wal_mtime_ns, c.wal_size, OrderedDict(c.watermarks)) for p, c in snap.items()}

    def poll_db(
        self, db_path: Path, *, overrides: tuple[ModelPriceRule, ...],
        orca_index: OrcaSessionIndex | None = None, root_is_orca: bool = False,
        local_proxy_ports: Collection[int] = (), now_utc: datetime | None = None,
    ) -> tuple[list[MeteredLedgerEvent], bool]:
        if is_unsafe_path(db_path):
            return [], False
        sig = sqlite_mtime_signature(db_path)
        if sig[0] == 0 and sig[1] == 0:
            return [], False
        prev_cur = self._cursors.get(db_path)
        if prev_cur is not None and prev_cur.signature() == sig:
            return [], False
        conn = open_sqlite_readonly(db_path)
        if conn is None:
            return [], False
        try:
            raw_rows = self._query_rows(conn)
        except sqlite3.Error:
            return [], False
        finally:
            conn.close()
        if raw_rows is None:
            return [], False

        now = now_utc or datetime.now(UTC)
        cutoff = now - timedelta(days=METERED_RETENTION_DAYS)
        fallback_ts = datetime.fromtimestamp(sig[0] / 1e9, tz=UTC) if sig[0] > 0 else now
        db_is_orca = root_is_orca or (orca_index is not None and orca_index.is_orca_managed_path(db_path))
        next_cur = HermesDbCursor(*sig, OrderedDict(prev_cur.watermarks) if prev_cur else OrderedDict())
        proxy_ports = frozenset(p for p in local_proxy_ports if isinstance(p, int) and p > 0)
        events: list[MeteredLedgerEvent] = []

        for sid, model, b_prov, b_url, b_mode, task, i_t, o_t, cr_t, cw_t, r_t, reqs, raw_ts, cwd in raw_rows:
            if not sid:
                continue
            key = json.dumps([sid, model, b_prov, b_url, b_mode, task], separators=(",", ":"), ensure_ascii=False)
            cur_vals: _Watermark = (i_t, o_t, cr_t, cw_t, r_t, reqs)
            if is_local_proxy_base_url(b_url, proxy_ports):
                next_cur.set_watermark(key, cur_vals)
                continue
            ts = parse_log_timestamp(raw_ts, fallback_ts=fallback_ts)
            if ts < cutoff:
                next_cur.set_watermark(key, cur_vals)
                continue
            prev_vals = next_cur.watermarks.get(key)
            if prev_vals is None:
                deltas = cur_vals
            elif any(c < p for c, p in zip(cur_vals[:5], prev_vals[:5], strict=True)):
                next_cur.set_watermark(key, cur_vals)
                continue
            else:
                deltas = (
                    i_t - prev_vals[0], o_t - prev_vals[1], cr_t - prev_vals[2],
                    cw_t - prev_vals[3], r_t - prev_vals[4], max(0, reqs - prev_vals[5]),
                )
            next_cur.set_watermark(key, cur_vals)
            d_in, d_out, d_cr, d_cw, d_reas, d_req = deltas
            if d_in + d_out + d_cr + d_cw + d_reas == 0:
                continue
            usage = TokenUsageBreakdown(
                input_tokens=d_in, output_tokens=d_out, cache_read_tokens=d_cr,
                cache_write_tokens=d_cw, reasoning_tokens=d_reas,
                requests=d_req if d_req > 0 else 1, reasoning_included_in_output=True,
            )
            clean_model = model or "hermes"
            est = estimate_cost(METERED_PROVIDER_OPENAI_COMPAT, clean_model, usage, ts, overrides=overrides, fallback_currency="USD")
            host: str | None = "orca" if db_is_orca else None
            if host is None and orca_index is not None and (
                orca_index.lookup_by_native_id("hermes", sid) is not None
                or (cwd and orca_index.is_orca_managed_path(Path(cwd)))
            ):
                host = "orca"
            eid = "hm-" + hashlib.sha256(f"{key}:{i_t}:{o_t}:{cr_t}:{cw_t}:{r_t}".encode()).hexdigest()[:16]
            events.append(MeteredLedgerEvent(
                event_id=eid, timestamp=ts, account_id=HERMES_LOG_ACCOUNT_ID,
                provider=METERED_PROVIDER_OPENAI_COMPAT, model=clean_model, usage=usage,
                estimated_cost=est.cost, cache_saved_cost=est.cache_saved, currency=est.currency,
                pricing_rule_id=est.rule_id, status_code=200, latency_ms=0, source="local_log", host=host,
            ))

        self._cursors[db_path] = next_cur
        return events, True

    @staticmethod
    def _query_rows(conn: sqlite3.Connection) -> list[_HermesRow] | None:
        smu = _table_columns(conn, "session_model_usage")
        sess = _table_columns(conn, "sessions")
        if smu and "session_id" in smu:
            has_s = "id" in sess
            join = " LEFT JOIN sessions s ON s.id = u.session_id" if has_s else ""
            ts_cols = [c for c in (
                _col(smu, "last_seen", "last_activity_at", "updated_at", prefix="u."),
                _col(sess, "last_activity_at", "ended_at", "started_at", prefix="s.") if has_s else "NULL",
            ) if c != "NULL"]
            ts_expr = f"COALESCE({', '.join(ts_cols)})" if len(ts_cols) > 1 else (ts_cols[0] if ts_cols else "NULL")
            cwd_expr = "s.cwd" if (has_s and "cwd" in sess) else "NULL"
            sql = (
                f"SELECT u.session_id, {_col(smu, 'model', prefix='u.')}, "
                f"{_col(smu, 'billing_provider', prefix='u.')}, {_col(smu, 'billing_base_url', prefix='u.')}, "
                f"{_col(smu, 'billing_mode', prefix='u.')}, {_col(smu, 'task', prefix='u.')}, "
                f"{_col(smu, 'input_tokens', prefix='u.')}, {_col(smu, 'output_tokens', prefix='u.')}, "
                f"{_col(smu, 'cache_read_tokens', 'cache_read_input_tokens', prefix='u.')}, "
                f"{_col(smu, 'cache_write_tokens', 'cache_creation_input_tokens', prefix='u.')}, "
                f"{_col(smu, 'reasoning_tokens', prefix='u.')}, "
                f"{_col(smu, 'requests', 'api_calls', 'call_count', 'turns', prefix='u.')}, "
                f"{ts_expr}, {cwd_expr} FROM session_model_usage u{join}"
            )
            return [_normalize_row(r) for r in conn.execute(sql)]
        if sess and "id" in sess:
            sql = (
                f"SELECT id, {_col(sess, 'model')}, {_col(sess, 'billing_provider')}, "
                f"{_col(sess, 'billing_base_url')}, {_col(sess, 'billing_mode')}, NULL, "
                f"{_col(sess, 'input_tokens')}, {_col(sess, 'output_tokens')}, "
                f"{_col(sess, 'cache_read_tokens', 'cache_read_input_tokens')}, "
                f"{_col(sess, 'cache_write_tokens', 'cache_creation_input_tokens')}, "
                f"{_col(sess, 'reasoning_tokens')}, {_col(sess, 'requests', 'api_calls', 'call_count')}, "
                f"{_col(sess, 'last_activity_at', 'ended_at', 'started_at')}, {_col(sess, 'cwd')} FROM sessions"
            )
            return [_normalize_row(r) for r in conn.execute(sql)]
        return None
