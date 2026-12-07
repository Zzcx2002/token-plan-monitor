from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import requests

from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.metered.models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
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


def _dispatch_via_socketpair(proxy: MeteredLocalProxy, raw_http: bytes) -> str:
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
    )
    ssrf_proxy.update_routes((cfg_compat,), {})
    ssrf_resp = _dispatch_via_socketpair(
        ssrf_proxy,
        b"GET /p/compat/models HTTP/1.1\r\nHost: 127.0.0.1:18765\r\n\r\n",
    )
    assert "HTTP/1.1 403" in ssrf_resp


def test_proxy_chunked_request_body_and_anthropic_reasoning_sse(monkeypatch):
    import token_plan_monitor.metered.proxy as proxy_mod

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
    cfg = MeteredAccountConfig(account_id="mm", provider="xiaomi_mimo", label="MiMo")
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
    monkeypatch.setattr(proxy_mod, "MAX_REQUEST_BODY_BYTES", 10)
    too_big = (
        b"POST /p/mm/anthropic/v1/messages HTTP/1.1\r\n"
        b"Host: 127.0.0.1:18765\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
        b"f\r\n123456789012345\r\n0\r\n\r\n"
    )
    resp_413 = _dispatch_via_socketpair(proxy, too_big)
    assert "HTTP/1.1 413" in resp_413


def test_proxy_fail_closed_auth_volc_route_responses_api_and_stream_errors(monkeypatch):
    import token_plan_monitor.metered.proxy as proxy_mod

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
    volc_cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="Volc")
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

    # 3. Non-stream overflow clears buffer instead of truncating mid-JSON
    monkeypatch.setattr(proxy_mod, "MAX_NON_STREAM_CAPTURE_BYTES", 20)
    ov_events: list[MeteredLedgerEvent] = []
    proxy_ov = MeteredLocalProxy(
        on_event=ov_events.append,
        session_factory=lambda: _FakeUpstreamSession(
            [b'{"model":"deepseek-chat",', b'"usage":{"prompt_tokens":1,"completion_tokens":1}}'],
            "application/json",
            [],
        ),
    )
    proxy_ov.update_routes((MeteredAccountConfig(account_id="ds2", provider="deepseek", label="DS2"),), {})
    ov_resp = _dispatch_via_socketpair(
        proxy_ov,
        b"POST /p/ds2/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in ov_resp
    assert ov_events == []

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
    proxy_err.update_routes((MeteredAccountConfig(account_id="ds3", provider="deepseek", label="DS3"),), {})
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

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        free_port = sock.getsockname()[1]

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
            ),
        ),
        {},
    )
    port = proxy.start(MeteredProxyConfig(port=free_port))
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
