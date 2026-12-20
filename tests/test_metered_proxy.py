from __future__ import annotations

import json
import queue
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import requests

from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.metered.models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.proxy import (
    MeteredLocalProxy,
    ProxyAccountRoute,
    extract_usage_from_payload,
    parse_proxy_route_path,
    resolve_target_url,
)


def test_route_parsing_and_path_traversal_guard():
    assert parse_proxy_route_path("/p/ds-main/v1/chat/completions") == (
        "ds-main",
        "v1/chat/completions",
        "",
    )
    assert parse_proxy_route_path("/p/ds-main/../evil") is None
    assert parse_proxy_route_path("/invalid/path") is None

    route = ProxyAccountRoute(
        config=MeteredAccountConfig(account_id="ds-main", provider="deepseek", label="DS"),
        upstream_url="https://api.deepseek.com",
        anthropic_upstream_url="https://api.deepseek.com/anthropic",
    )
    assert resolve_target_url(route, "chat/completions", "") == "https://api.deepseek.com/chat/completions"
    assert resolve_target_url(route, "anthropic/v1/messages", "") == "https://api.deepseek.com/anthropic/v1/messages"
    with pytest.raises(ConfigurationError):
        resolve_target_url(route, "../secret", "")


def test_usage_extraction_openai_and_anthropic():
    m1, u1 = extract_usage_from_payload(
        {
            "model": "deepseek-chat",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "prompt_tokens_details": {"cached_tokens": 600},
                "completion_tokens_details": {"reasoning_tokens": 50},
            },
        }
    )
    assert m1 == "deepseek-chat"
    assert u1.input_tokens == 400
    assert u1.cache_read_tokens == 600
    assert u1.output_tokens == 200
    assert u1.reasoning_tokens == 50

    m2, u2 = extract_usage_from_payload(
        {
            "type": "message_start",
            "message": {
                "model": "claude-sonnet-4",
                "usage": {
                    "input_tokens": 120,
                    "output_tokens": 30,
                    "cache_read_input_tokens": 800,
                    "cache_creation_input_tokens": 200,
                },
            },
        }
    )
    assert m2 == "claude-sonnet-4"
    assert u2.input_tokens == 120
    assert u2.cache_read_tokens == 800
    assert u2.cache_write_tokens == 200


class _FakeUpstreamResponse:
    def __init__(self, status_code: int, headers: dict[str, str], chunks: list[bytes]) -> None:
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks

    def iter_content(self, chunk_size: int = 8192):
        yield from self._chunks

    def close(self) -> None:
        pass


