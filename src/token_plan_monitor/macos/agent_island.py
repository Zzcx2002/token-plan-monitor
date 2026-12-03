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

import AppKit as A
import Foundation as F
from objc import super

from ..agent_presentation import (
    PHASE_LABELS,
    PHASE_TONE_ROLES,
    SOURCE_LABELS,
    agent_accessibility_summary,
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    subagent_display_role,
    visible_hud_sessions,
)
from . import motion as M
from . import theme as T
from .agent_widgets import (
    PhaseIndicatorView,
    SubagentBadgeView,
    SubagentBranchRailView,
    measure_label_size,
)
from .layout import clamp_card
from .widgets import SECONDARY, FlippedView, button, rect, text_label

ISLAND_COMPACT_HEIGHT = 32.0
ISLAND_COMPACT_MIN_WIDTH = 168.0
ISLAND_COMPACT_MAX_WIDTH = 332.0
ISLAND_EXPANDED_WIDTH = 344.0
ISLAND_TOP_OFFSET = 8.0
ISLAND_MAX_ROWS = 6


class AgentIslandPanel(A.NSPanel):
    def canBecomeKeyWindow(self):
        return False

    def acceptsFirstResponder(self):
        return False


class AgentIslandView(A.NSView):
    """Flipped root view inside AgentIslandPanel handling hover, click, and drag."""

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def updateTrackingAreas(self):
        if getattr(self, "_island_tracking_area", None) is not None:
            self.removeTrackingArea_(self._island_tracking_area)
        self._island_tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect,
            self,
            None,
        )
        self.addTrackingArea_(self._island_tracking_area)
        super().updateTrackingAreas()

    def hitTest_(self, point):
        if not F.NSPointInRect(point, self.frame()):
            return None
        local_point = self.convertPoint_fromView_(point, self.superview())
        for child in reversed(list(self.subviews())):
            if isinstance(child, A.NSButton) and not child.isHidden():
                if F.NSPointInRect(local_point, child.frame()):
                    return child
        return self

    def mouseEntered_(self, event):
        owner = getattr(self, "owner", None)
        if owner is not None:
            owner._on_island_mouse_entered()

    def mouseExited_(self, event):
        owner = getattr(self, "owner", None)
        if owner is not None:
            owner._on_island_mouse_exited()

    def mouseDown_(self, event):
        self._press_point = A.NSEvent.mouseLocation()
        self._origin = self.window().frame().origin
        self._dragged = False

    def mouseDragged_(self, event):
        if getattr(self, "_press_point", None) is None or getattr(self, "_origin", None) is None:
            return
        point = A.NSEvent.mouseLocation()
        dx = point.x - self._press_point.x
        dy = point.y - self._press_point.y
        if not self._dragged and dx * dx + dy * dy < 16:
            return
        self._dragged = True
        self.window().setFrameOrigin_(F.NSMakePoint(self._origin.x + dx, self._origin.y + dy))

    def mouseUp_(self, event):
        owner = getattr(self, "owner", None)
        if owner is None:
            return
        if getattr(self, "_dragged", False):
            owner.save_island_position()
        else:
            owner.toggle_agent_island_expanded()

    def rightMouseDown_(self, event):
        owner = getattr(self, "owner", None)
        if owner is not None:
            A.NSMenu.popUpContextMenu_withEvent_forView_(
                owner.make_menu(include_details=True), event, self,
            )


