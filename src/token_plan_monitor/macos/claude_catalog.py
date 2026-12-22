"""Async model-catalog fetch, status, and popup update helpers for Claude Code settings."""
from __future__ import annotations

import AppKit as A

from ..core import claude_code
from ..core.hookup_presets import resolve_active_plan_type
from ..core.model_catalog import (
    catalog_cache_url_key,
    is_own_local_proxy_url,
    merge_model_options,
    volcengine_plan_catalog_action,
)
from ..core.models import QueryError
from ..providers import get_provider
from . import theme as T
from .controller_base import resolve_running_proxy_token
from .widgets import SECONDARY


def _is_event_tracking_mode() -> bool:
    try:
        run_loop = A.NSRunLoop.currentRunLoop()
        mode = run_loop.currentMode() if run_loop is not None else None
        tracking = getattr(A, "NSEventTrackingRunLoopMode", None)
        return bool(tracking and mode == tracking)
    except Exception:
        # Safe fallback when run-loop mode probe is unavailable outside AppKit loop.
        return False


class ClaudeCatalogMixin:
    """Mixin providing live model-catalog status, fetch, and popup refresh for ClaudeSettingsController."""

    def _running_proxy_info(self) -> tuple[int | None, str]:
        state = getattr(self._ui, "metered_state", None)
        running = getattr(state, "proxy_running", False)
        port = getattr(state, "proxy_port", None)
        if running is not True or isinstance(port, bool) or not isinstance(port, int) or port <= 0:
            return None, ""
        token = resolve_running_proxy_token(self._ui)
        return port, token.strip()

    def _has_active_volcengine_snapshot(self, provider: str) -> bool:
        if provider != "volcengine":
            return False
        multi = getattr(self._ui, "multi_state", None)
        candidates = (getattr(self._ui, "state", None), *(getattr(multi, "items", ()) or ()))
        return any(
            it is not None
            and getattr(it, "provider", "") == provider
            and getattr(it, "snapshot", None) is not None
            for it in candidates
        )

    def _active_ark_plan_type(self, provider: str) -> str:
        if provider == "volcengine":
            popup = getattr(self._ui, "ark_plan_popup", None)
            if (
                popup is not None
                and getattr(self._ui, "claude_provider", "") == provider
                and "base_url" in getattr(self._ui, "fields", {})
            ):
                idx = int(popup.indexOfSelectedItem())
                keys = ("", *claude_code.ARK_PLAN_URLS.keys())
                if idx == 0:
                    return ""
                if 0 < idx < len(keys):
                    return keys[idx]
        multi = getattr(self._ui, "multi_state", None)
        candidates = (getattr(self._ui, "state", None), *(getattr(multi, "items", ()) or ()))
        return resolve_active_plan_type(provider, candidates, account_id=getattr(self._ui, "_active_hookup_account_id", None))

    def _sync_claude_refresh_button(self, provider: str | None = None) -> None:
        btn = getattr(self._ui, "model_refresh_button", None)
        if btn is None:
            return
        prov = provider or getattr(self._ui, "claude_provider", "")
        busy = prov in self._ui._catalog_inflight
        btn.setEnabled_(not busy)
        btn.setTitle_("刷新中…" if busy else "刷新模型列表")

    def _catalog_status_for(self, provider, base_url: str = ""):
        return self._claude_ctrl().catalog_status_for(provider, base_url=base_url)

    def _set_catalog_status(self, provider, text, tone, *, base_url: str = ""):
        self._claude_ctrl().set_catalog_status_entry(provider, text, tone, base_url=base_url)
        if (self._ui.settings is not None and self._ui.settings.isVisible()
                and getattr(self._ui, "hookup_target", "claude") == "claude"
                and self._ui.claude_provider == provider
                and not getattr(self._ui, "_applying_claude", False)
                and "model" in self._ui.fields
                and self._ui.model_status_label is not None):
            cur_url = str(self._ui.fields["base_url"].stringValue()).strip() if "base_url" in self._ui.fields else ""
            if (
                base_url
                and cur_url
                and catalog_cache_url_key(cur_url, scope="claude") != catalog_cache_url_key(base_url, scope="claude")
            ):
                return
            color = SECONDARY if tone == "neutral" else T.tone(tone)
            self._ui.model_status_label.setTextColor_(color)
            self._ui.model_status_label.setStringValue_(text)
            self._ui.model_status_label.setToolTip_(text)

    def _catalog_fetch_target(self, provider):
        """Resolve (base_url, key) for a fetch from the live form, then defaults."""
        spec = get_provider(provider)
        base_url = key = ""
        on_this_provider = (getattr(self._ui, "settings", None) is not None
                            and self._ui.claude_provider == provider)
        if on_this_provider and "base_url" in self._ui.fields:
            base_url = str(self._ui.fields["base_url"].stringValue()).strip()
            key = str(self._ui.fields["api_key"].stringValue()).strip()
        if not base_url:
            region = ""
            if on_this_provider and "claude_region" in self._ui.fields:
                region = str(self._ui.fields["claude_region"].stringValue()).strip()
            base_url = spec.default_claude_base_url(
                region or spec.default_region,
                self._active_ark_plan_type(provider),
            )
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def _maybe_auto_fetch(self, provider):
        """Auto-pull on open / provider switch, only when a key and official URL exist."""
        if provider in self._ui._catalog_inflight and getattr(self._ui, "settings", None) is None:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not base_url:
            return
        volc_plan = (
            provider == "volcengine"
            and volcengine_plan_catalog_action(base_url) is not None
            and self._has_active_volcengine_snapshot(provider)
        )
        if not key and not volc_plan:
            return
        ctrl = self._claude_ctrl()
        try:
            _origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError:
            return
        if not is_official:
            return
        if hasattr(ctrl, "should_auto_fetch") and not ctrl.should_auto_fetch(provider, base_url):
            return
        self._start_model_fetch(provider, base_url, key)

    def refresh_models(self):
        """Manual refresh button: force a re-pull with the current form values."""
        provider = self._ui.claude_provider
        if provider in self._ui._catalog_inflight and getattr(self._ui, "settings", None) is None:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not base_url:
            self._set_catalog_status(provider, "请先填写或选择 Base URL 再刷新模型", "warning", base_url=base_url)
            return
        proxy_port, proxy_token = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(base_url, proxy_port)
        volc_plan = provider == "volcengine" and volcengine_plan_catalog_action(base_url) is not None
        if not key and not (own_proxy and proxy_token) and not volc_plan:
            self._set_catalog_status(provider, "请先填写推理 API Key", "warning", base_url=base_url)
            return
        ctrl = self._claude_ctrl()
        try:
            origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self._set_catalog_status(provider, exc.message, "warning", base_url=base_url)
            return
        if not own_proxy and not is_official:
            if not self.confirm_catalog_origin(provider, origin):
                self._set_catalog_status(provider, "已取消在线刷新", "neutral", base_url=base_url)
                return
            if (
                isinstance(getattr(self._ui, "fields", None), dict)
                and self._ui.settings is not None
                and (
                    not self._ui.settings.isVisible()
                    or getattr(self._ui, "hookup_target", "claude") != "claude"
                    or self._ui.claude_provider != provider
                )
            ):
                return
        self._start_model_fetch(
            provider, base_url, key, manual=True, proxy_token=proxy_token if own_proxy else ""
        )

    def confirm_catalog_origin(self, provider, origin):
        override = getattr(self._ui, "_confirm_override", None)
        if override is not None:
            return bool(override([origin])) if callable(override) else bool(override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_("向自定义地址发送推理 Key？")
        box.setInformativeText_(f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。")
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("发送并刷新")
        return box.runModal() == A.NSAlertSecondButtonReturn

    def _start_model_fetch(self, provider, base_url, key, *, manual: bool = False, proxy_token: str = ""):
        self._set_catalog_status(provider, "正在在线获取模型列表…", "neutral", base_url=base_url)
        ctrl = self._claude_ctrl()
        started = ctrl.start_model_fetch(provider, base_url, key, manual=manual, proxy_token=proxy_token)
        if started is not False:
            self._sync_claude_refresh_button(provider)

    def _claude_failure_status(self, provider: str, base_url: str, error: str) -> str:
        try:
            cached = self._ui.storage.load_model_catalog(provider, scope="claude", base_url=base_url)
        except (TypeError, QueryError):
            cached = ()
        if cached:
            return f"在线获取失败：{error}，保留已缓存清单"
        if get_provider(provider).claude_models:
            return f"在线获取失败：{error}，已用内置清单"
        return f"在线获取失败：{error}"

    def drain_model_catalog(self):
        ctrl = self._claude_ctrl()
        pending = getattr(self._ui, "_pending_claude_popup_apply", None)
        if pending is not None and not _is_event_tracking_mode():
            prov, fetched_url, options = pending
            self._ui._pending_claude_popup_apply = None
            if (self._ui.settings is not None and self._ui.settings.isVisible()
                    and getattr(self._ui, "hookup_target", "claude") == "claude"
                    and self._ui.claude_provider == prov
                    and "model" in self._ui.fields
                    and not self._ui._applying_claude):
                cur_url = str(self._ui.fields["base_url"].stringValue()).strip() if "base_url" in self._ui.fields else ""
                if not fetched_url or not cur_url or catalog_cache_url_key(cur_url, scope="claude") == catalog_cache_url_key(fetched_url, scope="claude"):
                    self._apply_catalog_options(options)

        for provider, ids, error in ctrl.drain_catalog_events():
            fetched_url = ctrl.last_fetched_url.get(provider, "")
            if error is not None or not ids:
                err_msg = error or "模型列表为空"
                self._set_catalog_status(
                    provider,
                    self._claude_failure_status(provider, fetched_url, err_msg),
                    "warning",
                    base_url=fetched_url,
                )
                self._sync_claude_refresh_button(provider)
                continue
            self._set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok", base_url=fetched_url)
            self._sync_claude_refresh_button(provider)
            if (self._ui.settings is not None and self._ui.settings.isVisible()
                    and getattr(self._ui, "hookup_target", "claude") == "claude"
                    and self._ui.claude_provider == provider
                    and "model" in self._ui.fields
                    and not self._ui._applying_claude):
                cur_url = str(self._ui.fields["base_url"].stringValue()).strip() if "base_url" in self._ui.fields else ""
                if fetched_url and cur_url and catalog_cache_url_key(cur_url, scope="claude") != catalog_cache_url_key(fetched_url, scope="claude"):
                    continue
                options = merge_model_options(get_provider(provider).claude_models, ids)
                if _is_event_tracking_mode():
                    self._ui._pending_claude_popup_apply = (provider, fetched_url, options)
                else:
                    self._apply_catalog_options(options)

    def clear_settings_key_drafts(self) -> None:
        """Clear transient inference key drafts and pending writes when Settings closes."""
        self._claude_ctrl().key_drafts.clear()
        self._claude_ctrl().pending_writes.clear()
        codex_ctrl = getattr(self._ui, "codex_ctrl", None)
        if codex_ctrl is not None and hasattr(codex_ctrl, "_codex_ctrl"):
            codex_ctrl._codex_ctrl().key_drafts.clear()
            codex_ctrl._codex_ctrl().pending_writes.clear()
        from .hookup_source_bar import clear_hookup_source_secrets
        clear_hookup_source_secrets(self._ui)

    def _apply_catalog_options(self, options):
        """Rebuild just the model popups in place, preserving the selection.

        A full form rebuild would discard typing in the credential fields and
        bounce focus, so only the popups are touched. A selected model the plan
        no longer offers is demoted to the custom field rather than lost.
        """
        if (self._ui.model_popup is None or self._ui.auto_popup is None
                or self._ui.subagent_popup is None):
            return
        popup, custom, _base, _key, prefs = self.claude_form_values()
        known = [option.id for option in options]
        self._ui._model_popups["model"].repopulate(options, known, popup, custom, self._ui.fields)
        self._ui._model_popups["auto_model"].repopulate(
            options, known,
            prefs.auto_mode_custom_model or prefs.auto_mode_model,
            prefs.auto_mode_custom_model, self._ui.fields)
        self._ui._model_popups["subagent_model"].repopulate(
            options, known,
            prefs.subagent_custom_model or prefs.subagent_model,
            prefs.subagent_custom_model, self._ui.fields)
        self._ui._claude_options = options
