"""Comprehensive regression tests for Stage A backend remediation items, shared contracts,
``metered.card_presentation``, and ``metered.monitor_log_poll``.
"""
from __future__ import annotations

import concurrent.futures
import csv
import json
import os
import sys
import threading
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from token_plan_monitor.agent.log_parsers import classify_claude_tail
from token_plan_monitor.agent.log_scanner import AntigravityDirCache
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.core.agent_log_common import MtimeDirCache
from token_plan_monitor.core.export import (
    export_metered_daily_buckets_csv,
    export_metered_daily_buckets_json,
    filter_metered_daily_buckets,
    filter_metered_events,
)
from token_plan_monitor.core.models import (
    AuthenticationError,
    NetworkError,
    ProviderError,
    Settings,
)
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.plan_account_sync import (
    assign_legacy_history_for_monitor,
    merge_concurrent_view_settings,
)
from token_plan_monitor.core.plan_monitor_helper import AccountSlot, resolve_requested_target
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.alerts import evaluate_metered_alerts
from token_plan_monitor.metered.card_presentation import (
    enabled_metered_accounts,
    has_multiple_metered_accounts,
    metered_card_account_rows,
)
from token_plan_monitor.metered.clients.generic_openai import GenericOpenAIMeteredClient
from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient
from token_plan_monitor.metered.log_reader import (
    CLAUDE_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_VOLCENGINE,
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    MeteredViewState,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.monitor_log_poll import (
    collect_proxy_secrets,
    compute_live_rate_and_decay_wait,
    compute_poll_delay_seconds,
    get_or_create_proxy_token,
    poll_and_persist_local_logs,
)
from token_plan_monitor.metered.polling import next_wait_timeout
from token_plan_monitor.metered.providers import _is_forbidden_host
from token_plan_monitor.metered.proxy_transport import _ThreadedHTTPServer
from token_plan_monitor.metered.reconciler import (
    build_view_state,
    deduplicate_events,
)
from token_plan_monitor.metered.state_builder import (
    compute_rebuilt_state,
    merge_incremental_events,
)
from token_plan_monitor.metered.token_presentation import format_token_stats_csv
from token_plan_monitor.metered.token_stats import (
    ModelTokenStats,
    TokenDimensionCounts,
    TokenStatsSnapshot,
    build_token_island_summary,
    build_token_stats,
)
from token_plan_monitor.providers import antigravity_discovery as agy_disc
from token_plan_monitor.providers.codex import CodexClient
from token_plan_monitor.providers.mimo import XiaomiMiMoTokenPlanClient
from token_plan_monitor.runtime import AppRuntime


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.store[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


def _ev(
    eid: str,
    ts: datetime,
    *,
    account_id: str = "acct-1",
    provider: str = "openai_compatible",
    model: str = "gpt-5",
    source: str = "local_proxy",
    inp: int = 100,
    out: int = 50,
    cost: str | None = "0.01",
    currency: str = "USD",
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=eid,
        timestamp=ts,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(input_tokens=inp, output_tokens=out, requests=1),
        estimated_cost=Decimal(cost) if cost is not None else None,
        cache_saved_cost=Decimal("0"),
        currency=currency,
        source=source,
    )


# ---------------------------------------------------------------------------
# 1. P0 Crashes & Deadlocks
# ---------------------------------------------------------------------------


def test_p0_merge_concurrent_view_settings_and_resolve_target_default() -> None:
    slots = {
        "a1": AccountSlot(
            account=PlanAccountConfig(account_id="a1", provider="volcengine"),
            credentials=None,
            configured=True,
            source=None,
            items=[],
            history=(),
            unassigned_history=0,
            slot_revision=0,
        ),
    }
    assert resolve_requested_target(slots, "a1", "a2") == "a1"

    old_s = Settings(overview_mode="single", active_target_id="a1")
    cur_s = Settings(overview_mode="all", active_target_id="a2")
    new_s = Settings(overview_mode="single", active_target_id="a1")
    merged, kept, changed = merge_concurrent_view_settings(
        new_s, cur_s, old_s, slots, explicit_active_target=None,
    )
    assert changed is True
    assert merged.overview_mode == "all"
    assert kept == "a1"


def test_p0_assign_legacy_history_wakes_worker_when_in_flight(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    cfg_lock = threading.Lock()
    state_lock = threading.RLock()
    acct = PlanAccountConfig(account_id="a1", provider="volcengine", region="cn-beijing")
    slot = AccountSlot(
        account=acct,
        credentials=None,
        configured=True,
        source=SimpleNamespace(provider="volcengine", region="cn-beijing", account="a1"),
        items=[],
        history=(),
        unassigned_history=0,
        slot_revision=1,
        in_flight=True,
    )
    slots = {"a1": slot}
    wake = threading.Event()
    rev = [1]

    def _bump() -> int:
        rev[0] += 1
        return rev[0]

    with patch.object(storage, "assign_legacy_history"), patch(
        "token_plan_monitor.core.plan_account_sync.load_source_history",
        return_value=((), 0),
    ):
        assign_legacy_history_for_monitor(
            storage,
            cfg_lock,
            state_lock,
            slots,
            region="cn",
            revision=1,
            target_id=None,
            resolve_slot_locked=lambda _tid: slot,
            get_state_revision=lambda: rev[0],
            bump_revision=_bump,
            trends_fn=lambda _h, _s: (),
            wake_event=wake,
            sync_states_locked=lambda: None,
        )
    assert slot.pending is True
    assert wake.is_set()


def test_p0_apply_plan_view_sync_passes_int_revision(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    mon = UsageMonitor(storage)
    seen_revs: list[object] = []

    def _spy(settings, slots, active_id, req_id, *, target_id, overview_mode, hydrated, revision=0):
        seen_revs.append(revision)
        return settings, req_id, False

    with patch("token_plan_monitor.core.monitor.resolve_plan_view_change", side_effect=_spy):
        mon._apply_plan_view(
            target_id=None,
            overview_mode="all",
            persist=False,
            persist_async=False,
            force_publish=True,
        )
    assert seen_revs and isinstance(seen_revs[0], int)


def test_p0_threaded_http_server_done_callback_runs_outside_pending_lock() -> None:
    class _ImmediateExecutor:
        def submit(self, fn, *args, **kwargs):
            fut: concurrent.futures.Future[None] = concurrent.futures.Future()
            fut.set_result(None)
            return fut

    srv = object.__new__(_ThreadedHTTPServer)
    srv._pending_lock = threading.Lock()
    srv._pending_futures = {}
    srv._closed = False
    srv._executor = _ImmediateExecutor()
    srv.process_request_thread = lambda *_a: None
    srv.shutdown_request = lambda *_a: None

    # If add_done_callback runs inside _pending_lock with an already-completed future,
    # _on_future_done tries to acquire _pending_lock and deadlocks. This must complete.
    req = SimpleNamespace()
    _ThreadedHTTPServer.process_request(srv, req, ("127.0.0.1", 1234))
    assert srv._pending_futures == {}


# ---------------------------------------------------------------------------
# 2. P0/P1 Security & Platform Safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "sub.localhost",
        "127.1",
        "2130706433",
        "0177.0.0.1",
        "0x7f000001",
        "0x7f.1",
    ],
)
def test_security_forbidden_host_rejects_ssrf_variants(host: str) -> None:
    assert _is_forbidden_host(host) is True


def test_security_forbidden_host_allows_public_domain() -> None:
    assert _is_forbidden_host("api.openai.com") is False


def test_security_token_stats_csv_neutralizes_formulas() -> None:
    now = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    usage = TokenDimensionCounts(input_tokens=10, pure_output_tokens=5, requests=1)
    snap = TokenStatsSnapshot(
        range_key="today",
        source_filter="all",
        model_filter=None,
        sort_key="total",
        generated_at=now,
        session_started_at=now,
        totals=usage,
        all_totals=usage,
        models=(
            ModelTokenStats(
                model="=CMD('calc')",
                model_key="cmd",
                short_label="cmd",
                sources=("+malicious",),
                usage=usage,
                share_of_total=1.0,
                last_event_at=None,
                is_active=False,
                recent_delta_tokens=0,
            ),
        ),
        all_models=(),
        buckets=(),
        live_tokens_per_min=0,
        live_active=False,
        active_model=None,
        recent_delta_tokens=0,
        available_sources=("all",),
        available_models=("cmd",),
        has_any_data=True,
        log_reader_active=True,
        proxy_running=False,
    )
    csv_text = format_token_stats_csv(snap)
    rows = list(csv.DictReader(csv_text.splitlines()))
    assert rows[0]["model"] == "'=CMD('calc')"
    assert rows[0]["sources"] == "'+malicious"


def test_security_antigravity_scanner_rejects_unsafe_subdirs_before_stat(tmp_path: Path) -> None:
    root = tmp_path / "brain"
    conv = root / "conv-1"
    logs = conv / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    transcript = logs / "transcript.jsonl"
    transcript.write_text('{"type":"USER_INPUT"}\n', encoding="utf-8")

    cache = AntigravityDirCache()
    sys_gen = conv / ".system_generated"
    orig_stat = Path.stat
    stat_paths: list[Path] = []

    def _spy_stat(p: Path, **kw):
        stat_paths.append(p)
        return orig_stat(p, **kw)

    with patch(
        "token_plan_monitor.agent.log_scanner.is_unsafe_path",
        side_effect=lambda p: p == sys_gen,
    ), patch.object(Path, "stat", _spy_stat):
        found = cache.iter_recent(root, datetime.now(UTC), 180.0)
        assert found == []
        assert transcript not in stat_paths


# ---------------------------------------------------------------------------
# 3. Billing, Token Stats & Provider Accuracy
# ---------------------------------------------------------------------------


def test_token_usage_addition_normalizes_mixed_reasoning_flag() -> None:
    a = TokenUsageBreakdown(
        input_tokens=10, output_tokens=50, reasoning_tokens=20,
        requests=1, reasoning_included_in_output=True,
    )
    b = TokenUsageBreakdown(
        input_tokens=10, output_tokens=30, reasoning_tokens=15,
        requests=1, reasoning_included_in_output=False,
    )
    c1 = a + b
    c2 = b + a
    assert c1.reasoning_included_in_output is True
    assert c1.output_tokens == 95
    assert c1.total_tokens == a.total_tokens + b.total_tokens == 115
    assert c2.total_tokens == c1.total_tokens


def test_deduplicate_events_normalizes_proxy_vs_log_model_names() -> None:
    ts = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    proxy_ev = _ev("p-1", ts, model="anthropic/claude-sonnet-4-20250514:thinking", source="local_proxy")
    log_ev = _ev("l-1", ts + timedelta(seconds=5), model="claude-sonnet-4", source="local_log")
    deduped = deduplicate_events([proxy_ev, log_ev])
    assert [e.event_id for e in deduped] == ["p-1"]


def test_build_view_state_suppresses_local_log_across_cn_utc8_boundary() -> None:
    # 2026-12-15T01:00:00Z is 2026-12-15 09:00 CST (CN_BILLING_TZ) and 2026-12-14 17:00 UTC-8
    ev_ts = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)
    volc_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="volc-1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc", currency="CNY"),
        status="ok",
    )
    log_ev = _ev(
        "log-1",
        ev_ts,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="openai_compatible",
        model="doubao-seed",
        source="local_log",
        cost="0.50",
        currency="USD",
    )
    log_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id=CLAUDE_LOG_ACCOUNT_ID, provider="openai_compatible", label="Claude Log", currency="USD"),
        status="ok",
        daily_buckets=(
            DailyCostBucket(
                date=ev_ts.astimezone().strftime("%Y-%m-%d"),
                account_id=CLAUDE_LOG_ACCOUNT_ID,
                currency="USD",
                estimated_cost=Decimal("0.50"),
                primary_cost=Decimal("0.50"),
                status="estimated",
                usage=log_ev.usage,
            ),
        ),
    )
    cn_bill = OfficialDailyBill(
        date="2026-12-15",
        account_id="volc-1",
        model="doubao-seed",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        actual_cost=Decimal("3.00"),
        currency="CNY",
    )
    vs = build_view_state(
        [volc_acct, log_acct],
        events=[log_ev],
        bills=[cn_bill],
        now=ev_ts,
    )
    by_id = {a.config.account_id: a for a in vs.accounts}
    assert by_id[CLAUDE_LOG_ACCOUNT_ID].daily_buckets == ()


