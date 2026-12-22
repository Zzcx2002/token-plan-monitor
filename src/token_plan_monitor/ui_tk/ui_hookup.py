"""Generic multi-CLI hookup (Hermes / OpenClaw) controller for Windows Tk UI."""
from __future__ import annotations

import os
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import messagebox

from ..core import claude_code, codex_cli, hermes_cli, openclaw_cli
from ..core.claude_code import ClaudeConfigError
from ..core.codex_cli import CodexConfigError
from ..core.controller_base import UiController
from ..core.hermes_cli import HERMES_MANAGED_PREFIX, HermesConfigError
from ..core.hookup_presets import metered_source_infos_from_state, resolve_active_plan_type, resolve_metered_proxy_fill
from ..core.hookup_state import AgentHookupState
from ..core.hookup_targets import GENERIC_HOOKUP_TARGET_IDS, get_hookup_target
from ..core.model_catalog import (
    catalog_cache_url_key,
    is_own_local_proxy_url,
    merge_model_options,
    volcengine_plan_catalog_action,
)
from ..core.models import QueryError
from ..core.openclaw_cli import OPENCLAW_MANAGED_PREFIX, OpenClawConfigError, OpenClawPaths
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .agent_hookup_page import apply_hookup_config, restore_hookup_default, show_hookup_feedback


