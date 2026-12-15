"""Regression tests for Wave 1 metered module audit fixes."""
from __future__ import annotations

import email.message
import io
import json
import os
import threading
import time
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import urllib3.exceptions
import urllib3.response

from token_plan_monitor.core.models import (
    AuthenticationError,
    Credentials,
    ProviderError,
    TransientProviderError,
)
from token_plan_monitor.core.settings_rules import FieldValidationError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.chart import build_metered_chart
from token_plan_monitor.metered.clients import create_metered_client
from token_plan_monitor.metered.clients.bailian_metered import BailianMeteredClient
from token_plan_monitor.metered.clients.base import BaseHttpMeteredClient
from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient
from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID, MeteredLogReader, _FileCursor
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.polling import _poll_account_work, _poll_accounts_parallel
from token_plan_monitor.metered.proxy import MeteredLocalProxy
from token_plan_monitor.metered.proxy_handler import _ProxyRequestHandler
from token_plan_monitor.metered.proxy_transport import _PinnedConnectionMixin, pinned_dns_target
from token_plan_monitor.metered.reconcile_cache import ReconcileCache
from token_plan_monitor.metered.reconciler import (
    CN_BILLING_TZ,
    REQUEST_ID_DEDUP_WINDOW_SECONDS,
    build_model_breakdown,
    build_view_state,
    deduplicate_events,
)
from token_plan_monitor.metered.settings_rules import (
    MeteredAccountFormInput,
    MeteredSettingsFormInput,
    save_metered_settings_form,
    validate_metered_account_form,
)
from token_plan_monitor.metered.state_builder import (
    _DEFAULT_RECONCILE_CACHE,
    merge_incremental_events,
    run_incremental_rebuild,
)
from token_plan_monitor.metered.storage import _rollup_metered_events
from token_plan_monitor.metered.token_stats import _local_tz, build_token_stats


def _ev(
    event_id: str,
    ts: datetime,
    *,
    account_id: str = "acct-1",
    provider: str = METERED_PROVIDER_DEEPSEEK,
    model: str = "deepseek-chat",
    in_tok: int = 100,
    out_tok: int = 40,
    reasoning_tok: int = 0,
    reasoning_in_out: bool | None = None,
    cost: Decimal | None = Decimal("0.10"),
    currency: str = "CNY",
    source: str = "local_proxy",
    request_id: str | None = None,
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(
            input_tokens=in_tok,
            output_tokens=out_tok,
            reasoning_tokens=reasoning_tok,
            reasoning_included_in_output=reasoning_in_out,
            requests=1,
        ),
        estimated_cost=cost,
        cache_saved_cost=None,
        currency=currency,
        source=source,
        request_id=request_id,
    )


# ---------------------------------------------------------------------------
# P0-1: ReconcileCache thread safety, isolation, snapshot key, prior-day invalidation
# ---------------------------------------------------------------------------


def test_p0_1_reconcile_cache_isolation_and_snapshot_prior_buckets(tmp_path: Path) -> None:
    cfg = MeteredAccountConfig(account_id="a1", provider=METERED_PROVIDER_DEEPSEEK, label="DS")
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    prior_ev = _ev("p1", now - timedelta(days=1), account_id="a1", cost=Decimal("1.00"))

    cache = ReconcileCache()
    st_clean = cache.reconcile(cfg, balance=None, bills=(), events=(prior_ev,), cached_prior_buckets=(), now=now)
    assert st_clean.month_cost == Decimal("0")  # empty cached_prior_buckets suppresses prior_ev
    st_full = cache.reconcile(cfg, balance=None, bills=(), events=(prior_ev,), cached_prior_buckets=None, now=now)
    assert st_full.month_cost == Decimal("1.00")
    assert cache.misses == 2

    # Concurrent calls on ReconcileCache never raise or corrupt entries
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for j in range(20):
                cache.reconcile(cfg, balance=None, bills=(), events=(prior_ev,), now=now)
                if j % 7 == 0 and idx == 0:
                    cache.clear()
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []

    m1 = MeteredMonitor(Storage(data_dir=tmp_path / "m1"))
    m2 = MeteredMonitor(Storage(data_dir=tmp_path / "m2"))
    assert m1._reconcile_cache is not m2._reconcile_cache
    assert m1._reconcile_cache is not _DEFAULT_RECONCILE_CACHE


