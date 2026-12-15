"""Screen metrics, magnetic top-center snap indicator, and drag/drop helpers for Agent Island."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import Foundation as F

from ..core.island_snap import clamp_island_position
from . import motion as M
from . import theme as T
from .agent_island_view import (
    AgentIslandPanel,
    appkit_to_top_left_work_area,
    evaluate_appkit_island_drag,
    resolve_appkit_island_drop,
)
from .widgets import rect

ISLAND_COMPACT_HEIGHT = 32.0
ISLAND_COMPACT_MIN_WIDTH = 168.0
ISLAND_COMPACT_MAX_WIDTH = 332.0
ISLAND_EXPANDED_WIDTH = 344.0
ISLAND_TOP_OFFSET = 8.0


class AgentIslandSnapMixin:
    """Mixin providing multi-screen metrics, snap bar indicator, and drag/drop positioning."""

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
            win_screen = self._ui.agent_island.screen() if self._ui.agent_island is not None else None
            target_screen = win_screen or A.NSScreen.mainScreen() or screens[0]
        is_primary = target_screen == screens[0]
        vis = target_screen.visibleFrame()
        return (
            (float(vis.origin.x), float(vis.origin.y), float(vis.size.width), float(vis.size.height)),
            primary_top,
            is_primary,
        )

    def _show_snap_indicator(self, vis_rect: tuple[float, float, float, float], primary_top: float) -> None:
        panel = getattr(self._ui, "_island_snap_bar", None)
        bar_w, bar_h = 92.0, 6.0
        if panel is None:
            panel = AgentIslandPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                rect(0.0, 0.0, bar_w, bar_h),
                A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
                A.NSBackingStoreBuffered,
                False,
            )
            panel.setReleasedWhenClosed_(False)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(A.NSColor.clearColor())
            panel.setHasShadow_(False)
            panel.setHidesOnDeactivate_(False)
            panel.setIgnoresMouseEvents_(True)
            panel.setLevel_(A.NSFloatingWindowLevel + 1)
            panel.setCollectionBehavior_(
                A.NSWindowCollectionBehaviorMoveToActiveSpace
                | A.NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            pill = T.SurfaceView.alloc().initWithFrame_(rect(0.0, 0.0, bar_w, bar_h))
            pill.fill = "info-dot"
            pill.corner = "pill"
            panel.setContentView_(pill)
            self._ui._island_snap_bar = panel
        work_area = appkit_to_top_left_work_area(*vis_rect, primary_top)
        bx = round(vis_rect[0] + (vis_rect[2] - bar_w) / 2.0)
        by = round(primary_top - (work_area[1] + 2.0) - bar_h)
        M.cancel_window_fade(panel)
        panel.setFrame_display_(rect(bx, by, bar_w, bar_h), True)
        panel.setAlphaValue_(1.0)
        panel.orderFrontRegardless()

    def _hide_snap_indicator(self, *, animate: bool = True) -> None:
        panel = getattr(self._ui, "_island_snap_bar", None)
        if panel is None or not panel.isVisible():
            return
        if animate and not M.prefers_reduced_motion():
            M.fade_out_window(panel, duration=0.12)
        else:
            M.cancel_window_fade(panel)
            panel.orderOut_(None)

    def _on_island_drag(self, raw_x: float, raw_appkit_y: float):
        if self._ui.agent_island is None:
            return
        frame = self._ui.agent_island.frame()
        center = (raw_x + frame.size.width / 2.0, raw_appkit_y + frame.size.height / 2.0)
        vis_rect, primary_top, is_primary = self._island_screen_metrics(center_point=center)
        if vis_rect is None:
            self._ui.agent_island.setFrameOrigin_(F.NSMakePoint(raw_x, raw_appkit_y))
            return
        compact_w = getattr(self._ui, "_last_compact_width", ISLAND_COMPACT_MIN_WIDTH)
        prev_engaged = bool(getattr(self._ui, "_island_snap_engaged", False))
        ev, dx, dy = evaluate_appkit_island_drag(
            raw_x, raw_appkit_y, frame.size.width, frame.size.height, compact_w,
            vis_rect, primary_top, was_engaged=prev_engaged, is_primary=is_primary,
        )
        self._ui._island_snap_engaged = ev.engaged
        if ev.engaged != prev_engaged:
            self.apply_island_materials()
            if ev.engaged:
                self._show_snap_indicator(vis_rect, primary_top)
            else:
                self._hide_snap_indicator(animate=True)
        self._ui.agent_island.setFrameOrigin_(F.NSMakePoint(dx, dy))

    def snap_island_to_top_center(self):
        was_engaged = bool(getattr(self._ui, "_island_snap_engaged", False))
        self._ui._island_snap_engaged = False
        self._hide_snap_indicator(animate=False)
        if was_engaged:
            self.apply_island_materials()
        self._ui.agent_preferences = replace(self._ui.agent_preferences, island_x=None, island_y=None)
        try:
            self._ui.storage.save_agent_preferences(self._ui.agent_preferences)
        except Exception:
            pass
        if self._ui.agent_island is not None:
            screens = list(A.NSScreen.screens())
            if screens:
                primary = screens[0].frame()
                primary_top = float(primary.origin.y + primary.size.height)
                pvis = screens[0].visibleFrame()
                vis_rect = (float(pvis.origin.x), float(pvis.origin.y), float(pvis.size.width), float(pvis.size.height))
                frame = self._ui.agent_island.frame()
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
        if self._ui.agent_island is None:
            return
        frame = self._ui.agent_island.frame()
        compact_w = getattr(self._ui, "_last_compact_width", ISLAND_COMPACT_MIN_WIDTH)
        centered = bool(getattr(self._ui, "_island_expanded", False) or frame.size.height > ISLAND_COMPACT_HEIGHT + 1.0)
        engaged = bool(getattr(self._ui, "_island_snap_engaged", False))
        self._ui._island_snap_engaged = False
        self._hide_snap_indicator(animate=True)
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
            self._ui.agent_island.setFrameOrigin_(F.NSMakePoint(win_x, win_y))
        elif centered:
            pref_x = round(frame.origin.x + (frame.size.width - compact_w) / 2.0)
            pref_y = round(frame.origin.y + frame.size.height - ISLAND_COMPACT_HEIGHT)
        else:
            pref_x = round(frame.origin.x)
            pref_y = round(frame.origin.y)
        self._ui.agent_preferences = replace(self._ui.agent_preferences, island_x=pref_x, island_y=pref_y)
        try:
            self._ui.storage.save_agent_preferences(self._ui.agent_preferences)
        except Exception:
            pass
