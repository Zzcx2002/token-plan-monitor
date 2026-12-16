"""Pure hardware-notch geometry, CGPath construction, and fullscreen detection for macOS Dynamic Island.

Strictly obeys the macOS shell's zero-``drawRect_`` / zero-``NSBezierPath`` rule:
all silhouettes are emitted as ``Quartz.CGPath`` curves with invariant 9-segment
topology so ``CASpringAnimation(keyPath="path")`` morphs seamlessly across states.
"""
from __future__ import annotations

from dataclasses import dataclass

import Quartz

ISLAND_WINDOW_LEVEL_OFFSET = 3  # Above NSMainMenuWindowLevel (24) & NSStatusWindowLevel (25)
ISLAND_COMPACT_HEIGHT = 32.0
ISLAND_EXPANDED_MIN_WIDTH = 380.0
ISLAND_EXPANDED_MAX_WIDTH = 460.0

CANVAS_PAD_X = 36.0
CANVAS_PAD_BOTTOM = 36.0
CANVAS_MIN_HEIGHT = 340.0

NOTCH_WING_GAP = 4.0
NOTCH_WING_MIN_W = 72.0
NOTCH_WING_MAX_W = 132.0

COMPACT_NO_NOTCH_MIN_W = 184.0
COMPACT_NO_NOTCH_MAX_W = 344.0

WAKE_ZONE_NO_NOTCH_W = 168.0
WAKE_ZONE_NO_NOTCH_H = 8.0
WAKE_ZONE_NOTCH_PAD_X = 6.0

_KAPPA = 0.55228475
_SYSTEM_WINDOW_OWNERS = frozenset({
    "Window Server",
    "WindowManager",
    "Dock",
    "MenuBarAgent",
    "Finder",
    "Spotlight",
    "ControlCenter",
    "NotificationCenter",
    "SystemUIServer",
    "Wallpaper",
    "screencaptureui",
    "ScreenCapture",
    "loginwindow",
    "墙纸",
    "访达",
    "程序坞",
    "控制中心",
    "聚焦",
    "通知中心",
    "菜单栏代理",
    "桌面",
})


@dataclass(frozen=True)
class NotchScreenMetrics:
    """Normalized geometry and hardware notch metrics for a single NSScreen."""

    screen_name: str
    screen_id: int
    frame: tuple[float, float, float, float]
    visible_frame: tuple[float, float, float, float]
    has_notch: bool
    notch_width: float
    notch_height: float
    notch_center_x: float
    menu_bar_height: float
    aux_left_width: float
    aux_right_width: float


@dataclass(frozen=True)
class IslandShapeSpec:
    """Geometric parameters driving the 9-segment Dynamic Island silhouette."""

    cx: float
    width: float
    height: float
    r_top: float
    r_bot: float
    shadow_opacity: float
    rim_opacity: float


@dataclass(frozen=True)
class NotchLayoutPlan:
    """Complete layout plan for the overscan NSPanel and interior content views."""

    state: str  # "hidden" | "dormant" | "compact" | "expanded"
    has_notch: bool
    canvas_frame: tuple[float, float, float, float]
    shape: IslandShapeSpec
    active_local_rect: tuple[float, float, float, float]
    active_screen_rect: tuple[float, float, float, float]
    wake_screen_rect: tuple[float, float, float, float]
    left_wing_rect: tuple[float, float, float, float]
    right_wing_rect: tuple[float, float, float, float]
    body_x: float
    body_width: float
    body_height: float
    content_top_y: float
    notch_dead_x0: float
    notch_dead_x1: float


def screen_display_key(metrics: NotchScreenMetrics) -> str:
    """Return stable display key persisted in ``AgentPreferences.island_display``."""
    return f"{metrics.screen_id}:{metrics.screen_name}"


def _rect_tuple(rect_obj) -> tuple[float, float, float, float]:
    return (
        float(rect_obj.origin.x),
        float(rect_obj.origin.y),
        float(rect_obj.size.width),
        float(rect_obj.size.height),
    )


