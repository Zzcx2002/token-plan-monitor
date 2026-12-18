"""Unit tests for per-model token statistics, presentation models, and live polling."""
from __future__ import annotations

import csv
import io
import json
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.agent.models import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.log_line_parsers import (
    parse_antigravity_line,
    parse_claude_line,
    parse_codex_line_with_state,
)
from token_plan_monitor.metered.log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.presentation import (
    metered_hover_line,
    metered_menu_lines,
)
from token_plan_monitor.metered.reconciler import build_view_state, reconcile_account
from token_plan_monitor.metered.token_presentation import (
    TokenDeltaTracker,
    build_token_sparkline_geometry,
    build_token_stats_view_model,
    format_island_compact_token_text,
    format_island_model_rows,
    format_island_token_header,
    format_token_stats_clipboard,
    format_token_stats_csv,
)
from token_plan_monitor.metered.token_stats import (
    build_token_island_summary,
    build_token_stats,
    canonical_model_key,
    normalize_breakdown,
    short_model_label,
)
from token_plan_monitor.runtime import AppRuntime


def _ev(
    eid: str,
    ts: datetime,
    model: str,
    *,
    account_id: str = CLAUDE_LOG_ACCOUNT_ID,
    source: str = "local_log",
    in_tok: int = 100,
    out_tok: int = 40,
    cache_read: int = 200,
    cache_write: int = 50,
    reasoning: int = 0,
    reasoning_in_out: bool | None = False,
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=eid,
        timestamp=ts,
        account_id=account_id,
        provider="openai_compatible",
        model=model,
        usage=TokenUsageBreakdown(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            reasoning_tokens=reasoning,
            requests=1,
            reasoning_included_in_output=reasoning_in_out,
        ),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=Decimal("0.005"),
        currency="USD",
        source=source,
    )


def test_default_log_reader_enabled_and_preserves_explicit_false() -> None:
    assert MeteredLogReaderConfig().enabled is True
    assert MeteredLogReaderConfig.from_dict({}).enabled is True
    assert MeteredLogReaderConfig.from_dict({"enabled": False}).enabled is False


def test_normalize_breakdown_conservation_and_cache_hit() -> None:
    u_excl = TokenUsageBreakdown(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=300,
        cache_write_tokens=100,
        reasoning_tokens=20,
        requests=2,
        reasoning_included_in_output=False,
    )
    n1 = normalize_breakdown(u_excl)
    assert n1.pure_output_tokens == 50
    assert n1.output_tokens == 70
    assert n1.total_tokens == 100 + 50 + 20 + 300 + 100
    assert abs(n1.cache_hit_ratio - (300 / 500)) < 1e-9

    u_incl = TokenUsageBreakdown(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=0,
        cache_write_tokens=0,
        reasoning_tokens=20,
        requests=1,
        reasoning_included_in_output=True,
    )
    n2 = normalize_breakdown(u_incl)
    assert n2.pure_output_tokens == 30
    assert n2.output_tokens == 50
    assert n2.total_tokens == 150
    assert n2.cache_hit_ratio == 0.0

    # None heuristic: reasoning <= output -> included
    u_none = TokenUsageBreakdown(
        input_tokens=10,
        output_tokens=50,
        reasoning_tokens=15,
        reasoning_included_in_output=None,
    )
    n3 = normalize_breakdown(u_none)
    assert n3.pure_output_tokens == 35
    assert n3.total_tokens == 60


