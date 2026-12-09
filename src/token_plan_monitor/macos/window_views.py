"""Custom AppKit window and desktop card view subclasses for macOS."""
from __future__ import annotations

import time

import AppKit as A
import Foundation as F
from objc import super

from .controls import CardRefreshButton, FlippedView, _rect
from .layout import resize_card_frame


class CardPanel(A.NSPanel):
    def canBecomeKeyWindow(self):
        return True

    def cancelOperation_(self, sender):
        self.owner.hide_card()


class DetailsWindow(A.NSWindow):
    def cancelOperation_(self, sender):
        self.performClose_(sender)

    def performKeyEquivalent_(self, event):
        flags = event.modifierFlags() & A.NSDeviceIndependentModifierFlagsMask
        if flags == A.NSEventModifierFlagCommand:
            chars = str(event.charactersIgnoringModifiers() or "")
            owner = getattr(self, "owner", None)
            if chars == "1" and owner is not None and hasattr(owner, "set_view_mode"):
                owner.set_view_mode("plan", animate=False)
                return True
            if chars == "2" and owner is not None and hasattr(owner, "set_view_mode"):
                owner.set_view_mode("metered", animate=False)
                return True
        return super().performKeyEquivalent_(event)


def load_persisted_window_size(storage, name: str, width: float, height: float, min_h: float) -> tuple[float, float]:
    """Load saved window size from storage, clamped to minimum dimensions."""
    saved = storage.load_window_size(name)
    if saved is None:
        return float(width), float(height)
    return max(float(width), saved[0]), max(float(min_h), saved[1])


def persist_window_geometry(storage, window, mapping: tuple[tuple[str, object], ...]) -> None:
    """Persist content size of ``window`` if it matches any entry in ``mapping``."""
    if window is None:
        return
    for key, win in mapping:
        if win is not None and window == win:
            size = win.contentView().bounds().size if win.contentView() is not None else win.frame().size
            try:
                storage.save_window_size(key, (round(size.width, 1), round(size.height, 1)))
            except Exception:
                pass
            return


def cleanup_macos_windows_and_observers(ui) -> None:
    """Remove notification observers, clear delegates/owner cycles, and hide windows."""
    F.NSNotificationCenter.defaultCenter().removeObserver_(ui.actions)
    A.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(ui.actions)
    A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(ui.actions)
    for window in (ui.details, ui.settings, ui.card, ui.history, ui.agent_island):
        if window:
            window.setDelegate_(None)
            window.orderOut_(None)
    for obj in (
        ui.actions, ui.card, getattr(ui, "card_view", None),
        ui.details, getattr(ui, "island_view", None),
    ):
        if obj is not None and hasattr(obj, "owner"):
            obj.owner = None
    if ui.status_item:
        A.NSStatusBar.systemStatusBar().removeStatusItem_(ui.status_item)
        ui.status_item = None


