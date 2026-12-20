from __future__ import annotations

import json
import socket
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from token_plan_monitor.metered.clients.generic_openai import GenericOpenAIMeteredClient
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.providers import resolve_account_upstream_url
from token_plan_monitor.metered.proxy import MeteredLocalProxy
from token_plan_monitor.metered.proxy_transport import (
    PinnedDNSHTTPAdapter,
    _PinnedHTTPConnectionPool,
    _PinnedHTTPSConnectionPool,
    _PinnedPoolManager,
    _ThreadedHTTPServer,
)
from token_plan_monitor.metered.reconciler import (
    build_view_state,
    deduplicate_events,
    reconcile_account,
)
from token_plan_monitor.metered.settings_rules import (
    MeteredAccountFormInput,
    validate_metered_account_form,
)


def _dispatch_via_socketpair(proxy: MeteredLocalProxy, raw_http: bytes) -> str:
    s_client, s_server = socket.socketpair()
    handler_cls = proxy._make_handler_class()
    exc_holder: list[BaseException] = []

    def serve() -> None:
        try:
            handler_cls(s_server, ("127.0.0.1", 0), None)
        except BaseException as exc:
            exc_holder.append(exc)
        finally:
            s_server.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    s_client.sendall(raw_http)
    chunks: list[bytes] = []
    while True:
        data = s_client.recv(4096)
        if not data:
            break
        chunks.append(data)
    s_client.close()
    t.join(timeout=2.0)
    assert not exc_holder
    return b"".join(chunks).decode("utf-8", errors="replace")


def test_sse_reads_via_raw_read1_and_falls_back_when_compressed():
    class _RawStream:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = list(chunks)
            self.read1_sizes: list[int] = []

        def read1(self, n: int) -> bytes:
            self.read1_sizes.append(n)
            return self._chunks.pop(0) if self._chunks else b""

    class _Read1Response:
        def __init__(self, chunks: list[bytes], headers: dict[str, str]) -> None:
            self.status_code = 200
            self.headers = headers
            self.raw = _RawStream(chunks)
            self.iter_content_calls: list[int | None] = []

        def iter_content(self, chunk_size: int | None = 8192):
            self.iter_content_calls.append(chunk_size)
            yield b'data: {"model":"gpt-4o","usage":{"prompt_tokens":10,"completion_tokens":5}}\n\n'

        def close(self) -> None:
            pass

    raw_resp = _Read1Response(
        [
            b'data: {"model":"gpt-4o","usage":{"prompt_tokens":10,"completion_tokens":5}}\n\n',
            b"data: [DONE]\n\n",
        ],
        {"Content-Type": "text/event-stream"},
    )
    events: list[MeteredLedgerEvent] = []

    class _Session1:
        def request(self, **_kwargs):
            return raw_resp

        def close(self) -> None:
            pass

    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=_Session1,
    )
    cfg = MeteredAccountConfig(
        account_id="oa",
        provider="openai_compatible",
        label="OA",
        base_url="https://api.example.com/v1",
        allow_unauthenticated_passthrough=True,
    )
    proxy.update_routes((cfg,), {})
    body = json.dumps({"model": "gpt-4o", "stream": True, "messages": []}).encode("utf-8")
    req = (
        f"POST /p/oa/v1/chat/completions HTTP/1.1\r\n"
        f"Host: 127.0.0.1:18765\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode() + body
    resp_text = _dispatch_via_socketpair(proxy, req)
    assert "HTTP/1.1 200" in resp_text
    assert raw_resp.raw.read1_sizes == [4096, 4096, 4096]
    assert raw_resp.iter_content_calls == []
    assert len(events) == 1

    # Compressed SSE response falls back to bounded iter_content(chunk_size=1024), never None
    gzip_resp = _Read1Response([], {"Content-Type": "text/event-stream", "Content-Encoding": "gzip"})

    class _Session2:
        def request(self, **_kwargs):
            return gzip_resp

        def close(self) -> None:
            pass

    proxy2 = MeteredLocalProxy(
        on_event=lambda _ev: None,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=_Session2,
    )
    proxy2.update_routes((cfg,), {})
    _dispatch_via_socketpair(proxy2, req)
    assert gzip_resp.raw.read1_sizes == []
    assert gzip_resp.iter_content_calls == [1024]


def test_unstripped_content_encoding_and_diag_counters(caplog):
    class _BrResponse:
        def __init__(self, payload: bytes, headers: dict[str, str], status_code: int = 200) -> None:
            self.status_code = status_code
            self.headers = headers
            self._payload = payload

        def iter_content(self, chunk_size: int | None = 8192):
            yield self._payload

        def close(self) -> None:
            pass

    recorded: list[dict] = []

    class _Session:
        def __init__(self, resp) -> None:
            self._resp = resp

        def request(self, **kwargs):
            recorded.append(kwargs)
            return self._resp

        def close(self) -> None:
            pass

    # Invalid br bytes that would fail UTF-8 decode if parsed
    br_bytes = b"\x8b\x04\x80\xff\xfe\xfd"
    events: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=lambda: _Session(
            _BrResponse(br_bytes, {"Content-Type": "application/json", "Content-Encoding": "br"})
        ),
    )
    cfg = MeteredAccountConfig(
        account_id="oa",
        provider="openai_compatible",
        label="OA",
        base_url="https://api.example.com/v1",
        proxy_inject_key=True,
    )
    proxy.set_proxy_token("secret-tok")
    proxy.update_routes((cfg,), {"oa": "sk-up"})

    # 1. Local 401 increments auth_401
    bad_req = b"POST /p/oa/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nContent-Length: 2\r\n\r\n{}"
    assert "401" in _dispatch_via_socketpair(proxy, bad_req)
    assert proxy.diagnostics["auth_401"] == 1

    # 2. Unstripped br skips UTF-8 parse, logs warning, increments unstripped_encoding
    good_req = (
        b"POST /p/oa/v1/chat/completions HTTP/1.1\r\n"
        b"Host: 127.0.0.1:18765\r\n"
        b"X-TPM-Proxy-Token: secret-tok\r\n"
        b"anthropic-beta: beta-one\r\n"
        b"anthropic-beta: beta-two\r\n"
        b"Content-Length: 2\r\n\r\n{}"
    )
    with caplog.at_level("WARNING"):
        resp_text = _dispatch_via_socketpair(proxy, good_req)
    assert "HTTP/1.1 200" in resp_text
    assert "Content-Encoding: br" in resp_text
    assert events == []
    assert proxy.diagnostics["unstripped_encoding"] == 1
    assert proxy.diagnostics["parse_miss"] == 0
    # Duplicate request headers preserved
    assert recorded[0]["headers"]["anthropic-beta"] == "beta-one, beta-two"

    # 3. 200 JSON without usage increments parse_miss
    proxy_miss = MeteredLocalProxy(
        on_event=lambda _ev: None,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=lambda: _Session(
            _BrResponse(b'{"id":"1","choices":[]}', {"Content-Type": "application/json"})
        ),
    )
    proxy_miss.set_proxy_token("secret-tok")
    proxy_miss.update_routes((cfg,), {"oa": "sk-up"})
    assert "HTTP/1.1 200" in _dispatch_via_socketpair(proxy_miss, good_req)
    assert proxy_miss.diagnostics["parse_miss"] == 1