def test_p0_1_incremental_rebuild_invalidates_prior_cache_on_cross_account_dedup() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    yesterday = now - timedelta(days=1)
    cfg_proxy = MeteredAccountConfig(account_id="acct-1", provider=METERED_PROVIDER_DEEPSEEK, label="DS")
    prefs = MeteredPreferences(accounts=(cfg_proxy,))

    log_ev = _ev(
        "cl-1", yesterday, account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT, cost=Decimal("0.50"),
        currency="USD", source="local_log", request_id="req-cross-1",
    )
    log_survive = _ev(
        "cl-2", yesterday - timedelta(minutes=10), account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT, cost=Decimal("0.25"),
        currency="USD", source="local_log", request_id="req-survive",
    )
    proxy_ev = _ev(
        "px-1", yesterday + timedelta(seconds=5), account_id="acct-1",
        provider=METERED_PROVIDER_DEEPSEEK, cost=Decimal("0.60"),
        currency="CNY", source="local_proxy", request_id="req-cross-1",
    )
    cached_bucket = DailyCostBucket(
        date=yesterday.astimezone().strftime("%Y-%m-%d"),
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        currency="USD",
        official_cost=None,
        estimated_cost=Decimal("0.75"),
        primary_cost=Decimal("0.75"),
        cache_saved_cost=Decimal("0"),
        status="estimated",
        usage=log_ev.usage + log_survive.usage,
    )
    prior_cache = {
        CLAUDE_LOG_ACCOUNT_ID: ((METERED_PROVIDER_OPENAI_COMPAT, now.astimezone().strftime("%Y-%m-%d")), (cached_bucket,)),
    }
    snap = {
        "prefs": prefs,
        "events": (log_survive, log_ev),
        "pending_events": [proxy_ev],
        "has_rank_upgrade": False,
        "bills_by_id": {},
        "balances_by_id": {},
        "errors_by_id": {},
        "last_sync_by_id": {},
        "truncated_by_id": {},
        "armed_alerts": {},
        "spike_cooldowns": {},
        "proxy_running": False,
        "proxy_port": 18765,
        "proxy_error": None,
        "is_refreshing": False,
        "next_rev": 2,
    }
    deduped, view, *_rest, next_prior = run_incremental_rebuild(
        now_dt=now, snap=snap, evaluate_alerts=False, reconcile_cache=ReconcileCache(), prior_bucket_cache=prior_cache,
    )
    assert [e.event_id for e in deduped] == ["cl-2", "px-1"]
    assert next_prior[CLAUDE_LOG_ACCOUNT_ID][1][0].primary_cost == Decimal("0.25")
    claude_card = next(a for a in view.accounts if a.config.account_id == CLAUDE_LOG_ACCOUNT_ID)
    assert claude_card.month_cost == Decimal("0.25")


# ---------------------------------------------------------------------------
# P0-2: cross-UTC-month rollup collision
# ---------------------------------------------------------------------------


def test_p0_2_rollup_separates_cross_utc_month_same_cn_date() -> None:
    # Both events fall on CN date 2026-12-01, but in Nov vs Dec UTC shards.
    ev_nov_utc = _ev("e-nov", datetime(2026, 11, 30, 16, 30, tzinfo=UTC), cost=Decimal("1.00"))
    ev_dec_utc = _ev("e-dec", datetime(2026, 12, 1, 1, 0, tzinfo=UTC), cost=Decimal("2.00"))
    rolled = _rollup_metered_events([ev_nov_utc, ev_dec_utc])
    assert len(rolled) == 2
    ids = sorted(ev.event_id for ev in rolled)
    assert len(set(ids)) == 2
    assert all(eid.startswith("rollup-2026-12-01-") for eid in ids)
    assert sum((ev.estimated_cost or Decimal("0")) for ev in rolled) == Decimal("3.00")


# ---------------------------------------------------------------------------
# P1-1: _PinnedConnectionMixin._new_conn failover on urllib3.HTTPError
# ---------------------------------------------------------------------------


