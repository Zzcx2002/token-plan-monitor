"""Codex CLI hookup and live model catalog controller for the Windows Tk UI."""
from __future__ import annotations

import os
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import messagebox

from ..core.codex_controller import CodexHookupState
from ..core.controller_base import UiController
from ..core.hookup_presets import PLAN_ENDPOINT_PRESETS as _PLAN_PRESETS
from ..core.hookup_presets import (
    metered_source_infos_from_state,
    resolve_metered_proxy_fill,
)
from ..core.model_catalog import (
    catalog_cache_url_key,
    is_own_local_proxy_url,
    merge_model_options,
    volcengine_plan_catalog_action,
)
from ..core.models import QueryError
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .settings_codex_page import apply_codex_config, restore_codex_default, show_codex_feedback


class CodexUiController(UiController):
    def _codex_ctrl(self) -> CodexHookupState:
        runtime = getattr(self._ui, "runtime", None)
        if runtime is not None and getattr(runtime, "codex_state", None) is not None:
            ctrl = runtime.codex_state
        else:
            ctrl = getattr(self._ui, "_codex_controller", None)
            if ctrl is None:
                ctrl = CodexHookupState(self._ui.storage)
                if hasattr(self._ui, "_codex_drafts"):
                    ctrl.drafts = self._ui._codex_drafts
                if hasattr(self._ui, "_codex_key_drafts"):
                    ctrl.key_drafts = self._ui._codex_key_drafts
                if hasattr(self._ui, "_pending_codex_writes"):
                    ctrl.pending_writes = self._ui._pending_codex_writes
                self._ui._codex_controller = ctrl
        if getattr(self._ui, "codex_path_override", None) is not None:
            ctrl.path_override = self._ui.codex_path_override
        return ctrl

    def codex_seed(self, provider: str) -> dict[str, str]:
        return self._codex_ctrl().codex_seed(provider)

    def effective_codex_options(self, provider: str, base_url: str = ""):
        return self._codex_ctrl().effective_codex_options(provider, base_url=base_url)

    def stored_codex_inference_key(self, provider: str) -> str | None:
        dialog = self._ui._settings_dialog
        from .hookup_source_bar import active_hookup_account_id
        draft = None if active_hookup_account_id(dialog, provider) else self._codex_ctrl().key_drafts.get(provider)
        return draft or (
            getattr(self._ui, "codex_inference_key", None)
            if dialog is not None and getattr(dialog, "codex_provider", "") == provider
            else None
        )

    def stash_codex_draft(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is None or getattr(dialog, "codex_panel", None) is None or dialog.codex_provider != provider:
            return
        _pm, _cm, _bu, _wa, _as, api_key, _ek, prefs = dialog.codex_panel.form_values()
        ctrl = self._codex_ctrl()
        ctrl.drafts[provider] = prefs
        from .hookup_source_bar import active_hookup_account_id
        if api_key.strip() and not active_hookup_account_id(dialog, provider):
            ctrl.key_drafts[provider] = api_key.strip()
        try:
            self._ui.storage.save_codex_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_codex_path(self) -> Path:
        return self._codex_ctrl().resolve_codex_path()

    def confirm_codex_write(self, lines: list[str], *, title: str = "写入 Codex 配置？") -> bool:
        if getattr(self._ui, "_confirm_override", None) is not None:
            if callable(self._ui._confirm_override):
                return bool(self._ui._confirm_override(lines))
            return bool(self._ui._confirm_override)
        win = self._ui.settings_window
        parent = win if (win is not None and win.winfo_exists()) else self._ui.root
        return messagebox.askyesno(title, "\n".join(lines), parent=parent)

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

    def _dialog_on_codex(self, provider: str) -> bool:
        dialog = self._ui._settings_dialog
        return bool(
            dialog is not None
            and dialog.window is not None
            and dialog.window.winfo_exists()
            and getattr(dialog, "hookup_target", "claude") == "codex"
            and getattr(dialog, "codex_provider", "") == provider
            and getattr(dialog, "codex_panel", None) is not None
        )

    def _sync_codex_refresh_button(self, provider: str) -> None:
        if self._dialog_on_codex(provider):
            panel = self._ui._settings_dialog.codex_panel
            if hasattr(panel, "set_refreshing"):
                panel.set_refreshing(provider in self._codex_ctrl().catalog_inflight)

    def codex_catalog_status_for(self, provider: str, base_url: str = "") -> tuple[str, str]:
        return self._codex_ctrl().catalog_status_for(provider, base_url=base_url)

    def set_codex_catalog_status(self, provider: str, text: str, tone: str, *, base_url: str = "") -> None:
        self._codex_ctrl().set_catalog_status_entry(provider, text, tone, base_url=base_url)
        if self._dialog_on_codex(provider):
            dialog = self._ui._settings_dialog
            cur_url = ""
            if "codex_base_url" in dialog.entries and dialog.entries["codex_base_url"].winfo_exists():
                cur_url = dialog.entries["codex_base_url"].get().strip()
            if (
                base_url
                and cur_url
                and catalog_cache_url_key(cur_url, scope="codex")
                != catalog_cache_url_key(base_url, scope="codex")
            ):
                return
            panel = dialog.codex_panel
            with suppress(tk.TclError):
                panel.set_status(text, tone)

    def _codex_fetch_target(self, provider: str) -> tuple[str, str, str]:
        spec = get_provider(provider)
        dialog = self._ui._settings_dialog
        on_this = self._dialog_on_codex(provider)
        base_url = ""
        if on_this and "codex_base_url" in dialog.entries and dialog.entries["codex_base_url"].winfo_exists():
            base_url = dialog.entries["codex_base_url"].get().strip()
        if not base_url:
            region = (
                dialog.entries["codex_region"].get().strip()
                if on_this and "codex_region" in dialog.entries and dialog.entries["codex_region"].winfo_exists()
                else spec.default_region
            )
            plan_type = ""
            presets = _PLAN_PRESETS.get(provider)
            combo = getattr(dialog.codex_panel, "plan_combo", None) if on_this else None
            if presets and combo is not None:
                idx = combo.current()
                if 0 <= idx < len(presets):
                    plan_type = presets[idx][1]
            base_url = spec.default_codex_base_url(region or spec.default_region, plan_type)
        auth_style = "bearer"
        if on_this and getattr(dialog.codex_panel, "auth_style_var", None) is not None:
            auth_style = dialog.codex_panel.auth_style_var.get().strip() or "bearer"
        if auth_style == "env_key":
            env_name = (
                dialog.entries["codex_env_key"].get().strip()
                if on_this and "codex_env_key" in dialog.entries and dialog.entries["codex_env_key"].winfo_exists()
                else ""
            ) or spec.codex_env_key
            if not env_name:
                return base_url, "", "请先填写环境变量名"
            key = os.environ.get(env_name, "").strip()
            if not key:
                return base_url, "", f"未在环境变量 {env_name} 中检测到密钥"
            return base_url, key, ""
        key = (
            dialog.entries["codex_api_key"].get().strip()
            if on_this and "codex_api_key" in dialog.entries and dialog.entries["codex_api_key"].winfo_exists()
            else ""
        ) or (self.stored_codex_inference_key(provider) or "")
        return base_url, key, ""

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

    def maybe_auto_fetch_codex(self, provider: str) -> None:
        if not provider:
            return
        ctrl = self._codex_ctrl()
        base_url, key, err = self._codex_fetch_target(provider)
        if not base_url:
            return
        volc_plan = (
            provider == "volcengine"
            and volcengine_plan_catalog_action(base_url) is not None
            and self._has_active_volcengine_snapshot(provider)
        )
        if (err or not key) and not volc_plan:
            return
        try:
            _origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError:
            return
        if not is_official or not ctrl.should_auto_fetch(provider, base_url):
            return
        self.set_codex_catalog_status(provider, "正在获取模型列表…", "neutral", base_url=base_url)
        if ctrl.start_model_fetch(provider, base_url, key, manual=False):
            self._sync_codex_refresh_button(provider)

    def refresh_codex_models(self, provider: str) -> None:
        if not self._dialog_on_codex(provider):
            return
        ctrl = self._codex_ctrl()
        base_url, key, target_err = self._codex_fetch_target(provider)
        proxy_port, proxy_token = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(base_url, proxy_port)
        volc_plan = provider == "volcengine" and volcengine_plan_catalog_action(base_url) is not None
        if not base_url:
            self.set_codex_catalog_status(provider, "请先填写 Base URL 再刷新模型", "warning", base_url=base_url)
            return
        if target_err and not (own_proxy and proxy_token) and not volc_plan:
            self.set_codex_catalog_status(provider, target_err, "warning", base_url=base_url)
            return
        if not key and not (own_proxy and proxy_token) and not volc_plan:
            self.set_codex_catalog_status(provider, "请先填写推理 API Key 再刷新模型", "warning", base_url=base_url)
            return
        try:
            origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self.set_codex_catalog_status(provider, exc.message, "warning", base_url=base_url)
            return
        if not own_proxy and not is_official:
            if not self.confirm_codex_write(
                [f"将携带 API Key 访问 {origin} 获取可用模型列表。"],
                title="向第三方接口获取模型？",
            ):
                if self._dialog_on_codex(provider):
                    self.set_codex_catalog_status(provider, "已取消在线刷新", "neutral", base_url=base_url)
                return
            if not self._dialog_on_codex(provider):
                return
        self.set_codex_catalog_status(provider, "正在获取模型列表…", "neutral", base_url=base_url)
        if ctrl.start_model_fetch(provider, base_url, key, manual=True, proxy_token=proxy_token if own_proxy else ""):
            self._sync_codex_refresh_button(provider)

    def _drain_codex_model_catalog(self) -> None:
        ctrl = self._codex_ctrl()
        for provider, ids, error in ctrl.drain_catalog_events():
            fetched_url = ctrl.last_fetched_url.get(provider, "")
            tone = "error" if error is not None or not ids else "ok"
            text = (error or "模型列表获取失败") if tone == "error" else f"已获取 {len(ids)} 个在线模型"
            self.set_codex_catalog_status(provider, text, tone, base_url=fetched_url)
            self._sync_codex_refresh_button(provider)
            if not self._dialog_on_codex(provider) or getattr(self._ui, "_applying_codex", False):
                continue
            dialog = self._ui._settings_dialog
            panel = dialog.codex_panel
            cur_url = ""
            if "codex_base_url" in dialog.entries and dialog.entries["codex_base_url"].winfo_exists():
                cur_url = dialog.entries["codex_base_url"].get().strip()
            if (
                fetched_url
                and cur_url
                and catalog_cache_url_key(cur_url, scope="codex")
                != catalog_cache_url_key(fetched_url, scope="codex")
            ):
                continue
            if tone == "ok" and ids and panel.model_combo.winfo_exists():
                with suppress(tk.TclError):
                    opts = merge_model_options(get_provider(provider).codex_models, ids)
                    panel.options = opts
                    names = [o.id for o in opts]
                    cur_id = panel.model_var.get().strip()
                    panel.model_combo.configure(values=names)
                    custom_entry = dialog.entries.get("codex_custom_model")
                    custom_val = (
                        custom_entry.get().strip()
                        if custom_entry is not None and custom_entry.winfo_exists()
                        else ""
                    )
                    if cur_id and cur_id in names:
                        panel.model_var.set(cur_id)
                    else:
                        if cur_id and not custom_val and custom_entry is not None and custom_entry.winfo_exists():
                            custom_entry.delete(0, "end")
                            custom_entry.insert(0, cur_id)
                        panel.model_var.set(names[0] if names else "")

    def fill_codex_metered_proxy(self, provider: str, *, preferred_account_id: str | None = None) -> None:
        dialog = self._ui._settings_dialog
        if dialog is None or getattr(dialog, "codex_panel", None) is None:
            return
        metered_state = getattr(self._ui, "_metered_state", None)
        tok = getattr(metered_state, "proxy_token", None) or getattr(
            getattr(self._ui.runtime, "metered_monitor", None), "get_proxy_token", lambda: None
        )()
        api_e = dialog.entries.get("codex_api_key")
        entered = (
            api_e.get().strip()
            if api_e is not None and api_e.winfo_exists() and callable(getattr(api_e, "get", None))
            else ""
        )
        has_stored = (
            bool(self.stored_codex_inference_key(provider))
            if (
                getattr(getattr(self._ui, "runtime", None), "codex_state", None) is not None
                or getattr(self._ui, "_codex_controller", None) is not None
                or hasattr(self._ui, "storage")
            )
            else False
        )
        preset = resolve_metered_proxy_fill(
            "codex",
            provider,
            metered_source_infos_from_state(metered_state, excluded_ids=LOCAL_LOG_ACCOUNT_IDS),
            proxy_running=bool(getattr(metered_state, "proxy_running", False)),
            proxy_port=getattr(metered_state, "proxy_port", None),
            proxy_token=str(tok or ""),
            preferred_account_id=preferred_account_id,
            has_existing_key=bool(entered or has_stored),
        )
        if not preset.base_url:
            show_codex_feedback(dialog, preset.feedback_message, preset.feedback_tone)
            return
        if "codex_base_url" in dialog.entries and dialog.entries["codex_base_url"].winfo_exists():
            dialog.entries["codex_base_url"].delete(0, "end")
            dialog.entries["codex_base_url"].insert(0, preset.base_url)
        if preset.api_key and "codex_api_key" in dialog.entries and dialog.entries["codex_api_key"].winfo_exists():
            panel = dialog.codex_panel
            if getattr(panel, "auth_seg", None) is not None and hasattr(panel.auth_seg, "set_selected"):
                panel.auth_seg.set_selected("bearer", animate=False)
            elif getattr(panel, "auth_style_var", None) is not None:
                panel.auth_style_var.set("bearer")
            sync_fn = getattr(panel, "_sync_auth_fields", None)
            if callable(sync_fn):
                sync_fn("bearer")
            dialog.entries["codex_api_key"].delete(0, "end")
            dialog.entries["codex_api_key"].insert(0, preset.api_key)
        show_codex_feedback(dialog, preset.feedback_message, preset.feedback_tone)

    def apply_codex_config(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            apply_codex_config(dialog, self._ui, provider)

    def restore_codex_default(self) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            restore_codex_default(dialog, self._ui)
