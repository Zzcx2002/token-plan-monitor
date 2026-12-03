"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Mapping

from PIL import ImageTk

from . import motion_tk
from .agent_activity import AgentActivitySnapshot
from .agent_presentation import (
    PHASE_LABELS,
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    subagent_display_role,
    visible_hud_sessions,
)
from .ui_graphics import (
    apply_window_effects,
    dpi_scale,
    hide_from_taskbar,
    install_window_effects,
    mix_color,
    pill_photo,
    rounded_photo,
    set_rounded_region,
    window_work_area,
)

ISLAND_MAX_ROWS = 6
ISLAND_COMPACT_MIN_W = 168
ISLAND_COMPACT_MAX_W = 300
ISLAND_COMPACT_H = 32
ISLAND_EXPANDED_MIN_W = 344
ISLAND_EXPANDED_EXTRA_W = 36
ISLAND_COMPACT_RADIUS = 16
ISLAND_EXPANDED_RADIUS = 14


def _plan_island_rows(groups, max_rows: int = ISLAND_MAX_ROWS):
    """Allocate expanded island row budget across parent groups and their subagents."""
    if not groups:
        return [], 0
    selected_groups = list(groups[:max_rows])
    remaining = max_rows - len(selected_groups)
    sub_alloc = [0] * len(selected_groups)
    while remaining > 0:
        progressed = False
        for idx, grp in enumerate(selected_groups):
            if grp.parent is not None and sub_alloc[idx] < len(grp.subagents):
                sub_alloc[idx] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            break

    rows = []
    for idx, grp in enumerate(selected_groups):
        if grp.parent is not None:
            rows.append(("parent", grp, grp.parent, False))
            subs = grp.subagents[: sub_alloc[idx]]
            for s_idx, sub in enumerate(subs):
                rows.append(("sub", grp, sub, s_idx < len(subs) - 1))
        else:
            rows.append(("orphan", grp, grp.subagents[0], False))

    total_sessions = sum((1 if g.parent is not None else 0) + len(g.subagents) for g in groups)
    return rows, max(0, total_sessions - len(rows))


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
        self._action_rects: dict[str, tuple[float, float, float, float]] = {}
        self._hover_action: str | None = None
        self._pill_images: list[ImageTk.PhotoImage] = []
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
        if not self._visible or self._closed or not self._pulse_dots:
            return
        surface = self.colors.get("island_surface", self.colors["card_top"])
        for item_id, base_color in self._pulse_dots:
            color = mix_color(base_color, surface, 0.45 * phase) if phase > 0 else base_color
            try:
                self.canvas.itemconfigure(item_id, fill=color)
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

    def hide(self) -> None:
        self._cancel_hover_timers()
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
        if self._visible:
            self.window.update_idletasks()
        set_rounded_region(self.window, radius, width=w, height=h, redraw=True)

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
        r = radius * self.scale
        dot_color = self._phase_color(phase, is_subagent=is_subagent)
        if phase == "idle":
            self.canvas.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline=dot_color, width=max(1, round(1.5 * self.scale)),
            )
            return
        active = phase in ("running", "waiting_approval")
        fill_c = (
            mix_color(dot_color, surface, 0.45 * self._pulse_phase)
            if (active and self._pulse_phase > 0)
            else dot_color
        )
        dot_id = self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill_c, outline="")
        if active:
            self._pulse_dots.append((dot_id, dot_color))

    def _draw_pill_badge(
        self,
        x1: float,
        cy: float,
        text: str,
        *,
        fill: str,
        outline: str,
        text_color: str,
        background: str,
        height: int,
        min_w: float = 20.0,
        pad_x: float = 10.0,
        max_w: float | None = None,
    ) -> float:
        s = self.scale
        label = (
            self._fit_text(text, self._badge_font, max(12.0, max_w - pad_x * s))
            if max_w is not None
            else text
        )
        w = max(round(min_w * s), round(self._badge_font.measure(label) + pad_x * s))
        if max_w is not None:
            w = min(round(max_w), w)
        img = pill_photo(max(18, w), height, fill=fill, outline=outline, background=background)
        self._pill_images.append(img)
        self.canvas.create_image(x1, cy - height / 2, image=img, anchor="nw")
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
        sub_tag = f"↳{info.subagent_count}" if info.subagent_count > 0 else ""

        elapsed_w = (self._meta_font.measure(info.elapsed) + 10 * s) if info.elapsed else 0
        pill_w = max(round(26 * s), self._badge_font.measure(sub_tag) + round(10 * s)) if sub_tag else 0
        sub_extra = (pill_w + 6 * s) if sub_tag else 0
        text_w = self._bold_font.measure(text)
        target_w = max(
            round(ISLAND_COMPACT_MIN_W * s),
            min(round(ISLAND_COMPACT_MAX_W * s), round(24 * s + text_w + 8 * s + sub_extra + elapsed_w + 10 * s)),
        )
        target_h = round(ISLAND_COMPACT_H * s)
        self._last_compact_size = (target_w, target_h)
        w, h, radius = self._interpolate_morph(target_w, target_h, round(ISLAND_COMPACT_RADIUS * s))
        ox = (w - target_w) / 2.0

        surface = c.get("island_surface", c["card_top"])
        border = c.get("island_border", c["border"])
        if info.lead_is_subagent:
            border = c["warning"] if info.phase == "waiting_approval" else c.get("subagent_rail", c["subagent"])
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=radius, fill=surface, outline=border, background=c["surface"])
        self._pill_images = []
        self._pulse_dots = []
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        cy = target_h / 2.0
        self._draw_phase_dot(
            ox + 14 * s, cy, info.phase, is_subagent=info.lead_is_subagent, radius=4.0, surface=surface,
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
                fill=c["subagent_surface"], outline=c["subagent"], text_color=c["subagent"],
                background=surface, height=ph, min_w=26, pad_x=10.0,
            )
            right_edge = px1 - 6 * s

        shown = self._fit_text(text, self._bold_font, max(40 * s, right_edge - (ox + 24 * s) - 4 * s))
        text_fill = (
            c["warning"]
            if (info.lead_is_subagent and info.phase == "waiting_approval")
            else (c["subagent"] if info.lead_is_subagent else c["text"])
        )
        self.canvas.create_text(ox + 24 * s, cy, text=shown, font=self._bold_font, fill=text_fill, anchor="w")
        self._ensure_positioned(w, h, radius)

    def _redraw_expanded(self) -> None:
        s, c = self.scale, self.colors
        self._action_rects.clear()
        groups = group_agent_sessions(self._last_snapshot, include_idle=self._show_idle)
        if not groups:
            self._expanded = False
            self._morph_from_size = None
            self._anchor_cx = None
            self._anchor_top = None
            self._redraw_collapsed()
            return
        rows, overflow = _plan_island_rows(groups, ISLAND_MAX_ROWS)
        info = island_headline_info(self._last_snapshot, include_idle=self._show_idle)
        left, _top, right, _bottom = window_work_area(self.window)
        max_work_w = max(round(ISLAND_EXPANDED_MIN_W * s), (right - left) - round(16 * s))
        compact_w = self._last_compact_size[0]
        target_w = min(
            max_work_w,
            max(round(ISLAND_EXPANDED_MIN_W * s), compact_w + round(ISLAND_EXPANDED_EXTRA_W * s)),
        )

        pad_x = 12 * s
        header_h = round(ISLAND_COMPACT_H * s)
        top_gap = round(6 * s)
        row_heights = [
            round((32 if kind == "parent" else (30 if kind == "orphan" else 26)) * s)
            for kind, _grp, _sess, _has_next in rows
        ]
        overflow_h = round(18 * s) if overflow > 0 else 0
        footer_h = round(28 * s)
        bottom_pad = round(6 * s)
        target_h = header_h + top_gap + sum(row_heights) + overflow_h + footer_h + bottom_pad

        w, h, radius = self._interpolate_morph(target_w, target_h, round(ISLAND_EXPANDED_RADIUS * s))
        ox = (w - target_w) / 2.0

        surface = c.get("island_surface", c["card_top"])
        border = c.get("island_border", c["border"])
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=radius, fill=surface, outline=border, background=c["surface"])
        self._pill_images = []
        self._pulse_dots = []
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        # Top header bar (continuous with collapsed capsule)
        header_cy = header_h / 2.0
        self._draw_phase_dot(
            ox + 14 * s, header_cy, info.phase, is_subagent=info.lead_is_subagent, radius=4.0, surface=surface,
        )
        head_right = ox + target_w - pad_x
        if info.elapsed:
            self.canvas.create_text(
                head_right, header_cy, text=info.elapsed,
                font=self._meta_font, fill=c["muted"], anchor="e",
            )
            head_right -= self._meta_font.measure(info.elapsed) + 8 * s
        if info.subagent_count > 0:
            sub_txt = f"↳{info.subagent_count} 子"
            sub_pw = max(round(36 * s), round(self._badge_font.measure(sub_txt) + 10 * s))
            self._draw_pill_badge(
                head_right - sub_pw, header_cy, sub_txt,
                fill=c["subagent_surface"], outline=c["subagent"], text_color=c["subagent"],
                background=surface, height=max(14, round(18 * s)), min_w=36, pad_x=10.0,
            )
            head_right -= sub_pw + 6 * s
        head_title = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
        shown_head = self._fit_text(head_title, self._bold_font, max(40 * s, head_right - (ox + 24 * s) - 4 * s))
        head_fill = (
            c["warning"]
            if (info.lead_is_subagent and info.phase == "waiting_approval")
            else (c["subagent"] if info.lead_is_subagent else c["text"])
        )
        self.canvas.create_text(ox + 24 * s, header_cy, text=shown_head, font=self._bold_font, fill=head_fill, anchor="w")

        if h >= header_h + 4:
            self.canvas.create_line(
                ox + pad_x, header_h, ox + target_w - pad_x, header_h,
                fill=c.get("seam", c["border"]),
            )

        ry = float(header_h + top_gap)
        overflow_y = ry + sum(row_heights)
        footer_y = overflow_y + overflow_h
        card_w = max(40, round(target_w - 2 * pad_x))
        rail_color = c.get("subagent_rail", c["subagent"])
        for (kind, grp, session, has_next), rh in zip(rows, row_heights):
            if ry + rh > h - 4:
                break
            cy = ry + rh / 2.0
            elapsed = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
            elapsed_w = (self._meta_font.measure(elapsed) + 8 * s) if elapsed else 0

            if kind == "sub":
                rail_x = ox + pad_x + 8 * s
                y_bottom = (ry + rh) if has_next else cy
                self.canvas.create_line(
                    rail_x, ry - 2 * s, rail_x, y_bottom,
                    fill=rail_color, width=max(1, round(1.5 * s)),
                )
                self.canvas.create_line(
                    rail_x, cy, rail_x + 11 * s, cy,
                    fill=rail_color, width=max(1, round(1.5 * s)),
                )
                sub_x = ox + pad_x + 21 * s
                sub_w = max(40, round(target_w - 2 * pad_x - 21 * s))
                sub_h = max(18, round(rh - 2 * s))
                is_wait = session.phase == "waiting_approval"
                sub_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
                sub_outline = c["warning"] if is_wait else rail_color
                sub_card = rounded_photo(
                    sub_w, sub_h, radius=round(6 * s), fill=sub_fill, outline=sub_outline, background=surface,
                )
                self._pill_images.append(sub_card)
                self.canvas.create_image(sub_x, ry + 1 * s, image=sub_card, anchor="nw")

                self._draw_phase_dot(
                    sub_x + 10 * s, cy, session.phase, is_subagent=True, radius=3.0, surface=sub_fill,
                )
                role = subagent_display_role(session)
                bx1 = sub_x + 18 * s
                bw = self._draw_pill_badge(
                    bx1, cy, role,
                    fill=c["card"] if is_wait else surface,
                    outline=c["warning"] if is_wait else c["subagent"],
                    text_color=c["warning"] if is_wait else c["subagent"],
                    background=sub_fill, height=max(14, round(16 * s)),
                    min_w=24, pad_x=8.0, max_w=88 * s,
                )
                sub_right = sub_x + sub_w - 8 * s
                if elapsed:
                    self.canvas.create_text(
                        sub_right, cy, text=elapsed,
                        font=self._meta_font, fill=c["warning"] if is_wait else c["muted"], anchor="e",
                    )
                    sub_right -= elapsed_w
                detail_x = bx1 + bw + 6 * s
                detail_txt = self._row_status_text(session)
                shown = self._fit_text(detail_txt, self._meta_font, sub_right - detail_x)
                self.canvas.create_text(
                    detail_x, cy, text=shown, font=self._meta_font,
                    fill=c["warning"] if is_wait else c["text"], anchor="w",
                )
            elif kind == "orphan":
                is_wait = session.phase == "waiting_approval"
                card_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
                card_outline = c["warning"] if is_wait else rail_color
                card_h = max(20, round(rh - 3 * s))
                card_img = rounded_photo(
                    card_w, card_h, radius=round(8 * s), fill=card_fill, outline=card_outline, background=surface,
                )
                self._pill_images.append(card_img)
                self.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")

                self._draw_phase_dot(
                    ox + pad_x + 11 * s, cy, session.phase, is_subagent=True, radius=3.5, surface=card_fill,
                )
                bx1 = ox + pad_x + 20 * s
                bw = self._draw_pill_badge(
                    bx1, cy, f"↳ {subagent_display_role(session)}",
                    fill=c["card"] if is_wait else surface,
                    outline=c["warning"] if is_wait else c["subagent"],
                    text_color=c["warning"] if is_wait else c["subagent"],
                    background=card_fill, height=max(14, round(17 * s)),
                    min_w=28, pad_x=8.0, max_w=96 * s,
                )
                right_limit = ox + pad_x + card_w - 8 * s
                if elapsed:
                    self.canvas.create_text(
                        right_limit, cy, text=elapsed,
                        font=self._meta_font, fill=c["warning"] if is_wait else c["muted"], anchor="e",
                    )
                    right_limit -= elapsed_w
                tx = bx1 + bw + 6 * s
                title = f"{session.label} · {self._row_status_text(session)}"
                shown = self._fit_text(title, self._bold_font, right_limit - tx)
                self.canvas.create_text(
                    tx, cy, text=shown, font=self._bold_font,
                    fill=c["warning"] if is_wait else c["text"], anchor="w",
                )
            else:
                card_h = max(20, round(rh - 3 * s))
                card_fill = c["card"]
                card_img = rounded_photo(
                    card_w, card_h, radius=round(8 * s), fill=card_fill, outline=c["border"], background=surface,
                )
                self._pill_images.append(card_img)
                self.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")

                self._draw_phase_dot(
                    ox + pad_x + 11 * s, cy, session.phase, is_subagent=False, radius=3.5, surface=card_fill,
                )
                right_limit = ox + pad_x + card_w - 8 * s
                if elapsed:
                    self.canvas.create_text(
                        right_limit, cy, text=elapsed,
                        font=self._meta_font, fill=c["muted"], anchor="e",
                    )
                    right_limit -= elapsed_w

                lx = ox + pad_x + 20 * s
                label_txt = self._fit_text(session.label, self._bold_font, min(116 * s, max(44 * s, right_limit - lx)))
                self.canvas.create_text(lx, cy, text=label_txt, font=self._bold_font, fill=c["text"], anchor="w")
                nx = lx + self._bold_font.measure(label_txt) + 6 * s
                if grp.subagents:
                    bw = self._draw_pill_badge(
                        nx, cy, f"↳{len(grp.subagents)}",
                        fill=c["subagent_surface"], outline=c["subagent"], text_color=c["subagent"],
                        background=card_fill, height=max(14, round(16 * s)), min_w=24, pad_x=8.0,
                    )
                    nx += bw + 6 * s
                status_txt = self._row_status_text(session)
                shown_status = self._fit_text(status_txt, self._meta_font, right_limit - nx)
                if shown_status:
                    self.canvas.create_text(
                        nx, cy, text=shown_status, font=self._meta_font, fill=c["muted"], anchor="w",
                    )
            ry += rh

        if overflow > 0 and overflow_y + overflow_h <= h - 4:
            self.canvas.create_text(
                ox + pad_x + 2 * s, overflow_y + overflow_h / 2, text=f"另有 {overflow} 个会话未展开",
                font=self._badge_font, fill=c["muted"], anchor="w",
            )

        if footer_y + footer_h <= h:
            self.canvas.create_line(
                ox + pad_x, footer_y + 2 * s, ox + target_w - pad_x, footer_y + 2 * s,
                fill=c.get("seam", c["border"]),
            )
            fy = footer_y + footer_h / 2 + 2 * s
            det_w = self._meta_font.measure("查看详情") + 14 * s
            if self._hover_action == "details":
                h_img = pill_photo(round(det_w), round(20 * s), fill=c["hover"], background=surface, radius=round(6 * s))
                self._pill_images.append(h_img)
                self.canvas.create_image(ox + pad_x - 2 * s, fy - 10 * s, image=h_img, anchor="nw")
            self.canvas.create_text(ox + pad_x + 4 * s, fy, text="查看详情", font=self._meta_font, fill=c["accent"], anchor="w")
            self._action_rects["details"] = (ox + pad_x, footer_y + 2 * s, ox + pad_x + det_w, h)

            if self.on_open_settings is not None:
                cfg_w = self._meta_font.measure("配置…") + 14 * s
                if self._hover_action == "settings":
                    h_img = pill_photo(round(cfg_w), round(20 * s), fill=c["hover"], background=surface, radius=round(6 * s))
                    self._pill_images.append(h_img)
                    self.canvas.create_image(ox + target_w - pad_x - cfg_w + 2 * s, fy - 10 * s, image=h_img, anchor="nw")
                self.canvas.create_text(
                    ox + target_w - pad_x - 4 * s, fy, text="配置…", font=self._meta_font,
                    fill=c["text"] if self._hover_action == "settings" else c["muted"], anchor="e",
                )
                self._action_rects["settings"] = (ox + target_w - pad_x - cfg_w, footer_y + 2 * s, ox + target_w - pad_x, h)
        self._ensure_positioned(w, h, radius)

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
            menu.grab_release()
        return "break"