def test_p1_1_pinned_conn_failover_on_urllib3_http_error() -> None:
    class _BaseConn:
        def __init__(self, host: str) -> None:
            self.host = host
            self._dns_host = host
            self.attempts: list[str] = []

        def _new_conn(self) -> str:
            self.attempts.append(self._dns_host)
            if self._dns_host == "1.1.1.1":
                raise urllib3.exceptions.ConnectTimeoutError(None, self._dns_host, "timed out")
            return f"ok:{self._dns_host}"

    class _TestConn(_PinnedConnectionMixin, _BaseConn):
        pass

    conn = _TestConn("api.example.com")
    with pinned_dns_target("api.example.com", ["1.1.1.1", "8.8.8.8"]):
        res = conn._new_conn()
    assert res == "ok:8.8.8.8"
    assert conn.attempts == ["1.1.1.1", "8.8.8.8"]


# ---------------------------------------------------------------------------
# P1-2, P2-2, P2-3: proxy_handler SSE json error, request smuggling, Content-Encoding
# ---------------------------------------------------------------------------


def test_p1_2_sse_mode_false_for_json_response_to_stream_request() -> None:
    from token_plan_monitor.metered.proxy_handler import ProxyAccountRoute

    body_bytes = (
        b'{"model":"deepseek-chat","usage":{"prompt_tokens":12,"completion_tokens":7}}'
    )

    class _FakeResp:
        status_code = 200
        headers = {"Content-Type": "application/json; charset=utf-8"}
        raw = None

        def iter_content(self, chunk_size: int = 8192):
            yield body_bytes

        def close(self) -> None:
            pass

    class _FakeSession:
        def request(self, **_kw):
            return _FakeResp()

    emitted: list[tuple[str, TokenUsageBreakdown]] = []
    diags: list[str] = []

    class _FakeOwner:
        def _acquire_session(self):
            return _FakeSession(), 1

        def _release_session(self, _sess, _gen, reusable: bool = True) -> None:
            pass

        def _inc_diag(self, key: str) -> None:
            diags.append(key)

        def _emit_event(self, *, route, model: str, usage: TokenUsageBreakdown, **_kw) -> None:
            emitted.append((model, usage))

    h = _ProxyRequestHandler.__new__(_ProxyRequestHandler)
    h.proxy_owner = _FakeOwner()  # type: ignore[assignment]
    h.wfile = io.BytesIO()
    h.close_connection = False
    h.send_response = lambda _c: None  # type: ignore[method-assign]
    h.send_header = lambda _k, _v: None  # type: ignore[method-assign]
    h.end_headers = lambda: None  # type: ignore[method-assign]
    route = ProxyAccountRoute(
        config=MeteredAccountConfig(account_id="ds1", provider=METERED_PROVIDER_DEEPSEEK, label="DS"),
        api_key="sk",
        upstream_url="https://api.deepseek.com/v1",
        anthropic_upstream_url="https://api.deepseek.com/anthropic",
    )
    h._forward_and_relay(
        "POST",
        route,
        "https://api.deepseek.com/v1/chat/completions",
        {"Content-Type": "application/json"},
        b'{"stream": true}',
        "deepseek-chat",
        is_stream=True,
    )
    assert len(emitted) == 1
    assert emitted[0][0] == "deepseek-chat"
    assert emitted[0][1].input_tokens == 12
    assert emitted[0][1].output_tokens == 7
    assert "parse_miss" not in diags


def test_p2_2_read_request_body_rejects_smuggling_headers() -> None:
    def _make_handler(header_pairs: list[tuple[str, str]], body: bytes = b"") -> tuple[_ProxyRequestHandler, list[tuple[int, str]]]:
        h = _ProxyRequestHandler.__new__(_ProxyRequestHandler)
        msg = email.message.Message()
        for k, v in header_pairs:
            msg.add_header(k, v)
        h.headers = msg
        h.rfile = io.BytesIO(body)
        h.close_connection = False
        errors: list[tuple[int, str]] = []
        h._send_json_error = lambda code, text: errors.append((code, text))  # type: ignore[method-assign]
        return h, errors

    h1, e1 = _make_handler([("Content-Length", "5"), ("Content-Length", "10")], b"12345")
    assert h1._read_request_body() is None and e1[0][0] == 400

    h2, e2 = _make_handler([("Transfer-Encoding", "gzip")], b"abc")
    assert h2._read_request_body() is None and e2[0][0] == 501

    h3, e3 = _make_handler([("Transfer-Encoding", "chunked"), ("Content-Length", "5")], b"0\r\n\r\n")
    assert h3._read_request_body() is None and e3[0][0] == 400

    h4, e4 = _make_handler([("Content-Length", "5"), ("Content-Length", "5")], b"hello")
    assert h4._read_request_body() == b"hello" and e4 == []


