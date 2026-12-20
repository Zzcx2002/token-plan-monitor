"""Async model-catalog fetch, status, and popup update helpers for Codex CLI settings."""
from __future__ import annotations

import os

from ..core.brand_icons import model_brand_icon
from ..core.model_catalog import (
    catalog_cache_url_key,
    is_own_local_proxy_url,
    merge_model_options,
    volcengine_plan_catalog_action,
)
from ..core.model_display import format_model_option_label
from ..core.models import QueryError
from ..providers import get_provider
from . import theme as T
from .claude_catalog import _is_event_tracking_mode
from .controller_base import resolve_running_proxy_token
from .widgets import SECONDARY, set_popup_titles

_CODEX_PLAN_PRESETS = {
    "volcengine": (
        ("自定义或选择套餐…", ""),
        ("Agent Plan (/api/plan/v3)", "agent_plan"),
        ("Coding Plan (/api/coding/v3)", "coding_plan"),
    ),
    "bailian": (
        ("Token Plan (responses)", "token_plan"),
        ("Coding Plan (chat)", "coding_plan"),
    ),
}


class CodexCatalogMixin:
    """Mixin providing live model-catalog status, fetch, and popup refresh for CodexSettingsController."""

    def _running_proxy_info(self) -> tuple[int | None, str]:
        state = getattr(self._ui, "metered_state", None)
        running = getattr(state, "proxy_running", False)
        port = getattr(state, "proxy_port", None)
        if running is not True or isinstance(port, bool) or not isinstance(port, int) or port <= 0:
            return None, ""
        token = resolve_running_proxy_token(self._ui)
        return port, token.strip()

    def _sync_codex_refresh_button(self, provider: str | None = None) -> None:
        btn = getattr(self._ui, "codex_refresh_btn", None)
        if btn is None:
            return
        prov = provider or getattr(self._ui, "codex_provider", "")
        busy = prov in self._codex_ctrl().catalog_inflight
        btn.setEnabled_(not busy)
        btn.setTitle_("刷新中…" if busy else "刷新模型")

    def _set_codex_catalog_status(self, provider: str, text: str, tone: str, *, base_url: str = "") -> None:
        self._codex_ctrl().set_catalog_status_entry(provider, text, tone, base_url=base_url)
        if (
            self._ui.settings is not None
            and self._ui.settings.isVisible()
            and getattr(self._ui, "hookup_target", "claude") == "codex"
            and getattr(self._ui, "codex_provider", "") == provider
            and not getattr(self._ui, "_applying_codex", False)
            and getattr(self._ui, "codex_status_label", None) is not None
        ):
            cur_url = (
                str(self._ui.fields["codex_base_url"].stringValue()).strip()
                if "codex_base_url" in self._ui.fields
                else ""
            )
            if (
                base_url
                and cur_url
                and catalog_cache_url_key(cur_url, scope="codex")
                != catalog_cache_url_key(base_url, scope="codex")
            ):
                return
            color = SECONDARY if tone == "neutral" else T.tone(tone)
            self._ui.codex_status_label.setTextColor_(color)
            self._ui.codex_status_label.setStringValue_(text)
            self._ui.codex_status_label.setToolTip_(text)

    def _codex_fetch_target(self, provider: str) -> tuple[str, str, str]:
        spec = get_provider(provider)
        fields = self._ui.fields
        on_this = self._ui.settings is not None and getattr(self._ui, "codex_provider", "") == provider
        base_url = str(fields["codex_base_url"].stringValue()).strip() if on_this and "codex_base_url" in fields else ""
        if not base_url:
            region = str(fields["codex_region"].stringValue()).strip() if on_this and "codex_region" in fields else spec.default_region
            plan_type = ""
            presets = _CODEX_PLAN_PRESETS.get(provider)
            popup = getattr(self._ui, "codex_plan_popup", None)
            if on_this and presets and popup is not None:
                idx = popup.indexOfSelectedItem()
                if 0 <= idx < len(presets):
                    plan_type = presets[idx][1]
            base_url = spec.default_codex_base_url(region or spec.default_region, plan_type)
        auth_seg = getattr(self._ui, "codex_auth_segments", None)
        auth_style = "env_key" if (on_this and auth_seg is not None and auth_seg.selectedSegment() == 1) else "bearer"
        if auth_style == "env_key":
            env_name = (
                str(fields["codex_env_key"].stringValue()).strip()
                if on_this and "codex_env_key" in fields
                else ""
            ) or spec.codex_env_key
            if not env_name:
                return base_url, "", "请先填写环境变量名"
            key = os.environ.get(env_name, "").strip()
            if not key:
                return base_url, "", f"未在环境变量 {env_name} 中检测到密钥"
            return base_url, key, ""
        key = (
            str(fields["codex_api_key"].stringValue()).strip()
            if on_this and "codex_api_key" in fields
            else ""
        ) or (self.stored_codex_inference_key(provider) or "")
        return base_url, key, ""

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
        self._set_codex_catalog_status(provider, "正在获取模型列表…", "neutral", base_url=base_url)
        if ctrl.start_model_fetch(provider, base_url, key, manual=False):
            self._sync_codex_refresh_button(provider)

    def refresh_codex_models(self) -> None:
        provider = self._ui.codex_provider
        ctrl = self._codex_ctrl()
        base_url, key, target_err = self._codex_fetch_target(provider)
        proxy_port, proxy_token = self._running_proxy_info()
        own_proxy = is_own_local_proxy_url(base_url, proxy_port)
        volc_plan = provider == "volcengine" and volcengine_plan_catalog_action(base_url) is not None
        if not base_url:
            self._set_codex_catalog_status(provider, "请先填写 Base URL 再刷新模型", "warning", base_url=base_url)
            return
        if target_err and not (own_proxy and proxy_token) and not volc_plan:
            self._set_codex_catalog_status(provider, target_err, "warning", base_url=base_url)
            return
        if not key and not (own_proxy and proxy_token) and not volc_plan:
            self._set_codex_catalog_status(provider, "请先填写推理 API Key 再刷新模型", "warning", base_url=base_url)
            return
        try:
            origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self._set_codex_catalog_status(provider, exc.message, "warning", base_url=base_url)
            return
        if not own_proxy and not is_official:
            if not self._confirm_codex_write("向第三方接口获取模型？", [f"将携带 API Key 访问 {origin} 获取可用模型列表。"]):
                self._set_codex_catalog_status(provider, "已取消在线刷新", "neutral", base_url=base_url)
                return
            if self._ui.settings is not None and (
                not self._ui.settings.isVisible()
                or getattr(self._ui, "hookup_target", "claude") != "codex"
                or getattr(self._ui, "codex_provider", "") != provider
            ):
                return
        self._set_codex_catalog_status(provider, "正在获取模型列表…", "neutral", base_url=base_url)
        if ctrl.start_model_fetch(provider, base_url, key, manual=True, proxy_token=proxy_token if own_proxy else ""):
            self._sync_codex_refresh_button(provider)

    def _apply_codex_popup_options(self, opts) -> None:
        popup = getattr(self._ui, "codex_model_popup", None)
        if popup is None:
            return
        old_opts = getattr(self._ui, "_codex_options", ())
        cur_idx = popup.indexOfSelectedItem()
        cur_id = old_opts[cur_idx].id if 0 <= cur_idx < len(old_opts) else ""
        self._ui._codex_options = opts
        names = [o.id for o in opts]
        labels = [format_model_option_label(o.id, o.label) for o in opts]
        custom_field = self._ui.fields.get("codex_model")
        custom_val = str(custom_field.stringValue()).strip() if custom_field is not None else ""
        if cur_id and cur_id in names:
            sel = names.index(cur_id)
        else:
            if cur_id and not custom_val and custom_field is not None:
                custom_field.setStringValue_(cur_id)
            sel = 0
        set_popup_titles(popup, labels, sel, icon_ids=[model_brand_icon(n) for n in names])

    def drain_codex_model_catalog(self) -> None:
        ctrl = self._codex_ctrl()
        in_tracking = _is_event_tracking_mode()
        pending = getattr(self._ui, "_pending_codex_popup_apply", None)
        if pending is not None and not in_tracking:
            prov, fetched_url, opts = pending
            self._ui._pending_codex_popup_apply = None
            if (
                self._ui.settings is not None
                and self._ui.settings.isVisible()
                and getattr(self._ui, "hookup_target", "claude") == "codex"
                and getattr(self._ui, "codex_provider", "") == prov
                and not getattr(self._ui, "_applying_codex", False)
            ):
                cur_url = str(self._ui.fields["codex_base_url"].stringValue()).strip() if "codex_base_url" in self._ui.fields else ""
                if not fetched_url or not cur_url or catalog_cache_url_key(cur_url, scope="codex") == catalog_cache_url_key(fetched_url, scope="codex"):
                    self._apply_codex_popup_options(opts)

        for provider, ids, error in ctrl.drain_catalog_events():
            fetched_url = ctrl.last_fetched_url.get(provider, "")
            tone = "error" if error is not None or not ids else "ok"
            text = (error or "模型列表获取失败") if tone == "error" else f"已获取 {len(ids)} 个在线模型"
            self._set_codex_catalog_status(provider, text, tone, base_url=fetched_url)
            self._sync_codex_refresh_button(provider)
            if not (
                self._ui.settings is not None
                and self._ui.settings.isVisible()
                and getattr(self._ui, "hookup_target", "claude") == "codex"
                and getattr(self._ui, "codex_provider", "") == provider
                and not getattr(self._ui, "_applying_codex", False)
            ):
                continue
            cur_url = str(self._ui.fields["codex_base_url"].stringValue()).strip() if "codex_base_url" in self._ui.fields else ""
            if fetched_url and cur_url and catalog_cache_url_key(cur_url, scope="codex") != catalog_cache_url_key(fetched_url, scope="codex"):
                continue
            if tone == "ok" and ids and getattr(self._ui, "codex_model_popup", None) is not None:
                opts = merge_model_options(get_provider(provider).codex_models, ids)
                if in_tracking:
                    self._ui._pending_codex_popup_apply = (provider, fetched_url, opts)
                else:
                    self._apply_codex_popup_options(opts)