def test_hardened_log_parsers_extract_model_and_cache_fields(tmp_path) -> None:
    p = tmp_path / "sess.jsonl"
    # Claude nested cache_creation object
    cl_line = json.dumps({
        "uuid": "u1",
        "timestamp": "2026-12-15T08:00:00Z",
        "message": {
            "model": "claude-sonnet-4-6",
            "usage": {
                "input_tokens": 120,
                "output_tokens": 30,
                "cache_read_input_tokens": 400,
                "cache_creation": {"ephemeral_5m_input_tokens": 80, "ephemeral_1h_input_tokens": 20},
            },
        },
    })
    ev_cl = parse_claude_line(cl_line, path=p, offset_hint=0, overrides=())
    assert ev_cl is not None
    assert ev_cl.model == "claude-sonnet-4-6"
    assert ev_cl.usage.cache_write_tokens == 100

    # Codex nested collaboration_mode.settings.model
    cx_line = json.dumps({
        "id": "cx1",
        "timestamp": "2026-12-15T08:01:00Z",
        "payload": {
            "collaboration_mode": {"settings": {"model": "gpt-5.3-codex"}},
            "info": {
                "last_token_usage": {
                    "input_tokens": 500,
                    "cached_input_tokens": 200,
                    "output_tokens": 100,
                    "reasoning_output_tokens": 40,
                },
                "total_token_usage": {"total_tokens": 600},
            },
        },
    })
    ev_cx, m_state, tot_state = parse_codex_line_with_state(cx_line, path=p, offset_hint=0, overrides=())
    assert ev_cx is not None
    assert ev_cx.model == "gpt-5.3-codex"
    assert m_state == "gpt-5.3-codex"
    assert tot_state == 600
    assert ev_cx.usage.input_tokens == 300
    assert ev_cx.usage.cache_read_tokens == 200

    # Antigravity cache_write & reasoning & model_name
    agy_line = json.dumps({
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "model_name": "gemini-2.5-pro",
        "created_at": "2026-12-15T08:02:00Z",
        "step_index": 3,
        "input_tokens": 200,
        "output_tokens": 60,
        "cache_read_tokens": 1000,
        "cache_write_tokens": 150,
        "thinking_tokens": 25,
    })
    ev_agy = parse_antigravity_line(agy_line, path=p, conv_id="conv-1", offset_hint=0, overrides=())
    assert ev_agy is not None
    assert ev_agy.model == "gemini-2.5-pro"
    assert ev_agy.usage.cache_write_tokens == 150
    assert ev_agy.usage.reasoning_tokens == 25


def test_per_model_aggregation_cross_source_and_zero_token_bill_non_suppression() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    today_str = now.astimezone().strftime("%Y-%m-%d")
    cfg_ark = MeteredAccountConfig(account_id="ark-1", provider="volcengine_metered", label="Ark", currency="CNY")
    cfg_mimo = MeteredAccountConfig(account_id="mimo-1", provider="xiaomi_mimo", label="MiMo", currency="CNY")

    # Zero-token official bill for Ark with same model name must NOT suppress local_log tokens
    zero_bill = OfficialDailyBill(
        date=today_str,
        account_id="ark-1",
        model="claude-sonnet-4-6",
        usage=TokenUsageBreakdown(),
        actual_cost=Decimal("5.00"),
        currency="CNY",
    )
    # Non-zero official token bill for MiMo should merge cleanly
    mimo_bill = OfficialDailyBill(
        date=today_str,
        account_id="mimo-1",
        model="mimo-v2-pro",
        usage=TokenUsageBreakdown(input_tokens=500, output_tokens=200, cache_read_tokens=1000, requests=3),
        actual_cost=Decimal("1.20"),
        currency="CNY",
    )

    events = (
        _ev("e1", now - timedelta(seconds=5), "Claude-Sonnet-4-6", account_id=CLAUDE_LOG_ACCOUNT_ID, in_tok=100, out_tok=40, cache_read=200, cache_write=50),
        _ev("e2", now - timedelta(seconds=10), "claude-sonnet-4-6", account_id="ark-1", source="local_proxy", in_tok=300, out_tok=60, cache_read=100, cache_write=0),
        _ev("e3", now - timedelta(seconds=35), "gpt-5.3-codex", account_id=CODEX_LOG_ACCOUNT_ID, in_tok=80, out_tok=50, cache_read=120, cache_write=0, reasoning=20, reasoning_in_out=True),
    )
    acct_states = [
        reconcile_account(cfg_ark, balance=None, bills=[zero_bill], events=[events[1]], now=now),
        reconcile_account(cfg_mimo, balance=None, bills=[mimo_bill], events=[], now=now),
    ]
    state = build_view_state(acct_states, events=events, bills=[zero_bill, mimo_bill], log_reader_active=True, now=now)
    assert len(state.official_token_bills) == 1

    snap = build_token_stats(state, range_key="today", now=now, session_started_at=now - timedelta(hours=1))
    assert len(snap.all_models) == 3
    sonnet = next(m for m in snap.all_models if m.model_key == "claude-sonnet-4-6")
    assert sonnet.usage.input_tokens == 400
    assert sonnet.usage.output_tokens == 100
    assert sonnet.usage.cache_read_tokens == 300
    assert sonnet.usage.cache_write_tokens == 50
    assert sonnet.sources == ("claude_code", "local_proxy")
    assert sonnet.is_active is True

    codex = next(m for m in snap.all_models if m.model_key == "gpt-5.3-codex")
    assert codex.is_active is False  # 35s > 20s active window
    assert codex.usage.pure_output_tokens == 30
    assert codex.usage.reasoning_tokens == 20

    mimo = next(m for m in snap.all_models if m.model_key == "mimo-v2-pro")
    assert mimo.sources == ("official_bill",)
    assert mimo.usage.total_tokens == 1700

    # Focused model filter keeps all_models intact while narrowing totals & buckets
    focused = build_token_stats(state, range_key="today", model_filter="gpt-5.3-codex", now=now)
    assert focused.model_filter == "gpt-5.3-codex"
    assert focused.totals.total_tokens == 250
    assert len(focused.models) == 1
    assert len(focused.all_models) == 3