class _FakeUpstreamSession:
    def __init__(
        self,
        chunks: list[bytes],
        content_type: str,
        recorded_requests: list[dict],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = chunks
        self._content_type = content_type
        self._recorded = recorded_requests
        self._extra_headers = extra_headers or {}

    def request(self, **kwargs):
        self._recorded.append(kwargs)
        headers = {"Content-Type": self._content_type, **self._extra_headers}
        return _FakeUpstreamResponse(200, headers, self._chunks)

    def close(self) -> None:
        pass


def _dispatch_via_socketpair(
    proxy: MeteredLocalProxy,
    raw_http: bytes,
    *,
    shutdown_write: bool = False,
) -> str:
    import socket

    s_client, s_server = socket.socketpair()
    handler_cls = proxy._make_handler_class()
    exc_holder: list[BaseException] = []

    def serve():
        try:
            handler_cls(s_server, ("127.0.0.1", 0), None)
        except BaseException as exc:
            exc_holder.append(exc)
        finally:
            s_server.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    s_client.sendall(raw_http)
    if shutdown_write:
        s_client.shutdown(socket.SHUT_WR)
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


def test_loopback_proxy_sse_usage_and_zero_prompt_logging():
    assert PROXY_BIND_HOST == "127.0.0.1"
    events: list[MeteredLedgerEvent] = []
    recorded: list[dict] = []

    sse_chunks = [
        b'data: {"id":"1","choices":[{"delta":{"content":"secret answer"}}]}\n\n',
        b'data: {"id":"1","model":"deepseek-chat","usage":{"prompt_tokens":500,"completion_tokens":100,"prompt_cache_hit_tokens":300}}\n\n',
        b"data: [DONE]\n\n",
    ]

    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _FakeUpstreamSession(sse_chunks, "text/event-stream", recorded),
    )
    cfg = MeteredAccountConfig(
        account_id="ds-main",
        provider="deepseek",
        label="DeepSeek",
        proxy_inject_key=True,
    )
    proxy.set_proxy_token("test-local-token")
    proxy.update_routes((cfg,), {"ds-main": "sk-injected"})

    body = json.dumps(
        {
            "model": "deepseek-chat",
            "stream": True,
            "messages": [{"role": "user", "content": "TOP_SECRET_PROMPT"}],
        }
    ).encode("utf-8")
    raw_req = (
        f"POST /p/ds-main/v1/chat/completions HTTP/1.1\r\n"
        f"Host: 127.0.0.1:18765\r\n"
        f"X-TPM-Proxy-Token: test-local-token\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode() + body

    raw_resp = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in raw_resp
    assert "secret answer" in raw_resp
    assert len(events) == 1
    ev = events[0]
    assert ev.model == "deepseek-chat"
    assert ev.usage.input_tokens == 200
    assert ev.usage.cache_read_tokens == 300
    assert ev.usage.output_tokens == 100
    assert ev.estimated_cost is not None and ev.estimated_cost > Decimal("0")
    assert recorded[0]["headers"]["Authorization"] == "Bearer sk-injected"
    assert recorded[0]["allow_redirects"] is False
    sent_body = json.loads(recorded[0]["data"].decode("utf-8"))
    assert sent_body["stream_options"] == {"include_usage": True}
    line = ev.to_line()
    assert "TOP_SECRET_PROMPT" not in line
    assert "secret answer" not in line

    # Also verify Anthropic SSE streaming usage extraction
    anthropic_chunks = [
        b'data: {"type":"message_start","message":{"model":"claude-sonnet-4","usage":{"input_tokens":150,"cache_read_input_tokens":400,"cache_creation_input_tokens":50}}}\n\n',
        b'data: {"type":"message_delta","usage":{"output_tokens":90}}\n\n',
    ]
    events_ant: list[MeteredLedgerEvent] = []
    proxy_ant = MeteredLocalProxy(
        on_event=events_ant.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _FakeUpstreamSession(anthropic_chunks, "text/event-stream", []),
    )
    cfg_mm = MeteredAccountConfig(account_id="mm", provider="xiaomi_mimo", label="MiMo", proxy_inject_key=True)
    proxy_ant.set_proxy_token("test-local-token")
    proxy_ant.update_routes((cfg_mm,), {"mm": "sk-mm"})
    ant_body = json.dumps({"model": "claude-sonnet-4", "stream": True, "messages": []}).encode("utf-8")
    ant_req = (
        f"POST /p/mm/anthropic/v1/messages HTTP/1.1\r\n"
        f"Host: 127.0.0.1:18765\r\n"
        f"X-TPM-Proxy-Token: test-local-token\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(ant_body)}\r\n\r\n"
    ).encode() + ant_body
    raw_ant_resp = _dispatch_via_socketpair(proxy_ant, ant_req)
    assert "HTTP/1.1 200" in raw_ant_resp
    assert len(events_ant) == 1
    assert events_ant[0].usage.input_tokens == 150
    assert events_ant[0].usage.cache_read_tokens == 400
    assert events_ant[0].usage.cache_write_tokens == 50
    assert events_ant[0].usage.output_tokens == 90

    # Unknown account returns 404
    err_resp = _dispatch_via_socketpair(
        proxy,
        b"GET /p/unknown/v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
    )
    assert "HTTP/1.1 404" in err_resp

    # Upstream Content-Encoding: gzip must be stripped and Accept-Encoding forced to identity
    gzip_recorded: list[dict] = []
    proxy_gzip = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession(
            [b'{"model":"deepseek-chat","usage":{"prompt_tokens":10,"completion_tokens":5}}'],
            "application/json",
            gzip_recorded,
            extra_headers={"Content-Encoding": "gzip"},
        ),
    )
    proxy_gzip.set_proxy_token("test-local-token")
    proxy_gzip.update_routes((cfg,), {"ds-main": "sk-injected"})
    gz_resp = _dispatch_via_socketpair(
        proxy_gzip,
        b"POST /p/ds-main/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nX-TPM-Proxy-Token: test-local-token\r\nAccept-Encoding: gzip, br\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in gz_resp
    assert "content-encoding" not in gz_resp.lower()
    assert gzip_recorded[0]["headers"]["Accept-Encoding"] == "identity"


def test_proxy_rejects_bad_host_origin_and_encoded_traversal():
    proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession([b"{}"], "application/json", []),
    )
    cfg = MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS")
    proxy.update_routes((cfg,), {})

    bad_host = _dispatch_via_socketpair(
        proxy,
        b"GET /p/ds/v1/models HTTP/1.1\r\nHost: evil.example.com\r\n\r\n",
    )
    assert "HTTP/1.1 403" in bad_host

    bad_origin = _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nOrigin: https://evil.com\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 403" in bad_origin

    bad_fetch_site = _dispatch_via_socketpair(
        proxy,
        b"GET /p/ds/v1/models HTTP/1.1\r\nHost: localhost:18765\r\nSec-Fetch-Site: cross-site\r\n\r\n",
    )
    assert "HTTP/1.1 403" in bad_fetch_site

    assert parse_proxy_route_path("/p/ds/%2e%2e/secret") is None
    assert parse_proxy_route_path("/p/ds/%252e%252e/secret") is None


