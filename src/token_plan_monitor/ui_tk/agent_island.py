"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, date, datetime
from typing import Any, Literal

from PIL import ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import island_headline_info, visible_hud_sessions
from ..agent.presentation import plan_island_rows as _plan_island_rows  # noqa: F401
from ..metered.token_stats import TokenIslandSummary
from . import agent_island_controller as _ctrl
from . import agent_island_renderer as _r
from . import motion as motion_tk
from .aa_text import clear_aa_text_meta
from .agent_island_renderer import ISLAND_COMPACT_H, ISLAND_COMPACT_RADIUS, ISLAND_EXPANDED_RADIUS
from .agent_island_snap import (
    TOP_MARGIN_DP,
    SnapEvaluation,
    clamp_island_position,
    evaluate_top_center_snap,
    resolve_island_position,
)
from .agent_island_tokens import collapsed_token_render_unchanged
from .popup_menu import FloatingMenu
from .typography import make_font_bundle, px_size
from .win32_display import dpi_scale, native_handle, window_work_area, work_area_for_point
from .win32_effects import (
    DWMWCP_ROUND,
    apply_window_effects,
    hide_from_taskbar,
    install_window_effects,
    set_rounded_region,
)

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
        on_open_tokens: Callable[..., None] | None = None,
    ) -> None:
        self.root, self.colors, self.font_family = root, colors, font_family
        self.on_open, self.on_save_position = on_open, on_save_position
        self.on_open_settings, self.on_hide = on_open_settings, on_hide
        self.on_open_tokens = on_open_tokens
        self.scale = dpi_scale(root)
        self._font_bundle = make_font_bundle(font_family, root)
        self._apply_fonts(self.scale)
        self._pos = initial_pos
        self._drag_press: tuple[int, int, int, int] | None = None
        self._dragged = self._dirty_during_drag = self._visible = self._closed = self._menu_open = False
        self._expanded = self._pinned = self._show_idle = self._snap_engaged = False
        self._show_enabled = True
        self._context_menu: FloatingMenu | None = None
        self._hover_enter_after = self._hover_leave_after = self._region_after = None
        self._action_rects: dict[str, tuple[float, float, float, float]] = {}
        self._footer_action_meta: dict[str, tuple[Any, ...]] = {}
        self._token_row_meta: dict[str, tuple[Any, ...]] = {}
        self._token_header_right_meta: tuple[Any, ...] | None = None
        self._token_row_hover_photos: list[ImageTk.PhotoImage] = []
        self._footer_pill_photos: list[ImageTk.PhotoImage] = []
        self._hover_action: str | None = None
        self._press_action: str | None = None
        self._footer_last_action: str | None = None
        self._footer_hover_t = 0.0
        self._footer_press_t = 0.0
        self._photo: ImageTk.PhotoImage | None = None
        self._hover_pill_photo: ImageTk.PhotoImage | None = None
        self._pill_images: list[ImageTk.PhotoImage] = []
        self._icon_images: list[ImageTk.PhotoImage] = []
        self._brand_images: list[ImageTk.PhotoImage] = []
        self._pulse_dot_photos: list[ImageTk.PhotoImage] = []
        self._last_snapshot = AgentActivitySnapshot()
        self._last_state_sig: tuple[Any, ...] | None = None
        self._token_summary: TokenIslandSummary | None = None
        self._token_summary_date: date | None = None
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
        self._pulse_dots: list[tuple[Any, ...]] = []
        self._wave_bars: list[tuple[Any, ...]] = []
        self._elapsed_items: list[tuple[int, datetime | None, str]] = []
        self._last_subagent_count = 0

        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.resizable(False, False)
        self.window.pack_propagate(False)
        self.window.attributes("-topmost", True)
        island_bg, island_border = colors.get("island_surface", colors["card"]), colors.get("island_border", colors["border"])
        self.window.configure(background=island_bg)
        self.window._rounded_radius = init_rad
        self.canvas = tk.Canvas(self.window, width=init_w, height=init_h, bg=island_bg, highlightthickness=0, borderwidth=0)
        self.canvas.pack(fill="both", expand=True)
        install_window_effects(self.window, colors["surface"], init_rad, glass=False, corner_preference=DWMWCP_ROUND, border_color=island_border)
        self.window.bind("<Configure>", self._on_configure, add=True)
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
        island_bg, island_border = colors.get("island_surface", colors["card"]), colors.get("island_border", colors["border"])
        self.window.configure(background=island_bg)
        self.window._material_surface, self.window._dwm_border_color = colors["surface"], island_border
        self.window._rounded_region_key = None
        self._last_state_sig = None
        for attr in ("_hover_step_photos", "_pulse_photo_cache"):
            if hasattr(self, attr):
                getattr(self, attr).clear()
        self._reset_footer_driver(1.0 if self._hover_action else 0.0, 1.0 if getattr(self, "_press_action", None) else 0.0)
        if self._visible:
            self._redraw()
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
            apply_window_effects(self.window, colors["surface"], glass=False, corner_preference=DWMWCP_ROUND, border_color=island_border)
            set_rounded_region(self.window, radius, width=self._current_size[0], height=self._current_size[1])

    def needs_token_clock_tick(self, now: datetime | None = None) -> bool:
        summary = getattr(self, "_token_summary", None)
        if summary is None:
            return True
        if (now or datetime.now(UTC)).astimezone().date() != getattr(self, "_token_summary_date", None):
            return True
        return bool(summary.is_live or summary.recent_delta > 0)

    def _sync_pulse(self) -> None:
        if self._closed or not self._visible:
            self._pulse.set_active(False)
            return
        sessions = visible_hud_sessions(self._last_snapshot, include_idle=self._show_idle) if self._show_enabled else ()
        has_active_agent = any(s.phase in ("running", "waiting_approval") for s in sessions)
        summary = getattr(self, "_token_summary", None)
        token_live = bool(self._expanded and summary is not None and summary.is_live)
        self._pulse.set_active(has_active_agent or token_live)

    def _refresh_visible_geometry(self) -> bool:
        target = _r.compute_target_geometry(self)
        if target is not None:
            target_size = (target[0], target[1])
            if target_size != self._current_size and (
                not self._morph_anim.is_running or self._morph_target_size != target_size
            ):
                self._begin_morph(target_size, animate=True)
                return True
            if (
                target_size == self._current_size
                and self._morph_anim.is_running
                and self._morph_target_size != target_size
            ):
                self._morph_anim.stop()
                self._morph_from_size = self._morph_target_size = None
                if not self._expanded and self._pos == (None, None):
                    self._anchor_cx = self._anchor_top = None
        return False

    def update_token_summary(self, summary: TokenIslandSummary | None) -> None:
        self._token_summary_date = datetime.now().astimezone().date()
        prev = self._token_summary
        if self._closed or summary == prev:
            return
        if self._visible and not self._expanded and not self._dragged:
            info = island_headline_info(self._last_snapshot, include_idle=self._show_idle)
            if collapsed_token_render_unchanged(self, info, prev, summary):
                self._sync_pulse()
                return
        else:
            self._token_summary = summary
        if self._visible and self._dragged:
            self._dirty_during_drag = True
        elif self._visible and not self._dragged and not self._refresh_visible_geometry():
            self._redraw()
        self._sync_pulse()

    def update_state(self, snapshot: AgentActivitySnapshot, *, enabled: bool, show_idle: bool) -> None:
        if self._closed:
            return
        sig = (snapshot, bool(enabled), bool(show_idle), self._expanded, self._visible, self._pinned)
        if sig == getattr(self, "_last_state_sig", None) and not self._morph_anim.is_running:
            return
        self._last_state_sig = sig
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

        if prev_visible and self._dragged:
            self._dirty_during_drag = True
        elif prev_visible and not self._dragged:
            if self._refresh_visible_geometry():
                self._sync_pulse()
                return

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
        self._sync_pulse()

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
        with suppress(tk.TclError):
            self.window.geometry(spec)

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
        if not self._snap_anim.is_running and getattr(self, "_dirty_during_drag", False):
            self._sync_after_drag()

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
        with suppress(tk.TclError):
            if hasattr(self.canvas, "configure"):
                self.canvas.configure(cursor="")
        target = _r.compute_target_geometry(self)
        self._begin_morph((target[0], target[1]) if target is not None else None, animate=self._visible)
        self._sync_pulse()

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
            with suppress(tk.TclError):
                widget.after_cancel(handle)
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
        self._hover_action = self._press_action = self._footer_last_action = None
        self._reset_footer_driver()
        with suppress(tk.TclError):
            if hasattr(self.canvas, "configure"):
                self.canvas.configure(cursor="")

    def hide(self) -> None:
        was_visible = self._visible
        self._visible = self._dragged = False
        self._drag_press = self._press_snap_target = None
        self._stop_runtime()
        self._badge_flash = self._morph_progress = 0.0
        self._morph_anim.stop()
        self._morph_anim.current = self._morph_anim.target = 0.0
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
        for attr in ("_hover_step_photos", "_pulse_photo_cache", "_pill_images", "_icon_images", "_brand_images", "_pulse_dot_photos"):
            obj = getattr(self, attr, None)
            if obj is not None:
                obj.clear()
        clear_aa_text_meta(getattr(self, "canvas", None))
        self._destroy_context_menu()
        with suppress(tk.TclError):
            self.window.destroy()

    def _ensure_positioned(self, w: int | None = None, h: int | None = None, radius: int | None = None) -> None:
        prev_size, prev_pos = self._current_size, self._current_pos
        if w is None or h is None:
            w, h = self.canvas.winfo_reqwidth(), self.canvas.winfo_reqheight()
        if radius is None:
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
        if (self._dragged or self._snap_from_pos is not None) and prev_pos is not None:
            px, py = prev_pos
        else:
            work_area, _ = self._work_area_for_layout(w, h)
            px, py = resolve_island_position(
                self._pos, self._anchor_cx, self._anchor_top,
                use_anchor=self._anchor_cx is not None and self._anchor_top is not None,
                w=w, h=h, work_area=work_area, scale=self.scale,
            )
        self._current_size, self._current_pos = (w, h), (px, py)
        self.window._rounded_radius = radius
        if (w, h) == prev_size and (px, py) == prev_pos:
            with suppress(AttributeError, OSError, tk.TclError):
                if getattr(self.window, "_rounded_region_key", None) == (native_handle(self.window), w, h, int(radius)):
                    return
        self._set_window_geometry(f"{w}x{h}+{px}+{py}")
        if w > prev_size[0] or h > prev_size[1]:
            set_rounded_region(self.window, radius, width=w, height=h, redraw=True)
        self._cancel_after(self.window, "_region_after")

        def _apply_region() -> None:
            self._region_after = None
            if not self._closed and self.window.winfo_exists():
                set_rounded_region(self.window, radius, width=w, height=h, redraw=True)

        self._region_after = self.window.after_idle(_apply_region)

    def _draw_phase_indicator(self, *args: Any, **kwargs: Any) -> None:
        _r.draw_phase_indicator(self, *args, **kwargs)

    def _on_configure(self, event: tk.Event) -> None:
        if event.widget == self.window:
            self._sync_dpi_scale()

    def _apply_fonts(self, scale: float) -> None:
        bundle, root = getattr(self, "_font_bundle", None), getattr(self, "root", None)
        if bundle is None or root is None:
            return
        s = max(0.5, float(scale))
        font_specs: tuple[tuple[str, str, int, Literal["normal", "bold"]], ...] = (
            ("_bold_font", bundle.ui, 12, "bold"), ("_meta_font", bundle.ui, 12, "normal"),
            ("_badge_font", bundle.ui, 11, "bold"), ("_num_font", bundle.numeric, 12, "normal"),
            ("_num_bold_font", bundle.numeric, 12, "bold"), ("_detail_font", bundle.ui, 11, "normal"),
        )
        for attr, fam, px, wt in font_specs:
            existing = getattr(self, attr, None)
            if isinstance(existing, tkfont.Font):
                existing.configure(family=fam, size=px_size(px, s), weight=wt)
            else:
                setattr(self, attr, tkfont.Font(root=root, family=fam, size=px_size(px, s), weight=wt))

    def _sync_dpi_scale(self) -> bool:
        if self._closed or not self.window.winfo_exists():
            return False
        new_scale = dpi_scale(self.window)
        if abs(new_scale - self.scale) < 1e-3:
            return False
        self.scale = new_scale
        self._apply_fonts(new_scale)
        if hasattr(self, "_hover_step_photos"):
            self._hover_step_photos.clear()
        if hasattr(self, "_pulse_photo_cache"):
            self._pulse_photo_cache.clear()
        if self._expanded and hasattr(self, "_last_snapshot"):
            info = island_headline_info(self._last_snapshot, include_idle=self._show_idle)
            if info.headline:
                self._last_compact_size = _r.measure_collapsed_size(self, info)
        self._last_state_sig = None
        self.window._rounded_region_key = None
        self._redraw()
        radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * new_scale)
        set_rounded_region(self.window, radius, width=self._current_size[0], height=self._current_size[1])
        return True

    def _redraw(self) -> None:
        (_r.draw_expanded_island if self._expanded else _r.draw_collapsed_island)(self)

    def _redraw_collapsed(self) -> None:
        _r.draw_collapsed_island(self)

    def _redraw_expanded(self) -> None:
        _r.draw_expanded_island(self)

    def _on_enter(self, event: tk.Event) -> None: _ctrl.on_enter(self, event)
    def _on_leave(self, event: tk.Event) -> None: _ctrl.on_leave(self, event)
    def _hit_action(self, x: float, y: float) -> str | None:
        return next((a for a, (x1, y1, x2, y2) in self._action_rects.items() if x1 <= x <= x2 and y1 <= y <= y2), None)
    def _on_motion(self, event: tk.Event) -> None: _ctrl.on_motion(self, event)
    def _on_press(self, event: tk.Event) -> None: _ctrl.on_press(self, event)
    def _on_drag(self, event: tk.Event) -> None: _ctrl.on_drag(self, event)
    def _show_menu(self, event: tk.Event) -> str: return _ctrl.show_menu(self, event)

    def _hover_expand(self) -> None:
        self._hover_enter_after = None
        if not self._closed and self._visible and not self._expanded and not self._dragged and FloatingMenu.active() is None:
            self._set_expanded(True)

    def _hover_collapse(self) -> None:
        self._hover_leave_after = None
        if not self._closed and self._visible and self._expanded and not self._pinned and not self._dragged:
            self._set_expanded(False)

    def _sync_after_drag(self) -> None:
        if getattr(self, "_dirty_during_drag", False) and not self._snap_anim.is_running:
            self._dirty_during_drag = False
            if not self._refresh_visible_geometry():
                self._redraw()
        self._sync_pulse()

    def _on_release(self, event: tk.Event) -> None:
        was_dragged = self._dragged
        _ctrl.on_release(self, event)
        if was_dragged and self._visible and not self._closed:
            self._sync_after_drag()

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            with suppress(tk.TclError):
                self._context_menu.close()
            self._context_menu = None
