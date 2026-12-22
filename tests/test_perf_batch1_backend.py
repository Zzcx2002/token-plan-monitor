"""Regression tests for Perf Batch 1 (pure backend + v1.1 S1 additions)."""
from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from token_plan_monitor.agent import detector as det_mod
from token_plan_monitor.agent.models import AGENT_CATALOG_BY_ID, AgentPreferences
from token_plan_monitor.agent.orca_watcher import OrcaActivityWatcher
from token_plan_monitor.core import orca_discovery, orca_sqlite, process_utils
from token_plan_monitor.core.agent_log_common import AgyRootTierTracker
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
from token_plan_monitor.core.orca_orchestration import OrcaOrchestrationCache
from token_plan_monitor.core.orca_sqlite import (
    query_journal_activity_rows,
    read_journal_subagent_links,
    table_columns,
)
from token_plan_monitor.core.process_utils import ProcessSample, normalize_exe_name
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered import monitor as mon_mod
from token_plan_monitor.metered import reconciler, token_stats
from token_plan_monitor.metered.log_reader import MeteredLogReader
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredViewState,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.reconcile_cache import TOKEN_STATS_CACHE, ReconcileCache
from token_plan_monitor.metered.reconciler import build_view_state, reconcile_account
from token_plan_monitor.metered.token_stats import build_token_stats, clear_token_stats_cache


def _ev(
    eid: str,
    ts: datetime,
    *,
    account_id: str = "local_antigravity_log",
    provider: str = "openai_compatible",
    model: str = "gemini-3-pro",
    in_tok: int = 100,
    out_tok: int = 40,
    cache_read: int = 20,
    cost: Decimal | None = Decimal("0.05"),
    currency: str = "USD",
    source: str = "local_log",
    host: str | None = None,
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=eid,
        timestamp=ts,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            requests=1,
        ),
        estimated_cost=cost,
        cache_saved_cost=Decimal("0.01") if cost is not None else None,
        currency=currency,
        source=source,
        host=host,
    )


# ---------------------------------------------------------------------------
# 1. Orca SQLite partial indexes + S1(c) outer json_extract + legacy schema
# ---------------------------------------------------------------------------


def _create_indexed_orca_domain_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE agent_session_records ("
        "session_id TEXT PRIMARY KEY, "
        "record_json TEXT NOT NULL, "
        "adopted_native_id TEXT GENERATED ALWAYS AS (json_extract(record_json, '$.adoptedNativeId')) VIRTUAL)"
    )
    conn.execute(
        "CREATE TABLE journal_items ("
        "session_id TEXT NOT NULL, epoch TEXT DEFAULT 'e1', item_id TEXT NOT NULL, "
        "ordinal INTEGER NOT NULL, sequence INTEGER DEFAULT 0, sequence_index INTEGER DEFAULT 0, "
        "hidden INTEGER DEFAULT 0, kind TEXT, lifecycle_state TEXT, live_work INTEGER DEFAULT 0, "
        "turn_id TEXT, turn_marker INTEGER DEFAULT 0, turn_completed_at REAL, "
        "subagent_row INTEGER DEFAULT 0, subagent_group_key TEXT, "
        "producer_parent_ref TEXT, producer_agent_id TEXT, payload_json TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE journal_item_subagent_names ("
        "session_id TEXT NOT NULL, epoch TEXT DEFAULT 'e1', subagent_id TEXT NOT NULL, "
        "item_id TEXT NOT NULL, sequence INTEGER DEFAULT 0, sequence_index INTEGER DEFAULT 0, "
        "ordinal INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0)"
    )
    # Exact Orca partial index definitions
    conn.execute(
        "CREATE INDEX journal_items_unsettled ON journal_items(session_id,epoch,ordinal,item_id) "
        "WHERE hidden=0 AND (lifecycle_state IN ('running','pending') OR live_work=1)"
    )
    conn.execute(
        "CREATE INDEX journal_items_status_pending ON journal_items(session_id,epoch,sequence,sequence_index,ordinal) "
        "WHERE hidden=0 AND kind IN ('approval','question') AND lifecycle_state='pending'"
    )
    conn.execute(
        "CREATE INDEX journal_items_status_turn ON journal_items(session_id,epoch,sequence,sequence_index,ordinal) "
        "WHERE hidden=0 AND turn_id IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX journal_items_producer_parent ON journal_items(session_id, epoch, producer_parent_ref, ordinal, producer_agent_id) "
        "WHERE hidden=0 AND producer_parent_ref IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX journal_items_producer_ordinal ON journal_items(session_id,epoch,producer_agent_id,kind,ordinal) "
        "WHERE hidden=0 AND producer_agent_id IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX journal_item_subagent_names_visible ON journal_item_subagent_names("
        "session_id, epoch, subagent_id, sequence, sequence_index, ordinal) WHERE hidden=0"
    )
    conn.commit()
    return conn