def test_proxy_token_auth_and_dns_ssrf_guard():
    recorded: list[dict] = []
    proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession([b"{}"], "application/json", recorded),
        proxy_token="tpm_local_secret123",
    )
    cfg = MeteredAccountConfig(
        account_id="ds",
        provider="deepseek",
        label="DS",
        proxy_inject_key=True,
    )
    proxy.update_routes((cfg,), {"ds": "sk-real-upstream"})

    no_tok = _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 401" in no_tok

    wrong_tok = _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nAuthorization: Bearer wrong\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 401" in wrong_tok

    good_tok = _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nX-TPM-Proxy-Token: tpm_local_secret123\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in good_tok
    assert recorded[0]["headers"]["Authorization"] == "Bearer sk-real-upstream"
    assert "x-tpm-proxy-token" not in {k.lower() for k in recorded[0]["headers"]}

    # Missing upstream api_key with proxy_inject_key=True must return 503 and never leak local token upstream
    recorded_missing: list[dict] = []
    proxy_missing_key = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession([b"{}"], "application/json", recorded_missing),
        proxy_token="tpm_local_secret123",
    )
    proxy_missing_key.update_routes((cfg,), {})
    resp_503 = _dispatch_via_socketpair(
        proxy_missing_key,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:18765\r\nX-TPM-Proxy-Token: tpm_local_secret123\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 503" in resp_503
    assert recorded_missing == []

    # DNS resolving to private IP must be rejected at request time
    import socket

    ssrf_proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession([b"{}"], "application/json", []),
        dns_resolver=lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))],
    )
    cfg_compat = MeteredAccountConfig(
        account_id="compat",
        provider="openai_compatible",
        label="Compat",
        base_url="https://rebind.example.com/v1",
        allow_unauthenticated_passthrough=True,
    )
    ssrf_proxy.update_routes((cfg_compat,), {})
    ssrf_resp = _dispatch_via_socketpair(
        ssrf_proxy,
        b"GET /p/compat/models HTTP/1.1\r\nHost: 127.0.0.1:18765\r\n\r\n",
    )
    assert "HTTP/1.1 403" in ssrf_resp


def test_proxy_chunked_request_body_and_anthropic_reasoning_sse(monkeypatch):
    import token_plan_monitor.metered.proxy_handler as proxy_handler_mod

    events: list[MeteredLedgerEvent] = []
    recorded: list[dict] = []
    anthropic_chunks = [
        b'data: {"type":"message_start","message":{"model":"claude-sonnet-4","usage":{"input_tokens":100,"cache_read_input_tokens":50,"thinking_tokens":20}}}\n\n',
        b'data: {"type":"message_delta","usage":{"output_tokens":80,"cache_creation_input_tokens":30,"thinking_tokens":45}}\n\n',
    ]
    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _FakeUpstreamSession(anthropic_chunks, "text/event-stream", recorded),
    )
    cfg = MeteredAccountConfig(
        account_id="mm",
        provider="xiaomi_mimo",
        label="MiMo",
        allow_unauthenticated_passthrough=True,
    )
    proxy.update_routes((cfg,), {})

    payload = json.dumps({"model": "claude-sonnet-4", "stream": True, "messages": []}).encode("utf-8")
    part1, part2 = payload[:15], payload[15:]
    chunked_body = (
        f"{len(part1):x}\r\n".encode("ascii") + part1 + b"\r\n"
        + f"{len(part2):x}\r\n".encode("ascii") + part2 + b"\r\n"
        + b"0\r\n\r\n"
    )
    raw_req = (
        b"POST /p/mm/anthropic/v1/messages HTTP/1.1\r\n"
        b"Host: 127.0.0.1:18765\r\n"
        b"Content-Type: application/json\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
    ) + chunked_body

    resp = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in resp
    assert recorded[0]["data"] == payload
    assert len(events) == 1
    assert events[0].usage.cache_write_tokens == 30
    assert events[0].usage.reasoning_tokens == 45

    # Chunked payload exceeding MAX_REQUEST_BODY_BYTES returns 413
    monkeypatch.setattr(proxy_handler_mod, "MAX_REQUEST_BODY_BYTES", 10)
    too_big = (
        b"POST /p/mm/anthropic/v1/messages HTTP/1.1\r\n"
        b"Host: 127.0.0.1:18765\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
        b"f\r\n123456789012345\r\n0\r\n\r\n"
    )
    resp_413 = _dispatch_via_socketpair(proxy, too_big)
    assert "HTTP/1.1 413" in resp_413


