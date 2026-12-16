"""Codex CLI hookup controller and form page for macOS SettingsWindow."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..core import codex_cli
from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..core.codex_cli import CodexConfigError
from ..core.codex_controller import CodexHookupState, CodexProviderPrefs
from ..core.model_catalog import merge_model_options
from ..core.models import QueryError
from ..core.settings_rules import FieldValidationError, validate_codex_configuration
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import CODEX_PROVIDERS, get_provider
from . import theme as T
from .controller_base import UiController
from .settings_cache import cached_cred_get, cached_cred_set
from .widgets import (
    SECONDARY,
    KeyboardSegments,
    _pin_right,
    _stretch,
    button,
    end_group,
    form_row,
    group_title,
    popup_kv_row,
    rect,
    set_popup_titles,
    text_label,
)

_PLAN_PRESETS = {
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
_WIRE_APIS = ("responses", "chat")
_EFFORTS = ("", "low", "medium", "high")
_EFFORT_LABELS = ("默认", "low", "medium", "high")


class CodexSettingsController(UiController):
    def _codex_ctrl(self) -> CodexHookupState:
        runtime = getattr(self._ui, "runtime", None)
        if runtime is not None and getattr(runtime, "codex_state", None) is not None:
            ctrl = runtime.codex_state
        else:
            ctrl = getattr(self._ui, "_codex_state_fallback", None)
            if ctrl is None:
                ctrl = CodexHookupState(self._ui.storage)
                self._ui._codex_state_fallback = ctrl
        if getattr(self._ui, "codex_path_override", None) is not None:
            ctrl.path_override = self._ui.codex_path_override
        return ctrl

    def stored_codex_inference_key(self, provider: str) -> str | None:
        return self._codex_ctrl().key_drafts.get(provider) or (
            getattr(self._ui, "codex_inference_key", None)
            if getattr(self._ui, "codex_provider", "") == provider
            else None
        )

    def stash_codex_draft(self, provider: str) -> None:
        if getattr(self._ui, "codex_provider", "") != provider:
            return
        fields = self._ui.fields
        if "codex_base_url" not in fields:
            return
        popup = getattr(self._ui, "codex_model_popup", None)
        options = getattr(self._ui, "_codex_options", ())
        model_id = ""
        if popup is not None:
            idx = popup.indexOfSelectedItem()
            if 0 <= idx < len(options):
                model_id = options[idx].id
        wire_popup = getattr(self._ui, "codex_wire_popup", None)
        wire_api = (
            _WIRE_APIS[wire_popup.indexOfSelectedItem()]
            if wire_popup is not None and 0 <= wire_popup.indexOfSelectedItem() < len(_WIRE_APIS)
            else "responses"
        )
        eff_popup = getattr(self._ui, "codex_effort_popup", None)
        effort = (
            _EFFORTS[eff_popup.indexOfSelectedItem()]
            if eff_popup is not None and 0 <= eff_popup.indexOfSelectedItem() < len(_EFFORTS)
            else ""
        )
        auth_seg = getattr(self._ui, "codex_auth_segments", None)
        auth_style = "env_key" if (auth_seg is not None and auth_seg.selectedSegment() == 1) else "bearer"
        prefs = CodexProviderPrefs(
            model=model_id,
            custom_model=str(fields["codex_model"].stringValue()).strip() if "codex_model" in fields else "",
            base_url=str(fields["codex_base_url"].stringValue()).strip(),
            wire_api=wire_api,
            auth_style=auth_style,
            env_key=str(fields["codex_env_key"].stringValue()).strip() if "codex_env_key" in fields else "",
            reasoning_effort=effort,
        )
        ctrl = self._codex_ctrl()
        ctrl.drafts[provider] = prefs
        key_text = str(fields["codex_api_key"].stringValue()).strip() if "codex_api_key" in fields else ""
        if key_text:
            ctrl.key_drafts[provider] = key_text
        try:
            self._ui.storage.save_codex_prefs(prefs, provider)
        except QueryError:
            pass

    def handle_hookup_target_change(self) -> None:
        seg = getattr(self._ui, "hookup_target_segments", None)
        idx = seg.selectedSegment() if seg is not None else 0
        new_target = "codex" if idx == 1 else "claude"
        if new_target == getattr(self._ui, "hookup_target", "claude"):
            return
        if getattr(self._ui, "hookup_target", "claude") == "claude" and getattr(self._ui, "claude_provider", ""):
            self._ui.stash_claude_draft(self._ui.claude_provider)
            if "claude_region" in self._ui.fields:
                self._ui.claude_regions[self._ui.claude_provider] = str(self._ui.fields["claude_region"].stringValue())
        elif getattr(self._ui, "hookup_target", "claude") == "codex" and getattr(self._ui, "codex_provider", ""):
            self.stash_codex_draft(self._ui.codex_provider)
            if "codex_region" in self._ui.fields:
                self._ui.codex_regions[self._ui.codex_provider] = str(self._ui.fields["codex_region"].stringValue())
        self._ui.hookup_target = new_target
        prov = (
            getattr(self._ui, "codex_provider", "") or CODEX_PROVIDERS[0].id
            if new_target == "codex"
            else getattr(self._ui, "claude_provider", "") or "bailian"
        )
        self._ui._build_claude_page(prov, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.show_settings_page("claude")

    def handle_codex_provider_change(self) -> None:
        popup = getattr(self._ui, "codex_provider_popup", None)
        if popup is None:
            return
        index = popup.indexOfSelectedItem()
        if not 0 <= index < len(CODEX_PROVIDERS):
            return
        codex_prov = CODEX_PROVIDERS[index].id
        if codex_prov == getattr(self._ui, "codex_provider", ""):
            return
        self.stash_codex_draft(self._ui.codex_provider)
        if "codex_region" in self._ui.fields:
            self._ui.codex_regions[self._ui.codex_provider] = str(self._ui.fields["codex_region"].stringValue())
        self._ui.settings_messages.pop("claude", None)
        self._ui.codex_provider = codex_prov
        self._ui._build_claude_page(codex_prov, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.show_settings_page("claude")

    def _build_codex_page(self, provider: str, current, body, width: float, field_width: float, y: float) -> None:
        if not get_provider(provider).supports_codex_hookup:
            provider = CODEX_PROVIDERS[0].id
        self._ui.codex_provider = provider
        spec = get_provider(provider)
        ctrl = self._codex_ctrl()
        try:
            self._ui.codex_inference_key = cached_cred_get(
                self._ui,
                ("inference_key", provider),
                lambda: self._ui.storage.load_inference_key(provider),
            )
        except QueryError as exc:
            self._ui.codex_inference_key = None
            self._ui.settings_messages["claude"] = (exc.message, "error")

        regions = getattr(self._ui, "codex_regions", {})
        region = regions.get(provider, current.region if current.provider == provider else spec.default_region)
        seed = ctrl.codex_seed(provider)
        if provider == "volcengine" and not seed["codex_base_url"]:
            multi = getattr(self._ui, "multi_state", None)
            candidates = (self._ui.state, *(multi.items if multi is not None else ()))
            volc_state = next(
                (it for it in candidates if it is not None and it.provider == provider and it.snapshot),
                None,
            )
            if volc_state is not None:
                seed["codex_base_url"] = spec.default_codex_base_url(region, volc_state.snapshot.plan_type)
        elif not seed["codex_base_url"]:
            seed["codex_base_url"] = spec.default_codex_base_url(region)
        options = ctrl.effective_codex_options(provider)
        self._ui._codex_options = options

        card_start = group_title(body, "Codex CLI 接入（不含 Gemini）", y, field_width)
        row_top = card_start + T.CARD_PAD
        region_width = 132
        y, self._ui.codex_provider_popup = self._ui.settings_provider_popup(
            body,
            field_width - region_width - T.GUTTER,
            provider,
            "服务商",
            "codex-provider",
            row_top,
            providers=CODEX_PROVIDERS,
        )
        region_bottom, self._ui.fields["codex_region"], self._ui.field_wells["codex_region"] = form_row(
            body,
            "地域",
            region,
            False,
            row_top,
            region_width,
            x=width - T.PAGE_INSET - region_width,
            autoresize=A.NSViewMinXMargin,
        )
        y = max(y, region_bottom) + T.ROW_GAP

        presets = _PLAN_PRESETS.get(provider)
        if presets:
            sel_preset = 0
            for idx, (_t, pk) in enumerate(presets):
                if pk and seed["codex_base_url"] and seed["codex_base_url"] == spec.default_codex_base_url(region, pk):
                    sel_preset = idx
                    break
            prov_icon = provider_brand_icon(provider)
            y, self._ui.codex_plan_popup = popup_kv_row(
                body, "套餐端点预设", y, field_width, [t for t, _ in presets], sel_preset,
                popup_width=220, icon_ids=[prov_icon if pk else None for _t, pk in presets],
            )
            self._ui.codex_plan_popup.setTarget_(self._ui.actions)
            self._ui.codex_plan_popup.setAction_("menuAction:")
            self._ui.codex_plan_popup.setIdentifier_("codex-plan")
            y += T.ROW_GAP
        else:
            self._ui.codex_plan_popup = None

        y, self._ui.fields["codex_base_url"], self._ui.field_wells["codex_base_url"] = form_row(
            body, "OpenAI / Responses Base URL", seed["codex_base_url"], False, y, field_width,
        )
        y += T.ROW_GAP

        wire_idx = _WIRE_APIS.index(seed["codex_wire_api"]) if seed["codex_wire_api"] in _WIRE_APIS else 0
        y, self._ui.codex_wire_popup = popup_kv_row(
            body, "Wire API 协议", y, field_width, list(_WIRE_APIS), wire_idx, popup_width=140,
        )
        y += T.ROW_GAP

        eff_idx = _EFFORTS.index(seed["codex_reasoning_effort"]) if seed["codex_reasoning_effort"] in _EFFORTS else 0
        y, self._ui.codex_effort_popup = popup_kv_row(
            body, "推理强度（可选）", y, field_width, list(_EFFORT_LABELS), eff_idx, popup_width=140,
        )
        y += T.ROW_GAP

        auth_seg = KeyboardSegments.alloc().initWithFrame_(F.NSMakeRect(T.PAGE_INSET, y, field_width, 26))
        auth_seg.setSegmentCount_(2)
        seg_w = round(field_width / 2)
        auth_seg.setLabel_forSegment_("直写 Token (0o600)", 0)
        auth_seg.setWidth_forSegment_(seg_w, 0)
        auth_seg.setLabel_forSegment_("环境变量 env_key", 1)
        auth_seg.setWidth_forSegment_(field_width - seg_w, 1)
        auth_seg.setSelectedSegment_(1 if seed["codex_auth_style"] == "env_key" else 0)
        auth_seg.setTarget_(self._ui.actions)
        auth_seg.setAction_("menuAction:")
        auth_seg.setIdentifier_("codex-auth-style")
        _stretch(auth_seg)
        body.addSubview_(auth_seg)
        self._ui.codex_auth_segments = auth_seg
        y += 32

        has_key = bool(self.stored_codex_inference_key(provider))
        key_title = "推理 API Key（已保存，留空保持不变）" if has_key else f"推理 API Key（必填{spec.inference_key_hint}）"
        y, self._ui.fields["codex_api_key"], self._ui.field_wells["codex_api_key"] = form_row(
            body, key_title, "", True, y, field_width,
        )
        y += T.ROW_GAP
        y, self._ui.fields["codex_env_key"], self._ui.field_wells["codex_env_key"] = form_row(
            body, "环境变量名（env_key）", seed["codex_env_key"], False, y, field_width,
        )
        y += T.ROW_GAP

        button(
            body, "通过本地计量代理路由", T.PAGE_INSET, y, 168, self._ui.actions, "use-metered-proxy-codex", bezel="recessed",
        )
        button(
            body, "恢复 OpenAI 默认", T.PAGE_INSET + 178, y, 136, self._ui.actions, "restore-codex-default", bezel="recessed",
        )
        y += T.BUTTON_HEIGHT + T.ROW_GAP

        model_names = [o.id for o in options]
        sel_model = model_names.index(seed["codex_model"]) if seed["codex_model"] in model_names else 0
        popup = _stretch(
            A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
                rect(T.PAGE_INSET, y, field_width - 100, T.FIELD_HEIGHT), False
            )
        )
        popup.setFont_(T.font("body"))
        popup.setAccessibilityLabel_("目标模型")
        set_popup_titles(popup, model_names, sel_model, icon_ids=[model_brand_icon(n) for n in model_names])
        body.addSubview_(popup)
        self._ui.codex_model_popup = popup
        self._ui.codex_refresh_btn = _pin_right(
            button(
                body, "刷新模型", T.PAGE_INSET + field_width - 92, y - 2, 92, self._ui.actions, "refresh-codex-models", bezel="recessed",
            )
        )
        y += T.BUTTON_HEIGHT + T.ROW_GAP

        y, self._ui.fields["codex_model"], self._ui.field_wells["codex_model"] = form_row(
            body, "自定义模型 ID（填写后优先）", seed["codex_custom"], False, y, field_width,
        )
        y += T.ROW_GAP
        status_text, status_tone = ctrl.catalog_status_for(provider)
        status_color = SECONDARY if status_tone == "neutral" else T.tone(status_tone)
        self._ui.codex_status_label = _stretch(
            text_label(body, status_text, T.PAGE_INSET, y, field_width, role="detail", color=status_color)
        )
        y += 22
        end = end_group(body, card_start, y, width)
        body.setFrameSize_(F.NSMakeSize(width, end))
        self._ui.settings_key_order["claude"] = [
            self._ui.codex_provider_popup,
            self._ui.fields["codex_region"],
            self._ui.fields["codex_base_url"],
            self._ui.fields["codex_api_key"],
            self._ui.fields["codex_env_key"],
            self._ui.codex_model_popup,
            self._ui.fields["codex_model"],
        ]
        self.sync_codex_auth_style()

    def sync_codex_auth_style(self) -> None:
        seg = getattr(self._ui, "codex_auth_segments", None)
        is_bearer = seg is None or seg.selectedSegment() == 0
        if "codex_api_key" in self._ui.fields:
            self._ui.fields["codex_api_key"].setEnabled_(is_bearer)
        if "codex_env_key" in self._ui.fields:
            self._ui.fields["codex_env_key"].setEnabled_(not is_bearer)

    def select_codex_plan(self) -> None:
        provider = self._ui.codex_provider
        presets = _PLAN_PRESETS.get(provider)
        popup = getattr(self._ui, "codex_plan_popup", None)
        if not presets or popup is None:
            return
        idx = popup.indexOfSelectedItem()
        if not 0 <= idx < len(presets):
            return
        pkey = presets[idx][1]
        if not pkey:
            return
        spec = get_provider(provider)
        region = str(self._ui.fields["codex_region"].stringValue()) if "codex_region" in self._ui.fields else spec.default_region
        url = spec.default_codex_base_url(region, pkey)
        if url and "codex_base_url" in self._ui.fields:
            self._ui.fields["codex_base_url"].setStringValue_(url)
        wire_popup = getattr(self._ui, "codex_wire_popup", None)
        if wire_popup is not None:
            w = spec.default_codex_wire_api(pkey)
            if w in _WIRE_APIS:
                wire_popup.selectItemAtIndex_(_WIRE_APIS.index(w))

    def _confirm_codex_write(self, title: str, lines: list[str]) -> bool:
        override = getattr(self._ui, "_confirm_override", None)
        if override is not None:
            return bool(override(lines)) if callable(override) else bool(override)
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_("\n".join(lines))
        alert.addButtonWithTitle_("确认")
        alert.addButtonWithTitle_("取消")
        return alert.runModal() == A.NSAlertFirstButtonReturn

    def refresh_codex_models(self) -> None:
        provider = self._ui.codex_provider
        ctrl = self._codex_ctrl()
        if provider in ctrl.catalog_inflight:
            return
        base_url = str(self._ui.fields["codex_base_url"].stringValue()).strip()
        key = str(self._ui.fields["codex_api_key"].stringValue()).strip() or (self.stored_codex_inference_key(provider) or "")
        if not base_url:
            self._ui.show_form_message("请先填写 Base URL 再刷新模型")
            return
        if not key:
            self._ui.show_form_message("请先填写推理 API Key 再刷新模型")
            return
        try:
            origin, is_official = ctrl.check_catalog_origin(provider, base_url)
        except QueryError as exc:
            self._ui.show_form_message(exc.message)
            return
        if not is_official and not self._confirm_codex_write("向第三方接口获取模型？", [f"将携带 API Key 访问 {origin} 获取可用模型列表。"]):
            return
        ctrl.start_model_fetch(provider, base_url, key)
        if getattr(self._ui, "codex_status_label", None) is not None:
            self._ui.codex_status_label.setTextColor_(SECONDARY)
            self._ui.codex_status_label.setStringValue_("正在获取模型列表…")

    def drain_codex_model_catalog(self) -> None:
        ctrl = self._codex_ctrl()
        for provider, ids, error in ctrl.drain_catalog_events():
            tone = "error" if error is not None or ids is None else "ok"
            text = (error or "模型列表获取失败") if tone == "error" else f"已获取 {len(ids)} 个在线模型"
            ctrl.catalog_status[provider] = (text, tone)
            if not (
                self._ui.settings is not None
                and self._ui.settings.isVisible()
                and getattr(self._ui, "hookup_target", "claude") == "codex"
                and getattr(self._ui, "codex_provider", "") == provider
                and not getattr(self._ui, "_applying_codex", False)
            ):
                continue
            label = getattr(self._ui, "codex_status_label", None)
            if label is not None:
                label.setTextColor_(T.tone(tone))
                label.setStringValue_(text)
            if tone == "ok" and ids is not None and getattr(self._ui, "codex_model_popup", None) is not None:
                opts = merge_model_options(get_provider(provider).codex_models, ids)
                old_opts = getattr(self._ui, "_codex_options", ())
                cur_idx = self._ui.codex_model_popup.indexOfSelectedItem()
                cur_id = old_opts[cur_idx].id if 0 <= cur_idx < len(old_opts) else ""
                self._ui._codex_options = opts
                names = [o.id for o in opts]
                sel = names.index(cur_id) if cur_id in names else 0
                set_popup_titles(self._ui.codex_model_popup, names, sel, icon_ids=[model_brand_icon(n) for n in names])

    def fill_codex_metered_proxy(self) -> None:
        metered_state = getattr(self._ui, "metered_state", None)
        port = getattr(metered_state, "proxy_port", None)
        running = bool(getattr(metered_state, "proxy_running", False))
        if not running or not port:
            self._ui.show_form_message("本地计量代理未运行，请先在「按量」页签开启", "warning")
            return
        routable = [
            a for a in getattr(metered_state, "accounts", ())
            if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
        ]
        target = next(
            (a for a in routable if a.config.provider == self._ui.codex_provider and a.config.enabled),
            next(
                (a for a in routable if a.config.provider == self._ui.codex_provider),
                next((a for a in routable if a.config.enabled), routable[0] if routable else None),
            ),
        )
        if target is None:
            self._ui.show_form_message("暂无可用的按量账号", "warning")
            return
        url = codex_cli.metered_proxy_openai_url(port, target.config.account_id)
        if "codex_base_url" in self._ui.fields:
            self._ui.fields["codex_base_url"].setStringValue_(url)
        if target.config.proxy_inject_key and "codex_api_key" in self._ui.fields:
            tok = getattr(self._ui.metered_monitor, "get_proxy_token", lambda: None)()
            if tok:
                self._ui.fields["codex_api_key"].setStringValue_(tok)
        self._ui.show_form_message(f"已填入本地代理：{url}", "ok")

    def apply_codex_config(self) -> None:
        if getattr(self._ui, "_applying_codex", False):
            return
        provider = self._ui.codex_provider
        fields = self._ui.fields
        popup = getattr(self._ui, "codex_model_popup", None)
        options = getattr(self._ui, "_codex_options", ())
        popup_model = options[popup.indexOfSelectedItem()].id if popup is not None and 0 <= popup.indexOfSelectedItem() < len(options) else ""
        wire_popup = getattr(self._ui, "codex_wire_popup", None)
        wire_api = _WIRE_APIS[wire_popup.indexOfSelectedItem()] if wire_popup is not None and 0 <= wire_popup.indexOfSelectedItem() < len(_WIRE_APIS) else "responses"
        eff_popup = getattr(self._ui, "codex_effort_popup", None)
        effort = _EFFORTS[eff_popup.indexOfSelectedItem()] if eff_popup is not None and 0 <= eff_popup.indexOfSelectedItem() < len(_EFFORTS) else ""
        auth_seg = getattr(self._ui, "codex_auth_segments", None)
        auth_style = "env_key" if (auth_seg is not None and auth_seg.selectedSegment() == 1) else "bearer"
        try:
            request = validate_codex_configuration(
                provider,
                str(fields["codex_region"].stringValue()),
                popup_model,
                str(fields["codex_model"].stringValue()),
                str(fields["codex_base_url"].stringValue()),
                wire_api,
                auth_style,
                str(fields["codex_api_key"].stringValue()),
                self.stored_codex_inference_key(provider),
                str(fields["codex_env_key"].stringValue()),
                effort,
            )
        except FieldValidationError as exc:
            self._ui.show_form_message(exc.message)
            field_map = {
                "region": "codex_region",
                "base_url": "codex_base_url",
                "api_key": "codex_api_key",
                "env_key": "codex_env_key",
                "model": "codex_model",
            }
            target_key = field_map.get(exc.field)
            if target_key and target_key in self._ui.field_wells:
                self._ui.focus_settings_field(target_key, shake=True)
            return
        ctrl = self._codex_ctrl()
        config_path = ctrl.resolve_codex_path()
        self._ui._applying_codex = True
        try:
            doc, _, digest = codex_cli.read_codex_document_version(config_path)
            pending = ctrl.pending_writes.get(provider)
            if (
                pending is not None
                and pending[0] == request
                and pending[1].config_path == config_path
                and pending[1].written_digest == digest
            ):
                result = pending[1]
            else:
                lines = [f"目标文件：{config_path}", *codex_cli.describe_codex_changes(doc, request)]
                if not self._confirm_codex_write("写入 Codex 配置？", lines):
                    self._ui.show_form_message("已取消写入", "neutral")
                    return
                result = codex_cli.apply_codex_request(config_path, request, expected_version=digest)
                ctrl.pending_writes[provider] = (request, result)

            if request.auth_style == "bearer" and request.api_key:
                stored_key = cached_cred_get(
                    self._ui,
                    ("inference_key", provider),
                    lambda: self._ui.storage.load_inference_key(provider),
                )
                if stored_key != request.api_key:
                    self._ui.storage.save_inference_key(request.api_key, provider)
                    cached_cred_set(self._ui, ("inference_key", provider), request.api_key)
                self._ui.codex_inference_key = request.api_key
                ctrl.key_drafts.pop(provider, None)
            self._ui.storage.save_codex_prefs(
                CodexProviderPrefs(
                    model=popup_model,
                    custom_model=str(fields["codex_model"].stringValue()).strip(),
                    base_url=request.base_url,
                    wire_api=request.wire_api,
                    auth_style=request.auth_style,
                    env_key=request.env_key,
                    reasoning_effort=request.reasoning_effort,
                ),
                provider,
            )
            ctrl.pending_writes.pop(provider, None)
            ctrl.drafts.pop(provider, None)
            if "codex_api_key" in fields:
                fields["codex_api_key"].setStringValue_("")
            msg = f"已写入 {config_path.name}"
            if result.backup_path is not None:
                msg += f"（已备份 {result.backup_path.name}）"
            if request.auth_style == "env_key":
                msg += f" · 请在终端设置 {request.env_key}"
            self._ui.show_form_message(msg, "ok")
        except (CodexConfigError, QueryError) as exc:
            self._ui.show_form_message(exc.message)
        finally:
            self._ui._applying_codex = False

    def restore_codex_default(self) -> None:
        if getattr(self._ui, "_applying_codex", False):
            return
        config_path = self._codex_ctrl().resolve_codex_path()
        self._ui._applying_codex = True
        try:
            doc, _, digest = codex_cli.read_codex_document_version(config_path)
            if "model_provider" not in doc:
                self._ui.show_form_message("当前已是 OpenAI 默认配置", "neutral")
                return
            if not self._confirm_codex_write(
                "恢复 Codex OpenAI 默认？",
                [f"目标文件：{config_path}", f"移除顶层 model_provider = {doc.get('model_provider')}"],
            ):
                self._ui.show_form_message("已取消恢复", "neutral")
                return
            result = codex_cli.restore_codex_openai_default(config_path, expected_version=digest)
            msg = "已恢复 OpenAI 默认"
            if result.backup_path is not None:
                msg += f"（已备份 {result.backup_path.name}）"
            self._ui.show_form_message(msg, "ok")
        except (CodexConfigError, QueryError) as exc:
            self._ui.show_form_message(exc.message)
        finally:
            self._ui._applying_codex = False
