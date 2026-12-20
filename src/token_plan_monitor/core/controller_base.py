"""Shared controller base for composed Windows Tk and macOS AppKit UI controllers."""
from __future__ import annotations

import inspect
import logging
import queue
import threading
import time
from typing import Any

from ..providers import get_provider
from .model_catalog import catalog_cache_url_key
from .models import QueryError

logger = logging.getLogger(__name__)
AUTO_FETCH_COOLDOWN_SECONDS = 120.0


class UiController:
    """Base class for composed UI controllers holding an explicit host reference."""

    def __init__(self, ui: Any) -> None:
        self._ui = ui

    @property
    def ui(self) -> Any:
        """Return the owning ``MonitorUI`` host."""
        return self._ui


_UiController = UiController


def call_scoped_catalog(fn: Any, *args: Any, scope: str, **extra: Any) -> Any:
    """Invoke a model-catalog storage method with supported keyword arguments."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "scope" in params:
        kwargs["scope"] = scope
    for key, value in extra.items():
        if has_varkw or key in params:
            kwargs[key] = value
    return fn(*args, **kwargs)


def _invoke_fetch_fn(
    fetch_fn: Any,
    provider: str,
    base_url: str,
    key: str,
    proxy_token: str,
) -> Any:
    try:
        params = inspect.signature(fetch_fn).parameters
    except (TypeError, ValueError):
        return fetch_fn(base_url, key)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "provider" in params:
        kwargs["provider"] = provider
    if proxy_token and (has_varkw or "proxy_token" in params):
        kwargs["proxy_token"] = proxy_token
    return fetch_fn(base_url, key, **kwargs)


class HookupCatalogMixin:
    """Shared thread-safe catalog fetch coordinator with generation correlation."""

    def _init_catalog(self, scope: str, fetch_model_ids_fn: Any) -> None:
        self._catalog_scope = scope
        self.catalog_events: queue.SimpleQueue = queue.SimpleQueue()
        self.catalog_inflight: set[str] = set()
        self.catalog_status: dict[str, tuple[str, str]] = {}
        self.fetch_model_ids_fn = fetch_model_ids_fn
        self._catalog_lock = threading.Lock()
        self._catalog_seq: dict[str, int] = {}
        self._catalog_inflight_url: dict[str, str] = {}
        self._catalog_last_attempt: dict[tuple[str, str], float] = {}
        self.last_fetched_url: dict[str, str] = {}
        self._catalog_status_by_url: dict[tuple[str, str], tuple[str, str]] = {}

    def _clear_catalog_runtime(self) -> None:
        with self._catalog_lock:
            for provider in set(self._catalog_seq) | set(self.catalog_inflight):
                self._catalog_seq[provider] = self._catalog_seq.get(provider, 0) + 1
            self.catalog_inflight.clear()
            self._catalog_inflight_url.clear()
            self._catalog_last_attempt.clear()
            self.last_fetched_url.clear()
            self._catalog_status_by_url.clear()
        self.catalog_status.clear()

    def set_catalog_status_entry(
        self, provider: str, text: str, tone: str, *, base_url: str = ""
    ) -> None:
        self.catalog_status[provider] = (text, tone)
        url_key = catalog_cache_url_key(base_url, scope=self._catalog_scope) if base_url else ""
        if url_key:
            self._catalog_status_by_url[(provider, url_key)] = (text, tone)

    def catalog_status_for(self, provider: str, base_url: str = "") -> tuple[str, str]:
        url_key = catalog_cache_url_key(base_url, scope=self._catalog_scope) if base_url else ""
        if url_key and (provider, url_key) in self._catalog_status_by_url:
            return self._catalog_status_by_url[(provider, url_key)]
        if not url_key and provider in self.catalog_status:
            return self.catalog_status[provider]
        try:
            fetched = call_scoped_catalog(
                self.storage.load_model_catalog,
                provider,
                scope=self._catalog_scope,
                base_url=base_url,
            )
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        spec = get_provider(provider)
        static = spec.codex_models if self._catalog_scope == "codex" else spec.claude_models
        if not static:
            return ("暂无内置模型清单，请在线刷新", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def should_auto_fetch(
        self, provider: str, base_url: str = "", *, now: float | None = None
    ) -> bool:
        url_key = catalog_cache_url_key(base_url, scope=self._catalog_scope) if base_url else ""
        ts = time.monotonic() if now is None else float(now)
        with self._catalog_lock:
            if (
                provider in self.catalog_inflight
                and self._catalog_inflight_url.get(provider) == url_key
            ):
                return False
            prev = self._catalog_last_attempt.get((provider, url_key))
            if prev is not None and (ts - prev) < AUTO_FETCH_COOLDOWN_SECONDS:
                return False
        return True

    def start_model_fetch(
        self,
        provider: str,
        base_url: str,
        key: str,
        *,
        manual: bool = False,
        proxy_token: str = "",
    ) -> bool:
        url_key = catalog_cache_url_key(base_url, scope=self._catalog_scope) if base_url else ""
        with self._catalog_lock:
            if provider in self.catalog_inflight:
                if not manual and self._catalog_inflight_url.get(provider) == url_key:
                    return False
            seq = self._catalog_seq.get(provider, 0) + 1
            self._catalog_seq[provider] = seq
            self.catalog_inflight.add(provider)
            self._catalog_inflight_url[provider] = url_key
            self._catalog_last_attempt[(provider, url_key)] = time.monotonic()
            fetch_fn = self.fetch_model_ids_fn
        thread = threading.Thread(
            target=self._fetch_worker,
            args=(provider, base_url, key, seq, fetch_fn, proxy_token),
            name=f"{self._catalog_scope}-model-catalog-{provider}-{seq}",
            daemon=True,
        )
        try:
            thread.start()
        except Exception:
            logger.exception("Failed to start %s model catalog thread", self._catalog_scope)
            with self._catalog_lock:
                if self._catalog_seq.get(provider) == seq:
                    self.catalog_inflight.discard(provider)
                    self._catalog_inflight_url.pop(provider, None)
            self.catalog_events.put((provider, seq, base_url, None, "无法启动模型列表获取线程"))
            return False
        return True

    def _fetch_worker(
        self,
        provider: str,
        base_url: str,
        key: str,
        seq: int | None = None,
        fetch_fn: Any = None,
        proxy_token: str = "",
    ) -> None:
        fn = fetch_fn if fetch_fn is not None else self.fetch_model_ids_fn
        try:
            ids = _invoke_fetch_fn(fn, provider, base_url, key, proxy_token)
            self.catalog_events.put((provider, seq, base_url, ids, None))
        except QueryError as exc:
            self.catalog_events.put((provider, seq, base_url, None, exc.message))
        except Exception:
            logger.exception("Unexpected %s model catalogue fetch failure", self._catalog_scope)
            self.catalog_events.put((provider, seq, base_url, None, "模型列表获取失败"))

    def drain_catalog_events(self) -> list[tuple[str, tuple[str, ...] | None, str | None]]:
        """Drain latest catalog fetch results, discarding stale superseded responses."""
        results: list[tuple[str, tuple[str, ...] | None, str | None]] = []
        while True:
            try:
                item = self.catalog_events.get_nowait()
            except queue.Empty:
                break
            if len(item) == 5:
                provider, seq, base_url, ids, error = item
            else:
                provider, ids, error = item
                seq = None
                base_url = ""
            with self._catalog_lock:
                if seq is not None and seq != self._catalog_seq.get(provider):
                    continue
                self.catalog_inflight.discard(provider)
                self._catalog_inflight_url.pop(provider, None)
            if error is None and not ids:
                error = "模型列表为空"
                ids = None
            if error is None and ids:
                try:
                    call_scoped_catalog(
                        self.storage.save_model_catalog,
                        provider,
                        tuple(ids),
                        scope=self._catalog_scope,
                        base_url=base_url,
                    )
                except QueryError as exc:
                    logger.warning("Failed to persist model catalog for %s: %s", provider, exc.message)
            self.last_fetched_url[provider] = base_url
            results.append((provider, tuple(ids) if ids is not None else None, error))
        return results