def test_proxy_fail_closed_auth_volc_route_responses_api_and_stream_errors(monkeypatch):
    import token_plan_monitor.metered.proxy_handler as proxy_handler_mod

    # 1. Fail-closed 503 when proxy_inject_key=True and proxy_token is missing
    proxy_no_tok = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: _FakeUpstreamSession([b"{}"], "application/json", []),
    )
    cfg_inj = MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS", proxy_inject_key=True)
    proxy_no_tok.update_routes((cfg_inj,), {"ds": "sk-secret"})
    resp_503 = _dispatch_via_socketpair(
        proxy_no_tok,
        b"POST /p/ds/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 503" in resp_503

    # 2. Volcengine /api/v3 + /v1/responses dedup & no stream_options on /v1/responses
    volc_cfg = MeteredAccountConfig(
        account_id="vc",
        provider="volcengine_metered",
        label="Volc",
        allow_unauthenticated_passthrough=True,
    )
    events: list[MeteredLedgerEvent] = []
    recorded: list[dict] = []
    responses_chunks = [
        b'data: {"type":"response.completed","response":{"model":"gpt-5","usage":{"input_tokens":120,"input_tokens_details":{"cached_tokens":20},"output_tokens":45,"output_tokens_details":{"reasoning_tokens":15}}}}\n\n',
    ]
    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _FakeUpstreamSession(responses_chunks, "text/event-stream", recorded),
    )
    proxy.update_routes((volc_cfg,), {})
    req_body = json.dumps({"model": "gpt-5", "stream": True, "input": "hi"}).encode("utf-8")
    raw_req = (
        f"POST /p/vc/v1/responses HTTP/1.1\r\n"
        f"Host: 127.0.0.1:18765\r\n"
        f"Content-Encoding: gzip\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(req_body)}\r\n\r\n"
    ).encode() + req_body
    resp_ok = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in resp_ok
    assert recorded[0]["url"] == "https://ark.cn-beijing.volces.com/api/v3/responses"
    assert recorded[0]["headers"].get("Content-Encoding") == "gzip"
    sent_payload = json.loads(recorded[0]["data"].decode("utf-8"))
    assert "stream_options" not in sent_payload
    assert len(events) == 1
    assert events[0].usage.input_tokens == 100
    assert events[0].usage.cache_read_tokens == 20
    assert events[0].usage.output_tokens == 45
    assert events[0].usage.reasoning_tokens == 15

    # 3. Non-stream overflow keeps rolling 64 KB tail buffer and extracts trailing usage
    monkeypatch.setattr(proxy_handler_mod, "MAX_NON_STREAM_CAPTURE_BYTES", 20)
    ov_events: list[MeteredLedgerEvent] = []
    proxy_ov = MeteredLocalProxy(
        on_event=ov_events.append,
        session_factory=lambda: _FakeUpstreamSession(
            [b'{"model":"deepseek-chat",', b'"usage":{"prompt_tokens":1,"completion_tokens":1}}'],
            "application/json",
            [],
        ),
    )
    proxy_ov.update_routes(
        (
            MeteredAccountConfig(
                account_id="ds2",
                provider="deepseek",
                label="DS2",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    ov_resp = _dispatch_via_socketpair(
        proxy_ov,
        b"POST /p/ds2/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in ov_resp
    assert len(ov_events) == 1
    assert ov_events[0].usage.input_tokens == 1
    assert ov_events[0].usage.output_tokens == 1

    # 4. Mid-stream upstream error does not crash thread and records already-received SSE usage
    class _BrokenStreamResp:
        status_code = 200
        headers = {"Content-Type": "text/event-stream"}

        def iter_content(self, chunk_size: int = 8192):
            yield b'data: {"id":"1","model":"deepseek-chat","usage":{"prompt_tokens":50,"completion_tokens":10}}\n\n'
            raise requests.exceptions.ChunkedEncodingError("mid-stream disconnect")

        def close(self):
            pass

    class _BrokenSession:
        def request(self, **_kw):
            return _BrokenStreamResp()

        def close(self):
            pass

    stream_err_events: list[MeteredLedgerEvent] = []
    proxy_err = MeteredLocalProxy(
        on_event=stream_err_events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _BrokenSession(),
    )
    proxy_err.update_routes(
        (
            MeteredAccountConfig(
                account_id="ds3",
                provider="deepseek",
                label="DS3",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    err_stream_resp = _dispatch_via_socketpair(
        proxy_err,
        b"POST /p/ds3/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in err_stream_resp
    assert len(stream_err_events) == 1
    assert stream_err_events[0].usage.output_tokens == 10


def test_proxy_reuses_shared_session_and_enforces_concurrency_cap():
    proxy = MeteredLocalProxy(on_event=lambda _ev: None)
    try:
        s1, gen1 = proxy._acquire_session()
        assert gen1 == 0
        proxy._release_session(s1, gen1, reusable=True)
        s2, gen2 = proxy._acquire_session()
        assert s1 is s2
        assert gen2 == 0
        proxy._release_session(s2, gen2, reusable=True)

        # Exhaust semaphore to trigger 503 fast-fail
        acquired = 0
        while proxy._request_sem.acquire(blocking=False):
            acquired += 1
        try:
            resp_503 = _dispatch_via_socketpair(
                proxy,
                b"GET /p/any/v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
            )
            assert "HTTP/1.1 503" in resp_503
        finally:
            for _ in range(acquired):
                proxy._request_sem.release()
    finally:
        proxy.stop()
    assert proxy._session_pool.empty()
    assert proxy._stopped is True


def test_proxy_concurrent_requests_and_clean_stop_session_teardown(monkeypatch):
    import http.client
    import socket
    from concurrent.futures import ThreadPoolExecutor

    from token_plan_monitor.metered.models import MeteredProxyConfig
    from token_plan_monitor.metered.proxy import MAX_SESSION_POOL_SIZE

    class _FakeResponse:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size: int = 8192):
            yield b'{"model":"gpt-4o","usage":{"prompt_tokens":2,"completion_tokens":3}}'

        def close(self) -> None:
            return None

    monkeypatch.setattr(requests.Session, "request", lambda self, *args, **kwargs: _FakeResponse())

    events: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=events.append,
        dns_resolver=lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="acct-pool",
                provider="deepseek",
                label="DeepSeek",
                base_url="https://api.deepseek.com",
                proxy_inject_key=False,
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    port = proxy.start(MeteredProxyConfig(), port=0)
    closed_count = 0
    tracked_len = 0
    try:
        assert proxy.is_running
        assert port > 0

        def send_one(_idx: int) -> int:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
            try:
                conn.request(
                    "POST",
                    "/p/acct-pool/v1/chat/completions",
                    body=b'{"model":"gpt-4o"}',
                    headers={
                        "Host": f"127.0.0.1:{port}",
                        "Content-Type": "application/json",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                return resp.status
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(send_one, range(12)))
        assert all(s == 200 for s in statuses)
        assert len(events) == 12
        assert 1 <= proxy._session_pool.qsize() <= MAX_SESSION_POOL_SIZE

        pooled = list(proxy._session_pool.queue)
        tracked_len = len(pooled)
        for sess in pooled:
            orig_close = sess.close

            def tracked_close(fn=orig_close):
                nonlocal closed_count
                closed_count += 1
                return fn()

            sess.close = tracked_close
    finally:
        proxy.stop()

    assert not proxy.is_running
    assert proxy._stopped is True
    assert proxy._session_pool.empty()
    assert closed_count == tracked_len


def test_proxy_p0_p1_security_auth_rewriting_chunked_and_methods():
    import pytest

    from token_plan_monitor.core.models import ConfigurationError
    from token_plan_monitor.metered.providers import get_metered_provider, validate_resolved_host
    from token_plan_monitor.metered.proxy import (
        _is_allowed_loopback_host,
        parse_proxy_route_path,
        resolve_target_url,
    )
    from token_plan_monitor.metered.proxy_transport import _build_pooled_session

    # 1. Host header rejects path/query/fragment
    assert _is_allowed_loopback_host("127.0.0.1:18765") is True
    assert _is_allowed_loopback_host("127.0.0.1/evil") is False
    assert _is_allowed_loopback_host("localhost?a=1") is False
    assert _is_allowed_loopback_host("localhost#frag") is False

    # 2. trust_env=False and DNS OSError fail-closed
    sess = _build_pooled_session()
    try:
        assert sess.trust_env is False
    finally:
        sess.close()

    def _boom(*_a, **_kw):
        raise OSError("dns down")

    with pytest.raises(ConfigurationError):
        validate_resolved_host("api.deepseek.com", resolver=_boom)

    # 3. Volcengine default_anthropic_url and /v3 dedup
    vc_spec = get_metered_provider("volcengine_metered")
    assert vc_spec.default_anthropic_url == "https://ark.cn-beijing.volces.com/api/compatible"
    vc_route = ProxyAccountRoute(
        config=MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="Volc"),
        upstream_url=vc_spec.default_upstream_url,
        anthropic_upstream_url=vc_spec.default_anthropic_url,
    )
    _, rest, query = parse_proxy_route_path("/p/vc/v3/chat/completions")
    assert resolve_target_url(vc_route, rest, query) == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"

    # 4. allow_unauthenticated_passthrough=False requires proxy_token even when proxy_inject_key=False
    recorded: list[dict] = []
    proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        proxy_token="local-secret",
        session_factory=lambda: _FakeUpstreamSession([b'{"ok":true}'], "application/json", recorded),
    )
    cfg_pass = MeteredAccountConfig(
        account_id="ds",
        provider="deepseek",
        label="DS",
        proxy_inject_key=False,
        allow_unauthenticated_passthrough=False,
    )
    proxy.update_routes((cfg_pass,), {})
    unauth = _dispatch_via_socketpair(
        proxy,
        b"GET /p/ds/v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
    )
    assert "HTTP/1.1 401" in unauth
    auth_ok = _dispatch_via_socketpair(
        proxy,
        b"PUT /p/ds/v1/models HTTP/1.1\r\nHost: 127.0.0.1\r\nX-TPM-Proxy-Token: local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in auth_ok
    assert "Transfer-Encoding: chunked" in auth_ok
    assert auth_ok.endswith("0\r\n\r\n")

    # 5. Auth header rewriting uses protocol, not client x-api-key
    cfg_inj = MeteredAccountConfig(
        account_id="ds2",
        provider="deepseek",
        label="DS2",
        proxy_inject_key=True,
    )
    proxy.update_routes((cfg_inj,), {"ds2": "sk-real-upstream"})
    recorded.clear()
    _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds2/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nx-api-key: local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert recorded[0]["headers"].get("Authorization") == "Bearer sk-real-upstream"
    assert "x-api-key" not in {k.lower() for k in recorded[0]["headers"]}

    recorded.clear()
    _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds2/v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert recorded[0]["headers"].get("x-api-key") == "sk-real-upstream"
    assert "authorization" not in {k.lower() for k in recorded[0]["headers"]}

    # 6. Short read returns 400; upstream stream failure omits 0\r\n\r\n terminator
    short_resp = _dispatch_via_socketpair(
        proxy,
        b"POST /p/ds2/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer local-secret\r\nContent-Length: 10\r\n\r\n{}",
        shutdown_write=True,
    )
    assert "HTTP/1.1 400" in short_resp

    class _MidFailResp:
        status_code = 200
        headers = {"Content-Type": "text/event-stream"}

        def iter_content(self, chunk_size=None):
            yield b"data: {\"id\":1}\n\n"
            raise requests.RequestException("boom")

        def close(self):
            return None

    class _MidFailSession:
        def request(self, **_kw):
            return _MidFailResp()

        def close(self):
            return None

    proxy_fail = MeteredLocalProxy(
        on_event=lambda _e: None,
        proxy_token="local-secret",
        session_factory=_MidFailSession,
    )
    proxy_fail.update_routes((cfg_inj,), {"ds2": "sk-real"})
    trunc_resp = _dispatch_via_socketpair(
        proxy_fail,
        b"POST /p/ds2/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "Transfer-Encoding: chunked" in trunc_resp
    assert not trunc_resp.endswith("0\r\n\r\n")


def test_passthrough_requires_x_tpm_proxy_token_only_and_no_leak():
    from token_plan_monitor.metered.models import METERED_PROVIDER_OPENAI_COMPAT, MeteredAccountConfig
    from token_plan_monitor.metered.proxy import MeteredLocalProxy

    seen_headers: list[dict[str, str]] = []

    class _CaptureResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size=None):
            yield b'{"model":"gpt-4o","usage":{"prompt_tokens":1,"completion_tokens":1}}'

        def close(self):
            return None

    class _CaptureSession:
        def request(self, **kw):
            seen_headers.append(dict(kw.get("headers") or {}))
            return _CaptureResp()

        def close(self):
            return None

    cfg = MeteredAccountConfig(
        account_id="pass1",
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        label="OpenAI",
        base_url="https://api.example.com/v1",
        proxy_inject_key=False,
        allow_unauthenticated_passthrough=False,
    )
    proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        proxy_token="local-secret",
        session_factory=_CaptureSession,
    )
    proxy.update_routes((cfg,), {})

    # Authorization / x-api-key must NOT authenticate passthrough routes
    resp_auth = _dispatch_via_socketpair(
        proxy,
        b"POST /p/pass1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 401" in resp_auth
    resp_xapi = _dispatch_via_socketpair(
        proxy,
        b"POST /p/pass1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nx-api-key: local-secret\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 401" in resp_xapi
    assert seen_headers == []

    # X-TPM-Proxy-Token authenticates and is stripped before upstream
    resp_ok = _dispatch_via_socketpair(
        proxy,
        b"POST /p/pass1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nX-TPM-Proxy-Token: local-secret\r\nAuthorization: Bearer real-upstream-key\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in resp_ok
    assert len(seen_headers) == 1
    lowered = {k.lower(): v for k, v in seen_headers[0].items()}
    assert "x-tpm-proxy-token" not in lowered
    assert lowered.get("authorization") == "Bearer real-upstream-key"


def test_ssrf_proxy_bypass_blocked_and_pinned_ipv4_fallback(monkeypatch):
    import socket

    import urllib3.connection

    from token_plan_monitor.core.models import ConfigurationError
    from token_plan_monitor.metered.providers import validate_resolved_host
    from token_plan_monitor.metered.proxy_transport import (
        _PinnedHTTPSConnection,
        pinned_dns_target,
    )

    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy:8080")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(ConfigurationError):
        validate_resolved_host("rebind.example.com", respect_env_proxy=False)

    # _PinnedHTTPSConnection fails closed when no validated IPs exist
    monkeypatch.setattr(
        "token_plan_monitor.metered.proxy_transport.validate_resolved_host",
        lambda *_a, **_kw: [],
    )
    conn = _PinnedHTTPSConnection("example.com", 443)
    with pytest.raises(OSError):
        conn._new_conn()

    # IPv6 failure falls back to IPv4 in pinned_dns_target
    tried: list[str] = []

    def fake_super_new_conn(self):
        tried.append(self._dns_host)
        if self._dns_host == "::1":
            raise OSError("v6 unreachable")
        return "fake-sock"

    monkeypatch.setattr(urllib3.connection.HTTPSConnection, "_new_conn", fake_super_new_conn)
    with pinned_dns_target("example.com", ["::1", "93.184.216.34"]):
        sock = conn._new_conn()
    assert sock == "fake-sock"
    assert tried == ["::1", "93.184.216.34"]


def test_server_backpressure_503_and_cancel_cleanup(monkeypatch):
    from concurrent.futures import Future

    from token_plan_monitor.metered import proxy_transport as pt

    class _DummyReq:
        def __init__(self):
            self.sent = b""
            self.closed = False

        def settimeout(self, _t):
            return None

        def sendall(self, data: bytes):
            self.sent += data

        def shutdown(self, _how):
            return None

        def close(self):
            self.closed = True

    srv = pt._ThreadedHTTPServer(("127.0.0.1", 0), pt.http.server.BaseHTTPRequestHandler)
    try:
        # Fill _pending_futures to MAX_CONCURRENT_REQUESTS
        fake_futs = []
        for _i in range(pt.MAX_CONCURRENT_REQUESTS):
            f = Future()
            fake_futs.append((f, _DummyReq()))
            srv._pending_futures[f] = fake_futs[-1][1]

        over_req = _DummyReq()
        srv.process_request(over_req, ("127.0.0.1", 12345))
        assert b"HTTP/1.1 503" in over_req.sent
    finally:
        srv.server_close()

    # Cancelled futures have their sockets shut down/closed
    assert all(req.closed for _f, req in fake_futs)


def test_threaded_http_server_retries_bind_and_eventually_raises(monkeypatch):
    import errno
    import socket

    from token_plan_monitor.metered import proxy_transport as pt

    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    sleeps: list[float] = []
    monkeypatch.setattr(pt.time, "sleep", sleeps.append)
    try:
        with pytest.raises(OSError) as exc_info:
            pt._ThreadedHTTPServer(("127.0.0.1", port), pt.http.server.BaseHTTPRequestHandler)
        assert exc_info.value.errno == errno.EADDRINUSE
        # Three bind attempts with one short sleep between each pair.
        assert len(sleeps) == pt.PROXY_BIND_ATTEMPTS - 1
        assert all(delay == pt.PROXY_BIND_RETRY_DELAY_SECONDS for delay in sleeps)
    finally:
        holder.close()


def test_threaded_http_server_bind_retry_recovers_after_port_released(monkeypatch):
    import socket

    from token_plan_monitor.metered import proxy_transport as pt

    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    port = holder.getsockname()[1]

    def release_on_sleep(_delay: float) -> None:
        holder.close()

    monkeypatch.setattr(pt.time, "sleep", release_on_sleep)
    srv = pt._ThreadedHTTPServer(("127.0.0.1", port), pt.http.server.BaseHTTPRequestHandler)
    try:
        assert srv.server_address[1] == port
    finally:
        srv.server_close()


def test_should_strip_content_encoding_requires_all_compound_tokens(monkeypatch):
    import urllib3.response

    from token_plan_monitor.metered.proxy_handler import _ProxyRequestHandler

    class _FakeRaw:
        def __init__(self, decoded: bool):
            self._decoder = None
            self._decoded = decoded

        def _init_decoder(self):
            if self._decoded:
                self._decoder = object()

    class _FakeResp:
        def __init__(self, ce: str, decoded: bool):
            self.headers = {"Content-Encoding": ce}
            self.raw = _FakeRaw(decoded)

    # urllib3 already built a decoder for this response: the body is decoded,
    # so the encoding header must be stripped even when no fake decoder ran.
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("br", True)) is True

    # Pin decoder support so assertions do not depend on the host urllib3 build
    # (this machine may or may not ship brotli/zstd support).
    monkeypatch.setattr(
        urllib3.response.HTTPResponse,
        "CONTENT_DECODERS",
        ("gzip", "deflate"),
    )

    # Compound header with at least one unsupported token: do NOT strip, since
    # stripping would expose raw compressed bytes for the unsupported codec.
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("gzip, br", False)) is False
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("zstd", False)) is False
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("gzip, zstd", False)) is False

    # Every non-identity token supported: safe to strip.
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("gzip, deflate", False)) is True
    assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp("gzip, identity", False)) is True


# ---------------------------------------------------------------------------
# A3: upstream request id capture
# ---------------------------------------------------------------------------


def test_proxy_captures_upstream_request_id_from_response_headers():
    from token_plan_monitor.metered.proxy_handler import _extract_response_request_id

    assert _extract_response_request_id({"Request-ID": "req-case-2"}) == "req-case-2"
    assert _extract_response_request_id({"X-REQUEST-ID": "req-case-1"}) == "req-case-1"
    assert _extract_response_request_id({"x-request-id": "   "}) is None
    assert _extract_response_request_id({}) is None

    events: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 30, tzinfo=UTC),
        session_factory=lambda: _FakeUpstreamSession(
            [b'{"model":"deepseek-chat","usage":{"prompt_tokens":10,"completion_tokens":5}}'],
            "application/json",
            [],
            extra_headers={"X-Request-Id": "req-upstream-1"},
        ),
    )
    cfg = MeteredAccountConfig(
        account_id="rid",
        provider="deepseek",
        label="RID",
        allow_unauthenticated_passthrough=True,
    )
    proxy.update_routes((cfg,), {})
    resp = _dispatch_via_socketpair(
        proxy,
        b"POST /p/rid/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in resp
    assert len(events) == 1
    assert events[0].request_id == "req-upstream-1"


# ---------------------------------------------------------------------------
# A7: queue-full spool + replay
# ---------------------------------------------------------------------------


def _spool_test_event(event_id: str, ts: datetime) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id="ds-spool",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="CNY",
        source="local_proxy",
    )


def _spool_test_route() -> ProxyAccountRoute:
    return ProxyAccountRoute(
        config=MeteredAccountConfig(account_id="ds-spool", provider="deepseek", label="Spool"),
        upstream_url="https://api.deepseek.com",
        anthropic_upstream_url="https://api.deepseek.com/anthropic",
    )


def _install_full_event_queue(proxy: MeteredLocalProxy) -> tuple[threading.Event, threading.Thread]:
    """Make ``_emit_event`` see a live writer thread with a saturated queue."""
    stop = threading.Event()
    writer = threading.Thread(target=stop.wait, daemon=True)
    writer.start()
    event_queue: queue.Queue[MeteredLedgerEvent] = queue.Queue(maxsize=1)
    event_queue.put_nowait(_spool_test_event("px-filler", datetime(2026, 12, 1, 12, 0, tzinfo=UTC)))
    with proxy._lock:
        proxy._event_thread = writer
        proxy._event_queue = event_queue
    return stop, writer


def _join_dummy_writer(proxy: MeteredLocalProxy, stop: threading.Event, writer: threading.Thread) -> None:
    stop.set()
    writer.join(timeout=2.0)
    with proxy._lock:
        proxy._event_thread = None


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_proxy_spools_event_when_event_queue_is_full(tmp_path):
    captured: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=captured.append,
        spool_dir=tmp_path,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        pricing_overrides=lambda: (),
    )
    stop, writer = _install_full_event_queue(proxy)
    try:
        proxy._emit_event(
            route=_spool_test_route(),
            model="deepseek-chat",
            usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
            status_code=200,
            latency_ms=3,
            request_id="req-spooled",
        )
    finally:
        _join_dummy_writer(proxy, stop, writer)

    assert captured == []
    assert proxy.diagnostics["spooled_events"] == 1
    assert proxy.diagnostics["dropped_events"] == 0
    spool = tmp_path / "events.log"
    assert spool.is_file()
    lines = spool.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    ev = MeteredLedgerEvent.from_line(lines[0])
    assert ev is not None
    assert ev.model == "deepseek-chat"
    assert ev.usage.input_tokens == 10
    assert ev.request_id == "req-spooled"


