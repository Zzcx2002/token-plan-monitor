"""Claude Code hookup and live model catalog mixin for the Windows Tk UI."""
from __future__ import annotations

import logging
from pathlib import Path
from tkinter import messagebox

from ..core.claude_controller import ClaudeHookupState
from ..core.model_catalog import merge_model_options
from ..core.models import QueryError
from ..providers import get_provider
from .controller_base import UiController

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
                ctrl.drafts = self._ui._claude_drafts
                ctrl.key_drafts = self._ui._claude_key_drafts
                ctrl.pending_writes = self._ui._pending_claude_writes
                ctrl.catalog_events = self._ui._catalog_events
                ctrl.catalog_inflight = self._ui._catalog_inflight
                ctrl.catalog_status = self._ui._catalog_status
                self._ui._claude_controller = ctrl
        ctrl.fetch_model_ids_fn = self._ui._fetch_model_ids
        ctrl.paths_override = self._ui.claude_paths_override
        return ctrl

    def claude_seed(self, provider: str) -> dict[str, str]:
        """Initial Claude section values for one provider: draft -> live -> prefs."""
        return self._claude_ctrl().claude_seed(provider)

    def effective_claude_options(self, provider: str):
        """Static catalogue merged with any cached live models for the provider."""
        return self._claude_ctrl().effective_claude_options(provider)

    def stored_inference_key(self, provider: str) -> str | None:
        """Best-known inference key for the "leave blank to keep" semantics."""
        dialog = self._ui._settings_dialog
        return self._ui._claude_key_drafts.get(provider) or (
            self._ui.inference_key if dialog is not None and dialog.claude_provider == provider else None
        )

    def stash_claude_draft(self, provider: str) -> None:
        """Remember the open form's Claude values before a rebuild or save."""
        dialog = self._ui._settings_dialog
        if dialog is None or dialog.claude_panel is None or dialog.claude_provider != provider:
            return
        _popup, _custom, _base, key_text, prefs = dialog.claude_form_values()
        self._ui._claude_drafts[provider] = prefs
        if key_text.strip():
            self._ui._claude_key_drafts[provider] = key_text.strip()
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

    def catalog_status_for(self, provider: str) -> tuple[str, str]:
        return self._claude_ctrl().catalog_status_for(provider)

    def set_catalog_status(self, provider: str, text: str, tone: str) -> None:
        self._ui._catalog_status[provider] = (text, tone)
        dialog = self._ui._settings_dialog
        if (
            dialog is not None
            and dialog.window is not None
            and dialog.claude_provider == provider
            and dialog.claude_panel is not None
        ):
            dialog.claude_panel.set_status(text, tone)

    def catalog_fetch_target(self, provider: str) -> tuple[str, str]:
        """Resolve (base_url, key) from the live form, then stored defaults."""
        spec = get_provider(provider)
        dialog = self._ui._settings_dialog
        base_url = key = ""
        on_this_provider = dialog is not None and dialog.claude_provider == provider
        if on_this_provider and dialog.claude_panel is not None:
            base_url = dialog.claude_panel.entries["base_url"].get().strip()
            key = dialog.claude_panel.entries["api_key"].get().strip()
        if not base_url:
            region = ""
            if on_this_provider:
                region = dialog.entries["claude_region"].get().strip()
            base_url = spec.default_claude_base_url(region or spec.default_region)
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def maybe_auto_fetch(self, provider: str) -> None:
        """Auto-pull on open / provider switch when a key and URL exist."""
        if provider in self._ui._catalog_inflight:
            return
        base_url, key = self.catalog_fetch_target(provider)
        if not key:
            return
        try:
            origin, is_official = ClaudeHookupState.check_catalog_origin(provider, base_url)
        except QueryError:
            return
        if is_official:
            self._start_model_fetch(provider, base_url, key)

    def refresh_models(self, provider: str) -> None:
        """Manual refresh button: force a re-pull with the current form values."""
        if provider in self._ui._catalog_inflight:
            return
        base_url, key = self.catalog_fetch_target(provider)
        if not key:
            self.set_catalog_status(provider, "请先填写推理 API Key", "warning")
            return
        try:
            origin, is_official = ClaudeHookupState.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self.set_catalog_status(provider, exc.message, "warning")
            return
        if not is_official:
            if not messagebox.askyesno(
                "向自定义地址发送推理 Key？",
                f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。",
                parent=self._ui.settings_window,
            ):
                self.set_catalog_status(provider, "已取消在线刷新", "neutral")
                return
        self._start_model_fetch(provider, base_url, key)

    def _start_model_fetch(self, provider: str, base_url: str, key: str) -> None:
        self.set_catalog_status(provider, "正在在线获取模型列表…", "neutral")
        self._claude_ctrl().start_model_fetch(provider, base_url, key)

    def _drain_model_catalog(self) -> None:
        """Apply background fetch results on the Tk thread; never block on it."""
        for provider, ids, error in self._claude_ctrl().drain_catalog_events():
            if error is not None:
                self.set_catalog_status(
                    provider, f"在线获取失败：{error}，已用内置清单", "warning"
                )
                continue
            assert ids is not None
            self.set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok"
            )
            dialog = self._ui._settings_dialog
            if (
                dialog is not None
                and dialog.window is not None
                and dialog.claude_provider == provider
                and not self._ui._applying_claude
                and dialog.claude_panel is not None
            ):
                options = merge_model_options(get_provider(provider).claude_models, ids)
                dialog.claude_panel.apply_catalog_options(options)