def test_token_stats_bill_dt_and_island_midnight_live_stream() -> None:
    pst = timezone(timedelta(hours=-8))
    now = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)  # 2026-12-14 17:00 PST
    volc_cfg = MeteredAccountConfig(account_id="v1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc", currency="CNY")
    # Bill from 2026-12-14 in UTC+8 (previously shifted to Dec 13 20:00 PST and dropped from today!)
    bill = OfficialDailyBill(
        date="2026-12-14",
        account_id="v1",
        model="doubao-pro",
        usage=TokenUsageBreakdown(input_tokens=500, output_tokens=200, requests=2),
        actual_cost=Decimal("2.00"),
        currency="CNY",
    )
    # Midnight live stream event (23:59:55 local yesterday vs 00:00:05 local today)
    midnight_now = datetime(2026, 12, 15, 0, 0, 5, tzinfo=pst)
    prev_ev = _ev("live-1", datetime(2026, 12, 14, 23, 59, 55, tzinfo=pst), inp=120, out=80)
    state_bill = MeteredViewState(
        accounts=(MeteredAccountState(config=volc_cfg),),
        official_token_bills=(bill,),
    )
    state_midnight = MeteredViewState(
        accounts=(MeteredAccountState(config=volc_cfg),),
        events=(prev_ev,),
    )
    with patch("token_plan_monitor.metered.token_stats._local_tz", return_value=pst):
        snap_today = build_token_stats(state_bill, range_key="today", now=now)
        assert snap_today.totals.total_tokens == 700
        assert sum(b.usage.total_tokens for b in snap_today.buckets) == 700

        snap_7d = build_token_stats(state_bill, range_key="7d", now=now)
        assert snap_7d.totals.total_tokens == 700
        assert sum(b.usage.total_tokens for b in snap_7d.buckets) == 700

        island = build_token_island_summary(state_midnight, now=midnight_now)
        assert island.live_tokens_per_min == 200
        assert island.is_live is True


