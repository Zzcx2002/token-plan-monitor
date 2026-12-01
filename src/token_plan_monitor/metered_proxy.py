"""Local loopback HTTP metering proxy (127.0.0.1 only, zero content logging).

Streams OpenAI and Anthropic compatible requests to validated HTTPS upstreams
with ``allow_redirects=False`` and extracts only ``model`` and ``usage`` token
counts from non-streaming JSON or SSE streams. Prompt and response bodies are
never written to disk or logs.
"""
from __future__ import annotations

import hmac
import http.server
import json
import logging
import socket
import socketserver
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

import requests

from .metered_models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredProxyConfig,
    TokenUsageBreakdown,
)
from .metered_pricing import ModelPriceRule, estimate_cost
from .metered_providers import resolve_account_upstream_url, validate_resolved_host
from .models import ConfigurationError

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
MAX_NON_STREAM_CAPTURE_BYTES = 2 * 1024 * 1024
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "accept-encoding",
        "content-encoding",
        "x-tpm-proxy-token",
    }
)


class _ProxyHttpError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _has_unsafe_path(rest: str) -> bool:
    decoded = unquote(unquote(rest))
    for candidate in (rest, decoded):
        if "\\" in candidate or "\x00" in candidate:
            return True
        if any(ord(ch) < 32 for ch in candidate):
            return True
        if any(seg in ("..", ".") for seg in candidate.split("/") if seg):
            return True
    return False


def _is_allowed_loopback_host(host_header: str | None) -> bool:
    if not host_header or not host_header.strip():
        return False
    raw = host_header.strip()
    if "@" in raw:
        return False
    try:
        parsed = urlsplit(f"http://{raw}")
    except ValueError:
        return False
    return parsed.hostname in ("127.0.0.1", "localhost", "::1")


def _extract_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        tok = parts[1].strip()
        return tok or None
    return None


