"""Custom interactive AppKit control subclasses for macOS."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz  # registers CGColor / CALayer bridge metadata
from objc import python_method, super

from . import motion as M
from . import theme as T


def _rect(x, y, w, h):
    return F.NSMakeRect(x, y, w, h)


def install_tracking_area(
    view,
    options=None,
    *,
    attr: str = "_tracking_area",
    enabled: bool = True,
):
    """Replace an ``NSTrackingArea`` stored at ``attr`` on ``view``."""
    old = getattr(view, attr, None)
    if old is not None:
        view.removeTrackingArea_(old)
        setattr(view, attr, None)
    if not enabled:
        return None
    opts = (
        A.NSTrackingMouseEnteredAndExited
        | A.NSTrackingActiveAlways
        | A.NSTrackingInVisibleRect
        if options is None
        else options
    )
    area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
        view.bounds(), opts, view, None
    )
    view.addTrackingArea_(area)
    setattr(view, attr, area)
    return area


class FlippedView(A.NSView):
    def isFlipped(self):
        return True


class StatusPill(T.SurfaceView):
    """Compact semantic status capsule with dot + text."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.fill = "neutral-tint"
        self.corner = "pill"
        self.setWantsLayer_(True)
        self._dot = T.surface(self, 8, 7, 6, 6, fill="neutral-dot", corner="pill", behind=False)
        self._dot.setAccessibilityElement_(False)
        self._label = A.NSTextField.labelWithString_("")
        self._label.setFont_(T.sized_font(11, "semibold"))
        self._label.setTextColor_(T.tone("info"))
        self._label.setFrame_(_rect(18, 2, 60, 16))
        self.addSubview_(self._label)
        self._tone = "neutral"
        self._pending_colors = None
        return self

    @python_method
    def set_status(self, text, tone_role="ok"):
        animate = (
            self._tone != tone_role
            and self.window() is not None
            and not M.prefers_reduced_motion()
        )
        if animate:
            self._pending_colors = (
                self.layer().backgroundColor(),
                self._dot.layer().backgroundColor(),
            )
        pill_role = "info" if tone_role == "info" else tone_role
        self.fill = f"{pill_role}-tint" if pill_role in ("ok", "warning", "error", "info", "waiting", "subagent", "neutral") else "well-inset"
        self._dot.fill = f"{pill_role}-dot" if pill_role in ("ok", "warning", "error", "info", "waiting", "subagent", "neutral") else "seam"
        self._tone = tone_role
        self._label.setStringValue_(text)
        fg = T.SECONDARY if tone_role == "muted" else (T.tone("info") if tone_role == "neutral" else T.tone(tone_role))
        self._label.setTextColor_(fg)
        measured = self._label.intrinsicContentSize()
        cell_w = self._label.cell().cellSizeForBounds_(_rect(0, 0, 10000, 10000)).width
        text_w = max(1.0, measured.width + 2.0, cell_w + 1.0)
        total_w = 8 + 6 + 5 + text_w + 9
        height = 20
        self.setFrameSize_(F.NSMakeSize(total_w, height))
        self._dot.setFrame_(_rect(8, (height - 6) / 2, 6, 6))
        self._label.setFrame_(_rect(19, (height - measured.height) / 2 - 0.5, text_w, measured.height))
        self._dot.setNeedsDisplay_(True)
        self.setNeedsDisplay_(True)
        return total_w

    def updateLayer(self):
        super().updateLayer()
        pending = getattr(self, "_pending_colors", None)
        if pending:
            self._pending_colors = None
            old_bg, old_dot = pending
            self._dot.updateLayer()
            M.animate_color(self.layer(), "backgroundColor", old_bg, self.layer().backgroundColor(),
                            M.DUR_COLOR, key="motion.pill-bg")
            M.animate_color(self._dot.layer(), "backgroundColor", old_dot, self._dot.layer().backgroundColor(),
                            M.DUR_COLOR, key="motion.pill-dot")

    @python_method
    def set_pulsing(self, active: bool) -> None:
        M.set_pulse_animation(self._dot.layer(), active)

    @property
    def text_color(self):
        return self._label.textColor()

    @property
    def string_value(self):
        return self._label.stringValue()


