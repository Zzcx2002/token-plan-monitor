"""Preferences tab builder for macOS SettingsWindow."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from .. import __version__
from ..core.appearance import (
    CARD_PLAN_MODE_LABEL,
    CARD_PLAN_MODE_LABELS,
    CARD_PLAN_MODES,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    QUOTA_STYLES,
    THEME_LABELS,
    THEME_MODES,
)
from ..core.models import QuotaWindow
from ..core.presentation import QuotaReading
from . import theme as T
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
    SECONDARY,
    KeyboardSegments,
    _pin_right,
    _stretch,
    button,
    checkbox,
    end_group,
    group_title,
    kv_numeric_row,
    popup_kv_row,
    rect,
    text_label,
)


def build_alert_group(shell, body, y, field_width, width, enabled, threshold, reset):
    """Build the notification preferences card group."""
    y = group_title(body, "通知", y, field_width)
    card_start = y
    y += T.CARD_PAD
    shell.alert_enabled_button, y = checkbox(
        body, "启用系统通知", enabled, y, field_width,
        subtitle="任一周期低于阈值时提醒一次，额度恢复或重置后可再次提醒")
    y += T.ROW_GAP + 2
    y, shell.fields["alert_threshold"], shell.field_wells["alert_threshold"] = kv_numeric_row(
        body, "低额度提醒阈值（1–99）", threshold, y, field_width, unit="%")
    y += T.ROW_GAP + 2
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


def build_preferences_page(shell, current):
    """Build the appearance, refresh interval, and alert preferences page."""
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
    shell.theme_segments.setTarget_(shell.actions)
    shell.theme_segments.setAction_("menuAction:")
    shell.theme_segments.setIdentifier_("theme-segments")
    shell.theme_segments.setAccessibilityLabel_("界面外观主题")
    body.addSubview_(shell.theme_segments)
    y += 32 + T.ROW_GAP
    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP
    cpm_label = text_label(body, CARD_PLAN_MODE_LABEL, T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
    cpm_label.setAutoresizingMask_(A.NSViewWidthSizable)
    shell.card_plan_mode_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
        rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
    shell.card_plan_mode_segments.setSegmentCount_(len(CARD_PLAN_MODES))
    for idx, mode in enumerate(CARD_PLAN_MODES):
        shell.card_plan_mode_segments.setLabel_forSegment_(CARD_PLAN_MODE_LABELS[mode], idx)
        shell.card_plan_mode_segments.setWidth_forSegment_(103, idx)
    cur_cpm = getattr(shell, "card_plan_mode", "single")
    shell.card_plan_mode_segments.setSelectedSegment_(
        CARD_PLAN_MODES.index(cur_cpm) if cur_cpm in CARD_PLAN_MODES else 0
    )
    shell.card_plan_mode_segments.setAccessibilityLabel_(CARD_PLAN_MODE_LABEL)
    body.addSubview_(shell.card_plan_mode_segments)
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
    y = group_title(body, "关于与诊断", y, field_width)
    start = y
    y += T.CARD_PAD
    _stretch(text_label(body, f"Token Plan Monitor v{__version__}", T.PAGE_INSET, y, field_width, role="body"))
    y += 22 + T.ROW_GAP
    shell.open_logs_button = button(
        body, "打开日志目录", T.PAGE_INSET, y, 112, shell.actions, "open-logs-dir",
    )
    shell.open_data_button = button(
        body, "打开数据目录", T.PAGE_INSET + 120, y, 112, shell.actions, "open-data-dir",
    )
    shell.copy_diagnostics_button = button(
        body, "复制诊断摘要", T.PAGE_INSET + 240, y, 118, shell.actions, "copy-diagnostics",
    )
    y = end_group(body, start, y + T.BUTTON_HEIGHT + T.ROW_GAP, width)
    body.setFrameSize_(F.NSMakeSize(width, y))
    shell.settings_key_order["preferences"] = [
        shell.quota_style_popup, shell.theme_segments, shell.card_plan_mode_segments,
        shell.fields["interval"], shell.alert_enabled_button,
        shell.fields["alert_threshold"], shell.alert_reset_button,
        shell.open_logs_button, shell.open_data_button, shell.copy_diagnostics_button,
    ]
