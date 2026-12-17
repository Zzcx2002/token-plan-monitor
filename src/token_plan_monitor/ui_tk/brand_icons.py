"""Tkinter PhotoImage LRU cache and rendering helpers for official brand icons."""
from __future__ import annotations

import tkinter as tk
from collections import OrderedDict
from collections.abc import Callable, Mapping
from contextlib import suppress
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from ..core.brand_icons import load_brand_icon_image

_BRAND_PHOTO_CACHE: dict[Any, OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]] = {}
_MAX_BRAND_PHOTOS = 256


def is_dark_colors(colors: Mapping[str, str]) -> bool:
    """Return True when the active theme palette has a dark card/surface fill."""
    bg = str(colors.get("card") or colors.get("surface") or "#ffffff")
    if bg.startswith("#") and len(bg) == 7:
        try:
            return sum(bytes.fromhex(bg[1:])) < 384
        except ValueError:
            return False
    return False


def _toplevel_brand_cache(master: tk.Misc) -> OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]:
    try:
        host: Any = master.winfo_toplevel()
    except (tk.TclError, AttributeError):
        host = master
    cache = _BRAND_PHOTO_CACHE.get(host)
    if cache is None:
        cache = OrderedDict()
        _BRAND_PHOTO_CACHE[host] = cache
        if hasattr(host, "bind"):
            try:
                host.bind(
                    "<Destroy>",
                    lambda e, h=host: _cleanup_toplevel_brand_cache(h, getattr(e, "widget", None)),
                    add=True,
                )
            except tk.TclError:
                pass
    try:
        host._brand_photo_cache = cache
    except AttributeError:
        pass
    return cache


def _cleanup_toplevel_brand_cache(host: Any, widget: Any) -> None:
    if widget is None or widget is host:
        cache = _BRAND_PHOTO_CACHE.pop(host, None)
        if cache is not None:
            cache.clear()
        if getattr(host, "_brand_photo_cache", None) is not None:
            try:
                host._brand_photo_cache = None
            except AttributeError:
                pass


def cached_brand_photo(
    master: tk.Misc,
    icon_id: str | None,
    size: int,
    *,
    dark: bool = False,
    background: str | None = None,
    pad_right: int = 0,
) -> ImageTk.PhotoImage | None:
    """Return a cached ``ImageTk.PhotoImage`` for ``icon_id`` scoped to ``master``'s toplevel."""
    if not icon_id:
        return None
    s = max(8, int(size))
    pad = max(0, int(pad_right))
    dark_flag = bool(dark)
    cache = _toplevel_brand_cache(master)
    key = (icon_id, s, dark_flag, background, pad)
    cached = cache.get(key)
    if cached is not None:
        cache.move_to_end(key)
        return cached
    img = load_brand_icon_image(icon_id, s, dark=dark_flag, background=background)
    if img is None:
        return None
    if pad > 0:
        padded = Image.new("RGBA", (s + pad, s), background if background is not None else (0, 0, 0, 0))
        padded.paste(img, (0, 0))
        img = padded
    try:
        photo = ImageTk.PhotoImage(img, master=master)
    except (tk.TclError, AttributeError, RuntimeError):
        return None
    cache[key] = photo
    while len(cache) > _MAX_BRAND_PHOTOS:
        cache.popitem(last=False)
    return photo


def draw_canvas_brand_icon(
    canvas: tk.Canvas,
    photo_refs: list[Any],
    x: float,
    cy: float,
    icon_id: str | None,
    size: int,
    *,
    dark: bool,
    gap: float = 4.0,
) -> float:
    """Draw a brand icon vertically centered at ``cy`` on ``canvas`` and return x-advance."""
    if not icon_id:
        return 0.0
    s = max(8, int(size))
    photo = cached_brand_photo(canvas, icon_id, s, dark=dark, background=None)
    if photo is None:
        return 0.0
    photo_refs.append(photo)
    canvas.create_image(x + s / 2.0, cy, image=photo, anchor="center")
    return float(s) + gap