def test_ranges_sorts_decay_delta_tracker_and_sparkline() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    sess_start = now - timedelta(minutes=10)
    events = (
        _ev("e_old", now - timedelta(days=5), "gemini-2.5-pro", account_id=ANTIGRAVITY_LOG_ACCOUNT_ID, in_tok=500, out_tok=100, cache_read=0, cache_write=0),
        _ev("e_cur", now - timedelta(seconds=10), "claude-sonnet-4-6", in_tok=100, out_tok=50, cache_read=400, cache_write=50),
    )
    state = MeteredViewState(events=events, log_reader_active=True, updated_at=now)

    s_sess = build_token_stats(state, range_key="session", now=now, session_started_at=sess_start)
    assert s_sess.totals.total_tokens == 600
    assert len(s_sess.buckets) == 30

    s_7d = build_token_stats(state, range_key="7d", sort_key="input", now=now)
    assert s_7d.totals.total_tokens == 1200
    assert s_7d.models[0].model_key == "gemini-2.5-pro"

    # 60s live rate decay
    s_decayed = build_token_stats(state, range_key="today", now=now + timedelta(seconds=70))
    assert s_decayed.live_tokens_per_min == 0
    assert s_decayed.live_active is False

    # Delta tracker burst accumulation & expiry
    tracker = TokenDeltaTracker(hold_seconds=2.4)
    assert tracker.observe("__total__", 1000, 10.0) == 0
    assert tracker.observe("__total__", 1300, 10.5) == 300
    assert tracker.observe("__total__", 1500, 11.0) == 500
    assert tracker.observe("__total__", 1500, 14.0) == 0
    tracker.reset()
    assert tracker.observe("__total__", 2000, 15.0) == 0

    # Dual-mode sparkline geometry conservation
    g_dim = build_token_sparkline_geometry(s_sess, 300.0, 90.0, mode="dimension")
    g_mod = build_token_sparkline_geometry(s_sess, 300.0, 90.0, mode="model")
    assert len(g_dim.bars) == 30
    assert len(g_mod.bars) == 30
    assert sum(b.total_tokens for b in g_dim.bars) == 600
    assert sum(b.total_tokens for b in g_mod.bars) == 600

    # ViewModel + Clipboard + CSV export
    vm = build_token_stats_view_model(s_7d, delta_tracker=tracker, now_mono=15.0)
    assert len(vm.kpis) == 4
    clip = format_token_stats_clipboard(s_7d)
    assert "gemini-2.5-pro" in clip
    csv_text = format_token_stats_csv(s_7d)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[0]["model"] == "gemini-2.5-pro"


