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

from .resize_coordinator import is_live_resizing
from .tk_surfaces import fit_text
from .win32_display import dpi_scale

_MAX_AA_PHOTOS = 256
_AA_PHOTO_CACHE: dict[Any, OrderedDict[tuple[Any, ...], ImageTk.PhotoImage]] = {}
_FONTS_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def _normalize_weight(weight: str, family_cf: str) -> str:
    w = weight.strip().casefold()
    if "bold" in w and "semi" not in w:
        return "bold"
    if "semibold" in w or "semi" in w or "semibold" in family_cf:
        return "semibold"
    return "normal"


def _is_mono_family(family_cf: str) -> bool:
    return family_cf == "consolas" or any(k in family_cf for k in ("cascadia", "mono", "courier", "menlo"))


def _font_candidates(family_cf: str, weight: str) -> tuple[tuple[str, int], ...]:
    is_heavy = weight in ("bold", "semibold")
    if family_cf == "microsoft yahei ui":
        return (
            (("msyhbd.ttc", 1), ("msyhbd.ttc", 0), ("msyh.ttc", 1), ("msyh.ttc", 0))
            if is_heavy
            else (("msyh.ttc", 1), ("msyh.ttc", 0))
        )
    if family_cf == "microsoft yahei":
        return (("msyhbd.ttc", 0), ("msyh.ttc", 0)) if is_heavy else (("msyh.ttc", 0),)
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
        return (("consolab.ttf", 0), ("consola.ttf", 0)) if is_heavy else (("consola.ttf", 0),)
    if any(k in family_cf for k in ("cascadia", "mono", "courier", "menlo")):
        if is_heavy:
            return (("CascadiaMono.ttf", 0), ("consolab.ttf", 0), ("consola.ttf", 0))
        return (("CascadiaMono.ttf", 0), ("consola.ttf", 0))
    return (
        (("msyhbd.ttc", 1), ("msyhbd.ttc", 0), ("msyh.ttc", 1), ("msyh.ttc", 0))
        if is_heavy
        else (("msyh.ttc", 1), ("msyh.ttc", 0))
    )


@lru_cache(maxsize=64)
def _resolve_font_file(family_cf: str, weight: str) -> tuple[str, int] | None:
    if sys.platform != "win32":
        return None
    for filename, index in _font_candidates(family_cf, weight):
        candidate = _FONTS_DIR / filename
        if candidate.is_file():
            return str(candidate), index
    fallback = ("msyhbd.ttc", 1) if weight in ("bold", "semibold") else ("msyh.ttc", 1)
    for filename, index in (fallback, ("msyh.ttc", 1), ("msyh.ttc", 0)):
        candidate = _FONTS_DIR / filename
        if candidate.is_file():
            return str(candidate), index
    return None


def _apply_variation_axes(font: ImageFont.FreeTypeFont, px: int, family_cf: str, weight: str) -> bool:
    axes = font.get_variation_axes()
    if not axes:
        return False
    target_weight = 600 if (weight == "semibold" or "semibold" in family_cf) else (700 if weight == "bold" else 400)
    values: list[float] = []
    for axis in axes:
        raw_name = axis.get("name", "")
        name = (raw_name.decode("utf-8", errors="ignore") if isinstance(raw_name, bytes) else str(raw_name)).casefold()
        raw_lo = axis.get("minimum")
        raw_hi = axis.get("maximum")
        raw_default = axis.get("default")
        lo = float(raw_lo) if raw_lo is not None else 0.0
        hi = float(raw_hi) if raw_hi is not None else 1000.0
        default = float(raw_default) if raw_default is not None else lo
        if "weight" in name:
            val = max(lo, min(hi, float(target_weight)))
        elif "optical" in name or "opsz" in name:
            val = max(lo, min(hi, float(px)))
        else:
            val = max(lo, min(hi, default))
        values.append(val)
    if len(values) != len(axes):
        return False
    font.set_variation_by_axes(values)
    return True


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
        if index != 0:
            try:
                font = ImageFont.truetype(path, px, index=0)
            except OSError:
                return None
        else:
            return None
    if path.casefold().endswith("seguivar.ttf"):
        with suppress(Exception):
            _apply_variation_axes(font, px, family_cf, weight)
    return font


def _is_cjk_or_symbol(ch: str) -> bool:
    # U+2100+ covers arrows (e.g. ↳), CJK symbols/punctuation, Han ideographs, and fullwidth forms.
    # Latin, digits, ASCII spaces, middle dot '·' (U+00B7), and ellipsis '…' (U+2026) stay in Latin runs.
    return ord(ch) >= 0x2100


