"""Preferences tab builder for macOS SettingsWindow."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F
from objc import super

from .. import __version__
from ..core.appearance import (
    CARD_METERED_MODE_LABEL,
    CARD_METERED_MODE_LABELS,
    CARD_METERED_MODES,
    CARD_PLAN_MODE_LABEL,
    CARD_PLAN_MODE_LABELS,
    CARD_PLAN_MODES,
    QUOTA_STYLE_LABEL,
    QUOTA_STYLE_LABELS,
    QUOTA_STYLES,
    THEME_LABELS,
    THEME_MODES,
)
from ..core.export import build_redacted_diagnostics
from ..core.models import QuotaWindow
from ..core.presentation import QuotaReading
from . import theme as T
from .collapsible import CollapsibleSection, register_section
from .controls import FocusButton, install_tracking_area
from .metered_views import CopyPillButton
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


class _QuotaStyleCardButton(FocusButton):
    """Focusable hit target that drives hover feedback on its parent quota-style card."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._style_key = ""
        self._tracking_area = None
        return self

    def updateTrackingAreas(self):
        super().updateTrackingAreas()
        install_tracking_area(self)

    def mouseEntered_(self, event):
        card = self.superview()
        if card is not None and getattr(card, "fill", None) != "info-tint":
            card.fill = "card-hover"
            card.border_role = "accent"
            card.border_width = 1.0
            card.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        card = self.superview()
        if card is not None and getattr(card, "fill", None) != "info-tint":
            card.fill = "well-inset"
            card.border_role = "hairline"
            card.border_width = 1.0
            card.setNeedsDisplay_(True)


def build_alert_group(shell, body, y, field_width, width, enabled, threshold, reset):
    """Build the collapsible notification preferences section."""
    text, color = shell.settings_ctrl._alert_status_copy()
    notifier = getattr(shell, "notifier", None)
    auth_status = notifier.authorization_status() if notifier is not None and hasattr(notifier, "authorization_status") else ""
    legacy_dead = bool(getattr(notifier, "legacy_dead", False))
    denied = auth_status == "denied" or legacy_dead
    if denied:
        summary, summary_tone = ("通知组件不可用" if legacy_dead else "通知权限被拒"), "warning"
    elif enabled:
        summary = f"阈值 {threshold}%" + (" · 重置提醒" if reset else "")
        summary_tone = "info"
    else:
        summary, summary_tone = "已关闭", "default"
    state_store = getattr(shell, "_section_expanded_state", None)
    if denied and isinstance(state_store, dict):
        state_store["prefs:alerts"] = True
    sec = CollapsibleSection(
        body, y, width, "低额度告警与重置提醒",
        summary=summary, summary_tone=summary_tone, expanded=denied,
        section_key="prefs:alerts",
        state_store=state_store,
        page="preferences", ctrl=shell.settings_ctrl,
    )
    sy = T.ROW_GAP
    cw = sec.content_width
    shell.alert_enabled_button, sy = checkbox(
        sec.body_view, "启用系统通知", enabled, sy, cw,
        subtitle="任一周期低于阈值时提醒一次，额度恢复或重置后可再次提醒")
    sy += T.ROW_GAP + 2
    sy, shell.fields["alert_threshold"], shell.field_wells["alert_threshold"] = kv_numeric_row(
        sec.body_view, "低额度提醒阈值（1–99）", threshold, sy, cw, unit="%")
    sy += T.ROW_GAP + 2
    shell.alert_reset_button, sy = checkbox(sec.body_view, "窗口重置时提醒", reset, sy, cw)
    sy += T.ROW_GAP
    shell.alert_status_box = _stretch(T.surface(
        sec.body_view, T.PAGE_INSET, sy, cw, 28,
        fill="warning-tint" if denied else "well-inset",
        corner=6, behind=False,
        border="warning" if denied else None,
        border_width=1.0 if denied else 0.0))
    shell.alert_status_label = _stretch(text_label(
        sec.body_view, text, T.PAGE_INSET + 10, sy + 6, max(1, cw - 20), 12, color=color))
    shell.alert_status_label.setAccessibilityLabel_("系统通知状态")
    box_h = max(28, shell.alert_status_label.frame().size.height + 10)
    shell.alert_status_box.setFrameSize_(F.NSMakeSize(cw, box_h))
    sy += box_h + T.ROW_GAP
    sec.key_views = [shell.alert_enabled_button, shell.fields["alert_threshold"], shell.alert_reset_button]
    next_y = sec.finish_body(sy)
    register_section(body, sec, ui=shell, fields=("alert_threshold",))
    shell.prefs_alerts_section = sec
    return next_y + T.ROW_GAP


