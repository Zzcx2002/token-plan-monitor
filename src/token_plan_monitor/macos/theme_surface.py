"""Retina backing-scale helpers and CALayer-backed SurfaceView for macOS AppKit."""
from __future__ import annotations

import logging
from typing import Any

import AppKit as A
import Foundation as F
from objc import super

logger = logging.getLogger(__name__)

_SURFACE_REGISTRY: dict[str, Any] = {}


def register_surface_palette(**palette: Any) -> None:
    """Register color tokens and tone lookups from ``macos.theme`` without creating an import cycle."""
    _SURFACE_REGISTRY.clear()
    _SURFACE_REGISTRY.update(palette)


def backing_scale(view) -> float:
    """Resolve backing scale factor for a view (2.0 default for Retina when detached)."""
    if view is not None:
        win = view.window() if hasattr(view, "window") else None
        if win is not None and hasattr(win, "backingScaleFactor"):
            try:
                scale = float(win.backingScaleFactor())
                if scale > 0:
                    return max(1.0, scale)
            except (AttributeError, TypeError, ValueError, RuntimeError):
                logger.debug("Failed to read window backingScaleFactor", exc_info=True)
    screen = A.NSScreen.mainScreen() if hasattr(A, "NSScreen") and hasattr(A.NSScreen, "mainScreen") else None
    if screen is not None and hasattr(screen, "backingScaleFactor"):
        try:
            scale = float(screen.backingScaleFactor())
            if scale > 0:
                return max(1.0, scale)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            logger.debug("Failed to read screen backingScaleFactor", exc_info=True)
    return 2.0


def apply_layer_scale(layer, scale: float) -> None:
    """Recursively apply ``contentsScale`` to a CALayer tree and its masks."""
    if layer is None:
        return
    resolved = max(1.0, float(scale))
    stack = [layer]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current is None:
            continue
        ident = id(current)
        if ident in seen:
            continue
        seen.add(ident)
        if hasattr(current, "setContentsScale_"):
            current.setContentsScale_(resolved)
        if hasattr(current, "mask"):
            mask = current.mask()
            if mask is not None:
                stack.append(mask)
        if hasattr(current, "sublayers"):
            subs = current.sublayers() or ()
            for sub in subs:
                stack.append(sub)


def _surface_fill_color(role):
    reg = _SURFACE_REGISTRY
    fills = reg.get("fills", {})
    if role in fills:
        return fills[role]
    if role and role.startswith("metered-"):
        sub = role[len("metered-"):]
        if sub.endswith("-tint"):
            return reg["metered_tint"](sub[:-5])
        if sub in reg["metered_tones"]:
            return reg["metered_tone"](sub)
    if role and role.endswith("-tint"):
        return reg["tone_tint"](role[:-5])
    if role and role.endswith("-dot"):
        return reg["tone_dot"](role[:-4])
    return reg["card"]


def _surface_border_color(role):
    reg = _SURFACE_REGISTRY
    borders = reg.get("borders", {})
    if role in borders:
        return borders[role]
    if role in reg.get("tones", ()) or role == "neutral":
        return reg["tone_dot"](role)
    return None


class SurfaceView(A.NSView):
    """A rounded panel: the inset-grouped / Bento card the shell draws with."""

    fill = "card"
    corner = None
    border_role = None
    border_width = 1.0

    def isFlipped(self):
        return True

    def wantsUpdateLayer(self):
        return True

    def updateLayer(self):
        layer = self.layer()
        color = _surface_fill_color(self.fill)
        layer.setBackgroundColor_(color.CGColor())
        if self.corner == "pill":
            radius = self.bounds().size.height / 2.0
        elif self.corner is not None:
            radius = self.corner
        else:
            radius = _SURFACE_REGISTRY["radii"].get(self.fill, _SURFACE_REGISTRY["radius_card"])
        layer.setCornerRadius_(radius)
        layer.setCornerCurve_(_SURFACE_REGISTRY["corner_curve"])
        border_color = _surface_border_color(self.border_role)
        if border_color is not None and self.border_width > 0:
            layer.setBorderWidth_(self.border_width)
            layer.setBorderColor_(border_color.CGColor())
        else:
            layer.setBorderWidth_(0.0)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        super().viewDidChangeEffectiveAppearance()


def surface(
    parent,
    x,
    y,
    width,
    height,
    fill="card",
    corner=None,
    behind=True,
    cls=None,
    border=None,
    border_width=1.0,
):
    """Add a surface panel at ``x, y``."""
    view = (cls or SurfaceView).alloc().initWithFrame_(F.NSMakeRect(x, y, width, height))
    view.setWantsLayer_(True)
    view.fill = fill
    view.corner = corner
    view.border_role = border
    view.border_width = border_width
    if behind:
        parent.addSubview_positioned_relativeTo_(view, A.NSWindowBelow, None)
    else:
        parent.addSubview_(view)
    return view
