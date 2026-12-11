"""Pinned-DNS HTTP transport and bounded-pool HTTP server for the local metering proxy."""
from __future__ import annotations

import concurrent.futures
import contextlib
import http.server
import socket
import socketserver
import sys
import threading
from collections.abc import Iterator
from typing import Any

import requests
import requests.adapters
import urllib3.connection
import urllib3.connectionpool
import urllib3.poolmanager

from .providers import validate_resolved_host

MAX_CONCURRENT_REQUESTS = 64

_PINNED_DNS_STATE = threading.local()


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

    def _new_conn(self) -> socket.socket:
        pinned_ips = _get_pinned_ips(self.host)  # type: ignore[attr-defined]
        if not pinned_ips:
            pinned_ips = validate_resolved_host(self.host, respect_env_proxy=False)  # type: ignore[attr-defined]
        if not pinned_ips:
            raise OSError(f"Refusing unvalidated connection to {self.host}: no validated IP addresses")  # type: ignore[attr-defined]
        orig_dns_host = self._dns_host  # type: ignore[attr-defined]
        last_exc: OSError | None = None
        try:
            for ip in pinned_ips:
                self._dns_host = ip  # type: ignore[attr-defined]
                try:
                    return super()._new_conn()  # type: ignore[misc]
                except OSError as exc:
                    last_exc = exc
        finally:
            self._dns_host = orig_dns_host  # type: ignore[attr-defined]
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
