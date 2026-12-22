"""Animated Tk widgets for per-model Token Usage Statistics."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any

from PIL import ImageTk

from ..core.appearance import installed_numeric_font
from ..core.brand_icons import model_brand_icon
from ..core.model_display import format_model_display_name
from ..metered.presentation import format_tokens
from ..metered.token_presentation import TokenModelCardModel
from . import motion as motion_tk
from .brand_icons import cached_brand_photo, is_dark_colors
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import dot_image
from .tk_surfaces import cached_font_families, fit_text, mix_color, quota_ring_image, shared_font
from .tk_widgets import RoundedPanel, VerticalSeam
from .token_stats_charts import (
    FourSegmentTokenBar as FourSegmentTokenBar,
)
from .token_stats_charts import (
    LiveTokenSparkline as LiveTokenSparkline,
)
from .token_stats_charts import (
    ModelShareBar as ModelShareBar,
)
from .typography import make_font_bundle, px_size, role_font
from .win32_display import dpi_scale

_PILL_PAD_X = 6


class AnimatedTokenCounter(tk.Frame):
    """Tabular numeric token counter with interruptible count-up and +Δ pill."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        size: int = 16,
        numeric_font: str | None = None,
        scale: float | None = None,
        bg_key: str = "card",
        fg_key: str = "text",
        formatter: Callable[[int], str] = format_tokens,
    ) -> None:
        bg = colors.get(bg_key, colors["card"])
        super().__init__(master, bg=bg, highlightthickness=0, borderwidth=0)
        self.colors: dict[str, str] = dict(colors)
        self.font_family = font_family
        self._bg_key = bg_key
        self._fg_key = fg_key
        self._formatter = formatter
        self.scale = max(0.5, float(scale)) if scale is not None else dpi_scale(master)
        self._base_size = max(8, int(size))
        self.current_value = 0
        self.target_value = 0
        self._display_override: str | None = None
        self._delta_text = ""

        self._num_family = numeric_font or installed_numeric_font(cached_font_families(master))
        delta_px = 12 if self._base_size >= 20 else 11
        self._font = shared_font(master, self._num_family, px_size(self._base_size, self.scale), "bold")
        self._delta_font = shared_font(master, self._num_family, px_size(delta_px, self.scale), "bold")

        self.value_label = tk.Label(
            self,
            text=formatter(0),
            font=self._font,
            bg=bg,
            fg=colors.get(fg_key, colors["text"]),
            anchor="w",
        )
        self.value_label.pack(side="left")

        self.delta_label = tk.Label(
            self,
            text="",
            font=self._delta_font,
            bg=colors.get("status_ok_tint", colors["card"]),
            fg=colors.get("status_ok_text", colors["success"]),
            padx=max(4, round(_PILL_PAD_X * self.scale)),
            pady=1,
        )

        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_anim_frame,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._delta_anim = motion_tk.ValueAnimator(
            self,
            self._on_delta_frame,
            duration_ms=motion_tk.DUR_FAST,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )

    @property
    def display_text(self) -> str:
        return str(self.value_label.cget("text"))

    def set_value(
        self,
        raw_value: int,
        *,
        display_text: str | None = None,
        delta_text: str = "",
    ) -> None:
        target = max(0, int(raw_value))
        self.target_value = target
        self._display_override = display_text
        if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
            self._anim.snap(float(target))
        else:
            self._anim.animate_to(float(target))

        if delta_text != self._delta_text:
            self._delta_text = delta_text
            if delta_text:
                self.delta_label.configure(text=delta_text)
                if not self.delta_label.winfo_manager():
                    self.delta_label.pack(side="left", padx=(max(4, round(6 * self.scale)), 0))
                if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
                    self._delta_anim.snap(1.0)
                else:
                    self._delta_anim.animate_to(1.0)
            else:
                if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
                    self._delta_anim.snap(0.0)
                else:
                    self._delta_anim.animate_to(0.0)

    def _on_anim_frame(self, val: float) -> None:
        if not self.winfo_exists():
            return
        cur = round(val)
        self.current_value = cur
        if cur == self.target_value and self._display_override is not None:
            txt = self._display_override
        else:
            txt = self._formatter(cur)
        try:
            self.value_label.configure(text=txt)
        except tk.TclError:
            pass

    def _on_delta_frame(self, t: float) -> None:
        if not self.winfo_exists():
            return
        if t <= 0.02 and not self._delta_text:
            if self.delta_label.winfo_manager():
                self.delta_label.pack_forget()
            return
        bg_card = self.colors.get(self._bg_key, self.colors["card"])
        ok_tint = self.colors.get("status_ok_tint", bg_card)
        ok_fg = self.colors.get("status_ok_text", self.colors["success"])
        try:
            self.delta_label.configure(
                bg=mix_color(bg_card, ok_tint, t),
                fg=mix_color(bg_card, ok_fg, t),
            )
        except tk.TclError:
            pass

    def rescale(self, scale: float) -> None:
        s = max(0.5, float(scale))
        self.scale = s
        delta_px = 12 if self._base_size >= 20 else 11
        self._font = shared_font(self, self._num_family, px_size(self._base_size, s), "bold")
        self._delta_font = shared_font(self, self._num_family, px_size(delta_px, s), "bold")
        with suppress(tk.TclError):
            self.value_label.configure(font=self._font)
            self.delta_label.configure(font=self._delta_font, padx=max(4, round(_PILL_PAD_X * s)))
            if self.delta_label.winfo_manager():
                self.delta_label.pack_configure(padx=(max(4, round(6 * s)), 0))

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        bg = colors.get(self._bg_key, colors["card"])
        fg = colors.get(self._fg_key, colors["text"])
        try:
            self.configure(bg=bg)
            self.value_label.configure(bg=bg, fg=fg)
            if self._delta_text:
                self.delta_label.configure(
                    bg=colors.get("status_ok_tint", bg),
                    fg=colors.get("status_ok_text", colors["success"]),
                )
        except tk.TclError:
            pass