def _read_chunked_body(rfile: Any, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> bytes:
    """Decode an HTTP/1.1 Transfer-Encoding: chunked request body up to max_bytes."""
    out = bytearray()
    while True:
        size_line = rfile.readline(65536)
        if not size_line:
            raise _ProxyHttpError(400, "Truncated chunked header")
        if not size_line.endswith(b"\n"):
            raise _ProxyHttpError(400, "Oversized chunked header line")
        raw_size = size_line.rstrip(b"\r\n").split(b";", 1)[0].strip()
        if not raw_size:
            raise _ProxyHttpError(400, "Empty chunked size")
        try:
            chunk_size = int(raw_size, 16)
        except ValueError as exc:
            raise _ProxyHttpError(400, "Invalid chunked size") from exc
        if chunk_size < 0:
            raise _ProxyHttpError(400, "Invalid negative chunk size")
        if chunk_size == 0:
            while True:
                trailer = rfile.readline(65536)
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
                if not trailer.endswith(b"\n"):
                    raise _ProxyHttpError(400, "Oversized chunked trailer")
            return bytes(out)
        if len(out) + chunk_size > max_bytes:
            raise _ProxyHttpError(413, "Request body too large")
        chunk_data = rfile.read(chunk_size)
        if len(chunk_data) != chunk_size:
            raise _ProxyHttpError(400, "Truncated chunked body")
        out.extend(chunk_data)
        crlf = rfile.readline(4)
        if crlf not in (b"\r\n", b"\n"):
            raise _ProxyHttpError(400, "Invalid chunk terminator")


@dataclass(frozen=True)
class ProxyAccountRoute:
    config: MeteredAccountConfig
    upstream_url: str
    anthropic_upstream_url: str
    api_key: str | None = None


def parse_proxy_route_path(raw_path: str) -> tuple[str, str, str] | None:
    """Parse ``/p/<account_id>/<rest_path>?query`` -> ``(account_id, rest_path, query)``."""
    parts = urlsplit(raw_path)
    path = parts.path
    if not path.startswith("/p/"):
        return None
    tail = path[3:]
    if "/" in tail:
        account_id, rest = tail.split("/", 1)
    else:
        account_id, rest = tail, ""
    if not account_id or _has_unsafe_path(account_id):
        return None
    if _has_unsafe_path(rest):
        return None
    return account_id, rest, parts.query


def resolve_target_url(route: ProxyAccountRoute, rest_path: str, query: str) -> str:
    """Build final upstream HTTPS URL from validated account base + request subpath."""
    clean_rest = rest_path.lstrip("/")
    if _has_unsafe_path(clean_rest):
        raise ConfigurationError("代理请求路径包含非法片段")
    if clean_rest.startswith("anthropic/"):
        base = route.anthropic_upstream_url or route.upstream_url
        clean_rest = clean_rest[len("anthropic/"):]
    elif clean_rest == "anthropic":
        base = route.anthropic_upstream_url or route.upstream_url
        clean_rest = ""
    else:
        base = route.upstream_url

    # Avoid doubling /v1 when client already sends /v1/chat/completions onto a .../v1 base
    if base.endswith("/v1") and (clean_rest == "v1" or clean_rest.startswith("v1/")):
        clean_rest = clean_rest[3:] if clean_rest.startswith("v1/") else ""
    url = f"{base}/{clean_rest}" if clean_rest else base
    if query:
        url = f"{url}?{query}"

    base_parts = urlsplit(base)
    final_parts = urlsplit(url)
    if (
        final_parts.scheme != "https"
        or final_parts.scheme != base_parts.scheme
        or final_parts.netloc != base_parts.netloc
    ):
        raise ConfigurationError("代理目标地址与上游域名不一致")
    return url


def _maybe_inject_stream_usage(body: bytes, rest_path: str) -> tuple[bytes, str | None, bool]:
    """Return ``(forward_body, request_model, is_stream)`` without storing prompt text."""
    if not body:
        return body, None, False
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body, None, False
    if not isinstance(payload, dict):
        return body, None, False

    model = payload.get("model")
    req_model = str(model).strip() if isinstance(model, str) and model.strip() else None
    is_stream = bool(payload.get("stream", False))

    if (
        is_stream
        and "anthropic" not in rest_path
        and "messages" not in rest_path
        and "stream_options" not in payload
    ):
        payload["stream_options"] = {"include_usage": True}
        try:
            updated = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            return updated, req_model, True
        except (TypeError, ValueError):
            return body, req_model, True
    return body, req_model, is_stream


def extract_usage_from_payload(payload: Any) -> tuple[str | None, TokenUsageBreakdown | None]:
    """Extract normalized ``(model, TokenUsageBreakdown)`` from an OpenAI or Anthropic JSON dict."""
    if not isinstance(payload, dict):
        return None, None
    model = payload.get("model")
    model_str = str(model).strip() if isinstance(model, str) and model.strip() else None

    # Anthropic message_start embeds usage inside payload["message"]
    msg = payload.get("message")
    if isinstance(msg, dict):
        if not model_str and isinstance(msg.get("model"), str):
            model_str = msg["model"].strip()
        usage_obj = msg.get("usage")
    else:
        usage_obj = payload.get("usage")

    if not isinstance(usage_obj, dict):
        return model_str, None

    # OpenAI / DeepSeek / Volcengine / MiMo style
    if "prompt_tokens" in usage_obj or "completion_tokens" in usage_obj:
        prompt_tokens = _non_neg(usage_obj.get("prompt_tokens", 0))
        completion_tokens = _non_neg(usage_obj.get("completion_tokens", 0))

        cached = _non_neg(usage_obj.get("prompt_cache_hit_tokens", 0))
        details = usage_obj.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = max(cached, _non_neg(details.get("cached_tokens", 0)))

        # OpenAI/DeepSeek report cached_tokens inside prompt_tokens; subtract so input_tokens = uncached input
        uncached_input = max(0, prompt_tokens - cached) if cached <= prompt_tokens else prompt_tokens
        if "prompt_cache_miss_tokens" in usage_obj:
            uncached_input = _non_neg(usage_obj.get("prompt_cache_miss_tokens", uncached_input))

        reasoning = 0
        comp_details = usage_obj.get("completion_tokens_details")
        if isinstance(comp_details, dict):
            reasoning = _non_neg(comp_details.get("reasoning_tokens", 0))

        return model_str, TokenUsageBreakdown(
            input_tokens=uncached_input,
            output_tokens=completion_tokens,
            cache_read_tokens=cached,
            cache_write_tokens=0,
            reasoning_tokens=reasoning,
            requests=1,
        )

    # Anthropic style (input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens)
    if "input_tokens" in usage_obj or "output_tokens" in usage_obj:
        return model_str, TokenUsageBreakdown(
            input_tokens=_non_neg(usage_obj.get("input_tokens", 0)),
            output_tokens=_non_neg(usage_obj.get("output_tokens", 0)),
            cache_read_tokens=_non_neg(usage_obj.get("cache_read_input_tokens", 0)),
            cache_write_tokens=_non_neg(usage_obj.get("cache_creation_input_tokens", 0)),
            reasoning_tokens=_non_neg(usage_obj.get("thinking_tokens", 0)),
            requests=1,
        )

    return model_str, None


class _SSEUsageAccumulator:
    """Incrementally captures final token usage from OpenAI or Anthropic SSE data lines."""

    def __init__(self, fallback_model: str | None = None) -> None:
        self.model: str | None = fallback_model
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.reasoning_tokens = 0
        self.has_usage = False
        self._buf = bytearray()

    def feed_bytes(self, chunk: bytes) -> None:
        self._buf.extend(chunk)
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                if len(self._buf) > 512 * 1024:
                    # Drop oversized non-JSON line buffers safely
                    self._buf.clear()
                break
            line_bytes = bytes(self._buf[:idx]).rstrip(b"\r")
            del self._buf[: idx + 1]
            self._process_line(line_bytes)

    def finish(self) -> tuple[str | None, TokenUsageBreakdown | None]:
        if self._buf:
            self._process_line(bytes(self._buf).rstrip(b"\r"))
            self._buf.clear()
        if not self.has_usage:
            return self.model, None
        return self.model, TokenUsageBreakdown(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            reasoning_tokens=self.reasoning_tokens,
            requests=1,
        )

    def _process_line(self, raw: bytes) -> None:
        if not raw.startswith(b"data:"):
            return
        data_part = raw[5:].strip()
        if not data_part or data_part == b"[DONE]":
            return
        try:
            obj = json.loads(data_part.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        model_str, usage = extract_usage_from_payload(obj)
        if model_str:
            self.model = model_str
        if usage is None:
            return
        self.has_usage = True
        # Anthropic sends input/cache tokens in message_start and final output_tokens in message_delta
        if obj.get("type") == "message_start":
            self.input_tokens = usage.input_tokens
            self.cache_read_tokens = usage.cache_read_tokens
            self.cache_write_tokens = usage.cache_write_tokens
            if usage.output_tokens:
                self.output_tokens = usage.output_tokens
            if usage.reasoning_tokens:
                self.reasoning_tokens = usage.reasoning_tokens
        elif obj.get("type") == "message_delta":
            if usage.output_tokens:
                self.output_tokens = usage.output_tokens
            if usage.input_tokens:
                self.input_tokens = usage.input_tokens
            if usage.cache_read_tokens:
                self.cache_read_tokens = usage.cache_read_tokens
            if usage.cache_write_tokens:
                self.cache_write_tokens = usage.cache_write_tokens
            if usage.reasoning_tokens:
                self.reasoning_tokens = usage.reasoning_tokens
        else:
            # OpenAI / DeepSeek final usage chunk contains complete counts
            self.input_tokens = usage.input_tokens
            self.output_tokens = usage.output_tokens
            self.cache_read_tokens = usage.cache_read_tokens
            self.cache_write_tokens = usage.cache_write_tokens
            self.reasoning_tokens = usage.reasoning_tokens


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MeteredLocalProxy:
    """Managed 127.0.0.1 HTTP proxy server for real-time metered token accounting."""

    def __init__(
        self,
        *,
        on_event: Callable[[MeteredLedgerEvent], None],
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
        clock: Callable[[], datetime] | None = None,
        session_factory: Callable[[], requests.Session] | None = None,
        proxy_token: str | None = None,
        dns_resolver: Callable[..., Any] | None = None,
    ) -> None:
        self._on_event = on_event
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._clock = clock or (lambda: datetime.now(UTC))
        self._uses_custom_session = session_factory is not None
        self._session_factory = session_factory or requests.Session
        self._dns_resolver = dns_resolver

        self._lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._proxy_token: str | None = (proxy_token or "").strip() or None
        self._routes: dict[str, ProxyAccountRoute] = {}
        self._config = MeteredProxyConfig()
        self._server: _ThreadedHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._bound_port: int | None = None

    @property
    def proxy_token(self) -> str | None:
        with self._lock:
            return self._proxy_token

    def set_proxy_token(self, token: str | None) -> None:
        with self._lock:
            self._proxy_token = (token or "").strip() or None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        with self._lock:
            return self._bound_port or self._config.port

    def update_routes(
        self,
        accounts: tuple[MeteredAccountConfig, ...],
        secrets: dict[str, str | None],
    ) -> None:
        routes: dict[str, ProxyAccountRoute] = {}
        for acct in accounts:
            if not acct.enabled:
                continue
            try:
                upstream = resolve_account_upstream_url(acct.provider, acct.base_url, anthropic=False)
            except ConfigurationError:
                continue
            try:
                anthropic_up = resolve_account_upstream_url(acct.provider, acct.base_url, anthropic=True)
            except ConfigurationError:
                anthropic_up = upstream
            routes[acct.account_id] = ProxyAccountRoute(
                config=acct,
                upstream_url=upstream,
                anthropic_upstream_url=anthropic_up,
                api_key=secrets.get(acct.account_id),
            )
        with self._lock:
            self._routes = routes

    def get_route(self, account_id: str) -> ProxyAccountRoute | None:
        with self._lock:
            return self._routes.get(account_id)

    def _make_handler_class(self):
        proxy_owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Never log paths/headers/bodies to stdout or stderr
                return

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

            def _handle(self, method: str) -> None:
                if not _is_allowed_loopback_host(self.headers.get("Host")):
                    self._send_json_error(403, "Forbidden Host header")
                    return
                if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
                    self._send_json_error(403, "Browser cross-origin requests are forbidden")
                    return

                parsed = parse_proxy_route_path(self.path)
                if parsed is None:
                    self._send_json_error(404, "Invalid metered proxy route; expected /p/<account_id>/...")
                    return
                account_id, rest_path, query = parsed
                route = proxy_owner.get_route(account_id)
                if route is None:
                    self._send_json_error(404, f"Unknown or disabled metered account: {account_id}")
                    return
                try:
                    target_url = resolve_target_url(route, rest_path, query)
                except ConfigurationError as exc:
                    self._send_json_error(400, exc.message)
                    return

                if route.config.proxy_inject_key:
                    expected_token = proxy_owner.proxy_token
                    if expected_token:
                        candidates = [
                            self.headers.get("X-TPM-Proxy-Token"),
                            self.headers.get("x-api-key"),
                            _extract_bearer_token(self.headers.get("Authorization")),
                        ]
                        matched = any(
                            isinstance(cand, str) and cand.strip() and hmac.compare_digest(cand.strip(), expected_token)
                            for cand in candidates
                        )
                        if not matched:
                            self._send_json_error(401, "Missing or invalid local proxy token")
                            return
                    if not route.api_key:
                        self._send_json_error(503, "Account API key not configured for proxy key injection")
                        return

                if proxy_owner._dns_resolver is not None or not proxy_owner._uses_custom_session:
                    try:
                        validate_resolved_host(
                            urlsplit(target_url).hostname or "",
                            resolver=proxy_owner._dns_resolver or socket.getaddrinfo,
                        )
                    except ConfigurationError as exc:
                        self._send_json_error(403, exc.message)
                        return

                transfer_encoding = (self.headers.get("Transfer-Encoding") or "").lower()
                raw_len = self.headers.get("Content-Length")
                body = b""
                if "chunked" in transfer_encoding:
                    try:
                        body = _read_chunked_body(self.rfile, MAX_REQUEST_BODY_BYTES)
                    except _ProxyHttpError as exc:
                        self._send_json_error(exc.status_code, exc.message)
                        return
                elif raw_len is not None:
                    try:
                        content_len = int(raw_len)
                    except ValueError:
                        self._send_json_error(400, "Invalid Content-Length")
                        return
                    if content_len < 0 or content_len > MAX_REQUEST_BODY_BYTES:
                        self._send_json_error(413, "Request body too large")
                        return
                    if content_len > 0:
                        body = self.rfile.read(content_len)

                req_model = None
                is_stream = False
                with proxy_owner._lock:
                    inject_stream = proxy_owner._config.inject_stream_usage
                if method == "POST" and inject_stream:
                    body, req_model, is_stream = _maybe_inject_stream_usage(body, rest_path)
                elif method == "POST" and body:
                    _, req_model, is_stream = _maybe_inject_stream_usage(body, rest_path)

                fwd_headers = {
                    k: v
                    for k, v in self.headers.items()
                    if k.lower() not in _HOP_BY_HOP_HEADERS
                }
                fwd_headers["Accept-Encoding"] = "identity"
                if route.config.proxy_inject_key and route.api_key:
                    has_x_api_key = "x-api-key" in {k.lower() for k in fwd_headers}
                    if "anthropic" in rest_path or has_x_api_key:
                        fwd_headers = {
                            k: v for k, v in fwd_headers.items()
                            if k.lower() not in ("x-api-key", "authorization")
                        }
                        fwd_headers["x-api-key"] = route.api_key
                    else:
                        fwd_headers = {
                            k: v for k, v in fwd_headers.items()
                            if k.lower() != "authorization"
                        }
                        fwd_headers["Authorization"] = f"Bearer {route.api_key}"

                started = time.monotonic()
                session = proxy_owner._session_factory()
                try:
                    resp = session.request(
                        method=method,
                        url=target_url,
                        headers=fwd_headers,
                        data=body if body else None,
                        stream=True,
                        verify=True,
                        allow_redirects=False,
                        timeout=(10.0, 300.0),
                    )
                except requests.RequestException as exc:
                    session.close()
                    self._send_json_error(502, f"Upstream connection error: {type(exc).__name__}")
                    return

                try:
                    content_type = (resp.headers.get("Content-Type") or "").lower()
                    sse_mode = is_stream or "text/event-stream" in content_type

                    self.send_response(resp.status_code)
                    for k, v in resp.headers.items():
                        kl = k.lower()
                        if kl in _HOP_BY_HOP_HEADERS:
                            continue
                        self.send_header(k, v)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True

                    sse_acc = _SSEUsageAccumulator(fallback_model=req_model) if sse_mode else None
                    non_stream_buf = bytearray()

                    for chunk in resp.iter_content(chunk_size=8192):
                        if not chunk:
                            continue
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        if sse_acc is not None:
                            sse_acc.feed_bytes(chunk)
                        elif len(non_stream_buf) + len(chunk) <= MAX_NON_STREAM_CAPTURE_BYTES:
                            non_stream_buf.extend(chunk)

                    latency_ms = int((time.monotonic() - started) * 1000)
                    final_model = req_model
                    usage: TokenUsageBreakdown | None = None
                    if sse_acc is not None:
                        final_model, usage = sse_acc.finish()
                    elif non_stream_buf:
                        try:
                            parsed_resp = json.loads(non_stream_buf.decode("utf-8"))
                            parsed_model, usage = extract_usage_from_payload(parsed_resp)
                            if parsed_model:
                                final_model = parsed_model
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            usage = None

                    if usage is not None and 200 <= resp.status_code < 300:
                        proxy_owner._emit_event(
                            route=route,
                            model=final_model or "unknown",
                            usage=usage,
                            status_code=resp.status_code,
                            latency_ms=latency_ms,
                        )
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    resp.close()
                    session.close()

            def _send_json_error(self, code: int, message: str) -> None:
                payload = json.dumps({"error": {"message": message, "code": code}}).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(payload)
                self.close_connection = True

        return Handler

    def start(self, config: MeteredProxyConfig) -> int:
        with self._lifecycle_lock:
            with self._lock:
                if self._server is not None and self._config.port == config.port:
                    self._config = config
                    return self.port
            self.stop()
            handler_cls = self._make_handler_class()
            server = _ThreadedHTTPServer((PROXY_BIND_HOST, config.port), handler_cls)
            actual_port = int(server.server_address[1])
            thread = threading.Thread(
                target=server.serve_forever,
                name="metered-local-proxy",
                daemon=True,
            )
            with self._lock:
                self._config = config
                self._server = server
                self._bound_port = actual_port
                self._thread = thread
            thread.start()
            return actual_port

    def stop(self) -> None:
        with self._lifecycle_lock:
            with self._lock:
                server = self._server
                thread = self._thread
                self._server = None
                self._thread = None
                self._bound_port = None
            if server is not None:
                try:
                    server.shutdown()
                except Exception:
                    pass
                try:
                    server.server_close()
                except Exception:
                    pass
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)

    def _emit_event(
        self,
        *,
        route: ProxyAccountRoute,
        model: str,
        usage: TokenUsageBreakdown,
        status_code: int,
        latency_ms: int,
    ) -> None:
        now = self._clock()
        overrides = self._pricing_overrides()
        est = estimate_cost(
            route.config.provider,
            model,
            usage,
            now,
            overrides=overrides,
            fallback_currency=route.config.currency,
        )
        event = MeteredLedgerEvent(
            event_id=f"px-{uuid.uuid4().hex[:16]}",
            timestamp=now,
            account_id=route.config.account_id,
            provider=route.config.provider,
            model=model,
            usage=usage,
            estimated_cost=est.cost,
            cache_saved_cost=est.cache_saved,
            currency=est.currency,
            pricing_rule_id=est.rule_id,
            status_code=status_code,
            latency_ms=latency_ms,
            source="local_proxy",
        )
        try:
            self._on_event(event)
        except Exception:
            logger.exception("Failed delivering metered proxy event")


def _non_neg(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
