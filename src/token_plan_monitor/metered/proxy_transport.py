"""Pinned-DNS HTTP transport and bounded-pool HTTP server for the local metering proxy."""
from __future__ import annotations

import concurrent.futures
import contextlib
import errno
import http.server
import ipaddress
import socket
import socketserver
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import requests
import requests.adapters
import requests.utils
import urllib3.connection
import urllib3.connectionpool
import urllib3.exceptions
import urllib3.poolmanager

from .providers import validate_resolved_host

MAX_CONCURRENT_REQUESTS = 64
DNS_CACHE_TTL_SECONDS = 45.0
DNS_CACHE_MAX_ENTRIES = 256
#: Short bind retries cover the Windows TIME_WAIT window without enabling
#: SO_REUSEADDR, which would let another process hijack the loopback port.
PROXY_BIND_ATTEMPTS = 3
PROXY_BIND_RETRY_DELAY_SECONDS = 0.2

_PINNED_DNS_STATE = threading.local()


def _is_loopback_host(host: str) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if not clean:
        return False
    if clean in ("127.0.0.1", "localhost", "::1"):
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def _is_loopback_proxy_url(proxy_url: str, listen_port: int | None) -> bool:
    """Return True when ``proxy_url`` points to loopback on our own listening port."""
    if not proxy_url or not listen_port or listen_port <= 0:
        return False
    raw = proxy_url.strip()
    if not raw:
        return False
    if "://" not in raw:
        raw = f"http://{raw}"
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if not _is_loopback_host(parsed.hostname or ""):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is None:
        port = 443 if parsed.scheme.lower() == "https" else 80
    return port == listen_port


def resolve_safe_env_proxies(
    target_url: str,
    *,
    listen_port: int | None,
    respect_env_proxy: bool,
) -> dict[str, str]:
    """Read env proxies for non-loopback targets, stripping self-referential loopback URLs."""
    if not respect_env_proxy:
        return {}
    try:
        target_host = (urlsplit(target_url).hostname or "").strip()
    except ValueError:
        return {}
    if not target_host or _is_loopback_host(target_host):
        return {}
    if urllib.request.proxy_bypass(target_host):
        return {}
    raw_proxies = urllib.request.getproxies()
    safe: dict[str, str] = {}
    for scheme, proxy_url in raw_proxies.items():
        key = scheme.lower()
        if key == "no" or not isinstance(proxy_url, str) or not proxy_url.strip():
            continue
        if _is_loopback_proxy_url(proxy_url, listen_port):
            continue
        safe[key] = proxy_url.strip()
    return safe


def has_applicable_proxy(target_url: str, proxies: dict[str, str]) -> bool:
    """Return True if ``proxies`` contains a proxy entry matching ``target_url``."""
    if not proxies:
        return False
    return bool(requests.utils.select_proxy(target_url, proxies))


class _TTLDnsCache:
    """Thread-safe bounded TTL cache for validated DNS IP lists."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DNS_CACHE_TTL_SECONDS,
        max_entries: int = DNS_CACHE_MAX_ENTRIES,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max(1, max_entries)
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, list[str]]] = {}

    def get(self, host: str) -> list[str] | None:
        key = host.strip().lower()
        if not key:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, ips = entry
            if now >= expires_at:
                self._entries.pop(key, None)
                return None
            return list(ips)

    def put(self, host: str, ips: list[str]) -> None:
        key = host.strip().lower()
        if not key or not ips:
            return
        now = time.monotonic()
        expires_at = now + self._ttl_seconds
        with self._lock:
            if key not in self._entries and len(self._entries) >= self._max_entries:
                expired = [k for k, (exp, _) in self._entries.items() if now >= exp]
                for k in expired:
                    self._entries.pop(k, None)
                while len(self._entries) >= self._max_entries:
                    oldest_key = next(iter(self._entries))
                    self._entries.pop(oldest_key, None)
            self._entries[key] = (expires_at, list(ips))

    def invalidate(self, host: str) -> None:
        key = host.strip().lower()
        with self._lock:
            self._entries.pop(key, None)


def _get_pinned_ips(host: str) -> list[str] | None:
    mapping = getattr(_PINNED_DNS_STATE, "hosts", None)
    if not mapping:
        return None
    return mapping.get(host.strip().lower())


def _get_pinned_ip(host: str) -> str | None:
    ips = _get_pinned_ips(host)
    return ips[0] if ips else None


@contextlib.contextmanager
def pinned_dns_target(host: str, ips: list[str]) -> Iterator[None]:
    """Bind ``host`` to its pre-validated IPs on the current thread for this request."""
    clean_host = (host or "").strip().lower()
    clean_ips = [ip.strip() for ip in ips if isinstance(ip, str) and ip.strip()]
    if not clean_host or not clean_ips:
        yield
        return
    mapping: dict[str, list[str]] | None = getattr(_PINNED_DNS_STATE, "hosts", None)
    if mapping is None:
        mapping = {}
        _PINNED_DNS_STATE.hosts = mapping
    prev = mapping.get(clean_host)
    mapping[clean_host] = clean_ips
    try:
        yield
    finally:
        if prev is None:
            mapping.pop(clean_host, None)
        else:
            mapping[clean_host] = prev


class _PinnedConnectionMixin:
    """Mixin that connects to pre-validated IPs while preserving TLS SNI & Host."""

    # Set by urllib3 on the connection; used to override SNI during connects.
    _dns_host: str

    def _new_conn(self) -> socket.socket:
        pinned_ips = _get_pinned_ips(self.host)  # type: ignore[attr-defined]
        if not pinned_ips:
            pinned_ips = validate_resolved_host(self.host, respect_env_proxy=False)  # type: ignore[attr-defined]
        if not pinned_ips:
            raise OSError(f"Refusing unvalidated connection to {self.host}: no validated IP addresses")  # type: ignore[attr-defined]
        orig_dns_host = self._dns_host
        last_exc: Exception | None = None
        try:
            for ip in pinned_ips:
                self._dns_host = ip
                try:
                    return super()._new_conn()  # type: ignore[misc]
                except (OSError, urllib3.exceptions.HTTPError) as exc:
                    last_exc = exc
        finally:
            self._dns_host = orig_dns_host
        assert last_exc is not None
        raise last_exc


class _PinnedHTTPConnection(_PinnedConnectionMixin, urllib3.connection.HTTPConnection):
    """HTTPConnection that connects to pre-validated IPs while preserving Host."""


class _PinnedHTTPConnectionPool(urllib3.connectionpool.HTTPConnectionPool):
    """HTTPConnectionPool using ``_PinnedHTTPConnection``."""

    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSConnection(_PinnedConnectionMixin, urllib3.connection.HTTPSConnection):
    """HTTPSConnection that connects to pre-validated IPs while preserving TLS SNI & Host."""


class _PinnedHTTPSConnectionPool(urllib3.connectionpool.HTTPSConnectionPool):
    """HTTPSConnectionPool using ``_PinnedHTTPSConnection``."""

    ConnectionCls = _PinnedHTTPSConnection


class _PinnedPoolManager(urllib3.poolmanager.PoolManager):
    """PoolManager using pinned connection pools for both HTTP and HTTPS."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.pool_classes_by_scheme = {
            **urllib3.poolmanager.pool_classes_by_scheme,
            "http": _PinnedHTTPConnectionPool,
            "https": _PinnedHTTPSConnectionPool,
        }


