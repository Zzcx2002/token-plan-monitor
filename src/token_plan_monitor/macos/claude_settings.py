"""Claude Code settings page, model catalogue fetching, and config application for macOS."""
from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import replace
from pathlib import Path

import AppKit as A
import Foundation as F

from .. import claude_code
from ..claude_code import ClaudeConfigError
from ..metered_log_reader import CLAUDE_LOG_ACCOUNT_ID, CODEX_LOG_ACCOUNT_ID
from ..model_catalog import catalog_origin, merge_model_options, official_catalog
from ..models import ClaudeProviderPrefs, QueryError
from ..providers import get_provider
from . import motion as M
from . import theme as T
from .layout import (
    FieldValidationError,
    model_popup_index,
    resolve_claude_seed,
    validate_claude_configuration,
)
from .widgets import (
    AUTO_MODEL_PLACEHOLDER,
    FlippedView,
    ModelPopup,
    SECONDARY,
    SETTINGS_FEEDBACK_MAX_HEIGHT,
    SUBAGENT_MODEL_PLACEHOLDER,
    _stretch,
    button,
    disclosure_image,
    end_group,
    form_row,
    group_title,
    popup_row,
    rect,
    stretch_label,
    text_label,
)

logger = logging.getLogger(__name__)


class ClaudeSettingsMixin:
    def claude_seed(self, provider):
        """Initial Claude section values for one provider: draft → live → prefs.

        The layering itself is the pure `resolve_claude_seed` (unit-tested);
        this only gathers the three sources. Falling back to the live file
        rather than to blank is what keeps a provider switch from wiping the
        base URL and model the user can see they had.
        """
        try:
            prefs = self.storage.load_claude_prefs(provider)
        except QueryError:
            prefs = ClaudeProviderPrefs()
        live_base_url = live_model = live_auto_model = live_subagent_model = ""
        try:
            document, _ = claude_code.read_document_at(self.resolve_claude_paths()[0])
        except (ClaudeConfigError, QueryError):
            document = None
        env = document.get("env") if isinstance(document, dict) else None
        if isinstance(env, dict):
            # Only the non-secret fields are echoed back; the token in the
            # live file is deliberately never surfaced into a text field.
            live_base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
            live_model = str(env.get("ANTHROPIC_MODEL") or "").strip()
            live_auto_model = str(env.get(claude_code.ENV_AUTO_MODE) or "").strip()
            live_subagent_model = str(env.get(claude_code.ENV_SUBAGENT) or "").strip()
        return resolve_claude_seed(get_provider(provider), self._claude_drafts.get(provider),
                                   prefs, live_base_url, live_model, live_auto_model,
                                   model_options=self._effective_claude_options(provider),
                                   live_subagent_model=live_subagent_model,
                                   restore_optional_draft=True)

    def _effective_claude_options(self, provider):
        """Static catalogue merged with any cached live models for this provider.

        The cache is the source of truth for what was fetched; an empty cache
        (offline / first run / fetch failed) keeps the static catalogue intact.
        """
        spec = get_provider(provider)
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return merge_model_options(spec.claude_models, fetched)
        return spec.claude_models

    def stored_inference_key(self, provider):
        """Best-known inference key for "leave blank to keep" semantics."""
        return self._claude_key_drafts.get(provider) or (
            self.inference_key if provider == self.claude_provider else None)

    def stash_claude_draft(self, provider):
        """Remember this provider's Claude form so switching cannot lose it.

        The three non-secret fields go to claude.json; the inference key stays
        in memory only, for as long as this process shows the dialog.
        """
        if self.model_popup is None:
            return
        *_, key_text, prefs = self.claude_form_values()
        self._claude_drafts[provider] = prefs
        if key_text.strip():
            self._claude_key_drafts[provider] = key_text.strip()
        try:
            self.storage.save_claude_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_claude_paths(self):
        """Resolve both target paths from the real environment at call time.

        `claude_paths_override` exists so the offline smoke can point the whole
        write at a temp directory instead of a real `~/.claude`.
        """
        if self.claude_paths_override is not None:
            return self.claude_paths_override
        environ, home = dict(os.environ), Path.home()
        return (claude_code.resolve_settings_path(environ, home),
                claude_code.resolve_onboarding_path(environ, home))

    def select_ark_plan(self):
        index = self.ark_plan_popup.indexOfSelectedItem()
        values = ("", *claude_code.ARK_PLAN_URLS.values())
        self.fields["base_url"].setStringValue_(values[index])

    def _build_claude_connection(self, body, width, field_width, provider, spec, region, base_url):
        card_start = group_title(body, "连接", T.GUTTER, field_width)
        row_top = card_start + T.CARD_PAD
        region_width = 132
        y, self.claude_provider_popup = self.settings_provider_popup(
            body, field_width - region_width - T.GUTTER, provider, "服务商", "claude-provider", row_top)
        region_bottom, self.fields["claude_region"], self.field_wells["claude_region"] = form_row(
            body, "地域（Region）", region, False, row_top, region_width,
            x=width - T.PAGE_INSET - region_width, autoresize=A.NSViewMinXMargin)
        y = max(y, region_bottom) + T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        key_views = [self.claude_provider_popup, self.fields["claude_region"]]
        if provider == "volcengine":
            if not base_url and self.state.provider == provider and self.state.snapshot:
                base_url = spec.default_claude_base_url("", self.state.snapshot.plan_type)
            urls = ("", *claude_code.ARK_PLAN_URLS.values())
            index = urls.index(base_url) if base_url in urls else 0
            y, self.ark_plan_popup = popup_row(
                body, "方舟套餐地址", y, field_width,
                ("自定义或选择套餐…", "Agent Plan", "Coding Plan"), index)
            self.ark_plan_popup.setTarget_(self.actions)
            self.ark_plan_popup.setAction_("menuAction:")
            self.ark_plan_popup.setIdentifier_("ark-plan")
            key_views.append(self.ark_plan_popup)
            y += T.ROW_GAP
        # A remembered key changes the label but is never echoed into the field.
        key_title = ("推理 API Key（已保存，留空保持不变）" if self.stored_inference_key(provider)
                     else f"推理 API Key（必填{spec.inference_key_hint}）")
        for key, title, value, secure in (
            ("base_url", ("Anthropic Base URL" if provider == "volcengine" else
                          "Anthropic Base URL（留空使用服务商默认地址）"), base_url, False),
            ("api_key", key_title, "", True),
        ):
            y, self.fields[key], self.field_wells[key] = form_row(
                body, title, value, secure, y, field_width)
            key_views.append(self.fields[key])
            y += T.ROW_GAP
        if not spec.claude_base_url_verified:
            y += stretch_label(body,
                               "⚠ 该服务商的 Anthropic 兼容端点未经验证，请填写服务商提供的地址并自行确认。",
                               y, field_width, 12,
                               color=T.tone("warning")) + T.ROW_GAP
        metered_state = getattr(self, "metered_state", None)
        if metered_state is not None and metered_state.proxy_running and metered_state.accounts:
            proxy_btn = button(
                body, "通过本地计量代理路由", T.PAGE_INSET, y, 168,
                self.actions, "use-metered-proxy-claude", bezel="recessed", height=24,
            )
            proxy_btn.setFont_(T.sized_font(11.5, "medium"))
            key_views.append(proxy_btn)
            y += 28
        return end_group(body, card_start, y, width), key_views

    def fill_claude_metered_proxy(self):
        state = getattr(self, "metered_state", None)
        if state is None or "base_url" not in self.fields:
            return
        real_accounts = [
            a for a in state.accounts
            if a.config.account_id not in (CLAUDE_LOG_ACCOUNT_ID, CODEX_LOG_ACCOUNT_ID)
        ]
        if not real_accounts:
            self.show_form_message("请先在「按量」设置页添加按量账号", "error")
            return
        if not state.proxy_running:
            self.show_form_message("请先在「按量」设置页开启本地计量代理", "error")
            return
        acct = next((a for a in real_accounts if a.config.enabled), real_accounts[0])
        url = claude_code.metered_proxy_anthropic_url(state.proxy_port, acct.config.account_id)
        self.fields["base_url"].setStringValue_(url)
        msg = f"已填入按量代理路由：{acct.config.label}"
        if acct.config.proxy_inject_key and "inference_key" in self.fields and hasattr(self, "metered_monitor"):
            token = self.metered_monitor.get_proxy_token()
            if token:
                self.fields["inference_key"].setStringValue_(token)
                msg += "（已填入本地代理令牌）"
        self.show_form_message(msg, "ok")

    def _build_model_rows(self, body, y, width, key, title, custom_title,
                          model_id, custom, placeholder=""):
        options = self._claude_options
        known = [option.id for option in options]
        offset = int(bool(placeholder))
        index = model_popup_index(known, model_id, custom if offset else "", offset,
                                  empty_index=0 if offset else len(known))
        y, popup = popup_row(body, title, y, width, ModelPopup.titles(options, placeholder), index)
        self._model_popups[key] = ModelPopup(popup, key, offset, placeholder)
        y, self.fields[key], self.field_wells[key] = form_row(
            body, custom_title, custom, False, y + T.ROW_GAP, width)
        return y + T.ROW_GAP, popup

    def _build_main_model(self, body, y, width, field_width, provider, seed):
        card_start = group_title(body, "主模型", y, field_width)
        y, self.model_popup = self._build_model_rows(
            body, card_start + T.GUTTER, field_width, "model", "模型",
            "自定义模型 ID（填写后优先）", seed["claude_model"], seed["claude_custom"])
        self.model_refresh_button = button(
            body, "刷新模型列表", T.PAGE_INSET, y, 106,
            self.actions, "refresh-models", bezel="recessed")
        self.model_refresh_button.setAccessibilityLabel_("在线刷新模型列表")
        status_text, status_tone = self._catalog_status_for(provider)
        status_color = SECONDARY if status_tone == "neutral" else T.tone(status_tone)
        status_x = 106 + T.GUTTER
        self.model_status_label = _stretch(text_label(
            body, status_text, T.PAGE_INSET + status_x, y + 4, field_width - status_x,
            role="detail", color=status_color))
        self.model_status_label.setFrameSize_(F.NSMakeSize(field_width - status_x, T.BUTTON_HEIGHT))
        self.model_status_label.setMaximumNumberOfLines_(2)
        self.model_status_label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.model_status_label.setToolTip_(status_text)
        self.model_status_label.setAccessibilityLabel_("模型列表状态")
        return end_group(body, card_start, y + T.BUTTON_HEIGHT + T.ROW_GAP, width)

    def _build_claude_advanced(self, body, y, width, field_width, seed):
        self.claude_advanced_button = button(
            body, "高级选项", T.PAGE_INSET, y, 98, self.actions, "claude-advanced", bezel="recessed")
        self.claude_advanced_button.setImagePosition_(A.NSImageLeft)
        self.claude_advanced_button.setButtonType_(A.NSButtonTypeOnOff)
        text_label(body, "Auto mode 和 Subagent", T.PAGE_INSET + 106, y + 6,
                   field_width - 106, role="detail", color=SECONDARY)
        y += T.BUTTON_HEIGHT + T.LABEL_GAP
        advanced = _stretch(FlippedView.alloc().initWithFrame_(rect(0, y, width, 1)))
        body.addSubview_(advanced)
        self.claude_advanced_body = advanced
        bottom, self.auto_popup = self._build_model_rows(
            advanced, T.GUTTER, field_width, "auto_model", "Auto mode 分类模型",
            "Auto mode 自定义模型 ID（填写后优先）", seed["claude_auto_model"],
            seed["claude_auto_custom"], AUTO_MODEL_PLACEHOLDER)
        bottom += stretch_label(
            advanced, "分类模型用于判断工具调用是否安全。选择轻量模型可减少判断超时。",
            bottom, field_width, role="detail", color=SECONDARY) + T.ROW_GAP
        bottom, self.subagent_popup = self._build_model_rows(
            advanced, bottom, field_width, "subagent_model", "Subagent 模型",
            "Subagent 自定义模型 ID（填写后优先）", seed["claude_subagent_model"],
            seed["claude_subagent_custom"], SUBAGENT_MODEL_PLACEHOLDER)
        # end_group includes the following section gap. This is the last group.
        end = end_group(advanced, 0, bottom, width) - T.GROUP_GAP
        advanced.setFrameSize_(F.NSMakeSize(width, end))

    def _build_claude_page(self, provider, current):
        self.claude_provider = provider
        spec = get_provider(provider)
        try:
            self.inference_key = self.storage.load_inference_key(provider)
        except QueryError as exc:
            self.inference_key = None
            self.settings_messages["claude"] = (exc.message, "error")
        body, width, field_width = self.settings_document("claude")
        region = self.claude_regions.get(provider, current.region if current.provider == provider else spec.default_region)
        seed = self.claude_seed(provider)
        self._claude_options = self._effective_claude_options(provider)
        y, connection_views = self._build_claude_connection(
            body, width, field_width, provider, spec, region, seed["claude_base_url"])
        y = self._build_main_model(body, y, width, field_width, provider, seed)
        self._build_claude_advanced(body, y, width, field_width, seed)
        self.settings_key_order["claude"] = [
            *connection_views, self.model_popup, self.fields["model"],
            self.model_refresh_button, self.claude_advanced_button]
        self.claude_feedback.setStringValue_("")
        self._layout_claude_advanced()

    def _layout_claude_advanced(self):
        expanded = self.claude_advanced_expanded
        advanced_button = self.claude_advanced_button
        advanced = self.claude_advanced_body
        advanced_button.setState_(A.NSControlStateValueOn if expanded else A.NSControlStateValueOff)
        advanced_button.setImage_(disclosure_image(expanded))
        advanced_button.setAccessibilityExpanded_(expanded)
        advanced_button.setAccessibilityLabel_("收起高级选项" if expanded else "展开高级选项")
        advanced.setHidden_(not expanded)
        body = advanced.superview()
        bottom = F.NSMaxY((advanced if expanded else advanced_button).frame())
        body.setFrameSize_(F.NSMakeSize(body.frame().size.width, bottom + T.GROUP_GAP))

    def toggle_claude_advanced(self):
        self.settings.makeFirstResponder_(self.claude_advanced_button)
        self.claude_advanced_expanded = not self.claude_advanced_expanded
        self._layout_claude_advanced()
        self.update_settings_key_order()
        if self.claude_advanced_expanded:
            self.reveal_setting(self.auto_popup)
            if self.settings is not None and self.settings.isVisible():
                M.animate_entrance(M.ensure_layer(self.claude_advanced_body), dy=-6.0,
                                   fade=True, duration=M.DUR_STANDARD,
                                   key="motion.claude-advanced")
        self.refresh_field_focus()

    def _layout_claude_feedback(self, width):
        scroll = self.claude_feedback_scroll
        view = self.claude_feedback
        show = self.settings_page == "claude" and bool(view.stringValue())
        scroll.setHidden_(not show)
        if not show:
            return 0
        scroll_width = width - 2 * T.PAGE_INSET
        scroll.setFrame_(rect(T.PAGE_INSET, T.ROW_GAP, scroll_width, SETTINGS_FEEDBACK_MAX_HEIGHT))
        clip_width = scroll.contentView().bounds().size.width
        view.setFrameSize_(F.NSMakeSize(clip_width, view.frame().size.height))
        height = self.settings_message_height(view)
        view.setFrameSize_(F.NSMakeSize(clip_width, height))
        scroll.documentView().setFrameSize_(F.NSMakeSize(clip_width, height))
        visible = min(height, SETTINGS_FEEDBACK_MAX_HEIGHT)
        scroll.setFrameSize_(F.NSMakeSize(scroll_width, visible))
        return visible + T.ROW_GAP

    def claude_form_values(self):
        """Snapshot the Claude section: (popup id, custom, base url, key, prefs).

        prefs deliberately exclude the inference key — that is vault-only.
        """
        known = [option.id for option in self._claude_options]
        # Placeholder and custom-marker selections read as ""; the custom text
        # field wins over the popup (see ClaudeProviderPrefs below).
        popup = self._model_popups["model"].value(known)
        custom = str(self.fields["model"].stringValue()).strip()
        auto_popup = self._model_popups["auto_model"].value(known)
        auto_custom = str(self.fields["auto_model"].stringValue()).strip()
        subagent_popup = self._model_popups["subagent_model"].value(known)
        subagent_custom = str(self.fields["subagent_model"].stringValue()).strip()
        base_url = str(self.fields["base_url"].stringValue()).strip()
        key = str(self.fields["api_key"].stringValue())
        prefs = ClaudeProviderPrefs(
            model="" if custom else popup, custom_model=custom, base_url=base_url,
            auto_mode_model="" if auto_custom else auto_popup,
            auto_mode_custom_model=auto_custom,
            subagent_model="" if subagent_custom else subagent_popup,
            subagent_custom_model=subagent_custom)
        return popup, custom, base_url, key, prefs

    # --- Live model catalogue -------------------------------------------------
    # Fetching runs on a daemon thread and only ever hands results back through
    # _catalog_events; every Cocoa mutation happens in drain_model_catalog on the
    # main tick. A failure keeps the static catalogue, so the dialog never blocks
    # on the network and never loses its model list.

    def _catalog_status_for(self, provider):
        if provider in self._catalog_status:
            return self._catalog_status[provider]
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def _set_catalog_status(self, provider, text, tone):
        self._catalog_status[provider] = (text, tone)
        if (self.settings is not None and self.settings.isVisible()
                and self.claude_provider == provider
                and self.model_status_label is not None):
            color = SECONDARY if tone == "neutral" else T.tone(tone)
            self.model_status_label.setTextColor_(color)
            self.model_status_label.setStringValue_(text)
            self.model_status_label.setToolTip_(text)

    def _catalog_fetch_target(self, provider):
        """Resolve (base_url, key) for a fetch from the live form, then defaults."""
        spec = get_provider(provider)
        base_url = key = ""
        on_this_provider = (self.settings is not None
                            and self.claude_provider == provider)
        if on_this_provider and "base_url" in self.fields:
            base_url = str(self.fields["base_url"].stringValue()).strip()
            key = str(self.fields["api_key"].stringValue()).strip()
        if not base_url:
            region = ""
            if on_this_provider and "claude_region" in self.fields:
                region = str(self.fields["claude_region"].stringValue()).strip()
            base_url = spec.default_claude_base_url(region or spec.default_region)
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def _maybe_auto_fetch(self, provider):
        """Auto-pull on open / provider switch, only when a key and URL exist."""
        if provider in self._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError:
            return
        if official_catalog(provider, base_url, origin):
            self._start_model_fetch(provider, base_url, key)

    def refresh_models(self):
        """Manual refresh button: force a re-pull with the current form values."""
        provider = self.claude_provider
        if provider in self._catalog_inflight:
            return
        base_url, key = self._catalog_fetch_target(provider)
        if not key:
            self._set_catalog_status(provider, "请先填写推理 API Key", "warning")
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError as exc:
            self._set_catalog_status(provider, exc.message, "warning")
            return
        if not official_catalog(provider, base_url, origin):
            if not self.confirm_catalog_origin(provider, origin):
                self._set_catalog_status(provider, "已取消在线刷新", "neutral")
                return
        self._start_model_fetch(provider, base_url, key)

    def confirm_catalog_origin(self, provider, origin):
        box = A.NSAlert.alloc().init()
        box.setMessageText_("向自定义地址发送推理 Key？")
        box.setInformativeText_(f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。")
        box.addButtonWithTitle_("取消")
        box.addButtonWithTitle_("发送并刷新")
        return box.runModal() == A.NSAlertSecondButtonReturn

    def _start_model_fetch(self, provider, base_url, key):
        self._catalog_inflight.add(provider)
        self._set_catalog_status(provider, "正在在线获取模型列表…", "neutral")
        threading.Thread(
            target=self._fetch_models_worker,
            args=(provider, base_url, key),
            name=f"model-catalog-{provider}",
            daemon=True,
        ).start()

    def _fetch_models_worker(self, provider, base_url, key):
        try:
            ids = self._fetch_model_ids(base_url, key)
            self._catalog_events.put((provider, ids, None))
        except QueryError as exc:
            self._catalog_events.put((provider, None, exc.message))
        except Exception:
            logger.exception("Unexpected model catalogue fetch failure")
            self._catalog_events.put((provider, None, "模型列表获取失败"))

    def drain_model_catalog(self):
        while True:
            try:
                provider, ids, error = self._catalog_events.get_nowait()
            except queue.Empty:
                return
            self._catalog_inflight.discard(provider)
            if error is not None:
                self._set_catalog_status(
                    provider, f"在线获取失败：{error}，已用内置清单", "warning")
                continue
            try:
                self.storage.save_model_catalog(provider, ids)
            except QueryError:
                pass
            self._set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok")
            if (self.settings is not None and self.settings.isVisible()
                    and self.claude_provider == provider
                    and not self._applying_claude):
                options = merge_model_options(get_provider(provider).claude_models, ids)
                self._apply_catalog_options(options)

    def _apply_catalog_options(self, options):
        """Rebuild just the model popups in place, preserving the selection.

        A full form rebuild would discard typing in the credential fields and
        bounce focus, so only the popups are touched. A selected model the plan
        no longer offers is demoted to the custom field rather than lost.
        """
        if (self.model_popup is None or self.auto_popup is None
                or self.subagent_popup is None):
            return
        popup, custom, _base, _key, prefs = self.claude_form_values()
        known = [option.id for option in options]
        self._model_popups["model"].repopulate(options, known, popup, custom, self.fields)
        self._model_popups["auto_model"].repopulate(
            options, known,
            prefs.auto_mode_custom_model or prefs.auto_mode_model,
            prefs.auto_mode_custom_model, self.fields)
        self._model_popups["subagent_model"].repopulate(
            options, known,
            prefs.subagent_custom_model or prefs.subagent_model,
            prefs.subagent_custom_model, self.fields)
        self._claude_options = options

    def show_claude_message(self, text, tone="error"):
        view = self.claude_feedback
        view.setStringValue_(text)
        view.setTextColor_(SECONDARY if tone == "neutral" else T.tone(tone))
        self.layout_settings()
        if text:
            scroll = self.claude_feedback_scroll
            scroll.contentView().scrollToPoint_(F.NSMakePoint(0, 0))
            scroll.reflectScrolledClipView_(scroll.contentView())
        self.update_settings_key_order()

    def confirm_claude_write(self, lines):
        if self._confirm_override is not None:
            return bool(self._confirm_override)
        box = A.NSAlert.alloc().init()
        box.setMessageText_("写入 Claude Code 配置？")
        box.setInformativeText_("\n".join(lines))
        box.addButtonWithTitle_("确认写入")
        box.addButtonWithTitle_("取消")
        box.setAlertStyle_(A.NSAlertStyleWarning)
        return box.runModal() == A.NSAlertFirstButtonReturn

    def apply_claude_config(self):
        """Validate, confirm, then write the provider + model into Claude Code."""
        if self._applying_claude:
            return
        self._applying_claude = True
        try:
            self.show_form_message("", "neutral")
            self.show_claude_message("", "neutral")
            provider = self.claude_provider
            popup, custom, base_url, key_text, prefs = self.claude_form_values()
            region = str(self.fields["claude_region"].stringValue())
            existing_key = self.stored_inference_key(provider)
            settings_path, onboarding_path = self.resolve_claude_paths()
            try:
                request = validate_claude_configuration(
                    provider, region, popup, custom, base_url, key_text, existing_key,
                    prefs.auto_mode_model, prefs.auto_mode_custom_model,
                    prefs.subagent_model, prefs.subagent_custom_model)
            except FieldValidationError as exc:
                self.show_form_message(exc.message, "error")
                self.focus_settings_field("claude_region" if exc.field == "region" else exc.field, shake=True)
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
            pending = self._pending_claude_writes.get(provider)
            if (pending and pending[0] == request and pending[1].settings_path == settings_path
                    and pending[1].written_digest == digest):
                result = pending[1]
            else:
                patch = claude_code.compute_env_patch(request, document)
                changes = claude_code.describe_changes(request, patch, document, settings_path, had_comments)
                if not self.confirm_claude_write(changes):
                    self.show_claude_message("已取消本次写入。", "neutral")
                    return
                try:
                    result = claude_code.apply_request(request, settings_path, expected_version=digest)
                except QueryError as exc:
                    self.show_claude_message(f"配置文件写入失败。{exc.message}")
                    return
                self._pending_claude_writes[provider] = (request, result)

            notes = [f"配置已就绪：{settings_path}"]
            if result.backup_path:
                notes.append(f"原文件备份：{result.backup_path}")
            failures = []
            try:
                if self.storage.load_inference_key(provider) != request.api_key:
                    self.storage.save_inference_key(request.api_key, provider)
                self.inference_key = request.api_key
                self._claude_key_drafts.pop(provider, None)
                self.fields["api_key"].setStringValue_("")
                notes.append("钥匙串已保存")
            except QueryError as exc:
                failures.append(f"钥匙串待保存：{exc.message}")
            try:
                applied = replace(prefs, base_url=request.base_url)
                if self.storage.load_claude_prefs(provider) != applied:
                    self.storage.save_claude_prefs(applied, provider)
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
                self._pending_claude_writes.pop(provider, None)
                self._claude_drafts.pop(provider, None)
                self.show_claude_message("\n".join(notes + ["请重开 Claude Code 会话以确认生效"]), "ok")
        finally:
            self._applying_claude = False