def test_p2_3_should_strip_content_encoding_checks_supported_before_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(urllib3.response.HTTPResponse, "CONTENT_DECODERS", ("gzip", "deflate"))
    fake_raw = SimpleNamespace(_decoder=object())
    resp_compound = SimpleNamespace(headers={"Content-Encoding": "gzip, br"}, raw=fake_raw)
    resp_gzip = SimpleNamespace(headers={"Content-Encoding": "gzip"}, raw=fake_raw)
    assert _ProxyRequestHandler._should_strip_content_encoding(resp_compound) is False
    assert _ProxyRequestHandler._should_strip_content_encoding(resp_gzip) is True


# ---------------------------------------------------------------------------
# P1-3 & P2-1: proxy batch delivery, spool safety, replay, bound_port check
# ---------------------------------------------------------------------------


def test_p1_3_proxy_spool_preserved_on_failure_and_replayed_on_recovery(tmp_path: Path) -> None:
    should_fail = [True]
    delivered: list[str] = []

    def on_batch(batch: list[MeteredLedgerEvent]) -> None:
        if should_fail[0]:
            raise RuntimeError("disk full")
        delivered.extend(e.event_id for e in batch)

    proxy = MeteredLocalProxy(on_events_batch=on_batch, spool_dir=tmp_path / "spool")
    assert proxy._deliver_events_batch([_ev("ev-fail", datetime.now(UTC))]) is False

    cfg = MeteredAccountConfig(account_id="acct-1", provider=METERED_PROVIDER_DEEPSEEK, label="DS")
    route = SimpleNamespace(config=cfg)
    # Writer inactive -> _emit_event calls _deliver_events_batch([event]) and spools on failure
    proxy._emit_event(route=route, model="deepseek-chat", usage=TokenUsageBreakdown(10, 5, requests=1), status_code=200, latency_ms=5)
    spool_file = tmp_path / "spool" / "events.log"
    assert spool_file.exists()

    # Replay while failing -> spool file must NOT be unlinked
    proxy._replay_spooled_events()
    assert spool_file.exists()
    assert delivered == []

    # Recovery -> replay delivers synchronously and unlinks spool file
    should_fail[0] = False
    proxy._replay_spooled_events()
    assert not spool_file.exists()
    assert len(delivered) == 1

    # MeteredMonitor._handle_live_events_batch raises on storage error without mutating memory
    mon = MeteredMonitor(Storage(data_dir=tmp_path / "mon"))
    with patch.object(mon.storage, "append_metered_events_batch", side_effect=OSError("boom")):
        with pytest.raises(OSError):
            mon._handle_live_events_batch([_ev("ev-err", datetime.now(UTC))])
    assert mon._pending_events == []


def test_p2_1_proxy_start_checks_bound_port() -> None:
    proxy = MeteredLocalProxy()
    port = proxy.start(MeteredProxyConfig(enabled=True), port=0)
    try:
        assert port > 0
        assert proxy._bound_port == port
        assert proxy.start(MeteredProxyConfig(enabled=True, port=port)) == port
    finally:
        proxy.stop()


# ---------------------------------------------------------------------------
# P1-4: 600s request_id dedup window + merge_incremental_events window widening
# ---------------------------------------------------------------------------


def test_p1_4_request_id_dedup_600s_and_incremental_merge() -> None:
    assert REQUEST_ID_DEDUP_WINDOW_SECONDS == 600.0
    t0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
    proxy_ev = _ev("px-400", t0, source="local_proxy", request_id="rid-400")
    log_within = _ev("cl-400", t0 + timedelta(seconds=400), source="local_log", request_id="rid-400")
    log_outside = _ev("cl-605", t0 + timedelta(seconds=605), source="local_log", request_id="rid-400")

    assert [e.event_id for e in deduplicate_events([proxy_ev, log_within])] == ["px-400"]
    assert [e.event_id for e in deduplicate_events([proxy_ev, log_outside])] == ["px-400", "cl-605"]

    merged, _ = merge_incremental_events((proxy_ev,), [log_within], retention_cutoff=t0 - timedelta(days=1))
    assert [e.event_id for e in merged] == ["px-400"]


# ---------------------------------------------------------------------------
# P1-5, P1-6, P1-7, P1-8: build_view_state & build_model_breakdown & token_stats
# ---------------------------------------------------------------------------


