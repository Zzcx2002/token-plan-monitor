"""Agent activity panel creation and rendering for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from datetime import datetime
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from ..agent.activity import PHASE_PRIORITY
from ..agent.presentation import (
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
from . import motion as motion_tk
from .tk_icons import chevron_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo, shared_font
from .tk_widgets import RoundedPanel, StatusPill
from .win32_display import dpi_scale
from .win32_effects import freeze_widget_redraw


class _ChevronToggleButton(tk.Canvas):
    """Hoverable 20×20 rounded-disc chevron button with smooth rotation."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        *,
        size: int,
        chev_size: int,
        start_angle: float,
        target_angle: float,
        on_click: Callable[[], None],
    ) -> None:
        self._colors = colors
        self._size = max(16, size)
        self._chev_size = max(10, chev_size)
        self._angle = float(start_angle)
        self._hover = 0.0
        self._press = 0.0
        self._pressed = False
        self._on_click = on_click
        self._disc_key: tuple[int, str, str] | None = None
        self._chev_key: tuple[int, str, str, float] | None = None
        self._disc_photo: ImageTk.PhotoImage | None = None
        self._chev_photo: ImageTk.PhotoImage | None = None
        self._disc_item: int | None = None
        self._chev_item: int | None = None
        super().__init__(
            master,
            width=self._size,
            height=self._size,
            bg=colors["card"],
            highlightthickness=0,
            borderwidth=0,
            takefocus=1,
            cursor="hand2",
        )
        self._hover_driver = motion_tk.HoverPressDriver(self, self._on_hover_press)
        self._angle_anim = motion_tk.ValueAnimator(
            self,
            self._on_angle_frame,
            duration_ms=motion_tk.DUR_FAST,
            easing=motion_tk.ease_enter,
            initial=self._angle,
        )
        self.bind("<Enter>", lambda _e: self._hover_driver.set_hover(True))
        self.bind("<Leave>", self._on_leave)
        self.bind("<FocusIn>", lambda _e: self._hover_driver.set_hover(True))
        self.bind("<FocusOut>", lambda _e: self._hover_driver.set_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda _e: self._on_click())
        self.bind("<space>", lambda _e: self._on_click())
        self._draw()
        if abs(target_angle - start_angle) > 1e-3:
            self._angle_anim.animate_to(float(target_angle))

    def _on_leave(self, _event: tk.Event) -> None:
        self._pressed = False
        self._hover_driver.set_hover(False)
        self._hover_driver.set_pressed(False)

    def _on_press(self, _event: tk.Event) -> str:
        self._pressed = True
        self._hover_driver.set_pressed(True)
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        was_pressed = self._pressed
        self._pressed = False
        self._hover_driver.set_pressed(False)
        if was_pressed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._on_click()
        return "break"

    def _on_hover_press(self, hover: float, press: float) -> None:
        self._hover = hover
        self._press = press
        self._draw()

    def _on_angle_frame(self, angle: float) -> None:
        self._angle = angle
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c = self._colors
        card_bg = c["card"]
        sz = self._size
        active = max(self._hover, self._press)
        if active > 0.0:
            disc_bg = mix_color(card_bg, c["hover"], self._hover)
            if self._press > 0.0:
                disc_bg = mix_color(disc_bg, c["pressed"], self._press)
            disc_key = (sz, disc_bg, card_bg)
            if disc_key != self._disc_key or self._disc_photo is None:
                self._disc_photo = pill_photo(sz, sz, fill=disc_bg, background=card_bg, master=self)
                self._disc_key = disc_key
            if self._disc_item is None:
                self._disc_item = self.create_image(0, 0, image=self._disc_photo, anchor="nw")
            else:
                self.itemconfigure(self._disc_item, image=self._disc_photo, state="normal")
        else:
            disc_bg = card_bg
            if self._disc_item is not None:
                self.itemconfigure(self._disc_item, state="hidden")

        fg = mix_color(c["muted"], c["text"], active) if active > 0.0 else c["muted"]
        q_angle = round(self._angle / 22.5) * 22.5
        chev_key = (self._chev_size, fg, disc_bg, q_angle)
        if chev_key != self._chev_key or self._chev_photo is None:
            img = chevron_image(
                "right", self._chev_size, fg, background=disc_bg, angle_deg=q_angle
            )
            self._chev_photo = ImageTk.PhotoImage(img, master=self)
            self._chev_key = chev_key
        if self._chev_item is None:
            self._chev_item = self.create_image(
                sz / 2, sz / 2, image=self._chev_photo, anchor="center"
            )
        else:
            self.itemconfigure(self._chev_item, image=self._chev_photo)
            self.tag_raise(self._chev_item)


