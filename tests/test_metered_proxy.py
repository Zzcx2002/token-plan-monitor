from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import requests

from token_plan_monitor.metered_models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredProxyConfig,
)
from token_plan_monitor.metered_proxy import (
    MeteredLocalProxy,
    ProxyAccountRoute,
    extract_usage_from_payload,
    parse_proxy_route_path,
    resolve_target_url,
)
from token_plan_monitor.models import ConfigurationError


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
        for c in self._chunks:
            yield c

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
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode("utf-8") + body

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
    proxy_ant.update_routes((cfg_mm,), {"mm": "sk-mm"})
    ant_body = json.dumps({"model": "claude-sonnet-4", "stream": True, "messages": []}).encode("utf-8")
    ant_req = (
        f"POST /p/mm/anthropic/v1/messages HTTP/1.1\r\n"
        f"Host: 127.0.0.1:18765\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(ant_body)}\r\n\r\n"
    ).encode("utf-8") + ant_body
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
    proxy_gzip.update_routes((cfg,), {"ds-main": "sk-injected"})
    gz_resp = _dispatch_via_socketpair(
        proxy_gzip,
        b"POST /p/ds-main/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip, br\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "HTTP/1.1 200" in gz_resp
    assert "content-encoding" not in gz_resp.lower()
    assert gzip_recorded[0]["headers"]["Accept-Encoding"] == "identity"
