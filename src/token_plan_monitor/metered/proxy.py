"""Local loopback HTTP metering proxy (127.0.0.1 only, zero content logging).

Streams OpenAI and Anthropic compatible requests to validated HTTPS upstreams
with ``allow_redirects=False`` and extracts only ``model`` and ``usage`` token
counts from non-streaming JSON or SSE streams. Prompt and response bodies are
never written to disk or logs.
"""
from __future__ import annotations

import logging
import queue
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from ..core.models import ConfigurationError
from .models import (
    PROXY_BIND_HOST,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredProxyConfig,
    TokenUsageBreakdown,
)
from .pricing import ModelPriceRule, estimate_cost
from .providers import resolve_account_upstream_url
from .proxy_handler import (
    _HOP_BY_HOP_HEADERS,
    CLIENT_SOCKET_TIMEOUT,
    MAX_NON_STREAM_CAPTURE_BYTES,
    MAX_REQUEST_BODY_BYTES,
    ROLLING_TAIL_BYTES,
    _ProxyRequestHandler,
)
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
from .proxy_transport import (
    MAX_CONCURRENT_REQUESTS,
    PinnedDNSHTTPAdapter,
    _build_pooled_session,
    _ThreadedHTTPServer,
    _TTLDnsCache,
)

logger = logging.getLogger(__name__)

MAX_SESSION_POOL_SIZE = 16
MAX_EVENT_QUEUE_SIZE = 4096
SPOOL_FILE_NAME = "events.log"
SPOOL_ROTATED_FILE_NAME = "events.log.1"
# Size-only rotation: once events.log exceeds this size it is renamed to
# events.log.1 (overwriting the previous generation) before the next append.
MAX_SPOOL_BYTES = 10 * 1024 * 1024