def test_p1_5_6_7_view_state_log_active_disabled_bills_and_month_cutoff() -> None:
    # P1-7: Host east of UTC+8 (UTC+9) at 2026-12-01 00:30+09:00 == 2026-11-30 23:30+08:00
    jst = timezone(timedelta(hours=9))
    now_jst = datetime(2026, 12, 1, 0, 30, tzinfo=jst)
    cn_early_ev = _ev("cn-nov1", datetime(2026, 11, 5, 10, 0, tzinfo=UTC), account_id="cn-1", cost=Decimal("3.00"))
    cfg_cn = MeteredAccountConfig(account_id="cn-1", provider=METERED_PROVIDER_DEEPSEEK, label="CN", enabled=True)
    cfg_dis = MeteredAccountConfig(account_id="dis-1", provider=METERED_PROVIDER_DEEPSEEK, label="Dis", enabled=False)
    log_ev = _ev(
        "log-1", now_jst - timedelta(seconds=10), account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT, model="claude-sonnet-4",
        cost=Decimal("0.40"), currency="USD", source="local_log",
    )
    dis_bill = OfficialDailyBill(
        date="2026-11-30", account_id="dis-1", model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 40, requests=1), actual_cost=Decimal("9.99"), currency="CNY",
    )

    # log_reader_active=False excludes local_log events from view.events & live_tokens_per_min
    v_off = build_view_state(
        [MeteredAccountState(config=cfg_cn), MeteredAccountState(config=cfg_dis)],
        events=(cn_early_ev, log_ev),
        bills=(dis_bill,),
        log_reader_active=False,
        now=now_jst,
    )
    assert [e.event_id for e in v_off.events] == ["cn-nov1"]
    assert v_off.live_tokens_per_min == 0
    assert any(m.model == "deepseek-chat" and m.cost == Decimal("3.00") for m in v_off.model_summaries)

    # P1-6: log_reader_active=True keeps log_ev even though disabled account has matching bill
    v_on = build_view_state(
        [MeteredAccountState(config=cfg_cn), MeteredAccountState(config=cfg_dis)],
        events=(cn_early_ev, log_ev),
        bills=(dis_bill,),
        log_reader_active=True,
        now=now_jst,
    )
    assert {e.event_id for e in v_on.events} == {"cn-nov1", "log-1"}
    assert v_on.live_tokens_per_min == 140


def test_p1_8_all_bill_and_case_normalization_dedup() -> None:
    now = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    today_cn = now.astimezone(CN_BILLING_TZ).strftime("%Y-%m-%d")
    cfg = MeteredAccountConfig(account_id="v1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc")

    all_bill = OfficialDailyBill(
        date=today_cn, account_id="v1", model="ALL",
        usage=TokenUsageBreakdown(input_tokens=500, output_tokens=100, requests=1),
        actual_cost=Decimal("2.00"), currency="CNY",
    )
    ev = _ev(
        "px-v1", now, account_id="v1", provider=METERED_PROVIDER_VOLCENGINE,
        model="Doubao-Pro", in_tok=500, out_tok=100, cost=Decimal("2.00"), source="local_proxy",
    )
    rows = build_model_breakdown([ev], [all_bill], month_prefix="2026-12")
    assert len(rows) == 1
    assert rows[0].usage.total_tokens == 600

    # token_stats suppresses "all" bill when proxy event exists on same (date, account_id)
    acct_state = MeteredAccountState(config=cfg)
    view = build_view_state([acct_state], events=(ev,), bills=(all_bill,), now=now)
    with patch("token_plan_monitor.metered.token_stats._local_tz", return_value=CN_BILLING_TZ):
        snap = build_token_stats(view, range_key="today", now=now)
    assert snap.totals.total_tokens == 600


# ---------------------------------------------------------------------------
# P1-9: timed-out poll thread wakes monitor & bumps mutation_gen
# ---------------------------------------------------------------------------


