"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from PIL import ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import island_headline_info, visible_hud_sessions
from ..agent.presentation import plan_island_rows as _plan_island_rows  # noqa: F401
from . import agent_island_renderer as _r
from . import motion as motion_tk
from .agent_island_renderer import (
    ISLAND_COMPACT_H,
    ISLAND_COMPACT_RADIUS,
    ISLAND_EXPANDED_RADIUS,
)
from .agent_island_snap import (
    TOP_MARGIN_DP,
    SnapEvaluation,
    clamp_island_position,
    evaluate_top_center_snap,
    resolve_dropped_position,
    resolve_island_position,
)
from .popup_menu import FloatingMenu, MenuAction, MenuEntry, MenuSeparator
from .win32_display import dpi_scale, window_work_area, work_area_for_point
from .win32_effects import apply_window_effects, hide_from_taskbar, install_window_effects, set_rounded_region

ISLAND_MAX_ROWS = _r.ISLAND_MAX_ROWS
ISLAND_COMPACT_MIN_W = _r.ISLAND_COMPACT_MIN_W
ISLAND_COMPACT_MAX_W = _r.ISLAND_COMPACT_MAX_W
ISLAND_EXPANDED_MIN_W = _r.ISLAND_EXPANDED_MIN_W
ISLAND_EXPANDED_EXTRA_W = _r.ISLAND_EXPANDED_EXTRA_W

_DEFAULT_WINDOW_WORK_AREA = window_work_area
_DEFAULT_WORK_AREA_FOR_POINT = work_area_for_point


