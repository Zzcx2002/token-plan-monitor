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
from .aa_text import draw_canvas_text, measure_canvas_text
from .brand_icons import is_dark_colors, make_brand_icon_label
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import branch_rail_image, chevron_image, phase_icon_image, subagent_branch_image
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
    """Create a 3x supersampled rounded pill chip canvas with FreeType AA text."""
    s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
    resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
    font = role_font(master, resolved_bundle, "micro_bold", s)
    h = max(16, round(18 * s))
    pad_l = round(6 * s) if icon_img is not None else round(7 * s)
    pad_r = round(7 * s)
    gap = round(3 * s) if icon_img is not None else 0
    icon_w = icon_img.width if icon_img is not None else 0
    canvas = tk.Canvas(
        master,
        width=h,
        height=h,
        bg=bg,
        highlightthickness=0,
        borderwidth=0,
    )
    tw = round(measure_canvas_text(canvas, text, font)) if text else 0
    w = max(h, pad_l + icon_w + gap + tw + pad_r)
    canvas.configure(width=w, height=h)
    bg_photo = pill_photo(w, h, fill=fill, background=bg, master=canvas)
    canvas._bg_photo = bg_photo
    canvas._font = font
    canvas._aa_photos = []
    canvas.create_image(0, 0, image=bg_photo, anchor="nw")
    if icon_img is not None:
        icon_photo = ImageTk.PhotoImage(icon_img, master=canvas)
        canvas._icon_photo = icon_photo
        canvas.create_image(pad_l + icon_w / 2, h / 2, image=icon_photo, anchor="center")
        draw_canvas_text(
            canvas, canvas._aa_photos, pad_l + icon_w + gap, h / 2, text=text, font=font, fill=fg, anchor="w"
        )
    else:
        draw_canvas_text(canvas, canvas._aa_photos, w / 2, h / 2, text=text, font=font, fill=fg, anchor="center")
    return canvas


class _BranchRailCanvas(tk.Canvas):
    """Per-row 4x+BOX AA L-shaped subagent branch connector matching the floating island."""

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
        self._rail_photo: ImageTk.PhotoImage | None = None
        self._rail_key: tuple[int, int, str, bool] | None = None
        self._cfg_after: str | None = None
        self.bind("<Configure>", self._schedule_draw, add=True)
        self.bind("<Destroy>", self._on_rail_destroy, add=True)

    def _on_rail_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
            self._cfg_after = None

    def _schedule_draw(self, _event: tk.Event) -> None:
        if is_live_resizing(self):
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("brail", id(self)), self._stage_b_draw)
        if self._cfg_after is None:
            try:
                self._cfg_after = self.after(33, self._flush_draw)
            except tk.TclError:
                self._draw()

    def _flush_draw(self) -> None:
        self._cfg_after = None
        self._draw()

    def _stage_b_draw(self) -> None:
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
            self._cfg_after = None
        self._rail_key = None
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        w = max(14, self.winfo_width())
        h = max(20, self.winfo_height())
        if is_live_resizing(self):
            self._rail_key = None
            self.delete("all")
            rx, cy = round(w * 0.36), h / 2.0
            rw = max(1, round(1.5 * self._scale))
            self.create_line(rx, 0, rx, h if self._has_next else cy, fill=self._color, width=rw)
            self.create_line(rx, cy, w, cy, fill=self._color, width=rw)
            return
        key = (w, h, self._color, self._has_next)
        if key == self._rail_key and self._rail_photo is not None:
            return
        self._rail_key = key
        self.delete("all")
        s = self._scale
        rx = round(w * 0.36)
        elbow = max(2, round(min(5.0 * s, max(2.0, h / 2.0 - 1.0))))
        rw = max(1, round(1.5 * s))
        img = branch_rail_image(w, h, self._color, has_next=self._has_next, rail_x=rx, stroke=rw, elbow=elbow)
        self._rail_photo = ImageTk.PhotoImage(img, master=self)
        self.create_image(0, 0, image=self._rail_photo, anchor="nw")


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
        "waiting": colors.get("status_waiting_dot", colors["muted"]),
    }.get(phase, colors["muted"])


