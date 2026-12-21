"""Codex CLI hookup controller and form page for macOS SettingsWindow."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..core import codex_cli
from ..core.brand_icons import model_brand_icon, provider_brand_icon
from ..core.codex_cli import CodexConfigError
from ..core.codex_controller import CodexHookupState, CodexProviderPrefs
from ..core.model_catalog import is_own_local_proxy_url
from ..core.model_display import format_model_option_label
from ..core.models import QueryError
from ..core.settings_rules import FieldValidationError, validate_codex_configuration
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import CLAUDE_PROVIDERS, CODEX_PROVIDERS, get_provider
from . import theme as T
from .codex_catalog import _CODEX_PLAN_PRESETS as _PLAN_PRESETS
from .codex_catalog import CodexCatalogMixin
from .controller_base import UiController, resolve_running_proxy_token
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

_WIRE_APIS = ("responses", "chat")
_EFFORTS = ("", "low", "medium", "high")
_EFFORT_LABELS = ("默认", "low", "medium", "high")


class CodexSettingsController(UiController, CodexCatalogMixin):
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
        custom_val = str(fields["codex_model"].stringValue()).strip() if "codex_model" in fields else ""
        prefs = CodexProviderPrefs(
            model="" if custom_val else model_id,
            custom_model=custom_val,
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
            self._ui.claude_ctrl.stash_claude_draft(self._ui.claude_provider)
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
            else getattr(self._ui, "claude_provider", "") or CLAUDE_PROVIDERS[0].id
        )
        self._ui.claude_ctrl._build_claude_page(prov, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.settings_ctrl.show_settings_page("claude")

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
        self._ui.claude_ctrl._build_claude_page(codex_prov, self._ui.storage.load_settings())
        if self._ui.settings_page == "claude":
            self._ui.settings_ctrl.show_settings_page("claude")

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
        options = ctrl.effective_codex_options(provider, base_url=seed["codex_base_url"])
        self._ui._codex_options = options

        card_start = group_title(body, "Codex CLI 接入（不含 Gemini）", y, field_width)
        row_top = card_start + T.CARD_PAD
        region_width = 132
        y, self._ui.codex_provider_popup = self._ui.settings_ctrl.settings_provider_popup(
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
        if hasattr(self._ui.fields["codex_base_url"], "setFont_"):
            self._ui.fields["codex_base_url"].setFont_(T.mono_font(12.0))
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
        if hasattr(self._ui.fields["codex_api_key"], "setFont_"):
            self._ui.fields["codex_api_key"].setFont_(T.mono_font(12.0))
        self._ui.codex_api_key_label = next(
            (
                v for v in reversed(list(body.subviews()))
                if isinstance(v, A.NSTextField)
                and v is not self._ui.fields["codex_api_key"]
                and str(v.stringValue()) == key_title
            ),
            None,
        )
        y += T.ROW_GAP
        y, self._ui.fields["codex_env_key"], self._ui.field_wells["codex_env_key"] = form_row(
            body, "环境变量名（env_key）", seed["codex_env_key"], False, y, field_width,
        )
        if hasattr(self._ui.fields["codex_env_key"], "setFont_"):
            self._ui.fields["codex_env_key"].setFont_(T.mono_font(12.0))
        y += T.ROW_GAP

        self._ui.codex_proxy_btn = button(
            body, "通过本地计量代理路由", T.PAGE_INSET, y, 168, self._ui.actions, "use-metered-proxy-codex", bezel="recessed",
        )
        self._ui.codex_restore_btn = button(
            body, "恢复 OpenAI 默认", T.PAGE_INSET + 178, y, 136, self._ui.actions, "restore-codex-default", bezel="recessed",
        )
        y += T.BUTTON_HEIGHT + T.ROW_GAP

        model_names = [o.id for o in options]
        model_labels = [format_model_option_label(o.id, o.label) for o in options]
        sel_model = model_names.index(seed["codex_model"]) if seed["codex_model"] in model_names else 0
        popup = _stretch(
            A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
                rect(T.PAGE_INSET, y, field_width - 100, T.FIELD_HEIGHT), False
            )
        )
        popup.setFont_(T.font("body"))
        popup.setAccessibilityLabel_("目标模型")
        set_popup_titles(popup, model_labels, sel_model, icon_ids=[model_brand_icon(n) for n in model_names])
        body.addSubview_(popup)
        self._ui.codex_model_popup = popup
        self._ui.codex_refresh_btn = _pin_right(
            button(
                body, "刷新模型", T.PAGE_INSET + field_width - 92, y - 2, 92, self._ui.actions, "refresh-codex-models", bezel="recessed",
            )
        )
        self._sync_codex_refresh_button(provider)
        y += T.BUTTON_HEIGHT + T.ROW_GAP

        y, self._ui.fields["codex_model"], self._ui.field_wells["codex_model"] = form_row(
            body, "自定义模型 ID（填写后优先）", seed["codex_custom"], False, y, field_width,
        )
        if hasattr(self._ui.fields["codex_model"], "setFont_"):
            self._ui.fields["codex_model"].setFont_(T.mono_font(12.0))
        y += T.ROW_GAP
        status_text, status_tone = ctrl.catalog_status_for(provider, base_url=seed["codex_base_url"])
        status_color = SECONDARY if status_tone == "neutral" else T.tone(status_tone)
        self._ui.codex_status_label = _stretch(
            text_label(body, status_text, T.PAGE_INSET, y, field_width, role="detail", color=status_color)
        )
        self._ui.codex_status_label.setFrameSize_(F.NSMakeSize(field_width, 32))
        self._ui.codex_status_label.setMaximumNumberOfLines_(2)
        self._ui.codex_status_label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._ui.codex_status_label.setToolTip_(status_text)
        y += 34
        _stretch(
            text_label(body, "不修改 ~/.codex/auth.json", T.PAGE_INSET, y, field_width, role="detail", color=SECONDARY)
        )
        y += 18
        end = end_group(body, card_start, y, width)
        body.setFrameSize_(F.NSMakeSize(width, end))
        key_order = []
        switcher = getattr(self._ui, "hookup_target_segments", None)
        if switcher is not None:
            key_order.append(switcher)
        key_order.extend([
            self._ui.codex_provider_popup,
            self._ui.fields["codex_region"],
        ])
        if self._ui.codex_plan_popup is not None:
            key_order.append(self._ui.codex_plan_popup)
        key_order.extend([
            self._ui.fields["codex_base_url"],
            self._ui.codex_wire_popup,
            self._ui.codex_effort_popup,
            self._ui.codex_auth_segments,
            self._ui.fields["codex_api_key"],
            self._ui.fields["codex_env_key"],
            self._ui.codex_proxy_btn,
            self._ui.codex_restore_btn,
            self._ui.codex_model_popup,
            self._ui.codex_refresh_btn,
            self._ui.fields["codex_model"],
        ])
        self._ui.settings_key_order["claude"] = key_order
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
        if url:
            opts = self._codex_ctrl().effective_codex_options(provider, base_url=url)
            self._apply_codex_popup_options(opts)
            text, tone = self._codex_ctrl().catalog_status_for(provider, base_url=url)
            self._set_codex_catalog_status(provider, text, tone, base_url=url)
            self.maybe_auto_fetch_codex(provider)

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

    def fill_codex_metered_proxy(self) -> None:
        metered_state = getattr(self._ui, "metered_state", None)
        port = getattr(metered_state, "proxy_port", None)
        running = bool(getattr(metered_state, "proxy_running", False))
        if not running or not port:
            self._ui.settings_ctrl.show_form_message("本地计量代理未运行，请先在「按量」页签开启", "warning")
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
            self._ui.settings_ctrl.show_form_message("暂无可用的按量账号", "warning")
            return
        url = codex_cli.metered_proxy_openai_url(port, target.config.account_id)
        if "codex_base_url" in self._ui.fields:
            self._ui.fields["codex_base_url"].setStringValue_(url)
        cfg = target.config
        if cfg.proxy_inject_key:
            tok = resolve_running_proxy_token(self._ui)
            if tok and "codex_api_key" in self._ui.fields:
                seg = getattr(self._ui, "codex_auth_segments", None)
                if seg is not None:
                    seg.setSelectedSegment_(0)
                    self.sync_codex_auth_style()
                self._ui.fields["codex_api_key"].setStringValue_(tok)
                self._ui.settings_ctrl.show_form_message(f"已填入本地代理：{url}", "ok")
            else:
                self._ui.settings_ctrl.show_form_message(
                    f"已填入本地代理：{url}，但代理令牌尚未就绪，直接请求可能返回 401", "warning",
                )
        elif getattr(getattr(metered_state, "proxy", None), "allow_unauthenticated_passthrough", False):
            entered = str(self._ui.fields["codex_api_key"].stringValue()).strip() if "codex_api_key" in self._ui.fields else ""
            if entered or self._stored_codex_key(self._ui.codex_provider):
                self._ui.settings_ctrl.show_form_message(f"已填入本地代理：{url}（透传模式）", "ok")
            else:
                self._ui.settings_ctrl.show_form_message(
                    f"已填入本地代理：{url}（透传模式），请填写上游 API Key（否则将返回 401）", "warning",
                )
        else:
            self._ui.settings_ctrl.show_form_message(
                f"已填入本地代理：{url}，当前账号未开启密钥注入且禁用透传，未携带有效密钥将返回 401", "warning",
            )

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
        if hasattr(self._ui, "clear_field_errors"):
            self._ui.clear_field_errors()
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
            self._ui.settings_ctrl.show_form_message(exc.message)
            field_map = {
                "region": "codex_region",
                "base_url": "codex_base_url",
                "api_key": "codex_api_key",
                "env_key": "codex_env_key",
                "model": "codex_model",
            }
            target_key = field_map.get(exc.field)
            if target_key and target_key in self._ui.field_wells:
                if hasattr(self._ui, "show_field_error"):
                    self._ui.show_field_error(target_key, exc.message)
                self._ui.settings_ctrl.focus_settings_field(target_key, shake=True)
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
                    if self._ui.settings is None or self._ui.settings.isVisible():
                        self._ui.settings_ctrl.show_form_message("已取消写入", "neutral")
                    return
                _ht = getattr(self._ui, "hookup_target", "codex")
                if self._ui.settings is not None and (
                    not bool(self._ui.settings.isVisible())
                    or (isinstance(_ht, str) and _ht != "codex")
                    or (
                        isinstance(getattr(self._ui, "codex_provider", None), str)
                        and getattr(self._ui, "codex_provider", "") != provider
                    )
                ):
                    return
                result = codex_cli.apply_codex_request(config_path, request, expected_version=digest)
                ctrl.pending_writes[provider] = (request, result)

            proxy_port, running_token = self._running_proxy_info()
            is_ephemeral_proxy_token = bool(
                running_token
                and request.api_key == running_token
                and is_own_local_proxy_url(request.base_url, proxy_port)
            )
            custom_val = str(fields["codex_model"].stringValue()).strip()
            saved_key_now = False
            try:
                if request.auth_style == "bearer" and request.api_key and not is_ephemeral_proxy_token:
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
                    runtime = getattr(self._ui, "runtime", None)
                    if runtime is not None and getattr(runtime, "claude_state", None) is not None:
                        runtime.claude_state.key_drafts.pop(provider, None)
                    claude_ctrl = getattr(self._ui, "_claude_controller", None)
                    if claude_ctrl is not None and hasattr(claude_ctrl, "key_drafts"):
                        claude_ctrl.key_drafts.pop(provider, None)
                    saved_key_now = True
                elif is_ephemeral_proxy_token:
                    ctrl.key_drafts.pop(provider, None)
                self._ui.storage.save_codex_prefs(
                    CodexProviderPrefs(
                        model="" if custom_val else popup_model,
                        custom_model=custom_val,
                        base_url=request.base_url,
                        wire_api=request.wire_api,
                        auth_style=request.auth_style,
                        env_key=request.env_key,
                        reasoning_effort=request.reasoning_effort,
                    ),
                    provider,
                )
            except QueryError as exc:
                if saved_key_now and getattr(self._ui, "codex_api_key_label", None) is not None:
                    self._ui.codex_api_key_label.setStringValue_("推理 API Key（已保存，留空保持不变）")
                backup_note = f"（已备份 {result.backup_path.name}）" if result.backup_path else ""
                self._ui.settings_ctrl.show_form_message(
                    f"已写入 {config_path.name}{backup_note}，但保存本地偏好/密钥失败：{exc.message}；可再次点击重试。",
                    "warning",
                )
                return
            ctrl.pending_writes.pop(provider, None)
            ctrl.drafts.pop(provider, None)
            if "codex_api_key" in fields:
                fields["codex_api_key"].setStringValue_("")
            if saved_key_now and getattr(self._ui, "codex_api_key_label", None) is not None:
                self._ui.codex_api_key_label.setStringValue_("推理 API Key（已保存，留空保持不变）")
            msg = f"已写入 {config_path.name}"
            if result.backup_path is not None:
                msg += f"（已备份 {result.backup_path.name}）"
            if request.auth_style == "env_key":
                msg += f" · 请在终端设置 {request.env_key}"
            self._ui.settings_ctrl.show_form_message(msg, "ok")
        except (CodexConfigError, QueryError) as exc:
            self._ui.settings_ctrl.show_form_message(exc.message)
        finally:
            self._ui._applying_codex = False
            if getattr(self._ui, "_settings_dirty", None) and hasattr(self._ui, "settings_ctrl"):
                self._ui.settings_ctrl.flush_settings_rebuild()

    def restore_codex_default(self) -> None:
        if getattr(self._ui, "_applying_codex", False):
            return
        config_path = self._codex_ctrl().resolve_codex_path()
        self._ui._applying_codex = True
        try:
            doc, _, digest = codex_cli.read_codex_document_version(config_path)
            if "model_provider" not in doc:
                self._ui.settings_ctrl.show_form_message("当前已是 OpenAI 默认配置", "neutral")
                return
            if not self._confirm_codex_write(
                "恢复 Codex OpenAI 默认？",
                [
                    f"目标文件：{config_path}",
                    f"移除顶层 model_provider = {doc.get('model_provider')}",
                    "保留所有 [model_providers.*]、notify 与 ~/.codex/auth.json",
                ],
            ):
                if self._ui.settings is None or self._ui.settings.isVisible():
                    self._ui.settings_ctrl.show_form_message("已取消恢复", "neutral")
                return
            _ht = getattr(self._ui, "hookup_target", "codex")
            if self._ui.settings is not None and (
                not bool(self._ui.settings.isVisible())
                or (isinstance(_ht, str) and _ht != "codex")
            ):
                return
            result = codex_cli.restore_codex_openai_default(config_path, expected_version=digest)
            msg = "已恢复 OpenAI 默认"
            if result.backup_path is not None:
                msg += f"（已备份 {result.backup_path.name}）"
            self._ui.settings_ctrl.show_form_message(msg, "ok")
        except (CodexConfigError, QueryError) as exc:
            self._ui.settings_ctrl.show_form_message(exc.message)
        finally:
            self._ui._applying_codex = False
            if getattr(self._ui, "_settings_dirty", None) and hasattr(self._ui, "settings_ctrl"):
                self._ui.settings_ctrl.flush_settings_rebuild()