def test_mimo_metered_daily_bills_checks_error_envelope() -> None:
    cfg = MeteredAccountConfig(account_id="mm-1", provider="xiaomi_mimo", label="MiMo", currency="CNY")
    sess = MagicMock()
    sess.request.return_value = SimpleNamespace(
        status_code=200,
        headers={},
        json=lambda: {"code": 40100, "error": {"code": "invalid_api_key", "message": "bad key"}},
    )
    client = XiaomiMiMoClient(cfg, "sk-bad", session=sess)
    with pytest.raises(AuthenticationError):
        client.fetch_daily_bills(datetime(2026, 12, 1).date(), datetime(2026, 12, 2).date())


def test_mimo_token_plan_accepts_200_with_data_quota_and_rejects_bad_code() -> None:
    ok_sess = MagicMock()
    ok_sess.request.return_value = SimpleNamespace(
        status_code=200,
        headers={},
        json=lambda: {"code": 200, "data": {"quota": {"used": 10, "total": 100}}},
    )
    c_ok = XiaomiMiMoTokenPlanClient(Settings(provider="xiaomi_mimo", region="cn"), None, session=ok_sess)
    c_ok._api_key = lambda: "tp-test"  # type: ignore[method-assign]
    assert c_ok._request_token_plan()["code"] == 200

    bad_sess = MagicMock()
    bad_sess.request.return_value = SimpleNamespace(
        status_code=200,
        headers={},
        json=lambda: {"code": 200, "message": "err without data"},
    )
    c_bad = XiaomiMiMoTokenPlanClient(Settings(provider="xiaomi_mimo", region="cn"), None, session=bad_sess)
    c_bad._api_key = lambda: "tp-test"  # type: ignore[method-assign]
    with pytest.raises(ProviderError):
        c_bad._request_token_plan()


