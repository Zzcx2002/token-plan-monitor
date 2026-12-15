"""NSObject/NSView/NSPanel subclasses for the macOS floating Agent Island."""
from __future__ import annotations

import AppKit as A
import Foundation as F
from objc import super

from ..core.island_snap import (
    evaluate_top_center_snap,
    resolve_dropped_position,
)


def appkit_to_top_left_work_area(
    vis_x: float, vis_y: float, vis_w: float, vis_h: float, primary_top: float,
) -> tuple[int, int, int, int]:
    """Convert AppKit visibleFrame (bottom-left origin) into top-left work_area tuple."""
    return (
        round(vis_x),
        round(primary_top - (vis_y + vis_h)),
        round(vis_x + vis_w),
        round(primary_top - vis_y),
    )


def evaluate_appkit_island_drag(
    raw_x: float,
    raw_appkit_y: float,
    w: float,
    h: float,
    compact_w: float,
    vis_rect: tuple[float, float, float, float],
    primary_top: float,
    *,
    was_engaged: bool,
    is_primary: bool = True,
):
    """Evaluate magnetic top-center snap in AppKit coordinates."""
    work_area = appkit_to_top_left_work_area(*vis_rect, primary_top)
    raw_top_y = round(primary_top - (raw_appkit_y + h))
    ev = evaluate_top_center_snap(
        round(raw_x), raw_top_y, round(w), round(h), round(compact_w),
        work_area, 1.0, was_engaged=was_engaged, is_primary=is_primary,
    )
    display_appkit_y = round(primary_top - ev.display_y - h)
    return ev, float(ev.display_x), float(display_appkit_y)


def resolve_appkit_island_drop(
    x: float,
    appkit_y: float,
    w: float,
    h: float,
    compact_w: float,
    compact_h: float,
    vis_rect: tuple[float, float, float, float],
    primary_top: float,
    *,
    engaged: bool,
    centered_anchor: bool,
    is_primary: bool = True,
) -> tuple[int | None, int | None, int, int]:
    """Resolve dropped island position in AppKit coords; returns (pref_x, pref_y, win_x, win_y)."""
    work_area = appkit_to_top_left_work_area(*vis_rect, primary_top)
    if engaged:
        ev = evaluate_top_center_snap(
            round(x), round(primary_top - (appkit_y + h)),
            round(w), round(h), round(compact_w),
            work_area, 1.0, was_engaged=True, is_primary=is_primary,
        )
        win_appkit_y = round(primary_top - ev.dock_y - h)
        if is_primary:
            return None, None, ev.dock_x, win_appkit_y
        compact_appkit_y = round(primary_top - ev.dock_y - (compact_h if centered_anchor else h))
        return ev.compact_dock_x, compact_appkit_y, ev.dock_x, win_appkit_y
    top_y = round(primary_top - (appkit_y + h))
    cx, cy, compact_x, _, _ = resolve_dropped_position(
        round(x), top_y, round(w), round(h), round(compact_w), round(compact_h),
        work_area, centered_anchor=centered_anchor,
    )
    win_appkit_y = round(primary_top - cy - h)
    compact_appkit_y = round(primary_top - cy - (compact_h if centered_anchor else h))
    return compact_x, compact_appkit_y, cx, win_appkit_y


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
        mods = event.modifierFlags() if hasattr(event, "modifierFlags") else 0
        if mods & A.NSEventModifierFlagControl:
            self._press_point = None
            self._origin = None
            self._dragged = False
            self.rightMouseDown_(event)
            return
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
        owner = getattr(self, "owner", None)
        if owner is not None and hasattr(owner, "_on_island_drag"):
            owner._on_island_drag(self._origin.x + dx, self._origin.y + dy)
        else:
            self.window().setFrameOrigin_(F.NSMakePoint(self._origin.x + dx, self._origin.y + dy))

    def mouseUp_(self, event):
        owner = getattr(self, "owner", None)
        if owner is None:
            return
        if getattr(self, "_dragged", False):
            owner.save_island_position()
        else:
            owner.toggle_agent_island_expanded(from_click=True)

    def rightMouseDown_(self, event):
        owner = getattr(self, "owner", None)
        if owner is not None:
            menu = owner.make_menu(include_details=True)
            snap_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "吸附到顶部中央", "menuAction:", "",
            )
            snap_item.setTarget_(owner.actions)
            snap_item.setRepresentedObject_("island-snap-top-center")
            cfg_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "Agent 监控设置…", "menuAction:", "",
            )
            cfg_item.setTarget_(owner.actions)
            cfg_item.setRepresentedObject_("open-agents-settings")
            menu.insertItem_atIndex_(A.NSMenuItem.separatorItem(), 0)
            menu.insertItem_atIndex_(cfg_item, 0)
            menu.insertItem_atIndex_(snap_item, 0)
            A.NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)
