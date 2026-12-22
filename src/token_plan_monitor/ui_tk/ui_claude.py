"""Claude Code hookup and live model catalog mixin for the Windows Tk UI."""
from __future__ import annotations

import logging
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import messagebox

from ..core import claude_code
from ..core.claude_controller import ClaudeHookupState
from ..core.controller_base import UiController
from ..core.hookup_presets import resolve_active_plan_type
from ..core.model_catalog import (
    catalog_cache_url_key,
    is_own_local_proxy_url,
    merge_model_options,
    volcengine_plan_catalog_action,
)
from ..core.models import QueryError
from ..providers import get_provider

logger = logging.getLogger(__name__)


class ClaudeUiController(UiController):
    def _claude_ctrl(self) -> ClaudeHookupState:
        runtime = getattr(self._ui, "runtime", None)
        if runtime is not None and getattr(runtime, "claude_state", None) is not None:
            ctrl = runtime.claude_state
        else:
            ctrl = getattr(self._ui, "_claude_controller", None)
            if ctrl is None:
                ctrl = ClaudeHookupState(self._ui.storage, fetch_model_ids_fn=self._ui._fetch_model_ids)
                if hasattr(self._ui, "_claude_drafts"):
                    ctrl.drafts = self._ui._claude_drafts
                if hasattr(self._ui, "_claude_key_drafts"):
                    ctrl.key_drafts = self._ui._claude_key_drafts
                if hasattr(self._ui, "_pending_claude_writes"):
                    ctrl.pending_writes = self._ui._pending_claude_writes
                if hasattr(self._ui, "_catalog_events"):
                    ctrl.catalog_events = self._ui._catalog_events
                if hasattr(self._ui, "_catalog_inflight"):
                    ctrl.catalog_inflight = self._ui._catalog_inflight
                if hasattr(self._ui, "_catalog_status"):
                    ctrl.catalog_status = self._ui._catalog_status
                self._ui._claude_controller = ctrl
        ctrl.fetch_model_ids_fn = self._ui._fetch_model_ids
        ctrl.paths_override = self._ui.claude_paths_override
        return ctrl

    def claude_seed(self, provider: str) -> dict[str, str]:
        """Initial Claude section values for one provider: draft -> live -> prefs."""
        return self._claude_ctrl().claude_seed(provider)

    def effective_claude_options(self, provider: str, base_url: str = ""):
        """Static catalogue merged with any cached live models for the provider."""
        return self._claude_ctrl().effective_claude_options(provider, base_url=base_url)

    def stored_inference_key(self, provider: str) -> str | None:
        """Best-known inference key for the "leave blank to keep" semantics."""
        dialog = self._ui._settings_dialog
        from .hookup_source_bar import active_hookup_account_id
        draft = None if active_hookup_account_id(dialog, provider) else self._claude_ctrl().key_drafts.get(provider)
        return draft or (
            self._ui.inference_key if dialog is not None and dialog.claude_provider == provider else None
        )

    def stash_claude_draft(self, provider: str) -> None:
        """Remember the open form's Claude values before a rebuild or save."""
        dialog = self._ui._settings_dialog
        if dialog is None or dialog.claude_panel is None or dialog.claude_provider != provider:
            return
        _popup, _custom, _base, key_text, prefs = dialog.claude_form_values()
        ctrl = self._claude_ctrl()
        ctrl.drafts[provider] = prefs
        from .hookup_source_bar import active_hookup_account_id
        if key_text.strip() and not active_hookup_account_id(dialog, provider):
            ctrl.key_drafts[provider] = key_text.strip()
        try:
            self._ui.storage.save_claude_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_claude_paths(self) -> tuple[Path, Path]:
        """Resolve both write targets from the real environment at call time."""
        return self._claude_ctrl().resolve_claude_paths()

    def confirm_claude_write(self, lines: list[str]) -> bool:
        """The write confirmation, with an injectable seam for the smoke."""
        if self._ui._confirm_override is not None:
            if callable(self._ui._confirm_override):
                return bool(self._ui._confirm_override(lines))
            return bool(self._ui._confirm_override)
        parent = self._ui.settings_window if self._ui.settings_window is not None else self._ui.root
        return messagebox.askyesno(
            "写入 Claude Code 配置？", "\n".join(lines), parent=parent
        )

    def _running_proxy_info(self) -> tuple[int | None, str]:
        state = getattr(self._ui, "_metered_state", None)
        running = getattr(state, "proxy_running", False)
        port = getattr(state, "proxy_port", None)
        if running is not True or isinstance(port, bool) or not isinstance(port, int) or port <= 0:
            return None, ""
        tok = getattr(state, "proxy_token", None)
        if not tok:
            mon = getattr(self._ui, "metered_monitor", None)
            tok = mon.get_proxy_token() if mon is not None and callable(getattr(mon, "get_proxy_token", None)) else ""
        return port, str(tok or "").strip()

    def _has_active_volcengine_snapshot(self, provider: str) -> bool:
        if provider != "volcengine":
            return False
        multi = getattr(self._ui, "_multi_state", None)
        candidates = (getattr(self._ui, "_state", None), *(getattr(multi, "items", ()) or ()))
        return any(
            it is not None
            and getattr(it, "provider", "") == provider
            and getattr(it, "snapshot", None) is not None
            for it in candidates
        )

    def _active_ark_plan_type(self, provider: str) -> str:
        dialog = self._ui._settings_dialog
        if provider == "volcengine":
            panel = getattr(dialog, "claude_panel", None) if dialog is not None else None
            combo = getattr(panel, "ark_plan_combo", None) if panel is not None else None
            if combo is not None:
                idx = combo.current()
                keys = ("", *claude_code.ARK_PLAN_URLS.keys())
                if idx == 0:
                    return ""
                if 0 < idx < len(keys):
                    return keys[idx]
        multi = getattr(self._ui, "_multi_state", None)
        candidates = (getattr(self._ui, "_state", None), *(getattr(multi, "items", ()) or ()))
        aid = getattr(dialog, "_active_hookup_account_id", None) if dialog is not None else None
        return resolve_active_plan_type(provider, candidates, account_id=aid)

    def _dialog_on_claude(self, provider: str) -> bool:
        dialog = self._ui._settings_dialog
        return bool(
            dialog is not None
            and dialog.window is not None
            and dialog.window.winfo_exists()
            and getattr(dialog, "hookup_target", "claude") == "claude"
            and dialog.claude_provider == provider
            and dialog.claude_panel is not None
        )

    def _sync_refresh_button(self, provider: str) -> None:
        if self._dialog_on_claude(provider):
            panel = self._ui._settings_dialog.claude_panel
            if hasattr(panel, "set_refreshing"):
                panel.set_refreshing(provider in self._ui._catalog_inflight)

    def catalog_status_for(self, provider: str, base_url: str = "") -> tuple[str, str]:
        return self._claude_ctrl().catalog_status_for(provider, base_url=base_url)

    def set_catalog_status(self, provider: str, text: str, tone: str, *, base_url: str = "") -> None:
        self._claude_ctrl().set_catalog_status_entry(provider, text, tone, base_url=base_url)
        if self._dialog_on_claude(provider):
            panel = self._ui._settings_dialog.claude_panel
            cur_url = ""
            if "base_url" in panel.entries and panel.entries["base_url"].winfo_exists():
                cur_url = panel.entries["base_url"].get().strip()
            if (
                base_url
                and cur_url
                and catalog_cache_url_key(cur_url, scope="claude")
                != catalog_cache_url_key(base_url, scope="claude")
            ):
                return
            with suppress(tk.TclError):
                panel.set_status(text, tone)

    def catalog_fetch_target(self, provider: str) -> tuple[str, str]:
        """Resolve (base_url, key) from the live form, then stored defaults."""
        spec = get_provider(provider)
        dialog = self._ui._settings_dialog
        base_url = key = ""
        on_this_provider = self._dialog_on_claude(provider)
        if on_this_provider:
            entries = dialog.claude_panel.entries
            if "base_url" in entries and entries["base_url"].winfo_exists():
                base_url = entries["base_url"].get().strip()
            if "api_key" in entries and entries["api_key"].winfo_exists():
                key = entries["api_key"].get().strip()
        if not base_url:
            region = ""
            if on_this_provider and "claude_region" in dialog.entries and dialog.entries["claude_region"].winfo_exists():
                region = dialog.entries["claude_region"].get().strip()
            base_url = spec.default_claude_base_url(
                region or spec.default_region,
                self._active_ark_plan_type(provider),
            )
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def maybe_auto_fetch(self, provider: str) -> None:
        """Auto-pull on open / provider switch when a key and official URL exist."""
        base_url, key = self.catalog_fetch_target(provider)
        if not base_url:
            return
        volc_plan = (
            provider == "volcengine"
            and volcengine_plan_catalog_action(base_url) is not None
            and self._has_active_volcengine_snapshot(provider)
        )
        if not key and not volc_plan:
            return
        try:
            _origin, is_official = ClaudeHookupState.check_catalog_origin(provider, base_url)
        except QueryError:
            return
        ctrl = self._claude_ctrl()
        if is_official and ctrl.should_auto_fetch(provider, base_url):
            self._start_model_fetch(provider, base_url, key, manual=False)

    def _confirm_catalog_origin(self, provider: str, origin: str) -> bool:
        if getattr(self._ui, "_confirm_override", None) is not None:
            if callable(self._ui._confirm_override):
                return bool(self._ui._confirm_override([origin]))
            return bool(self._ui._confirm_override)
        win = self._ui.settings_window
        parent = win if (win is not None and win.winfo_exists()) else self._ui.root
        return messagebox.askyesno(
            "向自定义地址发送推理 Key？",
            f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。",
            parent=parent,
        )

    def refresh_models(self, provider: str) -> None:
        """Manual refresh button: force a re-pull with the current form values."""
        base_url, key = self.catalog_fetch_target(provider)
        if not base_url:
            self.set_catalog_status(provider, "请先填写或选择 Base URL 再刷新模型", "warning", base_url=base_url)
            return
        proxy_port, proxy_token = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(base_url, proxy_port)
        volc_plan = provider == "volcengine" and volcengine_plan_catalog_action(base_url) is not None
        if not key and not (own_proxy and proxy_token) and not volc_plan:
            self.set_catalog_status(provider, "请先填写推理 API Key", "warning", base_url=base_url)
            return
        try:
            origin, is_official = ClaudeHookupState.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self.set_catalog_status(provider, exc.message, "warning", base_url=base_url)
            return
        if not own_proxy and not is_official:
            if not self._confirm_catalog_origin(provider, origin):
                self.set_catalog_status(provider, "已取消在线刷新", "neutral", base_url=base_url)
                return
            if not self._dialog_on_claude(provider):
                return
        self._start_model_fetch(
            provider, base_url, key, manual=True, proxy_token=proxy_token if own_proxy else ""
        )

    def _start_model_fetch(
        self, provider: str, base_url: str, key: str, *, manual: bool = False, proxy_token: str = ""
    ) -> None:
        self.set_catalog_status(provider, "正在在线获取模型列表…", "neutral", base_url=base_url)
        started = self._claude_ctrl().start_model_fetch(
            provider, base_url, key, manual=manual, proxy_token=proxy_token
        )
        if started:
            self._sync_refresh_button(provider)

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

    def _drain_model_catalog(self) -> None:
        """Apply background fetch results on the Tk thread; never block on it."""
        ctrl = self._claude_ctrl()
        for provider, ids, error in ctrl.drain_catalog_events():
            fetched_url = ctrl.last_fetched_url.get(provider, "")
            if error is not None or not ids:
                err_msg = error or "模型列表为空"
                self.set_catalog_status(
                    provider,
                    self._claude_failure_status(provider, fetched_url, err_msg),
                    "warning",
                    base_url=fetched_url,
                )
                self._sync_refresh_button(provider)
                continue
            self.set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok", base_url=fetched_url
            )
            self._sync_refresh_button(provider)
            if self._dialog_on_claude(provider) and not self._ui._applying_claude:
                panel = self._ui._settings_dialog.claude_panel
                cur_url = ""
                if "base_url" in panel.entries and panel.entries["base_url"].winfo_exists():
                    cur_url = panel.entries["base_url"].get().strip()
                if (
                    fetched_url
                    and cur_url
                    and catalog_cache_url_key(cur_url, scope="claude")
                    != catalog_cache_url_key(fetched_url, scope="claude")
                ):
                    continue
                options = merge_model_options(get_provider(provider).claude_models, ids)
                with suppress(tk.TclError):
                    panel.apply_catalog_options(options)

    def clear_settings_key_drafts(self) -> None:
        """Clear transient inference key drafts and pending writes when Settings closes."""
        self._claude_ctrl().key_drafts.clear()
        self._claude_ctrl().pending_writes.clear()
        codex_ctrl = getattr(self._ui, "codex_ctrl", None)
        if codex_ctrl is not None and hasattr(codex_ctrl, "_codex_ctrl"):
            codex_ctrl._codex_ctrl().key_drafts.clear()
            codex_ctrl._codex_ctrl().pending_writes.clear()
        dialog = getattr(self._ui, "_settings_dialog", None)
        bar = getattr(dialog, "hookup_source_bar", None) if dialog is not None else None
        if bar is not None and hasattr(bar, "clear_secrets"):
            bar.clear_secrets()