def test_orca_sqlite_partial_indexes_outer_json_extract_and_table_xinfo(tmp_path: Path) -> None:
    db_path = tmp_path / "agent-session-domain.db"
    conn = _create_indexed_orca_domain_db(db_path)
    try:
        # PRAGMA table_xinfo discovers VIRTUAL generated column adopted_native_id
        cols = table_columns(conn, "agent_session_records")
        assert "adopted_native_id" in cols

        now_ms = 1_797_900_000_000.0
        # Populate enough rows so SQLite query planner uses indexes naturally
        rows = []
        for i in range(40):
            rows.append((
                "s1", "e1", f"msg-{i}", i, i, 0, 0, "message", "completed", 0, None, 0, None,
                0, None, None, None, json.dumps({"body": {"text": "NEVER_READ"}}),
            ))
        rows.extend([
            ("s1", "e1", "turn-1", 50, 50, 0, 0, "turn", "completed", 0, "t1", 1, now_ms - 5000,
             0, None, None, None, json.dumps({"body": {"startedAt": now_ms - 8000, "completedAt": now_ms - 5000}})),
            ("s1", "e1", "tool-1", 55, 55, 0, 0, "tool-call", "running", 1, "t2", 0, None,
             0, None, None, None, json.dumps({"body": {"name": "run_tests", "startedAt": now_ms - 1000}})),
            ("s1", "e1", "appr-1", 56, 56, 0, 0, "approval", "pending", 1, "t2", 0, None,
             0, None, None, None, json.dumps({"body": {"displayName": "Bash", "startedAt": now_ms - 500}})),
            ("s1", "e1", "hidden-appr", 57, 57, 0, 1, "approval", "pending", 1, "t2", 0, None,
             0, None, None, None, json.dumps({"body": {"displayName": "Hidden"}})),
            ("s2", "e1", "sub-row", 60, 60, 0, 0, "message", "completed", 0, None, 0, None,
             1, "WorkerGrp", "s1", "sub-agent-2", json.dumps({"body": {}})),
        ])
        conn.executemany(
            "INSERT INTO journal_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.execute("INSERT INTO journal_item_subagent_names VALUES ('s1','e1','sub-agent-1','i1',1,0,10,0)")
        conn.execute("INSERT INTO journal_item_subagent_names VALUES ('s1','e1','hidden-sub','i2',2,0,11,1)")
        conn.commit()

        captured: list[tuple[str, Any]] = []

        class _SpyConn:
            def __init__(self, inner: sqlite3.Connection) -> None:
                self._inner = inner

            def execute(self, sql: str, params: Any = ()) -> sqlite3.Cursor:
                if sql.lstrip().upper().startswith("SELECT ") and "sqlite_master" not in sql:
                    captured.append((sql, params))
                return self._inner.execute(sql, params)

        spy = _SpyConn(conn)
        act_rows = query_journal_activity_rows(spy, ["s1", "s2"])  # type: ignore[arg-type]
        parent_by_sub, _ = read_journal_subagent_links(spy, ["s1", "s2"])  # type: ignore[arg-type]

        # Correctness: hidden rows excluded, active + completed rows extracted
        s1_kinds = {(r[0], r[1], r[4] or r[5]) for r in act_rows["s1"]}
        assert ("approval", "pending", "Bash") in s1_kinds
        assert ("tool-call", "running", "run_tests") in s1_kinds
        assert ("turn", "completed", "") in s1_kinds
        assert all((r[4] or r[5]) != "Hidden" for r in act_rows["s1"])
        assert parent_by_sub["sub-agent-1"] == ("s1", "")
        assert parent_by_sub["sub-agent-2"] == ("s2", "WorkerGrp")
        assert parent_by_sub["s2"] == ("s1", "WorkerGrp")
        assert "hidden-sub" not in parent_by_sub

        # EXPLAIN QUERY PLAN assertions for all partial indexes + S1(c) outer json_extract
        plan_lines: list[str] = []
        activity_sqls: list[str] = []
        for sql, params in captured:
            if "json_extract(payload_json" in sql:
                activity_sqls.append(sql)
                # S1(c): json_extract must appear ONLY in outer SELECT, NOT inside inner FROM (SELECT ...)
                inner_part = sql.split("FROM (", 1)[1]
                assert "json_extract(" not in inner_part
            plan = [str(r[3]) for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
            plan_lines.extend(plan)
            assert not any("SCAN journal_items" in ln and "USING" not in ln for ln in plan), f"Full scan: {plan}"

        assert len(activity_sqls) >= 3
        joined_plans = "\n".join(plan_lines)
        for expected_idx in (
            "journal_items_status_pending",
            "journal_items_unsettled",
            "journal_items_status_turn",
            "journal_item_subagent_names_visible",
            "journal_items_producer_parent",
            "journal_items_producer_ordinal",
        ):
            assert expected_idx in joined_plans, f"Missing partial index {expected_idx} in plans:\n{joined_plans}"
    finally:
        conn.close()


def test_orca_sqlite_legacy_schema_without_hidden_column(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "legacy.db")
    try:
        conn.execute(
            "CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, "
            "ordinal INTEGER, turn_completed_at REAL, payload_json TEXT)"
        )
        conn.execute(
            "CREATE TABLE journal_item_subagent_names (session_id TEXT, subagent_id TEXT)"
        )
        conn.execute(
            "INSERT INTO journal_items VALUES ('s1', 'tool-call', 'running', 10, NULL, ?)",
            (json.dumps({"body": {"name": "Read"}}),),
        )
        conn.execute("INSERT INTO journal_item_subagent_names VALUES ('s1', 'sub-legacy')")
        conn.commit()

        rows = query_journal_activity_rows(conn, ["s1"])
        assert len(rows["s1"]) == 1 and rows["s1"][0][4] == "Read"
        parents, _ = read_journal_subagent_links(conn, ["s1"])
        assert parents["sub-legacy"] == ("s1", "")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. TokenStatsSnapshot cache, prior-day buckets, build_view_state zero-rescan, S1(b)
# ---------------------------------------------------------------------------


def test_token_stats_cache_prior_day_equivalence_and_build_view_state_zero_rescan() -> None:
    clear_token_stats_cache()
    now = datetime(2026, 12, 22, 14, 0, tzinfo=UTC)
    cfg_agy = MeteredAccountConfig(
        account_id="local_antigravity_log", provider="openai_compatible", label="Agy", currency="USD",
    )
    cfg_ds = MeteredAccountConfig(
        account_id="ds-1", provider="deepseek", label="DS", currency="CNY",
    )

    events_list: list[MeteredLedgerEvent] = []
    for day_off in range(29, 0, -1):
        ts = now - timedelta(days=day_off, hours=2)
        events_list.append(_ev(f"agy-{day_off}", ts, model="gemini-3-pro", in_tok=1000, out_tok=200, host="orca"))
        events_list.append(
            _ev(f"ds-{day_off}", ts, account_id="ds-1", provider="deepseek", model="deepseek-chat",
                in_tok=500, out_tok=100, cost=Decimal("0.02"), currency="CNY", source="local_proxy")
        )
    # Today events
    events_list.append(_ev("agy-today-1", now - timedelta(hours=1), model="gemini-3-pro", in_tok=300, out_tok=50, host="orca"))
    events_list.sort(key=lambda e: e.timestamp)
    events_tup = tuple(events_list)

    bill_old = OfficialDailyBill(
        date=(now - timedelta(days=10)).strftime("%Y-%m-%d"),
        account_id="ds-1",
        model="deepseek-reasoner",
        usage=TokenUsageBreakdown(input_tokens=400, output_tokens=80, requests=1),
        actual_cost=Decimal("0.10"),
        currency="CNY",
    )

    s_agy = reconcile_account(cfg_agy, balance=None, bills=(), events=events_tup, already_deduped=True, now=now)
    s_ds = reconcile_account(cfg_ds, balance=None, bills=(bill_old,), events=events_tup, already_deduped=True, now=now)

    # Zero-rescan assertion on build_view_state
    with patch.object(reconciler, "build_model_breakdown", side_effect=AssertionError("must not rescan raw events")):
        view = build_view_state(
            [s_agy, s_ds],
            events=events_tup,
            bills=(bill_old,),
            log_reader_active=True,
            revision=1,
            already_deduped=True,
            now=now,
        )
    assert view.events is events_tup  # Zero-copy fast path
    assert {(m.model, m.currency) for m in view.model_summaries} >= {
        ("gemini-3-pro", "USD"), ("deepseek-chat", "CNY"), ("deepseek-reasoner", "CNY"),
    }

    # Snapshot cache hit on repeated call
    with patch.object(token_stats, "_local_tz", return_value=UTC):
        snap1 = build_token_stats(view, range_key="30d", now=now)
        hits_before = TOKEN_STATS_CACHE.snapshot_hits
        snap2 = build_token_stats(view, range_key="30d", now=now + timedelta(seconds=5))
        assert TOKEN_STATS_CACHE.snapshot_hits == hits_before + 1
        assert snap2.totals == snap1.totals
        assert snap2.models == snap1.models
        assert snap2.buckets == snap1.buckets

        # Append +1 live event today -> hits prior-day immutable bucket cache and matches full uncached build
        new_ev = _ev("agy-today-2", now + timedelta(seconds=10), model="gemini-3-pro", in_tok=600, out_tok=120, host="orca")
        events_tup2 = (*events_tup, new_ev)
        view2 = MeteredViewState(
            revision=2, accounts=view.accounts, events=events_tup2,
            official_token_bills=view.official_token_bills, log_reader_active=True,
        )
        prior_hits_before = TOKEN_STATS_CACHE.prior_day_hits
        snap_cached = build_token_stats(view2, range_key="30d", now=now + timedelta(seconds=15))
        assert TOKEN_STATS_CACHE.prior_day_hits == prior_hits_before + 1

        # Compare against fresh uncached full calculation (bypassing multiday path via list events)
        clear_token_stats_cache()
        view2_uncached = MeteredViewState(
            revision=99, accounts=view.accounts, events=list(events_tup2),  # type: ignore[arg-type]
            official_token_bills=view.official_token_bills, log_reader_active=True,
        )
        snap_full = build_token_stats(view2_uncached, range_key="30d", now=now + timedelta(seconds=15))
        assert snap_cached.totals == snap_full.totals
        assert snap_cached.all_totals == snap_full.all_totals
        assert snap_cached.models == snap_full.models
        assert snap_cached.all_models == snap_full.all_models
        assert snap_cached.buckets == snap_full.buckets
        assert snap_cached.available_sources == snap_full.available_sources
        assert snap_cached.live_tokens_per_min == snap_full.live_tokens_per_min
        assert snap_cached.live_active == snap_full.live_active
        assert snap_cached.active_model == snap_full.active_model


def test_s1b_reconcile_cache_prior_day_model_bucket_hit_and_exact_equivalence() -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(account_id="acct-1", provider="openai_compatible", label="A1", currency="USD")
    prior_evs = tuple(
        _ev(f"p-{i}", now - timedelta(days=1 + (i % 10), hours=1), account_id="acct-1",
            model=f"model-{i % 6}", cost=Decimal("0.10"))
        for i in range(60)
    )
    today_evs = (
        _ev("t-1", now - timedelta(minutes=10), account_id="acct-1", model="model-0", cost=Decimal("0.25")),
    )
    evs_1 = tuple(sorted((*prior_evs, *today_evs), key=lambda e: e.timestamp))
    cache = ReconcileCache()
    st1 = cache.reconcile(cfg, balance=None, bills=(), events=evs_1, already_deduped=True, now=now)
    prior_buckets = tuple(b for b in st1.daily_buckets if b.date < now.astimezone().strftime("%Y-%m-%d"))

    # +1 live event today
    evs_2 = (*evs_1, _ev("t-2", now + timedelta(seconds=5), account_id="acct-1", model="model-1", cost=Decimal("0.30")))
    calls_seen: list[tuple[str | None, int]] = []
    orig_bmb = reconciler.build_model_breakdown

    def _spy_bmb(events: Any, bills: Any, **kwargs: Any) -> Any:
        ev_list = list(events)
        calls_seen.append((kwargs.get("date_gte"), len(ev_list)))
        return orig_bmb(ev_list, bills, **kwargs)

    with patch.object(reconciler, "build_model_breakdown", side_effect=_spy_bmb):
        st2_cached = cache.reconcile(
            cfg, balance=None, bills=(), events=evs_2, already_deduped=True,
            cached_prior_buckets=prior_buckets, now=now + timedelta(seconds=5),
        )
    assert cache.prior_model_hits == 1
    assert len(calls_seen) == 1
    assert calls_seen[0][0] is not None  # Only >= today_str scanned
    assert calls_seen[0][1] < len(evs_2)  # Did NOT rescan all 62 events

    st2_full = reconcile_account(cfg, balance=None, bills=(), events=evs_2, already_deduped=True, now=now + timedelta(seconds=5))
    assert st2_cached.model_breakdown == st2_full.model_breakdown
    assert st2_cached.month_cost == st2_full.month_cost
    assert st2_cached.today_cost == st2_full.today_cost
    assert st2_cached.month_usage == st2_full.month_usage


# ---------------------------------------------------------------------------
# 3. S1(a): Lock-free _decay_live_rate_if_needed + revision guard
# ---------------------------------------------------------------------------


def test_s1a_decay_live_rate_lock_free_and_revision_guard(tmp_path: Path) -> None:
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    mon = mon_mod.MeteredMonitor(Storage(data_dir=tmp_path / "mon"), clock=lambda: now + timedelta(seconds=90))
    ev = _ev("live-1", now, in_tok=500, out_tok=100)
    with mon._lock:
        mon._events = (ev,)
        mon._revision = 5
        mon._state = MeteredViewState(revision=5, events=(ev,), live_tokens_per_min=600)
        mon._next_decay_at = 0.0

    # Part A: build_token_island_summary runs OUTSIDE mon._lock
    lock_free_observed = False
    orig_summary = mon_mod.build_token_island_summary

    def _check_lock_free(state: Any, **kwargs: Any) -> Any:
        nonlocal lock_free_observed
        acquired = mon._lock.acquire(blocking=False)
        try:
            lock_free_observed = acquired
        finally:
            if acquired:
                mon._lock.release()
        return orig_summary(state, **kwargs)

    with patch.object(mon_mod, "build_token_island_summary", side_effect=_check_lock_free):
        mon._decay_live_rate_if_needed()

    assert lock_free_observed is True
    assert mon.get_state().live_tokens_per_min == 0
    assert mon.get_state().revision == 6

    # Part B: concurrent revision bump aborts stale decay write-back
    with mon._lock:
        mon._revision = 10
        mon._state = MeteredViewState(revision=10, events=(ev,), live_tokens_per_min=600)
        mon._next_decay_at = 0.0

    newer_state = MeteredViewState(revision=11, events=(ev,), live_tokens_per_min=999)

    def _simulate_concurrent_rebuild(state: Any, **kwargs: Any) -> Any:
        with mon._lock:
            mon._revision = 11
            mon._state = newer_state
        return orig_summary(state, **kwargs)

    with patch.object(mon_mod, "build_token_island_summary", side_effect=_simulate_concurrent_rebuild):
        mon._decay_live_rate_if_needed()

    assert mon.get_state() is newer_state
    assert mon.get_state().revision == 11
    assert mon.get_state().live_tokens_per_min == 999


# ---------------------------------------------------------------------------
# 4. 180 agy-sessions hot/cold tiering & os.path.normcase dedup
# ---------------------------------------------------------------------------


def test_180_agy_dirs_hot_cold_tiering_and_normcase_dedup(tmp_path: Path) -> None:
    agy_parent = tmp_path / "orca" / "agy-sessions"
    agy_parent.mkdir(parents=True)
    now_wall = time.time()
    old_ts = now_wall - 3 * 86400.0
    hot_roots: list[Path] = []
    all_roots: list[Path] = []

    for i in range(180):
        brain = agy_parent / f"sess-{i:03d}" / "brain"
        brain.mkdir(parents=True)
        all_roots.append(brain)
        if i < 3:
            hot_roots.append(brain)
        elif i >= 5:
            os.utime(brain, (old_ts, old_ts))

    tracker = AgyRootTierTracker(hot_age_seconds=86400.0, cold_sweep_seconds=60.0)
    # Poll 1: discovers all 180 and records their mtime
    due1 = tracker.select_due_roots(all_roots, hot_roots=hot_roots, parent_dir=agy_parent, now_mono=100.0, now_wall=now_wall)
    assert len(due1) == 180
    for r in due1:
        tracker.record_root_mtime(r, r.stat().st_mtime_ns)

    # Poll 2 (10s later, parent mtime unchanged): ONLY 3 live + 2 recent = 5 hot roots scanned
    due2 = tracker.select_due_roots(all_roots, hot_roots=hot_roots, parent_dir=agy_parent, now_mono=110.0, now_wall=now_wall + 10.0)
    assert len(due2) == 5

    # Parent agy-sessions mtime changes -> cold dirs re-checked immediately
    new_parent_ts = now_wall + 20.0
    os.utime(agy_parent, (new_parent_ts, new_parent_ts))
    due3 = tracker.select_due_roots(all_roots, hot_roots=hot_roots, parent_dir=agy_parent, now_mono=115.0, now_wall=now_wall + 15.0)
    assert len(due3) == 180

    # Back to steady state -> only 5 hot roots again
    due4 = tracker.select_due_roots(all_roots, hot_roots=hot_roots, parent_dir=agy_parent, now_mono=125.0, now_wall=now_wall + 25.0)
    assert len(due4) == 5

    # After 60s elapses -> periodic low-frequency cold sweep triggers
    due5 = tracker.select_due_roots(all_roots, hot_roots=hot_roots, parent_dir=agy_parent, now_mono=180.0, now_wall=now_wall + 80.0)
    assert len(due5) == 180

    # _dedup_roots must NOT call Path.resolve (uses os.path.normcase)
    p1 = tmp_path / "DirA" / "brain"
    p2 = tmp_path / "dira" / "brain"
    with patch.object(Path, "resolve", side_effect=AssertionError("Path.resolve must not be called")):
        deduped = MeteredLogReader._dedup_roots([p1, p2])
    if os.name == "nt":
        assert len(deduped) == 1
    else:
        assert len(deduped) >= 1

    # End-to-end MeteredLogReader + OrcaActivityWatcher tiering sanity
    reader = MeteredLogReader(
        claude_root=tmp_path / "c", codex_root=tmp_path / "x", antigravity_root=tmp_path / "base_agy",
        orca_discovery=OrcaDiscoveryCache(user_data_dir=tmp_path / "orca"),
    )
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=False, codex_enabled=False, antigravity_enabled=True,
                                 mimocode_enabled=False, opencode_enabled=False, hermes_enabled=False, openclaw_enabled=False)
    reader.poll(cfg, commit=False)
    scanned_2nd: list[Path] = []
    orig_scan = reader._scan_antigravity_root

    def _track_scan(r: Path, **kw: Any) -> Any:
        scanned_2nd.append(r)
        return orig_scan(r, **kw)

    with patch.object(reader, "_scan_antigravity_root", side_effect=_track_scan):
        reader.poll(cfg, commit=False)
    # Only base_agy + the 5 hot dirs (<= 6), NOT 181!
    assert len(scanned_2nd) <= 6

    watcher = OrcaActivityWatcher(orca_discovery=OrcaDiscoveryCache(user_data_dir=tmp_path / "orca"))
    prefs = AgentPreferences(enabled=True, monitor_orca_sessions=True)
    _, _, agy_first = watcher.extra_roots(prefs, tmp_path / "c", tmp_path / "x", tmp_path / "base_agy")
    _, _, agy_second = watcher.extra_roots(prefs, tmp_path / "c", tmp_path / "x", tmp_path / "base_agy")
    assert len(agy_first) >= 180
    assert len(agy_second) <= 6


# ---------------------------------------------------------------------------
# 5. OrcaDiscoveryCache >1s steady hit + fingerprint skips json.loads + orchestration 5m filter
# ---------------------------------------------------------------------------


def test_orca_discovery_steady_cache_fingerprint_and_orchestration_5min_filter(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir()
    dom_db = orca_dir / "agent-session-domain.db"
    conn = _create_indexed_orca_domain_db(dom_db)
    now = datetime(2026, 12, 22, 15, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    for i in range(40):
        rec = {
            "provider": "antigravity",
            "adoptedNativeId": f"nat-{i}",
            "lease": {"claimStatus": "live" if i == 0 else "released", "ownerProcess": {"pid": 5000 + i}},
            "lastTurn": {"state": "open" if i == 0 else "settled", "at": now_ms - 5_000},
            "updatedAt": now_ms - 5_000,
        }
        conn.execute("INSERT INTO agent_session_records (session_id, record_json) VALUES (?, ?)", (f"sess-{i}", json.dumps(rec)))
    conn.execute(
        "INSERT INTO journal_items VALUES ('sess-0','e1','t-run',10,10,0,0,'tool-call','running',1,'t1',0,NULL,0,NULL,NULL,NULL,?)",
        (json.dumps({"body": {"name": "Edit", "startedAt": now_ms - 2_000}}),),
    )
    conn.commit()
    conn.close()

    cache = OrcaDiscoveryCache(user_data_dir=orca_dir, index_ttl_seconds=8.0, min_refresh_cooldown_seconds=0.0)
    # 5a: >1s steady state poll_live_activities hits cache without re-querying SQLite
    with patch.object(orca_discovery, "query_journal_activity_rows", wraps=orca_sqlite.query_journal_activity_rows) as spy_q:
        acts1 = cache.poll_live_activities(now, alive_pids={5000})
        acts2 = cache.poll_live_activities(now + timedelta(seconds=12), alive_pids={5000})
        assert len(acts1) == 1 and acts1[0].phase == "running"
        assert acts2 == acts1
        assert spy_q.call_count == 1

    # 5b: refresh_index past 8s TTL (<60s) does NOT rescan agy-sessions when agy_sig is unchanged
    base_mono = time.monotonic() + 100.0
    cache.refresh_index(now_mono=base_mono)
    with patch.object(cache, "_scan_agy_roots", wraps=cache._scan_agy_roots) as spy_scan:
        cache.refresh_index(now_mono=base_mono + 15.0)
        assert spy_scan.call_count == 0

    # 5c: Updating 1 of 40 rows skips json.loads for the 39 unchanged rows
    conn2 = sqlite3.connect(dom_db)
    rec0_new = {
        "provider": "antigravity",
        "adoptedNativeId": "nat-0",
        "lease": {"claimStatus": "live", "ownerProcess": {"pid": 5000}},
        "lastTurn": {"state": "open", "at": now_ms + 1_000},
        "updatedAt": now_ms + 1_000,
    }
    conn2.execute("UPDATE agent_session_records SET record_json = ? WHERE session_id = 'sess-0'", (json.dumps(rec0_new),))
    conn2.commit()
    conn2.close()
    st = dom_db.stat()
    os.utime(dom_db, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    with patch.object(orca_discovery.json, "loads", wraps=json.loads) as spy_loads:
        cache.refresh_index(now_mono=base_mono + 20.0)
        assert spy_loads.call_count == 1

    # 5d: Orchestration 5-minute filter (ISO TEXT + numeric ms) & cooldown
    orch_db = orca_dir / "orchestration.db"
    oc = sqlite3.connect(orch_db)
    oc.execute(
        "CREATE TABLE dispatch_contexts ("
        "id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, assignee_orca_session_id TEXT, "
        "creator_orca_session_id TEXT, creator_dispatch_id TEXT, status TEXT, depth INTEGER, "
        "dispatched_at TEXT, completed_at TEXT, last_heartbeat_at TEXT)"
    )
    oc.execute("CREATE TABLE worker_dispatches (dispatch_id TEXT PRIMARY KEY, state TEXT, stage TEXT, worktree_id TEXT, start_options TEXT)")
    oc.execute("CREATE TABLE worker_presence (dispatch_id TEXT PRIMARY KEY, presence TEXT)")
    oc.execute("CREATE TABLE bot_requests (message_id TEXT PRIMARY KEY, root_key TEXT, from_bot_id TEXT, to_bot_id TEXT, purpose TEXT, depth INTEGER, created_at TEXT, taken_by TEXT, awaiting INTEGER)")
    iso_recent = (now - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    iso_old = (now - timedelta(seconds=600)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    oc.executemany(
        "INSERT INTO dispatch_contexts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("d-active", "r1", "t1", "w-active", "c1", "", "running", 1, iso_recent, None, iso_recent),
            ("d-recent", "r1", "t2", "w-recent", "c1", "", "completed", 1, iso_old, iso_recent, iso_recent),
            ("d-old", "r1", "t3", "w-old", "c1", "", "completed", 1, iso_old, iso_old, iso_old),
        ],
    )
    oc.executemany(
        "INSERT INTO bot_requests VALUES (?,?,?,?,?,?,?,?,?)",
        [
            ("b-await", "rk", "b1", "b2", "review", 1, (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), "b2", 1),
            ("b-recent", "rk", "b1", "b2", "ping", 1, (now - timedelta(seconds=60)).strftime("%Y-%m-%d %H:%M:%S"), "b2", 0),
            ("b-old", "rk", "b1", "b2", "stale", 1, (now - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S"), "b2", 0),
        ],
    )
    oc.commit()
    oc.close()

    orch_cache = OrcaOrchestrationCache(user_data_dir=orca_dir, min_refresh_cooldown_seconds=1.5)
    snap = orch_cache.snapshot(now_utc=now, now_mono=10.0)
    assert {d.dispatch_id for d in snap.dispatches} == {"d-active", "d-recent"}
    assert {b.message_id for b in snap.bot_requests} == {"b-await", "b-recent"}

    # Cooldown throttles rapid WAL changes within <1.5s, reloads at >=1.5s
    oc2 = sqlite3.connect(orch_db)
    oc2.execute("INSERT INTO dispatch_contexts VALUES ('d-new','r1','t4','w-new','c1','','running',1,?,NULL,?)", (iso_recent, iso_recent))
    oc2.commit()
    oc2.close()
    st_o = orch_db.stat()
    os.utime(orch_db, ns=(st_o.st_atime_ns, st_o.st_mtime_ns + 1_000_000))
    snap_throttled = orch_cache.snapshot(now_utc=now, now_mono=10.5)
    assert snap_throttled.parent_for_session("w-new") is None
    snap_reloaded = orch_cache.snapshot(now_utc=now, now_mono=12.0)
    assert snap_reloaded.parent_for_session("w-new") is not None


# ---------------------------------------------------------------------------
# 6. Detector O(1) short-circuit + single tokenization & process_utils PID reuse safety
# ---------------------------------------------------------------------------


def test_detector_o1_short_circuit_and_single_tokenization() -> None:
    entries = list(AGENT_CATALOG_BY_ID.values())
    unrelated = [
        ProcessSample(pid=100 + i, ppid=1, cpu_percent=1.0, comm="svchost.exe" if i % 2 else "chrome.exe", args="C:\\Windows\\System32\\svchost.exe -k netsvcs")
        for i in range(100)
    ]
    tracker = det_mod.ProcessActivityTracker()
    prefs = AgentPreferences(enabled=True)

    with patch.object(det_mod, "_split_cmdline_tokens", wraps=process_utils.split_cmdline_tokens) as spy_tok:
        tracker.evaluate(unrelated, prefs, datetime.now(UTC))
        assert spy_tok.call_count == 0

        interp = ProcessSample(
            pid=9001, ppid=1, cpu_percent=10.0, comm="node.exe",
            args='C:\\Program Files\\nodejs\\node.exe C:\\Users\\dev\\AppData\\Roaming\\npm\\node_modules\\@anthropic-ai\\claude-code\\cli.js',
        )
        matched = det_mod.match_process(interp, entries, ())
        assert matched is not None and matched[0] == "claude_code"
        assert spy_tok.call_count == 1

    # Pure-string normalize_exe_name edge cases (no Path allocation)
    with patch.object(Path, "name", property(lambda self: (_ for _ in ()).throw(AssertionError("no Path")))):
        assert normalize_exe_name(r'"C:\Program Files\Node\node.exe"') == "node"
        assert normalize_exe_name("/usr/bin/python3") == "python3"
        assert normalize_exe_name("C:\\") == ""
        assert normalize_exe_name("/") == ""
        assert normalize_exe_name("") == ""


@pytest.mark.skipif(os.name != "nt", reason="Win32 FILETIME/ctypes test")
def test_process_utils_non_agent_cache_and_pid_reuse_safety() -> None:
    process_utils._WIN_NON_AGENT_CACHE.clear()
    process_utils._WIN_CMDLINE_CACHE.clear()

    state = {"ct": 111_000, "cmd": "node.exe C:\\app\\vite-dev-server.js", "nt_calls": 0}

    class _FakeKernel32:
        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            return 42

        def GetProcessTimes(self, handle: int, ct: Any, et: Any, kt: Any, ut: Any) -> int:
            ct._obj.dwLowDateTime = state["ct"] & 0xFFFFFFFF
            ct._obj.dwHighDateTime = state["ct"] >> 32
            kt._obj.dwLowDateTime = 100
            ut._obj.dwLowDateTime = 100
            return 1

        def CloseHandle(self, handle: int) -> int:
            return 1

    class _FakeNtdll:
        def NtQueryInformationProcess(self, handle: int, cls: int, buf: Any, buf_len: int, needed: Any) -> int:
            encoded = state["cmd"].encode("utf-16-le")
            hdr = ctypes.sizeof(process_utils._UNICODE_STRING)
            total = hdr + len(encoded)
            needed._obj.value = total
            if buf is None:
                return -1073741789  # STATUS_BUFFER_TOO_SMALL
            state["nt_calls"] += 1
            ustr = process_utils._UNICODE_STRING.from_buffer(buf)
            ustr.Length = len(encoded)
            ustr.MaximumLength = len(encoded)
            ustr.Buffer = ctypes.addressof(buf) + hdr
            ctypes.memmove(ctypes.addressof(buf) + hdr, encoded, len(encoded))
            return 0

    k32, ntdll = _FakeKernel32(), _FakeNtdll()
    markers = frozenset(("claude", "codex"))

    # Call 1: non-agent node.exe -> queried once and cached under (pid=7777, ct=111_000)
    _, cmd1, skipped1 = process_utils._read_windows_process_details(
        k32, ntdll, 7777, fetch_cmdline=True, now_mono=1.0, sample_cpu=True,
        skip_non_agent=True, norm_exe="node", non_agent_markers=markers,
    )
    assert skipped1 is True
    assert cmd1 == state["cmd"]
    assert state["nt_calls"] == 1
    assert (7777, 111_000) in process_utils._WIN_NON_AGENT_CACHE

    # Call 2: same (pid, ct) -> hits _WIN_NON_AGENT_CACHE with ZERO NtQueryInformationProcess calls
    _, cmd2, skipped2 = process_utils._read_windows_process_details(
        k32, ntdll, 7777, fetch_cmdline=True, now_mono=2.0, sample_cpu=True,
        skip_non_agent=True, norm_exe="node", non_agent_markers=markers,
    )
    assert skipped2 is True and cmd2 is None
    assert state["nt_calls"] == 1

    # Call 3: PID 7777 reused with NEW creation_time -> cache MISS -> detects real claude agent
    state["ct"] = 222_000
    state["cmd"] = "node.exe C:\\npm\\claude-code\\cli.js"
    _, cmd3, skipped3 = process_utils._read_windows_process_details(
        k32, ntdll, 7777, fetch_cmdline=True, now_mono=3.0, sample_cpu=True,
        skip_non_agent=True, norm_exe="node", non_agent_markers=markers,
    )
    assert skipped3 is False
    assert cmd3 == state["cmd"]
    assert state["nt_calls"] == 2
    process_utils._WIN_NON_AGENT_CACHE.clear()
    process_utils._WIN_CMDLINE_CACHE.clear()