class GenericHookupUiController(UiController):
    """Coordinates Hermes / OpenClaw draft state, catalog fetches, and config writes."""

    def _state_for(self, target_id: str) -> AgentHookupState:
        runtime = getattr(self._ui, "runtime", None)
        states = getattr(runtime, "hookup_states", None)
        if isinstance(states, dict) and isinstance(states.get(target_id), AgentHookupState):
            ctrl = states[target_id]
        else:
            cache: dict[str, AgentHookupState] = getattr(self._ui, "_generic_hookup_states", {})
            if target_id not in cache:
                cache[target_id] = AgentHookupState(self._ui.storage, target_id)
                self._ui._generic_hookup_states = cache
            ctrl = cache[target_id]
        overrides = getattr(self._ui, "hookup_path_overrides", None)
        if isinstance(overrides, dict) and target_id in overrides:
            ctrl.set_path_override(target_id, overrides[target_id])
        return ctrl

    def seed(self, target_id: str, provider: str) -> dict[str, str]:
        return self._state_for(target_id).seed(provider, target_id=target_id)

    def effective_options(self, target_id: str, provider: str, *, base_url: str = "", api_mode: str = ""):
        return self._state_for(target_id).effective_options(provider, base_url=base_url, api_mode=api_mode, target_id=target_id)

    def stored_inference_key(self, target_id: str, provider: str) -> str | None:
        dialog = self._ui._settings_dialog
        from .hookup_source_bar import active_hookup_account_id
        key = None if active_hookup_account_id(dialog, provider) else self._state_for(target_id).key_drafts.get((target_id, provider))
        if key:
            return key
        if dialog is not None and getattr(dialog, "hookup_provider", {}).get(target_id) == provider:
            return getattr(self._ui, "hookup_inference_key", None)
        return None

    def stash_draft(self, target_id: str, provider: str) -> None:
        dialog = self._ui._settings_dialog
        panel = getattr(dialog, "hookup_panel", None) if dialog is not None else None
        if dialog is None or panel is None or panel.target_id != target_id or panel.provider != provider:
            return
        _pm, _cm, _bu, _am, _as, api_key, _ek, prefs = panel.form_values()
        state = self._state_for(target_id)
        state.drafts[(target_id, provider)] = prefs
        from .hookup_source_bar import active_hookup_account_id
        if api_key.strip() and not active_hookup_account_id(dialog, provider):
            state.key_drafts[(target_id, provider)] = api_key.strip()
        try:
            self._ui.storage.save_hookup_prefs(prefs, target_id, provider)
        except QueryError:
            pass

    def clear_settings_key_drafts(self) -> None:
        for tid in GENERIC_HOOKUP_TARGET_IDS:
            self._state_for(tid).key_drafts.clear()

    def resolve_path(self, target_id: str) -> Path | OpenClawPaths:
        return self._state_for(target_id).resolve_path(target_id)

    def display_path(self, target_id: str) -> Path:
        return self._state_for(target_id).display_path(target_id)

    def target_status_badge(self, target_id: str) -> tuple[str, str]:
        if target_id == "claude":
            try:
                settings_path = self._ui.claude_ctrl.resolve_claude_paths()[0]
                if settings_path.exists():
                    doc, _ = claude_code.read_document_at(settings_path)
                    env = doc.get("env") if isinstance(doc, dict) else None
                    if isinstance(env, dict) and str(env.get(claude_code.ENV_BASE_URL) or "").strip():
                        return ("已切源", "ok")
                    return ("原生默认", "neutral")
                return ("原生默认", "neutral") if settings_path.parent.exists() else ("未检测到", "neutral")
            except (ClaudeConfigError, QueryError, AttributeError):
                return ("未检测到", "neutral")
        if target_id == "codex":
            try:
                cfg_path = self._ui.codex_ctrl.resolve_codex_path()
                if cfg_path.exists():
                    doc, _, _ = codex_cli.read_codex_document_version(cfg_path)
                    return ("已切源", "ok") if isinstance(doc, dict) and doc.get("model_provider") else ("原生默认", "neutral")
                return ("原生默认", "neutral") if cfg_path.parent.exists() else ("未检测到", "neutral")
            except (CodexConfigError, QueryError, AttributeError):
                return ("未检测到", "neutral")
        try:
            resolved = self.resolve_path(target_id)
            if target_id == "hermes" and isinstance(resolved, Path):
                doc, _, _ = hermes_cli.read_hermes_document(resolved)
                prov = (doc.get("model") or {}).get("provider", "") if isinstance(doc.get("model"), dict) else ""
                if isinstance(prov, str) and prov.startswith(HERMES_MANAGED_PREFIX):
                    return (f"已托管 · {prov}", "ok")
                return ("未写入", "neutral")
            if target_id == "openclaw" and isinstance(resolved, OpenClawPaths):
                cfg, _, _, _ = openclaw_cli.read_openclaw_config(resolved)
                defaults = (cfg.get("agents") or {}).get("defaults") if isinstance(cfg.get("agents"), dict) else {}
                primary = (defaults.get("model") or {}).get("primary", "") if isinstance(defaults, dict) and isinstance(defaults.get("model"), dict) else ""
                if isinstance(primary, str) and primary.startswith(OPENCLAW_MANAGED_PREFIX):
                    return ("已托管 · 热加载", "ok")
                return ("热加载", "info")
        except (HermesConfigError, OpenClawConfigError, QueryError):
            return ("读取异常", "warning")
        return ("未写入", "neutral")

    def confirm_write(self, lines: list[str], *, title: str = "确认写入配置？") -> bool:
        override = getattr(self._ui, "_confirm_override", None)
        if override is not None:
            return bool(override(lines)) if callable(override) else bool(override)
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

    def _dialog_on_target(self, target_id: str, provider: str) -> bool:
        dialog = self._ui._settings_dialog
        panel = getattr(dialog, "hookup_panel", None) if dialog is not None else None
        return bool(
            dialog is not None
            and dialog.window is not None
            and dialog.window.winfo_exists()
            and getattr(dialog, "hookup_target", "claude") == target_id
            and panel is not None
            and panel.target_id == target_id
            and panel.provider == provider
        )

    def _sync_refresh_button(self, target_id: str, provider: str) -> None:
        if self._dialog_on_target(target_id, provider):
            self._ui._settings_dialog.hookup_panel.set_refreshing(
                provider in self._state_for(target_id).catalog_inflight
            )

    def catalog_status_for(self, target_id: str, provider: str, *, base_url: str = "", api_mode: str = "") -> tuple[str, str]:
        state = self._state_for(target_id)
        state.sync_catalog_scope(api_mode, target_id=target_id)
        return state.catalog_status_for(provider, base_url=base_url)

    def set_catalog_status(
        self, target_id: str, provider: str, text: str, tone: str, *, base_url: str = "", api_mode: str = ""
    ) -> None:
        state = self._state_for(target_id)
        scope = state.sync_catalog_scope(api_mode, target_id=target_id)
        state.set_catalog_status_entry(provider, text, tone, base_url=base_url)
        if self._dialog_on_target(target_id, provider):
            dialog = self._ui._settings_dialog
            cur_url = dialog.entries["hookup_base_url"].get().strip() if "hookup_base_url" in dialog.entries and dialog.entries["hookup_base_url"].winfo_exists() else ""
            if base_url and cur_url and catalog_cache_url_key(cur_url, scope=scope) != catalog_cache_url_key(base_url, scope=scope):
                return
            with suppress(tk.TclError):
                dialog.hookup_panel.set_status(text, tone)

    def _fetch_target(self, target_id: str, provider: str) -> tuple[str, str, str, str]:
        spec = get_provider(provider)
        target = get_hookup_target(target_id)
        dialog = self._ui._settings_dialog
        on_this = self._dialog_on_target(target_id, provider)
        api_mode = dialog.hookup_panel.selected_api_mode() if on_this else target.default_api_mode
        base_url = dialog.entries["hookup_base_url"].get().strip() if on_this and "hookup_base_url" in dialog.entries and dialog.entries["hookup_base_url"].winfo_exists() else ""
        if not base_url:
            region = dialog.entries["hookup_region"].get().strip() if on_this and "hookup_region" in dialog.entries and dialog.entries["hookup_region"].winfo_exists() else spec.default_region
            multi = getattr(self._ui, "_multi_state", None)
            cands = (getattr(self._ui, "_state", None), *(getattr(multi, "items", ()) or ()))
            pt = resolve_active_plan_type(provider, cands, account_id=getattr(dialog, "_active_hookup_account_id", None) if dialog is not None else None)
            base_url = spec.default_hookup_base_url(region or spec.default_region, api_mode=api_mode, plan_type=pt)
        auth_style = dialog.hookup_panel.auth_style_var.get().strip() if on_this else target.default_auth_style
        if auth_style == "env_key":
            env_name = (dialog.entries["hookup_env_key"].get().strip() if on_this and "hookup_env_key" in dialog.entries and dialog.entries["hookup_env_key"].winfo_exists() else "") or spec.codex_env_key
            if not env_name:
                return base_url, api_mode, "", "请先填写环境变量名"
            key = os.environ.get(env_name, "").strip()
            return (base_url, api_mode, key, "") if key else (base_url, api_mode, "", f"未在环境变量 {env_name} 中检测到密钥")
        key = (dialog.entries["hookup_api_key"].get().strip() if on_this and "hookup_api_key" in dialog.entries and dialog.entries["hookup_api_key"].winfo_exists() else "") or (self.stored_inference_key(target_id, provider) or "")
        return base_url, api_mode, key, ""

    def maybe_auto_fetch(self, target_id: str, provider: str) -> None:
        if target_id not in GENERIC_HOOKUP_TARGET_IDS or not provider:
            return
        state = self._state_for(target_id)
        base_url, api_mode, key, err = self._fetch_target(target_id, provider)
        if not base_url or (err or not key):
            return
        try:
            _origin, is_official = state.check_catalog_origin(provider, base_url, api_mode=api_mode, target_id=target_id)
        except QueryError:
            return
        state.sync_catalog_scope(api_mode, target_id=target_id)
        if not is_official or not state.should_auto_fetch(provider, base_url):
            return
        self.set_catalog_status(target_id, provider, "正在获取模型列表…", "neutral", base_url=base_url, api_mode=api_mode)
        if state.start_model_fetch(provider, base_url, key, manual=False):
            self._sync_refresh_button(target_id, provider)

    def refresh_models(self, target_id: str, provider: str) -> None:
        if not self._dialog_on_target(target_id, provider):
            return
        state = self._state_for(target_id)
        base_url, api_mode, key, err = self._fetch_target(target_id, provider)
        proxy_port, proxy_token = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(base_url, proxy_port)
        volc_plan = provider == "volcengine" and volcengine_plan_catalog_action(base_url) is not None
        if not base_url:
            self.set_catalog_status(target_id, provider, "请先填写 Base URL 再刷新模型", "warning", api_mode=api_mode)
            return
        if err and not (own_proxy and proxy_token) and not volc_plan:
            self.set_catalog_status(target_id, provider, err, "warning", base_url=base_url, api_mode=api_mode)
            return
        if not key and not (own_proxy and proxy_token) and not volc_plan:
            self.set_catalog_status(target_id, provider, "请先填写推理 API Key 再刷新模型", "warning", base_url=base_url, api_mode=api_mode)
            return
        try:
            origin, is_official = state.check_catalog_origin(provider, base_url, api_mode=api_mode, target_id=target_id)
        except QueryError as exc:
            self.set_catalog_status(target_id, provider, exc.message, "warning", base_url=base_url, api_mode=api_mode)
            return
        if not own_proxy and not is_official:
            if not self.confirm_write([f"将携带 API Key 访问非官方域名 {origin} 获取可用模型列表。"], title="向第三方接口获取模型？"):
                self.set_catalog_status(target_id, provider, "已取消在线刷新", "neutral", base_url=base_url, api_mode=api_mode)
                return
            if not self._dialog_on_target(target_id, provider):
                return
        state.sync_catalog_scope(api_mode, target_id=target_id)
        self.set_catalog_status(target_id, provider, "正在获取模型列表…", "neutral", base_url=base_url, api_mode=api_mode)
        if state.start_model_fetch(provider, base_url, key, manual=True, proxy_token=proxy_token if own_proxy else ""):
            self._sync_refresh_button(target_id, provider)

    def drain_model_catalog(self) -> None:
        for tid in GENERIC_HOOKUP_TARGET_IDS:
            state = self._state_for(tid)
            for provider, ids, error in state.drain_catalog_events():
                fetched_url = state.last_fetched_url.get(provider, "")
                fetched_scope = state.last_fetched_scope.get(provider, state._catalog_scope)
                if error is not None or not ids:
                    tone, text = "error", (error or "模型列表获取失败")
                else:
                    tone, text = "ok", f"已获取 {len(ids)} 个在线模型"
                state.set_catalog_status_entry(provider, text, tone, base_url=fetched_url, scope=fetched_scope)
                self._sync_refresh_button(tid, provider)
                if not self._dialog_on_target(tid, provider) or getattr(self._ui, "_applying_hookup", False):
                    continue
                dialog = self._ui._settings_dialog
                panel = dialog.hookup_panel
                cur_scope = get_hookup_target(tid).catalog_scope_for(panel.selected_api_mode())
                if fetched_scope != cur_scope:
                    continue
                cur_url = dialog.entries["hookup_base_url"].get().strip() if "hookup_base_url" in dialog.entries and dialog.entries["hookup_base_url"].winfo_exists() else ""
                if fetched_url and cur_url and catalog_cache_url_key(cur_url, scope=cur_scope) != catalog_cache_url_key(fetched_url, scope=cur_scope):
                    continue
                with suppress(tk.TclError):
                    panel.set_status(text, tone)
                if tone == "ok" and ids:
                    spec = get_provider(provider)
                    static = spec.claude_models if cur_scope == "anthropic" else spec.codex_models
                    with suppress(tk.TclError):
                        panel.apply_catalog_options(merge_model_options(static, ids))

    def fill_metered_proxy(self, target_id: str, provider: str, *, preferred_account_id: str | None = None) -> None:
        dialog = self._ui._settings_dialog
        panel = getattr(dialog, "hookup_panel", None) if dialog is not None else None
        if dialog is None or panel is None:
            return
        metered_state = getattr(self._ui, "_metered_state", None)
        tok = getattr(metered_state, "proxy_token", None) or getattr(getattr(self._ui.runtime, "metered_monitor", None), "get_proxy_token", lambda: None)()
        entered = dialog.entries["hookup_api_key"].get().strip() if "hookup_api_key" in dialog.entries and dialog.entries["hookup_api_key"].winfo_exists() else ""
        preset = resolve_metered_proxy_fill(
            target_id, provider, metered_source_infos_from_state(metered_state, excluded_ids=LOCAL_LOG_ACCOUNT_IDS),
            proxy_running=bool(getattr(metered_state, "proxy_running", False)),
            proxy_port=getattr(metered_state, "proxy_port", None), proxy_token=str(tok or ""),
            preferred_account_id=preferred_account_id, api_mode=panel.selected_api_mode(),
            has_existing_key=bool(entered or self.stored_inference_key(target_id, provider)),
        )
        if not preset.base_url:
            show_hookup_feedback(dialog, preset.feedback_message, preset.feedback_tone)
            return
        if "hookup_base_url" in dialog.entries and dialog.entries["hookup_base_url"].winfo_exists():
            dialog.entries["hookup_base_url"].delete(0, "end")
            dialog.entries["hookup_base_url"].insert(0, preset.base_url)
        if preset.api_key and "hookup_api_key" in dialog.entries and dialog.entries["hookup_api_key"].winfo_exists():
            panel.auth_seg.set_selected("api_key", animate=False)
            panel._sync_auth_fields("api_key")
            dialog.entries["hookup_api_key"].delete(0, "end")
            dialog.entries["hookup_api_key"].insert(0, preset.api_key)
        show_hookup_feedback(dialog, preset.feedback_message, preset.feedback_tone)

    def apply_config(self, target_id: str, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            apply_hookup_config(dialog, self._ui, target_id, provider)

    def restore_default(self, target_id: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            restore_hookup_default(dialog, self._ui, target_id)
