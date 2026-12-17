"""Row widgets, shared phase-icon LRU cache, and subagent card helpers for popup_agents."""
from __future__ import annotations

import tkinter as tk
from collections import OrderedDict
from collections.abc import Callable, Mapping
from tkinter import ttk
from typing import Any

from PIL import Image, ImageTk

from ..agent.presentation import format_session_meta, subagent_display_role
from ..core.brand_icons import agent_brand_icon, load_brand_icon_image
from . import motion as motion_tk
from .brand_icons import is_dark_colors, make_brand_icon_label
from .tk_icons import chevron_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo
from .tk_widgets import RoundedPanel
from .typography import FontBundle, font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale


def _popup_scale(app: Any, widget: tk.Misc | None = None) -> float:
    raw = getattr(app, "_popup_scale", None)
    if isinstance(raw, (int, float)) and raw > 0:
        return float(raw)
    target = widget if widget is not None else (getattr(app, "popup", None) or getattr(app, "root", None))
    if target is not None:
        try:
            return float(dpi_scale(target))
        except (tk.TclError, AttributeError, TypeError, ValueError, RuntimeError):
            pass
    return 1.0

_PHASE_PHOTO_CACHE: dict[Any, OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]] = {}
_MAX_PHASE_PHOTOS = 256


def _toplevel_phase_cache(master: tk.Misc) -> OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]:
    try:
        host: Any = master.winfo_toplevel()
    except tk.TclError:
        host = master
    cache = _PHASE_PHOTO_CACHE.get(host)
    if cache is None:
        cache = OrderedDict()
        _PHASE_PHOTO_CACHE[host] = cache
        if hasattr(host, "bind"):
            try:
                host.bind(
                    "<Destroy>",
                    lambda e, h=host: _cleanup_toplevel_phase_cache(h, getattr(e, "widget", None)),
                    add=True,
                )
            except tk.TclError:
                pass
    try:
        host._phase_photo_cache = cache
    except AttributeError:
        pass
    return cache


def _cleanup_toplevel_phase_cache(host: Any, widget: Any) -> None:
    if widget is None or widget is host:
        cache = _PHASE_PHOTO_CACHE.pop(host, None)
        if cache is not None:
            cache.clear()
        if getattr(host, "_phase_photo_cache", None) is not None:
            try:
                host._phase_photo_cache = None
            except AttributeError:
                pass


def cached_phase_photo(
    master: tk.Misc,
    phase: str,
    dot_sz: int,
    color: str,
    background: str,
) -> ImageTk.PhotoImage:
    """Return a shared PhotoImage for a quantized phase icon."""
    cache = _toplevel_phase_cache(master)
    key = (phase, dot_sz, color, background)
    cached = cache.get(key)
    if cached is not None:
        cache.move_to_end(key)
        return cached
    photo = ImageTk.PhotoImage(
        phase_icon_image(phase, dot_sz, color, background=background),
        master=master,
    )
    cache[key] = photo
    while len(cache) > _MAX_PHASE_PHOTOS:
        cache.popitem(last=False)
    return photo


class _ChevronToggleButton(tk.Canvas):
    """Hoverable 20x20 rounded-disc chevron button with smooth rotation."""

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
        self._focused = False
        self._on_click = on_click
        self._disc_key: tuple[int, str, str, str | None] | None = None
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
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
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

    def _on_focus_in(self, _event: tk.Event) -> None:
        self._focused = True
        self._hover_driver.set_hover(True)
        self._draw()

    def _on_focus_out(self, _event: tk.Event) -> None:
        self._focused = False
        self._hover_driver.set_hover(False)
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        self._disc_key = None
        self._chev_key = None
        self.configure(bg=colors["card"])
        self._draw()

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
        if active > 0.0 or self._focused:
            disc_bg = mix_color(card_bg, c["hover"], self._hover) if self._hover > 0.0 else card_bg
            if self._press > 0.0:
                disc_bg = mix_color(disc_bg, c["pressed"], self._press)
            outline = c["focus"] if self._focused else None
            disc_key = (sz, disc_bg, card_bg, outline)
            if disc_key != self._disc_key or self._disc_photo is None:
                self._disc_photo = pill_photo(
                    sz, sz, fill=disc_bg, outline=outline, background=card_bg, master=self,
                )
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
    scale: float | None = None,
    bundle: FontBundle | None = None,
) -> tk.Canvas:
    """Create a 3x supersampled rounded pill chip canvas matching StatusPill."""
    s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
    resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
    font = role_font(master, resolved_bundle, "micro_bold", s)
    tw = font.measure(text) if text else 0
    h = max(16, round(18 * s))
    pad_l = round(6 * s) if icon_img is not None else round(7 * s)
    pad_r = round(7 * s)
    gap = round(3 * s) if icon_img is not None else 0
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
        *,
        scale: float | None = None,
        bundle: FontBundle | None = None,
    ) -> None:
        self._command = command
        s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
        resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
        normal_font = font_tuple(resolved_bundle, "caption", s)
        self._normal_font = normal_font
        self._hover_font = (normal_font[0], normal_font[1], "underline")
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
    """Attach a 12-step quantized breathing pulse using the shared phase photo LRU cache."""
    last_q: list[float] = [-1.0]

    def _on_pulse(p: float) -> None:
        if not label.winfo_exists():
            return
        q = round(max(0.0, min(1.0, p)) * 12) / 12.0
        if q == last_q[0]:
            return
        last_q[0] = q
        color = mix_color(base_color, card_bg, 0.45 * q) if q > 0.0 else base_color
        photo = cached_phase_photo(label.winfo_toplevel(), phase, dot_sz, color, card_bg)
        try:
            label.configure(image=photo)
            label._pulse_photo = photo
        except tk.TclError:
            pass

    driver = motion_tk.PulseDriver(label, _on_pulse)
    label._pulse_driver = driver
    driver.set_active(True)
    return driver


