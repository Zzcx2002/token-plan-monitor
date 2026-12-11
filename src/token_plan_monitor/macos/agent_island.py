"""Floating Dynamic-Island-style Agent Activity Pill for macOS AppKit.

Non-activating borderless NSPanel anchored top-center below the menu bar:
- Appears automatically when an agent is running, waiting for approval, or
  recently completed (8s dwell), and collapses cleanly after exit.
- Compact pill expands smoothly on hover (180ms delay) or click while keeping its
  top-center anchor locked so the surface morphs in place.
- Respects Reduce Motion and Reduce Transparency.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import AppKit as A
import Foundation as F
import Quartz

from ..agent.presentation import (
    agent_accessibility_summary,
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    visible_hud_sessions,
)
from ..agent.presentation import (
    plan_island_rows as _plan_island_rows,
)
from ..core.island_snap import clamp_island_position
from . import motion as M
from . import theme as T
from .agent_island_rows import AgentIslandRowsMixin
from .agent_island_view import (
    AgentIslandPanel,
    AgentIslandView,
    appkit_to_top_left_work_area,
    evaluate_appkit_island_drag,
    resolve_appkit_island_drop,
)
from .agent_widgets import PhaseIndicatorView, SubagentBadgeView, measure_label_size
from .controller_base import UiController
from .layout import clamp_card
from .widgets import SECONDARY, FlippedView, button, rect, text_label

ISLAND_COMPACT_HEIGHT = 32.0
ISLAND_COMPACT_MIN_WIDTH = 168.0
ISLAND_COMPACT_MAX_WIDTH = 332.0
ISLAND_EXPANDED_WIDTH = 344.0
ISLAND_TOP_OFFSET = 8.0
ISLAND_MAX_ROWS = 6
ISLAND_LEAVE_GRACE_SEC = 0.26


class AgentIslandController(UiController, AgentIslandRowsMixin):
    def create_agent_island(self):
        self._island_expanded = False
        self._island_hovered = False
        self._island_hover_timer = None
        self._island_fade_token = 0
        self._island_rows_views = []
        self._island_row_indicators = []
        self._island_row_elapsed_labels = []
        self._island_known_sub_keys = set()
        self._last_island_subagent_count = 0

        self.agent_island = AgentIslandPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, ISLAND_COMPACT_MIN_WIDTH, ISLAND_COMPACT_HEIGHT),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered,
            False,
        )
        self.agent_island.setReleasedWhenClosed_(False)
        self.agent_island.setOpaque_(False)
        self.agent_island.setBackgroundColor_(A.NSColor.clearColor())
        self.agent_island.setHasShadow_(True)
        self.agent_island.setHidesOnDeactivate_(False)
        self.agent_island.setLevel_(A.NSFloatingWindowLevel)
        self.agent_island.setCollectionBehavior_(
            A.NSWindowCollectionBehaviorMoveToActiveSpace
            | A.NSWindowCollectionBehaviorFullScreenAuxiliary
        )

        self.island_view = AgentIslandView.alloc().initWithFrame_(
            rect(0, 0, ISLAND_COMPACT_MIN_WIDTH, ISLAND_COMPACT_HEIGHT)
        )
        self.island_view.owner = getattr(self, "_ui", self)
        self.agent_island.setContentView_(self.island_view)

        self.island_effect = A.NSVisualEffectView.alloc().initWithFrame_(self.island_view.bounds())
        self.island_effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        self.island_effect.setMaterial_(A.NSVisualEffectMaterialPopover)
        self.island_effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        self.island_effect.setWantsLayer_(True)
        self.island_effect.layer().setCornerRadius_(T.RADIUS_ISLAND)
        self.island_effect.layer().setCornerCurve_(T.CORNER_CURVE)
        self.island_effect.layer().setMasksToBounds_(True)
        self.island_effect.layer().setBorderWidth_(0.5)
        self.island_view.addSubview_(self.island_effect)

        self.island_indicator = PhaseIndicatorView.alloc().initWithFrame_(rect(10, 9, 14, 14))
        self.island_view.addSubview_(self.island_indicator)

        self.island_headline = text_label(
            self.island_view, "", 29, 7, 130, size=12, bold=True,
        )
        self.island_headline.setMaximumNumberOfLines_(1)
        self.island_headline.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        self.island_subagent_badge = SubagentBadgeView.alloc().initWithFrame_(rect(0, 7, 34, 18))
        self.island_subagent_badge.setHidden_(True)
        self.island_view.addSubview_(self.island_subagent_badge)

        self.island_overflow = T.surface(
            self.island_view, 160, 7, 26, 18, fill="well-inset", corner="pill", behind=False,
        )
        self.island_overflow.setHidden_(True)
        self.island_overflow_label = text_label(
            self.island_overflow, "", 6, 1, 18, size=10.5, bold=True, color=SECONDARY, numeric=True,
        )

        self.island_elapsed = text_label(
            self.island_view, "", 190, 8, 44, size=11, color=SECONDARY, numeric=True,
        )
        self.island_elapsed.setAlignment_(A.NSTextAlignmentRight)

        self.island_rows_container = FlippedView.alloc().initWithFrame_(rect(12, 34, ISLAND_EXPANDED_WIDTH - 24, 10))
        self.island_rows_container.setHidden_(True)
        self.island_view.addSubview_(self.island_rows_container)

        self.island_details_btn = button(
            self.island_view, "打开详情", 12, 0, 86, self.actions, "island-open-details",
            bezel="recessed", height=24,
        )
        self.island_hide_btn = button(
            self.island_view, "隐藏胶囊", 0, 0, 76, self.actions, "hide-agent-island",
            bezel="recessed", height=24,
        )
        for btn in (self.island_details_btn, self.island_hide_btn):
            btn.setFont_(T.sized_font(11, "medium"))
            btn.setHidden_(True)

        self.apply_island_materials()
        self.sync_agent_island_visibility(animate=False)

    def apply_island_materials(self):
        if not hasattr(self, "island_effect") or self.island_effect is None:
            return
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        self.island_effect.setState_(
            A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive
        )
        engaged = bool(getattr(self, "_island_snap_engaged", False))
        captured = []

        def _capture():
            bg = T.ISLAND_SURFACE if reduced else T.CLEAR
            border = T.tone("info") if engaged else T.ISLAND_BORDER
            captured.append((bg.CGColor(), border.CGColor()))

        self.island_effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
        layer = self.island_effect.layer()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            layer.setBackgroundColor_(captured[0][0])
            layer.setBorderColor_(captured[0][1])
            layer.setBorderWidth_(1.5 if engaged else 0.5)
        finally:
            Quartz.CATransaction.commit()

    def _island_sessions(self):
        prefs = getattr(self, "agent_preferences", None)
        if prefs is None or not prefs.enabled or not prefs.show_floating_island:
            return ()
        return visible_hud_sessions(
            getattr(self, "agent_snapshot", None),
            include_idle=prefs.island_show_idle,
        )

    def _compute_island_geometry(self, sessions):
        snap = getattr(self, "agent_snapshot", None)
        include_idle = self.agent_preferences.island_show_idle
        if not self._island_expanded:
            info = island_headline_info(snap, include_idle=include_idle)
            self.island_headline.setStringValue_(info.headline or "Agent 运行中")
            head_cell_w = self.island_headline.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
            head_w = min(220.0, max(64.0, self.island_headline.intrinsicContentSize().width, head_cell_w) + 4.0)
            right_consumed = 0.0
            if info.elapsed:
                right_consumed += 48.0
            if info.overflow > 0:
                self.island_overflow_label.setStringValue_(f"+{info.overflow}")
                over_cell_w = self.island_overflow_label.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
                over_w = max(self.island_overflow_label.intrinsicContentSize().width, over_cell_w) + 4.0
                ow = max(26.0, over_w + 10.0)
                right_consumed += ow + 6.0
            if info.subagent_count > 0:
                bw = self.island_subagent_badge.set_count(info.subagent_count, animate=False)
                right_consumed += bw + 6.0
            width = 30.0 + head_w + right_consumed + 12.0
            width = max(ISLAND_COMPACT_MIN_WIDTH, min(ISLAND_COMPACT_MAX_WIDTH, width))
            self._last_compact_width = width
            return width, ISLAND_COMPACT_HEIGHT
        groups = group_agent_sessions(snap, include_idle=include_idle)
        rows, omitted = _plan_island_rows(groups)
        rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows)
        if not rows_h:
            rows_h = 32.0
        extra_h = 18.0 if omitted > 0 else 0.0
        height = 38.0 + rows_h + extra_h + 32.0
        expanded_w = max(ISLAND_EXPANDED_WIDTH, getattr(self, "_last_compact_width", 0.0) + 24.0)
        return expanded_w, height

    def _clear_island_rows(self):
        for ind in getattr(self, "_island_row_indicators", ()):
            ind.set_phase("none", visible=False)
        if hasattr(self, "_island_row_indicators"):
            self._island_row_indicators.clear()
        if hasattr(self, "_island_row_elapsed_labels"):
            self._island_row_elapsed_labels.clear()
        for view in getattr(self, "_island_rows_views", ()):
            view.removeFromSuperview()
        if hasattr(self, "_island_rows_views"):
            self._island_rows_views.clear()

    def _layout_island_header(self, width: float, info, *, visible: bool):
        self.island_indicator.set_phase(
            info.phase, visible=visible, animate=True, is_subagent=info.lead_is_subagent,
        )
        self.island_headline.setStringValue_(info.headline)

        right_edge = width - 12.0
        if info.elapsed:
            self.island_elapsed.setStringValue_(info.elapsed)
            self.island_elapsed.setHidden_(False)
            self.island_elapsed.setFrame_(rect(right_edge - 42.0, 8.0, 42.0, 16.0))
            right_edge -= 48.0
        else:
            self.island_elapsed.setHidden_(True)

        if info.overflow > 0 and not self._island_expanded:
            self.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_w, _ = measure_label_size(self.island_overflow_label, pad_x=4.0)
            ow = max(26.0, over_w + 10.0)
            self.island_overflow.setFrame_(rect(right_edge - ow, 7.0, ow, 18.0))
            self.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
            self.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
            self.island_overflow.setHidden_(False)
            right_edge -= ow + 6.0
        else:
            self.island_overflow.setHidden_(True)

        if info.subagent_count > 0 and not self._island_expanded:
            live_anim = bool(visible and getattr(self, "_live_ui", False))
            prev_sub_count = getattr(self, "_last_island_subagent_count", 0)
            bw = self.island_subagent_badge.set_count(info.subagent_count, animate=False)
            self.island_subagent_badge.setFrame_(rect(right_edge - bw, 7.0, bw, 18.0))
            self.island_subagent_badge.setHidden_(False)
            if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                M.animate_badge_bump(self.island_subagent_badge.layer())
            self._last_island_subagent_count = info.subagent_count
            right_edge -= bw + 6.0
        else:
            self.island_subagent_badge.setHidden_(True)
            if not self._island_expanded:
                self._last_island_subagent_count = 0

        head_x = 30.0
        self.island_headline.setFrame_(rect(head_x, 7.5, max(20.0, right_edge - head_x), 17.0))

    def _layout_island_contents(self, width: float, height: float, sessions, *, visible: bool | None = None):
        snap = getattr(self, "agent_snapshot", None)
        include_idle = self.agent_preferences.island_show_idle
        info = island_headline_info(snap, include_idle=include_idle)
        if visible is None:
            visible = self.agent_island is not None and self.agent_island.isVisible()

        self._layout_island_header(width, info, visible=visible)
        self._clear_island_rows()

        if not self._island_expanded:
            self.island_rows_container.setHidden_(True)
            self.island_details_btn.setHidden_(True)
            self.island_hide_btn.setHidden_(True)
            self._island_known_sub_keys = {s.session_key for s in sessions if s.is_subagent}
            return

        groups = group_agent_sessions(snap, include_idle=include_idle)
        rows, omitted = _plan_island_rows(groups)
        rows_y = 36.0
        row_w = width - 24.0
        total_rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows) + (18.0 if omitted > 0 else 0.0)
        self.island_rows_container.setFrame_(rect(12.0, rows_y, row_w, max(28.0, total_rows_h)))
        self.island_rows_container.setHidden_(False)

        known_subs = getattr(self, "_island_known_sub_keys", set())
        new_sub_anim_idx = 0
        next_known_subs: set[str] = set()
        live_ui = bool(visible and getattr(self, "_live_ui", False))

        ry = 0.0
        for kind, grp, session, has_more_siblings in rows:
            if kind == "parent":
                ry = self._render_island_parent_row(ry, row_w, grp, session, visible=visible)
            elif kind == "sub":
                next_known_subs.add(session.session_key)
                delay: float | None = None
                if live_ui and session.session_key not in known_subs and new_sub_anim_idx < 4:
                    delay = new_sub_anim_idx * 0.035
                    new_sub_anim_idx += 1
                ry = self._render_island_subagent_row(
                    ry, row_w, session,
                    has_more_siblings=has_more_siblings,
                    visible=visible,
                    animate_delay=delay,
                )
            else:
                next_known_subs.add(session.session_key)
                ry = self._render_island_orphan_row(ry, row_w, grp, session, visible=visible)

        self._island_known_sub_keys = next_known_subs

        if omitted > 0:
            more_lbl = text_label(
                self.island_rows_container, f"另有 {omitted} 个会话未展开",
                2.0, ry + 1.0, row_w - 4.0, size=10.0, color=SECONDARY,
            )
            self._island_rows_views.append(more_lbl)

        btn_y = height - 28.0
        self.island_details_btn.setFrame_(rect(12.0, btn_y, 82.0, 22.0))
        self.island_hide_btn.setFrame_(rect(width - 88.0, btn_y, 76.0, 22.0))
        self.island_details_btn.setHidden_(False)
        self.island_hide_btn.setHidden_(False)

    def _animate_island_frame(self, target, *, animate: bool):
        if (animate and self.agent_island.isVisible()
                and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion()):
            def _group(ctx):
                ctx.setDuration_(M.DUR_MOVE)
                ctx.setAllowsImplicitAnimation_(True)
                self.agent_island.animator().setFrame_display_(target, True)

            A.NSAnimationContext.runAnimationGroup_completionHandler_(_group, None)
        else:
            self.agent_island.setFrame_display_(target, True)

    def _position_agent_island(self, width: float, height: float, *, animate: bool = False, redock: bool = False):
        if self.agent_island is None:
            return
        screens = [
            (s.visibleFrame().origin.x, s.visibleFrame().origin.y,
             s.visibleFrame().size.width, s.visibleFrame().size.height)
            for s in A.NSScreen.screens()
        ]
        if not screens:
            return
        primary_vis = F.NSMakeRect(*screens[0])
        prefs = self.agent_preferences

        current = self.agent_island.frame()
        if not redock and current.size.width > 0 and self.agent_island.isVisible():
            center_x = current.origin.x + current.size.width / 2.0
            top_y = current.origin.y + current.size.height
            raw_x = round(center_x - width / 2.0)
            raw_y = round(top_y - height)
        elif not redock and prefs.island_x is not None and prefs.island_y is not None:
            raw_x = prefs.island_x
            raw_y = prefs.island_y
        else:
            raw_x = round(primary_vis.origin.x + (primary_vis.size.width - width) / 2.0)
            raw_y = round(primary_vis.origin.y + primary_vis.size.height - height - ISLAND_TOP_OFFSET)

        x, y = clamp_card(raw_x, raw_y, round(width), round(height), screens)
        target = rect(x, y, width, height)
        changed = (
            abs(current.origin.x - x) > 0.5
            or abs(current.origin.y - y) > 0.5
            or abs(current.size.width - width) > 0.5
            or abs(current.size.height - height) > 0.5
        )
        if not changed:
            return
        self._animate_island_frame(target, animate=animate)

    def render_agent_island(self, *, animate: bool = True, redock: bool = False):
        if not hasattr(self, "agent_island") or self.agent_island is None:
            return
        sessions = self._island_sessions()
        if not sessions:
            self._island_expanded = False
            self.sync_agent_island_visibility(animate=animate)
            return

        was_visible = self.agent_island.isVisible()
        width, height = self._compute_island_geometry(sessions)
        self._layout_island_contents(width, height, sessions, visible=True)
        self.island_view.setAccessibilityLabel_(agent_accessibility_summary(self.agent_snapshot))
        self.apply_island_materials()
        if was_visible:
            self._position_agent_island(width, height, animate=animate, redock=redock)
        self.sync_agent_island_visibility(animate=animate)

    def refresh_agent_island_clock(self):
        if (getattr(self, "agent_island", None) is None
                or not self.agent_island.isVisible()):
            return
        sessions = self._island_sessions()
        if not sessions:
            return
        now = datetime.now(UTC)
        info = island_headline_info(
            self.agent_snapshot, include_idle=self.agent_preferences.island_show_idle, now=now,
        )
        if info.elapsed and not self.island_elapsed.isHidden():
            self.island_elapsed.setStringValue_(info.elapsed)
        if getattr(self, "_island_expanded", False):
            for lbl, prefix, started_at in getattr(self, "_island_row_elapsed_labels", ()):
                if lbl.superview() is None:
                    continue
                text = format_elapsed(started_at, now)
                if text:
                    lbl.setStringValue_(f"{prefix} · {text}" if prefix else text)

    def sync_agent_island_visibility(self, *, animate: bool = True):
        if not hasattr(self, "agent_island") or self.agent_island is None:
            return
        sessions = self._island_sessions()
        should_show = bool(sessions)
        was_visible = self.agent_island.isVisible()

        if should_show:
            self._island_fade_token += 1
            M.cancel_window_fade(self.agent_island)
            if not was_visible:
                width, height = self._compute_island_geometry(sessions)
                self._position_agent_island(width, height, animate=False)
                self.agent_island.orderFrontRegardless()
                if animate and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion():
                    M.animate_entrance(
                        M.ensure_layer(self.island_view),
                        dy=-8.0, from_scale=0.94, fade=True,
                        duration=M.DUR_MOVE, timing_fn=M.curve_enter(),
                        anchor=(0.5, 0.0), key="motion.island-show",
                    )
        else:
            self._island_hovered = False
            self._island_pinned = False
            self._cancel_island_hover_timer()
            self._last_island_subagent_count = 0
            if hasattr(self, "island_indicator"):
                self.island_indicator.set_phase("none", visible=False)
            if was_visible:
                if animate and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion():
                    token = self._island_fade_token + 1
                    self._island_fade_token = token

                    def _done():
                        if self._island_fade_token == token:
                            self.agent_island.orderOut_(None)
                            self._clear_island_rows()

                    M.fade_out_window(self.agent_island, duration=M.DUR_EXIT, on_complete=_done)
                else:
                    M.cancel_window_fade(self.agent_island)
                    self.agent_island.orderOut_(None)
                    self._clear_island_rows()
            else:
                self._clear_island_rows()

    def toggle_agent_island_expanded(self, expanded: bool | None = None, *, from_click: bool = False):
        sessions = self._island_sessions()
        if not sessions:
            return
        if from_click:
            if not self._island_expanded:
                self._island_pinned = True
                next_state = True
            elif not getattr(self, "_island_pinned", False):
                self._island_pinned = True
                return
            else:
                self._island_pinned = False
                next_state = False
        else:
            next_state = (not self._island_expanded) if expanded is None else bool(expanded)
            if not next_state:
                self._island_pinned = False
        if next_state == self._island_expanded:
            return
        self._island_expanded = next_state
        self.render_agent_island(animate=True)
        if next_state and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion():
            M.animate_spring_scale(
                M.ensure_layer(self.island_view), from_scale=0.96,
                anchor=(0.5, 0.0), key="motion.island-morph",
            )

    def _on_island_mouse_entered(self):
        self._island_hovered = True
        self._cancel_island_hover_timer()
        if not self._island_expanded and getattr(self, "_live_ui", False):
            self._island_hover_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                0.18, False, lambda _t: self._expand_if_still_hovered(),
            )

    def _expand_if_still_hovered(self):
        self._island_hover_timer = None
        if self._island_hovered and not self._island_expanded:
            self.toggle_agent_island_expanded(True)

    def _on_island_mouse_exited(self):
        self._island_hovered = False
        self._cancel_island_hover_timer()
        if self._island_expanded and not getattr(self, "_island_pinned", False):
            if getattr(self, "_live_ui", False):
                self._island_leave_timer = F.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                    ISLAND_LEAVE_GRACE_SEC, False, lambda _t: self._collapse_if_unpinned(),
                )
            else:
                self.toggle_agent_island_expanded(False)

    def _collapse_if_unpinned(self):
        self._island_leave_timer = None
        if not self._island_hovered and not getattr(self, "_island_pinned", False) and self._island_expanded:
            self.toggle_agent_island_expanded(False)

    def _cancel_island_hover_timer(self):
        for attr in ("_island_hover_timer", "_island_leave_timer"):
            timer = getattr(self, attr, None)
            if timer is not None:
                timer.invalidate()
                setattr(self, attr, None)

    def _island_screen_metrics(self, center_point: tuple[float, float] | None = None):
        screens = list(A.NSScreen.screens())
        if not screens:
            return None, 0.0, True
        primary = screens[0].frame()
        primary_top = float(primary.origin.y + primary.size.height)
        target_screen = None
        if center_point is not None:
            pt = F.NSMakePoint(center_point[0], center_point[1])
            for s in screens:
                if F.NSPointInRect(pt, s.frame()):
                    target_screen = s
                    break
        if target_screen is None:
            win_screen = self.agent_island.screen() if self.agent_island is not None else None
            target_screen = win_screen or A.NSScreen.mainScreen() or screens[0]
        is_primary = target_screen == screens[0]
        vis = target_screen.visibleFrame()
        return (float(vis.origin.x), float(vis.origin.y), float(vis.size.width), float(vis.size.height)), primary_top, is_primary

    def _on_island_drag(self, raw_x: float, raw_appkit_y: float):
        if self.agent_island is None:
            return
        frame = self.agent_island.frame()
        center = (raw_x + frame.size.width / 2.0, raw_appkit_y + frame.size.height / 2.0)
        vis_rect, primary_top, is_primary = self._island_screen_metrics(center_point=center)
        if vis_rect is None:
            self.agent_island.setFrameOrigin_(F.NSMakePoint(raw_x, raw_appkit_y))
            return
        compact_w = getattr(self, "_last_compact_width", ISLAND_COMPACT_MIN_WIDTH)
        prev_engaged = bool(getattr(self, "_island_snap_engaged", False))
        ev, dx, dy = evaluate_appkit_island_drag(
            raw_x, raw_appkit_y, frame.size.width, frame.size.height, compact_w,
            vis_rect, primary_top, was_engaged=prev_engaged, is_primary=is_primary,
        )
        self._island_snap_engaged = ev.engaged
        if ev.engaged != prev_engaged:
            self.apply_island_materials()
        self.agent_island.setFrameOrigin_(F.NSMakePoint(dx, dy))

    def snap_island_to_top_center(self):
        was_engaged = bool(getattr(self, "_island_snap_engaged", False))
        self._island_snap_engaged = False
        if was_engaged:
            self.apply_island_materials()
        self.agent_preferences = replace(self.agent_preferences, island_x=None, island_y=None)
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass
        if self.agent_island is not None:
            screens = list(A.NSScreen.screens())
            if screens:
                primary = screens[0].frame()
                primary_top = float(primary.origin.y + primary.size.height)
                pvis = screens[0].visibleFrame()
                vis_rect = (float(pvis.origin.x), float(pvis.origin.y), float(pvis.size.width), float(pvis.size.height))
                frame = self.agent_island.frame()
                work_area = appkit_to_top_left_work_area(*vis_rect, primary_top)
                dock_x, dock_top_y = clamp_island_position(
                    round(vis_rect[0] + (vis_rect[2] - frame.size.width) / 2.0),
                    work_area[1] + round(ISLAND_TOP_OFFSET),
                    round(frame.size.width), round(frame.size.height), work_area,
                )
                target = rect(dock_x, round(primary_top - dock_top_y - frame.size.height),
                              frame.size.width, frame.size.height)
                self._animate_island_frame(target, animate=True)

    def save_island_position(self):
        if self.agent_island is None:
            return
        frame = self.agent_island.frame()
        compact_w = getattr(self, "_last_compact_width", ISLAND_COMPACT_MIN_WIDTH)
        centered = bool(getattr(self, "_island_expanded", False) or frame.size.height > ISLAND_COMPACT_HEIGHT + 1.0)
        engaged = bool(getattr(self, "_island_snap_engaged", False))
        self._island_snap_engaged = False
        if engaged:
            self.apply_island_materials()
        center = (frame.origin.x + frame.size.width / 2.0, frame.origin.y + frame.size.height / 2.0)
        vis_rect, primary_top, is_primary = self._island_screen_metrics(center_point=center)
        if vis_rect is not None:
            pref_x, pref_y, win_x, win_y = resolve_appkit_island_drop(
                frame.origin.x, frame.origin.y, frame.size.width, frame.size.height,
                compact_w, ISLAND_COMPACT_HEIGHT, vis_rect, primary_top,
                engaged=engaged, centered_anchor=centered, is_primary=is_primary,
            )
            self.agent_island.setFrameOrigin_(F.NSMakePoint(win_x, win_y))
        elif centered:
            pref_x = round(frame.origin.x + (frame.size.width - compact_w) / 2.0)
            pref_y = round(frame.origin.y + frame.size.height - ISLAND_COMPACT_HEIGHT)
        else:
            pref_x = round(frame.origin.x)
            pref_y = round(frame.origin.y)
        self.agent_preferences = replace(
            self.agent_preferences,
            island_x=pref_x,
            island_y=pref_y,
        )
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass

    def toggle_agent_island_pref(self):
        self.agent_preferences = replace(
            self.agent_preferences,
            show_floating_island=not self.agent_preferences.show_floating_island,
        )
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass
        if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
            self.agent_monitor.update_preferences(self.agent_preferences)
        self.render_agent_island(animate=True)

    def open_details_from_island(self):
        self.toggle_agent_island_expanded(False)
        self.show_details()

    def hide_agent_island_pref(self):
        if self.agent_preferences.show_floating_island:
            self.toggle_agent_island_pref()