def _split_script_runs(text: str) -> list[tuple[str, bool]]:
    """Group consecutive characters into ``(run_text, is_cjk_or_symbol)`` segments."""
    if not text:
        return []
    runs: list[tuple[str, bool]] = []
    start = 0
    cur_cjk = _is_cjk_or_symbol(text[0])
    for idx in range(1, len(text)):
        flag = _is_cjk_or_symbol(text[idx])
        if flag != cur_cjk:
            runs.append((text[start:idx], cur_cjk))
            start = idx
            cur_cjk = flag
    runs.append((text[start:], cur_cjk))
    return runs


def _resolve_run_font_spec(family_cf: str, weight: str, is_cjk: bool) -> tuple[str, int, str, str] | None:
    """Resolve ``(path, index, run_family_cf, run_weight)`` for a script run."""
    if is_cjk:
        cjk_weight = "bold" if weight in ("bold", "semibold") else "normal"
        cjk_family = "microsoft yahei" if family_cf == "microsoft yahei" else "microsoft yahei ui"
        resolved = _resolve_font_file(cjk_family, cjk_weight)
        if resolved is None:
            return None
        return resolved[0], resolved[1], cjk_family, cjk_weight

    if _is_mono_family(family_cf):
        resolved = _resolve_font_file(family_cf, weight)
        if resolved is None:
            return None
        return resolved[0], resolved[1], family_cf, weight

    if "segoe ui" in family_cf and "variable" in family_cf:
        resolved = _resolve_font_file(family_cf, weight)
        if resolved is not None:
            return resolved[0], resolved[1], family_cf, weight

    # Explicit Segoe UI bold keeps segoeuib.ttf (e.g., large KPI numbers);
    # heavy Chinese UI faces map Latin runs to crisp semibold (seguisb.ttf).
    if "segoe ui" in family_cf and "semibold" not in family_cf and weight == "bold":
        latin_weight = "bold"
    elif weight in ("bold", "semibold") or "semibold" in family_cf:
        latin_weight = "semibold"
    else:
        latin_weight = "normal"
    resolved = _resolve_font_file("segoe ui", latin_weight)
    if resolved is None:
        return None
    return resolved[0], resolved[1], "segoe ui", latin_weight


def _resolve_segmented_run_specs(
    text: str,
    family_cf: str,
    weight: str,
) -> list[tuple[str, tuple[str, int, str, str]]] | None:
    if not text:
        return []
    out: list[tuple[str, tuple[str, int, str, str]]] = []
    for run_text, is_cjk in _split_script_runs(text):
        spec = _resolve_run_font_spec(family_cf, weight, is_cjk)
        if spec is None:
            return None
        out.append((run_text, spec))
    return out


def _load_segmented_runs(
    run_specs: list[tuple[str, tuple[str, int, str, str]]],
    px: int,
) -> list[tuple[str, ImageFont.FreeTypeFont]] | None:
    loaded: list[tuple[str, ImageFont.FreeTypeFont]] = []
    for run_text, (path, index, run_family, run_weight) in run_specs:
        pil_font = _load_freetype_font(path, index, px, run_family, run_weight)
        if pil_font is None:
            return None
        loaded.append((run_text, pil_font))
    return loaded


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
            scaling = float(dpi_scale(canvas)) * (96.0 / 72.0)
        except (tk.TclError, ValueError, TypeError, AttributeError, OSError):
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


def _measure_runs_layout(
    runs: list[tuple[str, ImageFont.FreeTypeFont]],
) -> tuple[int, int, int, int, list[tuple[float, str, ImageFont.FreeTypeFont]]]:
    """Compute ``(w, h, x_off, baseline_y, run_positions)`` aligned on a common baseline."""
    if not runs:
        return 1, 1, 0, 0, []
    base_ascent = 0
    base_descent = 0
    for _run_text, pil_font in runs:
        asc, desc = pil_font.getmetrics()
        if asc > base_ascent:
            base_ascent = asc
        if desc > base_descent:
            base_descent = desc
    pen_x = 0.0
    min_x = 0.0
    max_x = 0.0
    min_y = float(base_ascent)
    max_y = float(base_ascent)
    positions: list[tuple[float, str, ImageFont.FreeTypeFont]] = []
    for run_text, pil_font in runs:
        bb = pil_font.getbbox(run_text, anchor="ls")
        if bb is not None:
            min_x = min(min_x, pen_x + bb[0])
            max_x = max(max_x, pen_x + bb[2])
            min_y = min(min_y, base_ascent + bb[1])
            max_y = max(max_y, base_ascent + bb[3])
        positions.append((pen_x, run_text, pil_font))
        pen_x += float(pil_font.getlength(run_text))
    x_off = max(0, ceil(-min_x))
    pad_top = max(0, ceil(-min_y))
    pad_bot = max(0, ceil(max_y - (base_ascent + base_descent)))
    pad_v = max(pad_top, pad_bot)
    h = max(1, base_ascent + base_descent + 2 * pad_v)
    baseline_y = base_ascent + pad_v
    w = max(1, ceil(max_x + x_off), ceil(pen_x + x_off))
    return w, h, x_off, baseline_y, positions