def test_p1_9_timed_out_poll_thread_clears_refreshing_and_wakes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mon = MeteredMonitor(Storage(data_dir=tmp_path / "mon"))
    cfg1 = MeteredAccountConfig(account_id="a1", provider=METERED_PROVIDER_DEEPSEEK, label="A1")
    cfg2 = MeteredAccountConfig(account_id="a2", provider=METERED_PROVIDER_DEEPSEEK, label="A2")

    release = threading.Event()
    entered = threading.Event()

    def slow_poll(**kwargs):
        acct = kwargs["acct"]
        if acct.account_id == "a1":
            entered.set()
            release.wait(timeout=2.0)
        return None, None, False, None, None

    monkeypatch.setattr("token_plan_monitor.metered.polling.PARALLEL_JOIN_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr("token_plan_monitor.metered.polling.poll_account_client", slow_poll)
    monkeypatch.setattr(mon, "_resolve_secrets", lambda _acct: ("sk-test", None))

    _poll_accounts_parallel(mon, [cfg1, cfg2])
    assert entered.wait(timeout=1.0)
    gen_before = mon._mutation_gen
    mon._wake.clear()
    with mon._lock:
        mon._dirty_reconcile = False

    release.set()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        with mon._lock:
            if "a1" not in mon._refreshing_accounts and mon._dirty_reconcile:
                break
        time.sleep(0.01)

    with mon._lock:
        assert "a1" not in mon._refreshing_accounts
        assert mon._dirty_reconcile is True
        assert mon._mutation_gen > gen_before
    assert mon._wake.is_set()

    # Direct _poll_account_work with timed_out unset works normally
    t_ev = threading.Event()
    _poll_account_work(mon, cfg2, timed_out=t_ev)
    assert "a2" not in mon._refreshing_accounts


# ---------------------------------------------------------------------------
# P1-10 & P2-6: log_reader inode tracking, empty-read mtime sync, antigravity monotonic/prune
# ---------------------------------------------------------------------------


def test_p1_10_and_p2_6_log_reader_inode_reset_empty_mtime_and_agy_prune(tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    log_path = claude_dir / "sess.jsonl"
    line1 = json.dumps({
        "type": "assistant",
        "timestamp": "2026-12-15T10:00:00Z",
        "message": {"model": "claude-sonnet-4", "usage": {"input_tokens": 10, "output_tokens": 5}},
    }) + "\n"
    log_path.write_text(line1, encoding="utf-8")

    reader = MeteredLogReader(claude_root=claude_dir, codex_root=tmp_path / "codex", antigravity_root=tmp_path / "agy")
    cfg = MeteredLogReaderConfig(enabled=True, claude_enabled=True, codex_enabled=False, antigravity_enabled=False)
    evs1 = reader.poll(cfg)
    assert len(evs1) == 1
    st1 = log_path.stat()
    cur1 = reader._cursors.get(log_path)
    assert cur1 is not None and cur1.inode == st1.st_ino

    # Touch mtime without adding bytes -> cursor mtime_ns updates so next poll skips reopen
    new_ns = st1.st_mtime_ns + 1_000_000
    os.utime(log_path, ns=(st1.st_atime_ns, new_ns))
    assert reader.poll(cfg) == []
    cur2 = reader._cursors.get(log_path)
    assert cur2 is not None and cur2.mtime_ns == log_path.stat().st_mtime_ns

    # Simulate inode replacement (same size or larger) -> cursor resets offset to 0
    reader._set_cursor(
        log_path,
        _FileCursor(mtime_ns=1, offset=len(line1), last_model="old", last_total_tokens=99, inode=st1.st_ino + 99999),
    )
    evs2 = reader.poll(cfg)
    assert len(evs2) == 1

    # P2-6: Antigravity _cold_agy_stats uses monotonic TTL and prunes deleted paths
    agy_dir = tmp_path / "agy"
    agy_dir.mkdir()
    stale_path = agy_dir / "deleted" / ".system_generated" / "logs" / "transcript.jsonl"
    reader._cold_agy_stats[stale_path] = (os.stat(agy_dir), time.monotonic())
    reader._dir_cache.clear()
    reader._scan_antigravity_root(agy_dir, overrides=())
    assert stale_path not in reader._cold_agy_stats


# ---------------------------------------------------------------------------
# P1-11, P1-12, P2-4, P2-5: clients fixes
# ---------------------------------------------------------------------------


def test_p1_11_mimo_error_envelope_and_empty_cursor_break() -> None:
    cfg = MeteredAccountConfig(account_id="m1", provider=METERED_PROVIDER_XIAOMI_MIMO, label="MiMo")
    mimo = XiaomiMiMoClient(cfg, "sk-test")

    with pytest.raises(ProviderError):
        mimo._check_error_envelope(
            {"code": 50001, "message": "bad", "data": {"items": []}},
            context="日账单",
            payload_keys=("items",),
        )
    with pytest.raises(AuthenticationError):
        mimo._check_error_envelope(
            {"code": 40100, "error": {"code": "invalid_api_key", "message": "bad"}, "data": {"items": []}},
            context="日账单",
            payload_keys=("items",),
        )

    calls = 0

    def fake_req(_m, _u, **_kw):
        nonlocal calls
        calls += 1
        return {
            "data": {
                "items": [{"date": "2026-12-01", "model": "mimo-v2-pro", "actual_amount": "1.00"}],
                "has_more": True,
            }
        }

    mimo._request_json = fake_req  # type: ignore[method-assign]
    rows = mimo.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert len(rows) == 1
    assert calls == 2  # page 1 adds row, page 2 has new_on_page=0 and no next_cursor -> breaks


def test_p1_12_and_p2_4_and_p2_5_clients_proxy_retry_after_and_bailian_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_ds = MeteredAccountConfig(account_id="ds1", provider=METERED_PROVIDER_DEEPSEEK, label="DS")
    creds = Credentials("ak", "sk")
    c_ds = create_metered_client(cfg_ds, api_key="sk-ds", respect_env_proxy=False)
    assert c_ds.session.trust_env is False

    cfg_volc = MeteredAccountConfig(account_id="v1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc")
    c_volc = create_metered_client(cfg_volc, credentials=creds, respect_env_proxy=False)
    assert c_volc.session.trust_env is False

    # P2-4: Retry-After propagation in BaseHttpMeteredClient._request_json
    sess = MagicMock()
    sess.request.return_value = SimpleNamespace(
        status_code=429,
        headers={"Retry-After": "12"},
        json=lambda: {"error": {"code": "rate_limit", "message": "slow down"}},
    )
    base_client = BaseHttpMeteredClient(cfg_ds, session=sess)
    with pytest.raises(TransientProviderError) as exc_info:
        base_client._request_json("GET", "https://api.deepseek.com/user/balance")
    assert exc_info.value.retry_after == 12.0

    # P2-5: Bailian repeated NextToken stops pagination and marks truncated
    cfg_b = MeteredAccountConfig(account_id="b1", provider=METERED_PROVIDER_BAILIAN, label="Bailian")
    bailian = BailianMeteredClient(cfg_b, creds)
    monkeypatch.setattr(
        bailian,
        "_call_bss",
        lambda _action, _params: {"Data": {"Items": [], "NextToken": "tok-stuck"}},
    )
    assert bailian.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1)) == ()
    assert bailian.last_bills_truncated is True


