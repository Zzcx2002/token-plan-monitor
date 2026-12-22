"""Screen metrics, notch geometry, fullscreen probing, and positioning helpers for macOS Dynamic Island."""
from __future__ import annotations

import logging
import os
import time

import AppKit as A
import Quartz

from ..agent.presentation import (
    compute_island_max_rows,
    group_agent_sessions,
    island_headline_info,
    session_status_text,
    subagent_display_role,
    visible_hud_sessions,
)
from ..agent.presentation import plan_island_rows as _plan_island_rows
from . import agent_island_tokens as IT
from . import motion as M
from .agent_island_notch import (
    CANVAS_MIN_HEIGHT,
    NOTCH_WING_MAX_W,
    NOTCH_WING_MIN_W,
    NotchScreenMetrics,
    compute_notch_layout,
    extract_screen_metrics,
    is_borderless_fullscreen_on_screen,
    resolve_island_screen,
    screen_display_key,
)
from .widgets import rect

_FOOTER_HEIGHT = 34.0
_BRAND_ICON_RESERVE_PT = 17.0
_log = logging.getLogger(__name__)


def _fallback_screen_metrics() -> NotchScreenMetrics:
    return NotchScreenMetrics(
        screen_name="Display",
        screen_id=0,
        frame=(0.0, 0.0, 1440.0, 900.0),
        visible_frame=(0.0, 0.0, 1440.0, 875.0),
        has_notch=False,
        notch_width=0.0,
        notch_height=32.0,
        notch_center_x=720.0,
        menu_bar_height=25.0,
        aux_left_width=720.0,
        aux_right_width=720.0,
    )


def all_screen_metrics() -> list[NotchScreenMetrics]:
    screens = list(A.NSScreen.screens() or ())
    return [extract_screen_metrics(s) for s in screens]


def primary_screen_height(ctrl) -> float:
    all_metrics = ctrl._all_screen_metrics()
    if all_metrics:
        pf = all_metrics[0].frame
        return float(pf[1] + pf[3])
    fallback = ctrl._current_island_screen_metrics()
    return float(fallback.frame[1] + fallback.frame[3])


def floating_pos_pref(ui) -> tuple[int | None, int | None] | None:
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None:
        return None
    ix = getattr(prefs, "island_x", None)
    iy = getattr(prefs, "island_y", None)
    if ix is not None and iy is not None:
        return (int(ix), int(iy))
    return None


def screen_metrics_for_point(ctrl, ax: float, ay: float) -> tuple[NotchScreenMetrics, bool]:
    all_metrics = ctrl._all_screen_metrics()
    for idx, m in enumerate(all_metrics):
        fx, fy, fw, fh = m.frame
        if fx <= ax <= fx + fw and fy <= ay <= fy + fh:
            return m, (idx == 0)
    current = ctrl._current_island_screen_metrics()
    is_prim = bool(all_metrics and screen_display_key(current) == screen_display_key(all_metrics[0]))
    return current, is_prim


def save_island_prefs(ui, prefs) -> None:
    ui.agent_preferences = prefs
    try:
        ui.storage.save_agent_preferences(prefs)
    except Exception:
        _log.warning("Failed to persist Agent Island preferences", exc_info=True)
    if hasattr(ui, "agent_monitor") and ui.agent_monitor is not None:
        ui.agent_monitor.update_preferences(prefs)


def current_island_screen_metrics(ctrl, *, refresh: bool = False) -> NotchScreenMetrics:
    cached = getattr(ctrl._ui, "_island_metrics_cache", None)
    if not refresh and cached is not None:
        return cached
    all_metrics = ctrl._all_screen_metrics()
    prefs = getattr(ctrl._ui, "agent_preferences", None)
    preferred = getattr(prefs, "island_display", None) if prefs is not None else None
    resolved = resolve_island_screen(all_metrics, preferred)
    result = resolved if resolved is not None else _fallback_screen_metrics()
    ctrl._ui._island_metrics_cache = result
    return result


def island_screen_menu_entries(ctrl) -> list[tuple[str, str, bool]]:
    all_metrics = ctrl._all_screen_metrics()
    prefs = getattr(ctrl._ui, "agent_preferences", None)
    preferred = getattr(prefs, "island_display", None) if prefs is not None else None
    entries: list[tuple[str, str, bool]] = []
    for idx, m in enumerate(all_metrics):
        key = screen_display_key(m)
        tag = " (刘海)" if m.has_notch else (" (主屏)" if idx == 0 else "")
        label = f"{m.screen_name}{tag}"
        selected = bool(
            preferred
            and (
                preferred == key
                or preferred == m.screen_name
                or (":" in preferred and preferred.split(":", 1)[1] == m.screen_name)
            )
        )
        entries.append((key, label, selected))
    return entries