def _plan_island_rows(groups, max_rows: int = ISLAND_MAX_ROWS):
    """Allocate expanded island row budget across parent groups and their subagents."""
    if not groups:
        return [], 0
    selected_groups = list(groups[:max_rows])
    remaining = max_rows - len(selected_groups)
    sub_alloc = [0] * len(selected_groups)
    while remaining > 0:
        progressed = False
        for idx, grp in enumerate(selected_groups):
            if grp.parent is not None and sub_alloc[idx] < len(grp.subagents):
                sub_alloc[idx] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            break

    rows = []
    for idx, grp in enumerate(selected_groups):
        if grp.parent is not None:
            rows.append(("parent", grp, grp.parent, False))
            subs = grp.subagents[: sub_alloc[idx]]
            for s_idx, sub in enumerate(subs):
                rows.append(("sub", grp, sub, s_idx < len(subs) - 1))
        else:
            rows.append(("orphan", grp, grp.subagents[0], False))

    total_sessions = sum((1 if g.parent is not None else 0) + len(g.subagents) for g in groups)
    shown_sessions = sum(1 for r in rows)
    return rows, max(0, total_sessions - shown_sessions)


class AgentIslandMixin:
    def create_agent_island(self):
        self._island_expanded = False
        self._island_hovered = False
        self._island_hover_timer = None
        self._island_fade_token = 0
        self._island_rows_views = []
        self._island_row_indicators = []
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
        self.island_view.owner = self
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
            self.island_view, "打开详情", 12, 0, 86, self.actions, "details",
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
        captured = []

        def _capture():
            bg = T.ISLAND_SURFACE if reduced else T.CLEAR
            captured.append((bg.CGColor(), T.ISLAND_BORDER.CGColor()))

        self.island_effect.effectiveAppearance().performAsCurrentDrawingAppearance_(_capture)
        layer = self.island_effect.layer()
        layer.setBackgroundColor_(captured[0][0])
        layer.setBorderColor_(captured[0][1])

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

    @staticmethod
    def _island_row_meta(session) -> tuple[str, str, object]:
        phase_text = PHASE_LABELS.get(session.phase, session.phase)
        tone_role = PHASE_TONE_ROLES.get(session.phase, "muted")
        fg = SECONDARY if tone_role == "muted" else T.tone(tone_role)
        right_lbl_text = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
        if not right_lbl_text:
            right_lbl_text = SOURCE_LABELS.get(session.source, "")
        return phase_text, right_lbl_text, fg

    def _render_island_parent_row(self, ry: float, row_w: float, grp, session, *, visible: bool) -> float:
        phase_text, right_lbl_text, fg = self._island_row_meta(session)
        row_card = T.surface(
            self.island_rows_container, 0, ry, row_w, 28.0,
            fill="well-inset", corner=8, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(8, 7, 14, 14))
        ind.set_phase(session.phase, visible=visible, animate=False)
        row_card.addSubview_(ind)
        self._island_row_indicators.append(ind)

        title_lbl = text_label(row_card, session.label, 27, 5, 118, size=11.5, bold=True)
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        right_x = 148.0
        if grp.subagents:
            sub_badge = SubagentBadgeView.alloc().initWithFrame_(rect(0, 5, 32, 18))
            bw = sub_badge.set_count(len(grp.subagents), animate=False)
            title_w = min(118.0, max(40.0, measure_label_size(title_lbl, pad_x=4.0)[0]))
            title_lbl.setFrame_(rect(27.0, 5.0, title_w, 18.0))
            badge_x = 27.0 + title_w + 4.0
            sub_badge.setFrame_(rect(badge_x, 5.0, bw, 18.0))
            row_card.addSubview_(sub_badge)
            right_x = badge_x + bw + 6.0

        meta_lbl = text_label(
            row_card,
            f"{phase_text}" + (f" · {right_lbl_text}" if right_lbl_text else ""),
            right_x, 6.0, max(40.0, row_w - right_x - 8.0), size=10.5,
            color=fg, numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        self._island_rows_views.append(row_card)
        return ry + 32.0

    def _render_island_subagent_row(
        self, ry: float, row_w: float, session, *,
        has_more_siblings: bool, visible: bool, animate_delay: float | None,
    ) -> float:
        phase_text, right_lbl_text, _ = self._island_row_meta(session)
        row_wrap = FlippedView.alloc().initWithFrame_(rect(0, ry - 2.0, row_w, 26.0))
        row_wrap.setWantsLayer_(True)
        self.island_rows_container.addSubview_(row_wrap)

        rail = SubagentBranchRailView.alloc().initWithFrame_(rect(6.0, 0.0, 16.0, 26.0))
        rail.configure(has_more_siblings=has_more_siblings, elbow_y=13.0)
        row_wrap.addSubview_(rail)

        sub_card = T.surface(
            row_wrap, 22.0, 2.0, row_w - 22.0, 22.0,
            fill="subagent-tint" if session.phase != "waiting_approval" else "warning-tint",
            corner=6, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(6, 5, 12, 12))
        ind.set_phase(session.phase, visible=visible, animate=False, is_subagent=True)
        sub_card.addSubview_(ind)
        self._island_row_indicators.append(ind)

        role_badge = SubagentBadgeView.alloc().initWithFrame_(rect(21, 2.5, 80, 17))
        rw = role_badge.set_role(subagent_display_role(session), max_width=104.0)
        role_badge.setFrame_(rect(21.0, 2.5, rw, 17.0))
        sub_card.addSubview_(role_badge)

        detail_part = session.detail if (session.detail and session.detail != phase_text) else phase_text
        right_txt = f"{detail_part} · {right_lbl_text}" if right_lbl_text else detail_part
        mx = 21.0 + rw + 6.0
        meta_lbl = text_label(
            sub_card, right_txt, mx, 3.5, max(36.0, sub_card.frame().size.width - mx - 6.0),
            size=10.0,
            color=T.tone("warning") if session.phase == "waiting_approval" else SECONDARY,
            numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        if animate_delay is not None:
            M.animate_branch_row_enter(row_wrap.layer(), rail._rail_layer, delay=animate_delay)

        self._island_rows_views.append(row_wrap)
        return ry + 26.0

    def _render_island_orphan_row(self, ry: float, row_w: float, session, *, visible: bool) -> float:
        phase_text, right_lbl_text, fg = self._island_row_meta(session)
        row_card = T.surface(
            self.island_rows_container, 0, ry, row_w, 28.0,
            fill="subagent-tint" if session.phase != "waiting_approval" else "warning-tint",
            corner=8, behind=False,
        )
        ind = PhaseIndicatorView.alloc().initWithFrame_(rect(8, 7, 14, 14))
        ind.set_phase(session.phase, visible=visible, animate=False, is_subagent=True)
        row_card.addSubview_(ind)
        self._island_row_indicators.append(ind)

        title_lbl = text_label(
            row_card, f"{session.label} ↳ {subagent_display_role(session)}",
            27, 5, 146, size=11.0, bold=True,
            color=T.tone("warning") if session.phase == "waiting_approval" else T.tone("subagent"),
        )
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        meta_lbl = text_label(
            row_card,
            f"{phase_text}" + (f" · {right_lbl_text}" if right_lbl_text else ""),
            174.0, 6.0, max(40.0, row_w - 182.0), size=10.5,
            color=fg, numeric=True,
        )
        meta_lbl.setAlignment_(A.NSTextAlignmentRight)
        meta_lbl.setMaximumNumberOfLines_(1)
        self._island_rows_views.append(row_card)
        return ry + 32.0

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
                ry = self._render_island_orphan_row(ry, row_w, session, visible=visible)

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

    def _position_agent_island(self, width: float, height: float, *, animate: bool = False):
        if self.agent_island is None:
            return
        screens = [
            (s.visibleFrame().origin.x, s.visibleFrame().origin.y,
             s.visibleFrame().size.width, s.visibleFrame().size.height)
            for s in A.NSScreen.screens()
        ]
        if not screens:
            return
        main = A.NSScreen.mainScreen()
        vis = main.visibleFrame() if main is not None else F.NSMakeRect(*screens[0])
        prefs = self.agent_preferences

        current = self.agent_island.frame()
        if current.size.width > 0 and self.agent_island.isVisible():
            center_x = current.origin.x + current.size.width / 2.0
            top_y = current.origin.y + current.size.height
            raw_x = round(center_x - width / 2.0)
            raw_y = round(top_y - height)
        elif prefs.island_x is not None and prefs.island_y is not None:
            raw_x = prefs.island_x
            raw_y = prefs.island_y
        else:
            raw_x = round(vis.origin.x + (vis.size.width - width) / 2.0)
            raw_y = round(vis.origin.y + vis.size.height - height - ISLAND_TOP_OFFSET)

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
        if (animate and self.agent_island.isVisible()
                and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion()):
            self.agent_island.setFrame_display_animate_(target, True, True)
        else:
            self.agent_island.setFrame_display_(target, True)

    def render_agent_island(self, *, animate: bool = True):
        if not hasattr(self, "agent_island") or self.agent_island is None:
            return
        sessions = self._island_sessions()
        if not sessions:
            self._island_expanded = False
            self.sync_agent_island_visibility(animate=animate)
            return

        width, height = self._compute_island_geometry(sessions)
        self._position_agent_island(width, height, animate=animate)
        self._layout_island_contents(width, height, sessions, visible=True)
        self.island_view.setAccessibilityLabel_(agent_accessibility_summary(self.agent_snapshot))
        self.apply_island_materials()
        self.sync_agent_island_visibility(animate=animate)

    def refresh_agent_island_clock(self):
        if (getattr(self, "agent_island", None) is None
                or not self.agent_island.isVisible()):
            return
        sessions = self._island_sessions()
        if not sessions:
            return
        info = island_headline_info(
            self.agent_snapshot, include_idle=self.agent_preferences.island_show_idle,
        )
        if info.elapsed and not self.island_elapsed.isHidden():
            self.island_elapsed.setStringValue_(info.elapsed)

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
            self._cancel_island_hover_timer()
            self._last_island_subagent_count = 0
            if hasattr(self, "island_indicator"):
                self.island_indicator.set_phase("none", visible=False)
            self._clear_island_rows()
            if was_visible:
                if animate and getattr(self, "_live_ui", False) and not M.prefers_reduced_motion():
                    token = self._island_fade_token + 1
                    self._island_fade_token = token

                    def _done():
                        if self._island_fade_token == token:
                            self.agent_island.orderOut_(None)

                    M.fade_out_window(self.agent_island, duration=M.DUR_EXIT, on_complete=_done)
                else:
                    M.cancel_window_fade(self.agent_island)
                    self.agent_island.orderOut_(None)

    def toggle_agent_island_expanded(self, expanded: bool | None = None):
        sessions = self._island_sessions()
        if not sessions:
            return
        next_state = (not self._island_expanded) if expanded is None else bool(expanded)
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
        if self._island_expanded:
            self.toggle_agent_island_expanded(False)

    def _cancel_island_hover_timer(self):
        timer = getattr(self, "_island_hover_timer", None)
        if timer is not None:
            timer.invalidate()
            self._island_hover_timer = None

    def save_island_position(self):
        if self.agent_island is None:
            return
        frame = self.agent_island.frame()
        compact_w = getattr(self, "_last_compact_width", ISLAND_COMPACT_MIN_WIDTH)
        if getattr(self, "_island_expanded", False) or frame.size.height > ISLAND_COMPACT_HEIGHT + 1.0:
            compact_x = round(frame.origin.x + (frame.size.width - compact_w) / 2.0)
            compact_y = round(frame.origin.y + frame.size.height - ISLAND_COMPACT_HEIGHT)
        else:
            compact_x = round(frame.origin.x)
            compact_y = round(frame.origin.y)
        self.agent_preferences = replace(
            self.agent_preferences,
            island_x=compact_x,
            island_y=compact_y,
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

    def hide_agent_island_pref(self):
        if self.agent_preferences.show_floating_island:
            self.toggle_agent_island_pref()
