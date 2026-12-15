"""Async model-catalog fetch, status, and popup update helpers for Claude Code settings."""
from __future__ import annotations

import AppKit as A

from ..core.model_catalog import catalog_origin, merge_model_options, official_catalog
from ..core.models import QueryError
from ..providers import get_provider
from . import theme as T
from .widgets import SECONDARY


class ClaudeCatalogMixin:
    """Mixin providing live model-catalog status, fetch, and popup refresh for ClaudeSettingsController."""

    # Fetching runs on a daemon thread and only ever hands results back through
    # _catalog_events; every Cocoa mutation happens in drain_model_catalog on the
    # main tick. A failure keeps the static catalogue, so the dialog never blocks
    # on the network and never loses its model list.

    def _catalog_status_for(self, provider):
        if provider in self._ui._catalog_status:
            return self._ui._catalog_status[provider]
        try:
            fetched = self._ui.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def _set_catalog_status(self, provider, text, tone):
        self._ui._catalog_status[provider] = (text, tone)
        if (self._ui.settings is not None and self._ui.settings.isVisible()
                and getattr(self._ui, "hookup_target", "claude") == "claude"
                and self._ui.claude_provider == provider
                and "model" in self._ui.fields
                and self._ui.model_status_label is not None):
            color = SECONDARY if tone == "neutral" else T.tone(tone)
            self._ui.model_status_label.setTextColor_(color)
            self._ui.model_status_label.setStringValue_(text)
            self._ui.model_status_label.setToolTip_(text)

    def _catalog_fetch_target(self, provider):
        """Resolve (base_url, key) for a fetch from the live form, then defaults."""
        spec = get_provider(provider)
        base_url = key = ""
        on_this_provider = (self._ui.settings is not None
                            and self._ui.claude_provider == provider)
        if on_this_provider and "base_url" in self._ui.fields:
            base_url = str(self._ui.fields["base_url"].stringValue()).strip()
            key = str(self._ui.fields["api_key"].stringValue()).strip()
        if not base_url:
            region = ""
            if on_this_provider and "claude_region" in self._ui.fields:
                region = str(self._ui.fields["claude_region"].stringValue()).strip()
            base_url = spec.default_claude_base_url(region or spec.default_region)
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def _maybe_auto_fetch(self, provider):
        """Auto-pull on open / provider switch, only when a key and URL exist."""
        if provider in self._ui._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError:
            return
        if official_catalog(provider, base_url, origin):
            self._start_model_fetch(provider, base_url, key)

    def refresh_models(self):
        """Manual refresh button: force a re-pull with the current form values."""
        provider = self._ui.claude_provider
        if provider in self._ui._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            self._set_catalog_status(provider, "请先填写推理 API Key", "warning")
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError as exc:
            self._set_catalog_status(provider, exc.message, "warning")
            return
        if not official_catalog(provider, base_url, origin):
            if not self.confirm_catalog_origin(provider, origin):
                self._set_catalog_status(provider, "已取消在线刷新", "neutral")
                return
        self._start_model_fetch(provider, base_url, key)

    def confirm_catalog_origin(self, provider, origin):
        box = A.NSAlert.alloc().init()
        box.setMessageText_("向自定义地址发送推理 Key？")
        box.setInformativeText_(f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。")
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("发送并刷新")
        return box.runModal() == A.NSAlertSecondButtonReturn

    def _start_model_fetch(self, provider, base_url, key):
        self._set_catalog_status(provider, "正在在线获取模型列表…", "neutral")
        self._claude_ctrl().start_model_fetch(provider, base_url, key)

    def drain_model_catalog(self):
        for provider, ids, error in self._claude_ctrl().drain_catalog_events():
            if error is not None:
                self._set_catalog_status(
                    provider, f"在线获取失败：{error}，已用内置清单", "warning")
                continue
            assert ids is not None
            self._set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok")
            if (self._ui.settings is not None and self._ui.settings.isVisible()
                    and getattr(self._ui, "hookup_target", "claude") == "claude"
                    and self._ui.claude_provider == provider
                    and "model" in self._ui.fields
                    and not self._ui._applying_claude):
                options = merge_model_options(get_provider(provider).claude_models, ids)
                self._apply_catalog_options(options)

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