class CacheHitRingBadge(tk.Canvas):
    """Quantized cached Pillow arc gauge for cache hit ratio."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        size: int = 40,
        stroke: int = 4,
        bg_key: str = "card",
    ) -> None:
        self.scale = dpi_scale(master)
        self._px_size = max(28, round(size * self.scale))
        self._stroke = max(2, round(stroke * self.scale))
        super().__init__(
            master,
            width=self._px_size,
            height=self._px_size,
            bg=colors.get(bg_key, colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.colors: dict[str, str] = dict(colors)
        self._bg_key = bg_key
        self._ratio = 0.0
        self._photo: ImageTk.PhotoImage | None = None
        self._photo_cache: dict[tuple[int, int, int, str, str], ImageTk.PhotoImage] = {}
        self._last_key: tuple[int, int, int, str, str] | None = None
        self._image_item: int | None = None
        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_frame,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._draw(0.0)

    def set_ratio(self, ratio: float) -> None:
        clamped = max(0.0, min(1.0, float(ratio)))
        if abs(clamped - self._anim.target) < 1e-4 and not self._anim.is_running:
            return
        if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
            self._anim.snap(clamped)
        else:
            self._anim.animate_to(clamped)

    def _on_frame(self, val: float) -> None:
        self._ratio = val
        self._draw(val)

    def _draw(self, ratio: float) -> None:
        if not self.winfo_exists():
            return
        pct = round(max(0.0, min(1.0, ratio)) * 100)
        trough = self.colors["trough"]
        arc_c = self.colors.get("metered_cache", self.colors["success"])
        key = (self._px_size, self._stroke, pct, trough, arc_c)
        if key == self._last_key and self._image_item is not None:
            return
        self._last_key = key
        photo = self._photo_cache.get(key)
        if photo is None:
            img = quota_ring_image(
                self._px_size,
                self._stroke,
                float(pct),
                trough,
                arc_c,
                show_ticks=False,
                show_tip=False,
            )
            photo = ImageTk.PhotoImage(img, master=self)
            if len(self._photo_cache) >= 128:
                self._photo_cache.clear()
            self._photo_cache[key] = photo
        self._photo = photo
        if self._image_item is None:
            self._image_item = self.create_image(0, 0, image=photo, anchor="nw")
        else:
            self.itemconfigure(self._image_item, image=photo)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        self._last_key = None
        self.configure(bg=colors.get(self._bg_key, colors["card"]))
        self._draw(self._ratio)


class _ModelCardRow:
    """Pooled per-model card updated in-place to preserve scroll and hover stability."""

    def __init__(
        self,
        parent: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        model_key: str,
        on_toggle: Callable[[str], None],
        px_fn: Callable[[int], int],
        *,
        scale: float | None = None,
        font_bundle: Any = None,
    ) -> None:
        self.model_key = model_key
        self._on_toggle = on_toggle
        self._colors = dict(colors)
        self._px_fn = px_fn
        self._scale = max(0.5, float(scale)) if scale is not None else dpi_scale(parent)
        self._bundle = make_font_bundle(font_bundle if font_bundle is not None else font_family, parent)
        self._is_active = False
        self._is_focused = False
        self._pulse_phase = 0.0
        self._full_model_name = model_key
        self._last_fitted_name = ""
        self._brand_sz = max(13, px_fn(16))
        self._brand_icon_id: str | None = model_brand_icon(model_key)
        self._brand_photo: ImageTk.PhotoImage | None = None
        self._brand_key: tuple[str | None, bool, str] | None = None

        self.panel = RoundedPanel(
            parent, radius=12, fill=colors["card"], background=colors["surface"],
            outline=colors["border_subtle"], outline_key="border_subtle", padding=(12, 10),
            fill_key="card", bg_key="surface", shadow=False,
        )
        inner = self.panel.content
        inner.configure(cursor="hand2")
        hdr = tk.Frame(inner, bg=colors["card"], cursor="hand2")
        hdr.pack(fill="x")
        dot_sz = max(8, px_fn(10))
        self._dot_sz = dot_sz
        self._dot_photos: dict[tuple[int, str, str], ImageTk.PhotoImage] = {}
        self._dot_photo: ImageTk.PhotoImage | None = None
        self.dot_canvas = tk.Canvas(hdr, width=dot_sz, height=dot_sz, bg=colors["card"], highlightthickness=0)
        self.dot_canvas.pack(side="left", padx=(0, px_fn(6)))
        self._dot_id = self.dot_canvas.create_image(0, 0, anchor="nw")
        self._paint_dot()
        self._pulse = motion_tk.PulseDriver(self.dot_canvas, self._on_pulse)
        self.counter = AnimatedTokenCounter(
            inner, colors, self._bundle.ui, numeric_font=self._bundle.numeric, size=16, scale=self._scale, bg_key="card",
        )
        self.counter.pack(in_=hdr, side="right", padx=(px_fn(6), 0))

        self._name_font = role_font(inner, self._bundle, "subhead_latin", self._scale)
        self.brand_lbl = tk.Label(hdr, bg=colors["card"], borderwidth=0, highlightthickness=0, cursor="hand2")
        self.name_lbl = tk.Label(hdr, text="", font=self._name_font, bg=colors["card"], fg=colors["text"], anchor="w", cursor="hand2")
        self.name_lbl.pack(side="left")
        self._refresh_brand_icon()
        pill_bg = colors.get("hud_slot", colors["field"])
        pill_fg = colors.get("text_secondary", colors.get("status_muted_text", colors["muted"]))
        border_subtle = colors.get("border_subtle", colors["border"])
        micro_font = role_font(inner, self._bundle, "micro", self._scale)
        self.source_lbl = tk.Label(
            hdr, text="", font=micro_font,
            bg=pill_bg, fg=pill_fg,
            padx=px_fn(7), pady=px_fn(2),
            highlightthickness=1, highlightbackground=border_subtle, highlightcolor=border_subtle,
            cursor="hand2",
        )
        self.source_lbl.pack(side="left", padx=(px_fn(6), 0))
        self.share_lbl = tk.Label(hdr, text="", font=micro_font, bg=colors["card"], fg=colors["muted"], cursor="hand2")
        self.share_lbl.pack(side="left", padx=(px_fn(6), 0))

        self.seg_bar = FourSegmentTokenBar(inner, colors, height=6, bg_key="card", font_family=font_family)
        self.seg_bar.configure(cursor="hand2")
        self.seg_bar.pack(fill="x", pady=(px_fn(6), px_fn(6)))

        well_bg = colors.get("well_inset", colors["surface"])
        val_font = shared_font(inner, self._bundle.numeric, px_size(13, self._scale), "bold")
        grid = tk.Frame(
            inner, bg=well_bg, highlightthickness=1,
            highlightbackground=border_subtle, highlightcolor=border_subtle, borderwidth=0,
        )
        grid.pack(fill="x")

        self._cols: list[tuple[tk.Frame, tk.Label, tk.Label]] = []
        self._grid_seams: list[VerticalSeam] = []
        for col, title in enumerate(("输入", "输出", "缓存读", "缓存写")):
            grid.columnconfigure(col * 2, weight=1, uniform="mcol")
            cell = tk.Frame(grid, bg=well_bg, padx=px_fn(8), pady=px_fn(5))
            cell.grid(row=0, column=col * 2, sticky="nsew")
            k_lbl = tk.Label(cell, text=title, font=micro_font, bg=well_bg, fg=colors["muted"], anchor="w")
            k_lbl.pack(anchor="w")
            v_lbl = tk.Label(cell, text="0", font=val_font, bg=well_bg, fg=colors["text"], anchor="w")
            v_lbl.pack(anchor="w")
            self._cols.append((cell, k_lbl, v_lbl))
            if col < 3:
                seam = VerticalSeam(grid, colors, height=22, seam_key="border_subtle")
                seam.grid(row=0, column=col * 2 + 1, sticky="ns", pady=px_fn(5))
                self._grid_seams.append(seam)

        self._hdr, self._grid = hdr, grid
        self._refit_after: str | None = None
        hdr.bind("<Configure>", lambda _e: self._schedule_refit_name(), add=True)
        hdr.bind("<Destroy>", self._on_hdr_destroy, add=True)
        for w in (
            self.panel, self.panel._background, inner, hdr, self.dot_canvas, self.brand_lbl, self.name_lbl,
            self.source_lbl, self.share_lbl, self.counter, self.counter.value_label,
            self.counter.delta_label, grid, *self._grid_seams, *(col_w for col in self._cols for col_w in col),
        ):
            w.bind("<Button-1>", lambda _e, mk=model_key: self._on_toggle(mk))
        self.seg_bar.bind("<Button-1>", lambda _e, mk=model_key: self._on_toggle(mk), add=True)

    def _on_pulse(self, phase: float) -> None:
        self._pulse_phase = phase
        self._paint_dot()

    def _paint_dot(self) -> None:
        if not self.dot_canvas.winfo_exists():
            return
        card_bg = str(self._colors["card"])
        if self._is_active:
            base = self._colors.get("status_ok_dot", self._colors["success"])
            step = round(self._pulse_phase * 10.0) / 10.0
            fill = mix_color(base, card_bg, 0.45 * step) if step > 0 else base
        else:
            fill = self._colors["muted"]
        key = (self._dot_sz, str(fill), card_bg)
        photo = self._dot_photos.get(key)
        if photo is None:
            if len(self._dot_photos) >= 32:
                self._dot_photos.clear()
            photo = ImageTk.PhotoImage(
                dot_image(self._dot_sz, str(fill), background=card_bg),
                master=self.dot_canvas,
            )
            self._dot_photos[key] = photo
        self._dot_photo = photo
        with suppress(tk.TclError):
            self.dot_canvas.itemconfigure(self._dot_id, image=photo)

    def _apply_panel_outline(self, colors: Mapping[str, str]) -> None:
        want = colors["accent"] if self._is_focused else colors["border_subtle"]
        self.panel._explicit_outline = want
        if self.panel.outline != want:
            self.panel.outline = want
            self.panel._image_size = (0, 0)
            self.panel.flush_redraw()

    def _refresh_brand_icon(self) -> None:
        if not self.brand_lbl.winfo_exists():
            return
        bg = str(self._colors["card"])
        key = (self._brand_icon_id, is_dark_colors(self._colors), bg)
        if key == self._brand_key:
            return
        self._brand_key = key
        photo = cached_brand_photo(
            self.brand_lbl, self._brand_icon_id, self._brand_sz,
            dark=key[1], background=bg,
        )
        self._brand_photo = photo
        if photo is not None:
            self.brand_lbl.configure(image=photo, bg=bg)
            if not self.brand_lbl.winfo_manager():
                self.brand_lbl.pack(side="left", before=self.name_lbl, padx=(0, self._px_fn(5)))
        else:
            self.brand_lbl.configure(image="", bg=bg)
            if self.brand_lbl.winfo_manager():
                self.brand_lbl.pack_forget()

    def _on_hdr_destroy(self, event: tk.Event) -> None:
        if event.widget is self._hdr and self._refit_after is not None:
            with suppress(tk.TclError):
                self._hdr.after_cancel(self._refit_after)
            self._refit_after = None

    def _schedule_refit_name(self) -> None:
        if is_live_resizing(self._hdr):
            if (coord := get_resize_coordinator(self._hdr, create=False)) is not None:
                coord.schedule_stage_b(("mcard_name", id(self)), self._refit_name)
            return
        if self._refit_after is None:
            with suppress(tk.TclError):
                self._refit_after = self._hdr.after(33, self._flush_refit_name)

    def _flush_refit_name(self) -> None:
        self._refit_after = None
        self._refit_name()

    def _refit_name(self) -> None:
        if not self._full_model_name or not self.name_lbl.winfo_exists():
            return
        try:
            hdr_w = self._hdr.winfo_width()
            if hdr_w <= 1:
                hdr_w = self._px_fn(420)
            brand_w = (self._brand_sz + self._px_fn(5)) if self._brand_photo is not None else 0
            reserved = (
                max(self.dot_canvas.winfo_reqwidth(), self._px_fn(16))
                + brand_w
                + max(self.counter.winfo_reqwidth(), self._px_fn(76))
                + max(self.source_lbl.winfo_reqwidth(), self._px_fn(48))
                + max(self.share_lbl.winfo_reqwidth(), self._px_fn(64))
                + self._px_fn(28)
            )
            avail = max(float(self._px_fn(80)), float(hdr_w - reserved))
        except tk.TclError:
            return
        fitted = fit_text(self._full_model_name, self._name_font, avail)
        if fitted != self._last_fitted_name:
            self._last_fitted_name = fitted
            with suppress(tk.TclError):
                self.name_lbl.configure(text=fitted)

    def update(self, model: TokenModelCardModel, colors: Mapping[str, str]) -> None:
        self._colors = dict(colors)
        self._is_active = model.is_active
        self._is_focused = model.is_focused
        self._apply_panel_outline(colors)

        self._full_model_name = model.display_name or format_model_display_name(model.model)
        self._brand_icon_id = model_brand_icon(model.model)
        self._refresh_brand_icon()
        self.source_lbl.configure(text=model.sources_text or "本地日志")
        self.share_lbl.configure(text=f"{model.share_text} · {model.requests_text}")
        self.counter.set_value(model.total_tokens, display_text=model.total_text, delta_text=model.delta_text)
        self._refit_name()
        self.seg_bar.set_segments(model.segments)

        out_title = f"输出 · {model.reasoning_note}" if model.reasoning_note else "输出"
        cache_r_title = f"缓存读 · {model.cache_hit_text.removeprefix('命中 ')}"
        self._cols[1][1].configure(text=out_title)
        self._cols[2][1].configure(text=cache_r_title)
        for (_cell, _k_lbl, v_lbl), txt in zip(
            self._cols, (model.input_text, model.output_text, model.cache_read_text, model.cache_write_text),
        ):
            v_lbl.configure(text=txt)

        self._pulse.set_active(model.is_active)
        self._paint_dot()

    def rescale(self, px_fn: Callable[[int], int], scale: float) -> None:
        s = max(0.5, float(scale))
        self._px_fn = px_fn
        self._scale = s
        self._brand_sz = max(13, px_fn(16))
        self._dot_sz = max(8, px_fn(10))
        self._dot_photos.clear()
        with suppress(tk.TclError):
            self.dot_canvas.configure(width=self._dot_sz, height=self._dot_sz)
        self._paint_dot()
        self._brand_key = None
        self._refresh_brand_icon()
        inner = self.panel.content
        self._name_font = role_font(inner, self._bundle, "subhead_latin", s)
        self.name_lbl.configure(font=self._name_font)
        self.counter.rescale(s)
        micro_font = role_font(inner, self._bundle, "micro", s)
        self.source_lbl.configure(font=micro_font, padx=px_fn(7), pady=px_fn(2))
        self.share_lbl.configure(font=micro_font)
        val_font = shared_font(inner, self._bundle.numeric, px_size(13, s), "bold")
        for _cell, k_lbl, v_lbl in self._cols:
            k_lbl.configure(font=micro_font)
            v_lbl.configure(font=val_font)
        self.seg_bar.scale = s
        self.seg_bar.configure(height=max(4, round(6 * s)))
        self.seg_bar._redraw()
        self._refit_name()

    def set_theme(self, colors: Mapping[str, str], *, recursive: bool = True) -> None:
        self._colors = dict(colors)
        bg = colors["card"]
        well_bg = colors.get("well_inset", colors["surface"])
        border_subtle = colors.get("border_subtle", colors["border"])
        if recursive:
            self.panel.set_theme(colors)
        self._apply_panel_outline(colors)
        for w in (self._hdr, self.dot_canvas, self.brand_lbl):
            w.configure(bg=bg)
        self._refresh_brand_icon()
        self._grid.configure(bg=well_bg, highlightbackground=border_subtle, highlightcolor=border_subtle)
        for seam in self._grid_seams:
            seam.set_theme(colors)
        self.name_lbl.configure(bg=bg, fg=colors["text"])
        self.share_lbl.configure(bg=bg, fg=colors["muted"])
        self.source_lbl.configure(
            bg=colors.get("hud_slot", colors["field"]),
            fg=colors.get("text_secondary", colors.get("status_muted_text", colors["muted"])),
            highlightbackground=border_subtle,
            highlightcolor=border_subtle,
        )
        for cell, k_lbl, v_lbl in self._cols:
            cell.configure(bg=well_bg)
            k_lbl.configure(bg=well_bg, fg=colors["muted"])
            v_lbl.configure(bg=well_bg, fg=colors["text"])
        if recursive:
            self.counter.set_theme(colors)
            self.seg_bar.set_theme(colors)
        self._dot_photos.clear()
        self._paint_dot()
