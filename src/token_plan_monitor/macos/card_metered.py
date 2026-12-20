"""Metered mode subviews, layout, and rendering helpers for macOS desktop card."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F
from objc import python_method, super

from ..agent.presentation import visible_hud_sessions
from ..core.appearance import CARD_METERED_MODES
from ..core.appearance import stacked_card_min_height as _core_stacked_card_min_height
from ..core.brand_icons import metered_account_brand_icon
from ..core.models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, WINDOW_ORDER, QueryError
from ..metered.presentation import (
    METERED_CARD_MAX_VISIBLE,
    has_multiple_metered_accounts,
    metered_card_view_model,
    metered_hover_line,
)
from . import motion as M
from . import theme as T
from .brand_icons import BrandIconView
from .widgets import SECONDARY, TEXT, StatusPill, alert, rect, text_label

MAX_STACKED_METERED = METERED_CARD_MAX_VISIBLE
METERED_STACKED_ROW_HEIGHT = 32.0
METERED_STACKED_ROW_GAP = 5.0
METERED_SUMMARY_BAR_HEIGHT = 22.0


def is_stacked_metered_card_active(shell) -> bool:
    metered = getattr(shell, "metered_state", None)
    return bool(
        getattr(shell, "view_mode", "plan") == "metered"
        and getattr(shell, "card_metered_mode", "stacked") == "stacked"
        and has_multiple_metered_accounts(metered)
    )


def stacked_metered_card_min_height(item_count: int) -> int:
    """Return minimum desktop card height for stacked multi-account metered rows."""
    return _core_stacked_card_min_height(
        item_count,
        max_visible=MAX_STACKED_METERED,
        row_height=int(METERED_STACKED_ROW_HEIGHT),
        row_gap=int(METERED_STACKED_ROW_GAP),
        header_height=62,
        footer_height=40,
        extra_caption_height=18,
        min_height=CARD_MIN_HEIGHT,
    )


def apply_card_metered_mode(shell, mode: str, *, persist: bool = True, alert_fn=None) -> None:
    if mode not in CARD_METERED_MODES or mode == getattr(shell, "card_metered_mode", "stacked"):
        return
    if persist:
        try:
            appearance = replace(shell.storage.load_appearance(), card_metered_mode=mode)
            shell.storage.save_appearance(appearance)
        except QueryError as exc:
            (alert_fn or alert)(exc.message)
            return
    shell.card_metered_mode = mode
    if shell.card is not None:
        shell.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, shell.card_min_height))
        if shell.card.isVisible():
            shell.render_card()
        else:
            shell.position_card()


class StackedMeteredRowView(T.SurfaceView):
    """Clickable compact row representing one enabled metered account in stacked card mode."""

    is_interactive_control = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "slot"
        self.corner = T.RADIUS_BENTO
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._account_id = ""
        self._on_open_details = None
        self._tracking_area = None
        self._pressed = False
        self._dragging = False
        self._press_point = None
        self._press_event = None
        self._dot = T.surface(self, 8, 13, 6, 6, fill="ok-dot", corner="pill", behind=False)
        self._dot.setAccessibilityElement_(False)
        self._brand_icon = BrandIconView.alloc().initWithFrame_(rect(18, 9.5, 13, 13))
        self._brand_icon.setHidden_(True)
        self.addSubview_(self._brand_icon)
        self._has_brand_icon = False
        self._title = text_label(self, "", 19, 7, 110, role="caption", bold=True, color=TEXT)
        self._title.setMaximumNumberOfLines_(1)
        self._title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._secondary = text_label(self, "", 130, 8, 58, size=10.0, color=SECONDARY, numeric=True)
        self._secondary.setAlignment_(A.NSTextAlignmentRight)
        self._secondary.setMaximumNumberOfLines_(1)
        self._secondary.setHidden_(True)
        self._primary = text_label(self, "", 190, 7, 94, size=11.0, bold=True, color=TEXT, numeric=True)
        self._primary.setAlignment_(A.NSTextAlignmentRight)
        self._primary.setMaximumNumberOfLines_(1)
        self._primary.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._bar_track = T.surface(self, 190, 24, 94, 3, fill="well-inset", corner=1.5, behind=False)
        self._bar_fill = T.surface(self._bar_track, 0, 0, 0, 3, fill="metered-cost_official", corner=1.5, behind=False)
        self._bar_track._fill = self._bar_fill
        self._bar_track.setHidden_(True)
        self._budget_ratio = None
        return self

    def acceptsFirstResponder(self):
        return bool(self._account_id)

    def acceptsFirstMouse_(self, event):
        return True

    def hitTest_(self, point):
        if self.isHidden() or not F.NSPointInRect(point, self.frame()):
            return None
        return self

    def updateTrackingAreas(self):
        if getattr(self, "_tracking_area", None) is not None:
            self.removeTrackingArea_(self._tracking_area)
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect,
            self,
            None,
        )
        self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if not M.prefers_reduced_motion():
            self.layer().setOpacity_(0.9)

    def mouseExited_(self, event):
        self.layer().setOpacity_(1.0)

    def mouseDown_(self, event):
        mods = event.modifierFlags() if hasattr(event, "modifierFlags") else 0
        if mods & A.NSEventModifierFlagControl:
            self._pressed = False
            self._dragging = False
            self._press_point = None
            self._press_event = None
            super().mouseDown_(event)
            return
        self._pressed = True
        self._dragging = False
        self._press_event = event
        self._press_point = self.convertPoint_fromView_(event.locationInWindow(), None)

    def mouseDragged_(self, event):
        if not getattr(self, "_pressed", False):
            return
        parent = self.superview()
        if not getattr(self, "_dragging", False):
            point = self.convertPoint_fromView_(event.locationInWindow(), None)
            press_pt = getattr(self, "_press_point", None)
            if press_pt is not None:
                dx = point.x - press_pt.x
                dy = point.y - press_pt.y
                if dx * dx + dy * dy < 25.0:
                    return
            self._dragging = True
            if parent is not None:
                parent.mouseDown_(getattr(self, "_press_event", None) or event)
                parent.mouseDragged_(event)
            return
        if parent is not None:
            parent.mouseDragged_(event)

    def mouseUp_(self, event):
        pressed = getattr(self, "_pressed", False)
        dragging = getattr(self, "_dragging", False)
        press_pt = getattr(self, "_press_point", None)
        self._pressed = False
        self._dragging = False
        self._press_point = None
        self._press_event = None
        if not pressed:
            return
        if dragging:
            parent = self.superview()
            if parent is not None:
                parent.mouseUp_(event)
            return
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        if press_pt is not None:
            dx = point.x - press_pt.x
            dy = point.y - press_pt.y
            if dx * dx + dy * dy >= 25.0:
                return
        if F.NSPointInRect(point, self.bounds()) and self._account_id and callable(self._on_open_details):
            self._on_open_details()

    def keyDown_(self, event):
        if event.characters() in (" ", "\r", "\x03") and self._account_id and callable(self._on_open_details):
            self._on_open_details()
            return
        super().keyDown_(event)

    @python_method
    def configure_account(self, row, *, on_open_details=None) -> None:
        self._account_id = row.account_id
        self._on_open_details = on_open_details
        dot_role = f"{row.dot_tone}-dot" if row.dot_tone in ("ok", "warning", "error", "info") else "neutral-dot"
        self._dot.fill = dot_role
        self._dot.setNeedsDisplay_(True)
        acct_icon = metered_account_brand_icon(getattr(row, "provider", ""), getattr(row, "account_id", ""))
        acct_fb = "network" if (acct_icon is None and getattr(row, "provider", "") == "openai_compatible") else None
        self._has_brand_icon = self._brand_icon.set_brand(
            acct_icon,
            size=13.0,
            fallback_symbol=acct_fb,
            fallback_tint=SECONDARY,
        )
        self.fill = f"{row.primary_tone}-tint" if row.primary_tone in ("warning", "error") else "slot"
        self.setNeedsDisplay_(True)
        self._title.setStringValue_(row.label)
        self._title.setToolTip_(row.label)
        self._primary.setStringValue_(row.primary_value)
        fg = TEXT if row.primary_tone == "neutral" else T.tone(row.primary_tone)
        self._primary.setTextColor_(fg)
        if row.secondary_text:
            self._secondary.setStringValue_(row.secondary_text)
            self._secondary.setHidden_(False)
        else:
            self._secondary.setStringValue_("")
            self._secondary.setHidden_(True)
        self._budget_ratio = row.budget_ratio
        self._bar_track.setHidden_(row.budget_ratio is None)
        if row.budget_ratio is not None:
            self._bar_fill.fill = "warning-dot" if row.budget_ratio >= 0.8 else "metered-cost_official"
            self._bar_fill.setNeedsDisplay_(True)
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityButtonRole)
        self.setAccessibilityLabel_(f"{row.label}，{row.primary_value}")
        self.layout_row()

    @python_method
    def layout_row(self) -> None:
        w = max(120.0, self.bounds().size.width)
        h = max(24.0, self.bounds().size.height)
        self._dot.setFrame_(rect(8.0, (h - 6.0) / 2.0, 6.0, 6.0))
        if getattr(self, "_has_brand_icon", False):
            self._brand_icon.setFrame_(rect(18.0, (h - 13.0) / 2.0, 13.0, 13.0))
        # Keep uniform title x-offset across rows whether icon is brand PNG or SF Symbol fallback.
        title_x = 35.0
        val_w = min(98.0, max(62.0, w * 0.34))
        val_x = w - 8.0 - val_w
        if self._budget_ratio is not None:
            self._primary.setFrame_(rect(val_x, 4.0, val_w, 16.0))
            self._bar_track.setFrame_(rect(val_x, 22.0, val_w, 3.0))
            self._bar_fill.setFrame_(rect(0.0, 0.0, max(0.0, val_w * min(1.0, max(0.0, self._budget_ratio))), 3.0))
        else:
            self._primary.setFrame_(rect(val_x, (h - 16.0) / 2.0, val_w, 16.0))
        has_sec = bool(self._secondary.stringValue())
        sec_w = 56.0 if (has_sec and w >= 260.0) else 0.0
        if sec_w > 0:
            sec_x = val_x - 6.0 - sec_w
            self._secondary.setFrame_(rect(sec_x, (h - 14.0) / 2.0, sec_w, 14.0))
            self._secondary.setHidden_(False)
            title_max_x = sec_x - 6.0
        else:
            self._secondary.setHidden_(True)
            title_max_x = val_x - 6.0
        self._title.setFrame_(rect(title_x, (h - 16.0) / 2.0, max(40.0, title_max_x - title_x), 16.0))


def ensure_metered_card_subviews(shell):
        shell._card_metered_prev_values = {}
        shell.card_metered_slots = []
        shell.card_metered_titles = []
        shell.card_metered_values = []
        shell.card_metered_subs = []
        shell.card_metered_bars = []
        for idx in range(3):
            slot = T.surface(
                shell.card_view, 14 + idx * 100, 34, 94, 60,
                fill="slot", corner=T.RADIUS_BENTO, behind=False,
            )
            slot.setHidden_(True)
            shell.card_metered_slots.append(slot)
            t_lbl = text_label(shell.card_view, "", 22, 38, 80, role="caption", color=SECONDARY)
            v_lbl = text_label(shell.card_view, "—", 22, 51, 80, role="metric", bold=True, numeric=True)
            s_lbl = text_label(shell.card_view, "", 22, 82, 80, role="caption", color=SECONDARY)
            for lbl_v in (t_lbl, v_lbl, s_lbl):
                lbl_v.setMaximumNumberOfLines_(1)
                lbl_v.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                lbl_v.setHidden_(True)
            bar_track = T.surface(shell.card_view, 22, 75, 80, 5, fill="well-inset", corner=2.5, behind=False)
            bar_fill = T.surface(bar_track, 0, 0, 0, 5, fill="metered-cost_official", corner=2.5, behind=False)
            bar_track._fill = bar_fill
            bar_track.setHidden_(True)
            shell.card_metered_titles.append(t_lbl)
            shell.card_metered_values.append(v_lbl)
            shell.card_metered_subs.append(s_lbl)
            shell.card_metered_bars.append(bar_track)
        sum_bar = T.surface(shell.card_view, 14, 32, 292, METERED_SUMMARY_BAR_HEIGHT, fill="well-inset", corner=8.0, behind=False)
        sum_left = text_label(sum_bar, "", 8, 3, 180, size=10.5, color=TEXT, numeric=True)
        sum_right = text_label(sum_bar, "", 194, 3, 90, size=10.0, color=SECONDARY, numeric=True)
        sum_right.setAlignment_(A.NSTextAlignmentRight)
        for lbl_v in (sum_left, sum_right):
            lbl_v.setMaximumNumberOfLines_(1)
            lbl_v.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        sum_bar.setHidden_(True)
        shell.card_metered_summary_bar = sum_bar
        shell.card_metered_summary_left = sum_left
        shell.card_metered_summary_right = sum_right
        shell.card_metered_stacked_rows = []
        for idx in range(MAX_STACKED_METERED):
            row = StackedMeteredRowView.alloc().initWithFrame_(
                rect(14, 60 + idx * (METERED_STACKED_ROW_HEIGHT + METERED_STACKED_ROW_GAP), 292, METERED_STACKED_ROW_HEIGHT)
            )
            row.setHidden_(True)
            shell.card_view.addSubview_(row)
            shell.card_metered_stacked_rows.append(row)
        overflow = text_label(shell.card_view, "", 14, 198, 292, role="caption", color=SECONDARY, numeric=True)
        overflow.setAlignment_(A.NSTextAlignmentCenter)
        overflow.setMaximumNumberOfLines_(1)
        overflow.setHidden_(True)
        shell.card_metered_overflow = overflow
        live_pill = StatusPill.alloc().initWithFrame_(rect(220, 108, 72, 18))
        live_pill.setHidden_(True)
        shell.card_view.addSubview_(live_pill)
        shell.card_metered_live_rate_pill = live_pill
        count_pill = StatusPill.alloc().initWithFrame_(rect(120, 10, 44, 18))
        count_pill.setHidden_(True)
        shell.card_view.addSubview_(count_pill)
        shell.card_metered_count_pill = count_pill


def _hide_metered_stacked_subviews(shell):
        if hasattr(shell, "card_metered_summary_bar"):
            shell.card_metered_summary_bar.setHidden_(True)
        for row in getattr(shell, "card_metered_stacked_rows", ()):
            row.setHidden_(True)
        if hasattr(shell, "card_metered_overflow"):
            shell.card_metered_overflow.setHidden_(True)
        if hasattr(shell, "card_metered_count_pill"):
            shell.card_metered_count_pill.setHidden_(True)


def sync_card_mode(shell, had_values):
        has_metered = bool(getattr(shell, "metered_state", None) and shell.metered_state.accounts)
        if hasattr(shell, "card_mode_pill"):
            shell.card_mode_pill.setHidden_(not has_metered)
            if has_metered:
                shell.card_mode_pill.set_selected(
                    1 if getattr(shell, "view_mode", "plan") == "metered" else 0,
                    animate=False,
                )
        if getattr(shell, "view_mode", "plan") == "metered":
            shell._render_metered_card(had_values)
            return True
        for idx in range(len(getattr(shell, "card_metered_slots", ()))):
            shell.card_metered_slots[idx].setHidden_(True)
            shell.card_metered_titles[idx].setHidden_(True)
            shell.card_metered_values[idx].setHidden_(True)
            shell.card_metered_subs[idx].setHidden_(True)
            shell.card_metered_bars[idx].setHidden_(True)
        if hasattr(shell, "card_metered_live_rate_pill"):
            shell.card_metered_live_rate_pill.setHidden_(True)
        _hide_metered_stacked_subviews(shell)
        return False


def _layout_metered_footer_and_header_pills(shell, size, margin: float, updated_height: float) -> None:
        count_pill = getattr(shell, "card_metered_count_pill", None)
        if count_pill is not None and not count_pill.isHidden():
            title_frame = shell.card_title.frame()
            cw = float(count_pill.frame().size.width)
            avail = float(title_frame.size.width)
            if avail >= cw + 48.0:
                intrinsic_w = float(shell.card_title.intrinsicContentSize().width)
                tw = min(max(36.0, intrinsic_w + 2.0), avail - cw - 6.0)
                shell.card_title.setFrame_(rect(title_frame.origin.x, title_frame.origin.y, tw, title_frame.size.height))
                count_pill.setFrame_(rect(title_frame.origin.x + tw + 6.0, 10.0, cw, 18.0))
            else:
                count_pill.setHidden_(True)
        rate_pill = getattr(shell, "card_metered_live_rate_pill", None)
        if rate_pill is not None and not rate_pill.isHidden():
            rw = float(rate_pill.frame().size.width)
            rx = max(margin + 60.0, size.width - margin - rw)
            rate_pill.setFrame_(rect(rx, size.height - 30.0, rw, 18.0))
            upd_w = max(1.0, rx - margin - 6.0)
        else:
            upd_w = max(1.0, size.width - 2 * margin)
        shell.card_updated.setFrame_(rect(margin, size.height - 29, upd_w, updated_height))


def layout_metered_card(shell, size):
        margin, gutter = 14, 8
        title_height, _, caption_height, updated_height = shell.card_default_heights
        show_text, show_updated = shell._layout_card_header(
            size.width, margin, title_gap=8, title_height=title_height,
        )
        show_agents = bool(getattr(shell, "_card_show_agents", False))
        has_footer = show_text or show_updated
        if is_stacked_metered_card_active(shell):
            row_w = max(1.0, size.width - 2 * margin)
            shell.card_metered_summary_bar.setFrame_(rect(margin, 32.0, row_w, METERED_SUMMARY_BAR_HEIGHT))
            has_meta = bool(shell.card_metered_summary_right.stringValue())
            meta_w = 96.0 if has_meta else 0.0
            shell.card_metered_summary_left.setFrame_(rect(8.0, 3.0, max(40.0, row_w - 16.0 - meta_w), 16.0))
            shell.card_metered_summary_right.setFrame_(rect(max(48.0, row_w - 8.0 - meta_w), 4.0, meta_w, 14.0))
            y = 32.0 + METERED_SUMMARY_BAR_HEIGHT + 6.0
            for row in getattr(shell, "card_metered_stacked_rows", ()):
                if row.isHidden():
                    continue
                row.setFrame_(rect(margin, y, row_w, METERED_STACKED_ROW_HEIGHT))
                row.layout_row()
                y += METERED_STACKED_ROW_HEIGHT + METERED_STACKED_ROW_GAP
            overflow = getattr(shell, "card_metered_overflow", None)
            if overflow is not None and not overflow.isHidden():
                overflow.setFrame_(rect(margin, y, row_w, 16.0))
            if show_agents and hasattr(shell, "card_agent_strip"):
                strip_y = size.height - (64 if has_footer else 34)
                shell._layout_card_agent_strip(size, margin, strip_y)
            _layout_metered_footer_and_header_pills(shell, size, margin, updated_height)
            return
        count = 3
        column_width = max(1, (size.width - margin * 2 - gutter * (count - 1)) / count)
        slot_top = 32
        agent_reserve = 26 if show_agents else 0
        bottom_pad = (38 if has_footer else 14) + agent_reserve
        slot_height = max(54, size.height - slot_top - bottom_pad)
        shell.card_empty_slot.setFrame_(rect(margin, slot_top, max(1.0, size.width - 2 * margin), slot_height))
        shell.card_empty.setFrame_(rect(margin + 8, slot_top + max(0.0, (slot_height - 20.0) / 2.0), max(1.0, size.width - 2 * (margin + 8)), 20.0))
        inner_top = slot_top + max(2, (slot_height - 58) / 2)
        for idx in range(3):
            x = margin + idx * (column_width + gutter)
            shell.card_metered_slots[idx].setFrame_(rect(x, slot_top, column_width, slot_height))
            inner_x = x + 8
            inner_w = max(1, column_width - 16)
            shell.card_metered_titles[idx].setFrame_(rect(inner_x, inner_top, inner_w, caption_height))
            shell.card_metered_values[idx].setFrame_(rect(inner_x, inner_top + 12, inner_w, shell.card_metric_height))
            bar = shell.card_metered_bars[idx]
            bar.setFrame_(rect(inner_x, inner_top + 36, inner_w, 5))
            ratio = getattr(bar, "_ratio", None)
            if ratio is not None:
                bar._fill.setFrame_(rect(0, 0, max(0.0, inner_w * min(1.0, max(0.0, ratio))), 5))
            shell.card_metered_subs[idx].setFrame_(rect(inner_x, inner_top + 43, inner_w, caption_height))
        if show_agents and hasattr(shell, "card_agent_strip"):
            strip_y = size.height - (64 if has_footer else 34)
            shell._layout_card_agent_strip(size, margin, strip_y)
        _layout_metered_footer_and_header_pills(shell, size, margin, updated_height)


def render_metered_card(shell, had_values):
        for kind in WINDOW_ORDER:
            shell.card_slots[kind].setHidden_(True)
            shell.card_rings[kind].setHidden_(True)
            shell.card_bars[kind].setHidden_(True)
            shell.card_titles[kind].setHidden_(True)
            shell.card_values[kind].setHidden_(True)
            shell.card_risks[kind].setHidden_(True)
        shell.card_empty.setHidden_(True)
        shell.card_empty_slot.setHidden_(True)

        vm = metered_card_view_model(shell.metered_state)
        title_icon = getattr(shell, "card_title_icon", None)
        if title_icon is not None:
            single_row = vm.account_rows[0] if (not is_stacked_metered_card_active(shell) and len(vm.account_rows) == 1) else None
            single_icon = metered_account_brand_icon(single_row.provider, single_row.account_id) if single_row is not None else None
            single_fb = (
                "network"
                if (single_row is not None and single_icon is None and single_row.provider == "openai_compatible")
                else None
            )
            shell._has_card_title_icon = bool(
                title_icon.set_brand(single_icon, size=14.0, fallback_symbol=single_fb, fallback_tint=SECONDARY)
            )
        shell.card_title.setFont_(shell.card_default_fonts[0])
        shell.card_title.setStringValue_(vm.title)
        shell.card_status_pill.set_status(vm.status_badge, vm.status_tone)
        shell._card_status_text = vm.status_badge
        shell._card_status_tone_role = vm.status_tone
        show_pill = vm.status_badge != "按量正常"
        shell._card_show_pill = show_pill
        shell.card_status_pill.setHidden_(not show_pill)

        animate_tick = had_values and shell.card.isVisible() and not M.prefers_reduced_motion()
        if not shell.metered_state.accounts:
            _hide_metered_stacked_subviews(shell)
            for idx in range(len(getattr(shell, "card_metered_slots", ()))):
                shell.card_metered_slots[idx].setHidden_(True)
                shell.card_metered_titles[idx].setHidden_(True)
                shell.card_metered_values[idx].setHidden_(True)
                shell.card_metered_subs[idx].setHidden_(True)
                shell.card_metered_bars[idx].setHidden_(True)
            shell.card_empty_slot.setHidden_(False)
            shell.card_empty.setStringValue_("在「按量」设置页添加 API 账号")
            shell.card_empty.setHidden_(False)
        elif is_stacked_metered_card_active(shell):
            for idx in range(len(getattr(shell, "card_metered_slots", ()))):
                shell.card_metered_slots[idx].setHidden_(True)
                shell.card_metered_titles[idx].setHidden_(True)
                shell.card_metered_values[idx].setHidden_(True)
                shell.card_metered_subs[idx].setHidden_(True)
                shell.card_metered_bars[idx].setHidden_(True)
            shell.card_metered_summary_bar.setHidden_(False)
            shell.card_metered_summary_left.setStringValue_(vm.summary_strip)
            shell.card_metered_summary_right.setStringValue_(vm.summary_meta)
            shell.card_metered_summary_right.setTextColor_(
                T.tone(vm.summary_meta_tone) if vm.summary_meta_tone == "warning" else SECONDARY
            )
            shell.card_metered_summary_right.setHidden_(not vm.summary_meta)
            if hasattr(shell, "card_metered_count_pill"):
                cpw = shell.card_metered_count_pill.set_status(f"{len(vm.account_rows)} 个", "info")
                shell.card_metered_count_pill.setFrameSize_(F.NSMakeSize(cpw, 18.0))
                shell.card_metered_count_pill.setHidden_(False)
            visible_rows = vm.account_rows[:MAX_STACKED_METERED]
            for idx, row_view in enumerate(shell.card_metered_stacked_rows):
                if idx >= len(visible_rows):
                    row_view.setHidden_(True)
                    continue
                row_view.setHidden_(False)
                acct_id = visible_rows[idx].account_id

                def _open_acct(aid=acct_id):
                    try:
                        shell.open_metered_details(account_id=aid)
                    except TypeError:
                        shell.open_metered_details()

                row_view.configure_account(visible_rows[idx], on_open_details=_open_acct)
            extra_count = max(0, len(vm.account_rows) - MAX_STACKED_METERED)
            shell.card_metered_overflow.setHidden_(extra_count == 0)
            if extra_count > 0:
                shell.card_metered_overflow.setStringValue_(f"另有 {extra_count} 个按量账号")
        else:
            _hide_metered_stacked_subviews(shell)
            for idx, col in enumerate(vm.columns):
                slot = shell.card_metered_slots[idx]
                t_lbl = shell.card_metered_titles[idx]
                v_lbl = shell.card_metered_values[idx]
                s_lbl = shell.card_metered_subs[idx]
                bar = shell.card_metered_bars[idx]
                for v in (slot, t_lbl, v_lbl, s_lbl):
                    v.setHidden_(False)
                slot.fill = f"{col.tone}-tint" if col.tone in ("warning", "error") else ("slot-active" if idx == 0 else "slot")
                slot.setNeedsDisplay_(True)
                t_lbl.setStringValue_(col.title)
                prev_val = shell._card_metered_prev_values.get(idx)
                val_font = shell.card_metric_font if len(col.value) <= 6 else T.metric_sized(16, "semibold")
                v_lbl.setFont_(val_font)
                v_lbl.setStringValue_(col.value)
                v_lbl.setTextColor_(TEXT if col.tone == "neutral" else T.tone(col.tone))
                if animate_tick and prev_val is not None and prev_val != col.value:
                    M.animate_number_tick(M.ensure_layer(v_lbl), direction=1)
                shell._card_metered_prev_values[idx] = col.value

                s_lbl.setStringValue_(col.subtitle)
                s_lbl.setTextColor_(SECONDARY if col.tone == "neutral" else T.tone(col.tone))
                bar._ratio = col.progress_ratio
                bar.setHidden_(col.progress_ratio is None)
                if col.progress_ratio is not None:
                    bar._fill.fill = "warning-dot" if col.progress_ratio >= 0.8 else "metered-cost_official"
                    bar._fill.setNeedsDisplay_(True)

        rate_pill = getattr(shell, "card_metered_live_rate_pill", None)
        if rate_pill is not None:
            if vm.live_rate_pill:
                rw = rate_pill.set_status(vm.live_rate_pill, "ok")
                rate_pill.setFrameSize_(F.NSMakeSize(rw, 18.0))
                rate_pill.setHidden_(False)
            else:
                rate_pill.setHidden_(True)
        shell._card_show_text = False
        shell._card_show_updated = bool(vm.updated_text or vm.live_rate_pill)
        shell.card_updated.setFont_(shell.card_default_fonts[2])
        shell.card_updated.setStringValue_(vm.updated_text)
        shell.card_updated.setHidden_(not vm.updated_text)
        is_refreshing = bool(getattr(shell.metered_state, "is_refreshing", False))
        shell.card_refresh_button.setTitle_("")
        shell.card_refresh_button.setImage_(shell.card_refresh_image)
        shell.card_refresh_button.setImagePosition_(A.NSImageOnly)
        shell.card_refresh_button.setIdentifier_("metered-refresh")
        shell.card_refresh_button.setEnabled_(not is_refreshing)
        shell.card_refresh_button.setAccessibilityLabel_("立即刷新")
        shell.card_refresh_button.setToolTip_("立即刷新按量数据")
        tip = metered_hover_line(shell.metered_state) or f"{vm.title} · {vm.status_badge}"
        shell.card_view.setToolTip_(f"{tip}\n拖动移动，边缘或角落调整大小")

        agent_prefs = getattr(shell, "agent_preferences", None)
        agent_snap = getattr(shell, "agent_snapshot", None)
        show_agents = bool(
            agent_prefs is not None
            and agent_prefs.enabled
            and agent_prefs.show_on_card
            and visible_hud_sessions(agent_snap, include_idle=False)
        )
        shell._card_show_agents = show_agents
        extra_h = 26 if show_agents else 0
        shell.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, shell.card_min_height + extra_h))
        shell.position_card(animate=False)
        shell.layout_card()
        if hasattr(shell, "card_agent_strip"):
            shell.card_agent_strip.update(
                agent_snap if show_agents else None,
                visible=shell.card.isVisible(),
                include_idle=False,
                animate=False,
                on_click=shell.show_details,
            )
        shell.card_refresh_button.set_refreshing(is_refreshing, visible=shell.card.isVisible())
        shell.card_refresh_button.setNeedsDisplay_(True)
        shell.update_refresh_visibility(animate=False)
        shell.card_status_pill.set_pulsing(show_pill and vm.status_tone == "info" and shell.card.isVisible())
        shell.apply_materials()