def extract_screen_metrics(screen) -> NotchScreenMetrics:
    """Extract frame, menu bar, and physical hardware notch metrics from an ``NSScreen``."""
    frame = _rect_tuple(screen.frame())
    visible_frame = _rect_tuple(screen.visibleFrame())
    fx, fy, fw, fh = frame
    _vx, vy, _vw, vh = visible_frame

    name = "Display"
    if hasattr(screen, "localizedName"):
        try:
            raw_name = screen.localizedName()
            if raw_name:
                name = str(raw_name)
        except Exception:
            pass

    screen_id = 0
    if hasattr(screen, "deviceDescription"):
        try:
            desc = screen.deviceDescription() or {}
            raw_id = desc.get("NSScreenNumber", 0)
            screen_id = int(raw_id) if raw_id is not None else 0
        except Exception:
            screen_id = 0

    top_inset = 0.0
    if hasattr(screen, "safeAreaInsets"):
        try:
            insets = screen.safeAreaInsets()
            top_inset = float(getattr(insets, "top", 0.0) or 0.0)
        except Exception:
            top_inset = 0.0

    aux_l = (0.0, 0.0, 0.0, 0.0)
    aux_r = (0.0, 0.0, 0.0, 0.0)
    if hasattr(screen, "auxiliaryTopLeftArea"):
        try:
            r = screen.auxiliaryTopLeftArea()
            if r is not None:
                aux_l = _rect_tuple(r)
        except Exception:
            pass
    if hasattr(screen, "auxiliaryTopRightArea"):
        try:
            r = screen.auxiliaryTopRightArea()
            if r is not None:
                aux_r = _rect_tuple(r)
        except Exception:
            pass

    notch_left = aux_l[0] + aux_l[2]
    notch_right = aux_r[0]
    raw_notch_w = notch_right - notch_left
    has_notch = (
        top_inset >= 16.0
        and aux_l[2] > 0.0
        and aux_r[2] > 0.0
        and 40.0 <= raw_notch_w <= fw * 0.5
    )

    menu_bar_h = max(0.0, (fy + fh) - (vy + vh))
    if has_notch:
        notch_w = raw_notch_w
        notch_h = top_inset
        notch_cx = (notch_left + notch_right) * 0.5
        aux_left_w = aux_l[2]
        aux_right_w = aux_r[2]
    else:
        notch_w = 0.0
        notch_h = max(28.0, min(36.0, menu_bar_h if menu_bar_h >= 20.0 else ISLAND_COMPACT_HEIGHT))
        notch_cx = fx + fw * 0.5
        aux_left_w = fw * 0.5
        aux_right_w = fw * 0.5

    return NotchScreenMetrics(
        screen_name=name,
        screen_id=screen_id,
        frame=frame,
        visible_frame=visible_frame,
        has_notch=has_notch,
        notch_width=notch_w,
        notch_height=notch_h,
        notch_center_x=notch_cx,
        menu_bar_height=menu_bar_h,
        aux_left_width=aux_left_w,
        aux_right_width=aux_right_w,
    )


def resolve_island_screen(
    screens_metrics: list[NotchScreenMetrics] | tuple[NotchScreenMetrics, ...],
    preferred_display: str | None,
) -> NotchScreenMetrics | None:
    """Resolve target screen: explicit key/name match, else auto-prefer notched display."""
    if not screens_metrics:
        return None
    if preferred_display:
        for m in screens_metrics:
            if screen_display_key(m) == preferred_display:
                return m
        # Fallback by display name when NSScreenNumber rotates after replug.
        pref_name = preferred_display.split(":", 1)[1] if ":" in preferred_display else preferred_display
        for m in screens_metrics:
            if m.screen_name == pref_name or m.screen_name == preferred_display:
                return m
    for m in screens_metrics:
        if m.has_notch:
            return m
    return screens_metrics[0]


def build_notch_cgpath(spec: IslandShapeSpec, *, closed: bool = True):
    """Build a top-flush Dynamic Island CGPath with concave top ears & invariant 9-segment topology.

    Coordinate system: flipped (``y=0`` at screen top edge, ``+y`` downward).
    """
    cx = float(spec.cx)
    w = max(0.0, float(spec.width))
    h = max(0.0, float(spec.height))
    if h <= 0.01:
        h = 0.0
        r_top = 0.0
        r_bot = 0.0
    else:
        r_top = max(0.0, min(float(spec.r_top), h * 0.5, w * 0.25))
        r_bot = max(0.0, min(float(spec.r_bot), h * 0.5, w * 0.5))

    x0 = cx - w * 0.5
    x1 = cx + w * 0.5
    k = _KAPPA
    path = Quartz.CGPathCreateMutable()

    # 1. Left concave top ear (tangent horizontal at top bezel, vertical down body edge)
    Quartz.CGPathMoveToPoint(path, None, x0 - r_top, 0.0)
    Quartz.CGPathAddCurveToPoint(
        path, None,
        x0 - r_top * (1.0 - k), 0.0,
        x0, r_top * (1.0 - k),
        x0, r_top,
    )
    # 2. Left straight wall
    Quartz.CGPathAddLineToPoint(path, None, x0, h - r_bot)
    # 3. Bottom-left convex corner
    Quartz.CGPathAddCurveToPoint(
        path, None,
        x0, h - r_bot * (1.0 - k),
        x0 + r_bot * (1.0 - k), h,
        x0 + r_bot, h,
    )
    # 4. Bottom edge
    Quartz.CGPathAddLineToPoint(path, None, x1 - r_bot, h)
    # 5. Bottom-right convex corner
    Quartz.CGPathAddCurveToPoint(
        path, None,
        x1 - r_bot * (1.0 - k), h,
        x1, h - r_bot * (1.0 - k),
        x1, h - r_bot,
    )
    # 6. Right straight wall
    Quartz.CGPathAddLineToPoint(path, None, x1, r_top)
    # 7. Right concave top ear
    Quartz.CGPathAddCurveToPoint(
        path, None,
        x1, r_top * (1.0 - k),
        x1 + r_top * (1.0 - k), 0.0,
        x1 + r_top, 0.0,
    )
    if closed:
        Quartz.CGPathCloseSubpath(path)
    return path