def _create_pill_chip(
    master: tk.Misc,
    text: str,
    *,
    fill: str,
    fg: str,
    bg: str,
    font_family: str,
    icon_img: Image.Image | None = None,
) -> tk.Canvas:
    """Create a 3x supersampled rounded pill chip canvas matching StatusPill."""
    scale = dpi_scale(master)
    font = shared_font(master, font_family, 8, "bold")
    tw = font.measure(text) if text else 0
    h = max(16, round(18 * scale))
    pad_l = round(6 * scale) if icon_img is not None else round(7 * scale)
    pad_r = round(7 * scale)
    gap = round(3 * scale) if icon_img is not None else 0
    icon_w = icon_img.width if icon_img is not None else 0
    w = max(h, pad_l + icon_w + gap + tw + pad_r)
    canvas = tk.Canvas(
        master,
        width=w,
        height=h,
        bg=bg,
        highlightthickness=0,
        borderwidth=0,
    )
    bg_photo = pill_photo(w, h, fill=fill, background=bg, master=canvas)
    canvas._bg_photo = bg_photo
    canvas._font = font
    canvas.create_image(0, 0, image=bg_photo, anchor="nw")
    if icon_img is not None:
        icon_photo = ImageTk.PhotoImage(icon_img, master=canvas)
        canvas._icon_photo = icon_photo
        canvas.create_image(pad_l + icon_w / 2, h / 2, image=icon_photo, anchor="center")
        canvas.create_text(
            pad_l + icon_w + gap, h / 2, text=text, font=font, fill=fg, anchor="w"
        )
    else:
        canvas.create_text(w / 2, h / 2, text=text, font=font, fill=fg, anchor="center")
    return canvas


