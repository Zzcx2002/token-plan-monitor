"""Codex CLI hookup and live model catalog controller for the Windows Tk UI."""
from __future__ import annotations

from pathlib import Path
from tkinter import messagebox

from ..core.codex_cli import metered_proxy_openai_url
from ..core.codex_controller import CodexHookupState
from ..core.model_catalog import merge_model_options
from ..core.models import QueryError
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import get_provider
from .controller_base import UiController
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
                ctrl.drafts = self._ui._codex_drafts
                ctrl.key_drafts = self._ui._codex_key_drafts
                ctrl.pending_writes = self._ui._pending_codex_writes
                self._ui._codex_controller = ctrl
        if getattr(self._ui, "codex_path_override", None) is not None:
            ctrl.path_override = self._ui.codex_path_override
        return ctrl

    def codex_seed(self, provider: str) -> dict[str, str]:
        return self._codex_ctrl().codex_seed(provider)

    def effective_codex_options(self, provider: str):
        return self._codex_ctrl().effective_codex_options(provider)

    def stored_codex_inference_key(self, provider: str) -> str | None:
        dialog = self._ui._settings_dialog
        return self._ui._codex_key_drafts.get(provider) or (
            getattr(self._ui, "codex_inference_key", None)
            if dialog is not None and getattr(dialog, "codex_provider", "") == provider
            else None
        )

    def stash_codex_draft(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is None or getattr(dialog, "codex_panel", None) is None or dialog.codex_provider != provider:
            return
        _pm, _cm, _bu, _wa, _as, api_key, _ek, prefs = dialog.codex_panel.form_values()
        self._ui._codex_drafts[provider] = prefs
        if api_key.strip():
            self._ui._codex_key_drafts[provider] = api_key.strip()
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
        parent = self._ui.settings_window if self._ui.settings_window is not None else self._ui.root
        return messagebox.askyesno(title, "\n".join(lines), parent=parent)

    def codex_catalog_status_for(self, provider: str) -> tuple[str, str]:
        return self._codex_ctrl().catalog_status_for(provider)

    def refresh_codex_models(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is None or getattr(dialog, "codex_panel", None) is None:
            return
        ctrl = self._codex_ctrl()
        if provider in ctrl.catalog_inflight:
            return
        base_url = dialog.entries["codex_base_url"].get().strip() if "codex_base_url" in dialog.entries else ""
        key = (
            dialog.entries["codex_api_key"].get().strip()
            if "codex_api_key" in dialog.entries
            else ""
        ) or (self.stored_codex_inference_key(provider) or "")
        if not base_url:
            show_codex_feedback(dialog, "请先填写 Base URL 再刷新模型", "error")
            return
        if not key:
            show_codex_feedback(dialog, "请先填写推理 API Key 再刷新模型", "error")
            return
        try:
            origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            show_codex_feedback(dialog, exc.message, "error")
            return
        if not is_official:
            if not self.confirm_codex_write(
                [f"将携带 API Key 访问 {origin} 获取可用模型列表。"],
                title="向第三方接口获取模型？",
            ):
                return
        ctrl.catalog_status[provider] = ("正在获取模型列表…", "neutral")
        if dialog.codex_panel.catalog_status_label.winfo_exists():
            dialog.codex_panel.catalog_status_label.configure(text="正在获取模型列表…", style="CardMuted.TLabel")
        ctrl.start_model_fetch(provider, base_url, key)

    def _drain_codex_model_catalog(self) -> None:
        ctrl = self._codex_ctrl()
        for provider, ids, error in ctrl.drain_catalog_events():
            tone = "error" if error is not None or ids is None else "ok"
            text = (error or "模型列表获取失败") if tone == "error" else f"已获取 {len(ids)} 个在线模型"
            ctrl.catalog_status[provider] = (text, tone)
            dialog = self._ui._settings_dialog
            if (
                dialog is not None
                and dialog.window is not None
                and dialog.window.winfo_exists()
                and getattr(dialog, "codex_provider", "") == provider
                and getattr(dialog, "codex_panel", None) is not None
            ):
                panel = dialog.codex_panel
                if panel.catalog_status_label.winfo_exists():
                    style = {"ok": "CardSuccess.TLabel", "error": "CardError.TLabel"}.get(tone, "CardMuted.TLabel")
                    panel.catalog_status_label.configure(text=text, style=style)
                if tone == "ok" and ids is not None and panel.model_combo.winfo_exists():
                    opts = merge_model_options(get_provider(provider).codex_models, ids)
                    panel.options = opts
                    names = [o.id for o in opts]
                    cur_id = panel.model_var.get().strip()
                    panel.model_combo.configure(values=names)
                    if cur_id and cur_id in names:
                        panel.model_var.set(cur_id)
                    elif names:
                        panel.model_var.set(names[0])

    def fill_codex_metered_proxy(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is None or getattr(dialog, "codex_panel", None) is None:
            return
        metered_state = getattr(self._ui, "_metered_state", None)
        port = getattr(metered_state, "proxy_port", None)
        running = bool(getattr(metered_state, "proxy_running", False))
        if not running or not port:
            show_codex_feedback(dialog, "本地计量代理未运行，请先在「按量」页签开启", "warning")
            return
        routable = [
            a for a in getattr(metered_state, "accounts", ())
            if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
        ]
        target = next(
            (a for a in routable if a.config.provider == provider and a.config.enabled),
            next(
                (a for a in routable if a.config.provider == provider),
                next((a for a in routable if a.config.enabled), routable[0] if routable else None),
            ),
        )
        if target is None:
            show_codex_feedback(dialog, "暂无可用的按量账号", "warning")
            return
        url = metered_proxy_openai_url(port, target.config.account_id)
        if "codex_base_url" in dialog.entries and dialog.entries["codex_base_url"].winfo_exists():
            dialog.entries["codex_base_url"].delete(0, "end")
            dialog.entries["codex_base_url"].insert(0, url)
        if (
            target.config.proxy_inject_key
            and "codex_api_key" in dialog.entries
            and dialog.entries["codex_api_key"].winfo_exists()
        ):
            tok = getattr(getattr(self._ui, "_metered_state", None), "proxy_token", None) or getattr(
                self._ui.runtime.metered_monitor, "get_proxy_token", lambda: None
            )()
            if tok:
                panel = dialog.codex_panel
                if getattr(panel, "auth_seg", None) is not None and hasattr(panel.auth_seg, "set_selected"):
                    panel.auth_seg.set_selected("bearer", animate=False)
                elif getattr(panel, "auth_style_var", None) is not None:
                    panel.auth_style_var.set("bearer")
                sync_fn = getattr(panel, "_sync_auth_fields", None)
                if callable(sync_fn):
                    sync_fn("bearer")
                dialog.entries["codex_api_key"].delete(0, "end")
                dialog.entries["codex_api_key"].insert(0, tok)
        show_codex_feedback(dialog, f"已填入本地代理：{url}", "ok")

    def apply_codex_config(self, provider: str) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            apply_codex_config(dialog, self._ui, provider)

    def restore_codex_default(self) -> None:
        dialog = self._ui._settings_dialog
        if dialog is not None:
            restore_codex_default(dialog, self._ui)
