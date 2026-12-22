"""Claude Code settings page, model catalogue fetching, and config application for macOS."""
from __future__ import annotations

import logging
from dataclasses import replace

import AppKit as A
import Foundation as F

from ..core import claude_code
from ..core.brand_icons import metered_account_brand_icon
from ..core.claude_code import ClaudeConfigError
from ..core.claude_controller import ClaudeHookupState
from ..core.hookup_presets import (
    metered_source_infos_from_state,
    resolve_account_region,
    resolve_active_plan_type,
    resolve_metered_proxy_fill,
)
from ..core.hookup_targets import GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGET_ORDER
from ..core.model_catalog import is_own_local_proxy_url
from ..core.models import ClaudeProviderPrefs, QueryError
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import CLAUDE_PROVIDERS, HOOKUP_PROVIDERS, get_provider
from . import theme as T
from .agent_hookup_page import build_hookup_target_switcher, confirm_hookup_alert
from .brand_icons import is_appearance_dark, set_popup_brand_icons
from .claude_catalog import ClaudeCatalogMixin
from .collapsible import CollapsibleSection, register_section, relayout_sections
from .controller_base import UiController, resolve_running_proxy_token
from .hookup_source_bar import (
    active_hookup_account_id,
    bind_mimo_url_observer,
    build_hookup_source_bar,
    hookup_source_key_views,
    plan_states_from_ui,
    resolve_mimo_reuse,
)
from .layout import (
    FieldValidationError,
    model_popup_index,
    validate_claude_configuration,
)
from .settings_cache import load_inference_key_scoped_cached, save_inference_key_scoped
from .widgets import (
    AUTO_MODEL_PLACEHOLDER,
    SECONDARY,
    SETTINGS_FEEDBACK_MAX_HEIGHT,
    SUBAGENT_MODEL_PLACEHOLDER,
    ModelPopup,
    _stretch,
    button,
    disambiguate_titles,
    end_group,
    form_row,
    group_title,
    popup_row,
    rect,
    set_popup_titles,
    stretch_label,
    text_label,
)

logger = logging.getLogger(__name__)