def test_antigravity_macos_lsof_accepts_rc_1_with_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    stdout = "language_ 101 user 12u IPv4 0x1 0t0 TCP 127.0.0.1:42100 (LISTEN)\n"
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=1, stdout=stdout)):
        assert agy_disc._macos_listening_ports_by_pid({101}) == {101: [("127.0.0.1", 42100)]}
    with patch("subprocess.run", return_value=SimpleNamespace(returncode=1, stdout="")):
        assert agy_disc._macos_listening_ports_by_pid({101}) == {}


def test_codex_client_tier2_uses_observed_at_and_rejects_expired_windows(tmp_path: Path) -> None:
    day_dir = tmp_path / "sessions" / "2026" / "12" / "14"
    day_dir.mkdir(parents=True)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    obs = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    expired_ts = int((now - timedelta(minutes=5)).timestamp())
    log_file = day_dir / "rollout-1.jsonl"
    log_file.write_text(
        json.dumps({
            "type": "event_msg",
            "timestamp": obs.isoformat(),
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "plan_type": "pro",
                    "primary": {"used_percent": 80.0, "resets_at": expired_ts},
                },
            },
        }) + "\n",
        encoding="utf-8",
    )
    client = CodexClient(
        Settings(provider="codex", region="local"),
        app_server_fn=lambda: (_ for _ in ()).throw(NetworkError("offline")),
        sessions_root=tmp_path / "sessions",
        clock=lambda: now,
    )
    with pytest.raises(NetworkError):
        client.query()

    # Non-expired window returns snapshot stamped with observed_at == obs
    future_ts = int((now + timedelta(hours=2)).timestamp())
    log_file.write_text(
        json.dumps({
            "type": "event_msg",
            "timestamp": obs.isoformat(),
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "plan_type": "pro",
                    "primary": {"used_percent": 20.0, "resets_at": future_ts},
                },
            },
        }) + "\n",
        encoding="utf-8",
    )
    snap = client.query()
    assert snap.queried_at == obs


def test_metered_log_reader_codex_full_scan_runs_after_interval(tmp_path: Path) -> None:
    codex_root = tmp_path / "sessions"
    old_dir = codex_root / "2020" / "01" / "01"
    old_dir.mkdir(parents=True)
    (old_dir / "a.jsonl").write_text("", encoding="utf-8")
    reader = MeteredLogReader(codex_root=codex_root)
    seen_prefixes: list[tuple[str, ...] | None] = []

    def _spy_walk(root, *, allowed_date_prefixes=None):
        seen_prefixes.append(allowed_date_prefixes)
        return []

    reader._mtime_dir_cache.walk_jsonl = _spy_walk  # type: ignore[method-assign]
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=False, codex_enabled=True, antigravity_enabled=False)
    with patch("token_plan_monitor.metered.log_reader.time.monotonic", side_effect=[100.0, 105.0, 170.0]):
        reader.poll(cfg)
        reader.poll(cfg)
        reader.poll(cfg)
    assert seen_prefixes[0] is None
    assert seen_prefixes[1] is not None
    assert seen_prefixes[2] is None


def test_generic_openai_client_respects_env_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy.example.com:8443")

    captured: list[dict] = []

    class _Sess:
        def request(self, **kwargs):
            captured.append(kwargs)
            return SimpleNamespace(status_code=200, headers={}, json=lambda: {"data": []})

        def close(self):
            pass

    cfg = MeteredAccountConfig(
        account_id="o1", provider="openai_compatible", label="GW", base_url="https://api.example.com/v1"
    )
    with patch("token_plan_monitor.metered.clients.generic_openai.validate_resolved_host", return_value=["93.184.216.34"]):
        c_no = GenericOpenAIMeteredClient(cfg, "sk-1", session=_Sess(), respect_env_proxy=False)
        c_no.test_connection()
        assert "proxies" not in captured[-1]

    with patch("token_plan_monitor.metered.clients.generic_openai.validate_resolved_host", return_value=[]):
        c_yes = GenericOpenAIMeteredClient(cfg, "sk-1", session=_Sess(), respect_env_proxy=True)
        c_yes.test_connection()
        assert captured[-1]["proxies"] == {"https": "http://corp-proxy.example.com:8443"}


