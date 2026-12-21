"""Desktop card window lifecycle, layout, materials, and preferences for macOS."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F
import Quartz

from ..agent.presentation import visible_hud_sessions
from ..core.appearance import (
    CARD_BAR_HEIGHT,
    RING_CARD_FONTS,
    RING_CARD_MIN_HEIGHT,
)
from ..core.brand_icons import provider_brand_icon
from ..core.models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, WINDOW_ORDER, QueryError
from ..core.plan_presentation import resolved_plan_status
from ..core.presentation import WINDOW_LABELS, card_shows_updated, card_title, window_label
from ..metered.presentation import enabled_metered_accounts
from . import motion as M
from . import theme as T
from .agent_widgets import AgentStripView
from .brand_icons import BrandIconView
from .card_hover import HOVER_DELAY_SEC, CardHoverPreviewPanel
from .card_layout import CardLayoutMixin
from .card_metered import (
    ensure_metered_card_subviews,
    is_stacked_metered_card_active,
    layout_metered_card,
    render_metered_card,
    stacked_metered_card_min_height,
    sync_card_mode,
)
from .card_plans import (
    card_tooltip_text,
    ensure_plan_card_subviews,
    hide_plan_card_extras,
    is_stacked_plan_card_active,
    stacked_card_min_height,
    sync_card_plan_mode,
)
from .controller_base import UiController
from .layout import lowest_windows
from .metered_views import SegmentedPillView
from .quota_bar import QuotaBar
from .quota_ring import QuotaRing
from .widgets import (
    DESKTOP_CARD_BEHAVIOR,
    DESKTOP_CARD_LEVEL,
    FLOATING_CARD_BEHAVIOR,
    SECONDARY,
    TEXT,
    CardPanel,
    CardRefreshButton,
    CardView,
    StatusPill,
    alert,
    button,
    rect,
    text_label,
)
from .window_views import AppearanceEffectView


def _capture_cgcolor(effect, color):
    captured_bg = []

    def _capture():
        captured_bg.append(color.CGColor())

    effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
    return captured_bg[0]


class CardWindowController(UiController, CardLayoutMixin):
    @property
    def card_min_height(self):
        if getattr(self._ui, "view_mode", "plan") == "metered":
            if is_stacked_metered_card_active(self._ui):
                return stacked_metered_card_min_height(len(enabled_metered_accounts(self._ui.metered_state)))
            return CARD_MIN_HEIGHT
        if is_stacked_plan_card_active(self._ui):
            return stacked_card_min_height(self._ui.multi_state.item_count)
        return RING_CARD_MIN_HEIGHT if self._ui.quota_style == "ring" else CARD_MIN_HEIGHT

    def create_card(self):
        saved_height = self._ui.preferences.height
        self._ui.card = CardPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, self._ui.preferences.width, self._ui.preferences.height),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered, False)
        self._ui.card.owner = getattr(self, "_ui", self)
        self._ui.card.setReleasedWhenClosed_(False)
        self._ui.card.setOpaque_(False)
        self._ui.card.setBackgroundColor_(A.NSColor.clearColor())
        self._ui.card.setHasShadow_(True)
        self._ui.card.setHidesOnDeactivate_(False)
        self._ui.card.setBecomesKeyOnlyIfNeeded_(False)
        self._ui.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
        self._ui.card_view = CardView.alloc().initWithFrame_(rect(0, 0, self._ui.preferences.width, self._ui.preferences.height))
        self._ui.card_view.owner = getattr(self, "_ui", self)
        self._ui.card.setContentView_(self._ui.card_view)
        self.position_card()
        if self._ui.preferences.height > saved_height:
            self.save_preferences()
        self.sync_card_visibility()

    def _set_quota_style(self, style):
        if self._ui.quota_style == style:
            return
        self._ui.quota_style = style
        if self._ui.card is not None:
            height = self._ui.card.frame().size.height
            self._ui.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
            if height < self.card_min_height:
                self.position_card()
                self.save_preferences()
            if self._ui.card.isVisible():
                self.render_card()
        if self._ui.details is not None and self._ui.details.isVisible():
            self._ui.details_ctrl.render_details()

    def _refresh_hover_preview(self) -> None:
        panel = getattr(self._ui, "_card_hover_panel", None)
        if panel is not None:
            panel.refresh_if_visible(self._ui)

    def render_card(self):
        if self._ui.card is None:
            return
        had_values = hasattr(self._ui, "card_values")
        if not had_values:
            self._ensure_card_subviews()
        if self._sync_card_mode(had_values):
            self._refresh_hover_preview()
            return
        if sync_card_plan_mode(self._ui, had_values):
            self._refresh_hover_preview()
            return
        display = self._ui.display
        use_rings = self._ui.quota_style == "ring"
        animate_data = had_values and self._ui.card.isVisible() and not M.prefers_reduced_motion()
        tone_role = self._render_card_header(display, use_rings)
        self._render_card_slots(display, use_rings, animate_data)
        self._render_card_footer_and_agents(display, use_rings, had_values, tone_role)
        self._refresh_hover_preview()

    def _ensure_card_subviews(self):
        effect = AppearanceEffectView.alloc().initWithFrame_(self._ui.card_view.bounds())
        effect._on_appearance_change = self.apply_materials
        effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        effect.setMaterial_(A.NSVisualEffectMaterialPopover)
        effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        effect.setWantsLayer_(True)
        effect.layer().setCornerRadius_(T.RADIUS_HUD)
        effect.layer().setCornerCurve_(T.CORNER_CURVE)
        effect.layer().setMasksToBounds_(True)
        effect.layer().setBorderWidth_(1.0)
        effect.layer().setBorderColor_(_capture_cgcolor(effect, T.HUD_BORDER))
        self._ui.card_view.addSubview_(effect)
        self._ui.materials = [effect]
        self._ui.card_title_icon = BrandIconView.alloc().initWithFrame_(rect(16, 13, 14, 14))
        self._ui.card_title_icon.setHidden_(True)
        self._ui.card_view.addSubview_(self._ui.card_title_icon)
        self._ui.card_title = text_label(self._ui.card_view, "", 16, 11, 160, role="kind", bold=True)
        self._ui.card_title.setMaximumNumberOfLines_(1)
        self._ui.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self._ui.card_status_pill = StatusPill.alloc().initWithFrame_(rect(200, 11, 80, 20))
        self._ui.card_view.addSubview_(self._ui.card_status_pill)
        self._ui.card_status = self._ui.card_status_pill._label
        self._ui.card_empty_slot = T.surface(
            self._ui.card_view, 16, 40, 288, 68, fill="slot", corner=T.RADIUS_BENTO, behind=False
        )
        self._ui.card_empty_slot.setAccessibilityElement_(False)
        self._ui.card_slots, self._ui.card_bars = {}, {}
        self._ui.card_titles, self._ui.card_values, self._ui.card_risks, self._ui.card_rings = {}, {}, {}, {}
        for i, kind in enumerate(WINDOW_ORDER):
            x = 14 + i * 100
            slot = T.surface(
                self._ui.card_view, x, 34, 94, 60, fill="slot", corner=T.RADIUS_BENTO, behind=False
            )
            slot.setAccessibilityElement_(False)
            self._ui.card_slots[kind] = slot
            title_lbl = text_label(
                self._ui.card_view, "", x + 8, 38, 80, role="caption", color=SECONDARY
            )
            title_lbl.setMaximumNumberOfLines_(1)
            title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self._ui.card_titles[kind] = title_lbl
            ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, 66, 66))
            ring.setHidden_(True)
            self._ui.card_rings[kind] = ring
            self._ui.card_view.addSubview_(ring)
            self._ui.card_values[kind] = text_label(
                self._ui.card_view, "—", x + 8, 51, 80, role="metric", bold=True, numeric=True
            )
            self._ui.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
            bar = QuotaBar.alloc().initWithFrame_(rect(x + 8, 75, 80, CARD_BAR_HEIGHT))
            bar.setAccessibilityElement_(False)
            self._ui.card_bars[kind] = bar
            self._ui.card_view.addSubview_(bar)
            self._ui.card_risks[kind] = text_label(self._ui.card_view, "", x + 8, 82, 80, role="caption")
        metric = self._ui.card_values[WINDOW_ORDER[0]]
        self._ui.card_metric_font = metric.font()
        self._ui.card_metric_height = metric.frame().size.height
        self._ui.card_ring_alignment = A.NSMutableParagraphStyle.alloc().init()
        self._ui.card_ring_alignment.setAlignment_(A.NSTextAlignmentCenter)
        self._ui._card_ring_font_key = None
        self._ring_fonts_for_diameter(66.0, 4.0)
        self._ui.card_empty = text_label(self._ui.card_view, "", 24, 57, 272, role="body", color=SECONDARY)
        self._ui.card_empty.setAlignment_(A.NSTextAlignmentCenter)
        self._ui.card_updated = text_label(
            self._ui.card_view, "", 16, 108, 220, role="caption", color=SECONDARY, numeric=True
        )
        self._ui.card_refresh_button = button(
            self._ui.card_view, "", 304, 116, 32, self._ui.actions, "refresh",
            key="\r", view_type=CardRefreshButton,
        )
        self._ui.card_refresh_image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "arrow.clockwise", "立即刷新"
        )
        icon = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
            RING_CARD_FONTS.icon, A.NSFontWeightMedium
        )
        self._ui.card_ring_refresh_image = self._ui.card_refresh_image.imageWithSymbolConfiguration_(icon)
        self._ui.card_default_fonts = tuple(
            view.font()
            for view in (self._ui.card_title, self._ui.card_status, self._ui.card_updated, self._ui.card_refresh_button)
        )
        self._ui.card_default_heights = tuple(
            view.frame().size.height
            for view in (
                self._ui.card_title, self._ui.card_status, self._ui.card_titles[WINDOW_ORDER[0]], self._ui.card_updated
            )
        )
        self._ui.card_refresh_button.setImagePosition_(A.NSImageOnly)
        self._ui.card_refresh_button.setAccessibilityLabel_("立即刷新")
        self._ui.card_refresh_button.setToolTip_("立即刷新")
        self._ui.card_health_dot = T.surface(
            self._ui.card_view, 314, 18, 6, 6, fill="ok-dot", corner="pill", behind=False
        )
        self._ui.card_health_dot.setAccessibilityElement_(False)
        self._ui.card_health_dot.setHidden_(True)
        self._ui.card.setInitialFirstResponder_(self._ui.card_refresh_button)
        self._ui.card_agent_strip = AgentStripView.alloc().initWithFrame_(rect(14, 100, 320, 24))
        self._ui.card_agent_strip.setHidden_(True)
        self._ui.card_view.addSubview_(self._ui.card_agent_strip)
        self._ui.card_mode_pill = SegmentedPillView.alloc().initWithFrame_(rect(160, 10, 84, 20))
        self._ui.card_mode_pill.configure(
            ("套餐", "按量"), 0, lambda idx: self._ui.set_view_mode("metered" if idx == 1 else "plan"),
        )
        self._ui.card_mode_pill.setHidden_(True)
        self._ui.card_view.addSubview_(self._ui.card_mode_pill)
        self._ensure_metered_card_subviews()
        ensure_plan_card_subviews(self._ui)

    def _ensure_metered_card_subviews(self):
        ensure_metered_card_subviews(self._ui)

    def _sync_card_mode(self, had_values):
        if getattr(self._ui, "view_mode", "plan") == "metered":
            hide_plan_card_extras(self._ui)
        return sync_card_mode(self._ui, had_values)

    def _render_card_header(self, display, use_rings: bool) -> str:
        title_icon = getattr(self._ui, "card_title_icon", None)
        if title_icon is not None:
            shown = title_icon.set_brand(provider_brand_icon(getattr(self._ui.state, "provider", None)), size=14.0)
            self._ui._has_card_title_icon = bool(shown)
        self._ui.card_title.setStringValue_(card_title(self._ui.state))
        text, tone_role = resolved_plan_status(self._ui.state, display)
        if use_rings:
            sizes = RING_CARD_FONTS
            fonts = (
                T.sized_font(sizes.title, "semibold"),
                T.sized_font(11, "semibold"),
                T.metric_sized(sizes.caption, "regular"),
                T.sized_font(sizes.action, "medium"),
            )
        else:
            fonts = (
                self._ui.card_default_fonts[0],
                T.sized_font(11, "semibold"),
                self._ui.card_default_fonts[2],
                self._ui.card_default_fonts[3],
            )
        for view, font in zip((self._ui.card_title, self._ui.card_status, self._ui.card_updated, self._ui.card_refresh_button), fonts):
            view.setFont_(font)
        self._ui.card_status_pill.set_status(text, tone_role)
        self._ui._card_status_tone_role = tone_role
        self._ui._card_status_text = text
        show_pill = text != "数据正常" or self._ui.state.is_refreshing
        self._ui._card_show_pill = show_pill
        self._ui.card_status_pill.setHidden_(not show_pill)
        return tone_role

    def _fit_bar_value_font(self, values: tuple[str, ...], max_w: float):
        if not values or max_w <= 12.0:
            return self._ui.card_metric_font
        key = (values, round(max_w))
        if getattr(self._ui, "_card_bar_font_key", None) == key:
            return self._ui._card_bar_metric_font
        chosen = T.metric_sized(12.0, "bold")
        for pt in range(20, 11, -1):
            candidate = T.metric_sized(float(pt), "bold")
            fits = True
            for text in values:
                attr = F.NSAttributedString.alloc().initWithString_attributes_(
                    text, {A.NSFontAttributeName: candidate},
                )
                if float(attr.size().width) > max_w:
                    fits = False
                    break
            if fits:
                chosen = candidate
                break
        self._ui._card_bar_font_key = key
        self._ui._card_bar_metric_font = chosen
        return chosen

    def _render_card_slots(self, display, use_rings: bool, animate_data: bool) -> None:
        readings = {row.kind: row for row in display.readings}
        lowest = lowest_windows(self._ui.state)
        period_font = T.sized_font(RING_CARD_FONTS.period, "medium") if use_rings else T.label_font(role="caption")
        caption_font = T.sized_font(RING_CARD_FONTS.caption) if use_rings else T.label_font(role="caption")
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        threshold = float(self._ui.state.alert_threshold_percent)
        bar_metric_font = self._ui.card_metric_font
        if not use_rings and readings:
            card_w = float(self._ui.card_view.bounds().size.width) or float(self._ui.preferences.width)
            col_count = max(1, len(readings))
            inner_w = max(16.0, (card_w - 28.0 - 8.0 * (col_count - 1)) / col_count - 16.0)
            bar_metric_font = self._fit_bar_value_font(tuple(r.value for r in display.readings), inner_w)

        for kind in WINDOW_ORDER:
            row = readings.get(kind)
            ring = self._ui.card_rings[kind]
            slot = self._ui.card_slots[kind]
            bar = self._ui.card_bars[kind]
            ring.setHidden_(not use_rings or row is None)
            slot.setHidden_(row is None)
            bar.setHidden_(use_rings or row is None)
            for view in (self._ui.card_titles[kind], self._ui.card_values[kind], self._ui.card_risks[kind]):
                view.setHidden_(row is None)
                view.setAlignment_(alignment)
            if row is None:
                continue
            is_lowest = kind in lowest and len(readings) > 1
            if row.tone != "neutral":
                slot.fill = f"{row.tone}-tint"
            elif is_lowest:
                slot.fill = "slot-active"
            else:
                slot.fill = "slot"
            slot.border_role = None
            slot.border_width = 0.0
            slot.setNeedsDisplay_(True)
            if use_rings:
                ring.set_reading(row, threshold_percent=threshold, animate=animate_data)
            else:
                bar.set_reading(row, threshold_percent=threshold, animate=animate_data)
            tone = TEXT if row.tone == "neutral" else T.tone(row.tone)
            label_text = window_label(row)
            self._ui.card_titles[kind].setStringValue_(label_text)
            self._ui.card_titles[kind].setToolTip_(label_text)
            self._ui.card_titles[kind].setFont_(period_font)
            value = self._ui.card_values[kind]
            value.setAccessibilityLabel_(f"{label_text}剩余容量")
            if use_rings:
                value.setAttributedStringValue_(self.ring_card_value(row.value, tone))
            else:
                value.setFont_(bar_metric_font)
                value.setStringValue_(row.value)
                value.setTextColor_(tone)
            value.setAccessibilityValue_("，".join(filter(None, (row.value, row.risk))))
            self._ui.card_risks[kind].setStringValue_(row.risk)
            self._ui.card_risks[kind].setFont_(caption_font)
            self._ui.card_risks[kind].setTextColor_(tone)
        self._ui.card_empty.setHidden_(bool(readings))
        self._ui.card_empty_slot.setHidden_(bool(readings))
        self._ui.card_empty.setStringValue_(
            "连接账号后查看套餐余量" if self._ui.state.status == "unconfigured" else "尚无套餐余量记录"
        )

    def _render_card_footer_and_agents(self, display, use_rings: bool, had_values: bool, tone_role: str) -> None:
        show_updated = card_shows_updated(self._ui.state, display)
        self._ui._card_show_updated = show_updated
        self._ui.card_updated.setStringValue_(display.updated if show_updated else "")
        self._ui.card_updated.setHidden_(not show_updated)
        show_text = display.action in ("连接账号", "检查凭据", "重试")
        self._ui._card_show_text = show_text
        self._ui.card_refresh_button.setTitle_(display.action if show_text else "")
        self._ui.card_refresh_button.setImage_(self._ui.card_ring_refresh_image if use_rings else self._ui.card_refresh_image)
        self._ui.card_refresh_button.setImagePosition_(A.NSNoImage if show_text else A.NSImageOnly)
        self._ui.card_refresh_button.setIdentifier_(display.command)
        self._ui.card_refresh_button.setEnabled_(display.action_enabled)
        self._ui.card_refresh_button.setAccessibilityLabel_(display.action)
        self._ui.card_refresh_button.setToolTip_(display.action)
        self._ui.card_view.setToolTip_(card_tooltip_text(self._ui, display))
        agent_prefs = getattr(self._ui, "agent_preferences", None)
        agent_snap = getattr(self._ui, "agent_snapshot", None)
        show_agents = bool(
            agent_prefs is not None
            and agent_prefs.enabled
            and agent_prefs.show_on_card
            and visible_hud_sessions(agent_snap, include_idle=False)
        )
        self._ui._card_show_agents = show_agents
        extra_h = 26 if show_agents else 0
        self._ui.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height + extra_h))
        self.position_card(animate=had_values and self._ui.card.isVisible())
        self.layout_card()
        if hasattr(self._ui, "card_agent_strip"):
            self._ui.card_agent_strip.update(
                agent_snap if show_agents else None,
                visible=self._ui.card.isVisible(),
                include_idle=False,
                animate=had_values and self._ui.card.isVisible(),
                on_click=self._ui.details_ctrl.show_details,
            )
        self._ui.card_refresh_button.set_refreshing(self._ui.state.is_refreshing, visible=self._ui.card.isVisible())
        self._ui.card_refresh_button.setNeedsDisplay_(True)
        self.update_refresh_visibility(animate=False)
        self._ui.card_status_pill.set_pulsing(self._ui._card_show_pill and tone_role == "info" and self._ui.card.isVisible())
        self.apply_materials()

    def layout_metered_card(self, size):
        layout_metered_card(self._ui, size)

    def _render_metered_card(self, had_values):
        render_metered_card(self._ui, had_values)

    def _cancel_card_hover_timer(self) -> None:
        timer = getattr(self._ui, "_card_hover_timer", None)
        if timer is not None:
            timer.invalidate()
            self._ui._card_hover_timer = None

    def hide_hover_preview(self, *, animate: bool = False) -> None:
        self._cancel_card_hover_timer()
        panel = getattr(self._ui, "_card_hover_panel", None)
        if panel is not None:
            panel.hide(animate=animate)

    def _show_hover_preview_if_hovered(self) -> None:
        self._ui._card_hover_timer = None
        if not getattr(self._ui, "_card_hovered", False):
            return
        if getattr(self._ui, "_card_live_resizing", False) or getattr(self._ui, "card", None) is None:
            return
        if not self._ui.card.isVisible():
            return
        panel = getattr(self._ui, "_card_hover_panel", None)
        if panel is None:
            panel = CardHoverPreviewPanel()
            self._ui._card_hover_panel = panel
        panel.show_for_card(self._ui)

    def set_card_hovered(self, hovered: bool) -> None:
        self._ui._card_hovered = bool(hovered)
        self.update_refresh_visibility(animate=True)
        if hovered:
            self._cancel_card_hover_timer()
            if (
                getattr(self._ui, "_live_ui", False)
                and self._ui.card is not None
                and self._ui.card.isVisible()
            ):
                timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                    HOVER_DELAY_SEC, False, lambda _t: self._show_hover_preview_if_hovered(),
                )
                F.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, F.NSRunLoopCommonModes)
                self._ui._card_hover_timer = timer
        else:
            self.hide_hover_preview(animate=True)

    def update_refresh_visibility(self, *, animate: bool = True) -> None:
        if not hasattr(self._ui, "card_refresh_button") or self._ui.card is None:
            return
        focused = self._ui.card.isKeyWindow() and self._ui.card.firstResponder() is self._ui.card_refresh_button
        metered_refreshing = (
            getattr(self._ui, "view_mode", "plan") == "metered"
            and bool(getattr(getattr(self._ui, "metered_state", None), "is_refreshing", False))
        )
        revealed = bool(
            getattr(self._ui, "_card_show_text", False)
            or self._ui.state.is_refreshing
            or metered_refreshing
            or (is_stacked_plan_card_active(self._ui) and self._ui.multi_state.is_refreshing)
            or getattr(self._ui, "_card_hovered", False)
            or focused
        )
        self._ui.card_refresh_button.set_revealed(revealed, animate=animate)
        health_dot = getattr(self._ui, "card_health_dot", None)
        if health_dot is not None:
            status_text = getattr(self._ui, "_card_status_text", "")
            is_normal = (
                status_text == "数据正常"
                and not getattr(self._ui, "_card_show_pill", False)
                and not getattr(self._ui, "_card_show_text", False)
            )
            show_dot = is_normal and not revealed
            if animate and not M.prefers_reduced_motion() and self._ui.card.isVisible():
                if show_dot and health_dot.isHidden():
                    health_dot.setAlphaValue_(0.0)
                    health_dot.setHidden_(False)
                layer = health_dot.layer()
                if layer is not None and hasattr(layer, "removeAnimationForKey_"):
                    layer.removeAnimationForKey_("opacity")
                if hasattr(A, "NSAnimationContext"):
                    token = getattr(self._ui, "_health_dot_anim_token", 0) + 1
                    self._ui._health_dot_anim_token = token

                    def _apply(ctx):
                        ctx.setDuration_(M.DUR_FAST)
                        ctx.setTimingFunction_(M.curve_enter() if show_dot else M.curve_exit())
                        health_dot.animator().setAlphaValue_(0.85 if show_dot else 0.0)

                    def _done():
                        if getattr(self._ui, "_health_dot_anim_token", 0) != token:
                            return
                        if not show_dot:
                            health_dot.setHidden_(True)

                    A.NSAnimationContext.runAnimationGroup_completionHandler_(_apply, _done)
                else:
                    health_dot.setAlphaValue_(0.85 if show_dot else 0.0)
                    health_dot.setHidden_(not show_dot)
            else:
                health_dot.setAlphaValue_(0.85 if show_dot else 0.0)
                health_dot.setHidden_(not show_dot)

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for effect in self._ui.materials:
                effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
                color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
                # A CGColor is a frozen snapshot, and this one sits under a material
                # that AppKit no longer tints: capture it inside the view's own
                # appearance or a light-mode white box survives the switch to dark.
                effect.layer().setBackgroundColor_(_capture_cgcolor(effect, color))
                effect.layer().setBorderWidth_(1.0)
                effect.layer().setBorderColor_(_capture_cgcolor(effect, T.HUD_BORDER))
        finally:
            Quartz.CATransaction.commit()

    def save_preferences(self):
        try:
            self._ui.storage.save_widget_preferences(self._ui.preferences)
        except QueryError as exc:
            alert(exc.message)

    def sync_card_visibility(self, *, animate=False):
        if self._ui.preferences.desktop_mode:
            level = DESKTOP_CARD_LEVEL
            behavior = DESKTOP_CARD_BEHAVIOR
        else:
            level = A.NSFloatingWindowLevel if self._ui.preferences.topmost else A.NSNormalWindowLevel
            behavior = FLOATING_CARD_BEHAVIOR
        self._ui.card.setLevel_(level)
        self._ui.card.setCollectionBehavior_(behavior)
        if self._ui.preferences.visible:
            was_visible = self._ui.card.isVisible()
            M.cancel_window_fade(self._ui.card)
            self._ui.card.orderFrontRegardless()
            # Catch up on any state published while the card was hidden.
            self.render_card()
            if animate and not was_visible and not M.prefers_reduced_motion():
                M.animate_entrance(
                    M.ensure_layer(self._ui.card_view),
                    from_scale=0.97, fade=True, duration=M.DUR_STANDARD,
                    key="motion.card-show",
                )
        else:
            self.hide_hover_preview(animate=False)
            if hasattr(self._ui, "card_refresh_button"):
                self._ui.card_refresh_button.set_refreshing(False, visible=False)
                self._ui.card_status_pill.set_pulsing(False)
            if hasattr(self._ui, "card_agent_strip"):
                self._ui.card_agent_strip.set_animations_active(False)
            if (animate and self._ui.card.isVisible()
                    and getattr(self._ui, "_live_ui", False) and not M.prefers_reduced_motion()):
                M.fade_out_window(self._ui.card, duration=M.DUR_FAST)
            else:
                M.cancel_window_fade(self._ui.card)
                self._ui.card.orderOut_(None)

    def hide_card(self):
        self._ui.preferences = replace(self._ui.preferences, visible=False)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_card(self):
        self._ui.preferences = replace(self._ui.preferences, visible=not self._ui.preferences.visible)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_topmost(self):
        if self._ui.preferences.desktop_mode:
            return
        self._ui.preferences = replace(self._ui.preferences, topmost=not self._ui.preferences.topmost)
        self.sync_card_visibility()
        self.save_preferences()

    def set_desktop_mode(self, desktop_mode):
        self._ui.preferences = replace(self._ui.preferences, desktop_mode=desktop_mode)
        self.sync_card_visibility()
        self.save_preferences()