class ClaudeSettingsController(UiController, ClaudeCatalogMixin):
    def _claude_ctrl(self) -> ClaudeHookupState:
        runtime = getattr(self._ui, "runtime", None)
        if runtime is not None and getattr(runtime, "claude_state", None) is not None:
            ctrl = runtime.claude_state
        else:
            ctrl = getattr(self._ui, "_claude_controller", None)
            if ctrl is None:
                ctrl = ClaudeHookupState(self._ui.storage, fetch_model_ids_fn=self._ui._fetch_model_ids)
                for ui_attr, ctrl_attr in (
                    ("_claude_drafts", "drafts"), ("_claude_key_drafts", "key_drafts"),
                    ("_pending_claude_writes", "pending_writes"), ("_catalog_events", "catalog_events"),
                    ("_catalog_inflight", "catalog_inflight"), ("_catalog_status", "catalog_status"),
                ):
                    if hasattr(self._ui, ui_attr):
                        setattr(ctrl, ctrl_attr, getattr(self._ui, ui_attr))
                self._ui._claude_controller = ctrl
        ctrl.fetch_model_ids_fn = self._ui._fetch_model_ids
        ctrl.paths_override = self._ui.claude_paths_override
        return ctrl

    def claude_seed(self, provider):
        """Initial Claude section values for one provider: draft → live → prefs."""
        return self._claude_ctrl().claude_seed(provider)

    def _effective_claude_options(self, provider, base_url: str = ""):
        """Static catalogue merged with any cached live models for this provider."""
        return self._claude_ctrl().effective_claude_options(provider, base_url=base_url)

    def stored_inference_key(self, provider):
        """Best-known inference key for "leave blank to keep" semantics."""
        draft = None if active_hookup_account_id(self._ui, provider) else self._claude_ctrl().key_drafts.get(provider)
        return draft or (
            self._ui.inference_key if provider == self._ui.claude_provider else None)

    def stash_claude_draft(self, provider):
        """Remember this provider's Claude form so switching cannot lose it.

        The three non-secret fields go to claude.json; the inference key stays
        in memory only, for as long as this process shows the dialog.
        """
        if self._ui.model_popup is None:
            return
        *_, key_text, prefs = self.claude_form_values()
        ctrl = self._claude_ctrl()
        ctrl.drafts[provider] = prefs
        if key_text.strip() and not active_hookup_account_id(self._ui, provider):
            ctrl.key_drafts[provider] = key_text.strip()
        try:
            self._ui.storage.save_claude_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_claude_paths(self):
        """Resolve both target paths from the real environment at call time."""
        return self._claude_ctrl().resolve_claude_paths()

    def select_ark_plan(self):
        index = self._ui.ark_plan_popup.indexOfSelectedItem()
        values = ("", *claude_code.ARK_PLAN_URLS.values())
        new_url = values[index] if 0 <= index < len(values) else ""
        self._ui.fields["base_url"].setStringValue_(new_url)
        provider = self._ui.claude_provider
        options = self._effective_claude_options(provider, base_url=new_url)
        self._apply_catalog_options(options)
        text, tone = self._catalog_status_for(provider, base_url=new_url)
        self._set_catalog_status(provider, text, tone, base_url=new_url)
        if new_url:
            self._maybe_auto_fetch(provider)

    def _build_claude_connection(self, body, width, field_width, provider, spec, base_url, top_y=T.GUTTER):
        card_start = group_title(body, "连接", top_y, field_width)
        row_top = card_start + T.CARD_PAD
        y, self._ui.claude_provider_popup = self._ui.settings_ctrl.settings_provider_popup(
            body, field_width, provider, "服务商", "claude-provider", row_top,
            providers=CLAUDE_PROVIDERS)
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        key_views = [self._ui.claude_provider_popup]
        if provider == "volcengine":
            if not base_url:
                multi = getattr(self._ui, "multi_state", None)
                cands = (self._ui.state, *(multi.items if multi is not None else ()))
                volc = next((it for it in cands if it is not None and it.provider == provider and it.snapshot), None)
                if volc is not None:
                    base_url = spec.default_claude_base_url("", volc.snapshot.plan_type)
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            y, self._ui.ark_plan_popup = popup_row(
                body, "方舟套餐地址", y, field_width,
                ("自定义或选择套餐…", "Agent Plan", "Coding Plan"), urls.index(base_url) if base_url in urls else 0,
                icon_ids=(None, "volcengine", "volcengine"))
            self._ui.ark_plan_popup.setTarget_(self._ui.actions)
            self._ui.ark_plan_popup.setAction_("menuAction:")
            self._ui.ark_plan_popup.setIdentifier_("ark-plan")
            key_views.append(self._ui.ark_plan_popup)
            y += T.ROW_GAP
        key_title = ("推理 API Key（已保存，留空保持不变）" if self.stored_inference_key(provider)
                     else f"推理 API Key（必填{spec.inference_key_hint}）")
        for key, title, value, secure in (
            ("base_url", "Anthropic Base URL" if provider == "volcengine" else "Anthropic Base URL（留空使用服务商默认地址）", base_url, False),
            ("api_key", key_title, "", True),
        ):
            y, self._ui.fields[key], self._ui.field_wells[key] = form_row(body, title, value, secure, y, field_width)
            if hasattr(self._ui.fields[key], "setFont_"):
                self._ui.fields[key].setFont_(T.mono_font(12.0))
            if key == "base_url":
                bind_mimo_url_observer(self._ui, self._ui.fields[key])
            if key == "api_key":
                self._ui.claude_api_key_label = next(
                    (v for v in reversed(list(body.subviews())) if isinstance(v, A.NSTextField) and v is not self._ui.fields[key] and str(v.stringValue()) == key_title),
                    None,
                )
            key_views.append(self._ui.fields[key])
            y += T.ROW_GAP
        if not spec.claude_base_url_verified:
            y += stretch_label(body, "⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。", y, field_width, 12, color=T.tone("warning")) + T.ROW_GAP
        return end_group(body, card_start, y, width), key_views

    def _refresh_claude_proxy_button(self) -> bool:
        btn = getattr(self._ui, "claude_proxy_btn", None)
        if btn is None:
            return False
        metered_state = getattr(self._ui, "metered_state", None)
        real_accounts = (
            [a for a in metered_state.accounts if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS]
            if metered_state is not None
            else []
        )
        visible = bool(metered_state is not None and metered_state.proxy_running and real_accounts)
        btn.setHidden_(not visible)
        popup = getattr(self._ui, "claude_proxy_account_popup", None)
        self._ui._claude_proxy_account_ids = [a.config.account_id for a in real_accounts]
        popup_visible = False
        if popup is not None:
            if visible and len(real_accounts) > 1:
                titles = disambiguate_titles(
                    [f"{acct.config.label} ({acct.config.provider})" for acct in real_accounts],
                    [acct.config.account_id for acct in real_accounts],
                )
                default_idx = next((i for i, a in enumerate(real_accounts) if a.config.enabled), 0)
                set_popup_titles(popup, titles, default_idx)
                set_popup_brand_icons(
                    popup,
                    [metered_account_brand_icon(a.config.provider, a.config.account_id) for a in real_accounts],
                    size=14.0,
                    dark=is_appearance_dark(popup),
                    fallback_symbols="network",
                )
                popup.setHidden_(False)
                popup_visible = True
            else:
                popup.setHidden_(True)
        self._ui._claude_proxy_visible = visible
        self._ui._claude_proxy_popup_visible = popup_visible
        adv_sec = getattr(self._ui, "claude_advanced_section", None)
        if adv_sec is not None:
            base_adv = list(getattr(self._ui, "_claude_adv_base_key_views", ()))
            if visible:
                base_adv.append(btn)
                if popup_visible and popup is not None:
                    base_adv.append(popup)
            adv_sec.key_views = base_adv
            if hasattr(self._ui, "settings_ctrl"):
                self._ui.settings_ctrl.update_settings_key_order()
        return visible

    def fill_claude_metered_proxy(self, *, preferred_account_id: str | None = None):
        state = getattr(self._ui, "metered_state", None)
        if state is None or "base_url" not in self._ui.fields:
            return
        infos = metered_source_infos_from_state(state, excluded_ids=LOCAL_LOG_ACCOUNT_IDS)
        if preferred_account_id is None and len(infos) > 1:
            popup = getattr(self._ui, "claude_proxy_account_popup", None)
            picker_ids = getattr(self._ui, "_claude_proxy_account_ids", ())
            if popup is not None and not popup.isHidden():
                idx = int(popup.indexOfSelectedItem())
                if 0 <= idx < len(picker_ids):
                    preferred_account_id = picker_ids[idx]
        key_field = self._ui.fields.get("api_key")
        has_key = bool(
            (key_field is not None and str(key_field.stringValue()).strip())
            or self.stored_inference_key(self._ui.claude_provider)
        )
        preset = resolve_metered_proxy_fill(
            "claude", self._ui.claude_provider, infos,
            proxy_running=bool(getattr(state, "proxy_running", False)),
            proxy_port=getattr(state, "proxy_port", None),
            proxy_token=resolve_running_proxy_token(self._ui),
            preferred_account_id=preferred_account_id,
            has_existing_key=has_key,
        )
        if not preset.base_url:
            self._ui.settings_ctrl.show_form_message(preset.feedback_message, preset.feedback_tone)
            return
        self._ui.fields["base_url"].setStringValue_(preset.base_url)
        if preset.api_key and key_field is not None:
            key_field.setStringValue_(preset.api_key)
        self._ui.settings_ctrl.show_form_message(preset.feedback_message, preset.feedback_tone)

    def _build_model_rows(self, body, y, width, key, title, custom_title,
                          model_id, custom, placeholder=""):
        options = self._ui._claude_options
        known = [option.id for option in options]
        offset = int(bool(placeholder))
        index = model_popup_index(known, model_id, custom if offset else "", offset,
                                  empty_index=0 if offset else len(known))
        y, popup = popup_row(
            body, title, y, width, ModelPopup.titles(options, placeholder), index,
            icon_ids=ModelPopup.icon_ids(options, placeholder),
        )
        self._ui._model_popups[key] = ModelPopup(popup, key, offset, placeholder)
        y, self._ui.fields[key], self._ui.field_wells[key] = form_row(
            body, custom_title, custom, False, y + T.ROW_GAP, width)
        if hasattr(self._ui.fields[key], "setFont_"):
            self._ui.fields[key].setFont_(T.mono_font(12.0))
        return y + T.ROW_GAP, popup

    def _build_main_model(self, body, y, width, field_width, provider, seed):
        card_start = group_title(body, "主模型", y, field_width)
        options = self._ui._claude_options
        known = [option.id for option in options]
        index = model_popup_index(known, seed["claude_model"], "", 0, empty_index=len(known))
        y, self._ui.model_popup = popup_row(
            body, "模型", card_start + T.CARD_PAD, field_width,
            ModelPopup.titles(options, ""), index, icon_ids=ModelPopup.icon_ids(options, ""),
        )
        self._ui._model_popups["model"] = ModelPopup(self._ui.model_popup, "model", 0, "")
        y += T.ROW_GAP
        self._ui.model_refresh_button = button(
            body, "刷新模型列表", T.PAGE_INSET, y, 106,
            self._ui.actions, "refresh-models", bezel="recessed")
        self._ui.model_refresh_button.setAccessibilityLabel_("在线刷新模型列表")
        self._sync_claude_refresh_button(provider)
        status_text, status_tone = self._catalog_status_for(provider, base_url=seed["claude_base_url"])
        status_color = SECONDARY if status_tone == "neutral" else T.tone(status_tone)
        status_x = 106 + T.GUTTER
        self._ui.model_status_label = _stretch(text_label(
            body, status_text, T.PAGE_INSET + status_x, y + 4, field_width - status_x,
            role="detail", color=status_color))
        self._ui.model_status_label.setFrameSize_(F.NSMakeSize(field_width - status_x, T.BUTTON_HEIGHT))
        self._ui.model_status_label.setMaximumNumberOfLines_(2)
        self._ui.model_status_label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._ui.model_status_label.setToolTip_(status_text)
        self._ui.model_status_label.setAccessibilityLabel_("模型列表状态")
        y += T.BUTTON_HEIGHT + T.ROW_GAP
        y += stretch_label(
            body, "选择主模型并可刷新在线目录；自定义模型 ID、Auto mode 与 Subagent 可在下方高级选项中覆盖。",
            y, field_width, role="caption", color=SECONDARY,
        ) + T.ROW_GAP
        return end_group(body, card_start, y, width)

    def _build_claude_advanced(self, body, y, width, field_width, seed, region):
        adv_count = sum(
            bool(v)
            for v in (
                seed["claude_custom"], seed["claude_auto_model"], seed["claude_auto_custom"],
                seed["claude_subagent_model"], seed["claude_subagent_custom"],
            )
        )
        adv_sec = CollapsibleSection(
            body, y, width, "高级选项",
            summary=f"{adv_count} 项已覆盖" if adv_count else "默认",
            summary_tone="info" if adv_count else "default",
            expanded=bool(self._ui.claude_advanced_expanded),
            section_key="hookup:claude:advanced",
            state_store=getattr(self._ui, "_section_expanded_state", None),
            page="claude", ctrl=self._ui.settings_ctrl,
            on_toggle=lambda exp: setattr(self._ui, "claude_advanced_expanded", exp),
        )
        self._ui.claude_advanced_section = adv_sec
        self._ui.claude_advanced_button = adv_sec.header_button
        self._ui.claude_advanced_body = adv_sec.body_view
        cw = adv_sec.content_width
        bottom, self._ui.auto_popup = self._build_model_rows(
            adv_sec.body_view, T.ROW_GAP, cw, "auto_model", "Auto mode 分类模型",
            "Auto mode 自定义模型 ID（填写后优先）", seed["claude_auto_model"],
            seed["claude_auto_custom"], AUTO_MODEL_PLACEHOLDER)
        bottom += stretch_label(
            adv_sec.body_view, "分类模型用于判断工具调用是否安全。选择轻量模型可减少判断超时。",
            bottom, cw, role="detail", color=SECONDARY) + T.ROW_GAP
        bottom, self._ui.subagent_popup = self._build_model_rows(
            adv_sec.body_view, bottom, cw, "subagent_model", "Subagent 模型",
            "Subagent 自定义模型 ID（填写后优先）", seed["claude_subagent_model"],
            seed["claude_subagent_custom"], SUBAGENT_MODEL_PLACEHOLDER)
        bottom, self._ui.fields["model"], self._ui.field_wells["model"] = form_row(
            adv_sec.body_view, "自定义模型 ID（填写后优先）", seed["claude_custom"], False, bottom, cw)
        if hasattr(self._ui.fields["model"], "setFont_"):
            self._ui.fields["model"].setFont_(T.mono_font(12.0))
        bottom += T.ROW_GAP
        bottom, self._ui.fields["claude_region"], self._ui.field_wells["claude_region"] = form_row(
            adv_sec.body_view, "地域覆盖（Region）", region, False, bottom, cw)
        bottom += T.ROW_GAP
        self._ui.claude_proxy_btn = button(
            adv_sec.body_view, "通过本地计量代理路由", T.PAGE_INSET, bottom, 168,
            self._ui.actions, "use-metered-proxy-claude", bezel="recessed", height=24,
        )
        self._ui.claude_proxy_btn.setFont_(T.sized_font(11.5, "medium"))
        self._ui.claude_proxy_account_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            rect(T.PAGE_INSET + 176, bottom, max(120, cw - 176), 24), False,
        )
        self._ui.claude_proxy_account_popup.setFont_(T.sized_font(11.5, "regular"))
        self._ui.claude_proxy_account_popup.setHidden_(True)
        adv_sec.body_view.addSubview_(self._ui.claude_proxy_account_popup)
        bottom += 28 + T.ROW_GAP
        settings_path, _ = self.resolve_claude_paths()
        bottom += stretch_label(
            adv_sec.body_view, f"目标路径：{settings_path}", bottom, cw, role="caption", color=SECONDARY,
        ) + T.ROW_GAP
        self._ui._claude_adv_base_key_views = [
            self._ui.auto_popup, self._ui.fields["auto_model"],
            self._ui.subagent_popup, self._ui.fields["subagent_model"],
            self._ui.fields["model"], self._ui.fields["claude_region"],
        ]
        adv_sec.key_views = list(self._ui._claude_adv_base_key_views)
        end_y = adv_sec.finish_body(bottom)
        register_section(
            body, adv_sec, ui=self._ui,
            fields=("auto_model", "subagent_model", "model", "claude_region"),
        )
        return end_y

    def _build_claude_page(self, provider, current):
        body, width, field_width = self._ui.settings_ctrl.settings_document("claude")
        field_secs = getattr(self._ui, "_field_sections", None)
        for stale in (
            "claude_region", "base_url", "api_key", "model", "auto_model", "subagent_model",
            "codex_region", "codex_base_url", "codex_api_key", "codex_env_key", "codex_model",
            "hookup_region", "hookup_base_url", "hookup_api_key", "hookup_env_key", "hookup_model",
        ):
            self._ui.fields.pop(stale, None)
            self._ui.field_wells.pop(stale, None)
            if isinstance(field_secs, dict):
                field_secs.pop(stale, None)
        if getattr(self._ui, "claude_feedback", None) is not None:
            self._ui.claude_feedback.setStringValue_("")
        target = getattr(self._ui, "hookup_target", "claude")
        if target not in HOOKUP_TARGET_ORDER:
            target = "claude"
        self._ui.hookup_target = target
        switcher, top_y = build_hookup_target_switcher(self._ui, body, field_width, target)
        top_y = build_hookup_source_bar(self._ui, body, field_width, top_y, current, target) + 4.0
        if target == "codex":
            self._ui.model_popup = self._ui.auto_popup = self._ui.subagent_popup = None
            self._ui.model_status_label = self._ui.model_refresh_button = self._ui.ark_plan_popup = None
            codex_prov = provider if get_provider(provider).supports_codex_hookup else (getattr(self._ui, "codex_provider", "") or "volcengine")
            self._ui.codex_ctrl._build_codex_page(codex_prov, current, body, width, field_width, top_y)
            return
        if target in GENERIC_HOOKUP_TARGET_IDS:
            self._ui.model_popup = self._ui.auto_popup = self._ui.subagent_popup = None
            self._ui.model_status_label = self._ui.model_refresh_button = self._ui.ark_plan_popup = None
            self._ui.codex_model_popup = self._ui.codex_status_label = self._ui.codex_refresh_btn = None
            gen_prov = provider if get_provider(provider).supports_codex_hookup else (getattr(self._ui, "hookup_provider", {}).get(target, "") or HOOKUP_PROVIDERS[0].id)
            self._ui.hookup_ctrl._build_hookup_page(target, gen_prov, current, body, width, field_width, top_y)
            return

        self._ui.codex_model_popup = self._ui.codex_status_label = self._ui.codex_refresh_btn = None
        if provider != "volcengine":
            self._ui.ark_plan_popup = None
        self._ui.claude_provider = provider
        spec = get_provider(provider)
        active_aid = active_hookup_account_id(self._ui, provider, current)
        try:
            self._ui.inference_key = load_inference_key_scoped_cached(self._ui, provider, active_aid)
        except QueryError as exc:
            self._ui.inference_key = None
            self._ui.settings_messages["claude"] = (exc.message, "error")
        region = self._ui.claude_regions.get(provider, resolve_account_region(current, provider, account_id=active_aid))
        seed = self.claude_seed(provider)
        if not seed["claude_base_url"]:
            plan_type = resolve_active_plan_type(
                provider, plan_states_from_ui(self._ui), account_id=active_aid,
                explicit_plan_type=getattr(self._ui, "_active_hookup_plan_type", ""),
            )
            explicit_source = str(getattr(self._ui, "_selected_hookup_source_id", "manual")).startswith("plan:")
            candidate = spec.default_claude_base_url(region, plan_type) if (plan_type or explicit_source) else ""
            if candidate and (explicit_source or candidate != spec.default_claude_base_url(region, "")):
                seed["claude_base_url"] = candidate
        self._ui._claude_options = self._effective_claude_options(provider, base_url=seed["claude_base_url"])
        y, connection_views = self._build_claude_connection(
            body, width, field_width, provider, spec, seed["claude_base_url"], top_y=top_y)
        y = self._build_main_model(body, y, width, field_width, provider, seed)
        self._build_claude_advanced(body, y, width, field_width, seed, region)
        body._bottom_pad = T.GROUP_GAP + 12
        relayout_sections(body)
        self._ui.settings_key_order["claude"] = [
            switcher, *hookup_source_key_views(self._ui), *connection_views,
            self._ui.model_popup, self._ui.model_refresh_button, self._ui.claude_advanced_button,
        ]
        self._refresh_claude_proxy_button()
        self._ui.claude_feedback.setStringValue_("")

    def _layout_claude_advanced(self):
        adv_sec = getattr(self._ui, "claude_advanced_section", None)
        if adv_sec is not None:
            adv_sec.set_expanded(bool(self._ui.claude_advanced_expanded), animate=False)
            relayout_sections(adv_sec.parent)

    def toggle_claude_advanced(self):
        self._ui.settings.makeFirstResponder_(self._ui.claude_advanced_button)
        adv_sec = getattr(self._ui, "claude_advanced_section", None)
        if adv_sec is not None:
            adv_sec.toggle()
            if adv_sec.expanded:
                self._ui.settings_ctrl.reveal_setting(self._ui.auto_popup)
        self._ui.settings_ctrl.refresh_field_focus()

    def _layout_claude_feedback(self, width):
        scroll = self._ui.claude_feedback_scroll
        view = self._ui.claude_feedback
        show = self._ui.settings_page == "claude" and bool(view.stringValue())
        scroll.setHidden_(not show)
        if not show:
            return 0
        scroll_width = width - 2 * T.PAGE_INSET
        scroll.setFrame_(rect(T.PAGE_INSET, T.ROW_GAP, scroll_width, SETTINGS_FEEDBACK_MAX_HEIGHT))
        clip_width = scroll.contentView().bounds().size.width
        view.setFrameSize_(F.NSMakeSize(clip_width, view.frame().size.height))
        height = self._ui.settings_ctrl.settings_message_height(view)
        view.setFrameSize_(F.NSMakeSize(clip_width, height))
        scroll.documentView().setFrameSize_(F.NSMakeSize(clip_width, height))
        visible = min(height, SETTINGS_FEEDBACK_MAX_HEIGHT)
        scroll.setFrameSize_(F.NSMakeSize(scroll_width, visible))
        return visible + T.ROW_GAP

    def claude_form_values(self):
        """Snapshot the Claude section: (popup id, custom, base url, key, prefs).

        prefs deliberately exclude the inference key — that is vault-only.
        """
        known = [option.id for option in self._ui._claude_options]
        # Placeholder and custom-marker selections read as ""; the custom text
        # field wins over the popup (see ClaudeProviderPrefs below).
        popup = self._ui._model_popups["model"].value(known)
        custom = str(self._ui.fields["model"].stringValue()).strip()
        auto_popup = self._ui._model_popups["auto_model"].value(known)
        auto_custom = str(self._ui.fields["auto_model"].stringValue()).strip()
        subagent_popup = self._ui._model_popups["subagent_model"].value(known)
        subagent_custom = str(self._ui.fields["subagent_model"].stringValue()).strip()
        base_url = str(self._ui.fields["base_url"].stringValue()).strip()
        key = str(self._ui.fields["api_key"].stringValue())
        prefs = ClaudeProviderPrefs(
            model="" if custom else popup, custom_model=custom, base_url=base_url,
            auto_mode_model="" if auto_custom else auto_popup,
            auto_mode_custom_model=auto_custom,
            subagent_model="" if subagent_custom else subagent_popup,
            subagent_custom_model=subagent_custom)
        return popup, custom, base_url, key, prefs

    def show_claude_message(self, text, tone="error"):
        view = self._ui.claude_feedback
        view.setStringValue_(text)
        view.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self._ui.settings_ctrl.layout_settings()
        if text:
            scroll = self._ui.claude_feedback_scroll
            scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 0))
            scroll.reflectScrolledClipView_(scroll.contentView())
        self._ui.settings_ctrl.update_settings_key_order()

    def confirm_claude_write(self, lines, *, title: str = "写入 Claude Code 配置？"):
        return confirm_hookup_alert(self._ui, lines, title=title)

    def apply_claude_config(self):
        """Validate, confirm, then write the provider + model into Claude Code."""
        if self._ui._applying_claude:
            return
        self._ui._applying_claude = True
        try:
            if hasattr(self._ui, "clear_field_errors"):
                self._ui.clear_field_errors()
            self._ui.settings_ctrl.show_form_message("", "neutral")
            self.show_claude_message("", "neutral")
            provider = self._ui.claude_provider
            popup, custom, base_url, key_text, prefs = self.claude_form_values()
            region = str(self._ui.fields["claude_region"].stringValue())
            active_aid = active_hookup_account_id(self._ui, provider)
            reused_key, reuse_line = resolve_mimo_reuse(self._ui, base_url, provider=provider) if not key_text.strip() else (None, "")
            existing_key = reused_key or self.stored_inference_key(provider)
            settings_path, onboarding_path = self.resolve_claude_paths()
            try:
                request = validate_claude_configuration(
                    provider, region, popup, custom, base_url, key_text, existing_key,
                    prefs.auto_mode_model, prefs.auto_mode_custom_model,
                    prefs.subagent_model, prefs.subagent_custom_model)
            except FieldValidationError as exc:
                self._ui.settings_ctrl.show_form_message(exc.message, "error")
                target_field = "claude_region" if exc.field == "region" else exc.field
                if hasattr(self._ui, "show_field_error"):
                    self._ui.show_field_error(target_field, exc.message)
                self._ui.settings_ctrl.focus_settings_field(target_field, shake=True)
                return
            except QueryError as exc:
                self.show_claude_message(exc.message)
                return
            try:
                document, had_comments, digest = claude_code.read_document_version(settings_path)
            except ClaudeConfigError as exc:
                self.show_claude_message(
                    f"{exc.message}；原始文件未被修改，请先修复后重试。", "error")
                return
            pending = self._ui._pending_claude_writes.get(provider)
            if (pending and pending[0] == request and pending[1].settings_path == settings_path
                    and pending[1].written_digest == digest):
                result = pending[1]
            else:
                patch = claude_code.compute_env_patch(request, document)
                changes = claude_code.describe_changes(request, patch, document, settings_path, had_comments)
                if reuse_line:
                    changes = [changes[0], reuse_line, *changes[1:]]
                if not self.confirm_claude_write(changes):
                    self.show_claude_message("已取消本次写入。", "neutral")
                    return
                _ht = getattr(self._ui, "hookup_target", "claude")
                if self._ui.settings is not None and (not bool(self._ui.settings.isVisible()) or (isinstance(_ht, str) and _ht != "claude") or self._ui.claude_provider != provider):
                    return
                try:
                    result = claude_code.apply_request(request, settings_path, expected_version=digest)
                except QueryError as exc:
                    self.show_claude_message(f"配置文件写入失败。{exc.message}")
                    return
                self._ui._pending_claude_writes[provider] = (request, result)

            notes, failures = [f"配置已就绪：{settings_path}"], []
            if result.backup_path:
                notes.append(f"原文件备份：{result.backup_path}")
            proxy_port, running_token = self._running_proxy_info()
            is_ephemeral_proxy_token = bool(running_token and request.api_key == running_token and is_own_local_proxy_url(request.base_url, proxy_port))
            claude_state = self._claude_ctrl()
            if is_ephemeral_proxy_token or reused_key:
                claude_state.key_drafts.pop(provider, None)
                self._ui.fields["api_key"].setStringValue_("")
                if is_ephemeral_proxy_token:
                    notes.append("本地代理令牌已写入（未覆盖服务商钥匙串）")
            else:
                try:
                    stored_key = load_inference_key_scoped_cached(self._ui, provider, active_aid)
                    if stored_key != request.api_key:
                        save_inference_key_scoped(self._ui, request.api_key, provider, active_aid)
                    self._ui.inference_key = request.api_key
                    claude_state.key_drafts.pop(provider, None)
                    runtime = getattr(self._ui, "runtime", None)
                    if runtime is not None and getattr(runtime, "codex_state", None) is not None:
                        runtime.codex_state.key_drafts.pop(provider, None)
                    if (cc := getattr(self._ui, "codex_ctrl", None)) is not None and hasattr(cc, "_codex_ctrl"):
                        cc._codex_ctrl().key_drafts.pop(provider, None)
                    self._ui.fields["api_key"].setStringValue_("")
                    if getattr(self._ui, "claude_api_key_label", None) is not None:
                        self._ui.claude_api_key_label.setStringValue_("推理 API Key（已保存，留空保持不变）")
                    notes.append("钥匙串已保存")
                except QueryError as exc:
                    failures.append(f"钥匙串待保存：{exc.message}")
            try:
                applied = replace(prefs, base_url=request.base_url)
                if self._ui.storage.load_claude_prefs(provider) != applied:
                    self._ui.storage.save_claude_prefs(applied, provider)
                notes.append("本地偏好已保存")
            except QueryError as exc:
                failures.append(f"本地偏好待保存：{exc.message}")
            if claude_code.mark_onboarding_completed(onboarding_path):
                notes.append("引导标记已就绪")
            else:
                failures.append(f"引导标记待写入：{onboarding_path}")
            if failures:
                self.show_claude_message("\n".join(notes + failures + ["再次点击写入可重试未完成的步骤。"]), "warning")
            else:
                claude_state.pending_writes.pop(provider, None)
                claude_state.drafts.pop(provider, None)
                if hasattr(self._ui, "hookup_ctrl"):
                    self._ui.hookup_ctrl._refresh_target_pill("claude")
                self.show_claude_message("\n".join(notes + ["请重开 Claude Code 会话以确认生效"]), "ok")
        finally:
            self._ui._applying_claude = False
