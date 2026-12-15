"""Tests for Wave 4A: metered proxy HTTPS_PROXY loop guard, DNS cache, memory, and SSE/Anthropic fixes."""
from __future__ import annotations

import socket
import time
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
import requests

from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredPreferences,
)
from token_plan_monitor.metered.proxy import MeteredLocalProxy
from token_plan_monitor.metered.proxy_handler import _ProxyRequestHandler
from token_plan_monitor.metered.proxy_parser import (
    MAX_FULL_JSON_PARSE_BYTES,
    ProxyAccountRoute,
    _extract_request_metadata,
    _maybe_inject_stream_usage,
    _SSEUsageAccumulator,
    extract_usage_from_payload,
    resolve_target_url,
)
from token_plan_monitor.metered.proxy_transport import (
    _TTLDnsCache,
    resolve_safe_env_proxies,
)
from token_plan_monitor.metered.settings_rules import (
    MeteredSettingsFormInput,
    save_metered_settings_form,
)


def _dispatch_via_socketpair(proxy: MeteredLocalProxy, raw_http: bytes) -> str:
    """Invoke ``_ProxyRequestHandler`` directly over an in-memory socketpair."""
    srv_sock, cli_sock = socket.socketpair()
    cli_sock.settimeout(3.0)
    srv_sock.settimeout(3.0)
    handler_cls = proxy._make_handler_class()
    try:
        cli_sock.sendall(raw_http)
        cli_sock.shutdown(socket.SHUT_WR)
        handler_cls(srv_sock, ("127.0.0.1", 55555), proxy)
        try:
            srv_sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        srv_sock.close()
        chunks: list[bytes] = []
        while True:
            data = cli_sock.recv(65536)
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks).decode("utf-8", errors="replace")
    finally:
        for sock in (cli_sock, srv_sock):
            try:
                sock.close()
            except OSError:
                pass


class _DummyStorage:
    def __init__(self, prefs: MeteredPreferences | None = None) -> None:
        self.prefs = prefs or MeteredPreferences()

    def load_metered_preferences(self) -> MeteredPreferences:
        return self.prefs

    def save_metered_preferences(self, prefs: MeteredPreferences) -> None:
        self.prefs = prefs

    def load_metered_secret(self, account_id: str, key: str) -> str | None:
        return None

    def save_metered_secret(self, account_id: str, key: str, value: str) -> None:
        pass


def test_metered_preferences_proxy_respect_env_proxy_roundtrip_and_settings():
    default_prefs = MeteredPreferences.from_dict({})
    assert default_prefs.proxy_respect_env_proxy is True
    assert default_prefs.to_dict()["proxy_respect_env_proxy"] is True

    disabled_prefs = MeteredPreferences.from_dict({"proxy_respect_env_proxy": False})
    assert disabled_prefs.proxy_respect_env_proxy is False
    assert disabled_prefs.to_dict()["proxy_respect_env_proxy"] is False

    invalid_prefs = MeteredPreferences.from_dict({"proxy_respect_env_proxy": "nope"})
    assert invalid_prefs.proxy_respect_env_proxy is True

    with pytest.raises(ConfigurationError):
        MeteredPreferences(proxy_respect_env_proxy="yes")  # type: ignore[arg-type]

    storage = _DummyStorage(prefs=MeteredPreferences(proxy_respect_env_proxy=False))
    form_preserve = MeteredSettingsFormInput(
        proxy_enabled=True,
        proxy_port="18765",
        inject_stream_usage=True,
        log_enabled=False,
        log_claude=False,
        log_codex=False,
        log_antigravity=False,
        fx_enabled=False,
        fx_usd="7.25",
        alert_enabled=True,
        account_form=None,
        creating_new=False,
        selected_id=None,
        has_entered_secret=False,
        reuse_checked=False,
    )
    saved_prefs, _ = save_metered_settings_form(form_preserve, storage=storage)
    assert saved_prefs.proxy_respect_env_proxy is False

    form_enable = MeteredSettingsFormInput(
        proxy_enabled=True,
        proxy_port="18765",
        inject_stream_usage=True,
        log_enabled=False,
        log_claude=False,
        log_codex=False,
        log_antigravity=False,
        fx_enabled=False,
        fx_usd="7.25",
        alert_enabled=True,
        account_form=None,
        creating_new=False,
        selected_id=None,
        has_entered_secret=False,
        reuse_checked=False,
        proxy_respect_env_proxy=True,
    )
    saved_prefs2, _ = save_metered_settings_form(form_enable, storage=storage)
    assert saved_prefs2.proxy_respect_env_proxy is True


