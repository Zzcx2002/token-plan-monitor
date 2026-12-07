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
import queue
import socketserver
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import requests
import requests.adapters

from ..core.models import ConfigurationError
from .models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredProxyConfig,
    TokenUsageBreakdown,
)
from .pricing import ModelPriceRule, estimate_cost
from .providers import resolve_account_upstream_url, validate_resolved_host
from .proxy_parser import (
    ProxyAccountRoute,
    _extract_bearer_token,
    _has_unsafe_path,
    _is_allowed_loopback_host,
    _maybe_inject_stream_usage,
    _non_neg,
    _ProxyHttpError,
    _read_chunked_body,
    _SSEUsageAccumulator,
    extract_usage_from_payload,
    parse_proxy_route_path,
    resolve_target_url,
)

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
MAX_NON_STREAM_CAPTURE_BYTES = 2 * 1024 * 1024
MAX_CONCURRENT_REQUESTS = 64
MAX_SESSION_POOL_SIZE = 16
CLIENT_SOCKET_TIMEOUT = 60.0
_BASE_HOP_BY_HOP_HEADERS = frozenset(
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
        "x-tpm-proxy-token",
    }
)
_REQ_HOP_BY_HOP_HEADERS = _BASE_HOP_BY_HOP_HEADERS
_RESP_HOP_BY_HOP_HEADERS = _BASE_HOP_BY_HOP_HEADERS | frozenset({"content-encoding"})
_HOP_BY_HOP_HEADERS = _RESP_HOP_BY_HOP_HEADERS

__all__ = [
    "MAX_NON_STREAM_CAPTURE_BYTES",
    "MAX_REQUEST_BODY_BYTES",
    "MeteredLocalProxy",
    "ProxyAccountRoute",
    "_ProxyHttpError",
    "_SSEUsageAccumulator",
    "_extract_bearer_token",
    "_has_unsafe_path",
    "_is_allowed_loopback_host",
    "_maybe_inject_stream_usage",
    "_non_neg",
    "_read_chunked_body",
    "extract_usage_from_payload",
    "parse_proxy_route_path",
    "resolve_target_url",
]


def _build_pooled_session() -> requests.Session:
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        pool_connections=8,
        pool_maxsize=4,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"