def test_agent_log_watcher_preserves_started_at_on_mid_turn_incremental_chunk(tmp_path: Path) -> None:
    claude_root = tmp_path / "projects" / "proj-1"
    claude_root.mkdir(parents=True)
    jsonl = claude_root / "sess-1.jsonl"
    t_start = "2026-12-15T10:00:00Z"
    t_mid = "2026-12-15T10:02:00Z"
    t_new_turn = "2026-12-15T10:05:00Z"

    line1 = json.dumps({"type": "user", "timestamp": t_start, "message": {"role": "user", "content": "hi"}}) + "\n"
    line2 = json.dumps({"type": "assistant", "timestamp": t_start, "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "x"}]}}) + "\n"
    jsonl.write_text(line1 + line2, encoding="utf-8")

    watcher = AgentLogWatcher(claude_root=tmp_path / "projects")
    st1 = jsonl.stat()
    s1 = watcher._read_cached(jsonl, st1, classify_claude_tail)
    assert s1 is not None and s1.started_at == datetime.fromisoformat(t_start.replace("Z", "+00:00"))

    # Append mid-turn tool_use (no user/completion boundary) -> must preserve t_start
    line3 = json.dumps({"type": "assistant", "timestamp": t_mid, "message": {"role": "assistant", "stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Read"}]}}) + "\n"
    with jsonl.open("a", encoding="utf-8") as fh:
        fh.write(line3)
    st2 = jsonl.stat()
    s2 = watcher._read_cached(jsonl, st2, classify_claude_tail)
    assert s2 is not None and s2.kind == "tool"
    assert s2.started_at == datetime.fromisoformat(t_start.replace("Z", "+00:00"))

    # Append a new turn boundary -> updates started_at to t_new_turn
    line4 = json.dumps({"type": "user", "timestamp": t_new_turn, "message": {"role": "user", "content": "next"}}) + "\n"
    with jsonl.open("a", encoding="utf-8") as fh:
        fh.write(line4)
    st3 = jsonl.stat()
    s3 = watcher._read_cached(jsonl, st3, classify_claude_tail)
    assert s3 is not None and s3.started_at == datetime.fromisoformat(t_new_turn.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
# 4. Shared Contracts & Anti-Jank
# ---------------------------------------------------------------------------


def test_export_contract_bisect_and_daily_buckets_csv_json() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    events = tuple(_ev(f"e-{i}", now - timedelta(days=10 - i)) for i in range(11))
    filtered = filter_metered_events(events, range_key="24h", now=now)
    assert [e.event_id for e in filtered] == ["e-9", "e-10"]

    buckets = (
        DailyCostBucket(
            date="2026-12-01", account_id="a1", currency="USD",
            primary_cost=Decimal("1.00"), status="official",
            usage=TokenUsageBreakdown(10, 5, requests=1),
        ),
        DailyCostBucket(
            date="2026-12-14", account_id="=a2", currency="USD",
            primary_cost=Decimal("2.50"), official_cost=Decimal("2.50"), status="=bad",
            usage=TokenUsageBreakdown(20, 10, requests=1),
        ),
    )
    b_filtered = filter_metered_daily_buckets(buckets, 7, now=now)
    assert len(b_filtered) == 1 and b_filtered[0].date == "2026-12-14"

    csv_out = export_metered_daily_buckets_csv(b_filtered, currency_code="USD")
    rows = list(csv.DictReader(csv_out.splitlines()))
    assert rows[0]["account_id"] == "'=a2"
    assert rows[0]["status"] == "'=bad"

    json_out = export_metered_daily_buckets_json(b_filtered, range_days=7, currency_code="USD", exported_at=now)
    parsed = json.loads(json_out)
    assert parsed["range_days"] == 7
    assert parsed["currency"] == "USD"
    assert len(parsed["buckets"]) == 1


def test_metered_monitor_contracts_async_hydrate_prefs_and_decay(tmp_path: Path) -> None:
    kr = _MemoryKeyring()
    storage = Storage(data_dir=tmp_path, keyring_backend=kr)
    now = [datetime(2026, 12, 15, 12, 0, tzinfo=UTC)]
    cfg = MeteredAccountConfig(
        account_id="a1", provider="openai_compatible", label="GW",
        base_url="https://api.example.com/v1", proxy_inject_key=True,
    )
    storage.save_metered_preferences(MeteredPreferences(accounts=(cfg,), proxy=MeteredProxyConfig(enabled=True, port=18765)))
    storage.save_metered_secret("a1", "api_key", "sk-1")
    ev = _ev("ev-1", now[0] - timedelta(seconds=30), account_id="a1", inp=100, out=50)
    storage.append_metered_events_batch([ev])

    ready = threading.Event()
    mon = MeteredMonitor(
        storage,
        on_state=lambda st: ready.set() if st.revision > 0 and st.proxy_token else None,
        client_factory=lambda *_a, **_kw: SimpleNamespace(
            fetch_balance=lambda: None, fetch_daily_bills=lambda *_x: (), close=lambda: None
        ),
        clock=lambda: now[0],
    )
    with patch.object(mon._proxy, "start"):
        mon.start(async_hydrate=True)
        try:
            assert ready.wait(timeout=3.0)
            st = mon.get_state()
            assert st.proxy_token and st.proxy_token.startswith("tpm_local_")
            assert st.live_tokens_per_min == 150

            # update_preferences with removed account filters pending events & rebuilds known maps
            mon._pending_events.append(_ev("ev-pend", now[0], account_id="a1"))
            mon._known_event_ids.add("ev-pend")
            mon.update_preferences(MeteredPreferences(accounts=()), sync=True)
            assert "ev-pend" not in mon._known_event_ids
            assert mon._pending_events == []

            # _decay_live_rate_if_needed uses dataclasses.replace instead of _rebuild_state
            mon._state = MeteredViewState(revision=5, live_tokens_per_min=150)
            mon._events = (ev,)
            now[0] = now[0] + timedelta(seconds=61)
            with patch.object(mon, "_rebuild_state", side_effect=AssertionError("should not rebuild")):
                mon._decay_live_rate_if_needed()
            assert mon.get_state().live_tokens_per_min == 0
        finally:
            mon.stop()


def test_state_builder_rank_upgrade_window_and_prior_bucket_cache() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    old_evs = tuple(_ev(f"old-{i}", now - timedelta(days=30 - i)) for i in range(5))
    mid_ev = _ev("mid-1", now - timedelta(minutes=1), source="local_log", out=10)
    base = (*old_evs, mid_ev)
    upgraded = _ev("mid-1", now - timedelta(minutes=1), source="local_proxy", out=20)
    merged, _ = merge_incremental_events(
        base, [upgraded], retention_cutoff=now - timedelta(days=90), has_rank_upgrade=True
    )
    assert [e.event_id for e in merged if e.event_id == "mid-1"] == ["mid-1"]
    assert next(e for e in merged if e.event_id == "mid-1").source == "local_proxy"

    # Prior bucket cache populates on first rebuild and hits on second tick
    cfg = MeteredAccountConfig(account_id="acct-1", provider="openai_compatible", label="A1", currency="USD")
    prefs = MeteredPreferences(accounts=(cfg,))
    cache: dict = {}
    _, st1, _, _, _ = compute_rebuilt_state(
        now_dt=now, prefs=prefs, events=merged, bills_by_id={}, balances_by_id={},
        errors_by_id={}, last_sync_by_id={}, truncated_by_id={}, armed_alerts={},
        spike_cooldowns={}, proxy_running=False, proxy_port=18765, proxy_error=None,
        revision=1, evaluate_alerts=False, already_deduped=True, prior_bucket_cache=cache,
    )
    assert "acct-1" in cache
    _, st2, _, _, _ = compute_rebuilt_state(
        now_dt=now, prefs=prefs, events=merged, bills_by_id={}, balances_by_id={},
        errors_by_id={}, last_sync_by_id={}, truncated_by_id={}, armed_alerts={},
        spike_cooldowns={}, proxy_running=False, proxy_port=18765, proxy_error=None,
        revision=2, evaluate_alerts=False, already_deduped=True, prior_bucket_cache=cache,
    )
    assert st2.daily_buckets == st1.daily_buckets


def test_mtime_dir_cache_cold_throttling_and_runtime_sharing(tmp_path: Path) -> None:
    cold_dir = tmp_path / "sessions" / "2020" / "01" / "01"
    cold_dir.mkdir(parents=True)
    cold_file = cold_dir / "old.jsonl"
    cold_file.write_text('{"a":1}\n', encoding="utf-8")
    old_ts = 1_577_836_800.0  # 2020-01-01
    for p in (cold_file, cold_dir, cold_dir.parent, cold_dir.parent.parent):
        os.utime(p, (old_ts, old_ts))

    cache = MtimeDirCache(cold_age_seconds=3600.0, cold_sweep_seconds=60.0)
    now_t = old_ts + 10_000.0
    res1 = cache.walk_jsonl(tmp_path / "sessions", now_ts=now_t)
    assert len(res1) == 1
    orig_stat = Path.stat
    stat_calls: list[Path] = []

    def _spy_stat(p: Path, **kw):
        stat_calls.append(p)
        return orig_stat(p, **kw)

    with patch.object(Path, "stat", _spy_stat):
        res2 = cache.walk_jsonl(tmp_path / "sessions", now_ts=now_t + 5.0)
        assert len(res2) == 1
        assert cold_file not in stat_calls
        assert cold_dir not in stat_calls

    storage = Storage(data_dir=tmp_path / "data", keyring_backend=_MemoryKeyring())
    rt = AppRuntime(storage)
    assert rt.metered_monitor._log_reader._mtime_dir_cache is rt.agent_monitor.log_watcher._dir_cache
    with patch.object(rt.monitor, "start"), patch.object(rt.agent_monitor, "start"), patch.object(
        rt.metered_monitor, "start"
    ) as spy_m_start:
        rt.start_all()
        spy_m_start.assert_called_once_with(async_hydrate=True)


# ---------------------------------------------------------------------------
# 5. metered/card_presentation.py & metered/monitor_log_poll.py
# ---------------------------------------------------------------------------


def test_card_presentation_rows_disambiguation_and_budget_ratio() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    a1 = MeteredAccountState(
        config=MeteredAccountConfig(account_id="id1", provider="deepseek", label="Prod", currency="CNY", balance_alert_threshold=Decimal("20"), monthly_budget=Decimal("100")),
        status="ok",
        balance=MeteredBalance(currency="CNY", total_available=Decimal("10"), queried_at=now),
        today_cost=Decimal("5"),
        month_cost=Decimal("25"),
    )
    a2 = MeteredAccountState(
        config=MeteredAccountConfig(account_id="id2", provider="openai_compatible", label="Prod", currency="USD", daily_budget=Decimal("10")),
        status="ok",
        today_cost=Decimal("4"),
        month_cost=Decimal("12"),
        today_usage=TokenUsageBreakdown(100, 50, requests=1),
    )
    a3 = MeteredAccountState(
        config=MeteredAccountConfig(account_id="id3", provider="xiaomi_mimo", label="Disabled", enabled=False),
        status="disabled",
    )
    a4 = MeteredAccountState(
        config=MeteredAccountConfig(account_id="id4", provider="deepseek", label="PointsOnly", currency="CNY"),
        status="stale",
        balance=MeteredBalance(currency="CNY", points=(PointsBalance("积分", Decimal("50"), unit="分"),), queried_at=now),
    )
    vs = MeteredViewState(accounts=(a2, a1, a3, a4))
    assert len(enabled_metered_accounts(vs)) == 3
    assert has_multiple_metered_accounts(vs) is True
    assert enabled_metered_accounts(None) == ()

    rows = metered_card_account_rows(
        vs.accounts,
        format_money=lambda v, c: f"{c} {v}",
        format_points_chip=lambda p: f"{p.label}:{p.remaining}",
        format_tokens=lambda t: str(t),
    )
    # Balance/points accounts sort before cost-only accounts; duplicate "Prod" disambiguated
    assert [r.account_id for r in rows] == ["id1", "id4", "id2"]
    assert rows[0].label == "Prod (id1)" and rows[0].primary_tone == "warning" and rows[0].budget_ratio == pytest.approx(0.25)
    assert rows[1].secondary_text == "缓存"
    assert rows[2].label == "Prod (id2)" and rows[2].budget_ratio == pytest.approx(0.4)


def test_monitor_log_poll_helpers_and_cursor_rollback(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    cfg = MeteredAccountConfig(account_id="a1", provider="deepseek", label="DS", proxy_inject_key=True)
    storage.save_metered_secret("a1", "api_key", "sk-ds")
    prefs = MeteredPreferences(accounts=(cfg,))

    secrets_map, needs_tok = collect_proxy_secrets(storage, prefs)
    assert secrets_map == {"a1": "sk-ds"}
    assert needs_tok is True

    tok1 = get_or_create_proxy_token(storage)
    assert tok1 and tok1.startswith("tpm_local_")
    assert get_or_create_proxy_token(storage) == tok1

    cd: dict[str, int] = {}
    assert compute_poll_delay_seconds(
        err_cat="network", consecutive_errors=cd, account_id="a1",
        refresh_minutes=5, transient_categories=frozenset(("network",)),
    ) == 15.0
    assert compute_poll_delay_seconds(
        err_cat=None, consecutive_errors=cd, account_id="a1",
        refresh_minutes=5, transient_categories=frozenset(("network",)),
    ) == 300.0

    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    ev = _ev("ev-1", now - timedelta(seconds=10), inp=100, out=50)
    live, wait_s = compute_live_rate_and_decay_wait((ev,), now, 60.0)
    assert live == 150 and wait_s is not None and wait_s >= 49.0

    mon_stub = SimpleNamespace(
        _lock=threading.RLock(),
        _pending_accounts=set(),
        _prefs_dirty=False,
        _pending_hydrate=False,
        _dirty_reconcile=False,
        _dirty_deadline=None,
        _prefs=SimpleNamespace(log_reader=SimpleNamespace(enabled=False), accounts=()),
        _next_log_poll=0.0,
        _state=SimpleNamespace(live_tokens_per_min=150),
        _next_decay_at=11.0,
        _events=(ev,),
        clock=lambda: now + timedelta(seconds=55),
        LIVE_RATE_DECAY_SECONDS=60.0,
        _next_poll={},
        _idle_streak=0,
    )
    with patch("token_plan_monitor.metered.polling.time.monotonic", return_value=10.0):
        assert next_wait_timeout(mon_stub) == pytest.approx(1.0)

    # Cursor rollback when storage append fails
    restored: list[str] = []
    fake_reader = SimpleNamespace(
        snapshot_cursors=lambda: {"snap": 1},
        poll=lambda _c, commit=False: [ev],
        commit_cursors=lambda: restored.append("committed"),
        restore_cursors=lambda _s: restored.append("restored"),
    )
    failing_storage = SimpleNamespace(
        append_metered_events_batch=lambda _batch: (_ for _ in ()).throw(OSError("disk full"))
    )
    res = poll_and_persist_local_logs(
        log_reader=fake_reader,
        cfg=MeteredLogReaderConfig(enabled=True),
        storage=failing_storage,
        lock=threading.RLock(),
        known_ranks={},
        known_event_ids=set(),
        pending_events=[],
        on_rank_upgrade=lambda: None,
        on_mutation=lambda _x: None,
    )
    assert res == []
    assert restored == ["restored"]


def test_alerts_bisect_path_preserved() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    events = (
        _ev("e1", now - timedelta(minutes=20), account_id="a1", cost="100.00"),
        _ev("e2", now - timedelta(minutes=2), account_id="a1", cost="15.00"),
    )
    acct = MeteredAccountState(
        config=MeteredAccountConfig(
            account_id="a1", provider="openai_compatible", label="A1",
            currency="USD", spike_10m_threshold=Decimal("10.00"),
        ),
    )
    alerts, _, _ = evaluate_metered_alerts([acct], events, {}, {}, now=now, enabled=True)
    assert len(alerts) == 1 and alerts[0].current_value == Decimal("15.00")


# ---------------------------------------------------------------------------
# 6. R1 Regression Fixes
# ---------------------------------------------------------------------------


def test_r1_mtime_dir_cache_prefix_isolation_and_concurrent_clear(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    d1 = root / "2020" / "01" / "01"
    d2 = root / "2026" / "12" / "15"
    d1.mkdir(parents=True)
    d2.mkdir(parents=True)
    f1 = d1 / "old.jsonl"
    f2 = d2 / "today.jsonl"
    f1.write_text('{"a":1}\n', encoding="utf-8")
    f2.write_text('{"b":2}\n', encoding="utf-8")
    old_ts = 1_577_836_800.0
    for p in (f1, d1, d1.parent, d1.parent.parent, f2, d2, d2.parent, d2.parent.parent):
        os.utime(p, (old_ts, old_ts))

    cache = MtimeDirCache(cold_age_seconds=3600.0, cold_sweep_seconds=60.0)
    now_t = old_ts + 10_000.0
    unfiltered = cache.walk_jsonl(root, allowed_date_prefixes=None, now_ts=now_t)
    assert {p for p, _ in unfiltered} == {f1, f2}

    # Filtered scan must NOT receive f1 from the unfiltered cold subtree cache
    filtered = cache.walk_jsonl(root, allowed_date_prefixes=("2026/12/15",), now_ts=now_t + 5.0)
    assert [p for p, _ in filtered] == [f2]

    # Concurrent walk_jsonl + clear() must remain race-free
    errors: list[Exception] = []

    def _worker(i: int) -> None:
        try:
            for j in range(15):
                if (i + j) % 5 == 0:
                    cache.clear()
                else:
                    cache.walk_jsonl(root, now_ts=now_t + 10.0 + j)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert errors == []


def test_r1_prior_bucket_cache_not_poisoned_on_stale_generation(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(account_id="a1", provider="openai_compatible", label="GW", currency="USD")
    mon = MeteredMonitor(storage, clock=lambda: now)
    mon._prefs = MeteredPreferences(accounts=(cfg,))
    mon._events = (_ev("e1", now - timedelta(days=2), account_id="a1", cost="1.00"),)

    orig_run = mon._run_rebuild

    def _bump_during_rebuild(snap, *, evaluate_alerts):
        res = orig_run(snap, evaluate_alerts=evaluate_alerts)
        with mon._lock:
            mon._mutation_gen += 1
        return res

    with patch.object(mon, "_run_rebuild", side_effect=_bump_during_rebuild):
        mon._rebuild_state(evaluate_alerts=False)
    assert mon._prior_bucket_cache == {}


def test_r1_update_preferences_without_overrides_preserves_saved_overrides_on_hydrate(tmp_path: Path) -> None:
    from token_plan_monitor.metered.pricing import ModelPriceRule

    storage = Storage(data_dir=tmp_path, keyring_backend=_MemoryKeyring())
    rule = ModelPriceRule(
        rule_id="custom.test",
        provider="openai_compatible",
        model_prefix="my-model",
        currency="USD",
        input_per_m=Decimal("1.0"),
        output_per_m=Decimal("2.0"),
    )
    storage.save_pricing_overrides((rule,))
    mon = MeteredMonitor(storage)
    mon.update_preferences(MeteredPreferences(), pricing_overrides=None)
    mon._hydrate_initial_state()
    assert mon._get_pricing_overrides() == (rule,)


def test_r1_reconcile_account_cached_prior_buckets_dst_margin() -> None:
    from zoneinfo import ZoneInfo

    from token_plan_monitor.metered.reconciler import reconcile_account

    ny = ZoneInfo("America/New_York")
    # 2026-11-01 is US fall-back DST (25-hour day)
    now_local = datetime(2026, 11, 1, 23, 0, tzinfo=ny)
    now_utc = now_local.astimezone(UTC)
    cfg = MeteredAccountConfig(account_id="a1", provider="openai_compatible", label="A1", currency="USD")
    prior = (
        DailyCostBucket(
            date="2026-10-31", account_id="a1", currency="USD",
            estimated_cost=Decimal("1.00"), primary_cost=Decimal("1.00"),
            status="estimated", usage=TokenUsageBreakdown(10, 5, requests=1),
        ),
    )
    early_today = _ev("e-early", datetime(2026, 11, 1, 0, 30, tzinfo=ny).astimezone(UTC), account_id="a1", cost="2.00")
    with patch("token_plan_monitor.metered.reconciler._billing_tz_for_provider", return_value=ny):
        st = reconcile_account(
            cfg, balance=None, bills=(), events=(early_today,),
            already_deduped=True, cached_prior_buckets=prior, now=now_utc,
        )
    assert st.today_cost == Decimal("2.00")
    assert st.month_cost == Decimal("2.00")


def test_r1_token_usage_addition_mixed_none_resolution() -> None:
    # None with r <= out resolves to True; mixing with False folds False side
    u_none_inc = TokenUsageBreakdown(input_tokens=10, output_tokens=50, reasoning_tokens=20, requests=1, reasoning_included_in_output=None)
    u_false = TokenUsageBreakdown(input_tokens=10, output_tokens=30, reasoning_tokens=15, requests=1, reasoning_included_in_output=False)
    sum1 = u_none_inc + u_false
    assert sum1.reasoning_included_in_output is True
    assert sum1.total_tokens == u_none_inc.total_tokens + u_false.total_tokens == 115

    # None with r > out resolves to False; mixing with True folds None/False side
    u_none_sep = TokenUsageBreakdown(input_tokens=10, output_tokens=20, reasoning_tokens=60, requests=1, reasoning_included_in_output=None)
    u_true = TokenUsageBreakdown(input_tokens=10, output_tokens=50, reasoning_tokens=10, requests=1, reasoning_included_in_output=True)
    sum2 = u_none_sep + u_true
    assert sum2.reasoning_included_in_output is True
    assert sum2.total_tokens == u_none_sep.total_tokens + u_true.total_tokens == 150

    # Zero identity preserves explicit False
    assert (TokenUsageBreakdown() + u_false).reasoning_included_in_output is False


def test_r1_build_token_stats_today_preserves_midnight_live_rate_and_repr_hides_token() -> None:
    pst = timezone(timedelta(hours=-8))
    midnight_now = datetime(2026, 12, 15, 0, 0, 5, tzinfo=pst)
    prev_ev = _ev("live-mid", datetime(2026, 12, 14, 23, 59, 55, tzinfo=pst), inp=120, out=80)
    state = MeteredViewState(events=(prev_ev,), proxy_token="secret_tok_value")
    assert "secret_tok_value" not in repr(state)

    with patch("token_plan_monitor.metered.token_stats._local_tz", return_value=pst):
        snap = build_token_stats(state, range_key="today", now=midnight_now)
        assert snap.totals.total_tokens == 0
        assert snap.live_tokens_per_min == 200
        assert snap.live_active is True
        assert snap.active_model == "gpt-5"

        snap_filtered = build_token_stats(state, range_key="today", model_filter="other-model", now=midnight_now)
        assert snap_filtered.live_tokens_per_min == 0
        assert snap_filtered.live_active is False