def build_dormant_shape_for_metrics(
    metrics: NotchScreenMetrics,
    canvas_width: float,
) -> IslandShapeSpec:
    """Return the dormant silhouette spec centered within ``canvas_width``."""
    cx = canvas_width * 0.5
    if metrics.has_notch:
        return IslandShapeSpec(
            cx=cx,
            width=metrics.notch_width,
            height=metrics.notch_height,
            r_top=6.0,
            r_bot=10.0,
            shadow_opacity=0.0,
            rim_opacity=0.0,
        )
    return IslandShapeSpec(
        cx=cx,
        width=160.0,
        height=0.0,
        r_top=0.0,
        r_bot=0.0,
        shadow_opacity=0.0,
        rim_opacity=0.0,
    )


def compute_notch_layout(
    metrics: NotchScreenMetrics,
    state: str,
    *,
    left_wing_need: float,
    right_wing_need: float,
    compact_single_need: float,
    expanded_content_h: float,
    canvas_min_w: float = 0.0,
    canvas_min_h: float = CANVAS_MIN_HEIGHT,
) -> NotchLayoutPlan:
    """Compute overscan panel frame, GPU silhouette, wing zones, and hit/wake rects."""
    fx, fy, fw, fh = metrics.frame
    screen_top = fy + fh

    if metrics.has_notch:
        wing_cap = min(
            NOTCH_WING_MAX_W,
            max(NOTCH_WING_MIN_W, min(metrics.aux_left_width, metrics.aux_right_width) - 18.0),
        )
        wing_w = max(NOTCH_WING_MIN_W, min(wing_cap, max(left_wing_need, right_wing_need)))
        compact_w = metrics.notch_width + 2.0 * wing_w
        compact_h = max(metrics.notch_height, ISLAND_COMPACT_HEIGHT)
    else:
        wing_cap = NOTCH_WING_MAX_W
        compact_w = max(COMPACT_NO_NOTCH_MIN_W, min(COMPACT_NO_NOTCH_MAX_W, compact_single_need))
        compact_h = max(metrics.notch_height, ISLAND_COMPACT_HEIGHT)

    max_exp_w = max(ISLAND_EXPANDED_MIN_WIDTH, min(ISLAND_EXPANDED_MAX_WIDTH, fw - 48.0))
    if metrics.has_notch:
        exp_min = max(ISLAND_EXPANDED_MIN_WIDTH, compact_w + 16.0)
    else:
        exp_min = max(ISLAND_EXPANDED_MIN_WIDTH, compact_w + 24.0)
    expanded_w = min(max_exp_w, max(ISLAND_EXPANDED_MIN_WIDTH, exp_min))
    content_top_y = (metrics.notch_height + 6.0) if metrics.has_notch else 10.0
    expanded_h = content_top_y + max(60.0, expanded_content_h)

    if state in ("hidden", "dormant"):
        body_w = metrics.notch_width if metrics.has_notch else 160.0
        body_h = metrics.notch_height if metrics.has_notch else 0.0
        r_top = 6.0 if metrics.has_notch else 0.0
        r_bot = 10.0 if metrics.has_notch else 0.0
        shadow_op = 0.0
        rim_op = 0.0
    elif state == "compact":
        body_w = compact_w
        body_h = compact_h
        r_top = 8.0
        r_bot = 12.0 if metrics.has_notch else 13.0
        shadow_op = 0.22 if metrics.has_notch else 0.25
        rim_op = 0.08
    else:
        body_w = expanded_w
        body_h = expanded_h
        r_top = 14.0
        r_bot = 22.0
        shadow_op = 0.44
        rim_op = 0.12

    canvas_w = max(
        float(canvas_min_w),
        ISLAND_EXPANDED_MAX_WIDTH + 2.0 * CANVAS_PAD_X,
        body_w + 2.0 * CANVAS_PAD_X,
    )
    canvas_h = max(float(canvas_min_h), expanded_h + CANVAS_PAD_BOTTOM, body_h + CANVAS_PAD_BOTTOM)

    panel_x = round(metrics.notch_center_x - canvas_w * 0.5)
    panel_y = round(screen_top - canvas_h)
    cx = float(metrics.notch_center_x - panel_x)

    shape = IslandShapeSpec(
        cx=cx,
        width=body_w,
        height=body_h,
        r_top=r_top,
        r_bot=r_bot,
        shadow_opacity=shadow_op,
        rim_opacity=rim_op,
    )

    body_x = cx - body_w * 0.5
    if body_h > 0.0:
        active_local_rect = (body_x - r_top, 0.0, body_w + 2.0 * r_top, body_h)
        active_screen_rect = (
            metrics.notch_center_x - body_w * 0.5 - r_top,
            screen_top - body_h,
            body_w + 2.0 * r_top,
            body_h,
        )
    else:
        active_local_rect = (cx, 0.0, 0.0, 0.0)
        active_screen_rect = (metrics.notch_center_x, screen_top, 0.0, 0.0)

    if metrics.has_notch:
        wake_screen_rect = (
            metrics.notch_center_x - metrics.notch_width * 0.5 - WAKE_ZONE_NOTCH_PAD_X,
            screen_top - metrics.notch_height,
            metrics.notch_width + 2.0 * WAKE_ZONE_NOTCH_PAD_X,
            metrics.notch_height,
        )
        dead_x0 = cx - metrics.notch_width * 0.5 - NOTCH_WING_GAP
        dead_x1 = cx + metrics.notch_width * 0.5 + NOTCH_WING_GAP
        left_wing_rect = (body_x, 0.0, max(0.0, dead_x0 - body_x), body_h)
        right_wing_rect = (dead_x1, 0.0, max(0.0, (body_x + body_w) - dead_x1), body_h)
    else:
        wake_screen_rect = (
            metrics.notch_center_x - WAKE_ZONE_NO_NOTCH_W * 0.5,
            screen_top - WAKE_ZONE_NO_NOTCH_H,
            WAKE_ZONE_NO_NOTCH_W,
            WAKE_ZONE_NO_NOTCH_H,
        )
        dead_x0 = cx
        dead_x1 = cx
        left_wing_rect = (body_x, 0.0, body_w * 0.5, body_h)
        right_wing_rect = (cx, 0.0, body_w * 0.5, body_h)

    return NotchLayoutPlan(
        state=state,
        has_notch=metrics.has_notch,
        canvas_frame=(float(panel_x), float(panel_y), float(canvas_w), float(canvas_h)),
        shape=shape,
        active_local_rect=active_local_rect,
        active_screen_rect=active_screen_rect,
        wake_screen_rect=wake_screen_rect,
        left_wing_rect=left_wing_rect,
        right_wing_rect=right_wing_rect,
        body_x=body_x,
        body_width=body_w,
        body_height=body_h,
        content_top_y=content_top_y,
        notch_dead_x0=dead_x0,
        notch_dead_x1=dead_x1,
    )


