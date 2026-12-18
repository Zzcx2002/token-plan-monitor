"""Windows Pillow FreeType 2D grayscale anti-aliased Canvas text renderer."""
from __future__ import annotations

import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from contextlib import suppress
from functools import lru_cache
from math import ceil
from pathlib import Path
from typing import Any

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageTk

_MAX_AA_PHOTOS = 512
_AA_PHOTO_CACHE: dict[Any, OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]] = {}
_FONTS_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"

_LATIN_ONLY_FONT_PREFIXES = ("segoe", "cascadia", "consola")


def _normalize_weight(weight: str, family_cf: str) -> str:
    w = weight.strip().casefold()
    if "bold" in w and "semi" not in w:
        return "bold"
    if "semibold" in w or "semi" in w or "semibold" in family_cf:
        return "semibold"
    return "normal"


def _font_candidates(family_cf: str, weight: str) -> tuple[tuple[str, int], ...]:
    if family_cf == "microsoft yahei ui":
        return (("msyhbd.ttc", 1), ("msyh.ttc", 1)) if weight == "bold" else (("msyh.ttc", 1),)
    if family_cf == "microsoft yahei":
        return (("msyhbd.ttc", 0), ("msyh.ttc", 0)) if weight == "bold" else (("msyh.ttc", 0),)
    if "segoe ui" in family_cf:
        is_var = "variable" in family_cf
        if weight == "semibold" or "semibold" in family_cf:
            if is_var:
                return (("SegUIVar.ttf", 0), ("seguisb.ttf", 0), ("segoeuib.ttf", 0), ("segoeui.ttf", 0))
            return (("seguisb.ttf", 0), ("SegUIVar.ttf", 0), ("segoeuib.ttf", 0), ("segoeui.ttf", 0))
        if weight == "bold":
            if is_var:
                return (("SegUIVar.ttf", 0), ("segoeuib.ttf", 0), ("segoeui.ttf", 0))
            return (("segoeuib.ttf", 0), ("SegUIVar.ttf", 0), ("segoeui.ttf", 0))
        return (("SegUIVar.ttf", 0), ("segoeui.ttf", 0)) if is_var else (("segoeui.ttf", 0), ("SegUIVar.ttf", 0))
    if family_cf == "consolas":
        return (("consolab.ttf", 0), ("consola.ttf", 0)) if weight == "bold" else (("consola.ttf", 0),)
    if any(k in family_cf for k in ("cascadia", "mono", "courier", "menlo")):
        if weight == "bold":
            return (("CascadiaMono.ttf", 0), ("consolab.ttf", 0), ("consola.ttf", 0))
        return (("CascadiaMono.ttf", 0), ("consola.ttf", 0))
    return (("msyhbd.ttc", 1), ("msyh.ttc", 1)) if weight == "bold" else (("msyh.ttc", 1),)


@lru_cache(maxsize=64)
def _resolve_font_file(family_cf: str, weight: str) -> tuple[str, int] | None:
    if sys.platform != "win32":
        return None
    for filename, index in _font_candidates(family_cf, weight):
        candidate = _FONTS_DIR / filename
        if candidate.is_file():
            return str(candidate), index
    fallback = ("msyhbd.ttc", 1) if weight == "bold" else ("msyh.ttc", 1)
    for filename, index in (fallback, ("msyh.ttc", 1)):
        candidate = _FONTS_DIR / filename
        if candidate.is_file():
            return str(candidate), index
    return None


@lru_cache(maxsize=128)
def _load_freetype_font(
    path: str,
    index: int,
    px: int,
    family_cf: str,
    weight: str,
) -> ImageFont.FreeTypeFont | None:
    try:
        font = ImageFont.truetype(path, px, index=index)
    except OSError:
        return None
    if path.casefold().endswith("seguivar.ttf"):
        axis_weight = 600 if (weight == "semibold" or "semibold" in family_cf) else (700 if weight == "bold" else 400)
        with suppress(Exception):
            font.set_variation_by_axes([axis_weight])
    return font


def _needs_cjk_fallback(text: str, path: str) -> bool:
    name = Path(path).name.casefold()
    if not name.startswith(_LATIN_ONLY_FONT_PREFIXES):
        return False
    # U+2100+ covers arrows (e.g. ↳), CJK symbols/punctuation, and Han ideographs absent in Segoe/Consolas.
    return any(ord(ch) >= 0x2100 for ch in text)