def test_resolve_safe_env_proxies_loop_guard_and_loopback_target(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:18765")
    monkeypatch.setenv("HTTP_PROXY", "http://corp-proxy.internal:8080")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    # Own loopback port is stripped, corporate proxy for other scheme remains
    safe = resolve_safe_env_proxies(
        "https://api.deepseek.com/v1/chat/completions",
        listen_port=18765,
        respect_env_proxy=True,
    )
    assert "https" not in safe
    assert safe.get("http") == "http://corp-proxy.internal:8080"

    # Disabled -> always empty
    assert (
        resolve_safe_env_proxies(
            "https://api.deepseek.com/v1/chat/completions",
            listen_port=18765,
            respect_env_proxy=False,
        )
        == {}
    )

    # Loopback target -> always empty
    assert (
        resolve_safe_env_proxies(
            "https://127.0.0.1:9000/v1/chat/completions",
            listen_port=18765,
            respect_env_proxy=True,
        )
        == {}
    )


def test_proxy_passes_safe_env_proxies_and_strips_self_loop(monkeypatch: pytest.MonkeyPatch):
    captured_kwargs: list[dict[str, object]] = []

    class _FakeResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size: int = 8192):
            yield b'{"id":"1","model":"deepseek-chat","usage":{"prompt_tokens":10,"completion_tokens":5}}'

        def close(self):
            pass

    class _FakeSession:
        trust_env = False

        def request(self, **kwargs):
            captured_kwargs.append(kwargs)
            return _FakeResp()

        def close(self):
            pass

    events: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=events.append,
        clock=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        session_factory=_FakeSession,
        respect_env_proxy=True,
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="ds1",
                provider="deepseek",
                label="DS1",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    raw_req = b"POST /p/ds1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}"

    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy.example.com:8443")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    resp_text = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in resp_text
    assert captured_kwargs[-1]["proxies"] == {"https": "http://corp-proxy.example.com:8443"}

    # Self-loopback proxy on proxy.port (8765 default) must be stripped
    monkeypatch.setenv("HTTPS_PROXY", f"http://localhost:{proxy.port}")
    resp_text2 = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in resp_text2
    assert "proxies" not in captured_kwargs[-1]


