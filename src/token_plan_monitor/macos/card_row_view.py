"""Shared interactive stacked card row base view for macOS desktop card."""
from __future__ import annotations

import AppKit as A
import Foundation as F
from objc import python_method, super

from . import motion as M
from . import theme as T
from .controls import install_tracking_area


class InteractiveCardRowView(T.SurfaceView):
    """Base clickable/draggable compact card row with shared tracking & gesture handling."""

    is_interactive_control = True

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "slot"
        self.corner = T.RADIUS_BENTO
        self.border_width = 0.0
        self.setWantsLayer_(True)
        self._tracking_area = None
        self._pressed = False
        self._dragging = False
        self._press_point = None
        self._press_event = None
        return self

    @python_method
    def _is_row_activatable(self) -> bool:
        return False

    @python_method
    def _activate_row(self) -> None:
        pass

    def acceptsFirstResponder(self):
        return self._is_row_activatable()

    def acceptsFirstMouse_(self, event):
        return True

    def hitTest_(self, point):
        if self.isHidden() or not F.NSPointInRect(point, self.frame()):
            return None
        return self

    def updateTrackingAreas(self):
        install_tracking_area(self)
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
        if F.NSPointInRect(point, self.bounds()) and self._is_row_activatable():
            self._activate_row()

    def keyDown_(self, event):
        if event.characters() in (" ", "\r", "\x03") and self._is_row_activatable():
            self._activate_row()
            return
        super().keyDown_(event)