def _cap_title(text: str, limit: int = 24) -> str:
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def fit_label_text(text: str, max_px: float, font: Any | None) -> str:
    """Fit ``text`` into ``max_px`` pixels using binary search with ``…`` ellipsis."""
    if not text or max_px <= 0 or font is None or not hasattr(font, "measure"):
        return text
    try:
        if font.measure(text) <= max_px:
            return text
        ell = "…"
        ell_w = font.measure(ell)
        if ell_w >= max_px:
            return ell
        lo, hi = 1, len(text)
        best = text[0]
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[:mid].rstrip()
            if not cand:
                lo = mid + 1
                continue
            if font.measure(cand + ell) <= max_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best + ell
    except (tk.TclError, AttributeError, TypeError, ValueError):
        return text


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
    title_bindings: list[tuple[Any, ...]] | None = None,
    avail_width: int | None = None,
) -> RoundedPanel:
    s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else _popup_scale(app, parent_frame)
    resolved_bundle = bundle if bundle is not None else make_font_bundle(app, parent_frame)
    is_wait_app = session.phase == "waiting_approval"
    is_standby = session.phase == "waiting"
    fill_key = (
        "warning_surface" if is_wait_app else ("status_waiting_tint" if is_standby else "subagent_surface")
    )
    outline_key = "border_subtle" if (is_wait_app or is_standby) else "subagent_rail"
    row_fill = app.colors.get(fill_key, app.colors["subagent_surface"])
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
    head_row = tk.Frame(inner, bg=row_fill, borderwidth=0, highlightthickness=0)
    head_row.pack(fill="x")
    sub_color = _phase_color(session.phase, app.colors, subagent=True)
    p_photo = cached_phase_photo(head_row.winfo_toplevel(), session.phase, dot_sz, sub_color, row_fill)
    icon_refs.append(p_photo)
    icon_lbl = tk.Label(head_row, image=p_photo, bg=row_fill, borderwidth=0)
    icon_lbl.pack(side="left", padx=(0, app.px(5)))
    if session.phase in ("running", "waiting_approval"):
        pulse_drivers.append(_attach_phase_pulse(icon_lbl, session.phase, dot_sz, sub_color, row_fill))

    role_fg = (
        app.colors["warning"] if is_wait_app
        else (app.colors.get("status_waiting_text", app.colors["muted"]) if is_standby else app.colors["subagent"])
    )
    brand_res = make_brand_icon_label(
        head_row, agent_brand_icon(session.agent_id), max(12, app.px(14)),
        colors=app.colors, bg_key=fill_key,
    )
    if brand_res is not None:
        brand_res[0].pack(side="left", padx=(0, app.px(4)))
        icon_refs.append(brand_res[1])

    row_px = avail_width or max(app.px(260), getattr(app, "_popup_wrap_width", app.px(400)) - app.px(64))
    narrow = row_px < app.px(360)

    if orphan:
        full_otitle = orphan_title or session.label
        title_font = role_font(head_row, resolved_bundle, "subhead", s)
        reserve_px = app.px(136 if getattr(session, "host_app", "") == "orca" else 108)
        title_budget = max(app.px(64), row_px - reserve_px if narrow else int(row_px * 0.44))
        otitle = fit_label_text(full_otitle, title_budget, title_font)
        otitle_lbl = tk.Label(
            head_row, text=otitle, bg=row_fill, fg=app.colors["text"],
            font=title_font, borderwidth=0,
        )
        otitle_lbl.pack(side="left")
        if title_bindings is not None:
            title_bindings.append((otitle_lbl, full_otitle, title_font, reserve_px, narrow))
        b_photo = ImageTk.PhotoImage(
            subagent_branch_image(branch_sz, role_fg, background=row_fill), master=head_row,
        )
        icon_refs.append(b_photo)
        tk.Label(head_row, image=b_photo, bg=row_fill, borderwidth=0).pack(
            side="left", padx=(app.px(4), app.px(3)),
        )
    _create_pill_chip(
        head_row,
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
            head_row,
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
    meta_fg = (
        app.colors["warning"] if is_wait_app
        else (app.colors.get("status_waiting_text", app.colors["muted"]) if is_standby else app.colors["muted"])
    )
    meta_parent = inner if narrow else head_row
    meta_lbl = tk.Label(
        meta_parent,
        text=meta_txt,
        bg=row_fill,
        fg=meta_fg,
        font=font_tuple(resolved_bundle, "caption_num", s),
        justify="left",
        anchor="w",
        wraplength=max(app.px(140), row_px - app.px(28)),
        borderwidth=0,
    )
    _bind_self_wrap(meta_lbl, app.px(120), app.px(4))
    if narrow:
        meta_lbl.pack(fill="x", anchor="w", padx=(app.px(18), 0), pady=(app.px(2), 0))
    else:
        meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
    card._meta_lbl = meta_lbl
    if session.phase in ("running", "waiting_approval") and session.started_at is not None:
        elapsed_bindings.append((meta_lbl, session, "", meta_txt, False))
    return card
