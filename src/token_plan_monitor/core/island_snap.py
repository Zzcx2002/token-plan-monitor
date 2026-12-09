"""Pure magnetic top-center snap physics and positioning for Agent Island windows."""
from __future__ import annotations

from dataclasses import dataclass

TOP_MARGIN_DP = 10
SNAP_ENTER_DX_DP = 56.0
SNAP_ENTER_DY_DP = 44.0
SNAP_EXIT_DX_DP = 76.0
SNAP_EXIT_DY_DP = 62.0
SNAP_PULL_FACTOR = 0.20


@dataclass(frozen=True)
class SnapEvaluation:
    """Result of evaluating magnetic top-center snap for a dragged island position."""

    engaged: bool
    display_x: int
    display_y: int
    dock_x: int
    dock_y: int
    dock_cx: float
    compact_dock_x: int
    is_primary: bool
    strength: float


def clamp_island_position(
    x: int,
    y: int,
    w: int,
    h: int,
    work_area: tuple[int, int, int, int],
) -> tuple[int, int]:
    """Clamp top-left window coordinates ``(x, y)`` into ``work_area``."""
    left, top, right, bottom = work_area
    cx = max(left, min(max(left, right - w), int(x)))
    cy = max(top, min(max(top, bottom - h), int(y)))
    return cx, cy


def evaluate_top_center_snap(
    raw_x: int,
    raw_y: int,
    w: int,
    h: int,
    compact_w: int,
    work_area: tuple[int, int, int, int],
    scale: float,
    *,
    was_engaged: bool,
    is_primary: bool = True,
) -> SnapEvaluation:
    """Evaluate top-center magnetic snap with hysteresis and rubber-band damping."""
    left, top, right, bottom = work_area
    s = max(0.5, float(scale))
    dock_cx = (left + right) / 2.0
    dock_x, dock_y = clamp_island_position(
        round(dock_cx - w / 2.0),
        top + round(TOP_MARGIN_DP * s),
        w,
        h,
        work_area,
    )
    compact_dock_x, _ = clamp_island_position(
        round(dock_cx - compact_w / 2.0),
        dock_y,
        compact_w,
        h,
        work_area,
    )

    raw_cx = raw_x + w / 2.0
    dx = abs(raw_cx - dock_cx)
    if was_engaged:
        max_dx = SNAP_EXIT_DX_DP * s
        min_y = top - 64.0 * s
        max_y = dock_y + SNAP_EXIT_DY_DP * s
        dy_limit_down = SNAP_EXIT_DY_DP * s
        dy_limit_up = 64.0 * s
    else:
        max_dx = SNAP_ENTER_DX_DP * s
        min_y = top - 48.0 * s
        max_y = dock_y + SNAP_ENTER_DY_DP * s
        dy_limit_down = SNAP_ENTER_DY_DP * s
        dy_limit_up = 48.0 * s

    engaged = (dx <= max_dx) and (min_y <= raw_y <= max_y)
    if engaged:
        pulled_x = round(dock_x + (raw_x - dock_x) * SNAP_PULL_FACTOR)
        pulled_y = round(dock_y + (raw_y - dock_y) * SNAP_PULL_FACTOR)
        display_x = max(left, min(max(left, right - w), pulled_x))
        display_y = max(top, min(max(top, bottom - h), pulled_y))
        nx = dx / max(1.0, max_dx)
        if raw_y >= dock_y:
            ny = (raw_y - dock_y) / max(1.0, dy_limit_down)
        else:
            ny = (dock_y - raw_y) / max(1.0, dy_limit_up)
        dist = min(1.0, (nx * nx + ny * ny) ** 0.5)
        strength = max(0.35, min(1.0, 1.0 - 0.65 * dist))
    else:
        display_x = int(raw_x)
        display_y = int(raw_y)
        strength = 0.0

    return SnapEvaluation(
        engaged=engaged,
        display_x=display_x,
        display_y=display_y,
        dock_x=dock_x,
        dock_y=dock_y,
        dock_cx=dock_cx,
        compact_dock_x=compact_dock_x,
        is_primary=bool(is_primary),
        strength=strength,
    )


def resolve_island_position(
    pos: tuple[int | None, int | None],
    anchor_cx: float | None,
    anchor_top: int | None,
    *,
    use_anchor: bool,
    w: int,
    h: int,
    work_area: tuple[int, int, int, int],
    scale: float,
) -> tuple[int, int]:
    """Compute clamped island top-left position from anchor, saved pos, or top-center."""
    left, top, right, _bottom = work_area
    s = max(0.5, float(scale))
    if use_anchor and anchor_cx is not None and anchor_top is not None:
        px = round(anchor_cx - w / 2.0)
        py = int(anchor_top)
    elif pos[0] is not None and pos[1] is not None:
        px = int(pos[0])
        py = int(pos[1])
    else:
        px = round((left + right - w) / 2.0)
        py = top + round(TOP_MARGIN_DP * s)
    return clamp_island_position(px, py, w, h, work_area)


def resolve_dropped_position(
    x: int,
    y: int,
    w: int,
    h: int,
    compact_w: int,
    compact_h: int,
    work_area: tuple[int, int, int, int],
    *,
    centered_anchor: bool,
) -> tuple[int, int, int, float | None, int | None]:
    """Clamp an unsnapped drop position and derive its compact-equivalent x and anchor."""
    clamped_x, clamped_y = clamp_island_position(x, y, w, h, work_area)
    if centered_anchor:
        raw_compact_x = round(clamped_x + (w - compact_w) / 2.0)
        anchor_cx: float | None = clamped_x + w / 2.0
        anchor_top: int | None = clamped_y
    else:
        raw_compact_x = clamped_x
        anchor_cx = None
        anchor_top = None
    compact_x, _ = clamp_island_position(raw_compact_x, clamped_y, compact_w, compact_h, work_area)
    return clamped_x, clamped_y, compact_x, anchor_cx, anchor_top