class FieldWell(T.SurfaceView):
    """The rounded well behind a borderless field. It owns the focus cue.

    A borderless field has no bezel to light up, and the stock focus ring only
    exists on a key window on a real display -- it is invisible to
    ``cacheDisplayInRect`` (the v0.1.0 baseline captured none either, so nothing
    here is being given up). The ring therefore lives on the well, appears
    exactly while its field is first responder and nowhere else, which is the
    same rule macOS uses, and is assertable by the smoke run.

    Neither editing notifications nor the field's own responder callbacks can
    drive this: ``NSControlTextDidBeginEditing`` never fires for a programmatic
    ``makeFirstResponder_`` (which is how the form focuses a field on open and
    after every validation failure), and a text field never sees
    ``resignFirstResponder`` because the *shared field editor* is the first
    responder, not the field -- a version wired that way measured three wells
    lit at once. So ``MonitorUI.refresh_field_focus`` compares each field's
    editor against the window's first responder, and requires the window to be
    key: AppKit leaves the editor in place when focus moves to another app, and
    a bright ring on an inactive window is not how macOS draws focus.
    """

    focused = False
    _animate_focus = False

    def mouseDown_(self, event):
        # Only padding reaches the well. AppKit handles clicks and selection
        # inside the text field itself.
        if self.field.isEnabled():
            self.window().makeFirstResponder_(self.field)

    def resetCursorRects(self):
        if self.field.isEnabled():
            self.addCursorRect_cursor_(self.bounds(), A.NSCursor.IBeamCursor())

    @python_method
    def set_focused(self, focused):
        if self.focused != focused:
            self.focused = focused
            self._animate_focus = (self.window() is not None and not M.prefers_reduced_motion())
            self.setNeedsDisplay_(True)

    @python_method
    def shake(self):
        M.animate_shake(self.layer())

    def updateLayer(self):
        layer = self.layer()
        old_width = layer.borderWidth()
        old_color = layer.borderColor()
        T.SurfaceView.updateLayer(self)
        layer.setBorderWidth_(2.0 if self.focused else 0.5)
        layer.setBorderColor_((T.ACCENT if self.focused else T.FIELD_OUTLINE).CGColor())
        if self._animate_focus:
            self._animate_focus = False
            M.animate_scalar(layer, "borderWidth", old_width, layer.borderWidth(),
                             M.DUR_FAST, M.curve_enter(), key="motion.focus-width")
            M.animate_color(layer, "borderColor", old_color, layer.borderColor(),
                            M.DUR_FAST, key="motion.focus-color")


class FocusButton(A.NSButton):
    def acceptsFirstResponder(self):
        return True

    def needsPanelToBecomeKey(self):
        return True

    def keyDown_(self, event):
        if event.charactersIgnoringModifiers() in ("\r", " "):
            self.performClick_(None)
        else:
            super().keyDown_(event)

    def mouseDown_(self, event):
        if not self.isEnabled() or self.isTransparent() or M.prefers_reduced_motion():
            super().mouseDown_(event)
            return
        layer = M.ensure_layer(self)
        M.set_anchor_preserving_frame(layer, 0.5, 0.5)
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            layer.setTransform_(Quartz.CATransform3DMakeScale(0.97, 0.97, 1.0))
        finally:
            Quartz.CATransaction.commit()
        try:
            super().mouseDown_(event)
        finally:
            Quartz.CATransaction.begin()
            Quartz.CATransaction.setDisableActions_(True)
            try:
                layer.setTransform_(Quartz.CATransform3DIdentity)
            finally:
                Quartz.CATransaction.commit()
            M.animate_scale_release(layer, 0.97)