def build_preferences_page(shell, current):
    """Build the appearance, refresh interval, and alert preferences page."""
    body, width, field_width = shell.settings_ctrl.settings_document("preferences")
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
    quota_card_buttons = []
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
            corner=10, behind=False,
            border="accent" if selected else "hairline",
            border_width=1.5 if selected else 1.0)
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
        hit = _QuotaStyleCardButton.alloc().initWithFrame_(rect(0, 0, card_w, card_h))
        hit._style_key = style_key
        hit.setTitle_("")
        hit.setTarget_(shell.actions)
        hit.setAction_("menuAction:")
        hit.setIdentifier_(f"quota-style-card:{style_key}")
        hit.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        hit.setBordered_(False)
        hit.setTransparent_(True)
        hit.setAccessibilityLabel_(f"选择{title}")
        card_bg.addSubview_(hit)
        card_bg._hit_button = hit
        quota_card_buttons.append(hit)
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
    y += 32 + T.ROW_GAP
    _stretch(T.surface(body, T.PAGE_INSET, y, field_width, T.SEAM_HEIGHT, fill="seam"))
    y += T.SEAM_HEIGHT + T.ROW_GAP
    cmm_label = text_label(body, CARD_METERED_MODE_LABEL, T.PAGE_INSET, y + 6, max(1, field_width - 220), role="body")
    cmm_label.setAutoresizingMask_(A.NSViewWidthSizable)
    shell.card_metered_mode_segments = _pin_right(KeyboardSegments.alloc().initWithFrame_(
        rect(T.PAGE_INSET + field_width - 210, y, 210, 28)))
    shell.card_metered_mode_segments.setSegmentCount_(len(CARD_METERED_MODES))
    for idx, mode in enumerate(CARD_METERED_MODES):
        shell.card_metered_mode_segments.setLabel_forSegment_(CARD_METERED_MODE_LABELS[mode], idx)
        shell.card_metered_mode_segments.setWidth_forSegment_(103, idx)
    cur_cmm = getattr(shell, "card_metered_mode", "stacked")
    shell.card_metered_mode_segments.setSelectedSegment_(
        CARD_METERED_MODES.index(cur_cmm) if cur_cmm in CARD_METERED_MODES else 1
    )
    shell.card_metered_mode_segments.setAccessibilityLabel_(CARD_METERED_MODE_LABEL)
    body.addSubview_(shell.card_metered_mode_segments)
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
    about_sec = CollapsibleSection(
        body, y, width, "关于与诊断",
        summary=f"v{__version__}", summary_tone="default",
        section_key="prefs:about",
        state_store=getattr(shell, "_section_expanded_state", None),
        page="preferences", ctrl=shell.settings_ctrl,
    )
    ay = T.ROW_GAP
    acw = about_sec.content_width
    _stretch(text_label(about_sec.body_view, f"Token Plan Monitor v{__version__}", T.PAGE_INSET, ay, acw, role="body"))
    ay += 22 + T.ROW_GAP
    shell.open_logs_button = button(
        about_sec.body_view, "打开日志目录", T.PAGE_INSET, ay, 112, shell.actions, "open-logs-dir", bezel="recessed",
    )
    shell.open_data_button = button(
        about_sec.body_view, "打开数据目录", T.PAGE_INSET + 120, ay, 112, shell.actions, "open-data-dir", bezel="recessed",
    )
    copy_btn = CopyPillButton.alloc().initWithFrame_(rect(T.PAGE_INSET + 240, ay, 118, T.BUTTON_HEIGHT))
    copy_btn.setBezelStyle_(A.NSBezelStyleRecessed)
    copy_btn.setButtonType_(A.NSButtonTypeMomentaryPushIn)
    copy_btn.setFont_(T.sized_font(12.0, "medium"))
    copy_btn.setIdentifier_("copy-diagnostics")
    copy_btn.setAccessibilityLabel_("复制诊断摘要")
    copy_btn.configure(
        "复制诊断摘要",
        lambda: build_redacted_diagnostics(
            shell.storage,
            shell.storage.load_settings(),
            getattr(shell, "metered_preferences", None),
            getattr(shell, "agent_preferences", None),
        ),
    )
    about_sec.body_view.addSubview_(copy_btn)
    shell.copy_diagnostics_button = copy_btn
    about_sec.key_views = [shell.open_logs_button, shell.open_data_button, shell.copy_diagnostics_button]
    y = about_sec.finish_body(ay + T.BUTTON_HEIGHT + T.ROW_GAP) + T.GROUP_GAP
    register_section(body, about_sec, ui=shell)
    shell.prefs_about_section = about_sec
    body.setFrameSize_(F.NSMakeSize(width, y))
    shell.settings_key_order["preferences"] = [
        shell.quota_style_popup, *quota_card_buttons, shell.theme_segments,
        shell.card_plan_mode_segments, shell.card_metered_mode_segments,
        shell.fields["interval"],
        shell.prefs_alerts_section.header_button,
        about_sec.header_button,
    ]