# ---------------------------------------------------------------------------
# P1-13 & P2-8 & P2-9: chart reasoning/CN anchor & token_stats DST
# ---------------------------------------------------------------------------


def test_p1_13_and_p2_8_and_p2_9_chart_and_token_stats() -> None:
    # P1-13: reasoning_included_in_output=False keeps pure_output separate from reasoning
    now = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)  # 2026-12-16 04:00+08:00 (CN tomorrow vs UTC today)
    bucket = DailyCostBucket(
        date="2026-12-16",
        account_id="ds1",
        currency="CNY",
        official_cost=None,
        estimated_cost=Decimal("1.00"),
        primary_cost=Decimal("1.00"),
        cache_saved_cost=Decimal("0"),
        status="estimated",
        usage=TokenUsageBreakdown(
            input_tokens=100,
            output_tokens=200,
            reasoning_tokens=50,
            reasoning_included_in_output=False,
            requests=1,
        ),
    )
    chart = build_metered_chart((bucket,), (), "7d", "tokens", 300.0, now=now)
    assert chart.token_bars
    last_bar = chart.token_bars[-1]
    # P2-8: west-of-UTC+8 host sees CN "2026-12-16" bucket as the final slot
    assert last_bar.label == "12-16"
    assert last_bar.total_tokens == 350
    assert any("输出 200" in line and "推理 50" in line for line in last_bar.tooltip_lines)

    # P2-9: _local_tz() defaults to None so per-timestamp astimezone(None) applies historical DST
    assert _local_tz() is None


# ---------------------------------------------------------------------------
# P2-7 & P2-10: _hydrate_initial_state invalidation & settings_rules validation/rollback
# ---------------------------------------------------------------------------