def _extract_font_spec(canvas: tk.Canvas, font: Any) -> tuple[str, int, str]:
    family = "Microsoft YaHei UI"
    raw_size: int = -12
    weight = "normal"
    if isinstance(font, tkfont.Font):
        family = str(font.cget("family") or family)
        raw_size = int(font.cget("size"))
        weight = str(font.cget("weight") or "normal")
    elif isinstance(font, (tuple, list)) and len(font) >= 2:
        family = str(font[0] or family)
        raw_size = int(font[1])
        mods = " ".join(str(part).casefold() for part in font[2:])
        if "bold" in mods and "semi" not in mods:
            weight = "bold"
        elif "semibold" in mods or "semi" in mods:
            weight = "semibold"
    elif isinstance(font, str) and font.strip():
        try:
            tmp = tkfont.Font(root=canvas, font=font)
            family = str(tmp.cget("family") or family)
            raw_size = int(tmp.cget("size"))
            weight = str(tmp.cget("weight") or "normal")
        except (tk.TclError, ValueError, TypeError):
            pass

    if raw_size < 0:
        px = max(1, -raw_size)
    elif raw_size > 0:
        try:
            scaling = float(canvas.tk.call("tk", "scaling"))
        except (tk.TclError, ValueError, TypeError):
            scaling = 96.0 / 72.0
        px = max(1, round(raw_size * scaling))
    else:
        px = 12
    family_cf = family.strip().casefold()
    return family_cf, px, _normalize_weight(weight, family_cf)


def _toplevel_aa_cache(master: tk.Misc) -> OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]:
    try:
        host: Any = master.winfo_toplevel()
    except (tk.TclError, AttributeError):
        host = master
    cache = _AA_PHOTO_CACHE.get(host)
    if cache is None:
        cache = OrderedDict()
        _AA_PHOTO_CACHE[host] = cache
        if hasattr(host, "bind"):
            with suppress(tk.TclError):
                host.bind(
                    "<Destroy>",
                    lambda e, h=host: _cleanup_toplevel_aa_cache(h, getattr(e, "widget", None)),
                    add=True,
                )
    with suppress(AttributeError):
        host._aa_photo_cache = cache
    return cache


def _cleanup_toplevel_aa_cache(host: Any, widget: Any) -> None:
    if widget is None or widget is host:
        cache = _AA_PHOTO_CACHE.pop(host, None)
        if cache is not None:
            cache.clear()
        if getattr(host, "_aa_photo_cache", None) is not None:
            with suppress(AttributeError):
                host._aa_photo_cache = None


def _parse_rgb(canvas: tk.Canvas, fill: str) -> tuple[int, int, int]:
    try:
        rgb = ImageColor.getrgb(fill)
        return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    except ValueError:
        r, g, b = canvas.winfo_rgb(fill)
        return (r >> 8, g >> 8, b >> 8)


def _render_aa_text_image(pil_font: ImageFont.FreeTypeFont, text: str, rgb: tuple[int, int, int]) -> Image.Image:
    if not text:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    ascent, descent = pil_font.getmetrics()
    h = max(1, ascent + descent)
    bbox = pil_font.getbbox(text, anchor="lt")
    x_off = max(0, ceil(-bbox[0])) if bbox is not None else 0
    bbox_w = ceil(bbox[2] + x_off) if bbox is not None else 0
    w = max(1, bbox_w, round(pil_font.getlength(text)))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((x_off, ascent), text, fill=255, font=pil_font, anchor="ls")
    img = Image.new("RGBA", (w, h), (*rgb, 255))
    img.putalpha(mask)
    return img


def _cached_aa_text_photo(
    canvas: tk.Canvas,
    text: str,
    font: Any,
    fill: str,
) -> ImageTk.PhotoImage | None:
    if sys.platform != "win32" or "\n" in text or "\r" in text:
        return None
    try:
        family_cf, px, weight = _extract_font_spec(canvas, font)
        resolved = _resolve_font_file(family_cf, weight)
        if resolved is None:
            return None
        path, index = resolved
        if text and _needs_cjk_fallback(text, path):
            cjk_resolved = _resolve_font_file("microsoft yahei ui", weight)
            if cjk_resolved is not None:
                path, index = cjk_resolved
                family_cf = "microsoft yahei ui"
        rgb = _parse_rgb(canvas, fill)
    except (tk.TclError, ValueError, TypeError):
        return None

    cache = _toplevel_aa_cache(canvas)
    key = (text, path, index, px, weight, rgb)
    cached = cache.get(key)
    if cached is not None:
        cache.move_to_end(key)
        return cached

    pil_font = _load_freetype_font(path, index, px, family_cf, weight)
    if pil_font is None:
        return None
    try:
        img = _render_aa_text_image(pil_font, text, rgb)
    except (OSError, ValueError, TypeError):
        return None
    try:
        photo = ImageTk.PhotoImage(img, master=canvas)
    except (tk.TclError, AttributeError, RuntimeError):
        return None
    cache[key] = photo
    while len(cache) > _MAX_AA_PHOTOS:
        cache.popitem(last=False)
    return photo


