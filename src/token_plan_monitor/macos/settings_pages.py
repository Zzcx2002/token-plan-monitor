"""Account and preferences tab builders for macOS SettingsWindow."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..core.appearance import (
        QUOTA_STYLE_LABEL,
        QUOTA_STYLE_LABELS,
        QUOTA_STYLES,
        THEME_LABELS,
        THEME_MODES,
)
from ..core.models import QueryError, QuotaWindow
from ..core.presentation import QuotaReading
from ..providers import get_provider
from . import theme as T
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
        SECONDARY,
        KeyboardSegments,
        _pin_right,
        _stretch,
        button,
        card_surface,
        checkbox,
        disclosure_image,
        end_group,
        form_row,
        group_title,
        kv_numeric_row,
        popup_kv_row,
        rect,
        stretch_label,
        text_label,
)


def build_alert_group(shell, body, y, field_width, width, enabled, threshold, reset):
        y = group_title(body, "通知", y, field_width)
        card_start = y
        y += T.CARD_PAD
        shell.alert_enabled_button, y = checkbox(
            body, "启用系统通知", enabled, y, field_width,
            subtitle="任一周期低于阈值时提醒一次，额度恢复或重置后可再次提醒")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        y, shell.fields["alert_threshold"], shell.field_wells["alert_threshold"] = kv_numeric_row(
            body, "低额度提醒阈值（1–99）", threshold, y, field_width, unit="%")
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        shell.alert_reset_button, y = checkbox(body, "窗口重置时提醒", reset, y, field_width)
        y += T.ROW_GAP
        text, color = shell._alert_status_copy()
        shell.alert_status_box = _stretch(T.surface(
            body, T.PAGE_INSET, y, field_width, 28,
            fill="well-inset", corner=6, behind=False))
        shell.alert_status_label = _stretch(text_label(
            body, text, T.PAGE_INSET + 10, y + 6, max(1, field_width - 20), 12, color=color))
        shell.alert_status_label.setAccessibilityLabel_("系统通知状态")
        box_h = max(28, shell.alert_status_label.frame().size.height + 10)
        shell.alert_status_box.setFrameSize_(F.NSMakeSize(field_width, box_h))
        y += box_h + T.ROW_GAP
        return end_group(body, card_start, y, width)


def build_account_page(shell, provider, current):
        shell.settings_provider = provider
        spec = get_provider(provider)
        try:
            shell.existing = shell.storage.load_credentials(provider)
        except QueryError as exc:
            shell.existing = None
            shell.settings_messages["account"] = (exc.message, "error")
        body, width, field_width = shell.settings_document("account")
        card_start = group_title(body, "账号连接", T.GUTTER, field_width)
        y, shell.provider_popup = shell.settings_provider_popup(
            body, field_width, provider, "监控服务商", "provider", card_start + T.CARD_PAD, inline=True)
        y += T.ROW_GAP
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        if spec.auth_mode == "local_ls":
            for key in ("ak", "sk", "region"):
                shell.fields.pop(key, None)
                shell.field_wells.pop(key, None)
            y += stretch_label(body, spec.credential_note, y, field_width, role="detail", color=SECONDARY) + 2
            shell.help_expanded = False
            shell.help_button = button(body, "查看工作原理与边界", T.PAGE_INSET, y, 168,
                                      shell.actions, "credential-help", bezel="recessed")
            shell.help_button.setImage_(disclosure_image(False))
            shell.help_button.setImagePosition_(A.NSImageLeft)
            shell.help_button.setButtonType_(A.NSButtonTypeOnOff)
            shell.help_button.setAccessibilityLabel_("展开说明")
            shell.help_button.setAccessibilityExpanded_(False)
            y += T.BUTTON_HEIGHT
            shell.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                                 field_width, role="detail", color=SECONDARY))
            shell.help_text.setHidden_(True)
            shell.credential_card = _stretch(card_surface(
                body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.CARD_PAD))
            body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
            shell.settings_key_order["account"] = [shell.provider_popup, shell.help_button]
            return
        ak = shell.existing.access_key_id if shell.existing else ""
        region = current.region if provider == current.provider else spec.default_region
        ak, secret, region = shell.account_drafts.get(provider, (ak, "", region))
        sk_hint = "沿用原 AK 时可留空" if shell.existing else "必填"
        for key, title, value, secure in (
            ("ak", spec.access_key_label, ak, False),
            ("sk", f"{spec.secret_key_label}（{sk_hint}）", secret, True),
            ("region", "地域（Region）", region, False),
        ):
            y, shell.fields[key], shell.field_wells[key] = form_row(body, title, value, secure, y, field_width)
            y += T.ROW_GAP
        y += stretch_label(body, spec.credential_note.format(store=shell.storage.credential_store_name),
                           y, field_width, role="detail", color=SECONDARY) + 2
        shell.help_expanded = False
        shell.help_button = button(body, "如何获取 AK/SK", T.PAGE_INSET, y, 144,
                                  shell.actions, "credential-help", bezel="recessed")
        shell.help_button.setImage_(disclosure_image(False))
        shell.help_button.setImagePosition_(A.NSImageLeft)
        shell.help_button.setButtonType_(A.NSButtonTypeOnOff)
        shell.help_button.setAccessibilityLabel_("展开凭据说明")
        shell.help_button.setAccessibilityExpanded_(False)
        y += T.BUTTON_HEIGHT
        shell.help_text = _stretch(text_label(body, spec.help_text, T.PAGE_INSET, y + T.LABEL_GAP,
                                             field_width, role="detail", color=SECONDARY))
        shell.help_text.setHidden_(True)
        shell.credential_card = _stretch(card_surface(
            body, card_start, width - 2 * T.CARD_INSET, y - card_start + T.CARD_PAD))
        body.setFrameSize_(F.NSMakeSize(width, y + T.CARD_PAD + T.GROUP_GAP))
        shell.settings_key_order["account"] = [
            shell.provider_popup, *(shell.fields[key] for key in ("ak", "sk", "region")), shell.help_button]


def build_preferences_page(shell, current):
        body, width, field_width = shell.settings_document("preferences")
        y = group_title(body, "外观与图形", T.GUTTER, field_width)
        start = y
        y, shell.quota_style_popup = popup_kv_row(
            body, QUOTA_STYLE_LABEL, y + T.CARD_PAD, field_width, list(QUOTA_STYLE_LABELS.values()),
            QUOTA_STYLES.index(shell.quota_style), accessibility=QUOTA_STYLE_LABEL, popup_width=148)
        shell.quota_style_popup.setTarget_(shell.actions)
        shell.quota_style_popup.setAction_("menuAction:")
        shell.quota_style_popup.setIdentifier_("quota-style-popup")
        y += T.ROW_GAP + 2
        # Visual style preview cards synced with quota_style_popup
        shell.quota_style_cards = {}
        card_gap = 10
        card_w = max(120, (field_width - card_gap) / 2)
        card_h = 56
        sample_reading = QuotaReading(
            QuotaWindow("five_hour", 28.0), "72.0%", "", "neutral", "", "", None)
        sample_low = QuotaReading(
            QuotaWindow("weekly", 78.0), "22.0%", "", "neutral", "", "", None)
        for idx, (style_key, title, desc) in enumerate((
            ("ring", "圆环仪表", "视觉直观聚焦余量"),
            ("default", "极简条形", "紧凑条形进度"),
        )):
            cx = T.PAGE_INSET + idx * (card_w + card_gap)
            selected = shell.quota_style == style_key
            card_bg = T.surface(
                body, cx, y, card_w, card_h,
                fill="info-tint" if selected else "well-inset",
                corner=10, behind=False)
            shell.quota_style_cards[style_key] = card_bg
            if style_key == "ring":
                mini_ring = QuotaRing.alloc().initWithFrame_(rect(10, 13, 30, 30))
                mini_ring.set_reading(sample_reading)
                card_bg.addSubview_(mini_ring)
            else:
                mini_top = QuotaBar.alloc().initWithFrame_(rect(10, 20, 30, 6))
                mini_top.set_reading(sample_reading, show_ticks=False, show_tip=False)
                mini_top.setAccessibilityElement_(False)
                mini_bottom = QuotaBar.alloc().initWithFrame_(rect(10, 30, 30, 6))
                mini_bottom.set_reading(sample_low, show_ticks=False, show_tip=False)
                mini_bottom.setAccessibilityElement_(False)
                card_bg.addSubview_(mini_top)
                card_bg.addSubview_(mini_bottom)
            _stretch(text_label(card_bg, title, 48, 10, max(1, card_w - 56), role="status"))
            _stretch(text_label(card_bg, desc, 48, 28, max(1, card_w - 56), role="caption", color=SECONDARY))
            hit = button(card_bg, "", 0, 0, card_w, shell.actions, f"quota-style-card:{style_key}", bezel="recessed", height=card_h)
            hit.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
            hit.setBordered_(False)
            hit.setTransparent_(True)
            hit.setAccessibilityLabel_(f"选择{title}")
        shell._quota_style_cards_y = y
        y += card_h + T.ROW_GAP + 2
        _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
        y += T.SEAM_HEIGHT + T.ROW_GAP
        theme_label = text_label(body, "界面外观主题", T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
        theme_label.setAutoresizingMask_(A.NSViewWidthSizable)
        shell.theme_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
            rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
        shell.theme_segments.setSegmentCount_(len(THEME_MODES))
        for idx, mode in enumerate(THEME_MODES):
            shell.theme_segments.setLabel_forSegment_(THEME_LABELS[mode], idx)
            shell.theme_segments.setWidth_forSegment_(68, idx)
        shell.theme_segments.setSelectedSegment_(THEME_MODES.index(shell.theme_mode))
        shell.theme_segments.setAccessibilityLabel_("界面外观主题")
        body.addSubview_(shell.theme_segments)
        y = end_group(body, start, y + 32 + T.ROW_GAP, width)

        y = group_title(body, "自动刷新", y, field_width)
        start = y
        y, shell.fields["interval"], shell.field_wells["interval"] = kv_numeric_row(
            body, "刷新间隔（5–1440）", str(current.refresh_minutes),
            y + T.CARD_PAD, field_width, unit="分钟")
        y = end_group(body, start, y + T.ROW_GAP, width)
        alerts = current.alert
        y = build_alert_group(shell, body, y, field_width, width,
                                    alerts.enabled, str(alerts.threshold_percent), alerts.notify_on_reset)
        body.setFrameSize_(F.NSMakeSize(width, y))
        shell.settings_key_order["preferences"] = [
            shell.quota_style_popup, shell.theme_segments, shell.fields["interval"],
            shell.alert_enabled_button, shell.fields["alert_threshold"], shell.alert_reset_button]