def test_p2_7_hydrate_excludes_invalidated_accounts(tmp_path: Path) -> None:
    storage = Storage(data_dir=tmp_path / "mon")
    now = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    ev_keep = _ev("ev-keep", now, account_id="keep-1")
    ev_del = _ev("ev-del", now, account_id="del-1")
    mon = MeteredMonitor(storage, clock=lambda: now)
    mon._hydrated_invalidated.add("del-1")

    with patch(
        "token_plan_monitor.metered.monitor.load_initial_metered_cache",
        return_value=(MeteredPreferences(), (), (ev_keep, ev_del)),
    ):
        mon._hydrate_initial_state()
    assert [e.event_id for e in mon._events] == ["ev-keep"]


def test_p2_10_settings_rules_negative_budget_region_and_rollback() -> None:
    acct_form = MeteredAccountFormInput(
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        account_id="oa1",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        currency="USD",
        daily_budget="-5",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=True,
        api_key="sk-test",
        ak="",
        sk="",
    )
    with pytest.raises(FieldValidationError) as exc_info:
        validate_metered_account_form(
            acct_form, existing_accounts=(), creating_new=True, selected_id=None, load_secret=lambda _a, _k: None
        )
    assert exc_info.value.field == "m_daily_budget"

    ok_form = MeteredAccountFormInput(
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        account_id="oa1",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        currency="USD",
        daily_budget="10",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=True,
        api_key="sk-test",
        ak="",
        sk="",
    )
    acct, _, _ = validate_metered_account_form(
        ok_form, existing_accounts=(), creating_new=True, selected_id=None, load_secret=lambda _a, _k: None
    )
    assert acct.region == "global"  # spec.default_region instead of "cn-beijing"

    # Rollback on keyring failure for creating_new=True (secret_access_key fail) & creating_new=False
    orig_prefs = MeteredPreferences(
        accounts=(MeteredAccountConfig(account_id="existing-1", provider=METERED_PROVIDER_DEEPSEEK, label="Existing"),)
    )
    saved_prefs_history: list[MeteredPreferences] = []
    deleted_secrets: list[str] = []

    class _FakeStorage:
        def load_metered_preferences(self):
            return orig_prefs

        def save_metered_preferences(self, p):
            saved_prefs_history.append(p)

        def load_metered_secret(self, _a, _k):
            return None

        def save_metered_secret(self, _a, key, _val):
            if key in ("secret_access_key", "api_key"):
                raise OSError("keyring locked")

        def delete_metered_secrets(self, account_id):
            deleted_secrets.append(account_id)

    volc_form = MeteredAccountFormInput(
        provider=METERED_PROVIDER_VOLCENGINE,
        account_id="v-new",
        label="Volc",
        base_url="",
        currency="CNY",
        daily_budget="",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=False,
        api_key="",
        ak="ak123",
        sk="sk123",
    )
    settings_new = MeteredSettingsFormInput(
        proxy_enabled=True, proxy_port="18765", inject_stream_usage=True,
        log_enabled=True, log_claude=True, log_codex=True, log_antigravity=True,
        fx_enabled=False, fx_usd="7.25", alert_enabled=True,
        account_form=volc_form, creating_new=True, selected_id=None,
        has_entered_secret=True, reuse_checked=False,
    )
    with pytest.raises(OSError):
        save_metered_settings_form(settings_new, storage=_FakeStorage())
    assert saved_prefs_history[-1] == orig_prefs
    assert deleted_secrets == ["v-new"]

    # creating_new=False also rolls back saved preferences on keyring failure
    saved_prefs_history.clear()
    edit_form = MeteredAccountFormInput(
        provider=METERED_PROVIDER_DEEPSEEK,
        account_id="existing-1",
        label="Existing Renamed",
        base_url="",
        currency="CNY",
        daily_budget="",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=True,
        api_key="sk-new",
        ak="",
        sk="",
    )
    settings_edit = MeteredSettingsFormInput(
        proxy_enabled=True, proxy_port="18765", inject_stream_usage=True,
        log_enabled=True, log_claude=True, log_codex=True, log_antigravity=True,
        fx_enabled=False, fx_usd="7.25", alert_enabled=True,
        account_form=edit_form, creating_new=False, selected_id="existing-1",
        has_entered_secret=True, reuse_checked=False,
    )
    with pytest.raises(OSError):
        save_metered_settings_form(settings_edit, storage=_FakeStorage())
    assert saved_prefs_history[-1] == orig_prefs