class _CardLinkButton(tk.Label):
    """Subtle clickable action link inside a card header that recolors on theme change."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        colors: Mapping[str, str],
        font_family: str,
        command: Callable[[], None],
    ) -> None:
        self._command = command
        self._normal_font = (font_family, 9)
        self._hover_font = (font_family, 9, "underline")
        super().__init__(
            master,
            text=text,
            bg=colors["card"],
            fg=colors["accent"],
            font=self._normal_font,
            cursor="hand2",
            borderwidth=0,
            takefocus=1,
            padx=2,
            pady=0,
        )
        self.bind("<Enter>", lambda _e: self.configure(font=self._hover_font))
        self.bind("<Leave>", lambda _e: self.configure(font=self._normal_font))
        self.bind("<FocusIn>", lambda _e: self.configure(font=self._hover_font))
        self.bind("<FocusOut>", lambda _e: self.configure(font=self._normal_font))
        self.bind("<ButtonRelease-1>", lambda _e: self.invoke())
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())

    def invoke(self) -> None:
        self._command()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["card"], fg=colors["accent"])


class _BranchRailCanvas(tk.Canvas):
    """Per-row L-shaped subagent branch connector matching the floating island."""

    def __init__(
        self,
        master: tk.Misc,
        color: str,
        bg: str,
        *,
        width: int,
        has_next: bool,
        scale: float,
    ) -> None:
        super().__init__(
            master,
            width=max(14, width),
            height=max(20, round(26 * scale)),
            bg=bg,
            highlightthickness=0,
            borderwidth=0,
        )
        self._color = color
        self._has_next = has_next
        self._scale = scale
        self.bind("<Configure>", lambda _e: self._draw(), add=True)

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        w = max(14, self.winfo_width())
        h = max(20, self.winfo_height())
        s = self._scale
        rx = round(w * 0.36)
        cy = h / 2.0
        elbow = min(5.0 * s, max(2.0, cy - 1.0))
        rw = max(1, round(1.5 * s))
        self.create_line(
            rx, 0, rx, cy - elbow, rx, cy, rx + elbow, cy, w, cy,
            fill=self._color, width=rw, smooth=True, capstyle="round",
        )
        if self._has_next:
            self.create_line(rx, cy - elbow, rx, h, fill=self._color, width=rw, capstyle="round")


def _bind_self_wrap(label: tk.Label | ttk.Label, min_w: int, pad: int) -> None:
    """Wrap a multi-widget row label to its own allocated width instead of parent width."""
    label._wrap_to_parent = False

    def _on_cfg(event: tk.Event) -> None:
        if event.width <= 1 or not label.winfo_exists():
            return
        avail = max(min_w, event.width - pad)
        try:
            cur = int(float(label.cget("wraplength") or 0))
        except (tk.TclError, ValueError):
            return
        if abs(cur - avail) > 2:
            label.configure(wraplength=avail)

    label.bind("<Configure>", _on_cfg, add=True)


def _attach_phase_pulse(
    label: tk.Label,
    phase: str,
    dot_sz: int,
    base_color: str,
    card_bg: str,
) -> motion_tk.PulseDriver:
    """Attach a 12-step quantized breathing pulse to an active agent row icon."""
    photo_cache: dict[float, ImageTk.PhotoImage] = {}
    last_q: list[float] = [-1.0]

    def _on_pulse(p: float) -> None:
        if not label.winfo_exists():
            return
        q = round(max(0.0, min(1.0, p)) * 12) / 12.0
        if q == last_q[0]:
            return
        last_q[0] = q
        photo = photo_cache.get(q)
        if photo is None:
            color = mix_color(base_color, card_bg, 0.45 * q) if q > 0.0 else base_color
            photo = ImageTk.PhotoImage(
                phase_icon_image(phase, dot_sz, color, background=card_bg),
                master=label,
            )
            photo_cache[q] = photo
        try:
            label.configure(image=photo)
            label._pulse_photo = photo
        except tk.TclError:
            pass

    driver = motion_tk.PulseDriver(label, _on_pulse)
    label._pulse_driver = driver
    driver.set_active(True)
    return driver


def create_agent_panel(app: Any, container: tk.Misc) -> None:
    app.agent_panel = RoundedPanel(
        container,
        radius=14,
        fill=app.colors["card"],
        outline=None,
        background=app.colors["surface"],
        padding=(12, 10),
    )
    agent_head = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    agent_head.pack(fill="x", pady=(0, app.px(4)))
    ttk.Label(agent_head, text="本地 AI Agent", style="Section.TLabel").pack(side="left")
    app.agent_config_btn = _CardLinkButton(
        agent_head,
        "配置…",
        app.colors,
        app.font_family,
        lambda: app.open_settings(page="agents"),
    )
    app.agent_config_btn.pack(side="right", padx=(app.px(6), 0))
    app.agent_status_pill = StatusPill(
        agent_head, app.colors, app.font_family, bg_key="card", height=20
    )
    app.agent_status_pill.pack(side="right")
    app.agent_rows_frame = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    app.agent_rows_frame.pack(fill="x", pady=(app.px(4), 0))


def _phase_color(phase: str, colors: Mapping[str, str], *, subagent: bool = False) -> str:
    return {
        "waiting_approval": colors["warning"],
        "running": colors["subagent"] if subagent else colors["accent"],
        "completed": colors["success"],
    }.get(phase, colors["muted"])


def _render_subagent_card(
    app: Any,
    parent_frame: tk.Misc,
    session: Any,
    *,
    dot_sz: int,
    branch_sz: int,
    icon_refs: list[ImageTk.PhotoImage],
    pulse_drivers: list[motion_tk.PulseDriver],
    elapsed_bindings: list[tuple[Any, Any, str, str]],
    orphan: bool = False,
    orphan_title: str = "",
) -> RoundedPanel:
    is_wait = session.phase == "waiting_approval"
    fill_key = "warning_surface" if is_wait else "subagent_surface"
    row_fill = app.colors[fill_key]
    card = RoundedPanel(
        parent_frame,
        radius=8,
        fill=row_fill,
        outline=None,
        background=app.colors["card"],
        padding=(8, 4),
        fill_key=fill_key,
        bg_key="card",
        shadow=False,
    )
    inner = card.content
    sub_color = _phase_color(session.phase, app.colors, subagent=True)
    p_photo = ImageTk.PhotoImage(
        phase_icon_image(session.phase, dot_sz, sub_color, background=row_fill),
        master=inner,
    )
    icon_refs.append(p_photo)
    icon_lbl = tk.Label(inner, image=p_photo, bg=row_fill, borderwidth=0)
    icon_lbl.pack(side="left", padx=(0, app.px(5)))
    if session.phase in ("running", "waiting_approval"):
        pulse_drivers.append(_attach_phase_pulse(icon_lbl, session.phase, dot_sz, sub_color, row_fill))

    role_fg = app.colors["warning"] if is_wait else app.colors["subagent"]
    if orphan:
        tk.Label(
            inner, text=orphan_title or session.label, bg=row_fill, fg=app.colors["text"],
            font=(app.font_family, 10), borderwidth=0,
        ).pack(side="left")
        b_photo = ImageTk.PhotoImage(
            subagent_branch_image(branch_sz, role_fg, background=row_fill), master=inner,
        )
        icon_refs.append(b_photo)
        tk.Label(inner, image=b_photo, bg=row_fill, borderwidth=0).pack(
            side="left", padx=(app.px(4), app.px(3)),
        )
    _create_pill_chip(
        inner,
        subagent_display_role(session),
        fill=app.colors["card"],
        fg=role_fg,
        bg=row_fill,
        font_family=app.font_family,
    ).pack(side="left", padx=(0, app.px(6)))

    meta_txt = format_session_meta(session, include_source=True)
    meta_lbl = tk.Label(
        inner,
        text=meta_txt,
        bg=row_fill,
        fg=app.colors["warning"] if is_wait else app.colors["muted"],
        font=(app.font_family, 9),
        justify="left",
        anchor="w",
        wraplength=app.px(180),
        borderwidth=0,
    )
    _bind_self_wrap(meta_lbl, app.px(72), app.px(4))
    meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
    if session.phase in ("running", "waiting_approval") and session.started_at is not None:
        elapsed_bindings.append((meta_lbl, session, "", meta_txt, False))
    return card


def _stop_popup_agent_timers(app: Any) -> None:
    """Stop active agent pulse drivers and clear elapsed clock bindings."""
    for prev_driver in getattr(app, "_agent_pulse_drivers", ()):
        prev_driver.set_active(False)
    app._agent_pulse_drivers = []
    app._agent_elapsed_bindings = []


def render_popup_agents(app: Any) -> None:
    pill = getattr(app, "agent_status_pill", None)
    agent_panel = getattr(app, "agent_panel", None)
    if agent_panel is None:
        if pill is not None:
            pill.set_pulsing(False)
        return
    prefs = getattr(app, "agent_preferences", None)
    if prefs is not None and not prefs.enabled:
        app._agents_render_sig = None
        _stop_popup_agent_timers(app)
        if pill is not None:
            pill.set_pulsing(False)
        agent_panel.pack_forget()
        return
    snap = getattr(app, "_agent_snapshot", None)
    rows_frame = getattr(app, "agent_rows_frame", None)
    if snap is None:
        app._agents_render_sig = None
        _stop_popup_agent_timers(app)
        if pill is not None:
            pill.set_pulsing(False)
        agent_panel.pack_forget()
        return
    collapsed = getattr(app, "collapsed_agent_groups", set())
    sig = (id(app.colors), snap.sessions, tuple(sorted(collapsed)), bool(prefs.enabled if prefs else True))
    if (
        sig == getattr(app, "_agents_render_sig", None)
        and rows_frame is not None
        and rows_frame.winfo_children()
        and agent_panel.winfo_manager()
    ):
        return
    app._agents_render_sig = sig
    _stop_popup_agent_timers(app)
    elapsed_bindings: list[tuple[Any, Any, str, str]] = app._agent_elapsed_bindings
    pulse_drivers: list[motion_tk.PulseDriver] = app._agent_pulse_drivers
    pill_text, pill_tone = agent_summary_pill(snap)
    if pill is not None:
        pill.set_status(pill_text, pill_tone)
        pill.set_pulsing(pill_tone in ("info", "subagent", "warning"))
    with ExitStack() as stack:
        if rows_frame is not None:
            stack.enter_context(freeze_widget_redraw(rows_frame))
            for child in rows_frame.winfo_children():
                child.destroy()
            groups = group_agent_sessions(snap, include_idle=True)
            if not groups:
                app._agent_chevron_angles = {}
                ttk.Label(
                    rows_frame,
                    text="暂无运行中的本地 Agent（可点击右上角「配置…」安装 Hook）",
                    style="CardMuted.TLabel",
                    wraplength=app.px(280),
                ).pack(anchor="w")
                groups = ()
        else:
            groups = ()
        if groups:
            collapsed = getattr(app, "collapsed_agent_groups", set())
            prev_angles: dict[str, float] = getattr(app, "_agent_chevron_angles", {})
            next_angles: dict[str, float] = {}
            icon_refs: list[ImageTk.PhotoImage] = []
            app._agent_panel_icons = icon_refs
            chev_btn_sz = max(18, app.px(20))
            chev_sz = max(10, app.px(11))
            branch_sz = max(10, app.px(11))
            dot_sz = max(8, app.px(9))
            scale = dpi_scale(rows_frame)
            rail_w = max(14, app.px(16))
            for g in groups[:6]:
                lead = g.parent if g.parent is not None else g.subagents[0]
                is_orphan = g.parent is None
                has_subs = bool(g.parent is not None and g.subagents)
                is_collapsed = g.group_key in collapsed

                if is_orphan:
                    orphan_card = _render_subagent_card(
                        app, rows_frame, lead,
                        dot_sz=dot_sz, branch_sz=branch_sz,
                        icon_refs=icon_refs, pulse_drivers=pulse_drivers,
                        elapsed_bindings=elapsed_bindings, orphan=True,
                        orphan_title=g.parent_title(),
                    )
                    orphan_card.pack(fill="x", pady=(0, app.px(3)))
                    continue

                row = ttk.Frame(rows_frame, style="Card.TFrame")
                row.pack(fill="x", pady=(0, app.px(3)))
                if has_subs:
                    target_angle = 0.0 if is_collapsed else 90.0
                    start_angle = prev_angles.get(g.group_key, target_angle)
                    next_angles[g.group_key] = target_angle
                    btn = _ChevronToggleButton(
                        row,
                        app.colors,
                        size=chev_btn_sz,
                        chev_size=chev_sz,
                        start_angle=start_angle,
                        target_angle=target_angle,
                        on_click=lambda gk=g.group_key: app.toggle_agent_group_collapse(gk),
                    )
                    btn.pack(side="left", padx=(0, app.px(2)))

                elevated = bool(
                    has_subs
                    and is_collapsed
                    and PHASE_PRIORITY.get(g.effective_phase, 99) < PHASE_PRIORITY.get(lead.phase, 99)
                )
                display_phase = g.effective_phase if elevated else lead.phase
                p_color = _phase_color(display_phase, app.colors, subagent=elevated)
                p_photo = ImageTk.PhotoImage(
                    phase_icon_image(display_phase, dot_sz, p_color, background=app.colors["card"]),
                    master=row,
                )
                icon_refs.append(p_photo)
                phase_lbl = tk.Label(row, image=p_photo, bg=app.colors["card"], borderwidth=0)
                phase_lbl.pack(side="left", padx=(0, app.px(5)))
                if display_phase in ("running", "waiting_approval"):
                    pulse_drivers.append(
                        _attach_phase_pulse(phase_lbl, display_phase, dot_sz, p_color, app.colors["card"])
                    )

                ttk.Label(row, text=g.parent_title(), style="Card.TLabel").pack(side="left")
                if has_subs:
                    _create_pill_chip(
                        row,
                        "主",
                        fill=app.colors.get("hud_slot", app.colors["trough"]),
                        fg=app.colors["muted"],
                        bg=app.colors["card"],
                        font_family=app.font_family,
                    ).pack(side="left", padx=(app.px(5), 0))
                    has_wait_sub = any(s.phase == "waiting_approval" for s in g.subagents)
                    cnt_fill = app.colors["warning_surface"] if has_wait_sub else app.colors["subagent_surface"]
                    cnt_fg = app.colors["warning"] if has_wait_sub else app.colors["subagent"]
                    branch_img = subagent_branch_image(branch_sz, cnt_fg, background=cnt_fill)
                    _create_pill_chip(
                        row,
                        f"{len(g.subagents)}",
                        fill=cnt_fill,
                        fg=cnt_fg,
                        bg=app.colors["card"],
                        font_family=app.font_family,
                        icon_img=branch_img,
                    ).pack(side="left", padx=(app.px(4), 0))

                meta_txt = format_session_meta(
                    lead,
                    include_source=True,
                    waiting_for_subagents=g.parent_waiting_subagents,
                )
                full_meta = f"  {meta_txt}"
                meta_lbl = ttk.Label(
                    row, text=full_meta, style="CardMuted.TLabel",
                    wraplength=app.px(180),
                )
                _bind_self_wrap(meta_lbl, app.px(72), app.px(4))
                meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
                if lead.phase in ("running", "waiting_approval") and lead.started_at is not None:
                    elapsed_bindings.append((meta_lbl, lead, "  ", full_meta, g.parent_waiting_subagents))

                if has_subs and not is_collapsed:
                    sub_box = ttk.Frame(rows_frame, style="Card.TFrame")
                    sub_box.pack(fill="x", padx=(app.px(8), 0), pady=(0, app.px(3)))
                    visible_subs = g.subagents[:6]
                    rail_color = app.colors.get("subagent_rail", app.colors["subagent"])
                    for s_idx, sub in enumerate(visible_subs):
                        has_next = s_idx < len(visible_subs) - 1
                        line_wrap = ttk.Frame(sub_box, style="Card.TFrame")
                        line_wrap.pack(fill="x", pady=(0, app.px(2)))
                        _BranchRailCanvas(
                            line_wrap,
                            rail_color,
                            app.colors["card"],
                            width=rail_w,
                            has_next=has_next,
                            scale=scale,
                        ).pack(side="left", fill="y", padx=(0, app.px(3)))
                        sub_card = _render_subagent_card(
                            app, line_wrap, sub,
                            dot_sz=dot_sz, branch_sz=branch_sz,
                            icon_refs=icon_refs, pulse_drivers=pulse_drivers,
                            elapsed_bindings=elapsed_bindings, orphan=False,
                        )
                        sub_card.pack(side="left", fill="x", expand=True)
                    if len(g.subagents) > 6:
                        ttk.Label(
                            sub_box,
                            text=f"另有 {len(g.subagents) - 6} 个子代理",
                            style="CardCaption.TLabel",
                        ).pack(anchor="w", padx=(rail_w + app.px(6), 0), pady=(app.px(2), 0))
            app._agent_chevron_angles = next_angles
            if len(groups) > 6:
                ttk.Label(
                    rows_frame,
                    text=f"另有 {len(groups) - 6} 组会话未展开",
                    style="CardCaption.TLabel",
                ).pack(anchor="w", pady=(app.px(3), 0))
    agent_panel.pack(fill="x", pady=(app.px(8), 0))


def tick_popup_agent_clocks(app: Any, now: datetime | None = None) -> None:
    """Update active agent elapsed labels in-place inside a visible popup."""
    bindings = getattr(app, "_agent_elapsed_bindings", None)
    if not bindings:
        return
    popup = getattr(app, "popup", None)
    if popup is None:
        return
    try:
        if not popup.winfo_exists() or not popup.winfo_viewable():
            return
    except tk.TclError:
        return
    for idx, entry in enumerate(bindings):
        label, session, prefix, last_text = entry[:4]
        waiting_subs = entry[4] if len(entry) > 4 else False
        new_text = f"{prefix}{format_session_meta(session, include_source=True, now=now, waiting_for_subagents=waiting_subs)}"
        if new_text == last_text:
            continue
        try:
            if not label.winfo_exists():
                continue
            label.configure(text=new_text)
        except tk.TclError:
            continue
        bindings[idx] = (label, session, prefix, new_text, waiting_subs)