def _render_aa_text_runs(
    runs: list[tuple[str, ImageFont.FreeTypeFont]],
    rgb: tuple[int, int, int],
) -> Image.Image:
    if not runs:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    w, h, x_off, baseline_y, positions = _measure_runs_layout(runs)
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for pen_x, run_text, pil_font in positions:
        draw.text((round(pen_x + x_off), baseline_y), run_text, fill=255, font=pil_font, anchor="ls")
    img = Image.new("RGBA", (w, h), (*rgb, 255))
    img.putalpha(mask)
    return img


def _pad_aa_image(img: Image.Image, target_w: int, target_h: int, anchor: str) -> Image.Image:
    if img.size == (target_w, target_h):
        return img
    anc = (anchor or "nw").strip().casefold()
    if anc in ("e", "ne", "se"):
        dx = target_w - img.width
    elif anc in ("w", "nw", "sw"):
        dx = 0
    else:
        dx = (target_w - img.width) // 2
    if anc in ("s", "se", "sw"):
        dy = target_h - img.height
    elif anc in ("n", "ne", "nw"):
        dy = 0
    else:
        dy = (target_h - img.height) // 2
    canvas_img = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    canvas_img.paste(img, (dx, dy))
    return canvas_img


def _cached_aa_text_photo(
    canvas: tk.Canvas,
    text: str,
    font: Any,
    fill: str,
    *,
    cache: bool = True,
    reuse_photo: ImageTk.PhotoImage | None = None,
    reuse_anchor: str = "w",
    min_size: tuple[int, int] | None = None,
) -> ImageTk.PhotoImage | None:
    if sys.platform != "win32" or "\n" in text or "\r" in text:
        return None
    try:
        family_cf, px, weight = _extract_font_spec(canvas, font)
        run_specs = _resolve_segmented_run_specs(text, family_cf, weight)
        if run_specs is None:
            return None
        rgb = _parse_rgb(canvas, fill)
    except (tk.TclError, ValueError, TypeError):
        return None

    run_sig = tuple(spec for _rt, spec in run_specs)
    photo_cache = _toplevel_aa_cache(canvas) if cache else None
    key = (text, px, run_sig, rgb)
    if photo_cache is not None:
        cached = photo_cache.get(key)
        if cached is not None:
            photo_cache.move_to_end(key)
            return cached
    if is_live_resizing(canvas):
        return None

    loaded_runs = _load_segmented_runs(run_specs, px)
    if loaded_runs is None:
        return None
    try:
        img = _render_aa_text_runs(loaded_runs, rgb)
    except (OSError, ValueError, TypeError):
        return None
    if not cache and reuse_photo is not None:
        try:
            rw, rh = reuse_photo.width(), reuse_photo.height()
            if rw >= img.width and rh >= img.height:
                reuse_photo.paste(_pad_aa_image(img, rw, rh, reuse_anchor))
                return reuse_photo
        except (tk.TclError, AttributeError, RuntimeError):
            pass
    if not cache and min_size is not None:
        tw = max(img.width, min_size[0])
        th = max(img.height, min_size[1])
        img = _pad_aa_image(img, tw, th, reuse_anchor)
    try:
        photo = ImageTk.PhotoImage(img, master=canvas)
    except (tk.TclError, AttributeError, RuntimeError):
        return None
    if photo_cache is not None and not is_live_resizing(canvas):
        photo_cache[key] = photo
        while len(photo_cache) > _MAX_AA_PHOTOS:
            photo_cache.popitem(last=False)
    return photo


@lru_cache(maxsize=1024)
def _measure_freetype_width(
    text: str,
    px: int,
    run_sig: tuple[tuple[str, int, str, str], ...],
) -> float | None:
    runs_text = _split_script_runs(text)
    if len(runs_text) != len(run_sig):
        return None
    loaded: list[tuple[str, ImageFont.FreeTypeFont]] = []
    for (run_text, _is_cjk), (path, index, run_family, run_weight) in zip(runs_text, run_sig, strict=True):
        pil_font = _load_freetype_font(path, index, px, run_family, run_weight)
        if pil_font is None:
            return None
        loaded.append((run_text, pil_font))
    w, _h, _x_off, _by, _pos = _measure_runs_layout(loaded)
    return float(w)