class AccentButton(FocusButton):
    """Primary CTA pill rendered via CALayer so accent fill + white text render reliably."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setBordered_(False)
        self.setWantsLayer_(True)
        self._hovered = False
        self._tracking_area = None
        self._animate_hover = False
        return self

    def wantsUpdateLayer(self):
        return True

    def updateTrackingAreas(self):
        install_tracking_area(
            self,
            A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingActiveInKeyWindow
            | A.NSTrackingInVisibleRect,
        )
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if self.isEnabled() and not getattr(self, "_hovered", False):
            self._hovered = True
            self._animate_hover = not M.prefers_reduced_motion()
            self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        if getattr(self, "_hovered", False):
            self._hovered = False
            self._animate_hover = not M.prefers_reduced_motion()
            self.setNeedsDisplay_(True)

    def updateLayer(self):
        super().updateLayer()
        layer = self.layer()
        old_bg = layer.backgroundColor()
        if not self.isEnabled():
            color = T.PRIMARY_BTN_DISABLED
        elif getattr(self, "_hovered", False):
            color = T.PRIMARY_BTN_HOVER
        else:
            color = T.PRIMARY_BTN
        layer.setBackgroundColor_(color.CGColor())
        layer.setCornerRadius_(7.0)
        layer.setCornerCurve_(T.CORNER_CURVE)
        if getattr(self, "_animate_hover", False):
            self._animate_hover = False
            M.animate_color(layer, "backgroundColor", old_bg, layer.backgroundColor(),
                            M.DUR_PRESS, key="motion.accent-hover")

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    def setEnabled_(self, enabled):
        if not enabled:
            self._hovered = False
        super().setEnabled_(enabled)
        self._apply_accent_title()
        self.setNeedsDisplay_(True)

    def setTitle_(self, title):
        super().setTitle_(title)
        self._apply_accent_title()

    def setFont_(self, font):
        super().setFont_(font)
        self._apply_accent_title()

    def _apply_accent_title(self):
        title = self.title() or ""
        style = A.NSMutableParagraphStyle.alloc().init()
        style.setAlignment_(A.NSTextAlignmentCenter)
        alpha = 1.0 if self.isEnabled() else 0.72
        fg = A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, alpha)
        font = self.font() or T.sized_font(13, "semibold")
        attr = F.NSAttributedString.alloc().initWithString_attributes_(title, {
            A.NSFontAttributeName: font,
            A.NSForegroundColorAttributeName: fg,
            A.NSParagraphStyleAttributeName: style,
        })
        self.setAttributedTitle_(attr)


class KeyboardSegments(A.NSSegmentedControl):
    def acceptsFirstResponder(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        self.setNeedsDisplay_(True)

    def keyDown_(self, event):
        key = event.charactersIgnoringModifiers()
        if key not in (A.NSLeftArrowFunctionKey, A.NSRightArrowFunctionKey):
            super().keyDown_(event)
            return
        step = -1 if key == A.NSLeftArrowFunctionKey else 1
        index = max(0, min(self.segmentCount() - 1, self.selectedSegment() + step))
        self.setSelectedSegment_(index)
        self.sendAction_to_(self.action(), self.target())


class CardRefreshButton(FocusButton):
    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setBordered_(False)
        self.setWantsLayer_(True)
        self._desired_image_position = A.NSImageOnly
        self._spinning = False
        self._spin_view = None
        self._hovered = False
        self._revealed = True
        self._tracking_area = None
        self._animate_hover = False
        self.setContentTintColor_(T.SECONDARY)
        return self

    def wantsUpdateLayer(self):
        return True

    def updateTrackingAreas(self):
        install_tracking_area(self)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if self.isEnabled() and not getattr(self, "_hovered", False):
            self._hovered = True
            self._animate_hover = not M.prefers_reduced_motion()
            self.setContentTintColor_(T.TEXT)
            self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        if getattr(self, "_hovered", False):
            self._hovered = False
            self._animate_hover = not M.prefers_reduced_motion()
            self.setContentTintColor_(T.SECONDARY)
            self.setNeedsDisplay_(True)

    def becomeFirstResponder(self):
        accepted = super().becomeFirstResponder()
        if accepted:
            parent = self.superview()
            owner = getattr(parent, "owner", None) if parent is not None else None
            if owner is not None and hasattr(owner, "card_ctrl"):
                owner.card_ctrl.update_refresh_visibility(animate=True)
        return accepted

    def resignFirstResponder(self):
        resigned = super().resignFirstResponder()
        if resigned:
            parent = self.superview()
            owner = getattr(parent, "owner", None) if parent is not None else None
            if owner is not None and hasattr(owner, "card_ctrl"):
                owner.card_ctrl.update_refresh_visibility(animate=True)
        return resigned

    def updateLayer(self):
        super().updateLayer()
        layer = self.layer()
        old_bg = layer.backgroundColor()
        has_title = bool(self.title())
        layer.setCornerCurve_(T.CORNER_CURVE)
        layer.setCornerRadius_(8.0 if has_title else self.bounds().size.height / 2.0)
        if getattr(self, "_hovered", False):
            bg = T.HOVER_PILL
        elif has_title:
            bg = T.WELL_INSET
        else:
            bg = T.CLEAR
        layer.setBackgroundColor_(bg.CGColor())
        if getattr(self, "_animate_hover", False):
            self._animate_hover = False
            M.animate_color(layer, "backgroundColor", old_bg, layer.backgroundColor(),
                            M.DUR_FAST, key="motion.refresh-hover")

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()

    @python_method
    def set_revealed(self, revealed: bool, *, animate: bool = True) -> None:
        target = 1.0 if revealed else 0.0
        old_alpha = float(self.alphaValue())
        if abs(old_alpha - target) < 1e-4 and getattr(self, "_revealed", True) == bool(revealed):
            return
        self._revealed = bool(revealed)
        self.setAlphaValue_(target)
        if animate and self.window() is not None and not M.prefers_reduced_motion():
            M.animate_scalar(self.layer(), "opacity", old_alpha, target,
                             M.DUR_FAST, M.curve_enter(), key="motion.card-hover")

    def setImagePosition_(self, position):
        self._desired_image_position = position
        if getattr(self, "_spinning", False):
            super().setImagePosition_(A.NSNoImage)
        else:
            super().setImagePosition_(position)

    def setImage_(self, image):
        super().setImage_(image)
        spin_view = getattr(self, "_spin_view", None)
        if spin_view is not None:
            spin_view.setImage_(image)

    def setFrame_(self, frame):
        super().setFrame_(frame)
        self._layout_spin_view()
        tip = self.toolTip() if hasattr(self, "toolTip") else None
        if tip:
            self.setToolTip_(None)
            self.setToolTip_(tip)

    @python_method
    def _layout_spin_view(self):
        spin_view = getattr(self, "_spin_view", None)
        if spin_view is None:
            return
        bounds = self.bounds()
        image = self.image()
        icon_size = image.size() if image is not None else F.NSMakeSize(14, 14)
        w = max(12.0, icon_size.width)
        h = max(12.0, icon_size.height)
        spin_view.setFrame_(_rect((bounds.size.width - w) / 2.0, (bounds.size.height - h) / 2.0, w, h))

    @python_method
    def set_refreshing(self, refreshing: bool, *, visible: bool = True) -> None:
        can_spin = (
            bool(refreshing)
            and bool(visible)
            and getattr(self, "_desired_image_position", self.imagePosition()) == A.NSImageOnly
            and self.image() is not None
            and not M.prefers_reduced_motion()
        )
        if can_spin:
            if getattr(self, "_spin_view", None) is None:
                spin_view = A.NSImageView.alloc().initWithFrame_(_rect(0, 0, 14, 14))
                spin_view.setImageScaling_(A.NSImageScaleProportionallyDown)
                spin_view.setWantsLayer_(True)
                spin_view.setAccessibilityElement_(False)
                self.addSubview_(spin_view)
                self._spin_view = spin_view
            self._spin_view.setImage_(self.image())
            self._spin_view.setContentTintColor_(T.SECONDARY)
            self._layout_spin_view()
            self._spin_view.setHidden_(False)
            self._spinning = True
            super().setImagePosition_(A.NSNoImage)
            M.set_spin_animation(self._spin_view.layer(), True)
            return
        self._spinning = False
        spin_view = getattr(self, "_spin_view", None)
        if spin_view is not None:
            M.set_spin_animation(spin_view.layer(), False)
            spin_view.setHidden_(True)
        super().setImagePosition_(getattr(self, "_desired_image_position", A.NSImageOnly))

    def hitFrame(self):
        return self.frame()

    def toolTip(self):
        return getattr(self, "_compact_tool_tip", None)

    def setToolTip_(self, text):
        self._compact_tool_tip = text
        self.removeAllToolTips()
        if text:
            self.addToolTipRect_owner_userData_(self.bounds(), self, None)

    def view_stringForToolTip_point_userData_(self, view, tag, point, user_data):
        return self._compact_tool_tip


def init_drag_state(view) -> None:
    view._pressed = view._dragging = False
    view._press_point = view._press_event = None


def drag_mouse_down(view, event) -> bool:
    mods = event.modifierFlags() if hasattr(event, "modifierFlags") else 0
    if mods & A.NSEventModifierFlagControl:
        init_drag_state(view)
        return True
    view._pressed, view._dragging = True, False
    view._press_event = event
    view._press_point = view.convertPoint_fromView_(event.locationInWindow(), None)
    return False


def drag_mouse_dragged(view, event) -> bool:
    if not getattr(view, "_pressed", False):
        return False
    parent = view.superview()
    if not getattr(view, "_dragging", False):
        pt = view.convertPoint_fromView_(event.locationInWindow(), None)
        ppt = getattr(view, "_press_point", None)
        if ppt is not None and (pt.x - ppt.x) ** 2 + (pt.y - ppt.y) ** 2 < 25.0:
            return True
        view._dragging = True
        if parent is not None:
            parent.mouseDown_(getattr(view, "_press_event", None) or event)
    if parent is not None:
        parent.mouseDragged_(event)
    return True


def drag_mouse_up(view, event, on_click) -> bool:
    pressed, dragging, ppt = getattr(view, "_pressed", False), getattr(view, "_dragging", False), getattr(view, "_press_point", None)
    init_drag_state(view)
    if not pressed:
        return False
    parent = view.superview()
    if dragging:
        if parent is not None:
            parent.mouseUp_(event)
        return True
    pt = view.convertPoint_fromView_(event.locationInWindow(), None)
    if (ppt is None or (pt.x - ppt.x) ** 2 + (pt.y - ppt.y) ** 2 < 25.0) and F.NSPointInRect(pt, view.bounds()) and callable(on_click):
        on_click()
    return True
