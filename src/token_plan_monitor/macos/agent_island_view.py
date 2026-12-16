"""NSPanel, 4-layer GPU notch shell view, pill buttons, and context menu for macOS Dynamic Island.

Strictly obeys the macOS shell's zero-``drawRect_`` / zero-``NSBezierPath`` rule:
every silhouette, ambient shadow, rim highlight, and content mask is driven by
``Quartz.CAShapeLayer`` and ``Quartz.CGPath*``.
"""
from __future__ import annotations

import AppKit as A
import Foundation as F
import Quartz
from objc import python_method, super

from . import motion as M
from . import theme as T
from .agent_island_notch import (
    IslandShapeSpec,
    build_notch_cgpath,
    screen_display_key,
)
from .widgets import FlippedView, rect, text_label

_WHITE_FG = A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.94)


class AgentIslandPanel(A.NSPanel):
    """Non-activating top-bezel panel that never steals key focus or clamps below menu bar."""

    def canBecomeKeyWindow(self):
        return False

    def acceptsFirstResponder(self):
        return False

    def constrainFrameRect_toScreen_(self, frameRect, screen):
        return frameRect


class AgentIslandPillButton(A.NSButton):
    """Transparent NSButton over a dark-on-black pill SurfaceView with hover feedback."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setBordered_(False)
        self.setTitle_("")
        if hasattr(self, "setTransparent_"):
            self.setTransparent_(True)
        self._tracking_area = None
        w = max(24.0, float(frame.size.width))
        h = max(18.0, float(frame.size.height))
        self._pill_bg = T.surface(
            self, 0.0, 0.0, w, h,
            fill="slot", corner="pill", border="hairline", border_width=0.5, behind=False,
        )
        self._pill_label = text_label(
            self, "", 6.0, max(1.0, (h - 14.0) * 0.5), max(12.0, w - 12.0),
            size=11.0, bold=False, color=_WHITE_FG,
        )
        self._pill_label.setAlignment_(A.NSTextAlignmentCenter)
        self._pill_label.setMaximumNumberOfLines_(1)
        self._pill_label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        return self

    def isFlipped(self):
        return True

    def setTitle_(self, title):
        super().setTitle_(title or "")
        if getattr(self, "_pill_label", None) is not None:
            self._pill_label.setStringValue_(title or "")

    def setFont_(self, font):
        super().setFont_(font)
        if getattr(self, "_pill_label", None) is not None and font is not None:
            self._pill_label.setFont_(font)

    def setFrame_(self, frame):
        super().setFrame_(frame)
        self._sync_pill_children(frame.size.width, frame.size.height)

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        self._sync_pill_children(size.width, size.height)

    @python_method
    def _sync_pill_children(self, w: float, h: float) -> None:
        bg = getattr(self, "_pill_bg", None)
        lbl = getattr(self, "_pill_label", None)
        w = max(24.0, float(w))
        h = max(18.0, float(h))
        if bg is not None:
            bg.setFrame_(rect(0.0, 0.0, w, h))
        if lbl is not None:
            lbl.setFrame_(rect(6.0, max(1.0, (h - 14.0) * 0.5 - 0.5), max(12.0, w - 12.0), 14.0))

    def updateTrackingAreas(self):
        if getattr(self, "_tracking_area", None) is not None:
            self.removeTrackingArea_(self._tracking_area)
        opts = (
            A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingActiveAlways
            | A.NSTrackingInVisibleRect
        )
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None,
        )
        self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        bg = getattr(self, "_pill_bg", None)
        if bg is not None:
            bg.fill = "slot-active"
            bg.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        bg = getattr(self, "_pill_bg", None)
        if bg is not None:
            bg.fill = "slot"
            bg.setNeedsDisplay_(True)


def _make_island_menu_item(title: str, command: str | None, owner, *, checked: bool | None = None, menu_item_cls=None, on_state=1, off_state=0):
    cls = menu_item_cls or A.NSMenuItem
    item = cls.alloc().initWithTitle_action_keyEquivalent_(
        title, "menuAction:" if command is not None else None, "",
    )
    if command is not None:
        item.setTarget_(getattr(owner, "actions", None))
        item.setRepresentedObject_(command)
    if checked is not None:
        item.setState_(on_state if checked else off_state)
    return item


def populate_island_display_submenu(display_menu, owner, *, menu_item_cls=None, on_state=1, off_state=0) -> None:
    """Populate a display-selection submenu shared by the island context menu and status menu."""
    cls = menu_item_cls or A.NSMenuItem
    entries = owner._island_screen_menu_entries() if hasattr(owner, "_island_screen_menu_entries") else []
    any_selected = any(sel for _, _, sel in entries)
    display_menu.addItem_(_make_island_menu_item(
        "自动（优先刘海屏）", "island-display:auto", owner,
        checked=not any_selected, menu_item_cls=cls, on_state=on_state, off_state=off_state,
    ))
    if entries:
        display_menu.addItem_(cls.separatorItem())
        for key, label, selected in entries:
            display_menu.addItem_(_make_island_menu_item(
                label, f"island-display:{key}", owner,
                checked=selected, menu_item_cls=cls, on_state=on_state, off_state=off_state,
            ))


class AgentIslandView(A.NSView):
    """Fixed-overscan root view hosting 4 GPU CAShapeLayers and masked ``content_view``."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._active_island_rect = F.NSMakeRect(0.0, 0.0, 0.0, 0.0)
        self._has_notch_shape = False
        self._last_shape_spec = None
        self._island_tracking_area = None
        self._press_point = None

        black_cg = A.NSColor.blackColor().CGColor()
        white_cg = A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 1.0).CGColor()
        bounds = self.bounds()

        self._shadow_layer = Quartz.CAShapeLayer.layer()
        self._shadow_layer.setFrame_(bounds)
        self._shadow_layer.setFillColor_(black_cg)
        self._shadow_layer.setShadowColor_(black_cg)
        self._shadow_layer.setShadowRadius_(18.0)
        self._shadow_layer.setShadowOffset_(F.NSMakeSize(0.0, 6.0))
        self._shadow_layer.setShadowOpacity_(0.0)
        self.layer().addSublayer_(self._shadow_layer)

        self._shell_layer = Quartz.CAShapeLayer.layer()
        self._shell_layer.setFrame_(bounds)
        self._shell_layer.setFillColor_(black_cg)
        self.layer().addSublayer_(self._shell_layer)

        self._rim_layer = Quartz.CAShapeLayer.layer()
        self._rim_layer.setFrame_(bounds)
        self._rim_layer.setFillColor_(T.CLEAR.CGColor())
        self._rim_layer.setStrokeColor_(white_cg)
        self._rim_layer.setLineWidth_(0.5)
        self._rim_layer.setOpacity_(0.0)
        self.layer().addSublayer_(self._rim_layer)

        self._content_mask_layer = Quartz.CAShapeLayer.layer()
        self._content_mask_layer.setFrame_(bounds)
        self._content_mask_layer.setFillColor_(black_cg)

        self.content_view = FlippedView.alloc().initWithFrame_(bounds)
        self.content_view.setWantsLayer_(True)
        self.content_view.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        self.content_view.layer().setMask_(self._content_mask_layer)
        self.addSubview_(self.content_view)
        return self

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def setFrame_(self, frame):
        super().setFrame_(frame)
        self._sync_layer_bounds()

    def setFrameSize_(self, size):
        super().setFrameSize_(size)
        self._sync_layer_bounds()

    @python_method
    def _sync_layer_bounds(self) -> None:
        bounds = self.bounds()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            for layer_name in ("_shadow_layer", "_shell_layer", "_rim_layer", "_content_mask_layer"):
                lyr = getattr(self, layer_name, None)
                if lyr is not None:
                    lyr.setFrame_(bounds)
        finally:
            Quartz.CATransaction.commit()
        cv = getattr(self, "content_view", None)
        if cv is not None:
            cv.setFrame_(bounds)

    @python_method
    def apply_notch_shape(
        self,
        spec: IslandShapeSpec,
        *,
        animate: bool = True,
        spring: tuple[float, float, float] | None = None,
        contrast_boost: bool = False,
    ) -> float:
        """Apply GPU silhouette path, ambient shadow, open-top rim, and content mask."""
        self._has_notch_shape = True
        self._last_shape_spec = spec
        if spec.height > 0.01:
            r_top = max(0.0, min(spec.r_top, spec.height * 0.5, spec.width * 0.25))
            self._active_island_rect = F.NSMakeRect(
                spec.cx - spec.width * 0.5 - r_top,
                0.0,
                spec.width + 2.0 * r_top,
                spec.height,
            )
        else:
            self._active_island_rect = F.NSMakeRect(spec.cx, 0.0, 0.0, 0.0)
        self.updateTrackingAreas()

        closed_path = build_notch_cgpath(spec, closed=True)
        rim_path = build_notch_cgpath(spec, closed=False)
        use_spring = spring or M.ISLAND_SPRING_EXPAND

        s1 = M.animate_notch_path(
            self._shell_layer, closed_path,
            key_path="path", key="motion.island-shell-path", spring=use_spring, animate=animate,
        )
        M.animate_notch_path(
            self._content_mask_layer, closed_path,
            key_path="path", key="motion.island-mask-path", spring=use_spring, animate=animate,
        )
        M.animate_notch_path(
            self._rim_layer, rim_path,
            key_path="path", key="motion.island-rim-path", spring=use_spring, animate=animate,
        )
        M.animate_notch_path(
            self._shadow_layer, closed_path,
            key_path="path", key="motion.island-shadow-shape", spring=use_spring, animate=animate,
        )
        s2 = M.animate_notch_path(
            self._shadow_layer, closed_path,
            key_path="shadowPath", key="motion.island-shadow-path", spring=use_spring, animate=animate,
        )

        target_rim = min(0.28, float(spec.rim_opacity) * (1.8 if contrast_boost else 1.0))
        target_shadow = float(spec.shadow_opacity)
        prev_rim = float(self._rim_layer.opacity()) if hasattr(self._rim_layer, "opacity") else target_rim
        prev_shadow = float(self._shadow_layer.shadowOpacity()) if hasattr(self._shadow_layer, "shadowOpacity") else target_shadow

        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._rim_layer.setOpacity_(target_rim)
            self._shadow_layer.setShadowOpacity_(target_shadow)
        finally:
            Quartz.CATransaction.commit()

        if animate and not M.prefers_reduced_motion():
            if abs(target_rim - prev_rim) > 0.01:
                M.animate_scalar(
                    self._rim_layer, "opacity", prev_rim, target_rim,
                    M.DUR_STANDARD, M.curve_enter(), key="motion.island-rim-op",
                )
            if abs(target_shadow - prev_shadow) > 0.01:
                M.animate_scalar(
                    self._shadow_layer, "shadowOpacity", prev_shadow, target_shadow,
                    M.DUR_STANDARD, M.curve_enter(), key="motion.island-shadow-op",
                )
        return max(s1, s2)

    def updateTrackingAreas(self):
        if getattr(self, "_island_tracking_area", None) is not None:
            self.removeTrackingArea_(self._island_tracking_area)
            self._island_tracking_area = None
        active = getattr(self, "_active_island_rect", None)
        if active is not None and active.size.width > 0.0 and active.size.height > 0.0:
            self._island_tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                active,
                A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways,
                self,
                None,
            )
            self.addTrackingArea_(self._island_tracking_area)
        super().updateTrackingAreas()

    def hitTest_(self, point):
        if not F.NSPointInRect(point, self.frame()):
            return None
        local_point = self.convertPoint_fromView_(point, self.superview())
        active = getattr(self, "_active_island_rect", None)
        if getattr(self, "_has_notch_shape", False) and active is not None:
            if active.size.width <= 0.0 or active.size.height <= 0.0:
                return None
            if not F.NSPointInRect(local_point, active):
                return None
        cv = getattr(self, "content_view", None)
        if cv is not None:
            for child in reversed(list(cv.subviews())):
                if isinstance(child, A.NSButton) and not child.isHidden():
                    if F.NSPointInRect(local_point, child.frame()):
                        return child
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
            self.rightMouseDown_(event)
            return
        self._press_point = self.convertPoint_fromView_(event.locationInWindow(), None)

    def mouseUp_(self, event):
        owner = getattr(self, "owner", None)
        if owner is None or getattr(self, "_press_point", None) is None:
            return
        self._press_point = None
        local = self.convertPoint_fromView_(event.locationInWindow(), None)
        active = getattr(self, "_active_island_rect", None)
        if getattr(self, "_has_notch_shape", False) and active is not None:
            if not F.NSPointInRect(local, active):
                return
        owner.toggle_agent_island_expanded(from_click=True)

    def rightMouseDown_(self, event):
        owner = getattr(self, "owner", None)
        if owner is None:
            return
        owner._island_menu_open = True
        try:
            menu = owner.make_menu(include_details=True)
            on_state = getattr(A, "NSControlStateValueOn", 1)
            off_state = getattr(A, "NSControlStateValueOff", 0)
            prefs = getattr(owner, "agent_preferences", None)
            follow_space = bool(getattr(prefs, "island_follow_active_space", True))
            hide_fs = bool(getattr(prefs, "island_hide_in_fullscreen", False))

            display_menu = A.NSMenu.alloc().initWithTitle_("显示屏幕")
            populate_island_display_submenu(
                display_menu, owner, menu_item_cls=A.NSMenuItem, on_state=on_state, off_state=off_state,
            )
            display_root = _make_island_menu_item("显示屏幕", None, owner, menu_item_cls=A.NSMenuItem)
            display_root.setSubmenu_(display_menu)

            follow_item = _make_island_menu_item(
                "切换桌面时跟随显示", "island-follow-space", owner,
                checked=follow_space, menu_item_cls=A.NSMenuItem, on_state=on_state, off_state=off_state,
            )
            fs_item = _make_island_menu_item(
                "全屏时自动隐藏", "island-hide-fullscreen", owner,
                checked=hide_fs, menu_item_cls=A.NSMenuItem, on_state=on_state, off_state=off_state,
            )
            cfg_item = _make_island_menu_item("Agent 监控设置…", "open-agents-settings", owner, menu_item_cls=A.NSMenuItem)

            menu.insertItem_atIndex_(A.NSMenuItem.separatorItem(), 0)
            menu.insertItem_atIndex_(cfg_item, 0)
            menu.insertItem_atIndex_(fs_item, 0)
            menu.insertItem_atIndex_(follow_item, 0)
            menu.insertItem_atIndex_(display_root, 0)

            A.NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)
        finally:
            owner._island_menu_open = False
            if hasattr(owner, "poll_island_hover_state"):
                owner.poll_island_hover_state()