def test_dns_cache_ttl_bounded_and_ssrf_validated():
    cache = _TTLDnsCache(ttl_seconds=0.1, max_entries=2)
    cache.put("a.example.com", ["93.184.216.34"])
    cache.put("b.example.com", ["93.184.216.35"])
    cache.put("c.example.com", ["93.184.216.36"])
    assert cache.get("a.example.com") is None  # evicted due to max_entries=2
    assert cache.get("c.example.com") == ["93.184.216.36"]
    time.sleep(0.12)
    assert cache.get("c.example.com") is None  # expired

    dns_calls = 0

    def _counting_resolver(host, port, type=0):
        nonlocal dns_calls
        dns_calls += 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    class _FakeResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}

        def iter_content(self, chunk_size: int = 8192):
            yield b'{"model":"deepseek-chat","usage":{"prompt_tokens":1,"completion_tokens":1}}'

        def close(self):
            pass

    class _FakeSession:
        def request(self, **_kw):
            return _FakeResp()

        def close(self):
            pass

    proxy = MeteredLocalProxy(
        on_event=lambda _ev: None,
        session_factory=_FakeSession,
        dns_resolver=_counting_resolver,
        respect_env_proxy=False,
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="ds_dns",
                provider="deepseek",
                label="DS",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    raw_req = b"POST /p/ds_dns/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}"
    assert "HTTP/1.1 200" in _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 200" in _dispatch_via_socketpair(proxy, raw_req)
    assert dns_calls == 1

    # Poisoned private IP in cache is still rejected by SSRF guard
    proxy._dns_cache.put("api.deepseek.com", ["127.0.0.1"])
    ssrf_resp = _dispatch_via_socketpair(proxy, raw_req)
    assert "HTTP/1.1 403" in ssrf_resp


def test_oversized_request_body_skips_full_json_parse_and_inject():
    pad = b"x" * (MAX_FULL_JSON_PARSE_BYTES + 1024)
    body = b'{"model":"gpt-4o","messages":[{"role":"user","content":"' + pad + b'"}],"stream":true}'

    with patch("token_plan_monitor.metered.proxy_parser.json.loads", side_effect=AssertionError("should not json.loads")):
        out_body, model, is_stream = _maybe_inject_stream_usage(body, "v1/chat/completions")
        assert out_body is body
        assert model == "gpt-4o"
        assert is_stream is True

        meta_model, meta_stream = _extract_request_metadata(body)
        assert meta_model == "gpt-4o"
        assert meta_stream is True


def test_resolve_target_url_routes_anthropic_protocol():
    acct = MeteredAccountConfig(
        account_id="volc1",
        provider="deepseek",
        label="Volc",
        allow_unauthenticated_passthrough=True,
    )
    route = ProxyAccountRoute(
        config=acct,
        upstream_url="https://ark.cn-beijing.volces.com/api/v3",
        anthropic_upstream_url="https://ark.cn-beijing.volces.com/api/compatible",
    )
    assert (
        resolve_target_url(route, "anthropic/v1/messages", "")
        == "https://ark.cn-beijing.volces.com/api/compatible/v1/messages"
    )
    assert (
        resolve_target_url(route, "v1/messages", "", headers={"anthropic-version": "2023-06-01"})
        == "https://ark.cn-beijing.volces.com/api/compatible/v1/messages"
    )
    assert (
        resolve_target_url(route, "v1/chat/completions", "", headers={})
        == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    )


def test_extract_usage_fallback_and_cache_creation_no_double_count():
    # message dict without usage falls back to top-level usage
    model, usage = extract_usage_from_payload(
        {
            "type": "message_delta",
            "message": {"id": "msg_1", "model": "claude-sonnet-4"},
            "usage": {"output_tokens": 88},
        }
    )
    assert model == "claude-sonnet-4"
    assert usage is not None
    assert usage.output_tokens == 88

    # prompt_tokens_details.cache_creation_input_tokens extracted without double counting prompt_tokens
    model2, usage2 = extract_usage_from_payload(
        {
            "model": "doubao-pro",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 100,
                "prompt_tokens_details": {
                    "cached_tokens": 200,
                    "cache_creation_input_tokens": 300,
                },
            },
        }
    )
    assert model2 == "doubao-pro"
    assert usage2 is not None
    assert usage2.input_tokens == 500
    assert usage2.cache_read_tokens == 200
    assert usage2.cache_write_tokens == 300
    assert usage2.total_tokens == 1100