class AgentIslandWindow:
    """Top-center borderless floating status pill with hover/click expansion."""

    DRAG_THRESHOLD = 5

    def __init__(
        self,
        root: tk.Tk,
        *,
        colors: Mapping[str, str],
        font_family: str,
        on_open: Callable[[], None],
        on_save_position: Callable[[int | None, int | None], None],
        initial_pos: tuple[int | None, int | None] = (None, None),
        on_open_settings: Callable[[], None] | None = None,
        on_hide: Callable[[], None] | None = None,
    ) -> None:
        self.root, self.colors, self.font_family = root, colors, font_family
        self.on_open, self.on_save_position = on_open, on_save_position
        self.on_open_settings, self.on_hide = on_open_settings, on_hide
        self.scale = dpi_scale(root)
        self._bold_font = tkfont.Font(root=root, family=font_family, size=9, weight="bold")
        self._meta_font = tkfont.Font(root=root, family=font_family, size=9)
        self._badge_font = tkfont.Font(root=root, family=font_family, size=8, weight="bold")
        self._pos = initial_pos
        self._drag_press: tuple[int, int, int, int] | None = None
        self._dragged = self._visible = self._closed = self._menu_open = False
        self._expanded = self._pinned = self._show_idle = self._snap_engaged = False
        self._show_enabled = True
        self._context_menu: FloatingMenu | None = None
        self._hover_enter_after = self._hover_leave_after = self._region_after = None
        self._action_rects: dict[str, tuple[float, float, float, float]] = {}
        self._footer_action_meta: dict[str, tuple[Any, ...]] = {}
        self._hover_action: str | None = None
        self._press_action: str | None = None
        self._footer_last_action: str | None = None
        self._footer_hover_t = 0.0
        self._footer_press_t = 0.0
        self._photo: ImageTk.PhotoImage | None = None
        self._hover_pill_photo: ImageTk.PhotoImage | None = None
        self._pill_images: list[ImageTk.PhotoImage] = []
        self._icon_images: list[ImageTk.PhotoImage] = []
        self._last_snapshot = AgentActivitySnapshot()
        init_w, init_h = round(210 * self.scale), round(ISLAND_COMPACT_H * self.scale)
        init_rad = round(ISLAND_COMPACT_RADIUS * self.scale)
        self._current_size = self._last_compact_size = (init_w, init_h)
        self._current_pos = self._morph_from_size = self._morph_target_size = None
        self._snap_from_pos = self._snap_to_pos = None
        self._press_snap_target: tuple[int, int] | None = None
        self._snap_eval: SnapEvaluation | None = None
        self._anchor_cx: float | None = None
        self._anchor_top: int | None = None
        self._morph_progress = self._morph_from_val = self._morph_to_val = 0.0
        self._morph_from_radius = float(init_rad)
        self._pulse_phase = self._snap_strength = self._badge_flash = 0.0
        self._snap_indicator_t = 0.0
        self._snap_indicator_strength = 0.0
        self._snap_indicator_dirty = False
        self._pulse_dots: list[tuple[int, str] | tuple[int, str, str]] = []
        self._wave_bars: list[tuple[int, float, float, float, int]] = []
        self._elapsed_items: list[tuple[int, datetime | None, str]] = []
        self._last_subagent_count = 0

        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.resizable(False, False)
        self.window.pack_propagate(False)
        self.window.attributes("-topmost", True)
        self.window.configure(background=colors["surface"])
        self.window._rounded_radius = init_rad

        self.canvas = tk.Canvas(
            self.window, width=init_w, height=init_h, bg=colors["surface"], highlightthickness=0, borderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)
        install_window_effects(self.window, colors["surface"], init_rad)
        for seq, cb in (
            ("<Enter>", self._on_enter), ("<Leave>", self._on_leave), ("<Motion>", self._on_motion),
            ("<ButtonPress-1>", self._on_press), ("<B1-Motion>", self._on_drag),
            ("<ButtonRelease-1>", self._on_release), ("<Button-3>", self._show_menu),
        ):
            self.canvas.bind(seq, cb)

        self._morph_anim = motion_tk.ValueAnimator(self.canvas, self._on_morph_frame, duration_ms=motion_tk.DUR_STANDARD, easing=motion_tk.ease_move, initial=0.0)
        self._snap_anim = motion_tk.ValueAnimator(self.canvas, self._on_snap_frame, duration_ms=160, easing=motion_tk.ease_snap, initial=1.0)
        self._snap_indicator_anim = motion_tk.ValueAnimator(self.canvas, self._on_snap_indicator_frame, duration_ms=120, easing=motion_tk.ease_enter, initial=0.0)
        self._badge_flash_anim = motion_tk.ValueAnimator(self.canvas, self._on_badge_flash_frame, duration_ms=220, easing=motion_tk.ease_enter, initial=0.0)
        self._footer_driver = motion_tk.HoverPressDriver(self.canvas, self._on_footer_motion_frame)
        self._pulse = motion_tk.PulseDriver(self.canvas, self._on_pulse_frame)

    def _work_area_at(self, x: int, y: int) -> tuple[tuple[int, int, int, int], bool]:
        if work_area_for_point is not _DEFAULT_WORK_AREA_FOR_POINT:
            return work_area_for_point(self.window, x, y)
        if window_work_area is not _DEFAULT_WINDOW_WORK_AREA:
            return window_work_area(self.window), True
        return work_area_for_point(self.window, x, y)

    def _work_area_for_layout(self, w: int, h: int) -> tuple[tuple[int, int, int, int], bool]:
        if self._anchor_cx is not None and self._anchor_top is not None:
            return self._work_area_at(round(self._anchor_cx), round(self._anchor_top + h / 2.0))
        if self._pos[0] is not None and self._pos[1] is not None:
            return self._work_area_at(round(self._pos[0] + w / 2.0), round(self._pos[1] + h / 2.0))
        if self._anchor_cx is None and self._pos == (None, None):
            return self._work_area_at(0, 0)
        if self._current_pos is not None:
            return self._work_area_at(round(self._current_pos[0] + w / 2.0), round(self._current_pos[1] + h / 2.0))
        return window_work_area(self.window), True

    def set_theme(self, colors: Mapping[str, str]) -> None:
        if self._closed or not self.window.winfo_exists():
            return
        self.colors = colors
        self.window.configure(background=colors["surface"])
        self.window._material_surface = colors["surface"]
        self.window._rounded_region_key = None
        self._reset_footer_driver(
            1.0 if self._hover_action else 0.0,
            1.0 if getattr(self, "_press_action", None) else 0.0,
        )
        if self._visible:
            self._redraw()
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
            apply_window_effects(self.window, colors["surface"])
            set_rounded_region(self.window, radius, width=self._current_size[0], height=self._current_size[1])

    def update_state(self, snapshot: AgentActivitySnapshot, *, enabled: bool, show_idle: bool) -> None:
        if self._closed:
            return
        prev_visible, prev_sub = self._visible, self._last_subagent_count
        self._last_snapshot, self._show_enabled, self._show_idle = snapshot, bool(enabled), bool(show_idle)
        sessions = visible_hud_sessions(snapshot, include_idle=show_idle) if enabled else ()
        if not sessions:
            self._last_subagent_count = 0
            self.hide()
            return

        info = island_headline_info(snapshot, include_idle=self._show_idle)
        self._last_subagent_count = info.subagent_count
        if prev_visible and info.subagent_count != prev_sub and info.subagent_count > 0:
            self._trigger_badge_flash()

        has_active = any(s.phase in ("running", "waiting_approval") for s in sessions)
        if prev_visible and not self._dragged:
            target = _r.compute_target_geometry(self)
            if target is not None:
                target_size = (target[0], target[1])
                if target_size != self._current_size and (
                    not self._morph_anim.is_running or self._morph_target_size != target_size
                ):
                    self._begin_morph(target_size, animate=True)
                    self._pulse.set_active(has_active)
                    return
                if (
                    target_size == self._current_size
                    and self._morph_anim.is_running
                    and self._morph_target_size != target_size
                ):
                    self._morph_anim.stop()
                    self._morph_from_size = self._morph_target_size = None
                    if not self._expanded and self._pos == (None, None):
                        self._anchor_cx = self._anchor_top = None

        self._redraw()
        if not prev_visible:
            self._visible = True
            target_pos = self._current_pos
            if target_pos is not None and not motion_tk.prefers_reduced_motion():
                tx, ty = target_pos
                start_y = ty - round(8 * self.scale)
                self._current_pos = (tx, start_y)
                self._set_window_geometry(f"+{tx}+{start_y}")
                self.window.deiconify()
                self.window.attributes("-topmost", True)
                self._glide_to(tx, ty)
            else:
                self.window.deiconify()
                self.window.attributes("-topmost", True)
        self._pulse.set_active(has_active)

    def _trigger_badge_flash(self) -> None:
        if motion_tk.prefers_reduced_motion():
            self._badge_flash = 0.0
            return
        self._badge_flash_anim.stop()
        self._badge_flash_anim.current = self._badge_flash_anim.target = self._badge_flash = 1.0
        self._badge_flash_anim.animate_to(0.0, duration_ms=220)

    def _on_badge_flash_frame(self, value: float) -> None:
        q = round(max(0.0, min(1.0, float(value))), 2)
        if abs(q - self._badge_flash) < 0.04 and self._badge_flash_anim.is_running:
            return
        self._badge_flash = 0.0 if not self._badge_flash_anim.is_running else q
        if self._visible and not self._closed and not self._morph_anim.is_running:
            self._redraw()

    def _on_snap_indicator_frame(self, value: float) -> None:
        q = round(max(0.0, min(1.0, float(value))) * 8.0) / 8.0
        dirty = getattr(self, "_snap_indicator_dirty", False)
        self._snap_indicator_dirty = False
        anim = getattr(self, "_snap_indicator_anim", None)
        running = anim is not None and anim.is_running
        if not dirty and running and abs(q - getattr(self, "_snap_indicator_t", 0.0)) < 0.06:
            return
        self._snap_indicator_t = max(0.0, min(1.0, float(value))) if not running else q
        if not running and self._snap_indicator_t <= 0.01:
            self._snap_indicator_strength = 0.0
        if self._visible and not self._closed and not self._morph_anim.is_running:
            self._redraw()

    def _set_snap_indicator(self, engaged: bool) -> None:
        target = 1.0 if engaged else 0.0
        anim = getattr(self, "_snap_indicator_anim", None)
        if anim is None:
            self._snap_indicator_t = target
            if self._visible and not self._closed:
                self._redraw()
            return
        anim.easing = motion_tk.ease_enter if engaged else motion_tk.ease_exit
        self._snap_indicator_dirty = True
        if motion_tk.prefers_reduced_motion():
            anim.snap(target)
        else:
            anim.animate_to(target, duration_ms=120)

    def _reset_footer_driver(self, hover: float = 0.0, press: float = 0.0) -> None:
        driver = getattr(self, "_footer_driver", None)
        if driver is not None:
            driver.reset(hover, press)
        self._footer_hover_t = hover
        self._footer_press_t = press

    def _on_footer_motion_frame(self, hover_t: float, press_t: float) -> None:
        self._footer_hover_t = hover_t
        self._footer_press_t = press_t
        if self._expanded and self._visible and not self._closed:
            _r.update_footer_hover(self)

    def _on_pulse_frame(self, phase: float) -> None:
        self._pulse_phase = phase
        _r.apply_pulse_frame(self, phase)

    def _on_morph_frame(self, progress: float) -> None:
        self._morph_progress = progress
        if not self._morph_anim.is_running:
            self._morph_from_size = self._morph_target_size = None
            if not self._expanded and self._pos == (None, None):
                self._anchor_cx = self._anchor_top = None
        if self._visible and not self._closed:
            self._redraw()

    def _set_window_geometry(self, spec: str) -> None:
        try:
            self.window.geometry(spec)
        except tk.TclError:
            pass

    def _on_snap_frame(self, progress: float) -> None:
        if self._closed or self._snap_from_pos is None or self._snap_to_pos is None:
            return
        fx, fy = self._snap_from_pos
        tx, ty = self._snap_to_pos
        if not self._snap_anim.is_running:
            x, y = tx, ty
            self._snap_from_pos = self._snap_to_pos = None
        else:
            x, y = round(fx + (tx - fx) * progress), round(fy + (ty - fy) * progress)
        self._current_pos = (x, y)
        self._set_window_geometry(f"+{x}+{y}")

    def _glide_to(self, target_x: int, target_y: int) -> None:
        start = self._current_pos
        if start is None:
            try:
                start = (self.window.winfo_x(), self.window.winfo_y())
            except tk.TclError:
                start = (target_x, target_y)
        if start == (target_x, target_y):
            self._snap_from_pos = self._snap_to_pos = None
            self._current_pos = (target_x, target_y)
            self._set_window_geometry(f"+{target_x}+{target_y}")
            return
        self._snap_from_pos, self._snap_to_pos = start, (target_x, target_y)
        self._snap_anim.stop()
        self._snap_anim.current = self._snap_anim.target = 0.0
        self._snap_anim.animate_to(1.0)

    def _ensure_anchor(self, w: int, h: int) -> None:
        if self._anchor_cx is not None and self._anchor_top is not None:
            return
        if self._current_pos is not None:
            self._anchor_cx, self._anchor_top = self._current_pos[0] + w / 2.0, self._current_pos[1]
            return
        work_area, _ = self._work_area_for_layout(w, h)
        px, py = resolve_island_position(
            self._pos, None, None, use_anchor=False, w=w, h=h, work_area=work_area, scale=self.scale,
        )
        self._anchor_cx, self._anchor_top = px + w / 2.0, py

    def _settle_snap_glide(self) -> None:
        if self._snap_to_pos is not None:
            self._current_pos = self._snap_to_pos
            self._snap_anim.stop()
            self._snap_from_pos = self._snap_to_pos = None

    def _begin_morph(self, target_size: tuple[int, int] | None, *, animate: bool) -> None:
        self._settle_snap_glide()
        cur_w, cur_h = self._current_size
        self._ensure_anchor(cur_w, cur_h)
        self._morph_from_size, self._morph_target_size = (cur_w, cur_h), target_size
        self._morph_from_val, self._morph_to_val = 0.0, 1.0
        default_r = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
        self._morph_from_radius = float(getattr(self.window, "_rounded_radius", default_r))
        self._morph_anim.stop()
        self._morph_anim.current = self._morph_anim.target = 0.0
        (self._morph_anim.animate_to if animate else self._morph_anim.snap)(1.0)

    def _set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        prev_r = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
        self.window._rounded_radius = getattr(self.window, "_rounded_radius", prev_r)
        self._expanded = expanded
        self._hover_action = None
        self._press_action = None
        self._footer_last_action = None
        self._reset_footer_driver()
        try:
            if hasattr(self.canvas, "configure"):
                self.canvas.configure(cursor="")
        except tk.TclError:
            pass
        target = _r.compute_target_geometry(self)
        self._begin_morph((target[0], target[1]) if target is not None else None, animate=self._visible)

    def _interpolate_morph(self, target_w: int, target_h: int, target_radius: int) -> tuple[int, int, int]:
        if self._morph_from_size is None:
            return target_w, target_h, target_radius
        span = self._morph_to_val - self._morph_from_val
        if abs(span) < 1e-6:
            return target_w, target_h, target_radius
        u = max(0.0, min(1.0, (self._morph_progress - self._morph_from_val) / span))
        fw, fh = self._morph_from_size
        return (
            max(40, round(fw + (target_w - fw) * u)),
            max(24, round(fh + (target_h - fh) * u)),
            max(4, round(self._morph_from_radius + (target_radius - self._morph_from_radius) * u)),
        )

    def tick_clock(self, now: datetime | None = None) -> None:
        if self._visible and not self._closed:
            _r.tick_elapsed_items(self, now)

    def _commit_snap_position(self, ev: SnapEvaluation) -> tuple[int | None, int | None]:
        self._anchor_cx, self._anchor_top = ev.dock_cx, ev.dock_y
        save_pos: tuple[int | None, int | None] = (None, None) if ev.is_primary else (ev.compact_dock_x, ev.dock_y)
        self._pos = save_pos
        return save_pos

    def snap_to_top_center(self) -> None:
        if self._closed:
            return
        self._cancel_hover_timers()
        self._reset_snap_state()
        if self._morph_anim.is_running:
            self._morph_anim.snap(1.0)
        w, h = self._current_size
        if self._current_pos is not None:
            work_area, is_primary = self._work_area_at(
                round(self._current_pos[0] + w / 2.0), round(self._current_pos[1] + h / 2.0),
            )
        else:
            work_area, is_primary = self._work_area_for_layout(w, h)
        ev = evaluate_top_center_snap(
            0, 0, w, h, self._last_compact_size[0], work_area, self.scale, was_engaged=False, is_primary=is_primary,
        )
        save_pos = self._commit_snap_position(ev)
        if self._visible:
            self._glide_to(ev.dock_x, ev.dock_y)
        else:
            self._current_pos = (ev.dock_x, ev.dock_y)
        self.on_save_position(*save_pos)

    def reclamp(self) -> None:
        if self._closed or not self._visible or self._dragged:
            return
        self._snap_anim.stop()
        self._snap_from_pos = self._snap_to_pos = None
        w, h = self._current_size
        if self._pos == (None, None):
            self._anchor_cx = self._anchor_top = None
            if self._expanded:
                left, top, right, _bottom = self._work_area_at(0, 0)[0]
                self._anchor_cx, self._anchor_top = (left + right) / 2.0, top + round(TOP_MARGIN_DP * self.scale)
        elif self._anchor_cx is not None and self._anchor_top is not None:
            work_area, _ = self._work_area_for_layout(w, h)
            px, py = clamp_island_position(round(self._anchor_cx - w / 2.0), self._anchor_top, w, h, work_area)
            self._anchor_cx, self._anchor_top = px + w / 2.0, py
        self._ensure_positioned(w, h)

    def _cancel_after(self, widget: tk.Misc, attr: str) -> None:
        handle = getattr(self, attr, None)
        if handle is not None:
            try:
                widget.after_cancel(handle)
            except tk.TclError:
                pass
            setattr(self, attr, None)

    def _cancel_hover_timers(self) -> None:
        self._cancel_after(self.root, "_hover_enter_after")
        self._cancel_after(self.root, "_hover_leave_after")

    def _reset_snap_state(self) -> None:
        self._snap_anim.stop()
        ind_anim = getattr(self, "_snap_indicator_anim", None)
        if ind_anim is not None:
            ind_anim.stop()
            ind_anim.current = ind_anim.target = 0.0
        self._snap_from_pos = self._snap_to_pos = self._snap_eval = self._press_snap_target = None
        self._snap_engaged, self._snap_strength = False, 0.0
        self._snap_indicator_t = 0.0
        self._snap_indicator_strength = 0.0
        self._snap_indicator_dirty = False

    def _stop_runtime(self) -> None:
        self._cancel_hover_timers()
        self._cancel_after(self.window, "_region_after")
        self._pulse.set_active(False)
        self._reset_snap_state()
        self._badge_flash_anim.stop()
        self._hover_action = None
        self._press_action = None
        self._footer_last_action = None
        self._reset_footer_driver()
        try:
            if hasattr(self.canvas, "configure"):
                self.canvas.configure(cursor="")
        except tk.TclError:
            pass

    def hide(self) -> None:
        was_visible = self._visible
        self._visible = False
        self._drag_press = None
        self._dragged = False
        self._press_snap_target = None
        self._stop_runtime()
        self._badge_flash = 0.0
        self._morph_anim.stop()
        self._morph_anim.current = self._morph_anim.target = 0.0
        self._morph_progress = 0.0
        self._morph_from_size = self._morph_target_size = None
        self._morph_from_val = self._morph_to_val = 0.0
        self._anchor_cx = self._anchor_top = None
        self._expanded = self._pinned = False
        self._elapsed_items = []
        self.window._rounded_region_key = None
        if was_visible:
            self.window.withdraw()

    def close(self) -> None:
        self._closed = True
        self._stop_runtime()
        self._morph_anim.stop()
        self._destroy_context_menu()
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _ensure_positioned(self, w: int | None = None, h: int | None = None, radius: int | None = None) -> None:
        prev_w, prev_h = self._current_size
        if w is None or h is None:
            w, h = self.canvas.winfo_reqwidth(), self.canvas.winfo_reqheight()
        if radius is None:
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
        if (self._dragged or self._snap_from_pos is not None) and self._current_pos is not None:
            px, py = self._current_pos
        else:
            work_area, _ = self._work_area_for_layout(w, h)
            px, py = resolve_island_position(
                self._pos, self._anchor_cx, self._anchor_top,
                use_anchor=self._anchor_cx is not None and self._anchor_top is not None,
                w=w, h=h, work_area=work_area, scale=self.scale,
            )

        self._current_size, self._current_pos = (w, h), (px, py)
        self.window._rounded_radius = radius
        if w > prev_w or h > prev_h:
            set_rounded_region(self.window, radius, width=w, height=h, redraw=False)
        self._set_window_geometry(f"{w}x{h}+{px}+{py}")
        self._cancel_after(self.window, "_region_after")

        def _apply_region() -> None:
            self._region_after = None
            if not self._closed and self.window.winfo_exists():
                set_rounded_region(self.window, radius, width=w, height=h, redraw=True)

        self._region_after = self.window.after_idle(_apply_region)

    def _draw_phase_indicator(self, *args: Any, **kwargs: Any) -> None:
        _r.draw_phase_indicator(self, *args, **kwargs)

    def _redraw(self) -> None:
        (_r.draw_expanded_island if self._expanded else _r.draw_collapsed_island)(self)

    def _redraw_collapsed(self) -> None:
        _r.draw_collapsed_island(self)

    def _redraw_expanded(self) -> None:
        _r.draw_expanded_island(self)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._dragged or FloatingMenu.active() is not None:
            return
        self._cancel_after(self.root, "_hover_leave_after")
        if not self._expanded and self._hover_enter_after is None:
            self._hover_enter_after = self.root.after(180, self._hover_expand)

    def _on_leave(self, _event: tk.Event) -> None:
        had_footer = self._hover_action is not None or getattr(self, "_press_action", None) is not None
        if had_footer:
            self._hover_action = None
            self._press_action = None
            try:
                if hasattr(self.canvas, "configure"):
                    self.canvas.configure(cursor="")
            except tk.TclError:
                pass
            if self._expanded:
                driver = getattr(self, "_footer_driver", None)
                if driver is not None:
                    driver.set_pressed(False)
                    driver.set_hover(False)
                else:
                    _r.update_footer_hover(self)
            else:
                self._reset_footer_driver()
        self._cancel_after(self.root, "_hover_enter_after")
        if not self._dragged and self._expanded and not self._pinned and self._hover_leave_after is None:
            self._hover_leave_after = self.root.after(260, self._hover_collapse)

    def _hit_action(self, x: float, y: float) -> str | None:
        return next((a for a, (x1, y1, x2, y2) in self._action_rects.items() if x1 <= x <= x2 and y1 <= y <= y2), None)

    def _on_motion(self, event: tk.Event) -> None:
        if not self._expanded:
            if self._hover_action is not None or getattr(self, "_press_action", None) is not None:
                self._hover_action = None
                self._press_action = None
                self._footer_last_action = None
                self._reset_footer_driver()
                try:
                    if hasattr(self.canvas, "configure"):
                        self.canvas.configure(cursor="")
                except tk.TclError:
                    pass
            return
        hovered = self._hit_action(event.x, event.y)
        if hovered != self._hover_action:
            self._hover_action = hovered
            self.canvas.configure(cursor="hand2" if hovered else "")
            driver = getattr(self, "_footer_driver", None)
            if driver is not None:
                if hovered is not None:
                    self._footer_last_action = hovered
                    if not motion_tk.prefers_reduced_motion():
                        driver.snap(0.25, 1.0 if getattr(self, "_press_action", None) == hovered else 0.0)
                    driver.set_hover(True)
                else:
                    driver.set_hover(False)
            else:
                _r.update_footer_hover(self)

    def _hover_expand(self) -> None:
        self._hover_enter_after = None
        if not self._closed and self._visible and not self._expanded and not self._dragged and FloatingMenu.active() is None:
            self._set_expanded(True)

    def _hover_collapse(self) -> None:
        self._hover_leave_after = None
        if not self._closed and self._visible and self._expanded and not self._pinned and not self._dragged:
            self._set_expanded(False)

    def _on_press(self, event: tk.Event) -> None:
        self._cancel_hover_timers()
        self._press_snap_target = self._snap_to_pos
        self._snap_anim.stop()
        self._snap_from_pos = self._snap_to_pos = None
        ex, ey = getattr(event, "x", None), getattr(event, "y", None)
        if self._expanded and ex is not None and ey is not None:
            hit = self._hit_action(ex, ey)
            if hit is not None:
                self._press_action = hit
                self._hover_action = hit
                self._footer_last_action = hit
                driver = getattr(self, "_footer_driver", None)
                if driver is not None:
                    driver.set_pressed(True)
                else:
                    _r.update_footer_hover(self)
        self._drag_press = (event.x_root, event.y_root, self.window.winfo_x(), self.window.winfo_y())
        self._dragged = False

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_press is None:
            return
        sx, sy, wx, wy = self._drag_press
        dx, dy = event.x_root - sx, event.y_root - sy
        if not self._dragged and abs(dx) + abs(dy) < self.DRAG_THRESHOLD:
            return
        if not self._dragged:
            self._dragged = True
            self._press_snap_target = None
            had_footer = (
                self._hover_action is not None
                or getattr(self, "_press_action", None) is not None
            )
            if had_footer:
                self._hover_action = None
                self._press_action = None
                try:
                    if hasattr(self.canvas, "configure"):
                        self.canvas.configure(cursor="")
                except tk.TclError:
                    pass
                driver = getattr(self, "_footer_driver", None)
                if driver is not None:
                    driver.set_pressed(False)
                    driver.set_hover(False)
                elif self._expanded:
                    _r.update_footer_hover(self)
            self._cancel_hover_timers()
            self._snap_anim.stop()
            self._snap_from_pos = self._snap_to_pos = None
        raw_x, raw_y = wx + dx, wy + dy
        w, h = self._current_size
        work_area, is_primary = self._work_area_at(round(raw_x + w / 2.0), round(raw_y + h / 2.0))
        ev = evaluate_top_center_snap(
            raw_x, raw_y, w, h, self._last_compact_size[0], work_area, self.scale,
            was_engaged=self._snap_engaged, is_primary=is_primary,
        )
        prev_engaged = self._snap_engaged
        self._snap_engaged, self._snap_strength, self._snap_eval = ev.engaged, ev.strength, ev
        if ev.engaged:
            self._snap_indicator_strength = max(0.35, ev.strength)
        self._anchor_cx = self._anchor_top = None
        self._current_pos = (ev.display_x, ev.display_y)
        self._set_window_geometry(f"+{ev.display_x}+{ev.display_y}")
        if ev.engaged != prev_engaged:
            self._set_snap_indicator(ev.engaged)

    def _on_release(self, event: tk.Event) -> None:
        was_dragged, snap_ev = self._dragged, self._snap_eval
        press_snap_target = self._press_snap_target
        was_snapped = self._snap_engaged and snap_ev is not None and snap_ev.engaged
        self._drag_press = self._snap_eval = self._press_snap_target = None
        self._dragged = False
        if getattr(self, "_press_action", None) is not None:
            self._press_action = None
            self._reset_footer_driver()
        if was_dragged:
            w, h = self._current_size
            compact_w, compact_h = self._last_compact_size
            if was_snapped and snap_ev is not None:
                start_pos = self._current_pos or (self.window.winfo_x(), self.window.winfo_y())
                self._snap_indicator_strength = max(0.35, snap_ev.strength)
                self._snap_engaged, self._snap_strength = False, 0.0
                save_pos = self._commit_snap_position(snap_ev)
                self._snap_from_pos, self._snap_to_pos = start_pos, (snap_ev.dock_x, snap_ev.dock_y)
                self._set_snap_indicator(False)
                self._glide_to(snap_ev.dock_x, snap_ev.dock_y)
                self.on_save_position(*save_pos)
                return
            self._snap_engaged, self._snap_strength = False, 0.0
            x, y = self._current_pos if self._current_pos is not None else (self.window.winfo_x(), self.window.winfo_y())
            work_area, _ = self._work_area_at(round(x + w / 2.0), round(y + h / 2.0))
            clamped_x, clamped_y, compact_x, anchor_cx, anchor_top = resolve_dropped_position(
                x, y, w, h, compact_w, compact_h, work_area,
                centered_anchor=self._expanded or self._morph_from_size is not None,
            )
            if anchor_cx is not None:
                self._anchor_cx, self._anchor_top = anchor_cx, anchor_top
            self._pos = (compact_x, clamped_y)
            if (clamped_x, clamped_y) != (x, y):
                self._glide_to(clamped_x, clamped_y)
            self.on_save_position(compact_x, clamped_y)
            return

        if press_snap_target is not None:
            self._current_pos = press_snap_target
        if self._expanded:
            action = self._hit_action(event.x, event.y)
            self._cancel_hover_timers()
            self._pinned = False
            self._set_expanded(False)
            if action == "details":
                self._defer_action(self.on_open)()
            elif action == "settings" and self.on_open_settings is not None:
                self._defer_action(self.on_open_settings)()
        else:
            self._pinned = True
            self._set_expanded(True)

    def _defer_action(self, callback: Callable[[], None]) -> Callable[[], None]:
        def dispatch() -> None:
            def run() -> None:
                if not self._closed:
                    callback()
            try:
                self.root.after(0, run)
            except tk.TclError:
                pass
        return dispatch

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            try:
                self._context_menu.close()
            except tk.TclError:
                pass
            self._context_menu = None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or self._menu_open:
            return "break"
        self._cancel_hover_timers()
        self._destroy_context_menu()
        items: list[MenuEntry] = [
            MenuAction("打开详细用量", self.on_open, icon="details", primary=True),
            MenuAction("吸附到顶部中央", self.snap_to_top_center, icon="snap"),
        ]
        if self.on_open_settings is not None:
            items.append(MenuAction("Agent 监控设置…", self.on_open_settings, icon="settings"))
        if self.on_hide is not None:
            items.append(MenuSeparator())
            items.append(MenuAction("隐藏悬浮胶囊", self.on_hide, icon="hide", danger=True))
        menu = FloatingMenu(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            items=items,
            min_width=212,
        )
        self._context_menu = menu
        self._menu_open = True
        try:
            menu.popup(event.x_root, event.y_root, align_x="left", align_y="below")
        finally:
            self._menu_open = False
        return "break"
