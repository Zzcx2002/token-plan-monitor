"""Multi-plan compact switcher and stacked-row card mode for macOS desktop card."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F
from objc import python_method, super

from ..agent.presentation import agent_hover_line, visible_hud_sessions
from ..core.appearance import CARD_PLAN_MODES
from ..core.appearance import stacked_card_min_height as _core_stacked_card_min_height
from ..core.brand_icons import provider_brand_icon
from ..core.models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, WINDOW_ORDER, QueryError
from ..core.plan_presentation import (
    disambiguate_titles,
    latest_plan_updated_text,
    multi_plan_hover_summary,
    plan_aggregate_status_meta,
    plan_display_title,
    plan_short_label,
    resolved_plan_status,
)
from ..core.plan_profiles import active_plan_index
from ..core.presentation import hover_summary, quota_display, window_label
from ..metered.presentation import enabled_metered_accounts
from . import motion as M
from . import theme as T
from .brand_icons import BrandIconView
from .card_metered import is_stacked_metered_card_active, stacked_metered_card_min_height
from .quota_bar import QuotaBar
from .widgets import (
    SECONDARY,
    TEXT,
    FocusButton,
    alert,
    button,
    rect,
    text_label,
)

MAX_STACKED_PLANS = 4
STACKED_ROW_HEIGHT = 32.0
STACKED_ROW_GAP = 5.0


def stacked_card_min_height(item_count: int) -> int:
    """Return minimum desktop card height for stacked multi-plan rows."""
    return _core_stacked_card_min_height(
        item_count,
        max_visible=MAX_STACKED_PLANS,
        row_height=int(STACKED_ROW_HEIGHT),
        row_gap=int(STACKED_ROW_GAP),
        header_height=38,
        footer_height=28,
        extra_caption_height=18,
        min_height=CARD_MIN_HEIGHT,
    )


def card_tooltip_text(shell, display) -> str:
    multi = getattr(shell, "multi_state", None)
    agent_prefs = getattr(shell, "agent_preferences", None)
    agent_snap = (
        getattr(shell, "agent_snapshot", None)
        if (agent_prefs is not None and getattr(agent_prefs, "enabled", False))
        else None
    )
    agent_line = agent_hover_line(agent_snap)
    if multi is not None and multi.has_multiple:
        return (
            multi_plan_hover_summary(multi, agent_line=agent_line)
            + "\n拖动移动，滚轮切换套餐，边缘或角落调整大小"
        )
    return (
        hover_summary(shell.state, display, agent_line=agent_line)
        + "\n拖动移动，边缘或角落调整大小"
    )


class PlanPagerView(T.SurfaceView):
    """Compact interactive ‹ 1/N › switcher embedded in the single-plan card header."""

    is_interactive_control = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "well-inset"
        self.corner = "pill"
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._prev_btn = None
        self._next_btn = None
        self._label = None
        return self

    @python_method
    def configure(self, actions) -> None:
        self._prev_btn = button(
            self, "‹", 0, 0, 18, actions, "plan-prev",
            view_type=FocusButton, bezel="recessed", height=20,
        )
        self._prev_btn.setAction_("prevPlan:")
        self._prev_btn.setBordered_(False)
        self._prev_btn.setFont_(T.sized_font(12, "semibold"))
        self._prev_btn.setAccessibilityLabel_("上一个套餐")
        self._prev_btn.setToolTip_("上一个套餐")
        self._prev_btn.is_interactive_control = True

        self._label = A.NSTextField.labelWithString_("1/1")
        self._label.setFont_(T.metric_sized(10.5, "semibold"))
        self._label.setTextColor_(SECONDARY)
        self._label.setAlignment_(A.NSTextAlignmentCenter)
        self._label.setMaximumNumberOfLines_(1)
        self._label.setFrame_(rect(18, 2, 30, 16))
        self.addSubview_(self._label)

        self._next_btn = button(
            self, "›", 48, 0, 18, actions, "plan-next",
            view_type=FocusButton, bezel="recessed", height=20,
        )
        self._next_btn.setAction_("nextPlan:")
        self._next_btn.setBordered_(False)
        self._next_btn.setFont_(T.sized_font(12, "semibold"))
        self._next_btn.setAccessibilityLabel_("下一个套餐")
        self._next_btn.setToolTip_("下一个套餐")
        self._next_btn.is_interactive_control = True

    @python_method
    def set_position(self, index: int, total: int) -> None:
        if self._label is not None:
            self._label.setStringValue_(f"{index + 1}/{total}")


class StackedPlanRowView(T.SurfaceView):
    """Clickable compact row representing one monitored plan in stacked card mode."""

    is_interactive_control = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "slot"
        self.corner = T.RADIUS_BENTO
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._target_id = ""
        self._is_active = False
        self._on_select = None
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
        self._title = text_label(self, "", 19, 7, 100, role="caption", bold=True, color=TEXT)
        self._title.setMaximumNumberOfLines_(1)
        self._title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._status = text_label(self, "", 125, 7, 120, role="caption", color=SECONDARY, numeric=True)
        self._status.setAlignment_(A.NSTextAlignmentRight)
        self._status.setMaximumNumberOfLines_(1)
        self._status.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._status.setHidden_(True)
        self._win_bars = []
        self._win_vals = []
        for _ in range(3):
            val = text_label(self, "", 0, 4, 48, size=10.5, bold=True, color=TEXT, numeric=True)
            val.setAlignment_(A.NSTextAlignmentRight)
            val.setMaximumNumberOfLines_(1)
            val.setHidden_(True)
            bar = QuotaBar.alloc().initWithFrame_(rect(0, 20, 48, 4))
            bar.setAccessibilityElement_(False)
            bar.setHidden_(True)
            self.addSubview_(bar)
            self._win_vals.append(val)
            self._win_bars.append(bar)
        self._visible_windows = 0
        return self

    def acceptsFirstResponder(self):
        return bool(self._target_id)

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
        if F.NSPointInRect(point, self.bounds()) and self._target_id:
            if getattr(self, "_is_active", False) and callable(getattr(self, "_on_open_details", None)):
                self._on_open_details()
            elif callable(self._on_select):
                self._on_select(self._target_id)

    def keyDown_(self, event):
        if event.characters() in (" ", "\r", "\x03") and self._target_id:
            if getattr(self, "_is_active", False) and callable(getattr(self, "_on_open_details", None)):
                self._on_open_details()
            elif callable(self._on_select):
                self._on_select(self._target_id)
            return
        super().keyDown_(event)

    @python_method
    def configure_plan(
        self,
        state,
        display,
        *,
        is_active: bool,
        on_select,
        on_open_details=None,
        animate: bool = False,
        title_override: str | None = None,
    ) -> None:
        self._target_id = state.target_id
        self._is_active = bool(is_active)
        self._on_select = on_select
        self._on_open_details = on_open_details
        status_text, tone = resolved_plan_status(state, display)
        is_cached = bool(getattr(state, "snapshot_from_cache", False) or getattr(state, "status", None) == "stale")
        dot_role = f"{tone}-dot" if tone in ("ok", "warning", "error", "info") else "neutral-dot"
        self._dot.fill = dot_role
        self._dot.setNeedsDisplay_(True)
        self._has_brand_icon = self._brand_icon.set_brand(provider_brand_icon(state.provider), size=13.0)
        self.fill = "slot-active" if is_active else "slot"
        self.border_role = "accent" if is_active else None
        self.border_width = 1.0 if is_active else 0.0
        self.setNeedsDisplay_(True)
        short_title = title_override if title_override is not None else plan_short_label(state)
        if is_cached:
            short_title = f"{short_title} · 缓存"
        self._title.setStringValue_(short_title)
        tip_title = f"{plan_display_title(state)} · 缓存" if is_cached else plan_display_title(state)
        self._title.setToolTip_(tip_title)
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(A.NSAccessibilityButtonRole)
        self.setAccessibilityLabel_(f"{tip_title}，{status_text}")

        readings = display.readings[:3]
        self._visible_windows = len(readings)
        threshold = float(state.alert_threshold_percent)
        if not readings:
            shown_status = f"{status_text} · 缓存" if (is_cached and "缓存" not in status_text) else status_text
            self._status.setStringValue_(shown_status)
            self._status.setTextColor_(
                T.tone(tone) if tone in ("error", "warning") else SECONDARY
            )
            self._status.setHidden_(False)
            for idx in range(3):
                self._win_vals[idx].setHidden_(True)
                self._win_bars[idx].setHidden_(True)
        else:
            self._status.setHidden_(True)
            for idx in range(3):
                val = self._win_vals[idx]
                bar = self._win_bars[idx]
                if idx >= len(readings):
                    val.setHidden_(True)
                    bar.setHidden_(True)
                    continue
                row = readings[idx]
                fg = TEXT if row.tone == "neutral" else T.tone(row.tone)
                win_lbl = window_label(row)
                short_prefix = {"five_hour": "5h", "weekly": "周", "monthly": "月"}.get(row.kind, "")
                val.setTextColor_(fg)
                val.setStringValue_(f"{short_prefix} {row.value}" if short_prefix else row.value)
                val.setLineBreakMode_(A.NSLineBreakByClipping)
                val.setToolTip_(f"{win_lbl} 剩余 {row.value}")
                val.setHidden_(False)
                bar.set_reading(
                    row, threshold_percent=threshold, animate=animate,
                    show_ticks=False, show_tip=False,
                )
                bar.setHidden_(False)
            self._reading_texts = tuple(
                (
                    {"five_hour": "5h", "weekly": "周", "monthly": "月"}.get(r.kind, ""),
                    r.value,
                )
                for r in readings
            )
        self.layout_row()

    @python_method
    def layout_row(self) -> None:
        w = max(120.0, self.bounds().size.width)
        h = max(24.0, self.bounds().size.height)
        self._dot.setFrame_(rect(8.0, (h - 6.0) / 2.0, 6.0, 6.0))
        if getattr(self, "_has_brand_icon", False):
            self._brand_icon.setFrame_(rect(18.0, (h - 13.0) / 2.0, 13.0, 13.0))
            title_x = 35.0
        else:
            title_x = 19.0
        if self._visible_windows <= 0:
            title_w = min(max(56.0, w * 0.52), max(56.0, w - title_x - 66.0))
            self._title.setFrame_(rect(title_x, (h - 16.0) / 2.0, title_w, 16.0))
            st_x = title_x + title_w + 6.0
            self._status.setFrame_(rect(st_x, (h - 16.0) / 2.0, max(1.0, w - st_x - 8.0), 16.0))
            return
        n = self._visible_windows
        cell_gap = 6.0
        min_title_w = 64.0 if w <= 300.0 else 56.0
        max_metrics_w = max(100.0, w - title_x - min_title_w - 14.0)
        cell_w = min(78.0, max(40.0, (min(w * 0.58, max_metrics_w) - (n - 1) * cell_gap) / n))
        metrics_w = n * cell_w + (n - 1) * cell_gap
        title_w = max(min_title_w, w - title_x - metrics_w - 14.0)
        self._title.setFrame_(rect(title_x, (h - 16.0) / 2.0, title_w, 16.0))
        start_x = w - 8.0 - metrics_w
        reading_texts = getattr(self, "_reading_texts", ())
        for idx in range(n):
            cx = start_x + idx * (cell_w + cell_gap)
            val = self._win_vals[idx]
            if idx < len(reading_texts):
                short_prefix, raw_val = reading_texts[idx]
                prefixed = f"{short_prefix} {raw_val}" if short_prefix else raw_val
                val.setStringValue_(prefixed)
                needed_w = val.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
                if short_prefix and needed_w > cell_w + 0.5:
                    val.setStringValue_(raw_val)
            val.setFrame_(rect(cx, 3.0, cell_w, 15.0))
            self._win_bars[idx].setFrame_(rect(cx, 21.0, cell_w, 4.0))


def ensure_plan_card_subviews(shell) -> None:
    pager = PlanPagerView.alloc().initWithFrame_(rect(120, 10, 66, 20))
    pager.configure(shell.actions)
    pager.setHidden_(True)
    shell.card_view.addSubview_(pager)
    shell.card_plan_pager = pager
    shell.card_plan_prev_btn = pager._prev_btn
    shell.card_plan_next_btn = pager._next_btn
    shell.card_plan_index_label = pager._label

    shell.card_stacked_rows = []
    for idx in range(MAX_STACKED_PLANS):
        row = StackedPlanRowView.alloc().initWithFrame_(
            rect(14, 34 + idx * (STACKED_ROW_HEIGHT + STACKED_ROW_GAP), 292, STACKED_ROW_HEIGHT)
        )
        row.setHidden_(True)
        shell.card_view.addSubview_(row)
        shell.card_stacked_rows.append(row)

    overflow = text_label(shell.card_view, "", 14, 160, 292, role="caption", color=SECONDARY, numeric=True)
    overflow.setAlignment_(A.NSTextAlignmentCenter)
    overflow.setMaximumNumberOfLines_(1)
    overflow.setHidden_(True)
    shell.card_stacked_overflow = overflow


def hide_plan_card_extras(shell) -> None:
    if hasattr(shell, "card_plan_pager"):
        shell.card_plan_pager.setHidden_(True)
    for row in getattr(shell, "card_stacked_rows", ()):
        row.setHidden_(True)
    if hasattr(shell, "card_stacked_overflow"):
        shell.card_stacked_overflow.setHidden_(True)


def is_stacked_plan_card_active(shell) -> bool:
    multi = getattr(shell, "multi_state", None)
    return bool(
        getattr(shell, "view_mode", "plan") == "plan"
        and getattr(shell, "card_plan_mode", "single") == "stacked"
        and multi is not None
        and multi.has_multiple
    )


def is_any_stacked_card_active(shell) -> bool:
    return is_stacked_plan_card_active(shell) or is_stacked_metered_card_active(shell)


def apply_card_plan_mode(shell, mode: str, *, persist: bool = True, alert_fn=None) -> None:
    if mode not in CARD_PLAN_MODES or mode == shell.card_plan_mode:
        return
    if persist:
        try:
            appearance = replace(shell.storage.load_appearance(), card_plan_mode=mode)
            shell.storage.save_appearance(appearance)
        except QueryError as exc:
            (alert_fn or alert)(exc.message)
            return
    shell.card_plan_mode = mode
    if shell.card is not None:
        shell.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, shell.card_min_height))
        shell.render_card() if shell.card.isVisible() else shell.position_card()


def resolve_card_base_height(shell, current_height: float, prev_extra: float) -> tuple[float, bool, bool]:
    """Save single-mode card height before stacked growth and restore it on stacked->single."""
    stacked_plan = is_stacked_plan_card_active(shell)
    stacked_metered = is_stacked_metered_card_active(shell)
    stacked = stacked_plan or stacked_metered
    was_stacked = bool(getattr(shell, "_card_was_stacked", False))
    base_h = current_height - prev_extra
    if stacked:
        if stacked_metered:
            cur_kind, cur_count = "metered", len(enabled_metered_accounts(getattr(shell, "metered_state", None)))
            min_h_fn = stacked_metered_card_min_height
        else:
            cur_kind, cur_count = "plan", shell.multi_state.item_count
            min_h_fn = stacked_card_min_height
        prev_kind = getattr(shell, "_card_stacked_kind", None)
        prev_count = getattr(shell, "_card_stacked_count", None)
        if not was_stacked:
            shell._single_card_height = base_h
        elif prev_kind != cur_kind or (prev_count is not None and cur_count < prev_count):
            base_h = float(min_h_fn(cur_count))
        shell._card_stacked_kind = cur_kind
        shell._card_stacked_count = cur_count
    else:
        shell._card_stacked_kind = None
        shell._card_stacked_count = None
        if was_stacked:
            saved = getattr(shell, "_single_card_height", None)
            if saved is not None:
                base_h = saved
                shell._single_card_height = None
    return base_h, stacked, was_stacked


def sync_card_plan_mode(shell, had_values: bool) -> bool:
    """Sync single-pager vs stacked-rows card presentation; return True if stacked handled render."""
    multi = getattr(shell, "multi_state", None)
    has_multiple = bool(multi is not None and multi.has_multiple)
    if is_stacked_plan_card_active(shell):
        if hasattr(shell, "card_plan_pager"):
            shell.card_plan_pager.setHidden_(True)
        render_stacked_card(shell, had_values)
        return True
    for row in getattr(shell, "card_stacked_rows", ()):
        row.setHidden_(True)
    if hasattr(shell, "card_stacked_overflow"):
        shell.card_stacked_overflow.setHidden_(True)
    pager = getattr(shell, "card_plan_pager", None)
    if pager is not None:
        pager.setHidden_(not has_multiple)
        if has_multiple:
            pager.set_position(active_plan_index(multi), multi.item_count)
    return False


def layout_stacked_card(shell, size) -> None:
    margin = 14.0
    title_height, _, _, updated_height = shell.card_default_heights
    show_text, show_updated = shell._layout_card_header(
        size.width, margin, title_gap=8, title_height=title_height,
    )
    show_agents = bool(getattr(shell, "_card_show_agents", False))
    has_footer = show_text or show_updated
    row_w = max(1.0, size.width - 2 * margin)
    y = 34.0
    for row in getattr(shell, "card_stacked_rows", ()):
        if row.isHidden():
            continue
        row.setFrame_(rect(margin, y, row_w, STACKED_ROW_HEIGHT))
        row.layout_row()
        y += STACKED_ROW_HEIGHT + STACKED_ROW_GAP
    overflow = getattr(shell, "card_stacked_overflow", None)
    if overflow is not None and not overflow.isHidden():
        overflow.setFrame_(rect(margin, y, row_w, 16.0))
    if show_agents and hasattr(shell, "card_agent_strip"):
        strip_y = size.height - (64 if has_footer else 34)
        shell._layout_card_agent_strip(size, margin, strip_y)
    shell.card_updated.setFrame_(rect(margin, size.height - 23, max(1.0, size.width - 2 * margin), updated_height))


def render_stacked_card(shell, had_values: bool) -> None:
    for kind in WINDOW_ORDER:
        shell.card_slots[kind].setHidden_(True)
        shell.card_rings[kind].setHidden_(True)
        shell.card_bars[kind].setHidden_(True)
        shell.card_titles[kind].setHidden_(True)
        shell.card_values[kind].setHidden_(True)
        shell.card_risks[kind].setHidden_(True)
    shell.card_empty.setHidden_(True)
    shell.card_empty_slot.setHidden_(True)

    multi = shell.multi_state
    items = multi.items
    active_state = multi.active_state
    active_id = active_state.target_id if active_state is not None else multi.active_target_id

    if getattr(shell, "card_title_icon", None) is not None:
        shell.card_title_icon.set_brand(None, size=14.0)
    shell._has_card_title_icon = False
    shell.card_title.setFont_(shell.card_default_fonts[0])
    shell.card_title.setStringValue_(f"多套餐监控（{len(items)}）")
    pill_text, pill_role = plan_aggregate_status_meta(multi)
    shell.card_status_pill.set_status(pill_text, pill_role)
    shell._card_status_text = pill_text
    shell._card_status_tone_role = pill_role
    show_pill = pill_role != "ok" or multi.is_refreshing
    shell._card_show_pill = show_pill
    shell.card_status_pill.setHidden_(not show_pill)

    animate_data = had_values and shell.card.isVisible() and not M.prefers_reduced_motion()
    active_idx = active_plan_index(multi)
    if len(items) <= MAX_STACKED_PLANS:
        window_start = 0
    else:
        window_start = max(0, min(len(items) - MAX_STACKED_PLANS, active_idx - MAX_STACKED_PLANS + 1))
    visible_items = items[window_start:window_start + MAX_STACKED_PLANS]
    row_titles = disambiguate_titles(
        [plan_short_label(it) for it in visible_items],
        [it.target_id or it.region for it in visible_items],
    )
    for idx, row_view in enumerate(shell.card_stacked_rows):
        if idx >= len(visible_items):
            row_view.setHidden_(True)
            continue
        item = visible_items[idx]
        row_view.setHidden_(False)
        row_view.configure_plan(
            item,
            quota_display(item),
            is_active=(item.target_id == active_id),
            on_select=shell.select_plan_target,
            on_open_details=shell.show_details,
            animate=animate_data,
            title_override=row_titles[idx],
        )

    extra_count = max(0, len(items) - MAX_STACKED_PLANS)
    shell.card_stacked_overflow.setHidden_(extra_count == 0)
    if extra_count > 0:
        shell.card_stacked_overflow.setStringValue_(f"+{extra_count} 个套餐（点击托盘或详情查看）")

    shell._card_show_text = False
    updated_text = latest_plan_updated_text(multi)
    shell._card_show_updated = bool(updated_text)
    shell.card_updated.setStringValue_(updated_text)
    shell.card_updated.setHidden_(not updated_text)
    shell.card_refresh_button.setTitle_("")
    shell.card_refresh_button.setImage_(shell.card_refresh_image)
    shell.card_refresh_button.setImagePosition_(A.NSImageOnly)
    shell.card_refresh_button.setIdentifier_("refresh")
    shell.card_refresh_button.setEnabled_(not multi.is_refreshing)
    shell.card_refresh_button.setAccessibilityLabel_("立即刷新")
    shell.card_refresh_button.setToolTip_("立即刷新全部套餐")
    shell.card_view.setToolTip_(card_tooltip_text(shell, shell.display))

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
    shell.position_card(animate=had_values and shell.card.isVisible())
    shell.layout_card()
    if hasattr(shell, "card_agent_strip"):
        shell.card_agent_strip.update(
            agent_snap if show_agents else None,
            visible=shell.card.isVisible(),
            include_idle=False,
            animate=False,
            on_click=shell.show_details,
        )
    shell.card_refresh_button.set_refreshing(multi.is_refreshing, visible=shell.card.isVisible())
    shell.card_refresh_button.setNeedsDisplay_(True)
    shell.update_refresh_visibility(animate=False)
    shell.card_status_pill.set_pulsing(show_pill and pill_role == "info" and shell.card.isVisible())
    shell.apply_materials()