__all__ = [
    "CLIENT_SOCKET_TIMEOUT",
    "MAX_CONCURRENT_REQUESTS",
    "MAX_NON_STREAM_CAPTURE_BYTES",
    "MAX_REQUEST_BODY_BYTES",
    "ROLLING_TAIL_BYTES",
    "MeteredLocalProxy",
    "PinnedDNSHTTPAdapter",
    "ProxyAccountRoute",
    "_HOP_BY_HOP_HEADERS",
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


class MeteredLocalProxy:
    """Managed 127.0.0.1 HTTP proxy server for real-time metered token accounting."""

    def __init__(
        self,
        *,
        on_event: Callable[[MeteredLedgerEvent], None] | None = None,
        on_events_batch: Callable[[Sequence[MeteredLedgerEvent]], None] | None = None,
        pricing_overrides: Callable[[], tuple[ModelPriceRule, ...]] | None = None,
        clock: Callable[[], datetime] | None = None,
        session_factory: Callable[[], requests.Session] | None = None,
        proxy_token: str | None = None,
        dns_resolver: Callable[..., Any] | None = None,
        respect_env_proxy: bool = True,
        spool_dir: Path | None = None,
    ) -> None:
        self._on_event = on_event
        self._on_events_batch = on_events_batch
        self._pricing_overrides = pricing_overrides or (lambda: ())
        self._clock = clock or (lambda: datetime.now(UTC))
        self._uses_custom_session = session_factory is not None
        self._session_factory = session_factory or requests.Session
        self._dns_resolver = dns_resolver
        self._respect_env_proxy = bool(respect_env_proxy)
        self._dns_cache = _TTLDnsCache()
        self._spool_dir: Path | None = Path(spool_dir) if spool_dir is not None else None
        self._spool_lock = threading.RLock()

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
        self._event_queue: queue.Queue[MeteredLedgerEvent] = queue.Queue(maxsize=MAX_EVENT_QUEUE_SIZE)
        self._event_stop: threading.Event | None = None
        self._event_thread: threading.Thread | None = None
        self._diag_lock = threading.Lock()
        self._diagnostics: dict[str, int] = {
            "auth_401": 0,
            "upstream_401": 0,
            "unstripped_encoding": 0,
            "parse_miss": 0,
            "dropped_events": 0,
            "spooled_events": 0,
            "replayed_events": 0,
            "aborted_stream": 0,
        }

    def _inc_diag(self, key: str, delta: int = 1) -> None:
        with self._diag_lock:
            self._diagnostics[key] = self._diagnostics.get(key, 0) + delta

    @property
    def diagnostics(self) -> dict[str, int]:
        with self._diag_lock:
            return dict(self._diagnostics)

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
            # Session teardown best-effort after pool eviction.
            pass

    @property
    def proxy_token(self) -> str | None:
        with self._lock:
            return self._proxy_token

    def set_proxy_token(self, token: str | None) -> None:
        with self._lock:
            self._proxy_token = (token or "").strip() or None

    @property
    def respect_env_proxy(self) -> bool:
        with self._lock:
            return self._respect_env_proxy

    def set_respect_env_proxy(self, enabled: bool) -> None:
        with self._lock:
            self._respect_env_proxy = bool(enabled)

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

    def start(self, config: MeteredProxyConfig | None = None, *, port: int | None = None) -> int:
        cfg = config or MeteredProxyConfig()
        bind_port = cfg.port if port is None else port
        if isinstance(bind_port, bool) or not isinstance(bind_port, int) or (
            bind_port != 0 and not 1024 <= bind_port <= 65535
        ):
            raise ConfigurationError("本地代理端口必须在 1024–65535 之间或为 0")
        with self._lifecycle_lock:
            with self._lock:
                if (
                    bind_port != 0
                    and self._server is not None
                    and self._thread is not None
                    and self._thread.is_alive()
                    and self._bound_port == bind_port
                ):
                    self._config = cfg
                    return self.port
            self.stop()
            handler_cls = self._make_handler_class()
            server = _ThreadedHTTPServer((PROXY_BIND_HOST, bind_port), handler_cls)
            actual_port = int(server.server_address[1])
            thread = threading.Thread(
                target=server.serve_forever,
                name="metered-local-proxy",
                daemon=True,
            )
            event_queue: queue.Queue[MeteredLedgerEvent] = queue.Queue(maxsize=MAX_EVENT_QUEUE_SIZE)
            event_stop = threading.Event()
            event_thread = threading.Thread(
                target=self._event_writer_loop,
                args=(event_queue, event_stop),
                name="metered-proxy-event-writer",
                daemon=True,
            )
            with self._lock:
                self._stopped = False
                self._config = cfg
                self._server = server
                self._bound_port = actual_port
                self._thread = thread
                self._event_queue = event_queue
                self._event_stop = event_stop
                self._event_thread = event_thread
            try:
                event_thread.start()
                self._replay_spooled_events()
                thread.start()
            except Exception:
                event_stop.set()
                with self._lock:
                    if self._server is server:
                        self._server = None
                        self._thread = None
                        self._bound_port = None
                        self._event_stop = None
                        self._event_thread = None
                try:
                    server.server_close()
                except Exception:
                    # Teardown best-effort when proxy thread startup fails.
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
                event_thread = self._event_thread
                event_stop = self._event_stop
                self._server = None
                self._thread = None
                self._bound_port = None
                self._event_stop = None
                self._event_thread = None
            if server is not None:
                try:
                    server.shutdown()
                except Exception:
                    # Teardown best-effort during proxy shutdown.
                    pass
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)
            if server is not None:
                try:
                    server.server_close()
                except Exception:
                    # Teardown best-effort during proxy socket close.
                    pass
            if event_stop is not None:
                event_stop.set()
            if event_thread is not None and event_thread.is_alive():
                if event_thread is not threading.current_thread():
                    event_thread.join(timeout=2.0)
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
                    # Teardown best-effort closing pooled HTTP sessions.
                    pass

    def _deliver_event(self, event: MeteredLedgerEvent) -> bool:
        if self._on_event is None:
            return True
        try:
            self._on_event(event)
            return True
        except Exception:
            logger.exception("Failed delivering metered proxy event")
            return False

    def _deliver_events_batch(self, batch: list[MeteredLedgerEvent]) -> bool:
        if not batch:
            return True
        if self._on_events_batch is not None:
            try:
                self._on_events_batch(batch)
                return True
            except Exception:
                logger.exception("Failed delivering metered proxy events batch")
                return False
        all_ok = True
        for ev in batch:
            if not self._deliver_event(ev):
                all_ok = False
        return all_ok

    def _has_spooled_files(self) -> bool:
        spool_dir = self._spool_dir
        if spool_dir is None:
            return False
        return (
            (spool_dir / SPOOL_ROTATED_FILE_NAME).exists()
            or (spool_dir / SPOOL_FILE_NAME).exists()
        )

    def _event_writer_loop(
        self,
        event_queue: queue.Queue[MeteredLedgerEvent],
        stop_event: threading.Event,
    ) -> None:
        while True:
            try:
                item = event_queue.get(timeout=0.5)
            except queue.Empty:
                if stop_event.is_set():
                    break
                continue
            batch: list[MeteredLedgerEvent] = [item]
            while len(batch) < 64:
                try:
                    batch.append(event_queue.get_nowait())
                except queue.Empty:
                    break
            if self._deliver_events_batch(batch):
                if event_queue.empty() and self._has_spooled_files():
                    self._replay_spooled_events()
            else:
                for ev in batch:
                    self._spool_event(ev)

    def _spool_event(self, event: MeteredLedgerEvent) -> None:
        spool_dir = self._spool_dir
        if spool_dir is None:
            return
        line = event.to_line()
        with self._spool_lock:
            try:
                spool_dir.mkdir(parents=True, exist_ok=True)
                path = spool_dir / SPOOL_FILE_NAME
                try:
                    rotate = path.exists() and path.stat().st_size > MAX_SPOOL_BYTES
                except OSError:
                    rotate = False
                if rotate:
                    path.replace(spool_dir / SPOOL_ROTATED_FILE_NAME)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                self._inc_diag("dropped_events")
                logger.warning("Could not spool metered proxy event to disk")
                return
        self._inc_diag("spooled_events")

    def _replay_spooled_events(self) -> None:
        spool_dir = self._spool_dir
        if spool_dir is None:
            return
        replayed_count = 0
        with self._spool_lock:
            pending = [
                path
                for path in (spool_dir / SPOOL_ROTATED_FILE_NAME, spool_dir / SPOOL_FILE_NAME)
                if path.exists()
            ]
            if not pending:
                return
            # The spool lock stays held across dispatch and unlink so a concurrent
            # spill cannot append lines that this replay would then delete.
            # Replay is crash-safe to repeat: the monitor dedups by (event_id,
            # rank) and every proxy event carries a unique ``px-`` id, so a
            # partial replay can never double-count.
            for path in pending:
                file_events: list[MeteredLedgerEvent] = []
                try:
                    with path.open("r", encoding="utf-8", errors="replace") as handle:
                        for line in handle:
                            ev = MeteredLedgerEvent.from_line(line.strip())
                            if ev is not None:
                                file_events.append(ev)
                except OSError:
                    logger.warning("Could not replay spooled metered proxy events")
                    break
                all_delivered = True
                for i in range(0, len(file_events), 64):
                    if not self._deliver_events_batch(file_events[i : i + 64]):
                        all_delivered = False
                        break
                if not all_delivered:
                    break
                try:
                    path.unlink()
                except OSError:
                    logger.warning("Could not remove replayed metered proxy spool file")
                    break
                replayed_count += len(file_events)
        if replayed_count:
            self._inc_diag("replayed_events", replayed_count)

    def _emit_event(
        self,
        *,
        route: ProxyAccountRoute,
        model: str,
        usage: TokenUsageBreakdown,
        status_code: int,
        latency_ms: int,
        request_id: str | None = None,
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
            request_id=request_id,
        )
        with self._lock:
            writer_active = self._event_thread is not None and self._event_thread.is_alive()
            event_queue = self._event_queue
        if writer_active:
            try:
                event_queue.put_nowait(event)
            except queue.Full:
                if self._spool_dir is not None:
                    self._spool_event(event)
                else:
                    self._inc_diag("dropped_events")
                    logger.warning("Metered proxy event queue full (%d); dropping event", MAX_EVENT_QUEUE_SIZE)
        else:
            if not self._deliver_events_batch([event]):
                self._spool_event(event)