def test_island_summary_and_formatting() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    events = (
        _ev("e1", now - timedelta(seconds=5), "claude-sonnet-4-6", in_tok=1000, out_tok=200, cache_read=800, cache_write=0),
        _ev("e2", now - timedelta(seconds=40), "gpt-5.3-codex", account_id=CODEX_LOG_ACCOUNT_ID, in_tok=500, out_tok=100, cache_read=400, cache_write=0),
    )
    state = MeteredViewState(events=events, log_reader_active=True, updated_at=now)
    summary = build_token_island_summary(state, now=now, session_started_at=now - timedelta(minutes=5))
    assert summary.today_total == 3000
    assert summary.is_live is True
    assert len(summary.top_models) == 2
    assert summary.top_models[0].model == "claude-sonnet-4-6"
    assert format_island_compact_token_text(summary, working=True) != ""
    assert format_island_compact_token_text(
        build_token_island_summary(state, now=now + timedelta(seconds=60)),
        working=False,
    ) == ""
    hdr_l, hdr_r = format_island_token_header(summary)
    assert "3.0K" in hdr_l
    assert "命中" in hdr_r
    rows = format_island_model_rows(summary)
    assert len(rows) == 2
    assert short_model_label("claude-sonnet-4-6-20260514") == "Sonnet 4.6"
    assert canonical_model_key("  GPT-5.3-Codex ") == "gpt-5.3-codex"


def test_adaptive_polling_rate_decay_and_runtime_live_boost(tmp_path) -> None:
    storage = Storage(data_dir=tmp_path)
    storage.save_metered_preferences(MeteredPreferences(log_reader=MeteredLogReaderConfig(enabled=False)))
    empty_reader = MeteredLogReader(
        claude_root=tmp_path / "c",
        codex_root=tmp_path / "x",
        antigravity_root=tmp_path / "a",
    )
    now_holder = [datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)]
    mon = MeteredMonitor(storage, clock=lambda: now_holder[0], log_reader=empty_reader)
    assert mon._live_log_poll_interval_locked(time.monotonic()) == mon.LOG_POLL_IDLE_SECONDS

    mon.set_live_boost(True)
    assert mon._live_log_poll_interval_locked(time.monotonic()) == mon.LOG_POLL_ACTIVE_SECONDS

    # Live rate decay clears stale live_tokens_per_min
    ev = _ev("ev-decay", now_holder[0], "claude-sonnet-4-6", in_tok=500, out_tok=100, cache_read=0, cache_write=0)
    mon._handle_live_events_batch((ev,))
    mon._dirty_deadline = 0.0
    mon._flush_dirty_reconcile()
    assert mon.get_state().live_tokens_per_min == 600
    now_holder[0] = now_holder[0] + timedelta(seconds=65)
    mon._decay_live_rate_if_needed()
    assert mon.get_state().live_tokens_per_min == 0

    # AppRuntime forwards has_active_agents to metered_monitor.set_live_boost
    class _FakeMonitor:
        on_state = None
        on_multi_state = None
        notifier = None
        def start(self): pass
        def stop(self, timeout=2.5): pass
        def get_state(self): return None

    boost_calls: list[bool] = []
    class _FakeMetered:
        on_state = None
        on_alert = None
        def start(self): pass
        def stop(self, timeout=2.5): pass
        def set_live_boost(self, active: bool): boost_calls.append(active)

    class _FakeAgent:
        def __init__(self, on_snapshot): self.on_snapshot = on_snapshot
        on_notify = None
        def start(self): pass
        def stop(self, timeout=2.5): pass

    captured_cb = []
    def _make_runtime():
        rt = AppRuntime(
            storage,
            monitor=_FakeMonitor(),
            agent_monitor=None,
            metered_monitor=_FakeMetered(),
            on_agent=lambda s: captured_cb.append(s),
        )
        return rt

    rt = _make_runtime()
    active_snap = AgentActivitySnapshot(
        sessions=(AgentSession(agent_id="claude_code", label="Claude", phase="running", source="hook", session_key="s1"),),
    )
    rt.agent_monitor.on_snapshot(active_snap)
    assert boost_calls == [True]
    assert len(captured_cb) == 1
    assert rt.reset_token_session() >= rt.session_started_at

    # Injected agent_monitor also gets live_boost via bind_agent_callbacks
    boost_calls.clear()
    injected_agent = _FakeAgent(None)
    injected_cb = []
    rt2 = AppRuntime(
        storage,
        monitor=_FakeMonitor(),
        agent_monitor=injected_agent,
        metered_monitor=_FakeMetered(),
        on_agent=lambda s: injected_cb.append(s),
    )
    rt2.bind_agent_callbacks(lambda s: injected_cb.append(s))
    injected_agent.on_snapshot(active_snap)
    assert boost_calls == [True]
    assert len(injected_cb) == 1