def island_sessions(ui):
    prefs = getattr(ui, "agent_preferences", None)
    if prefs is None or not prefs.enabled or not prefs.show_floating_island:
        return ()
    return visible_hud_sessions(
        getattr(ui, "agent_snapshot", None),
        include_idle=prefs.island_show_idle,
    )


def is_island_fullscreen_blocked(ctrl, metrics: NotchScreenMetrics | None = None, *, force: bool = False) -> bool:
    prefs = getattr(ctrl._ui, "agent_preferences", None)
    if prefs is None or not getattr(prefs, "island_hide_in_fullscreen", False):
        return False
    now_mono = time.monotonic()
    cached = getattr(ctrl._ui, "_island_fs_cache", None)
    if not force and cached is not None and (now_mono - cached[0]) < 0.4:
        return bool(cached[1])
    if not hasattr(Quartz, "CGWindowListCopyWindowInfo"):
        return False
    try:
        opt = getattr(Quartz, "kCGWindowListOptionOnScreenOnly", 1)
        null_id = getattr(Quartz, "kCGNullWindowID", 0)
        cg_wins = Quartz.CGWindowListCopyWindowInfo(opt, null_id) or ()
    except (AttributeError, RuntimeError, OSError):
        _log.debug("Failed to query CGWindowListCopyWindowInfo for fullscreen check", exc_info=True)
        return False
    target = metrics or ctrl._current_island_screen_metrics()
    screens = list(A.NSScreen.screens() or ())
    if screens:
        pf = screens[0].frame()
        primary_top = float(pf.origin.y + pf.size.height)
    else:
        primary_top = target.frame[1] + target.frame[3]
    blocked = is_borderless_fullscreen_on_screen(
        target, cg_wins, own_pid=os.getpid(), primary_top=primary_top,
    )
    ctrl._ui._island_fs_cache = (now_mono, blocked)
    return blocked


def desired_island_state(ctrl, sessions, *, force_fs: bool = False) -> str:
    prefs = getattr(ctrl._ui, "agent_preferences", None)
    if prefs is None or not prefs.enabled or not prefs.show_floating_island:
        return "hidden"
    if ctrl._is_island_fullscreen_blocked(force=force_fs):
        return "hidden"
    if sessions:
        return "expanded" if getattr(ctrl._ui, "_island_expanded", False) else "compact"
    if getattr(ctrl._ui, "_island_dormant_woken", False) and getattr(ctrl._ui, "_island_expanded", False):
        return "expanded"
    return "dormant"