def test_sse_accumulator_zero_overwrite_oversized_line_and_aborted_anthropic():
    # Trailing all-zero usage chunk does not overwrite non-zero usage
    acc = _SSEUsageAccumulator(fallback_model="deepseek-chat")
    acc.feed_bytes(b'data: {"usage":{"prompt_tokens":120,"completion_tokens":45}}\n\n')
    acc.feed_bytes(b'data: {"usage":{"prompt_tokens":0,"completion_tokens":0}}\n\n')
    _, usage = acc.finish()
    assert usage is not None
    assert usage.input_tokens == 120
    assert usage.output_tokens == 45

    # Oversized SSE data line (>512 KB) preserves data: framing semantics
    acc_big = _SSEUsageAccumulator()
    big_pad = b"a" * (600 * 1024)
    acc_big.feed_bytes(b'data: {"text":"' + big_pad)
    acc_big.feed_bytes(b'","model":"gpt-4o","usage":{"prompt_tokens":300,"completion_tokens":20}}\n\n')
    acc_big.feed_bytes(b": " + big_pad + b"\n")  # oversized non-data comment ignored
    acc_big.feed_bytes(b"data: [DONE]\n\n")
    model_big, usage_big = acc_big.finish()
    assert model_big == "gpt-4o"
    assert usage_big is not None
    assert usage_big.input_tokens == 300
    assert usage_big.output_tokens == 20

    # Aborted Anthropic stream (message_start only, interrupted before message_delta)
    class _AbortedAnthropicResp:
        status_code = 200
        headers = {"Content-Type": "text/event-stream"}

        def iter_content(self, chunk_size: int = 1024):
            yield b'data: {"type":"message_start","message":{"model":"claude-sonnet-4","usage":{"input_tokens":150,"output_tokens":1}}}\n\n'
            raise requests.exceptions.ChunkedEncodingError("upstream aborted")

        def close(self):
            pass

    class _AbortedSession:
        def request(self, **_kw):
            return _AbortedAnthropicResp()

        def close(self):
            pass

    emitted: list[MeteredLedgerEvent] = []
    proxy = MeteredLocalProxy(
        on_event=emitted.append,
        session_factory=_AbortedSession,
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="ant1",
                provider="deepseek",
                label="Ant",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    _dispatch_via_socketpair(
        proxy,
        b"POST /p/ant1/v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert emitted == []
    assert proxy.diagnostics["aborted_stream"] == 1


def test_init_decoder_failure_logs_debug(caplog: pytest.LogCaptureFixture):
    class _BadRaw:
        _decoder = None

        def _init_decoder(self):
            raise RuntimeError("broken decoder")

    class _FakeResp:
        headers = {"Content-Encoding": "gzip"}
        raw = _BadRaw()

    with caplog.at_level("DEBUG", logger="token_plan_monitor.metered.proxy_handler"):
        assert _ProxyRequestHandler._should_strip_content_encoding(_FakeResp()) is True  # type: ignore[arg-type]
    assert "Failed to initialize response decoder" in caplog.text


def test_r1_env_proxy_invalid_port_and_skip_local_dns(monkeypatch: pytest.MonkeyPatch):
    from token_plan_monitor.metered.proxy_transport import _is_loopback_proxy_url, resolve_safe_env_proxies

    assert _is_loopback_proxy_url("http://127.0.0.1:notaport", 18765) is False

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.corp.example:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.corp.example:8080")
    monkeypatch.setenv("NO_PROXY", "example.com")
    assert resolve_safe_env_proxies("https://api.example.com/v1", listen_port=18765, respect_env_proxy=True) == {}

    monkeypatch.delenv("NO_PROXY", raising=False)
    dns_calls: list[str] = []
    monkeypatch.setattr(
        "token_plan_monitor.metered.proxy_handler.validate_resolved_host",
        lambda host, **_kw: dns_calls.append(host) or ["93.184.216.34"],
    )

    class _OkResp:
        status_code = 200
        headers = {"Content-Type": "application/json"}
        content = b'{"ok":true}'

        def close(self):
            pass

    proxy = MeteredLocalProxy(
        on_event=lambda _e: None,
        session_factory=lambda: type("_S", (), {"request": lambda *_a, **_kw: _OkResp(), "close": lambda *_a: None})(),
    )
    proxy._uses_custom_session = False
    monkeypatch.setattr(
        "token_plan_monitor.metered.proxy_handler._is_forbidden_host",
        lambda host: host == "blocked.example.com",
    )
    proxy.update_routes(
        (
            MeteredAccountConfig(
                account_id="p1",
                provider="openai_compatible",
                label="P1",
                base_url="https://api.public.example.com",
                allow_unauthenticated_passthrough=True,
            ),
            MeteredAccountConfig(
                account_id="bad1",
                provider="openai_compatible",
                label="Bad1",
                base_url="https://blocked.example.com",
                allow_unauthenticated_passthrough=True,
            ),
        ),
        {},
    )
    raw_ok = _dispatch_via_socketpair(
        proxy,
        b"POST /p/p1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "403" not in raw_ok.splitlines()[0]
    assert dns_calls == []

    raw_bad = _dispatch_via_socketpair(
        proxy,
        b"POST /p/bad1/v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}",
    )
    assert "403" in raw_bad.splitlines()[0]
    assert dns_calls == []
