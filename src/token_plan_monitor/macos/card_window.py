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
from ..core.models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, WINDOW_ORDER, QueryError
from ..core.presentation import WINDOW_LABELS, card_shows_updated, card_title, window_label
from . import motion as M
from . import theme as T
from .agent_widgets import AgentStripView
from .card_layout import CardLayoutMixin
from .card_metered import ensure_metered_card_subviews, layout_metered_card, render_metered_card, sync_card_mode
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
    status_tone_role,
    text_label,
)


def _capture_cgcolor(effect, color):
    captured_bg = []

    def _capture():
        captured_bg.append(color.CGColor())

    effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
    return captured_bg[0]


class CardWindowController(UiController, CardLayoutMixin):
    @property
    def card_min_height(self):
        if is_stacked_plan_card_active(self):
            return stacked_card_min_height(self.multi_state.item_count)
        return RING_CARD_MIN_HEIGHT if self.quota_style == "ring" else CARD_MIN_HEIGHT

    def create_card(self):
        saved_height = self.preferences.height
        self.card = CardPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, self.preferences.width, self.preferences.height),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered, False)
        self.card.owner = getattr(self, "_ui", self)
        self.card.setReleasedWhenClosed_(False)
        self.card.setOpaque_(False)
        self.card.setBackgroundColor_(A.NSColor.clearColor())
        self.card.setHasShadow_(True)
        self.card.setHidesOnDeactivate_(False)
        self.card.setBecomesKeyOnlyIfNeeded_(False)
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
        self.card_view = CardView.alloc().initWithFrame_(rect(0, 0, self.preferences.width, self.preferences.height))
        self.card_view.owner = getattr(self, "_ui", self)
        self.card.setContentView_(self.card_view)
        self.position_card()
        if self.preferences.height > saved_height:
            self.save_preferences()
        self.sync_card_visibility()

    def _set_quota_style(self, style):
        if self.quota_style == style:
            return
        self.quota_style = style
        if self.card is not None:
            height = self.card.frame().size.height
            self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height))
            if height < self.card_min_height:
                self.position_card()
                self.save_preferences()
            if self.card.isVisible():
                self.render_card()
        if self.details is not None and self.details.isVisible():
            self.render_details()

    def render_card(self):
        if self.card is None:
            return
        had_values = hasattr(self, "card_values")
        if not had_values:
            self._ensure_card_subviews()
        if self._sync_card_mode(had_values):
            return
        if sync_card_plan_mode(self, had_values):
            return
        display = self.display
        use_rings = self.quota_style == "ring"
        animate_data = had_values and self.card.isVisible() and not M.prefers_reduced_motion()
        tone_role = self._render_card_header(display, use_rings)
        self._render_card_slots(display, use_rings, animate_data)
        self._render_card_footer_and_agents(display, use_rings, had_values, tone_role)

    def _ensure_card_subviews(self):
        effect = A.NSVisualEffectView.alloc().initWithFrame_(self.card_view.bounds())
        effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        effect.setMaterial_(A.NSVisualEffectMaterialPopover)
        effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        effect.setWantsLayer_(True)
        effect.layer().setCornerRadius_(T.RADIUS_HUD)
        effect.layer().setCornerCurve_(T.CORNER_CURVE)
        effect.layer().setMasksToBounds_(True)
        effect.layer().setBorderWidth_(0.0)
        self.card_view.addSubview_(effect)
        self.materials = [effect]
        self.card_title = text_label(self.card_view, "", 16, 11, 160, role="kind", bold=True)
        self.card_title.setMaximumNumberOfLines_(1)
        self.card_title.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.card_status_pill = StatusPill.alloc().initWithFrame_(rect(200, 11, 80, 20))
        self.card_view.addSubview_(self.card_status_pill)
        self.card_status = self.card_status_pill._label
        self.card_empty_slot = T.surface(
            self.card_view, 16, 40, 288, 68, fill="slot", corner=T.RADIUS_BENTO, behind=False
        )
        self.card_empty_slot.setAccessibilityElement_(False)
        self.card_slots, self.card_bars = {}, {}
        self.card_titles, self.card_values, self.card_risks, self.card_rings = {}, {}, {}, {}
        for i, kind in enumerate(WINDOW_ORDER):
            x = 14 + i * 100
            slot = T.surface(
                self.card_view, x, 34, 94, 60, fill="slot", corner=T.RADIUS_BENTO, behind=False
            )
            slot.setAccessibilityElement_(False)
            self.card_slots[kind] = slot
            title_lbl = text_label(
                self.card_view, "", x + 8, 38, 80, role="caption", color=SECONDARY
            )
            title_lbl.setMaximumNumberOfLines_(1)
            title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self.card_titles[kind] = title_lbl
            ring = QuotaRing.alloc().initWithFrame_(rect(x, 51, 66, 66))
            ring.setHidden_(True)
            self.card_rings[kind] = ring
            self.card_view.addSubview_(ring)
            self.card_values[kind] = text_label(
                self.card_view, "—", x + 8, 51, 80, role="metric", bold=True, numeric=True
            )
            self.card_values[kind].setAccessibilityLabel_(f"{WINDOW_LABELS[kind]}剩余容量")
            bar = QuotaBar.alloc().initWithFrame_(rect(x + 8, 75, 80, CARD_BAR_HEIGHT))
            bar.setAccessibilityElement_(False)
            self.card_bars[kind] = bar
            self.card_view.addSubview_(bar)
            self.card_risks[kind] = text_label(self.card_view, "", x + 8, 82, 80, role="caption")
        metric = self.card_values[WINDOW_ORDER[0]]
        self.card_metric_font = metric.font()
        self.card_metric_height = metric.frame().size.height
        self.card_ring_alignment = A.NSMutableParagraphStyle.alloc().init()
        self.card_ring_alignment.setAlignment_(A.NSTextAlignmentCenter)
        self._card_ring_font_key = None
        self._ring_fonts_for_diameter(66.0, 4.0)
        self.card_empty = text_label(self.card_view, "", 24, 57, 272, role="body", color=SECONDARY)
        self.card_empty.setAlignment_(A.NSTextAlignmentCenter)
        self.card_updated = text_label(
            self.card_view, "", 16, 108, 220, role="caption", color=SECONDARY, numeric=True
        )
        self.card_refresh_button = button(
            self.card_view, "", 304, 116, 32, self.actions, "refresh",
            key="\r", view_type=CardRefreshButton,
        )
        self.card_refresh_image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "arrow.clockwise", "立即刷新"
        )
        icon = A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
            RING_CARD_FONTS.icon, A.NSFontWeightMedium
        )
        self.card_ring_refresh_image = self.card_refresh_image.imageWithSymbolConfiguration_(icon)
        self.card_default_fonts = tuple(
            view.font()
            for view in (self.card_title, self.card_status, self.card_updated, self.card_refresh_button)
        )
        self.card_default_heights = tuple(
            view.frame().size.height
            for view in (
                self.card_title, self.card_status, self.card_titles[WINDOW_ORDER[0]], self.card_updated
            )
        )
        self.card_refresh_button.setImagePosition_(A.NSImageOnly)
        self.card_refresh_button.setAccessibilityLabel_("立即刷新")
        self.card_refresh_button.setToolTip_("立即刷新")
        self.card.setInitialFirstResponder_(self.card_refresh_button)
        self.card_agent_strip = AgentStripView.alloc().initWithFrame_(rect(14, 100, 320, 24))
        self.card_agent_strip.setHidden_(True)
        self.card_view.addSubview_(self.card_agent_strip)
        self.card_mode_pill = SegmentedPillView.alloc().initWithFrame_(rect(160, 10, 84, 20))
        self.card_mode_pill.configure(
            ("套餐", "按量"), 0, lambda idx: self.set_view_mode("metered" if idx == 1 else "plan"),
        )
        self.card_mode_pill.setHidden_(True)
        self.card_view.addSubview_(self.card_mode_pill)
        self._ensure_metered_card_subviews()
        ensure_plan_card_subviews(self)

    def _ensure_metered_card_subviews(self):
        ensure_metered_card_subviews(self)

    def _sync_card_mode(self, had_values):
        if getattr(self, "view_mode", "plan") == "metered":
            hide_plan_card_extras(self)
        return sync_card_mode(self, had_values)

    def _render_card_header(self, display, use_rings: bool) -> str:
        self.card_title.setStringValue_(card_title(self.state))
        text, tone_role = status_tone_role(self.state, display)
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
                self.card_default_fonts[0],
                T.sized_font(11, "semibold"),
                self.card_default_fonts[2],
                self.card_default_fonts[3],
            )
        for view, font in zip((self.card_title, self.card_status, self.card_updated, self.card_refresh_button), fonts):
            view.setFont_(font)
        self.card_status_pill.set_status(text, tone_role)
        show_pill = display.status != "数据正常" or self.state.is_refreshing
        self._card_show_pill = show_pill
        self.card_status_pill.setHidden_(not show_pill)
        return tone_role

    def _render_card_slots(self, display, use_rings: bool, animate_data: bool) -> None:
        readings = {row.kind: row for row in display.readings}
        lowest = lowest_windows(self.state)
        period_font = T.sized_font(RING_CARD_FONTS.period, "medium") if use_rings else T.label_font(role="caption")
        caption_font = T.sized_font(RING_CARD_FONTS.caption) if use_rings else T.label_font(role="caption")
        alignment = A.NSTextAlignmentCenter if use_rings else A.NSTextAlignmentLeft
        threshold = float(self.state.alert_threshold_percent)

        for kind in WINDOW_ORDER:
            row = readings.get(kind)
            ring = self.card_rings[kind]
            slot = self.card_slots[kind]
            bar = self.card_bars[kind]
            ring.setHidden_(not use_rings or row is None)
            slot.setHidden_(row is None)
            bar.setHidden_(use_rings or row is None)
            for view in (self.card_titles[kind], self.card_values[kind], self.card_risks[kind]):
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
            self.card_titles[kind].setStringValue_(label_text)
            self.card_titles[kind].setToolTip_(label_text)
            self.card_titles[kind].setFont_(period_font)
            value = self.card_values[kind]
            value.setAccessibilityLabel_(f"{label_text}剩余容量")
            if use_rings:
                value.setAttributedStringValue_(self.ring_card_value(row.value, tone))
            else:
                value.setFont_(self.card_metric_font)
                value.setStringValue_(row.value)
                value.setTextColor_(tone)
            value.setAccessibilityValue_("，".join(filter(None, (row.value, row.risk))))
            self.card_risks[kind].setStringValue_(row.risk)
            self.card_risks[kind].setFont_(caption_font)
            self.card_risks[kind].setTextColor_(tone)
        self.card_empty.setHidden_(bool(readings))
        self.card_empty_slot.setHidden_(bool(readings))
        self.card_empty.setStringValue_(
            "连接账号后查看套餐余量" if self.state.status == "unconfigured" else "尚无套餐余量记录"
        )

    def _render_card_footer_and_agents(self, display, use_rings: bool, had_values: bool, tone_role: str) -> None:
        show_updated = card_shows_updated(self.state, display)
        self._card_show_updated = show_updated
        self.card_updated.setStringValue_(display.updated if show_updated else "")
        self.card_updated.setHidden_(not show_updated)
        show_text = display.action in ("连接账号", "检查凭据", "重试")
        self._card_show_text = show_text
        self.card_refresh_button.setTitle_(display.action if show_text else "")
        self.card_refresh_button.setImage_(self.card_ring_refresh_image if use_rings else self.card_refresh_image)
        self.card_refresh_button.setImagePosition_(A.NSNoImage if show_text else A.NSImageOnly)
        self.card_refresh_button.setIdentifier_(display.command)
        self.card_refresh_button.setEnabled_(display.action_enabled)
        self.card_refresh_button.setAccessibilityLabel_(display.action)
        self.card_refresh_button.setToolTip_(display.action)
        self.card_view.setToolTip_(card_tooltip_text(self, display))
        agent_prefs = getattr(self, "agent_preferences", None)
        agent_snap = getattr(self, "agent_snapshot", None)
        show_agents = bool(
            agent_prefs is not None
            and agent_prefs.enabled
            and agent_prefs.show_on_card
            and visible_hud_sessions(agent_snap, include_idle=False)
        )
        self._card_show_agents = show_agents
        extra_h = 26 if show_agents else 0
        self.card.setContentMinSize_(F.NSMakeSize(CARD_MIN_WIDTH, self.card_min_height + extra_h))
        self.position_card(animate=had_values and self.card.isVisible())
        self.layout_card()
        if hasattr(self, "card_agent_strip"):
            self.card_agent_strip.update(
                agent_snap if show_agents else None,
                visible=self.card.isVisible(),
                include_idle=False,
                animate=had_values and self.card.isVisible(),
                on_click=self.show_details,
            )
        self.card_refresh_button.set_refreshing(self.state.is_refreshing, visible=self.card.isVisible())
        self.card_refresh_button.setNeedsDisplay_(True)
        self.update_refresh_visibility(animate=False)
        self.card_status_pill.set_pulsing(self._card_show_pill and tone_role == "info" and self.card.isVisible())
        self.apply_materials()

    def layout_metered_card(self, size):
        layout_metered_card(self, size)

    def _render_metered_card(self, had_values):
        render_metered_card(self, had_values)

    def set_card_hovered(self, hovered: bool) -> None:
        self._card_hovered = bool(hovered)
        self.update_refresh_visibility(animate=True)

    def update_refresh_visibility(self, *, animate: bool = True) -> None:
        if not hasattr(self, "card_refresh_button") or self.card is None:
            return
        focused = self.card.isKeyWindow() and self.card.firstResponder() is self.card_refresh_button
        metered_refreshing = (
            getattr(self, "view_mode", "plan") == "metered"
            and bool(getattr(getattr(self, "metered_state", None), "is_refreshing", False))
        )
        revealed = bool(
            getattr(self, "_card_show_text", False)
            or self.state.is_refreshing
            or metered_refreshing
            or (is_stacked_plan_card_active(self) and self.multi_state.is_refreshing)
            or getattr(self, "_card_hovered", False)
            or focused
        )
        self.card_refresh_button.set_revealed(revealed, animate=animate)

    def apply_materials(self):
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for effect in self.materials:
                effect.setState_(A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive)
                color = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
                # A CGColor is a frozen snapshot, and this one sits under a material
                # that AppKit no longer tints: capture it inside the view's own
                # appearance or a light-mode white box survives the switch to dark.
                effect.layer().setBackgroundColor_(_capture_cgcolor(effect, color))
                effect.layer().setBorderWidth_(0.0)
        finally:
            Quartz.CATransaction.commit()

    def save_preferences(self):
        try:
            self.storage.save_widget_preferences(self.preferences)
        except QueryError as exc:
            alert(exc.message)

    def sync_card_visibility(self, *, animate=False):
        if self.preferences.desktop_mode:
            level = DESKTOP_CARD_LEVEL
            behavior = DESKTOP_CARD_BEHAVIOR
        else:
            level = A.NSFloatingWindowLevel if self.preferences.topmost else A.NSNormalWindowLevel
            behavior = FLOATING_CARD_BEHAVIOR
        self.card.setLevel_(level)
        self.card.setCollectionBehavior_(behavior)
        if self.preferences.visible:
            was_visible = self.card.isVisible()
            M.cancel_window_fade(self.card)
            self.card.orderFrontRegardless()
            # Catch up on any state published while the card was hidden.
            self.render_card()
            if animate and not was_visible and not M.prefers_reduced_motion():
                M.animate_entrance(
                    M.ensure_layer(self.card_view),
                    from_scale=0.97, fade=True, duration=M.DUR_STANDARD,
                    key="motion.card-show",
                )
        else:
            if hasattr(self, "card_refresh_button"):
                self.card_refresh_button.set_refreshing(False, visible=False)
                self.card_status_pill.set_pulsing(False)
            if hasattr(self, "card_agent_strip"):
                self.card_agent_strip.set_animations_active(False)
            if (animate and self.card.isVisible()
                    and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion()):
                M.fade_out_window(self.card, duration=M.DUR_FAST)
            else:
                M.cancel_window_fade(self.card)
                self.card.orderOut_(None)

    def hide_card(self):
        self.preferences = replace(self.preferences, visible=False)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_card(self):
        self.preferences = replace(self.preferences, visible=not self.preferences.visible)
        self.sync_card_visibility(animate=True)
        self.save_preferences()

    def toggle_topmost(self):
        if self.preferences.desktop_mode:
            return
        self.preferences = replace(self.preferences, topmost=not self.preferences.topmost)
        self.sync_card_visibility()
        self.save_preferences()

    def set_desktop_mode(self, desktop_mode):
        self.preferences = replace(self.preferences, desktop_mode=desktop_mode)
        self.sync_card_visibility()
        self.save_preferences()