def test_proxy_async_event_writer_decouples_http_worker_and_flushes_on_stop():
    delivered: list[MeteredLedgerEvent] = []
    handler_gate = threading.Event()

    def slow_on_event(ev: MeteredLedgerEvent) -> None:
        handler_gate.wait(timeout=1.0)
        delivered.append(ev)

    class _OkResponse:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size: int | None = 8192):
            yield b'{"model":"gpt-4o","usage":{"prompt_tokens":10,"completion_tokens":5}}'

        def close(self) -> None:
            pass

    class _OkSession:
        def request(self, **_kwargs):
            return _OkResponse()

        def close(self) -> None:
            pass

    proxy = MeteredLocalProxy(
        on_event=slow_on_event,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=_OkSession,
    )
    cfg = MeteredAccountConfig(
        account_id="oa",
        provider="openai_compatible",
        label="OA",
        base_url="https://api.example.com/v1",
        allow_unauthenticated_passthrough=True,
    )
    proxy.update_routes((cfg,), {})
    port = proxy.start(port=0)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
            sock.sendall(
                b"POST /p/oa/v1/chat/completions HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 2\r\n\r\n{}"
            )
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        assert b"HTTP/1.1 200" in b"".join(chunks)
        # HTTP worker returned immediately without waiting on slow_on_event
        assert delivered == []
        handler_gate.set()
    finally:
        proxy.stop()
    assert len(delivered) == 1


def test_transport_nonblocking_503_and_http_https_pinning():
    pm = _PinnedPoolManager()
    assert pm.pool_classes_by_scheme["http"] is _PinnedHTTPConnectionPool
    assert pm.pool_classes_by_scheme["https"] is _PinnedHTTPSConnectionPool

    fake_sock = MagicMock()
    srv = _ThreadedHTTPServer(("127.0.0.1", 0), MagicMock())
    try:
        srv._send_overloaded_503(fake_sock)
        fake_sock.settimeout.assert_called_once_with(0.05)
        assert b"503 Service Unavailable" in fake_sock.sendall.call_args[0][0]
    finally:
        srv.server_close()