def compute_island_geometry(ctrl, sessions, *, summary=None, now=None):
    ui = ctrl._ui
    snap = getattr(ui, "agent_snapshot", None)
    include_idle = ui.agent_preferences.island_show_idle
    metrics = ctrl._current_island_screen_metrics()
    state = ctrl._desired_island_state(sessions)
    has_sessions = bool(sessions)

    info = island_headline_info(snap, include_idle=include_idle, now=now)
    if has_sessions:
        ui.island_headline.setStringValue_(info.headline or "Agent 运行中")
        head_cell_w = ui.island_headline.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
        head_w = max(44.0, ui.island_headline.intrinsicContentSize().width, head_cell_w) + 4.0
    else:
        head_w = 72.0

    right_consumed = 0.0
    if has_sessions and info.elapsed:
        right_consumed += 46.0
    if has_sessions and info.overflow > 0:
        ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
        over_cell_w = ui.island_overflow_label.cell().cellSizeForBounds_(rect(0, 0, 10000, 10000)).width
        over_w = max(ui.island_overflow_label.intrinsicContentSize().width, over_cell_w) + 4.0
        right_consumed += max(26.0, over_w + 10.0) + 5.0
    if has_sessions and info.subagent_count > 0:
        bw = ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
        right_consumed += bw + 5.0
    if has_sessions:
        right_consumed += IT.compact_token_extra_width(ui, summary=summary)
        tok_txt_need = IT.format_island_compact_token_text(
            summary or IT.current_island_token_summary(ui), working=IT._is_working(ui)
        )
        if tok_txt_need:
            right_consumed += 6.0

    brand_w = _BRAND_ICON_RESERVE_PT if (has_sessions and info.lead_agent_id) else 0.0
    left_wing_need = 10.0 + 14.0 + 5.0 + brand_w + min(116.0, head_w) + 6.0
    right_wing_need = 10.0 + right_consumed + 6.0
    compact_single_need = 10.0 + 14.0 + 6.0 + brand_w + min(190.0, head_w) + right_consumed + 12.0

    expanded_w_need = 360.0
    if has_sessions:
        groups = group_agent_sessions(snap, include_idle=include_idle)
        max_rows = compute_island_max_rows(metrics.visible_frame[3])
        rows, omitted = _plan_island_rows(groups, max_rows)
        rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows)
        if not rows_h:
            rows_h = 32.0
        for kind, grp, sess, _more in rows:
            if kind == "sub":
                est = 160.0 + len(subagent_display_role(sess)) * 7.5 + len(session_status_text(sess)) * 8.0
            else:
                st_txt = session_status_text(sess, waiting_for_subagents=grp.parent_waiting_subagents)
                est = 156.0 + len(grp.parent_title()) * 8.0 + len(st_txt) * 8.0
            if est > expanded_w_need:
                expanded_w_need = est
        expanded_w_need = max(360.0, min(480.0, expanded_w_need))
        extra_h = 22.0 if omitted > 0 else 0.0
        header_band = 24.0 if metrics.has_notch else 26.0
    else:
        rows_h = 32.0
        extra_h = 0.0
        header_band = 24.0 if metrics.has_notch else 26.0

    token_h = IT.expanded_token_height(ui, summary=summary)
    expanded_content_h = header_band + 4.0 + rows_h + extra_h + token_h + _FOOTER_HEIGHT

    cur_frame = ui.agent_island.frame() if ui.agent_island is not None else rect(0, 0, 0, 0)
    plan = compute_notch_layout(
        metrics,
        state,
        left_wing_need=left_wing_need,
        right_wing_need=right_wing_need,
        compact_single_need=compact_single_need,
        expanded_content_h=expanded_content_h,
        expanded_w_need=expanded_w_need,
        canvas_min_w=float(cur_frame.size.width),
        canvas_min_h=max(CANVAS_MIN_HEIGHT, float(cur_frame.size.height)),
        floating_pos=ctrl._floating_pos_pref(),
        primary_height=ctrl._primary_screen_height(),
    )
    ui._island_layout_plan = plan
    return plan.body_width, plan.body_height


def fallback_plan(ctrl, width: float, height: float):
    metrics = ctrl._current_island_screen_metrics()
    expanded = bool(getattr(ctrl._ui, "_island_expanded", False))
    return compute_notch_layout(
        metrics,
        "expanded" if expanded else "compact",
        left_wing_need=max(NOTCH_WING_MIN_W, min(NOTCH_WING_MAX_W, (width - metrics.notch_width) * 0.5)),
        right_wing_need=max(NOTCH_WING_MIN_W, min(NOTCH_WING_MAX_W, (width - metrics.notch_width) * 0.5)),
        compact_single_need=width,
        expanded_content_h=max(80.0, height - (metrics.notch_height + 6.0 if metrics.has_notch else 10.0)),
        floating_pos=ctrl._floating_pos_pref(),
        primary_height=ctrl._primary_screen_height(),
    )


def sync_overscan_panel_frame(ui, canvas_frame: tuple[float, float, float, float]) -> None:
    panel = getattr(ui, "agent_island", None)
    if panel is None:
        return
    tx, ty, tw, th = canvas_frame
    cur = panel.frame()
    if (
        abs(cur.origin.x - tx) > 0.5
        or abs(cur.origin.y - ty) > 0.5
        or abs(cur.size.width - tw) > 0.5
        or abs(cur.size.height - th) > 0.5
    ):
        panel.setFrame_display_(rect(tx, ty, tw, th), True)


def position_agent_island(ctrl, width: float, height: float, *, animate: bool = False, redock: bool = False) -> None:
    _ = redock
    ui = ctrl._ui
    if getattr(ui, "agent_island", None) is None:
        return
    plan = getattr(ui, "_island_layout_plan", None) or ctrl._fallback_plan(width, height)
    ctrl._sync_overscan_panel_frame(plan.canvas_frame)
    view = getattr(ui, "island_view", None)
    if view is not None and hasattr(view, "apply_notch_shape"):
        spring = M.ISLAND_SPRING_EXPAND if plan.state == "expanded" else M.ISLAND_SPRING_BLOOM
        ws = A.NSWorkspace.sharedWorkspace()
        contrast = bool(
            hasattr(ws, "accessibilityDisplayShouldIncreaseContrast")
            and ws.accessibilityDisplayShouldIncreaseContrast()
        )
        do_anim = bool(
            animate
            and ui.agent_island.isVisible()
            and getattr(ui, "_live_ui", False)
            and not M.prefers_reduced_motion()
        )
        view.apply_notch_shape(plan.shape, animate=do_anim, spring=spring, contrast_boost=contrast)