def clear_aa_text_meta(canvas: Any) -> None:
    """Clear stored anti-aliased text metadata and active photo refs on ``canvas``."""
    meta = getattr(canvas, "_aa_text_meta", None)
    if isinstance(meta, dict):
        meta.clear()
    elif hasattr(canvas, "__dict__"):
        canvas._aa_text_meta = {}
    photos = getattr(canvas, "_aa_text_photos", None)
    if isinstance(photos, dict):
        photos.clear()
    elif hasattr(canvas, "__dict__"):
        canvas._aa_text_photos = {}


def draw_canvas_text(
    canvas: Any,
    photo_refs: list[Any],
    x: float,
    y: float,
    *,
    text: str,
    font: Any,
    fill: str,
    anchor: str = "w",
    tags: tuple[str, ...] | list[str] = (),
) -> int:
    """Draw FreeType 2D AA text on Windows Canvas, falling back to ``create_text``."""
    tags_tuple = tuple(tags) if isinstance(tags, (tuple, list)) else ((str(tags),) if tags else ())
    if sys.platform == "win32" and isinstance(canvas, tk.Canvas):
        photo = _cached_aa_text_photo(canvas, text, font, fill)
        if photo is not None:
            photo_refs.append(photo)
            final_tags = tags_tuple if "aa_text" in tags_tuple else (*tags_tuple, "aa_text")
            item_id = canvas.create_image(x, y, image=photo, anchor=anchor, tags=final_tags)
            canvas_any: Any = canvas
            meta = getattr(canvas, "_aa_text_meta", None)
            if not isinstance(meta, dict):
                meta = {}
                canvas_any._aa_text_meta = meta
            meta[item_id] = (text, font, fill, anchor, x, y)
            photos = getattr(canvas, "_aa_text_photos", None)
            if not isinstance(photos, dict):
                photos = {}
                canvas_any._aa_text_photos = photos
            photos[item_id] = photo
            return item_id

    kw: dict[str, Any] = {"text": text, "font": font, "fill": fill, "anchor": anchor}
    if tags_tuple:
        kw["tags"] = tags_tuple
    return canvas.create_text(x, y, **kw)


def update_canvas_text(
    canvas: Any,
    photo_refs: list[Any],
    item_id: int,
    *,
    text: str | None = None,
    fill: str | None = None,
) -> bool:
    """Update an existing AA or native Canvas text item in-place."""
    if text is None and fill is None:
        return False
    meta = getattr(canvas, "_aa_text_meta", None)
    if isinstance(meta, dict) and item_id in meta:
        old_text, font, old_fill, anchor, x, y = meta[item_id]
        new_text = old_text if text is None else text
        new_fill = old_fill if fill is None else fill
        if new_text == old_text and new_fill == old_fill:
            return True
        if sys.platform == "win32" and isinstance(canvas, tk.Canvas):
            photo = _cached_aa_text_photo(canvas, new_text, font, new_fill)
            if photo is not None:
                canvas_any: Any = canvas
                photos = getattr(canvas, "_aa_text_photos", None)
                if not isinstance(photos, dict):
                    photos = {}
                    canvas_any._aa_text_photos = photos
                photos[item_id] = photo
                if photo not in photo_refs:
                    photo_refs.append(photo)
                canvas.itemconfigure(item_id, image=photo)
                meta[item_id] = (new_text, font, new_fill, anchor, x, y)
                return True

    kw: dict[str, Any] = {}
    if text is not None:
        kw["text"] = text
    if fill is not None:
        kw["fill"] = fill
    if not kw:
        return False
    canvas.itemconfigure(item_id, **kw)
    return True


def canvas_text_items(canvas: Any) -> list[tuple[int, str]]:
    """Return ``(item_id, text)`` pairs for both native ``text`` and ``aa_text`` items."""
    meta = getattr(canvas, "_aa_text_meta", None)
    aa_meta = meta if isinstance(meta, dict) else {}
    items: list[tuple[int, str]] = []
    for item_id in canvas.find_all():
        if item_id in aa_meta:
            items.append((item_id, str(aa_meta[item_id][0])))
        elif canvas.type(item_id) == "text":
            items.append((item_id, str(canvas.itemcget(item_id, "text"))))
    return items
