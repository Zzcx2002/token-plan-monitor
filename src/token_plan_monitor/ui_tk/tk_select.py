"""Windows 11 Fluent + shadcn custom readonly select dropdown replacing ttk.Combobox."""
from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from types import SimpleNamespace
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .brand_icons import cached_brand_photo, is_dark_colors
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import chevron_image, to_photo
from .tk_select_popover import _SelectPopover
from .tk_surfaces import fit_text, mix_color, rounded_photo
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale

_CHEVRON_DOWN_DEG = 90.0
_CHEVRON_UP_DEG = 270.0
_MAX_PHOTO_CACHE = 48


class FluentSelect(tk.Canvas):
    """Fluent-styled readonly select control with full ttk.Combobox API compatibility."""

    _active_popover: _SelectPopover | None = None

    @classmethod
    def close_active(cls, *, animate: bool = False) -> None:
        pop = cls._active_popover
        if pop is not None:
            pop.close(animate=animate, restore_focus=False)

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        values: Sequence[str] = (),
        textvariable: tk.StringVar | None = None,
        state: str = "readonly",
        width: int | None = None,
        bg_key: str = "card",
        compact: bool = False,
        max_visible_rows: int = 8,
        icons: Sequence[str | None] | None = None,
        icon_resolver: Callable[[str], str | None] | None = None,
        icon_size: int = 14,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors: dict[str, str] = dict(colors)
        self.font_family = font_family
        self._bg_key = bg_key
        self._compact = bool(compact)
        self._max_visible_rows = max(1, int(max_visible_rows))
        self._logical_height = 30 if self._compact else 32
        self._font_bundle = make_font_bundle(font_family, master)
        self._font = role_font(master, self._font_bundle, "caption", self.scale)
        self._bold_font = role_font(master, self._font_bundle, "caption_bold", self.scale)

        self._values: tuple[str, ...] = tuple(str(v) for v in values)
        self._icons: tuple[str | None, ...] = tuple((str(i) if i else None) for i in icons) if icons else ()
        self._icon_resolver: Callable[[str], str | None] | None = icon_resolver
        self._icon_size: int = max(12, int(icon_size))
        self._char_width: int | None = int(width) if width is not None else None
        self._disabled = str(state) == "disabled"
        self._variable: tk.StringVar | None = textvariable
        self._trace_id: str | None = None
        self._syncing_var = False
        self._select_handlers: list[Callable[[Any], Any]] = []

        self._selected_idx = -1
        self._text = ""
        if self._variable is not None:
            var_val = str(self._variable.get())
            if var_val in self._values:
                self._selected_idx = self._values.index(var_val)
                self._text = var_val
            elif var_val:
                self._text = var_val

        self._hover_level = 0.0
        self._press_level = 0.0
        self._chevron_angle = _CHEVRON_DOWN_DEG
        self._popover: _SelectPopover | None = None
        self._dismissed_at: float = 0.0

        self._bg_cache: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._chev_cache: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._chev_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        self._bg_item: int | None = None
        self._icon_item: int | None = None
        self._text_item: int | None = None
        self._chev_item: int | None = None
        self._cfg_after: str | None = None
        self._stage_a_vector = False

        req_w = self._compute_req_width()
        req_h = max(20, round(self._logical_height * self.scale))
        self._cur_w = req_w
        self._cur_h = req_h

        super().__init__(
            master,
            width=req_w,
            height=req_h,
            bg=self.colors.get(self._bg_key, self.colors["surface"]),
            highlightthickness=0,
            borderwidth=0,
            takefocus=0 if self._disabled else 1,
            cursor="" if self._disabled else "hand2",
        )

        self._hover_driver = motion_tk.HoverPressDriver(
            self,
            self._on_hover_press_frame,
            enter_ms=motion_tk.DUR_HOVER,
            exit_ms=motion_tk.DUR_HOVER_EXIT,
            release_ms=motion_tk.DUR_FAST,
            steps=6,
        )
        self._chev_anim = motion_tk.ValueAnimator(
            self,
            self._on_chevron_frame,
            duration_ms=160,
            easing=motion_tk.ease_enter,
            initial=_CHEVRON_DOWN_DEG,
        )

        if self._variable is not None:
            self._trace_id = self._variable.trace_add("write", self._on_var_write)

        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        for seq in ("<space>", "<Return>", "<KP_Enter>", "<Down>", "<Up>", "<Alt-Down>"):
            self.bind(seq, self._on_open_key)
        self.bind("<Destroy>", self._on_destroy, add=True)
        self._draw()

    def _has_any_icons(self) -> bool:
        return any(self._icons) or self._icon_resolver is not None

    def _compute_req_width(self) -> int:
        if self._char_width is not None:
            zero_w = max(6, self._font.measure("0"))
            icon_extra = (max(12, round(14 * self.scale)) + round(6 * self.scale)) if self._has_any_icons() else 0
            return max(round(56 * self.scale), zero_w * self._char_width + round(40 * self.scale) + icon_extra)
        return round(140 * self.scale)

    @property
    def is_open(self) -> bool:
        return self._popover is not None and not self._popover._closed

    def _resolved_icons(self) -> tuple[str | None, ...]:
        if self._icons:
            return tuple(
                self._icons[i]
                if i < len(self._icons)
                else (self._icon_resolver(v) if self._icon_resolver is not None else None)
                for i, v in enumerate(self._values)
            )
        if self._icon_resolver is not None:
            return tuple(self._icon_resolver(v) for v in self._values)
        return ()

    def _selected_icon(self) -> str | None:
        if 0 <= self._selected_idx < len(self._values):
            if self._icons and self._selected_idx < len(self._icons):
                return self._icons[self._selected_idx]
            if self._icon_resolver is not None:
                return self._icon_resolver(self._values[self._selected_idx])
            return None
        val = self.get()
        if self._icon_resolver is not None and val:
            return self._icon_resolver(val)
        return None

    # ------------------------------------------------- ttk.Combobox API
    def current(self, newindex: int | str | None = None) -> int:
        if newindex is None:
            return self._selected_idx
        idx = int(newindex)
        if not (0 <= idx < len(self._values)):
            raise tk.TclError(f"Index {newindex} out of bounds for values of length {len(self._values)}")
        self._apply_selection(idx)
        return idx

    def get(self) -> str:
        if 0 <= self._selected_idx < len(self._values):
            return self._values[self._selected_idx]
        return self._text

    def selected_value(
        self, default: str | None = None, *, values: Sequence[str] | None = None
    ) -> str | None:
        selected_values = self._values if values is None else values
        if 0 <= self._selected_idx < len(selected_values):
            return selected_values[self._selected_idx]
        return default

    def set(self, value: str) -> None:
        val = str(value)
        self._text = val
        self._selected_idx = self._values.index(val) if val in self._values else -1
        self._sync_var(val)
        self._draw()

    def configure(self, cnf: Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        opts: dict[str, Any] = {}
        if cnf:
            opts.update(cnf)
        opts.update(kwargs)
        if not opts:
            return super().configure()

        redraw = False
        if "values" in opts:
            if self.is_open:
                self.close_popover(animate=False)
            raw_vals = opts.pop("values") or ()
            self._values = tuple(str(v) for v in raw_vals)
            had_icons = bool(self._icons)
            if "icons" not in opts:
                self._icons = ()
                if had_icons and self._char_width is not None and "width" not in opts:
                    req_w = self._compute_req_width()
                    super().configure(width=req_w)
                    if not self.winfo_ismapped():
                        self._cur_w = req_w
            cur_text = self._text
            if not cur_text and self._variable is not None:
                cur_text = str(self._variable.get())
            if cur_text in self._values:
                self._selected_idx = self._values.index(cur_text)
                self._text = cur_text
            else:
                self._selected_idx = -1
            redraw = True

        if "icons" in opts:
            if self.is_open:
                self.close_popover(animate=False)
            raw_icons = opts.pop("icons")
            self._icons = tuple((str(i) if i else None) for i in raw_icons) if raw_icons else ()
            if self._char_width is not None and "width" not in opts:
                req_w = self._compute_req_width()
                super().configure(width=req_w)
                if not self.winfo_ismapped():
                    self._cur_w = req_w
            redraw = True

        if "icon_resolver" in opts:
            if self.is_open:
                self.close_popover(animate=False)
            self._icon_resolver = opts.pop("icon_resolver")
            if self._char_width is not None and "width" not in opts:
                req_w = self._compute_req_width()
                super().configure(width=req_w)
                if not self.winfo_ismapped():
                    self._cur_w = req_w
            redraw = True

        if "state" in opts:
            st = str(opts.pop("state"))
            new_disabled = st == "disabled"
            if new_disabled != self._disabled:
                self._disabled = new_disabled
                if new_disabled:
                    self.close_popover(animate=False)
                    self._hover_driver.reset(0.0, 0.0)
                    self._hover_level = 0.0
                    self._press_level = 0.0
                super().configure(
                    takefocus=0 if new_disabled else 1,
                    cursor="" if new_disabled else "hand2",
                )
                redraw = True

        if "width" in opts:
            w_val = opts.pop("width")
            self._char_width = int(w_val) if w_val is not None else None
            req_w = self._compute_req_width()
            super().configure(width=req_w)
            if not self.winfo_ismapped():
                self._cur_w = req_w
            redraw = True

        if "textvariable" in opts:
            new_var = opts.pop("textvariable")
            self._detach_var()
            self._variable = new_var
            if new_var is not None:
                self._trace_id = new_var.trace_add("write", self._on_var_write)
                self._on_var_write()
            redraw = True

        res = super().configure(**opts) if opts else None
        if redraw:
            self._draw()
        return res

    config = configure

    def cget(self, key: str) -> Any:
        if key == "values":
            return self._values
        if key == "icons":
            return self._icons
        if key == "state":
            return "disabled" if self._disabled else "readonly"
        if key == "width":
            return self._char_width if self._char_width is not None else super().cget("width")
        if key == "textvariable":
            return str(self._variable) if self._variable is not None else ""
        return super().cget(key)

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})

    def bind(
        self,
        sequence: str | None = None,
        func: Callable[..., Any] | None = None,
        add: str | bool | None = None,
    ) -> Any:
        if sequence == "<<ComboboxSelected>>" and func is not None:
            if not add:
                self._select_handlers = [func]
            else:
                self._select_handlers.append(func)
        return super().bind(sequence, func, add)

    def event_generate(self, sequence: str, **kwargs: Any) -> None:
        if sequence == "<<ComboboxSelected>>" and not self.winfo_ismapped():
            ev = SimpleNamespace(widget=self)
            for handler in list(self._select_handlers):
                handler(ev)
            return
        super().event_generate(sequence, **kwargs)

    def unbind(self, sequence: str, funcid: str | None = None) -> None:
        if sequence == "<<ComboboxSelected>>" and funcid is None:
            self._select_handlers.clear()
        super().unbind(sequence, funcid)

    # --------------------------------------------------- theme & lifecycle
    def set_theme(self, colors: Mapping[str, str]) -> None:
        if self.is_open:
            self.close_popover(animate=False)
        self.colors = dict(colors)
        self._bg_cache.clear()
        self._chev_cache.clear()
        if not self.winfo_exists():
            return
        bundle = getattr(self, "_font_bundle", None) or make_font_bundle(self.font_family, self)
        self._font_bundle = bundle
        self._font = role_font(self, bundle, "caption", self.scale)
        self._bold_font = role_font(self, bundle, "caption_bold", self.scale)
        with suppress(tk.TclError):
            self.configure(bg=self.colors.get(self._bg_key, self.colors["surface"]))
        self._draw()

    def rescale(self, new_scale: float) -> None:
        """Update trigger fonts and dimensions when DPI scale changes."""
        if not self.winfo_exists():
            return
        if self.is_open:
            self.close_popover(animate=False)
        scale = max(0.5, float(new_scale))
        if abs(scale - self.scale) < 1e-3:
            return
        self.scale = scale
        bundle = getattr(self, "_font_bundle", None) or make_font_bundle(self.font_family, self)
        self._font_bundle = bundle
        self._font = role_font(self, bundle, "caption", scale)
        self._bold_font = role_font(self, bundle, "caption_bold", scale)
        self._bg_cache.clear()
        self._chev_cache.clear()
        req_w = self._compute_req_width()
        req_h = max(20, round(self._logical_height * scale))
        with suppress(tk.TclError):
            super().configure(width=req_w, height=req_h)
        if not self.winfo_ismapped():
            self._cur_w = req_w
            self._cur_h = req_h
        self._draw()

    def open_popover(self) -> None:
        if self._disabled or not self._values or not self.winfo_exists():
            return
        if self.is_open:
            return
        pop = _SelectPopover(self)
        self._popover = pop
        self._hover_driver.set_pressed(False)
        self._animate_chevron(True)
        self._draw()
        pop.show()

    def close_popover(self, *, animate: bool = True) -> None:
        if self._popover is not None:
            self._popover.close(animate=animate, restore_focus=False)

    def toggle_popover(self) -> None:
        if self._disabled or not self._values:
            return
        if self.is_open:
            self.close_popover(animate=True)
        else:
            self.open_popover()

    def _apply_selection(self, idx: int) -> None:
        if 0 <= idx < len(self._values):
            self._selected_idx = idx
            self._text = self._values[idx]
            self._sync_var(self._text)
            self._draw()

    def _sync_var(self, value: str) -> None:
        if self._variable is None or self._syncing_var:
            return
        self._syncing_var = True
        try:
            if self._variable.get() != value:
                self._variable.set(value)
        except tk.TclError:
            pass
        finally:
            self._syncing_var = False

    def _detach_var(self) -> None:
        if self._variable is not None and self._trace_id is not None:
            with suppress(tk.TclError):
                self._variable.trace_remove("write", self._trace_id)
            self._trace_id = None

    def _on_var_write(self, *_args: Any) -> None:
        if self._syncing_var or self._variable is None or not self.winfo_exists():
            return
        try:
            val = str(self._variable.get())
        except tk.TclError:
            return
        self._text = val
        self._selected_idx = self._values.index(val) if val in self._values else -1
        self._draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._cfg_after is not None:
                with suppress(tk.TclError):
                    self.after_cancel(self._cfg_after)
                self._cfg_after = None
            if self._popover is not None:
                self._popover.close(animate=False, restore_focus=False)
            self._chev_anim.stop()
            self._hover_driver.stop()
            self._detach_var()
            self._variable = None
            self._select_handlers.clear()
            self._bg_cache.clear()
            self._chev_cache.clear()
            self._bg_photo = None
            self._chev_photo = None
            self._icon_photo = None
            self._font = None
            self._bold_font = None

    # ---------------------------------------------------- events & motion
    def _on_configure(self, event: tk.Event) -> None:
        w = max(1, int(getattr(event, "width", 1)))
        h = max(1, int(getattr(event, "height", 1)))
        if w != self._cur_w or h != self._cur_h:
            self._cur_w, self._cur_h = w, h
            if is_live_resizing(self):
                if (coord := get_resize_coordinator(self, create=False)) is not None:
                    coord.schedule_stage_b(("fselect", id(self)), self._stage_b_draw)
            if self._cfg_after is None:
                try:
                    self._cfg_after = self.after(16, self._flush_configure)
                except tk.TclError:
                    self._draw()

    def _flush_configure(self) -> None:
        self._cfg_after = None
        if self.winfo_exists():
            self._draw()

    def _stage_b_draw(self) -> None:
        if self._cfg_after is not None:
            with suppress(tk.TclError):
                self.after_cancel(self._cfg_after)
            self._cfg_after = None
        if self.winfo_exists():
            self._stage_a_vector = False
            self._bg_item = self._icon_item = self._text_item = self._chev_item = None
            self._draw()

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._disabled:
            self._hover_driver.set_hover(True)

    def _on_leave(self, _event: tk.Event) -> None:
        self._hover_driver.set_hover(False)
        self._hover_driver.set_pressed(False)

    def _on_press(self, _event: tk.Event) -> str:
        if self._disabled:
            return "break"
        if not self.is_open and (time.monotonic() - self._dismissed_at) < 0.22:
            self._dismissed_at = 0.0
            return "break"
        with suppress(tk.TclError):
            self.focus_set()
        self._hover_driver.set_pressed(True)
        self.toggle_popover()
        return "break"

    def _on_release(self, _event: tk.Event) -> None:
        if not self._disabled:
            self._hover_driver.set_pressed(False)

    def _on_open_key(self, _event: tk.Event) -> str:
        if not self._disabled:
            self.open_popover()
        return "break"

    def _on_hover_press_frame(self, hover: float, press: float) -> None:
        self._hover_level = hover
        self._press_level = press
        self._draw()

    def _animate_chevron(self, opened: bool) -> None:
        self._chev_anim.easing = motion_tk.ease_enter if opened else motion_tk.ease_exit
        self._chev_anim.animate_to(
            _CHEVRON_UP_DEG if opened else _CHEVRON_DOWN_DEG,
            duration_ms=160 if opened else 120,
        )

    def _on_chevron_frame(self, angle: float) -> None:
        self._chevron_angle = angle
        self._draw()

    # ------------------------------------------------------------ drawing
    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c, s = self.colors, self.scale
        w = max(1, self._cur_w)
        h = max(1, self._cur_h)
        bg = c.get(self._bg_key, c["surface"])
        radius = round(8 * s)

        focused = False
        if not self._disabled:
            with suppress(tk.TclError):
                focused = str(self.focus_get()) == str(self)

        base_outline = c.get("field_outline", c["border"])
        if self._disabled:
            fill = c["trough"]
            outline = c.get("border_subtle", c["border"])
            text_col = c["muted"]
            chev_col = c["muted"]
        else:
            fill = c.get("field", c["card"])
            if self._hover_level > 0.0:
                fill = mix_color(fill, c["hover"], 0.65 * self._hover_level)
            if self._press_level > 0.0:
                fill = mix_color(fill, c["pressed"], 0.60 * self._press_level)
            if self.is_open or focused:
                outline = c.get("focus", c["accent"])
            elif self._hover_level > 0.0:
                outline = mix_color(base_outline, c["muted"], 0.35 * self._hover_level)
            else:
                outline = base_outline
            text_col = c["text"]
            chev_col = c["text"] if (self.is_open or self._hover_level > 0.2) else c["muted"]

        if is_live_resizing(self):
            self._stage_a_vector = True
            self._bg_item = self._icon_item = self._text_item = self._chev_item = None
            self.delete("all")
            self.create_rectangle(0, 0, max(1, w - 1), max(1, h - 1), fill=fill, outline=outline)
            self.create_text(round(10 * s), h / 2.0, text=self.get(), font=self._font, fill=text_col, anchor="w")
            return
        if getattr(self, "_stage_a_vector", False):
            self._stage_a_vector = False
            self._bg_item = self._icon_item = self._text_item = self._chev_item = None
        bg_key = (w, h, radius, fill, outline, bg)
        bg_photo = self._bg_cache.get(bg_key)
        if bg_photo is None:
            if len(self._bg_cache) >= _MAX_PHOTO_CACHE:
                self._bg_cache.clear()
            bg_photo = rounded_photo(
                w, h, radius=radius, fill=fill, outline=outline, background=bg, shadow=False, master=self,
            )
            self._bg_cache[bg_key] = bg_photo
        self._bg_photo = bg_photo

        chev_sz = max(10, round(12 * s))
        q_angle = round(self._chevron_angle / 22.5) * 22.5
        chev_key = (chev_sz, chev_col, fill, q_angle)
        chev_photo = self._chev_cache.get(chev_key)
        if chev_photo is None:
            if len(self._chev_cache) >= _MAX_PHOTO_CACHE:
                self._chev_cache.clear()
            chev_photo = to_photo(
                chevron_image("down", chev_sz, chev_col, background=fill, angle_deg=q_angle),
                master=self,
            )
            self._chev_cache[chev_key] = chev_photo
        self._chev_photo = chev_photo

        pad_left = round(10 * s)
        icon_id = self._selected_icon()
        icon_sz = max(12, round(self._icon_size * s))
        icon_photo = (
            cached_brand_photo(self, icon_id, icon_sz, dark=is_dark_colors(c), background=None)
            if icon_id
            else None
        )
        self._icon_photo = icon_photo
        text_x = pad_left + (icon_sz + round(6 * s) if icon_photo is not None else 0)
        chev_right = w - round(10 * s)
        max_txt_w = max(8.0, chev_right - chev_sz - round(8 * s) - text_x)
        display_txt = fit_text(self.get(), self._font, max_txt_w)
        cy = h / 2.0

        if self._bg_item is None or self._icon_item is None or self._text_item is None or self._chev_item is None:
            self.delete("all")
            self._bg_item = self.create_image(0, 0, image=bg_photo, anchor="nw")
            if icon_photo is not None:
                self._icon_item = self.create_image(pad_left, cy, image=icon_photo, anchor="w")
            else:
                self._icon_item = self.create_image(pad_left, cy, anchor="w", state="hidden")
            self._text_item = self.create_text(text_x, cy, text=display_txt, font=self._font, fill=text_col, anchor="w")
            self._chev_item = self.create_image(chev_right, cy, image=chev_photo, anchor="e")
            return

        self.itemconfigure(self._bg_item, image=bg_photo)
        if icon_photo is not None:
            self.coords(self._icon_item, pad_left, cy)
            self.itemconfigure(self._icon_item, image=icon_photo, state="normal")
        else:
            self.itemconfigure(self._icon_item, state="hidden")
        self.coords(self._text_item, text_x, cy)
        self.itemconfigure(self._text_item, text=display_txt, font=self._font, fill=text_col)
        self.coords(self._chev_item, chev_right, cy)
        self.itemconfigure(self._chev_item, image=chev_photo)
