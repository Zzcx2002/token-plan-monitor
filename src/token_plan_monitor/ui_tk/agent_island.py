"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping
from math import pi, sin

from PIL import Image, ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import (
    PHASE_LABELS,
    island_headline_info,
    visible_hud_sessions,
)
from ..agent.presentation import (
    plan_island_rows as _plan_island_rows,  # noqa: F401
)
from . import motion as motion_tk
from .agent_island_renderer import draw_expanded_island
from .tk_icons import phase_icon_image, subagent_branch_image
from .tk_surfaces import (
    mix_color,
    pill_photo,
    rounded_photo,
)
from .win32_display import dpi_scale, window_work_area
from .win32_effects import (
    apply_window_effects,
    hide_from_taskbar,
    install_window_effects,
    set_rounded_region,
)

ISLAND_MAX_ROWS = 6
ISLAND_COMPACT_MIN_W = 168
ISLAND_COMPACT_MAX_W = 300
ISLAND_COMPACT_H = 32
ISLAND_EXPANDED_MIN_W = 344
ISLAND_EXPANDED_EXTRA_W = 36
ISLAND_COMPACT_RADIUS = 16
ISLAND_EXPANDED_RADIUS = 14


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
        on_save_position: Callable[[int, int], None],
        initial_pos: tuple[int | None, int | None] = (None, None),
        on_open_settings: Callable[[], None] | None = None,
        on_hide: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.colors = colors
        self.font_family = font_family
        self.on_open = on_open
        self.on_save_position = on_save_position
        self.on_open_settings = on_open_settings
        self.on_hide = on_hide
        self.scale = dpi_scale(root)
        self._bold_font = tkfont.Font(root=root, family=font_family, size=9, weight="bold")
        self._meta_font = tkfont.Font(root=root, family=font_family, size=9)
        self._badge_font = tkfont.Font(root=root, family=font_family, size=8, weight="bold")
        self._pos = initial_pos
        self._drag_press: tuple[int, int, int, int] | None = None
        self._dragged = False
        self._photo: ImageTk.PhotoImage | None = None
        self._visible = False
        self._closed = False
        self._menu_open = False
        self._context_menu: tk.Menu | None = None
        self._expanded = False
        self._pinned = False
        self._hover_enter_after: str | None = None
        self._hover_leave_after: str | None = None
        self._region_after: str | None = None
        self._action_rects: dict[str, tuple[float, float, float, float]] = {}
        self._hover_action: str | None = None
        self._pill_images: list[ImageTk.PhotoImage] = []
        self._icon_images: list[ImageTk.PhotoImage] = []
        self._last_snapshot = AgentActivitySnapshot()
        self._show_enabled = True
        self._show_idle = False
        init_w = round(210 * self.scale)
        init_h = round(ISLAND_COMPACT_H * self.scale)
        init_rad = round(ISLAND_COMPACT_RADIUS * self.scale)
        self._current_size: tuple[int, int] = (init_w, init_h)
        self._current_pos: tuple[int, int] | None = None
        self._last_compact_size: tuple[int, int] = (init_w, init_h)
        self._morph_progress = 0.0
        self._morph_from_size: tuple[int, int] | None = None
        self._morph_from_val: float = 0.0
        self._morph_to_val: float = 0.0
        self._morph_from_radius: float = float(init_rad)
        self._anchor_cx: float | None = None
        self._anchor_top: int | None = None
        self._pulse_phase = 0.0
        self._pulse_dots: list[tuple[int, str]] = []
        self._wave_bars: list[tuple[int, float, float, float, int]] = []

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
            self.window, width=init_w, height=init_h, bg=colors["surface"],
            highlightthickness=0, borderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)
        install_window_effects(self.window, colors["surface"], init_rad)

        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._show_menu)

        self._morph_anim = motion_tk.ValueAnimator(
            self.canvas, self._on_morph_frame,
            duration_ms=motion_tk.DUR_STANDARD, easing=motion_tk.ease_move, initial=0.0,
        )
        self._pulse = motion_tk.PulseDriver(self.canvas, self._on_pulse_frame)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        if self._closed or not self.window.winfo_exists():
            return
        self.colors = colors
        self.window.configure(background=colors["surface"])
        self.window._material_surface = colors["surface"]
        self.window._rounded_region_key = None
        if self._visible:
            self._redraw()
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
            apply_window_effects(self.window, colors["surface"])
            set_rounded_region(
                self.window, radius,
                width=self._current_size[0], height=self._current_size[1],
            )

    def update_state(
        self,
        snapshot: AgentActivitySnapshot,
        *,
        enabled: bool,
        show_idle: bool,
    ) -> None:
        if self._closed:
            return
        self._last_snapshot = snapshot
        self._show_enabled = bool(enabled)
        self._show_idle = bool(show_idle)
        sessions = visible_hud_sessions(snapshot, include_idle=show_idle) if enabled else ()
        if not sessions:
            self.hide()
            return
        self._redraw()
        if not self._visible:
            self._visible = True
            self.window.deiconify()
            self.window.attributes("-topmost", True)
        has_active = any(s.phase in ("running", "waiting_approval") for s in sessions)
        self._pulse.set_active(has_active)

    def _on_pulse_frame(self, phase: float) -> None:
        self._pulse_phase = phase
        pulse_dots = getattr(self, "_pulse_dots", ())
        wave_bars = getattr(self, "_wave_bars", ())
        if not self._visible or self._closed or (not pulse_dots and not wave_bars):
            return
        surface = self.colors.get("island_surface", self.colors["card_top"])
        for item_id, base_color in pulse_dots:
            color = mix_color(base_color, surface, 0.45 * phase) if phase > 0 else base_color
            try:
                self.canvas.itemconfigure(item_id, fill=color)
            except tk.TclError:
                pass
        for item_id, bx, cy, max_half_h, idx in wave_bars:
            amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * phase + idx * 2.094))
            hh = max(1.5, max_half_h * amp)
            try:
                self.canvas.coords(item_id, bx, cy - hh, bx, cy + hh)
            except tk.TclError:
                pass

    def _on_morph_frame(self, progress: float) -> None:
        self._morph_progress = progress
        if not self._morph_anim.is_running:
            self._morph_from_size = None
            if not self._expanded:
                self._anchor_cx = None
                self._anchor_top = None
        if self._visible and not self._closed:
            self._redraw()

    def _set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        cur_w, cur_h = self._current_size
        if expanded and self._anchor_cx is None:
            left, top, right, _bottom = window_work_area(self.window)
            if self._current_pos is not None:
                cx_x, cy_y = self._current_pos
                self._anchor_cx = cx_x + cur_w / 2.0
                self._anchor_top = cy_y
            elif self._pos[0] is not None and self._pos[1] is not None:
                self._anchor_cx = self._pos[0] + cur_w / 2.0
                self._anchor_top = self._pos[1]
            else:
                self._anchor_cx = (left + right) / 2.0
                self._anchor_top = top + round(10 * self.scale)
        self._morph_from_size = (cur_w, cur_h)
        self._morph_from_val = self._morph_anim.current
        self._morph_to_val = 1.0 if expanded else 0.0
        self._morph_from_radius = float(round(
            (ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale
        ))
        self._expanded = expanded
        self._hover_action = None
        if self._visible:
            self._morph_anim.animate_to(self._morph_to_val)
        else:
            self._morph_anim.snap(self._morph_to_val)

    def _interpolate_morph(self, target_w: int, target_h: int, target_radius: int) -> tuple[int, int, int]:
        if self._morph_from_size is None:
            return target_w, target_h, target_radius
        span = self._morph_to_val - self._morph_from_val
        if abs(span) < 1e-6:
            return target_w, target_h, target_radius
        u = max(0.0, min(1.0, (self._morph_progress - self._morph_from_val) / span))
        fw, fh = self._morph_from_size
        w = max(40, round(fw + (target_w - fw) * u))
        h = max(24, round(fh + (target_h - fh) * u))
        rad = max(4, round(self._morph_from_radius + (target_radius - self._morph_from_radius) * u))
        return w, h, rad

    def tick_clock(self) -> None:
        if self._visible and not self._closed:
            self._redraw()

    def _cancel_hover_timers(self) -> None:
        for attr in ("_hover_enter_after", "_hover_leave_after"):
            handle = getattr(self, attr, None)
            if handle is not None:
                try:
                    self.root.after_cancel(handle)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def _cancel_region_timer(self) -> None:
        if self._region_after is not None:
            try:
                self.window.after_cancel(self._region_after)
            except tk.TclError:
                pass
            self._region_after = None

    def hide(self) -> None:
        self._cancel_hover_timers()
        self._cancel_region_timer()
        self._pulse.set_active(False)
        self._morph_anim.snap(0.0)
        self._morph_from_size = None
        self._morph_from_val = 0.0
        self._morph_to_val = 0.0
        self._anchor_cx = None
        self._anchor_top = None
        self._expanded = False
        self._pinned = False
        self.window._rounded_region_key = None
        if self._visible:
            self._visible = False
            self.window.withdraw()

    def close(self) -> None:
        self._closed = True
        self._cancel_hover_timers()
        self._cancel_region_timer()
        self._pulse.set_active(False)
        self._morph_anim.stop()
        self._destroy_context_menu()
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _ensure_positioned(
        self,
        w: int | None = None,
        h: int | None = None,
        radius: int | None = None,
    ) -> None:
        prev_w, prev_h = self._current_size
        if w is None or h is None:
            w = self.canvas.winfo_reqwidth()
            h = self.canvas.winfo_reqheight()
        if radius is None:
            radius = round((ISLAND_EXPANDED_RADIUS if self._expanded else ISLAND_COMPACT_RADIUS) * self.scale)
        left, top, right, bottom = window_work_area(self.window)
        px, py = self._pos
        if self._anchor_cx is not None and self._anchor_top is not None and (
            self._expanded or self._morph_from_size is not None
        ):
            px = round(self._anchor_cx - w / 2.0)
            py = self._anchor_top
        elif px is None or py is None:
            px = max(left + 8, round((left + right - w) / 2))
            py = top + round(10 * self.scale)
        px = max(left, min(max(left, right - w), px))
        py = max(top, min(max(top, bottom - h), py))

        self._current_size = (w, h)
        self._current_pos = (px, py)
        self.window._rounded_radius = radius
        if w > prev_w or h > prev_h:
            set_rounded_region(self.window, radius, width=w, height=h, redraw=False)
        self.window.geometry(f"{w}x{h}+{px}+{py}")
        self._cancel_region_timer()

        def _apply_region() -> None:
            self._region_after = None
            if not self._closed and self.window.winfo_exists():
                set_rounded_region(self.window, radius, width=w, height=h, redraw=True)

        self._region_after = self.window.after_idle(_apply_region)

    def _phase_color(self, phase: str, *, is_subagent: bool = False) -> str:
        c = self.colors
        if is_subagent and phase == "running":
            return c["subagent"]
        return {
            "waiting_approval": c["warning"],
            "running": c["accent"],
            "completed": c["success"],
        }.get(phase, c["muted"])

    @staticmethod
    def _row_status_text(session) -> str:
        phase_text = PHASE_LABELS.get(session.phase, session.phase)
        detail = (session.detail or "").strip()
        if detail.startswith(f"{phase_text} · "):
            detail = detail[len(phase_text) + 3 :].strip()
        if detail and detail != phase_text:
            return f"{phase_text} · {detail}"
        return phase_text

    def _draw_phase_indicator(
        self,
        cx: float,
        cy: float,
        phase: str,
        *,
        is_subagent: bool = False,
        size: float = 12.0,
        surface: str = "",
    ) -> None:
        s = self.scale
        dot_color = self._phase_color(phase, is_subagent=is_subagent)
        if phase == "running":
            bar_w = max(2, round(2.2 * s))
            gap = max(2, round(1.8 * s))
            max_h = max(8.0, 10.5 * s)
            total_w = 3 * bar_w + 2 * gap
            start_x = cx - total_w / 2.0 + bar_w / 2.0
            base_ratios = (0.48, 0.92, 0.62)
            for idx, ratio in enumerate(base_ratios):
                bx = start_x + idx * (bar_w + gap)
                hh = (max_h / 2.0) * ratio
                bar_id = self.canvas.create_line(
                    bx, cy - hh, bx, cy + hh,
                    fill=dot_color, width=bar_w, capstyle="round",
                )
                self._wave_bars.append((bar_id, bx, cy, max_h / 2.0, idx))
            return
        icon_sz = max(9, round(size * s))
        img = phase_icon_image(phase, icon_sz, dot_color)
        photo = ImageTk.PhotoImage(img, master=self.canvas)
        self._icon_images.append(photo)
        self.canvas.create_image(cx, cy, image=photo, anchor="center")

    def _draw_phase_dot(
        self,
        cx: float,
        cy: float,
        phase: str,
        *,
        is_subagent: bool = False,
        radius: float = 3.5,
        surface: str,
    ) -> None:
        self._draw_phase_indicator(
            cx, cy, phase, is_subagent=is_subagent, size=max(10.0, radius * 3.0), surface=surface,
        )

    def _draw_pill_badge(
        self,
        x1: float,
        cy: float,
        text: str,
        *,
        fill: str,
        outline: str | None = None,
        text_color: str,
        background: str,
        height: int,
        min_w: float = 20.0,
        pad_x: float = 10.0,
        max_w: float | None = None,
        icon: Image.Image | None = None,
    ) -> float:
        s = self.scale
        icon_extra = (icon.width + round(3 * s)) if icon is not None else 0
        label = (
            self._fit_text(text, self._badge_font, max(12.0, max_w - pad_x * s - icon_extra))
            if max_w is not None
            else text
        )
        w = max(round(min_w * s), round(self._badge_font.measure(label) + pad_x * s + icon_extra))
        if max_w is not None:
            w = min(round(max_w), w)
        img = pill_photo(max(18, w), height, fill=fill, outline=outline, background=background, master=self.canvas)
        self._pill_images.append(img)
        self.canvas.create_image(x1, cy - height / 2, image=img, anchor="nw")
        if icon is not None:
            icon_photo = ImageTk.PhotoImage(icon, master=self.canvas)
            self._icon_images.append(icon_photo)
            ix = x1 + (pad_x * s) / 2.0 + icon.width / 2.0
            self.canvas.create_image(ix, cy, image=icon_photo, anchor="center")
            tx = x1 + (pad_x * s) / 2.0 + icon_extra
            self.canvas.create_text(
                tx, cy, text=label, font=self._badge_font, fill=text_color, anchor="w",
            )
        else:
            self.canvas.create_text(
                x1 + w / 2, cy, text=label, font=self._badge_font, fill=text_color, anchor="center",
            )
        return float(w)

    def _fit_text(self, text: str, font: tkfont.Font, max_w: float) -> str:
        if max_w <= 0:
            return ""
        if font.measure(text) <= max_w:
            return text
        if font.measure("…") > max_w:
            return ""
        while len(text) > 1 and font.measure(text + "…") > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def _redraw(self) -> None:
        if self._expanded:
            self._redraw_expanded()
        else:
            self._redraw_collapsed()

    def _redraw_collapsed(self) -> None:
        s, c = self.scale, self.colors
        self._action_rects.clear()
        info = island_headline_info(self._last_snapshot, include_idle=self._show_idle)
        if not info.headline:
            return
        text = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
        sub_tag = f"{info.subagent_count}" if info.subagent_count > 0 else ""
        branch_sz = max(9, round(10 * s))

        elapsed_w = (self._meta_font.measure(info.elapsed) + 10 * s) if info.elapsed else 0
        pill_w = max(round(28 * s), self._badge_font.measure(sub_tag) + branch_sz + round(14 * s)) if sub_tag else 0
        sub_extra = (pill_w + 6 * s) if sub_tag else 0
        text_w = self._bold_font.measure(text)
        target_w = max(
            round(ISLAND_COMPACT_MIN_W * s),
            min(round(ISLAND_COMPACT_MAX_W * s), round(26 * s + text_w + 8 * s + sub_extra + elapsed_w + 10 * s)),
        )
        target_h = round(ISLAND_COMPACT_H * s)
        self._last_compact_size = (target_w, target_h)
        w, h, radius = self._interpolate_morph(target_w, target_h, round(ISLAND_COMPACT_RADIUS * s))
        ox = (w - target_w) / 2.0

        surface = c.get("island_surface", c["card_top"])
        border = c.get("island_border", c.get("border_subtle", c["border"]))
        if info.lead_is_subagent and info.phase == "waiting_approval":
            border = c["warning"]
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(
            w, h, radius=radius, fill=surface, outline=border, background=c["surface"], master=self.canvas,
        )
        self._pill_images = []
        self._icon_images = []
        self._pulse_dots = []
        self._wave_bars = []
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        cy = target_h / 2.0
        self._draw_phase_indicator(
            ox + 15 * s, cy, info.phase, is_subagent=info.lead_is_subagent, size=12.0, surface=surface,
        )

        right_edge = ox + target_w - 10 * s
        if info.elapsed:
            self.canvas.create_text(
                right_edge, cy, text=info.elapsed,
                font=self._meta_font, fill=c["muted"], anchor="e",
            )
            right_edge -= elapsed_w
        if sub_tag:
            ph = max(14, round(target_h - 12 * s))
            px1 = right_edge - pill_w
            self._draw_pill_badge(
                px1, cy, sub_tag,
                fill=c["subagent_surface"], outline=None, text_color=c["subagent"],
                background=surface, height=ph, min_w=28, pad_x=10.0,
                icon=subagent_branch_image(branch_sz, c["subagent"]),
            )
            right_edge = px1 - 6 * s

        shown = self._fit_text(text, self._bold_font, max(40 * s, right_edge - (ox + 26 * s) - 4 * s))
        text_fill = (
            c["warning"]
            if (info.lead_is_subagent and info.phase == "waiting_approval")
            else (c["subagent"] if info.lead_is_subagent else c["text"])
        )
        self.canvas.create_text(ox + 26 * s, cy, text=shown, font=self._bold_font, fill=text_fill, anchor="w")
        self._ensure_positioned(w, h, radius)

    def _redraw_expanded(self) -> None:
        draw_expanded_island(self)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._hover_leave_after is not None:
            try:
                self.root.after_cancel(self._hover_leave_after)
            except tk.TclError:
                pass
            self._hover_leave_after = None
        if not self._expanded and self._hover_enter_after is None:
            self._hover_enter_after = self.root.after(180, self._hover_expand)

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_action is not None:
            self._hover_action = None
            self.canvas.configure(cursor="")
            if self._expanded:
                self._redraw()
        if self._hover_enter_after is not None:
            try:
                self.root.after_cancel(self._hover_enter_after)
            except tk.TclError:
                pass
            self._hover_enter_after = None
        if self._expanded and not self._pinned and self._hover_leave_after is None:
            self._hover_leave_after = self.root.after(260, self._hover_collapse)

    def _on_motion(self, event: tk.Event) -> None:
        if not self._expanded:
            if self._hover_action is not None:
                self._hover_action = None
                self.canvas.configure(cursor="")
            return
        hovered = None
        for action, (x1, y1, x2, y2) in self._action_rects.items():
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                hovered = action
                break
        if hovered != self._hover_action:
            self._hover_action = hovered
            self.canvas.configure(cursor="hand2" if hovered else "")
            self._redraw()

    def _hover_expand(self) -> None:
        self._hover_enter_after = None
        if not self._closed and self._visible and not self._expanded:
            self._set_expanded(True)

    def _hover_collapse(self) -> None:
        self._hover_leave_after = None
        if not self._closed and self._visible and self._expanded and not self._pinned:
            self._set_expanded(False)

    def _on_press(self, event: tk.Event) -> None:
        self._drag_press = (event.x_root, event.y_root, self.window.winfo_x(), self.window.winfo_y())
        self._dragged = False

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_press is None:
            return
        sx, sy, wx, wy = self._drag_press
        dx, dy = event.x_root - sx, event.y_root - sy
        if not self._dragged and abs(dx) + abs(dy) < self.DRAG_THRESHOLD:
            return
        self._dragged = True
        self._anchor_cx = None
        self._anchor_top = None
        self._current_pos = (wx + dx, wy + dy)
        self.window.geometry(f"+{wx + dx}+{wy + dy}")

    def _on_release(self, event: tk.Event) -> None:
        was_dragged = self._dragged
        self._drag_press = None
        self._dragged = False
        if was_dragged:
            x, y = self.window.winfo_x(), self.window.winfo_y()
            cur_w = self._current_size[0]
            compact_w = self._last_compact_size[0]
            if self._expanded or self._morph_from_size is not None:
                compact_x = round(x + (cur_w - compact_w) / 2.0)
                self._anchor_cx = x + cur_w / 2.0
                self._anchor_top = y
            else:
                compact_x = x
            self._pos = (compact_x, y)
            self.on_save_position(compact_x, y)
            return
        if self._expanded:
            for action, (x1, y1, x2, y2) in self._action_rects.items():
                if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                    self._cancel_hover_timers()
                    self._pinned = False
                    self._set_expanded(False)
                    if action == "details":
                        self._defer_action(self.on_open)()
                    elif action == "settings" and self.on_open_settings is not None:
                        self._defer_action(self.on_open_settings)()
                    return
            self._pinned = False
            self._set_expanded(False)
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
                self._context_menu.destroy()
            except tk.TclError:
                pass
            self._context_menu = None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or self._menu_open:
            return "break"
        self._cancel_hover_timers()
        self._destroy_context_menu()
        menu = tk.Menu(self.window, tearoff=False, font=(self.font_family, 9))
        self._context_menu = menu
        menu.add_command(label="打开详细用量", command=self._defer_action(self.on_open))
        if self.on_open_settings is not None:
            menu.add_command(label="Agent 监控设置…", command=self._defer_action(self.on_open_settings))
        if self.on_hide is not None:
            menu.add_separator()
            menu.add_command(label="隐藏悬浮胶囊", command=self._defer_action(self.on_hide))
        self._menu_open = True
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu_open = False
            try:
                menu.grab_release()
            except tk.TclError:
                pass
        return "break"
