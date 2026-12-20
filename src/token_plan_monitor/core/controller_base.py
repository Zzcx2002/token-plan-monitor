"""Shared controller base for composed Windows Tk and macOS AppKit UI controllers."""
from __future__ import annotations

import inspect
import logging
import queue
import threading
import time
from typing import Any

from ..providers import get_provider
from .model_catalog import catalog_cache_url_key, volcengine_plan_catalog_action
from .models import PROVIDER_VOLCENGINE, ConfigurationError, QueryError
from .plan_profiles import default_account_id, split_target_id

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
    credentials: Any = None,
    region: str = "",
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
    if credentials is not None and (has_varkw or "credentials" in params):
        kwargs["credentials"] = credentials
    if region and (has_varkw or "region" in params):
        kwargs["region"] = region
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

    def resolve_control_plane_credentials(self, provider: str, base_url: str) -> tuple[Any, str]:
        """Resolve control-plane AK/SK and region for Volcengine Plan catalog OpenAPIs."""
        if provider != PROVIDER_VOLCENGINE:
            return None, ""
        plan_action = volcengine_plan_catalog_action(base_url)
        if plan_action is None:
            return None, ""
        action, host_region = plan_action
        preferred_scope = "agent_plan" if action == "ListArkAgentPlanModel" else "coding_plan"
        storage = getattr(self, "storage", None)
        if storage is None:
            return None, host_region

        settings = None
        load_settings = getattr(storage, "load_settings", None)
        if callable(load_settings):
            try:
                settings = load_settings()
            except Exception:
                settings = None

        load_creds = getattr(storage, "load_credentials", None)
        if not callable(load_creds):
            return None, host_region

        accounts = ()
        eff = getattr(settings, "effective_accounts", None) if settings is not None else None
        if callable(eff):
            try:
                accounts = tuple(acct for acct in eff() if getattr(acct, "provider", "") == provider)
            except Exception:
                accounts = ()

        enabled_accounts = [
            acct for acct in accounts if getattr(acct, "enabled", True)
        ]
        active_acct_id, _ = split_target_id(
            (getattr(settings, "active_target_id", "") or "") if settings is not None else ""
        )

        def _acct_sort_key(acct: Any) -> tuple[int, int]:
            scope = getattr(acct, "plan_scope", "")
            scope_rank = 0 if scope == preferred_scope else (1 if scope == "all" else 2)
            active_rank = 0 if (active_acct_id and getattr(acct, "account_id", "") == active_acct_id) else 1
            return (scope_rank, active_rank)

        default_id = default_account_id(provider)
        queried_default = False
        vault_error: ConfigurationError | None = None

        for acct in sorted(enabled_accounts, key=_acct_sort_key):
            acct_id = getattr(acct, "account_id", None)
            if acct_id == default_id:
                queried_default = True
            try:
                creds = load_creds(provider, account_id=acct_id) if acct_id else load_creds(provider)
            except TypeError:
                try:
                    creds = load_creds(provider)
                except ConfigurationError as exc:
                    logger.warning("Failed to read vault credentials for %s: %s", provider, exc.message)
                    vault_error = exc
                    break
                except Exception:
                    creds = None
            except ConfigurationError as exc:
                logger.warning("Failed to read vault credentials for %s: %s", provider, exc.message)
                vault_error = exc
                break
            except Exception:
                creds = None
            ak = (getattr(creds, "access_key_id", "") or "").strip() if creds is not None else ""
            sk = (getattr(creds, "secret_access_key", "") or "").strip() if creds is not None else ""
            if ak and sk:
                return creds, (getattr(acct, "region", "") or "").strip() or host_region

        has_configured_accounts = bool(getattr(settings, "accounts", ())) if settings is not None else False
        if vault_error is None and not has_configured_accounts and not queried_default:
            try:
                creds = load_creds(provider)
            except ConfigurationError as exc:
                logger.warning("Failed to read legacy vault credentials for %s: %s", provider, exc.message)
                vault_error = exc
                creds = None
            except Exception:
                creds = None
            ak = (getattr(creds, "access_key_id", "") or "").strip() if creds is not None else ""
            sk = (getattr(creds, "secret_access_key", "") or "").strip() if creds is not None else ""
            if ak and sk:
                settings_region = (
                    (getattr(settings, "region", "") or "").strip()
                    if settings is not None and getattr(settings, "provider", "") == provider
                    else ""
                )
                return creds, settings_region or host_region

        if vault_error is not None:
            raise vault_error
        return None, host_region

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
            creds, region = self.resolve_control_plane_credentials(provider, base_url)
            ids = _invoke_fetch_fn(
                fn,
                provider,
                base_url,
                key,
                proxy_token,
                credentials=creds,
                region=region,
            )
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
