"""HTTP request handler for the local loopback metering proxy."""
from __future__ import annotations

import hmac
import http.server
import json
import logging
import time
from collections.abc import Iterator
from typing import Any, cast
from urllib.parse import urlsplit

import requests
import urllib3.exceptions
import urllib3.response

from ..core.models import ConfigurationError
from .models import TokenUsageBreakdown
from .providers import _is_forbidden_host, validate_resolved_host
from .proxy_parser import (
    ProxyAccountRoute,
    _extract_bearer_token,
    _extract_request_metadata,
    _is_allowed_loopback_host,
    _is_anthropic_protocol,
    _maybe_inject_stream_usage,
    _ProxyHttpError,
    _read_chunked_body,
    _SSEUsageAccumulator,
    extract_usage_from_payload,
    extract_usage_from_tail,
    parse_proxy_route_path,
    resolve_target_url,
)
from .proxy_transport import (
    has_applicable_proxy,
    pinned_dns_target,
    resolve_safe_env_proxies,
)

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
MAX_NON_STREAM_CAPTURE_BYTES = 2 * 1024 * 1024
ROLLING_TAIL_BYTES = 64 * 1024
CLIENT_SOCKET_TIMEOUT = 60.0
_DECODED_BY_URLLIB3 = frozenset({"gzip", "x-gzip", "deflate"})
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
_RESP_HOP_BY_HOP_HEADERS = _BASE_HOP_BY_HOP_HEADERS
_HOP_BY_HOP_HEADERS = _RESP_HOP_BY_HOP_HEADERS | frozenset({"content-encoding"})
_RESPONSE_REQUEST_ID_HEADERS = ("x-request-id", "request-id")


def _extract_response_request_id(headers: Any) -> str | None:
    """Return the upstream request id from response headers, case-insensitively."""
    for name in _RESPONSE_REQUEST_ID_HEADERS:
        for key, value in headers.items():
            if key.lower() == name and isinstance(value, str) and value.strip():
                return value.strip()
    return None