class CardView(FlippedView):
    resize_margin = 8

    def updateTrackingAreas(self):
        if getattr(self, "_card_tracking_area", None) is not None:
            self.removeTrackingArea_(self._card_tracking_area)
        self._card_tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(),
            A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect,
            self,
            None,
        )
        self.addTrackingArea_(self._card_tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if getattr(self, "owner", None) is not None and hasattr(self.owner, "set_card_hovered"):
            self.owner.set_card_hovered(True)

    def mouseExited_(self, event):
        if getattr(self, "owner", None) is not None and hasattr(self.owner, "set_card_hovered"):
            self.owner.set_card_hovered(False)

    def hitTest_(self, point):
        # Buttons stay interactive, including while disabled; labels remain draggable.
        if not F.NSPointInRect(point, self.frame()):
            return None
        local_point = self.convertPoint_fromView_(point, self.superview())
        for child in reversed(list(self.subviews())):
            if child.isHidden():
                continue
            if isinstance(child, A.NSButton):
                hit_frame = child.hitFrame() if isinstance(child, CardRefreshButton) else child.frame()
                if F.NSPointInRect(local_point, hit_frame):
                    return child
            elif getattr(child, "is_interactive_control", False):
                if F.NSPointInRect(local_point, child.frame()):
                    hit = child.hitTest_(local_point)
                    return hit if hit is not None else child
            elif getattr(child, "is_agent_strip", False):
                if not self._edges_at(local_point) and F.NSPointInRect(local_point, child.frame()):
                    hit = child.hitTest_(local_point)
                    return hit if hit is not None else child
        return self

    def acceptsFirstMouse_(self, event):
        return True

    def _mouse_location(self):
        return A.NSEvent.mouseLocation()

    def resizeSubviewsWithOldSize_(self, old_size):
        super().resizeSubviewsWithOldSize_(old_size)
        self.owner.layout_card()

    def _edges_at(self, point):
        size = self.bounds().size
        edges = set()
        if point.x <= self.resize_margin:
            edges.add("left")
        elif point.x >= size.width - self.resize_margin:
            edges.add("right")
        if point.y <= self.resize_margin:
            edges.add("top")
        elif point.y >= size.height - self.resize_margin:
            edges.add("bottom")
        return frozenset(edges)

    def resetCursorRects(self):
        super().resetCursorRects()
        size = self.bounds().size
        margin = self.resize_margin
        horizontal_height = max(0, size.height - margin * 2)
        vertical_width = max(0, size.width - margin * 2)
        self.addCursorRect_cursor_(_rect(0, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(_rect(size.width - margin, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(_rect(margin, 0, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        self.addCursorRect_cursor_(_rect(margin, size.height - margin, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        for corner in (
            _rect(0, 0, margin, margin),
            _rect(size.width - margin, 0, margin, margin),
            _rect(0, size.height - margin, margin, margin),
            _rect(size.width - margin, size.height - margin, margin, margin),
        ):
            self.addCursorRect_cursor_(corner, A.NSCursor.crosshairCursor())

    def mouseDown_(self, event):
        self.context_click = bool(event.modifierFlags() & A.NSEventModifierFlagControl)
        if self.context_click:
            self.rightMouseDown_(event)
            return
        self.press = self._mouse_location()
        frame = self.window().frame()
        self.origin = frame.origin
        self.initial_frame = (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        self.resize_edges = self._edges_at(point)
        self.dragged = False

    def mouseDragged_(self, event):
        if getattr(self, "context_click", False):
            return
        point = self._mouse_location()
        dx, dy = point.x - self.press.x, point.y - self.press.y
        if not self.dragged and dx * dx + dy * dy < 16:
            return
        self.dragged = True
        if self.resize_edges:
            native_screen = self.window().screen()
            screen = None
            if native_screen is not None:
                visible = native_screen.visibleFrame()
                screen = (visible.origin.x, visible.origin.y, visible.size.width, visible.size.height)
            frame = resize_card_frame(self.initial_frame, dx, dy, self.resize_edges, screen,
                                      min_height=self.owner.card_min_height)
            self.window().setFrame_display_(_rect(*frame), True)
        else:
            self.window().setFrameOrigin_(F.NSMakePoint(self.origin.x + dx, self.origin.y + dy))

    def mouseUp_(self, event):
        if getattr(self, "context_click", False):
            return
        if getattr(self, "dragged", False):
            self.owner.clamp_and_save_card()
        elif getattr(self, "owner", None) is not None:
            point = self.convertPoint_fromView_(event.locationInWindow(), None)
            if F.NSPointInRect(point, self.bounds()):
                has_metered = bool(
                    getattr(self.owner, "metered_state", None) and self.owner.metered_state.accounts
                )
                if (
                    getattr(self.owner, "view_mode", "plan") != "metered"
                    and self.owner.state.status == "unconfigured"
                    and not has_metered
                ):
                    self.owner.open_settings()
                else:
                    self.owner.show_details()
        self.resize_edges = frozenset()

    def rightMouseDown_(self, event):
        A.NSMenu.popUpContextMenu_withEvent_forView_(self.owner.make_menu(include_details=True), event, self)

    def otherMouseDown_(self, event):
        self.rightMouseDown_(event)

    def scrollWheel_(self, event):
        owner = getattr(self, "owner", None)
        if (
            owner is not None
            and getattr(owner, "view_mode", "plan") == "plan"
            and getattr(getattr(owner, "multi_state", None), "has_multiple", False)
            and hasattr(owner, "cycle_plan_target")
        ):
            delta = float(event.scrollingDeltaY() or event.deltaY() or 0.0)
            if abs(delta) < 0.01:
                delta = float(event.scrollingDeltaX() or event.deltaX() or 0.0)
            if abs(delta) >= 0.5:
                now = time.monotonic()
                if now - getattr(self, "_last_wheel_switch", 0.0) >= 0.18:
                    self._last_wheel_switch = now
                    owner.cycle_plan_target(1 if delta < 0 else -1)
                return
        super().scrollWheel_(event)
