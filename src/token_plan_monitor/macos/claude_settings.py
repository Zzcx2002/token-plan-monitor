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
from ..core.model_catalog import is_own_local_proxy_url
from ..core.models import ClaudeProviderPrefs, QueryError
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..providers import CLAUDE_PROVIDERS, get_provider
from . import motion as M
from . import theme as T
from .brand_icons import is_appearance_dark, set_popup_brand_icons, set_segment_brand_icon
from .claude_catalog import ClaudeCatalogMixin
from .controller_base import UiController, resolve_running_proxy_token
from .layout import (
    FieldValidationError,
    model_popup_index,
    validate_claude_configuration,
)
from .settings_cache import cached_cred_get, cached_cred_set
from .widgets import (
    AUTO_MODEL_PLACEHOLDER,
    SECONDARY,
    SETTINGS_FEEDBACK_MAX_HEIGHT,
    SUBAGENT_MODEL_PLACEHOLDER,
    FlippedView,
    KeyboardSegments,
    ModelPopup,
    _stretch,
    button,
    disambiguate_titles,
    disclosure_image,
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

    def claude_seed(self, provider):
        """Initial Claude section values for one provider: draft → live → prefs."""
        return self._claude_ctrl().claude_seed(provider)

    def _effective_claude_options(self, provider, base_url: str = ""):
        """Static catalogue merged with any cached live models for this provider."""
        return self._claude_ctrl().effective_claude_options(provider, base_url=base_url)

    def stored_inference_key(self, provider):
        """Best-known inference key for "leave blank to keep" semantics."""
        return self._claude_ctrl().key_drafts.get(provider) or (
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
        if key_text.strip():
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

    def _build_claude_connection(self, body, width, field_width, provider, spec, region, base_url, top_y=T.GUTTER):
        card_start = group_title(body, "连接", top_y, field_width)
        row_top = card_start + T.CARD_PAD
        region_width = 132
        y, self._ui.claude_provider_popup = self._ui.settings_ctrl.settings_provider_popup(
            body, field_width - region_width - T.GUTTER, provider, "服务商", "claude-provider", row_top,
            providers=CLAUDE_PROVIDERS)
        region_bottom, self._ui.fields["claude_region"], self._ui.field_wells["claude_region"] = form_row(
            body, "地域（Region）", region, False, row_top, region_width,
            x=width - T.PAGE_INSET - region_width, autoresize=A.NSViewMinXMargin)
        y = max(y, region_bottom) + T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        key_views = [self._ui.claude_provider_popup, self._ui.fields["claude_region"]]
        if provider == "volcengine":
            if not base_url:
                multi = getattr(self._ui, "multi_state", None)
                candidates = (self._ui.state, *(multi.items if multi is not None else ()))
                volc_state = next(
                    (it for it in candidates if it is not None and it.provider == provider and it.snapshot),
                    None,
                )
                if volc_state is not None:
                    base_url = spec.default_claude_base_url("", volc_state.snapshot.plan_type)
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            index = urls.index(base_url) if base_url in urls else 0
            y, self._ui.ark_plan_popup = popup_row(
                body, "方舟套餐地址", y, field_width,
                ("自定义或选择套餐…", "Agent Plan", "Coding Plan"), index,
                icon_ids=(None, "volcengine", "volcengine"))
            self._ui.ark_plan_popup.setTarget_(self._ui.actions)
            self._ui.ark_plan_popup.setAction_("menuAction:")
            self._ui.ark_plan_popup.setIdentifier_("ark-plan")
            key_views.append(self._ui.ark_plan_popup)
            y += T.ROW_GAP
        # A remembered key changes the label but is never echoed into the field.
        key_title = ("推理 API Key（已保存，留空保持不变）" if self.stored_inference_key(provider)
                     else f"推理 API Key（必填{spec.inference_key_hint}）")
        for key, title, value, secure in (
            ("base_url", ("Anthropic Base URL" if provider == "volcengine" else
                          "Anthropic Base URL（留空使用服务商默认地址）"), base_url, False),
            ("api_key", key_title, "", True),
        ):
            y, self._ui.fields[key], self._ui.field_wells[key] = form_row(
                body, title, value, secure, y, field_width)
            if hasattr(self._ui.fields[key], "setFont_"):
                self._ui.fields[key].setFont_(T.mono_font(12.0))
            if key == "api_key":
                self._ui.claude_api_key_label = next(
                    (
                        v for v in reversed(list(body.subviews()))
                        if isinstance(v, A.NSTextField)
                        and v is not self._ui.fields[key]
                        and str(v.stringValue()) == key_title
                    ),
                    None,
                )
            key_views.append(self._ui.fields[key])
            y += T.ROW_GAP
        if not spec.claude_base_url_verified:
            y += stretch_label(body,
                               "⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                               y, field_width, 12,
                               color=T.tone("warning")) + T.ROW_GAP
        self._ui._claude_proxy_visible = None
        self._ui._claude_proxy_popup_visible = None
        self._ui._claude_proxy_account_ids = []
        self._ui.claude_proxy_btn = button(
            body, "通过本地计量代理路由", T.PAGE_INSET, y, 168,
            self._ui.actions, "use-metered-proxy-claude", bezel="recessed", height=24,
        )
        self._ui.claude_proxy_btn.setFont_(T.sized_font(11.5, "medium"))
        self._ui.claude_proxy_account_popup = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            rect(T.PAGE_INSET + 176, y, max(120, field_width - 176), 24), False,
        )
        self._ui.claude_proxy_account_popup.setFont_(T.sized_font(11.5, "regular"))
        self._ui.claude_proxy_account_popup.setHidden_(True)
        body.addSubview_(self._ui.claude_proxy_account_popup)
        self._ui._claude_conn_key_views = list(key_views)
        visible = self._refresh_claude_proxy_button()
        self._ui._claude_proxy_visible = visible
        self._ui._claude_proxy_popup_visible = bool(visible and not self._ui.claude_proxy_account_popup.isHidden())
        if visible:
            key_views.append(self._ui.claude_proxy_btn)
            if not self._ui.claude_proxy_account_popup.isHidden():
                key_views.append(self._ui.claude_proxy_account_popup)
            y += 28
        before = set(body.subviews())
        next_y = end_group(body, card_start, y, width)
        self._ui._claude_conn_card = next((v for v in body.subviews() if v not in before), None)
        return next_y, key_views

    def _refresh_claude_proxy_button(self) -> bool:
        btn = getattr(self._ui, "claude_proxy_btn", None)
        if btn is None:
            return False
        metered_state = getattr(self._ui, "metered_state", None)
        real_accounts = (
            [
                a for a in metered_state.accounts
                if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
            ]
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
                    [
                        metered_account_brand_icon(a.config.provider, a.config.account_id)
                        for a in real_accounts
                    ],
                    size=14.0,
                    dark=is_appearance_dark(popup),
                    fallback_symbols="network",
                )
                popup.setHidden_(False)
                popup_visible = True
            else:
                popup.setHidden_(True)
        prev = getattr(self._ui, "_claude_proxy_visible", None)
        prev_popup = getattr(self._ui, "_claude_proxy_popup_visible", None)
        layout_changed = prev is not None and prev != visible
        popup_changed = prev_popup is not None and prev_popup != popup_visible
        if layout_changed:
            delta = 28 if visible else -28
            card = getattr(self._ui, "_claude_conn_card", None)
            if card is not None:
                f = card.frame()
                card.setFrame_(rect(f.origin.x, f.origin.y, f.size.width, f.size.height + delta))
            for v in getattr(self._ui, "_claude_post_conn_views", ()):
                f = v.frame()
                v.setFrameOrigin_(F.NSMakePoint(f.origin.x, f.origin.y + delta))
        self._ui._claude_proxy_visible = visible
        self._ui._claude_proxy_popup_visible = popup_visible
        if layout_changed or popup_changed:
            if hasattr(self._ui, "_claude_conn_key_views") and hasattr(self._ui, "_claude_tail_key_views"):
                extra = [btn] if visible else []
                if popup_visible and popup is not None:
                    extra.append(popup)
                switcher = getattr(self._ui, "hookup_target_segments", None)
                prefix = [switcher] if switcher is not None else []
                self._ui.settings_key_order["claude"] = [
                    *prefix,
                    *self._ui._claude_conn_key_views,
                    *extra,
                    *self._ui._claude_tail_key_views,
                ]
                if hasattr(self._ui, "settings_ctrl"):
                    self._ui.settings_ctrl.update_settings_key_order()
            if layout_changed and hasattr(self, "_layout_claude_advanced"):
                self._layout_claude_advanced()
        return visible

    def fill_claude_metered_proxy(self):
        state = getattr(self._ui, "metered_state", None)
        if state is None or "base_url" not in self._ui.fields:
            return
        real_accounts = [
            a for a in state.accounts
            if a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
        ]
        if not real_accounts:
            self._ui.settings_ctrl.show_form_message("请先在「按量」设置页添加按量账号", "error")
            return
        if not state.proxy_running:
            self._ui.settings_ctrl.show_form_message("请先在「按量」设置页开启本地计量代理", "error")
            return
        acct = None
        popup = getattr(self._ui, "claude_proxy_account_popup", None)
        picker_ids = getattr(self._ui, "_claude_proxy_account_ids", ())
        if len(real_accounts) > 1 and popup is not None and not popup.isHidden():
            idx = int(popup.indexOfSelectedItem())
            if 0 <= idx < len(picker_ids):
                target_id = picker_ids[idx]
                acct = next((a for a in real_accounts if a.config.account_id == target_id), None)
        if acct is None:
            acct = next((a for a in real_accounts if a.config.enabled), real_accounts[0])
        url = claude_code.metered_proxy_anthropic_url(state.proxy_port, acct.config.account_id)
        self._ui.fields["base_url"].setStringValue_(url)
        msg = f"已填入按量代理路由：{acct.config.label}"
        tone = "ok"
        key_field = self._ui.fields.get("api_key")
        has_entered_key = bool(key_field is not None and str(key_field.stringValue()).strip())
        has_stored_key = bool(self.stored_inference_key(self._ui.claude_provider))
        if acct.config.proxy_inject_key:
            token = resolve_running_proxy_token(self._ui)
            if token and key_field is not None:
                key_field.setStringValue_(token)
                msg += "（已填入本地代理令牌）"
            elif not token:
                msg = f"{msg}；本地代理令牌尚未就绪，直接请求可能返回 401"
                tone = "warning"
        elif acct.config.allow_unauthenticated_passthrough:
            if not has_entered_key and not has_stored_key:
                msg = f"{msg}；该账号已关闭密钥注入，请填写上游 API Key（否则将返回 401）"
                tone = "warning"
            else:
                msg += "（透传模式）"
        else:
            msg = f"{msg}；该账号未开启密钥注入且未允许无鉴权透传，未携带有效密钥将返回 401"
            tone = "warning"
        self._ui.settings_ctrl.show_form_message(msg, tone)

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
        y, self._ui.model_popup = self._build_model_rows(
            body, card_start + T.GUTTER, field_width, "model", "模型",
            "自定义模型 ID（填写后优先）", seed["claude_model"], seed["claude_custom"])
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
        return end_group(body, card_start, y + T.BUTTON_HEIGHT + T.ROW_GAP, width)

    def _build_claude_advanced(self, body, y, width, field_width, seed):
        self._ui.claude_advanced_button = button(
            body, "高级选项", T.PAGE_INSET, y, 98, self._ui.actions, "claude-advanced", bezel="recessed")
        self._ui.claude_advanced_button.setImagePosition_(A.NSImageLeft)
        self._ui.claude_advanced_button.setButtonType_(A.NSButtonTypeOnOff)
        text_label(body, "Auto mode 和 Subagent", T.PAGE_INSET + 106, y + 6,
                   field_width - 106, role="detail", color=SECONDARY)
        y += T.BUTTON_HEIGHT + T.LABEL_GAP
        advanced = _stretch(FlippedView.alloc().initWithFrame_(rect(0, y, width, 1)))
        body.addSubview_(advanced)
        self._ui.claude_advanced_body = advanced
        bottom, self._ui.auto_popup = self._build_model_rows(
            advanced, T.GUTTER, field_width, "auto_model", "Auto mode 分类模型",
            "Auto mode 自定义模型 ID（填写后优先）", seed["claude_auto_model"],
            seed["claude_auto_custom"], AUTO_MODEL_PLACEHOLDER)
        bottom += stretch_label(
            advanced, "分类模型用于判断工具调用是否安全。选择轻量模型可减少判断超时。",
            bottom, field_width, role="detail", color=SECONDARY) + T.ROW_GAP
        bottom, self._ui.subagent_popup = self._build_model_rows(
            advanced, bottom, field_width, "subagent_model", "Subagent 模型",
            "Subagent 自定义模型 ID（填写后优先）", seed["claude_subagent_model"],
            seed["claude_subagent_custom"], SUBAGENT_MODEL_PLACEHOLDER)
        # end_group includes the following section gap. This is the last group.
        end = end_group(advanced, 0, bottom, width) - T.GROUP_GAP
        advanced.setFrameSize_(F.NSMakeSize(width, end))

    def _build_claude_page(self, provider, current):
        body, width, field_width = self._ui.settings_ctrl.settings_document("claude")
        for stale in ("claude_region", "base_url", "api_key", "model", "auto_model", "subagent_model",
                      "codex_region", "codex_base_url", "codex_api_key", "codex_env_key", "codex_model"):
            self._ui.fields.pop(stale, None)
            self._ui.field_wells.pop(stale, None)
        if getattr(self._ui, "claude_feedback", None) is not None:
            self._ui.claude_feedback.setStringValue_("")
        target = getattr(self._ui, "hookup_target", "claude")
        if target not in ("claude", "codex"):
            target = "claude"
        self._ui.hookup_target = target
        switcher = KeyboardSegments.alloc().initWithFrame_(F.NSMakeRect(T.PAGE_INSET, 12, field_width, 28))
        switcher.setSegmentCount_(2)
        seg_w = round(field_width / 2)
        dark = is_appearance_dark(body)
        switcher.setLabel_forSegment_("Claude Code", 0)
        set_segment_brand_icon(switcher, 0, "claude_code", size=13.0, dark=dark)
        switcher.setWidth_forSegment_(seg_w, 0)
        switcher.setLabel_forSegment_("Codex", 1)
        set_segment_brand_icon(switcher, 1, "codex", size=13.0, dark=dark)
        switcher.setWidth_forSegment_(field_width - seg_w, 1)
        switcher.setSelectedSegment_(1 if target == "codex" else 0)
        switcher.setTarget_(self._ui.actions)
        switcher.setAction_("menuAction:")
        switcher.setIdentifier_("hookup-target")
        _stretch(switcher)
        body.addSubview_(switcher)
        self._ui.hookup_target_segments = switcher
        if target == "codex":
            self._ui.model_popup = self._ui.auto_popup = self._ui.subagent_popup = None
            self._ui.model_status_label = self._ui.model_refresh_button = None
            self._ui.ark_plan_popup = None
            codex_prov = provider if get_provider(provider).supports_codex_hookup else (
                getattr(self._ui, "codex_provider", "") or "volcengine"
            )
            self._ui.codex_ctrl._build_codex_page(codex_prov, current, body, width, field_width, 48)
            return

        self._ui.codex_model_popup = self._ui.codex_status_label = self._ui.codex_refresh_btn = None
        if provider != "volcengine":
            self._ui.ark_plan_popup = None
        self._ui.claude_provider = provider
        spec = get_provider(provider)
        try:
            self._ui.inference_key = cached_cred_get(
                self._ui,
                ("inference_key", provider),
                lambda: self._ui.storage.load_inference_key(provider),
            )
        except QueryError as exc:
            self._ui.inference_key = None
            self._ui.settings_messages["claude"] = (exc.message, "error")
        region = self._ui.claude_regions.get(provider, current.region if current.provider == provider else spec.default_region)
        seed = self.claude_seed(provider)
        if provider == "volcengine" and not seed["claude_base_url"]:
            plan_type = self._active_ark_plan_type(provider)
            if plan_type:
                seed["claude_base_url"] = spec.default_claude_base_url("", plan_type)
        self._ui._claude_options = self._effective_claude_options(provider, base_url=seed["claude_base_url"])
        y, connection_views = self._build_claude_connection(
            body, width, field_width, provider, spec, region, seed["claude_base_url"], top_y=48)
        conn_views_set = set(body.subviews())
        y = self._build_main_model(body, y, width, field_width, provider, seed)
        self._build_claude_advanced(body, y, width, field_width, seed)
        self._ui._claude_post_conn_views = [v for v in body.subviews() if v not in conn_views_set]
        self._ui._claude_tail_key_views = [
            self._ui.model_popup, self._ui.fields["model"],
            self._ui.model_refresh_button, self._ui.claude_advanced_button,
        ]
        self._ui.settings_key_order["claude"] = [switcher, *connection_views, *self._ui._claude_tail_key_views]
        self._ui.claude_feedback.setStringValue_("")
        self._layout_claude_advanced()

    def _layout_claude_advanced(self):
        expanded = self._ui.claude_advanced_expanded
        advanced_button = self._ui.claude_advanced_button
        advanced = self._ui.claude_advanced_body
        advanced_button.setState_(A.NSControlStateValueOn if expanded else A.NSControlStateValueOff)
        advanced_button.setImage_(disclosure_image(expanded))
        advanced_button.setAccessibilityExpanded_(expanded)
        advanced_button.setAccessibilityLabel_("收起高级选项" if expanded else "展开高级选项")
        advanced.setHidden_(not expanded)
        body = advanced.superview()
        bottom = F.NSMaxY((advanced if expanded else advanced_button).frame())
        body.setFrameSize_(F.NSMakeSize(body.frame().size.width, bottom + T.GROUP_GAP))

    def toggle_claude_advanced(self):
        self._ui.settings.makeFirstResponder_(self._ui.claude_advanced_button)
        self._ui.claude_advanced_expanded = not self._ui.claude_advanced_expanded
        self._layout_claude_advanced()
        self._ui.settings_ctrl.update_settings_key_order()
        if self._ui.claude_advanced_expanded:
            self._ui.settings_ctrl.reveal_setting(self._ui.auto_popup)
            if self._ui.settings is not None and self._ui.settings.isVisible():
                M.animate_entrance(M.ensure_layer(self._ui.claude_advanced_body), dy=-6.0,
                                   fade=True, duration=M.DUR_STANDARD,
                                   key="motion.claude-advanced")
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
        override = self._ui._confirm_override
        if override is not None:
            return bool(override(lines)) if callable(override) else bool(override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_(title)
        box.setInformativeText_("\n".join(lines))
        box.addButtonWithTitle_("确认写入")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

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
            existing_key = self.stored_inference_key(provider)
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
                if not self.confirm_claude_write(changes):
                    self.show_claude_message("已取消本次写入。", "neutral")
                    return
                _ht = getattr(self._ui, "hookup_target", "claude")
                if (
                    self._ui.settings is not None
                    and (
                        not bool(self._ui.settings.isVisible())
                        or (isinstance(_ht, str) and _ht != "claude")
                        or self._ui.claude_provider != provider
                    )
                ):
                    return
                try:
                    result = claude_code.apply_request(request, settings_path, expected_version=digest)
                except QueryError as exc:
                    self.show_claude_message(f"配置文件写入失败。{exc.message}")
                    return
                self._ui._pending_claude_writes[provider] = (request, result)

            notes = [f"配置已就绪：{settings_path}"]
            if result.backup_path:
                notes.append(f"原文件备份：{result.backup_path}")
            failures = []
            proxy_port, running_token = self._running_proxy_info()
            is_ephemeral_proxy_token = bool(
                running_token
                and request.api_key == running_token
                and is_own_local_proxy_url(request.base_url, proxy_port)
            )
            claude_state = self._claude_ctrl()
            if is_ephemeral_proxy_token:
                claude_state.key_drafts.pop(provider, None)
                self._ui.fields["api_key"].setStringValue_("")
                notes.append("本地代理令牌已写入（未覆盖服务商钥匙串）")
            else:
                try:
                    stored_key = cached_cred_get(
                        self._ui,
                        ("inference_key", provider),
                        lambda: self._ui.storage.load_inference_key(provider),
                    )
                    if stored_key != request.api_key:
                        self._ui.storage.save_inference_key(request.api_key, provider)
                        cached_cred_set(self._ui, ("inference_key", provider), request.api_key)
                    self._ui.inference_key = request.api_key
                    claude_state.key_drafts.pop(provider, None)
                    runtime = getattr(self._ui, "runtime", None)
                    if runtime is not None and getattr(runtime, "codex_state", None) is not None:
                        runtime.codex_state.key_drafts.pop(provider, None)
                    codex_ctrl = getattr(self._ui, "codex_ctrl", None)
                    if codex_ctrl is not None and hasattr(codex_ctrl, "_codex_ctrl"):
                        codex_ctrl._codex_ctrl().key_drafts.pop(provider, None)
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
                self.show_claude_message("\n".join(notes + ["请重开 Claude Code 会话以确认生效"]), "ok")
        finally:
            self._ui._applying_claude = False