def point_in_rect(px: float, py: float, rect_tuple: tuple[float, float, float, float]) -> bool:
    """Return True when ``(px, py)`` lies inside ``(rx, ry, rw, rh)``."""
    rx, ry, rw, rh = rect_tuple
    if rw <= 0.0 or rh <= 0.0:
        return False
    return rx <= px <= rx + rw and ry <= py <= ry + rh


def is_borderless_fullscreen_on_screen(
    metrics: NotchScreenMetrics,
    cg_windows,
    *,
    own_pid: int,
    primary_top: float,
) -> bool:
    """Detect borderless fullscreen windows covering the entire target display frame."""
    if not cg_windows:
        return False
    fx, fy, fw, fh = metrics.frame
    cg_x = fx
    cg_y = primary_top - (fy + fh)
    cg_w = fw
    cg_h = fh

    for win in cg_windows:
        if not isinstance(win, dict):
            continue
        owner_pid = win.get("kCGWindowOwnerPID")
        if owner_pid == own_pid:
            continue
        owner_name = str(win.get("kCGWindowOwnerName") or "")
        if owner_name in _SYSTEM_WINDOW_OWNERS:
            continue
        alpha = float(win.get("kCGWindowAlpha", 1.0) or 0.0)
        if alpha <= 0.0:
            continue
        layer = int(win.get("kCGWindowLayer", 0) or 0)
        if layer < 0 or layer >= 25:
            continue
        bounds = win.get("kCGWindowBounds")
        if not isinstance(bounds, dict):
            continue
        bx = float(bounds.get("X", 0.0) or 0.0)
        by = float(bounds.get("Y", 0.0) or 0.0)
        bw = float(bounds.get("Width", 0.0) or 0.0)
        bh = float(bounds.get("Height", 0.0) or 0.0)
        if abs(bx - cg_x) <= 2.0 and abs(by - cg_y) <= 2.0 and bw >= cg_w - 2.0 and bh >= cg_h - 2.0:
            return True
    return False