class _ProxyRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    proxy_owner: MeteredLocalProxy

    def setup(self) -> None:
        super().setup()
        try:
            self.connection.settimeout(CLIENT_SOCKET_TIMEOUT)
        except (OSError, AttributeError):
            pass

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
        sem = self.proxy_owner._request_sem
        if not sem.acquire(blocking=False):
            self._send_json_error(503, "Too many concurrent proxy requests")
            return
        try:
            resolved = self._resolve_and_authorize()
            if resolved is None:
                return
            route, rest_path, target_url = resolved

            body = self._read_request_body()
            if body is None:
                return

            req_model = None
            is_stream = False
            with self.proxy_owner._lock:
                inject_stream = self.proxy_owner._config.inject_stream_usage
            if method == "POST" and inject_stream:
                body, req_model, is_stream = _maybe_inject_stream_usage(body, rest_path)
            elif method == "POST" and body:
                _, req_model, is_stream = _maybe_inject_stream_usage(body, rest_path)

            fwd_headers = self._build_upstream_headers(route, rest_path)
            self._forward_and_relay(method, route, target_url, fwd_headers, body, req_model, is_stream)
        finally:
            sem.release()

    def _resolve_and_authorize(self) -> tuple[ProxyAccountRoute, str, str] | None:
        if not _is_allowed_loopback_host(self.headers.get("Host")):
            self._send_json_error(403, "Forbidden Host header")
            return None
        if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
            self._send_json_error(403, "Browser cross-origin requests are forbidden")
            return None

        parsed = parse_proxy_route_path(self.path)
        if parsed is None:
            self._send_json_error(404, "Invalid metered proxy route; expected /p/<account_id>/...")
            return None
        account_id, rest_path, query = parsed
        route = self.proxy_owner.get_route(account_id)
        if route is None:
            self._send_json_error(404, f"Unknown or disabled metered account: {account_id}")
            return None
        try:
            target_url = resolve_target_url(route, rest_path, query)
        except ConfigurationError as exc:
            self._send_json_error(400, exc.message)
            return None

        if route.config.proxy_inject_key:
            expected_token = self.proxy_owner.proxy_token
            if not expected_token:
                self._send_json_error(503, "Local proxy authentication token unavailable")
                return None
            candidates = [
                self.headers.get("X-TPM-Proxy-Token"),
                self.headers.get("x-api-key"),
                _extract_bearer_token(self.headers.get("Authorization")),
            ]
            matched = any(
                isinstance(cand, str)
                and cand.strip()
                and hmac.compare_digest(cand.strip(), expected_token)
                for cand in candidates
            )
            if not matched:
                self._send_json_error(401, "Missing or invalid local proxy token")
                return None
            if not route.api_key:
                self._send_json_error(503, "Account API key not configured for proxy key injection")
                return None

        if self.proxy_owner._dns_resolver is not None or not self.proxy_owner._uses_custom_session:
            try:
                validate_resolved_host(
                    urlsplit(target_url).hostname or "",
                    resolver=self.proxy_owner._dns_resolver,
                )
            except ConfigurationError as exc:
                self._send_json_error(403, exc.message)
                return None

        return route, rest_path, target_url

    def _read_request_body(self) -> bytes | None:
        transfer_encoding = (self.headers.get("Transfer-Encoding") or "").lower()
        raw_len = self.headers.get("Content-Length")
        if "chunked" in transfer_encoding:
            try:
                return _read_chunked_body(self.rfile, MAX_REQUEST_BODY_BYTES)
            except _ProxyHttpError as exc:
                self._send_json_error(exc.status_code, exc.message)
                return None
            except OSError:
                self.close_connection = True
                return None
        if raw_len is not None:
            try:
                content_len = int(raw_len)
            except ValueError:
                self._send_json_error(400, "Invalid Content-Length")
                return None
            if content_len < 0 or content_len > MAX_REQUEST_BODY_BYTES:
                self._send_json_error(413, "Request body too large")
                return None
            if content_len > 0:
                try:
                    return self.rfile.read(content_len)
                except OSError:
                    self.close_connection = True
                    return None
        return b""

    def _build_upstream_headers(self, route: ProxyAccountRoute, rest_path: str) -> dict[str, str]:
        conn_nominated = {
            tok.strip().lower()
            for hdr in self.headers.get_all("Connection", ())
            for tok in hdr.split(",")
            if tok.strip()
        }
        skip = _REQ_HOP_BY_HOP_HEADERS | conn_nominated
        fwd_headers = {
            k: v
            for k, v in self.headers.items()
            if k.lower() not in skip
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
        return fwd_headers

    def _forward_and_relay(
        self,
        method: str,
        route: ProxyAccountRoute,
        target_url: str,
        fwd_headers: dict[str, str],
        body: bytes,
        req_model: str | None,
        is_stream: bool,
    ) -> None:
        started = time.monotonic()
        session, gen = self.proxy_owner._acquire_session()
        resp: requests.Response | None = None
        reusable = True
        try:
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
                reusable = False
                self._send_json_error(502, f"Upstream connection error: {type(exc).__name__}")
                return

            content_type = (resp.headers.get("Content-Type") or "").lower()
            sse_mode = is_stream or "text/event-stream" in content_type

            resp_conn_nominated = {
                tok.strip().lower()
                for tok in (resp.headers.get("Connection") or "").split(",")
                if tok.strip()
            }
            resp_skip = _RESP_HOP_BY_HOP_HEADERS | resp_conn_nominated

            self.send_response(resp.status_code)
            for k, v in resp.headers.items():
                if k.lower() in resp_skip:
                    continue
                self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            sse_acc = _SSEUsageAccumulator(fallback_model=req_model) if sse_mode else None
            non_stream_buf = bytearray()
            non_stream_overflow = False
            client_aborted = False

            try:
                for chunk in resp.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        client_aborted = True
                        break
                    if sse_acc is not None:
                        sse_acc.feed_bytes(chunk)
                    elif not non_stream_overflow:
                        if len(non_stream_buf) + len(chunk) <= MAX_NON_STREAM_CAPTURE_BYTES:
                            non_stream_buf.extend(chunk)
                        else:
                            non_stream_overflow = True
                            non_stream_buf.clear()
            except (requests.RequestException, OSError) as exc:
                reusable = False
                logger.warning("Metered proxy upstream stream interrupted: %s", type(exc).__name__)

            if client_aborted:
                return

            latency_ms = int((time.monotonic() - started) * 1000)
            final_model = req_model
            usage: TokenUsageBreakdown | None = None
            if sse_acc is not None:
                final_model, usage = sse_acc.finish()
            elif non_stream_buf and not non_stream_overflow:
                try:
                    parsed_resp = json.loads(non_stream_buf.decode("utf-8"))
                    parsed_model, usage = extract_usage_from_payload(parsed_resp)
                    if parsed_model:
                        final_model = parsed_model
                except (UnicodeDecodeError, json.JSONDecodeError):
                    usage = None

            if usage is not None and 200 <= resp.status_code < 300:
                self.proxy_owner._emit_event(
                    route=route,
                    model=final_model or "unknown",
                    usage=usage,
                    status_code=resp.status_code,
                    latency_ms=latency_ms,
                )
        except OSError:
            pass
        except Exception:
            reusable = False
            raise
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            self.proxy_owner._release_session(session, gen, reusable=reusable)

    def _send_json_error(self, code: int, message: str) -> None:
        payload = json.dumps({"error": {"message": message, "code": code}}).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass
        self.close_connection = True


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
        self._request_sem = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
        self._session_pool: queue.LifoQueue[requests.Session] = queue.LifoQueue(maxsize=MAX_SESSION_POOL_SIZE)
        self._pool_generation = 0
        self._stopped = False
        self._proxy_token: str | None = (proxy_token or "").strip() or None
        self._routes: dict[str, ProxyAccountRoute] = {}
        self._config = MeteredProxyConfig()
        self._server: _ThreadedHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._bound_port: int | None = None

    def _acquire_session(self) -> tuple[Any, int | None]:
        if self._uses_custom_session:
            return self._session_factory(), None
        with self._lock:
            if self._stopped:
                stopped = True
                gen: int | None = None
                session = None
            else:
                stopped = False
                gen = self._pool_generation
                try:
                    session = self._session_pool.get_nowait()
                except queue.Empty:
                    session = None
        if stopped:
            return _build_pooled_session(), None
        if session is None:
            session = _build_pooled_session()
        return session, gen

    def _release_session(
        self,
        session: Any,
        generation: int | None,
        *,
        reusable: bool = True,
    ) -> None:
        if generation is not None and reusable:
            with self._lock:
                if not self._stopped and generation == self._pool_generation:
                    try:
                        self._session_pool.put_nowait(session)
                        return
                    except queue.Full:
                        pass
        try:
            session.close()
        except Exception:
            pass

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
        class BoundProxyHandler(_ProxyRequestHandler):
            proxy_owner = self

        return BoundProxyHandler

    def start(self, config: MeteredProxyConfig) -> int:
        with self._lifecycle_lock:
            with self._lock:
                if (
                    self._server is not None
                    and self._thread is not None
                    and self._thread.is_alive()
                    and self._config.port == config.port
                ):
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
                self._stopped = False
                self._config = config
                self._server = server
                self._bound_port = actual_port
                self._thread = thread
            try:
                thread.start()
            except Exception:
                with self._lock:
                    if self._server is server:
                        self._server = None
                        self._thread = None
                        self._bound_port = None
                try:
                    server.server_close()
                except Exception:
                    pass
                raise
            return actual_port

    def stop(self) -> None:
        with self._lifecycle_lock:
            with self._lock:
                self._stopped = True
                self._pool_generation += 1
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
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)
            if server is not None:
                try:
                    server.server_close()
                except Exception:
                    pass
            drained: list[requests.Session] = []
            while True:
                try:
                    drained.append(self._session_pool.get_nowait())
                except queue.Empty:
                    break
            for session in drained:
                try:
                    session.close()
                except Exception:
                    pass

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