def test_generic_openai_client_uses_pinned_dns_and_anthropic_headers(monkeypatch):
    cfg_oa = MeteredAccountConfig(
        account_id="oa",
        provider="openai_compatible",
        label="OA",
        base_url="https://api.example.com/v1",
    )
    client_oa = GenericOpenAIMeteredClient(cfg_oa, api_key="sk-oa")
    try:
        assert client_oa.session.trust_env is False
        assert isinstance(client_oa.session.get_adapter("https://api.example.com"), PinnedDNSHTTPAdapter)
        assert isinstance(client_oa.session.get_adapter("http://api.example.com"), PinnedDNSHTTPAdapter)
    finally:
        client_oa.close()

    recorded: list[dict] = []

    class _FakeResp:
        status_code = 200
        text = '{"data":[]}'

        def json(self):
            return {"data": []}

    class _FakeSess:
        def request(self, **kwargs):
            recorded.append(kwargs)
            return _FakeResp()

        def close(self) -> None:
            pass

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    cfg_ant = MeteredAccountConfig(
        account_id="ant",
        provider="openai_compatible",
        label="Anthropic",
        base_url="https://api.anthropic.com",
    )
    client_ant = GenericOpenAIMeteredClient(cfg_ant, api_key="sk-ant-123", session=_FakeSess())
    msg = client_ant.test_connection()
    assert "Anthropic" in msg
    assert recorded[0]["url"] == "https://api.anthropic.com/v1/models"
    assert recorded[0]["headers"]["x-api-key"] == "sk-ant-123"
    assert recorded[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in recorded[0]["headers"]

    # OpenAI root / trailing /models / Bailian /apps/anthropic all map without double /models
    for raw_url, expected_url in (
        ("https://api.openai.com", "https://api.openai.com/v1/models"),
        ("https://api.openai.com/v1/models", "https://api.openai.com/v1/models"),
        ("https://dashscope.aliyuncs.com/apps/anthropic", "https://dashscope.aliyuncs.com/compatible-mode/v1/models"),
    ):
        recorded.clear()
        cfg_other = MeteredAccountConfig(
            account_id="o", provider="openai_compatible", label="Compat", base_url=raw_url
        )
        GenericOpenAIMeteredClient(cfg_other, api_key="sk-o-1", session=_FakeSess()).test_connection()
        assert recorded[0]["url"] == expected_url
        assert recorded[0]["headers"]["Authorization"] == "Bearer sk-o-1"


def test_reconciler_model_level_log_suppression_preserves_other_models():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    today_str = now.astimezone().strftime("%Y-%m-%d")

    cfg_volc = MeteredAccountConfig(account_id="volc", provider="volcengine_metered", label="Volc", currency="CNY")
    cfg_log = MeteredAccountConfig(account_id="local_claude_log", provider="openai_compatible", label="Claude", currency="USD")

    bills = [
        OfficialDailyBill(
            date=today_str,
            account_id="volc",
            model="claude-sonnet-4",
            usage=TokenUsageBreakdown(300, 100, 0, 0, 0, 1),
            actual_cost=Decimal("2.00"),
            currency="CNY",
        )
    ]
    ev_overlap = MeteredLedgerEvent(
        event_id="cl-overlap",
        timestamp=now,
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(300, 100, 0, 0, 0, 1),
        estimated_cost=Decimal("0.90"),
        cache_saved_cost=Decimal("0.10"),
        currency="USD",
        source="local_log",
    )
    ev_unrelated = MeteredLedgerEvent(
        event_id="cl-unrelated",
        timestamp=now + timedelta(minutes=10),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-opus-4",
        usage=TokenUsageBreakdown(500, 200, 0, 0, 0, 2),
        estimated_cost=Decimal("3.50"),
        cache_saved_cost=Decimal("0.40"),
        currency="USD",
        source="local_log",
    )

    s_volc = reconcile_account(cfg_volc, balance=None, bills=bills, events=[], now=now)
    s_log = reconcile_account(cfg_log, balance=None, bills=(), events=[ev_overlap, ev_unrelated], now=now)
    view = build_view_state(
        [s_volc, s_log],
        events=[ev_overlap, ev_unrelated],
        bills=bills,
        now=now,
    )

    assert dict(view.totals_today) == {"CNY": Decimal("2.00"), "USD": Decimal("3.50")}
    assert dict(view.totals_month) == {"CNY": Decimal("2.00"), "USD": Decimal("3.50")}
    assert dict(view.cache_saved_month) == {"USD": Decimal("0.40")}
    assert view.total_tokens_month == 400 + 700
    summary_models = {m.model for m in view.model_summaries}
    assert summary_models == {"claude-sonnet-4", "claude-opus-4"}


def test_reconciler_dedup_cache_tokens_and_one_to_one_consumption():
    ts = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    proxy_ev = MeteredLedgerEvent(
        event_id="px-1",
        timestamp=ts,
        account_id="acct-1",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 200, 10, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_proxy",
    )
    log_match = MeteredLedgerEvent(
        event_id="cl-match",
        timestamp=ts + timedelta(seconds=3),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 200, 10, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    log_second_call = MeteredLedgerEvent(
        event_id="cl-second",
        timestamp=ts + timedelta(seconds=20),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 200, 10, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    log_diff_cache = MeteredLedgerEvent(
        event_id="cl-diff-cache",
        timestamp=ts + timedelta(seconds=5),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 999, 10, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )

    deduped = deduplicate_events([proxy_ev, log_match, log_second_call, log_diff_cache])
    assert [e.event_id for e in deduped] == ["px-1", "cl-diff-cache", "cl-second"]


def test_reconciler_uses_cn_billing_timezone_for_cn_providers():
    # 2026-12-01 18:00 UTC == 2026-12-02 02:00 UTC+8 (CN billing date 2026-12-02)
    ts_utc = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="Volc", currency="CNY")
    bills = [
        OfficialDailyBill(
            date="2026-12-02",
            account_id="vc",
            model="doubao-seed-1-6",
            usage=TokenUsageBreakdown(1000, 200, 0, 0, 0, 1),
            actual_cost=Decimal("5.00"),
            currency="CNY",
        )
    ]
    ev = MeteredLedgerEvent(
        event_id="px-vc",
        timestamp=ts_utc,
        account_id="vc",
        provider="volcengine_metered",
        model="doubao-seed-1-6",
        usage=TokenUsageBreakdown(1000, 200, 0, 0, 0, 1),
        estimated_cost=Decimal("4.50"),
        cache_saved_cost=None,
        currency="CNY",
    )
    state = reconcile_account(cfg, balance=None, bills=bills, events=[ev], now=ts_utc)
    assert len(state.daily_buckets) == 1
    assert state.daily_buckets[0].date == "2026-12-02"
    assert state.daily_buckets[0].status == "reconciled"
    assert state.today_cost == Decimal("5.00")


def test_settings_rules_preserves_and_applies_allow_unauthenticated_passthrough():
    existing = MeteredAccountConfig(
        account_id="oa",
        provider="openai_compatible",
        label="OA",
        base_url="https://api.example.com/v1",
        allow_unauthenticated_passthrough=True,
    )
    form_keep = MeteredAccountFormInput(
        provider="openai_compatible",
        account_id="oa",
        label="OA",
        base_url="https://api.example.com/v1",
        currency="USD",
        daily_budget="",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=False,
        api_key="",
        ak="",
        sk="",
    )
    acct_kept, _, _ = validate_metered_account_form(
        form_keep,
        existing_accounts=(existing,),
        creating_new=False,
        selected_id="oa",
        load_secret=lambda _a, _k: None,
    )
    assert acct_kept.allow_unauthenticated_passthrough is True

    form_disable = MeteredAccountFormInput(
        provider="openai_compatible",
        account_id="oa",
        label="OA",
        base_url="https://api.example.com/v1",
        currency="USD",
        daily_budget="",
        monthly_budget="",
        balance_threshold="",
        spike_threshold="",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=False,
        api_key="",
        ak="",
        sk="",
        allow_unauthenticated_passthrough=False,
    )
    acct_disabled, _, _ = validate_metered_account_form(
        form_disable,
        existing_accounts=(existing,),
        creating_new=False,
        selected_id="oa",
        load_secret=lambda _a, _k: None,
    )
    assert acct_disabled.allow_unauthenticated_passthrough is False


def test_resolve_account_upstream_url_maps_custom_bailian_and_volcengine_anthropic():
    assert (
        resolve_account_upstream_url(
            "bailian_metered",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            anthropic=True,
        )
        == "https://dashscope.aliyuncs.com/apps/anthropic"
    )
    assert (
        resolve_account_upstream_url(
            "bailian_metered",
            "https://dashscope-intl.aliyuncs.com",
            anthropic=True,
        )
        == "https://dashscope-intl.aliyuncs.com/apps/anthropic"
    )
    assert (
        resolve_account_upstream_url(
            "volcengine_metered",
            "https://ark.cn-beijing.volces.com/api/v3",
            anthropic=True,
        )
        == "https://ark.cn-beijing.volces.com/api/compatible"
    )