def make_brand_icon_label(
    parent: tk.Misc,
    icon_id: str | None,
    size: int,
    *,
    colors: Mapping[str, str],
    bg_key: str = "card",
    cursor: str = "",
) -> tuple[tk.Label, ImageTk.PhotoImage] | None:
    """Create a borderless ``tk.Label`` displaying ``icon_id`` composited onto ``colors[bg_key]``."""
    if not icon_id:
        return None
    bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
    photo = cached_brand_photo(
        parent,
        icon_id,
        size,
        dark=is_dark_colors(colors),
        background=bg,
    )
    if photo is None:
        return None
    lbl = tk.Label(
        parent,
        image=photo,
        bg=bg,
        borderwidth=0,
        highlightthickness=0,
        cursor=cursor,
    )
    lbl._brand_photo = photo  # type: ignore[attr-defined]
    return lbl, photo


def set_ttk_label_brand_icon(
    label: Any,
    icon_id: str | None,
    size: int,
    *,
    colors: Mapping[str, str] | None,
    bg_key: str = "surface",
) -> None:
    """Attach or clear a brand icon on a ``ttk.Label`` with strong photo retention."""
    if label is None or colors is None or not hasattr(label, "configure"):
        return
    bg = str(colors.get(bg_key) or colors.get("surface") or colors.get("card") or "#ffffff")
    photo = (
        cached_brand_photo(
            label,
            icon_id,
            size,
            dark=is_dark_colors(colors),
            background=bg,
            pad_right=max(4, round(size * 0.28)),
        )
        if icon_id
        else None
    )
    try:
        if photo is not None:
            label._brand_photo = photo
            label.configure(image=photo, compound="left")
        else:
            label._brand_photo = None
            label.configure(image="", compound="none")
    except (tk.TclError, AttributeError, TypeError):
        pass


def set_checkbutton_brand_icon(
    btn: Any,
    icon_id: str | None,
    size: int,
    *,
    colors: Mapping[str, str] | None,
    bg_key: str = "card",
    label: str | None = None,
) -> None:
    """Attach or clear a brand icon on a ``ttk.Checkbutton``, retaining ``_brand_photo``."""
    if btn is None or colors is None or not hasattr(btn, "configure"):
        return
    bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
    photo = (
        cached_brand_photo(
            btn,
            icon_id,
            size,
            dark=is_dark_colors(colors),
            background=bg,
        )
        if icon_id
        else None
    )
    try:
        if photo is not None:
            btn._brand_photo = photo
            opts: dict[str, Any] = {"image": photo, "compound": "left"}
            if label is not None:
                opts["text"] = f" {label}"
            btn.configure(**opts)
        else:
            btn._brand_photo = None
            opts = {"image": "", "compound": "none"}
            if label is not None:
                opts["text"] = label
            btn.configure(**opts)
    except (tk.TclError, AttributeError, TypeError):
        if label is not None:
            with suppress(tk.TclError, AttributeError, TypeError):
                btn.configure(text=label)


def attach_legend_brand_icon(
    parent: tk.Misc,
    icon_id: str | None,
    size: int,
    *,
    colors: Mapping[str, str],
    bg_key: str,
    on_click: Callable[[Any], Any] | None,
    photo_refs: list[Any],
) -> tk.Label | None:
    """Pack a clickable brand icon into a legend row and append its photo to ``photo_refs``."""
    built = make_brand_icon_label(
        parent,
        icon_id,
        size,
        colors=colors,
        bg_key=bg_key,
        cursor="hand2" if on_click is not None else "",
    )
    if built is None:
        return None
    icon_lbl, photo = built
    photo_refs.append(photo)
    icon_lbl.pack(side="left", padx=(0, 3))
    if on_click is not None:
        icon_lbl.bind("<Button-1>", on_click)
    return icon_lbl