def measure_canvas_text(canvas: Any, text: str, font: Any) -> float:
    """Measure pixel width matching ``draw_canvas_text`` (segmented FreeType AA on Windows)."""
    if not text:
        return 0.0
    if sys.platform == "win32" and isinstance(canvas, tk.Canvas) and "\n" not in text and "\r" not in text:
        try:
            family_cf, px, weight = _extract_font_spec(canvas, font)
            run_specs = _resolve_segmented_run_specs(text, family_cf, weight)
            if run_specs is not None:
                run_sig = tuple(spec for _rt, spec in run_specs)
                cached_w = _measure_freetype_width(text, px, run_sig)
                if cached_w is not None:
                    return cached_w
        except (tk.TclError, ValueError, TypeError, OSError):
            pass
    if hasattr(font, "measure"):
        try:
            return float(font.measure(text))
        except (tk.TclError, ValueError, TypeError):
            pass
    if isinstance(canvas, tk.Canvas):
        try:
            return float(tkfont.Font(root=canvas, font=font).measure(text))
        except (tk.TclError, ValueError, TypeError):
            pass
    return 0.0


def fit_canvas_text(canvas: Any, text: str, font: Any, max_width: float) -> str:
    """Truncate ``text`` with ``…`` so ``measure_canvas_text`` fits inside ``max_width``."""
    if not text or max_width <= 0:
        return ""
    if not (sys.platform == "win32" and isinstance(canvas, tk.Canvas)):
        return fit_text(text, font, max_width)
    if measure_canvas_text(canvas, text, font) <= max_width:
        return text
    ellipsis = "…"
    ell_w = measure_canvas_text(canvas, ellipsis, font)
    if ell_w > max_width:
        return ""
    if ell_w == max_width:
        return ellipsis
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        prefix = text[:mid].rstrip()
        candidate = (prefix + ellipsis) if prefix else ellipsis
        if measure_canvas_text(canvas, candidate, font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    prefix = text[:lo].rstrip()
    return (prefix + ellipsis) if prefix else ellipsis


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
    private_items = getattr(canvas, "_aa_private_items", None)
    if isinstance(private_items, set):
        private_items.clear()
    elif hasattr(canvas, "__dict__"):
        canvas._aa_private_items = set()


def _ensure_aa_private_items(canvas: Any) -> set[int]:
    private_items = getattr(canvas, "_aa_private_items", None)
    if not isinstance(private_items, set):
        private_items = set()
        canvas._aa_private_items = private_items
    return private_items


def _ensure_aa_text_photos(canvas: Any) -> dict[int, ImageTk.PhotoImage]:
    photos = getattr(canvas, "_aa_text_photos", None)
    if not isinstance(photos, dict):
        photos = {}
        canvas._aa_text_photos = photos
    if not getattr(canvas, "_aa_text_destroy_bound", False) and hasattr(canvas, "bind"):
        with suppress(tk.TclError):
            canvas.bind(
                "<Destroy>",
                lambda e, c=canvas: clear_aa_text_meta(c)
                if getattr(e, "widget", None) in (None, c)
                else None,
                add=True,
            )
            canvas._aa_text_destroy_bound = True
    return photos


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
    cache: bool = True,
    min_width: int = 0,
) -> int:
    """Draw FreeType 2D AA text on Windows Canvas, falling back to ``create_text``."""
    tags_tuple = tuple(tags) if isinstance(tags, (tuple, list)) else ((str(tags),) if tags else ())
    if sys.platform == "win32" and isinstance(canvas, tk.Canvas):
        if not cache and min_width > 0:
            photo = _cached_aa_text_photo(
                canvas, text, font, fill, cache=False, reuse_anchor=anchor, min_size=(min_width, 0),
            )
        else:
            photo = _cached_aa_text_photo(canvas, text, font, fill, cache=cache)
        if photo is not None:
            final_tags = tags_tuple if "aa_text" in tags_tuple else (*tags_tuple, "aa_text")
            item_id = canvas.create_image(x, y, image=photo, anchor=anchor, tags=final_tags)
            canvas_any: Any = canvas
            meta = getattr(canvas, "_aa_text_meta", None)
            if not isinstance(meta, dict):
                meta = {}
                canvas_any._aa_text_meta = meta
            meta[item_id] = (text, font, fill, anchor, x, y)
            _ensure_aa_text_photos(canvas_any)[item_id] = photo
            private_items = _ensure_aa_private_items(canvas_any)
            if cache:
                private_items.discard(item_id)
            else:
                private_items.add(item_id)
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
            photos = _ensure_aa_text_photos(canvas)
            private_items = _ensure_aa_private_items(canvas)
            text_changed = new_text != old_text
            existing = photos.get(item_id) if (text_changed and item_id in private_items) else None
            photo = _cached_aa_text_photo(
                canvas,
                new_text,
                font,
                new_fill,
                cache=(not text_changed),
                reuse_photo=existing,
                reuse_anchor=anchor,
            )
            if photo is not None:
                if photo is not existing:
                    canvas.itemconfigure(item_id, image=photo)
                    photos[item_id] = photo
                if text_changed:
                    private_items.add(item_id)
                else:
                    private_items.discard(item_id)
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