def test_review_fixes_regression_edge_cases(tmp_path) -> None:
    # 1. metered_hover_line / metered_menu_lines ignore log-only synthetic accounts
    log_only_cfg = MeteredAccountConfig(
        account_id=CLAUDE_LOG_ACCOUNT_ID, provider="openai_compatible", label="Claude Log", currency="USD"
    )
    log_only_state = MeteredViewState(
        accounts=(reconcile_account(log_only_cfg, balance=None, bills=[], events=[]),),
        totals_today=(("USD", Decimal("1.50")),),
        totals_month=(("USD", Decimal("12.00")),),
    )
    assert metered_hover_line(log_only_state) == ""
    assert metered_menu_lines(log_only_state) == []

    # 2. normalize_breakdown & TokenUsageBreakdown when reasoning_included_in_output=True and output < reasoning
    u_short = TokenUsageBreakdown(
        input_tokens=10, output_tokens=0, reasoning_tokens=50, reasoning_included_in_output=True
    )
    assert u_short.total_tokens == 60
    nb = normalize_breakdown(u_short)
    assert nb.pure_output_tokens == 0
    assert nb.output_tokens == 50
    assert nb.total_tokens == 60

    # 3. null JSON fields & Codex output_tokens_details & Antigravity whitespace model
    p = tmp_path / "nulls.jsonl"
    cx_null = json.dumps({
        "id": "cx-null",
        "timestamp": "2026-12-15T08:00:00Z",
        "payload": {
            "model": "gpt-5.3-codex",
            "info": {
                "last_token_usage": {
                    "input_tokens": None,
                    "prompt_tokens": 120,
                    "cached_input_tokens": None,
                    "cache_read_input_tokens": 20,
                    "output_tokens": None,
                    "completion_tokens": 40,
                    "reasoning_output_tokens": None,
                    "output_tokens_details": {"reasoning_tokens": 15},
                },
            },
        },
    })
    ev_cx, _, _ = parse_codex_line_with_state(cx_null, path=p, offset_hint=0, overrides=())
    assert ev_cx is not None
    assert ev_cx.usage.input_tokens == 100
    assert ev_cx.usage.cache_read_tokens == 20
    assert ev_cx.usage.output_tokens == 40
    assert ev_cx.usage.reasoning_tokens == 15

    agy_ws = json.dumps({
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "model": "   ",
        "model_name": "gemini-2.5-flash",
        "input_tokens": 50,
        "output_tokens": 10,
        "cache_write_tokens": None,
        "cache_creation_input_tokens": 30,
    })
    ev_agy = parse_antigravity_line(agy_ws, path=p, conv_id="c1", offset_hint=0, overrides=())
    assert ev_agy is not None
    assert ev_agy.model == "gemini-2.5-flash"
    assert ev_agy.usage.cache_write_tokens == 30

    # 4. session excludes undated official_token_bills, local_log deduplicates CN official bill, explicit model_filter preserved
    now = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)  # 10:00 UTC+8 (before noon)
    mimo_cfg = MeteredAccountConfig(account_id="mimo-1", provider="xiaomi_mimo", label="MiMo", currency="CNY")
    mimo_bill_dup = OfficialDailyBill(
        date="2026-12-15",
        account_id="mimo-1",
        model="claude-sonnet-4-6",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=40, requests=1),
        actual_cost=Decimal("0.20"),
    )
    mimo_bill_only = OfficialDailyBill(
        date="2026-12-15",
        account_id="mimo-1",
        model="mimo-v2-pro",
        usage=TokenUsageBreakdown(input_tokens=500, output_tokens=100, requests=2),
        actual_cost=Decimal("0.50"),
    )
    ev_today = _ev("ev-today", now - timedelta(seconds=10), "claude-sonnet-4-6", in_tok=100, out_tok=40, cache_read=0, cache_write=0)
    st = build_view_state(
        [reconcile_account(mimo_cfg, balance=None, bills=[mimo_bill_dup, mimo_bill_only], events=[], now=now)],
        events=(ev_today,),
        bills=[mimo_bill_dup, mimo_bill_only],
        log_reader_active=True,
        now=now,
    )
    s_sess = build_token_stats(st, range_key="session", now=now, session_started_at=now - timedelta(minutes=5))
    assert s_sess.totals.total_tokens == 140  # official daily bill excluded from session
    s_today = build_token_stats(st, range_key="today", now=now)
    assert s_today.totals.total_tokens == 740  # claude-sonnet-4-6 NOT double-counted with mimo_bill_dup!
    s_missing_model = build_token_stats(st, range_key="today", model_filter="nonexistent-model", now=now)
    assert s_missing_model.model_filter == "nonexistent-model"
    assert s_missing_model.totals.total_tokens == 0
    assert len(s_missing_model.all_models) == 2

    # 5. TokenDeltaTracker clears burst on downward total and resets on scope change + narrow 90d sparkline
    tr = TokenDeltaTracker(hold_seconds=2.4)
    assert tr.observe("__total__", 1000, 1.0) == 0
    assert tr.observe("__total__", 1300, 1.5) == 300
    assert tr.observe("__total__", 900, 2.0) == 0  # downward correction clears burst
    assert tr.has_active_bursts(2.1) is False
    g_90 = build_token_sparkline_geometry(build_token_stats(st, range_key="90d", now=now), 150.0, 60.0)
    for i in range(len(g_90.bars) - 1):
        assert g_90.bars[i].x1 <= g_90.bars[i + 1].x0 + 1e-9
    assert build_token_sparkline_geometry(s_today, 4.0, 4.0).bars == ()

    # 6. Partial live rate decay in MeteredMonitor
    storage = Storage(data_dir=tmp_path)
    now_h = [datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)]
    mon = MeteredMonitor(storage, clock=lambda: now_h[0], log_reader=MeteredLogReader(
        claude_root=tmp_path / "c", codex_root=tmp_path / "x", antigravity_root=tmp_path / "a",
    ))
    e1 = _ev("p1", now_h[0], "m1", in_tok=500, out_tok=0, cache_read=0, cache_write=0)
    e2 = _ev("p2", now_h[0] + timedelta(seconds=30), "m1", in_tok=200, out_tok=0, cache_read=0, cache_write=0)
    mon._handle_live_events_batch((e1, e2))
    mon._dirty_deadline = 0.0
    mon._flush_dirty_reconcile()
    now_h[0] = now_h[0] + timedelta(seconds=30)
    mon._decay_live_rate_if_needed()
    assert mon.get_state().live_tokens_per_min == 700
    now_h[0] = now_h[0] + timedelta(seconds=35)  # e1 expired (>60s), e2 still live (35s)
    mon._decay_live_rate_if_needed()
    assert mon.get_state().live_tokens_per_min == 200
