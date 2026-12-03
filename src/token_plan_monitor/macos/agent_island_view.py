"""NSObject/NSView/NSPanel subclasses for the macOS floating Agent Island."""
from __future__ import annotations

import AppKit as A
import Foundation as F
from objc import super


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