class _ProxyRequestHandler(http.server.BaseHTTPRequestHandler):
    """HTTP/1.1 loopback proxy request handler with SSRF & auth enforcement."""

    protocol_version = "HTTP/1.1"
    proxy_owner: Any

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

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_OPTIONS(self) -> None:
        self._handle("OPTIONS")

    def _handle(self, method: str) -> None:
        sem = self.proxy_owner._request_sem
        if not sem.acquire(blocking=False):
            self._send_json_error(503, "Too many concurrent proxy requests")
            return
        try:
            resolved = self._resolve_and_authorize()
            if resolved is None:
                return
            route, rest_path, target_url, resolved_ips, safe_proxies = resolved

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
                req_model, is_stream = _extract_request_metadata(body)

            fwd_headers = self._build_upstream_headers(route, rest_path)
            self._forward_and_relay(
                method,
                route,
                target_url,
                fwd_headers,
                body,
                req_model,
                is_stream,
                resolved_ips,
                safe_proxies,
            )
        finally:
            sem.release()

    def _resolve_and_authorize(self) -> tuple[ProxyAccountRoute, str, str, list[str], dict[str, str]] | None:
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
            # HTTPMessage exposes the Mapping protocol (``get``/iteration);
            # typeshed just doesn't declare it as a Mapping subclass.
            target_url = resolve_target_url(
                route, rest_path, query, headers=cast(Any, self.headers)
            )
        except ConfigurationError as exc:
            self._send_json_error(400, exc.message)
            return None

        if route.config.proxy_inject_key or not route.config.allow_unauthenticated_passthrough:
            expected_token = self.proxy_owner.proxy_token
            if not expected_token:
                self._send_json_error(503, "Local proxy authentication token unavailable")
                return None
            if route.config.proxy_inject_key:
                candidates = [
                    self.headers.get("X-TPM-Proxy-Token"),
                    self.headers.get("x-api-key"),
                    _extract_bearer_token(self.headers.get("Authorization")),
                ]
            else:
                # Never accept Authorization/x-api-key for passthrough routes so
                # proxy_token cannot leak to third-party upstreams.
                candidates = [self.headers.get("X-TPM-Proxy-Token")]
            matched = any(
                isinstance(cand, str)
                and cand.strip()
                and hmac.compare_digest(cand.strip(), expected_token)
                for cand in candidates
            )
            if not matched:
                self.proxy_owner._inc_diag("auth_401")
                self._send_json_error(401, "Missing or invalid local proxy token")
                return None
        if route.config.proxy_inject_key and not route.api_key:
            self._send_json_error(503, "Account API key not configured for proxy key injection")
            return None

        respect_env = bool(getattr(self.proxy_owner, "respect_env_proxy", True))
        listen_port = getattr(self.proxy_owner, "port", None)
        safe_proxies = resolve_safe_env_proxies(
            target_url,
            listen_port=listen_port,
            respect_env_proxy=respect_env,
        )
        use_env_proxy = has_applicable_proxy(target_url, safe_proxies)

        resolved_ips: list[str] = []
        target_host = urlsplit(target_url).hostname or ""
        if self.proxy_owner._dns_resolver is not None or not self.proxy_owner._uses_custom_session:
            try:
                if use_env_proxy and self.proxy_owner._dns_resolver is None:
                    if _is_forbidden_host(target_host):
                        raise ConfigurationError("上游域名解析指向本机或内网地址")
                    resolved_ips = []
                else:
                    dns_cache = getattr(self.proxy_owner, "_dns_cache", None)
                    cached_ips = dns_cache.get(target_host) if dns_cache is not None else None
                    if cached_ips is not None:
                        # cached_ips comes from dns_cache, so it exists here.
                        assert dns_cache is not None
                        if _is_forbidden_host(target_host) or any(_is_forbidden_host(ip) for ip in cached_ips):
                            dns_cache.invalidate(target_host)
                            raise ConfigurationError("上游域名解析指向本机或内网地址")
                        resolved_ips = cached_ips
                    else:
                        resolved_ips = validate_resolved_host(
                            target_host,
                            resolver=self.proxy_owner._dns_resolver,
                            respect_env_proxy=False,
                        )
                        if dns_cache is not None and resolved_ips:
                            dns_cache.put(target_host, resolved_ips)
            except ConfigurationError as exc:
                self._send_json_error(403, exc.message)
                return None

        return route, rest_path, target_url, resolved_ips, safe_proxies

    def _read_request_body(self) -> bytes | None:
        get_all = getattr(self.headers, "get_all", None)
        if callable(get_all):
            te_headers = get_all("Transfer-Encoding", ())
            cl_headers = get_all("Content-Length", ())
        else:
            te_raw = self.headers.get("Transfer-Encoding")
            cl_raw = self.headers.get("Content-Length")
            te_headers = (te_raw,) if te_raw is not None else ()
            cl_headers = (cl_raw,) if cl_raw is not None else ()

        te_tokens = [
            tok.strip().lower()
            for hdr in te_headers
            for tok in hdr.split(",")
            if tok.strip()
        ]
        if te_tokens:
            if cl_headers:
                self._send_json_error(400, "Conflicting Content-Length and Transfer-Encoding")
                return None
            if te_tokens != ["chunked"]:
                self._send_json_error(501, "Unsupported Transfer-Encoding")
                return None
            try:
                return _read_chunked_body(self.rfile, MAX_REQUEST_BODY_BYTES)
            except _ProxyHttpError as exc:
                self._send_json_error(exc.status_code, exc.message)
                return None
            except OSError:
                self.close_connection = True
                return None

        if cl_headers:
            parsed_lens: set[int] = set()
            for hdr in cl_headers:
                for part in hdr.split(","):
                    text = part.strip()
                    if not text or not text.isdigit():
                        self._send_json_error(400, "Invalid Content-Length")
                        return None
                    parsed_lens.add(int(text))
            if len(parsed_lens) != 1:
                self._send_json_error(400, "Conflicting Content-Length")
                return None
            content_len = next(iter(parsed_lens))
            if content_len > MAX_REQUEST_BODY_BYTES:
                self._send_json_error(413, "Request body too large")
                return None
            if content_len > 0:
                try:
                    data = self.rfile.read(content_len)
                except OSError:
                    self.close_connection = True
                    return None
                if len(data) != content_len:
                    self._send_json_error(400, "Truncated request body")
                    return None
                return data
        return b""

    @staticmethod
    def _is_anthropic_protocol(rest_path: str, headers: dict[str, str]) -> bool:
        return _is_anthropic_protocol(rest_path, headers)

    def _build_upstream_headers(self, route: ProxyAccountRoute, rest_path: str) -> dict[str, str]:
        conn_nominated = {
            tok.strip().lower()
            for hdr in self.headers.get_all("Connection", ())
            for tok in hdr.split(",")
            if tok.strip()
        }
        skip = _REQ_HOP_BY_HOP_HEADERS | conn_nominated
        fwd_headers: dict[str, str] = {}
        key_map: dict[str, str] = {}
        for k, v in self.headers.items():
            lower_k = k.lower()
            if lower_k in skip:
                continue
            existing_k = key_map.get(lower_k)
            if existing_k is None:
                key_map[lower_k] = k
                fwd_headers[k] = v
            else:
                sep = "; " if lower_k == "cookie" else ", "
                fwd_headers[existing_k] = f"{fwd_headers[existing_k]}{sep}{v}"
        fwd_headers["Accept-Encoding"] = "identity"
        if route.config.proxy_inject_key and route.api_key:
            upstream_host = (urlsplit(route.upstream_url).hostname or "").lower()
            is_anthropic = (
                self._is_anthropic_protocol(rest_path, fwd_headers)
                or route.config.provider == "anthropic"
                or upstream_host == "api.anthropic.com"
                or upstream_host.endswith(".anthropic.com")
            )
            fwd_headers = {
                k: v
                for k, v in fwd_headers.items()
                if k.lower() not in ("x-api-key", "authorization")
            }
            if is_anthropic:
                fwd_headers["x-api-key"] = route.api_key
                if not any(k.lower() == "anthropic-version" for k in fwd_headers):
                    fwd_headers["anthropic-version"] = "2023-06-01"
            else:
                fwd_headers["Authorization"] = f"Bearer {route.api_key}"
        return fwd_headers

    @staticmethod
    def _should_strip_content_encoding(resp: requests.Response) -> bool:
        ce = (resp.headers.get("Content-Encoding") or "").strip().lower()
        if not ce or ce == "identity":
            return False
        supported = frozenset(
            tok.lower()
            for tok in getattr(urllib3.response.HTTPResponse, "CONTENT_DECODERS", ())
        ) | _DECODED_BY_URLLIB3
        tokens = [tok.strip() for tok in ce.split(",") if tok.strip() and tok.strip() != "identity"]
        if not tokens:
            return False
        raw = getattr(resp, "raw", None)
        # Only strip compound headers when every encoding token is decodable by urllib3;
        # a partially supported compound header would otherwise leave raw compressed bytes.
        if not all(tok in supported for tok in tokens):
            if len(tokens) == 1 and raw is not None:
                if getattr(raw, "_decoder", None) is None and hasattr(raw, "_init_decoder"):
                    try:
                        raw._init_decoder()
                    except Exception as exc:
                        logger.debug("Failed to initialize response decoder: %s", exc)
                return getattr(raw, "_decoder", None) is not None
            return False
        if raw is not None:
            if getattr(raw, "_decoder", None) is None and hasattr(raw, "_init_decoder"):
                try:
                    raw._init_decoder()
                except Exception as exc:
                    logger.debug("Failed to initialize response decoder: %s", exc)
            if getattr(raw, "_decoder", None) is not None:
                return True
        return True

    @staticmethod
    def _iter_response_chunks(resp: requests.Response, *, sse_mode: bool) -> Iterator[bytes]:
        if sse_mode:
            ce = (resp.headers.get("Content-Encoding") or "").strip().lower()
            is_compressed = bool(ce and ce != "identity")
            raw = getattr(resp, "raw", None)
            read1 = getattr(raw, "read1", None) if (not is_compressed and raw is not None) else None
            if callable(read1):
                while True:
                    chunk = read1(4096)
                    if not chunk:
                        break
                    yield chunk
                return
            yield from resp.iter_content(chunk_size=1024)
            return
        yield from resp.iter_content(chunk_size=8192)

    def _forward_and_relay(
        self,
        method: str,
        route: ProxyAccountRoute,
        target_url: str,
        fwd_headers: dict[str, str],
        body: bytes,
        req_model: str | None,
        is_stream: bool,
        resolved_ips: list[str] | None = None,
        safe_proxies: dict[str, str] | None = None,
    ) -> None:
        started = time.monotonic()
        session, gen = self.proxy_owner._acquire_session()
        resp: requests.Response | None = None
        reusable = True
        try:
            try:
                target_host = urlsplit(target_url).hostname or ""
                req_kwargs: dict[str, Any] = {
                    "method": method,
                    "url": target_url,
                    "headers": fwd_headers,
                    "data": body if body else None,
                    "stream": True,
                    "verify": True,
                    "allow_redirects": False,
                    "timeout": (10.0, 300.0),
                }
                if safe_proxies:
                    req_kwargs["proxies"] = safe_proxies
                with pinned_dns_target(target_host, resolved_ips or []):
                    resp = session.request(**req_kwargs)
            except requests.RequestException as exc:
                reusable = False
                self._send_json_error(502, f"Upstream connection error: {type(exc).__name__}")
                return

            request_id = _extract_response_request_id(resp.headers)
            content_type = (resp.headers.get("Content-Type") or "").lower()
            sse_mode = "text/event-stream" in content_type or (is_stream and "json" not in content_type)
            bodyless = method == "HEAD" or resp.status_code in (204, 304) or (100 <= resp.status_code < 200)

            resp_conn_nominated = {
                tok.strip().lower()
                for tok in (resp.headers.get("Connection") or "").split(",")
                if tok.strip()
            }
            resp_skip = _RESP_HOP_BY_HOP_HEADERS | resp_conn_nominated
            ce = (resp.headers.get("Content-Encoding") or "").strip().lower()
            has_ce = bool(ce and ce != "identity")
            stripped_ce = self._should_strip_content_encoding(resp)
            if stripped_ce:
                resp_skip = resp_skip | {"content-encoding"}
            unstripped_compressed = has_ce and not stripped_ce
            if unstripped_compressed and not bodyless:
                logger.warning("Metered proxy skipping usage parse for unstripped Content-Encoding: %s", ce)
                self.proxy_owner._inc_diag("unstripped_encoding")
            if resp.status_code == 401:
                self.proxy_owner._inc_diag("upstream_401")

            self.send_response(resp.status_code)
            for k, v in resp.headers.items():
                if k.lower() in resp_skip:
                    continue
                self.send_header(k, v)
            if not bodyless:
                self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            sse_acc = (
                _SSEUsageAccumulator(fallback_model=req_model)
                if (sse_mode and not bodyless and not unstripped_compressed)
                else None
            )
            non_stream_buf = bytearray()
            non_stream_tail = bytearray()
            non_stream_overflow = False
            client_aborted = False
            upstream_error = False

            if not bodyless:
                try:
                    for chunk in self._iter_response_chunks(resp, sse_mode=sse_mode):
                        if not chunk:
                            continue
                        try:
                            header = f"{len(chunk):x}\r\n".encode("ascii")
                            self.wfile.write(header + chunk + b"\r\n")
                            self.wfile.flush()
                        except OSError:
                            client_aborted = True
                            break
                        if unstripped_compressed:
                            continue
                        if sse_acc is not None:
                            sse_acc.feed_bytes(chunk)
                        elif not non_stream_overflow:
                            if len(non_stream_buf) + len(chunk) <= MAX_NON_STREAM_CAPTURE_BYTES:
                                non_stream_buf.extend(chunk)
                            else:
                                non_stream_overflow = True
                                non_stream_tail.extend(non_stream_buf[-ROLLING_TAIL_BYTES:])
                                non_stream_buf.clear()
                                non_stream_tail.extend(chunk)
                                if len(non_stream_tail) > ROLLING_TAIL_BYTES:
                                    del non_stream_tail[: len(non_stream_tail) - ROLLING_TAIL_BYTES]
                        else:
                            non_stream_tail.extend(chunk)
                            if len(non_stream_tail) > ROLLING_TAIL_BYTES:
                                del non_stream_tail[: len(non_stream_tail) - ROLLING_TAIL_BYTES]
                except (requests.RequestException, OSError, urllib3.exceptions.HTTPError) as exc:
                    reusable = False
                    upstream_error = True
                    logger.warning("Metered proxy upstream stream interrupted: %s", type(exc).__name__)

                if not client_aborted and not upstream_error:
                    try:
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        client_aborted = True

            aborted = client_aborted or upstream_error
            if aborted:
                self.proxy_owner._inc_diag("aborted_stream")
            if client_aborted and not (sse_acc is not None and sse_acc.has_usage):
                return

            latency_ms = int((time.monotonic() - started) * 1000)
            final_model = req_model
            usage: TokenUsageBreakdown | None = None
            if sse_acc is not None:
                final_model, usage = sse_acc.finish(aborted=aborted)
            elif non_stream_buf and not non_stream_overflow:
                try:
                    parsed_resp = json.loads(non_stream_buf.decode("utf-8"))
                    parsed_model, usage = extract_usage_from_payload(parsed_resp)
                    if parsed_model:
                        final_model = parsed_model
                except (UnicodeDecodeError, json.JSONDecodeError):
                    usage = None
            elif non_stream_overflow and non_stream_tail:
                parsed_model, usage = extract_usage_from_tail(bytes(non_stream_tail))
                if parsed_model:
                    final_model = parsed_model

            if usage is not None and 200 <= resp.status_code < 300:
                self.proxy_owner._emit_event(
                    route=route,
                    model=final_model or "unknown",
                    usage=usage,
                    status_code=resp.status_code,
                    latency_ms=latency_ms,
                    request_id=request_id,
                )
            elif (
                usage is None
                and 200 <= resp.status_code < 300
                and not bodyless
                and not unstripped_compressed
                and not client_aborted
                and not upstream_error
            ):
                self.proxy_owner._inc_diag("parse_miss")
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
                    # Response teardown best-effort after streaming completes/fails.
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