def draw_card_header_brand_icon(
    card: Any,
    inset: float,
    header_y: float,
    icon_id: str | None,
    *,
    avail_w: float | None = None,
) -> float:
    """Draw an optional provider brand icon at the left of a ``QuotaCard`` header."""
    if not icon_id:
        return 0.0
    s = float(getattr(card, "scale", 1.0))
    if avail_w is not None and avail_w < 48.0 * s:
        return 0.0
    size = max(12, round(15 * s))
    return draw_canvas_brand_icon(
        card,
        card._pill_images,
        inset,
        header_y,
        icon_id,
        size,
        dark=is_dark_colors(card.colors),
        gap=5.0 * s,
    )


@lru_cache(maxsize=64)
def _generic_network_image(size: int, fg: str, background: str | None = None) -> Image.Image:
    s = max(8, int(size))
    scale = 2
    hi = s * scale
    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    pad = max(2, round(hi * 0.12))
    stroke = max(2, round(hi * 0.085))
    mid = hi / 2.0
    draw.ellipse((pad, pad, hi - pad - 1, hi - pad - 1), outline=fg, width=stroke)
    meridian_inset = round(hi * 0.27)
    draw.ellipse((pad + meridian_inset, pad, hi - pad - meridian_inset - 1, hi - pad - 1), outline=fg, width=max(1, stroke - 1))
    draw.line((pad + 1, round(mid), hi - pad - 2, round(mid)), fill=fg, width=max(1, stroke - 1))
    img = canvas.resize((s, s), Image.Resampling.LANCZOS)
    if background is not None:
        backing = Image.new("RGBA", (s, s), background)
        backing.alpha_composite(img)
        return backing
    return img


def cached_generic_network_photo(
    master: tk.Misc,
    size: int,
    *,
    colors: Mapping[str, str],
    background: str | None = None,
    pad_right: int = 0,
) -> ImageTk.PhotoImage | None:
    """Return a cached generic globe/network fallback ``PhotoImage`` for proxy accounts."""
    s = max(8, int(size))
    pad = max(0, int(pad_right))
    fg = str(colors.get("muted") or colors.get("text_secondary") or "#6b7280")
    cache = _toplevel_brand_cache(master)
    key = ("__generic_network__", s, fg, background, pad)
    cached = cache.get(key)
    if cached is not None:
        cache.move_to_end(key)
        return cached
    img = _generic_network_image(s, fg, background=background)
    if pad > 0:
        padded = Image.new("RGBA", (s + pad, s), background if background is not None else (0, 0, 0, 0))
        padded.paste(img, (0, 0))
        img = padded
    try:
        photo = ImageTk.PhotoImage(img, master=master)
    except (tk.TclError, AttributeError, RuntimeError):
        return None
    cache[key] = photo
    while len(cache) > _MAX_BRAND_PHOTOS:
        cache.popitem(last=False)
    return photo


def make_generic_network_icon_label(
    parent: tk.Misc,
    size: int,
    *,
    colors: Mapping[str, str],
    bg_key: str = "card",
    cursor: str = "",
) -> tuple[tk.Label, ImageTk.PhotoImage] | None:
    """Create a borderless ``tk.Label`` displaying the generic network fallback icon."""
    bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
    photo = cached_generic_network_photo(parent, size, colors=colors, background=bg)
    if photo is None:
        return None
    lbl = tk.Label(
        parent,
        image=photo,
        bg=bg,
        borderwidth=0,
        highlightthickness=0,
        cursor=cursor,
    )
    lbl._brand_photo = photo  # type: ignore[attr-defined]
    return lbl, photo


def draw_canvas_generic_network_icon(
    canvas: tk.Canvas,
    photo_refs: list[Any],
    x: float,
    cy: float,
    size: int,
    *,
    colors: Mapping[str, str],
    gap: float = 4.0,
) -> float:
    """Draw a generic network fallback icon on ``canvas`` and return x-advance."""
    s = max(8, int(size))
    photo = cached_generic_network_photo(canvas, s, colors=colors, background=None)
    if photo is None:
        return 0.0
    photo_refs.append(photo)
    canvas.create_image(x + s / 2.0, cy, image=photo, anchor="center")
    return float(s) + gap