def _phase_color(phase: str, colors: Mapping[str, str], *, subagent: bool = False) -> str:
    return {
        "waiting_approval": colors["warning"],
        "running": colors["subagent"] if subagent else colors["accent"],
        "completed": colors["success"],
    }.get(phase, colors["muted"])


def _cap_title(text: str, limit: int = 24) -> str:
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def _render_subagent_card(
    app: Any,
    parent_frame: tk.Misc,
    session: Any,
    *,
    dot_sz: int,
    branch_sz: int,
    icon_refs: list[ImageTk.PhotoImage],
    pulse_drivers: list[motion_tk.PulseDriver],
    elapsed_bindings: list[tuple[Any, ...]],
    orphan: bool = False,
    orphan_title: str = "",
    scale: float | None = None,
    bundle: FontBundle | None = None,
) -> RoundedPanel:
    s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else _popup_scale(app, parent_frame)
    resolved_bundle = bundle if bundle is not None else make_font_bundle(app, parent_frame)
    is_wait = session.phase == "waiting_approval"
    fill_key = "warning_surface" if is_wait else "subagent_surface"
    outline_key = "border_subtle" if is_wait else "subagent_rail"
    row_fill = app.colors[fill_key]
    card = RoundedPanel(
        parent_frame,
        radius=8,
        fill=row_fill,
        outline=app.colors.get(outline_key, app.colors["border_subtle"]),
        background=app.colors["card"],
        padding=(8, 4),
        fill_key=fill_key,
        bg_key="card",
        shadow=False,
        outline_key=outline_key,
    )
    inner = card.content
    sub_color = _phase_color(session.phase, app.colors, subagent=True)
    p_photo = cached_phase_photo(inner.winfo_toplevel(), session.phase, dot_sz, sub_color, row_fill)
    icon_refs.append(p_photo)
    icon_lbl = tk.Label(inner, image=p_photo, bg=row_fill, borderwidth=0)
    icon_lbl.pack(side="left", padx=(0, app.px(5)))
    if session.phase in ("running", "waiting_approval"):
        pulse_drivers.append(_attach_phase_pulse(icon_lbl, session.phase, dot_sz, sub_color, row_fill))

    role_fg = app.colors["warning"] if is_wait else app.colors["subagent"]
    if orphan:
        brand_res = make_brand_icon_label(
            inner, agent_brand_icon(session.agent_id), max(12, app.px(14)),
            colors=app.colors, bg_key=fill_key,
        )
        if brand_res is not None:
            brand_res[0].pack(side="left", padx=(0, app.px(4)))
            icon_refs.append(brand_res[1])
        otitle = _cap_title(orphan_title or session.label, 20 if getattr(session, "host_app", "") == "orca" else 26)
        tk.Label(
            inner, text=otitle, bg=row_fill, fg=app.colors["text"],
            font=font_tuple(resolved_bundle, "subhead", s), borderwidth=0,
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
        scale=s,
        bundle=resolved_bundle,
    ).pack(side="left", padx=(0, app.px(6)))
    if orphan and getattr(session, "host_app", "") == "orca":
        orca_img = load_brand_icon_image("orca", max(9, app.px(10)), dark=is_dark_colors(app.colors))
        _create_pill_chip(
            inner,
            "Orca",
            fill=app.colors["card"],
            fg=app.colors["muted"],
            bg=row_fill,
            font_family=app.font_family,
            icon_img=orca_img,
            scale=s,
            bundle=resolved_bundle,
        ).pack(side="left", padx=(0, app.px(6)))

    meta_txt = format_session_meta(session, include_source=True)
    meta_lbl = tk.Label(
        inner,
        text=meta_txt,
        bg=row_fill,
        fg=app.colors["warning"] if is_wait else app.colors["muted"],
        font=font_tuple(resolved_bundle, "caption_num", s),
        justify="left",
        anchor="w",
        wraplength=app.px(180),
        borderwidth=0,
    )
    _bind_self_wrap(meta_lbl, app.px(72), app.px(4))
    meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
    card._meta_lbl = meta_lbl
    if session.phase in ("running", "waiting_approval") and session.started_at is not None:
        elapsed_bindings.append((meta_lbl, session, "", meta_txt, False))
    return card