def save_preferences_appearance(ui) -> None:
    """Persist and apply appearance preferences from the macOS Preferences tab."""
    idx = ui.quota_style_popup.indexOfSelectedItem()
    quota_style = QUOTA_STYLES[idx] if 0 <= idx < len(QUOTA_STYLES) else ui.quota_style
    theme_idx = ui.theme_segments.selectedSegment()
    theme_mode = THEME_MODES[theme_idx] if 0 <= theme_idx < len(THEME_MODES) else ui.theme_mode
    cpm_seg = getattr(ui, "card_plan_mode_segments", None)
    cpm_idx = cpm_seg.selectedSegment() if cpm_seg is not None else -1
    cur_cpm = getattr(ui, "card_plan_mode", "single")
    card_plan_mode = CARD_PLAN_MODES[cpm_idx] if 0 <= cpm_idx < len(CARD_PLAN_MODES) else cur_cpm
    cmm_seg = getattr(ui, "card_metered_mode_segments", None)
    cmm_idx = cmm_seg.selectedSegment() if cmm_seg is not None else -1
    cur_cmm = getattr(ui, "card_metered_mode", "stacked")
    card_metered_mode = CARD_METERED_MODES[cmm_idx] if 0 <= cmm_idx < len(CARD_METERED_MODES) else cur_cmm
    saved_theme = getattr(ui, "_saved_theme_mode", ui.theme_mode)
    if (
        quota_style != ui.quota_style
        or theme_mode != saved_theme
        or card_plan_mode != cur_cpm
        or card_metered_mode != cur_cmm
    ):
        appearance = replace(
            ui.storage.load_appearance(),
            theme=theme_mode,
            quota_style=quota_style,
            card_plan_mode=card_plan_mode,
            card_metered_mode=card_metered_mode,
        )
        ui.storage.save_appearance(appearance)
        ui._saved_theme_mode = theme_mode
        if theme_mode != ui.theme_mode:
            ui.apply_appearance_theme(theme_mode)
        if quota_style != ui.quota_style:
            ui.card_ctrl._set_quota_style(quota_style)
        if card_plan_mode != cur_cpm:
            ui.set_card_plan_mode(card_plan_mode, persist=False)
        if card_metered_mode != cur_cmm and hasattr(ui, "set_card_metered_mode"):
            ui.set_card_metered_mode(card_metered_mode, persist=False)