def test_proxy_start_replays_spool_generations_exactly_once(tmp_path):
    ts = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    old_events = [
        _spool_test_event("px-old-1", ts),
        _spool_test_event("px-old-2", ts + timedelta(seconds=1)),
    ]
    new_event = _spool_test_event("px-new-1", ts + timedelta(seconds=2))
    (tmp_path / "events.log.1").write_text(
        "".join(ev.to_line() + "\n" for ev in old_events), encoding="utf-8"
    )
    (tmp_path / "events.log").write_text(new_event.to_line() + "\n", encoding="utf-8")

    batches: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_events_batch=lambda batch: batches.extend(batch),
        spool_dir=tmp_path,
        clock=lambda: ts,
    )
    proxy.start(port=0)
    try:
        assert _wait_until(lambda: len(batches) == 3)
    finally:
        proxy.stop()

    assert [e.event_id for e in batches] == ["px-old-1", "px-old-2", "px-new-1"]
    assert proxy.diagnostics["replayed_events"] == 3
    assert not (tmp_path / "events.log.1").exists()
    assert not (tmp_path / "events.log").exists()


def test_proxy_spool_rotates_at_size_boundary_and_replays_in_order(tmp_path, monkeypatch):
    import token_plan_monitor.metered.proxy as proxy_mod

    monkeypatch.setattr(proxy_mod, "MAX_SPOOL_BYTES", 10)
    batches: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_events_batch=lambda batch: batches.extend(batch),
        spool_dir=tmp_path,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        pricing_overrides=lambda: (),
    )
    stop, writer = _install_full_event_queue(proxy)
    try:
        for _ in range(2):
            proxy._emit_event(
                route=_spool_test_route(),
                model="deepseek-chat",
                usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
                status_code=200,
                latency_ms=1,
            )
    finally:
        _join_dummy_writer(proxy, stop, writer)

    rotated = tmp_path / "events.log.1"
    current = tmp_path / "events.log"
    assert rotated.is_file() and current.is_file()
    rotated_lines = rotated.read_text(encoding="utf-8").splitlines()
    current_lines = current.read_text(encoding="utf-8").splitlines()
    assert len(rotated_lines) == 1 and len(current_lines) == 1
    first = MeteredLedgerEvent.from_line(rotated_lines[0])
    second = MeteredLedgerEvent.from_line(current_lines[0])
    assert first is not None and second is not None
    assert first.event_id != second.event_id

    proxy.start(port=0)
    try:
        assert _wait_until(lambda: len(batches) == 2)
    finally:
        proxy.stop()

    assert [e.event_id for e in batches] == [first.event_id, second.event_id]
    assert not rotated.exists() and not current.exists()


def test_proxy_injects_anthropic_headers_for_v1_models():
    recorded: list[dict] = []

    class _ModelResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size=8192):
            yield b'{"data":[{"id":"claude-sonnet-4"}]}'

        def close(self):
            pass

    class _ModelSess:
        def request(self, **kwargs):
            recorded.append(kwargs)
            return _ModelResp()

        def close(self):
            pass

    proxy = MeteredLocalProxy(
        on_event=lambda _ev: None,
        session_factory=lambda: _ModelSess(),
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="ant1",
                provider="openai_compatible",
                label="Anthropic",
                base_url="https://api.anthropic.com",
                proxy_inject_key=True,
            ),
        ),
        {"ant1": "sk-ant-real"},
    )
    proxy.set_proxy_token("test-ant-token")
    resp = _dispatch_via_socketpair(
        proxy,
        (
            "GET /p/ant1/v1/models HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            "X-TPM-Proxy-Token: test-ant-token\r\n\r\n"
        ).encode("ascii"),
    )
    assert "HTTP/1.1 200" in resp
    assert recorded[0]["headers"]["x-api-key"] == "sk-ant-real"
    assert recorded[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in recorded[0]["headers"]