class PinnedDNSHTTPAdapter(requests.adapters.HTTPAdapter):
    """Requests HTTPAdapter that pins validated DNS IPs while preserving TLS SNI."""

    def init_poolmanager(
        self,
        connections: int,
        maxsize: int,
        block: bool = False,
        **pool_kwargs: Any,
    ) -> None:
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block
        self.poolmanager = _PinnedPoolManager(
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )


def _build_pooled_session() -> requests.Session:
    """Create an isolated upstream Session with pinned-DNS adapter and ``trust_env=False``."""
    session = requests.Session()
    session.trust_env = False
    adapter = PinnedDNSHTTPAdapter(
        pool_connections=8,
        pool_maxsize=4,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """Loopback HTTP server with raised listen backlog and bounded worker pool."""

    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"
    request_queue_size = 128

    def __init__(self, server_address: tuple[str, int], RequestHandlerClass: Any) -> None:
        self._pending_lock = threading.Lock()
        self._pending_futures: dict[concurrent.futures.Future[Any], Any] = {}
        self._closed = False
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=MAX_CONCURRENT_REQUESTS,
            thread_name_prefix="metered-proxy-worker",
        )
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self) -> None:
        # allow_reuse_address stays False on Windows to prevent port hijacking;
        # retry briefly instead so a socket lingering in TIME_WAIT does not kill
        # the proxy startup outright. Only EADDRINUSE is worth retrying.
        for attempt in range(PROXY_BIND_ATTEMPTS):
            try:
                super().server_bind()
                return
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE or attempt == PROXY_BIND_ATTEMPTS - 1:
                    raise
                time.sleep(PROXY_BIND_RETRY_DELAY_SECONDS)

    def _on_future_done(self, fut: concurrent.futures.Future[Any]) -> None:
        with self._pending_lock:
            self._pending_futures.pop(fut, None)

    def _send_overloaded_503(self, request: Any) -> None:
        payload = b'{"error":{"message":"Too many concurrent proxy requests","code":503}}'
        resp = (
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: application/json; charset=utf-8\r\n"
            + f"Content-Length: {len(payload)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + payload
        )
        try:
            request.settimeout(0.05)
            request.sendall(resp)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)

    def process_request(self, request: Any, client_address: Any) -> None:
        fut: concurrent.futures.Future[Any] | None = None
        with self._pending_lock:
            if self._closed:
                closed = True
                overloaded = False
            elif len(self._pending_futures) >= MAX_CONCURRENT_REQUESTS:
                closed = False
                overloaded = True
            else:
                closed = False
                overloaded = False
                try:
                    fut = self._executor.submit(self.process_request_thread, request, client_address)
                except RuntimeError:
                    closed = True
                else:
                    self._pending_futures[fut] = request
        if fut is not None:
            fut.add_done_callback(self._on_future_done)
            return
        if overloaded:
            self._send_overloaded_503(request)
        elif closed:
            self.shutdown_request(request)

    def server_close(self) -> None:
        with self._pending_lock:
            self._closed = True
            pending = list(self._pending_futures.items())
        try:
            super().server_close()
        finally:
            self._executor.shutdown(wait=False, cancel_futures=True)
            for fut, req in pending:
                if fut.cancel() or fut.cancelled():
                    with self._pending_lock:
                        self._pending_futures.pop(fut, None)
                    self.shutdown_request(req)
