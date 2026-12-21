"""Pure Pillow 9-slice, rounded card, ring, progress-bar, and checkbox image renderers."""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from math import cos, radians, sin
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw, ImageFilter, ImageTk

if TYPE_CHECKING:
    import tkinter as tk


_FONT_FAMILIES_CACHE: tuple[str, ...] | None = None


def cached_font_families(widget: tk.Misc | None = None) -> tuple[str, ...]:
    """Return and cache ``tkfont.families()`` once per process."""
    global _FONT_FAMILIES_CACHE
    if _FONT_FAMILIES_CACHE is None:
        import tkinter.font as tkfont
        fams = tuple(tkfont.families(widget))
        if fams:
            _FONT_FAMILIES_CACHE = fams
        return fams
    return _FONT_FAMILIES_CACHE


def fit_text(text: str, font: Any, max_width: float) -> str:
    """Truncate ``text`` with an ellipsis so ``font.measure`` fits inside ``max_width``."""
    if not text or max_width <= 0:
        return ""
    if font.measure(text) <= max_width:
        return text
    ellipsis = "…"
    ell_w = font.measure(ellipsis)
    if ell_w > max_width:
        return ""
    if ell_w == max_width:
        return ellipsis
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid]) + ell_w <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ellipsis) if lo > 0 else ellipsis


def shared_font(widget: tk.Misc, family: str, size: int, weight: str = "normal") -> Any:
    """Return a cached ``tkfont.Font`` on the toplevel window to avoid per-chip font churn."""
    import tkinter.font as tkfont

    host = widget.winfo_toplevel()
    cache = getattr(host, "_shared_ui_fonts", None)
    if cache is None:
        cache = {}
        host._shared_ui_fonts = cache

        def _clear_shared_fonts(event: tk.Event, h: tk.Misc = host) -> None:
            if event.widget is h:
                cache.clear()
                if hasattr(h, "_shared_ui_fonts"):
                    delattr(h, "_shared_ui_fonts")

        host.bind("<Destroy>", _clear_shared_fonts, add=True)
    key = (family, size, weight)
    font = cache.get(key)
    if font is None:
        font = tkfont.Font(root=host, family=family, size=size, weight=weight)
        cache[key] = font
    return font


def mix_color(first: str, second: str, amount: float) -> str:
    a, b = tuple(bytes.fromhex(first[1:])), tuple(bytes.fromhex(second[1:]))
    return "#" + "".join(f"{round(x+(y-x)*amount):02x}" for x, y in zip(a, b))


@lru_cache(maxsize=96)
def _gradient_strip(length: int, start: str, end: str, horizontal: bool) -> Image.Image:
    strip = Image.new("RGBA", (length, 1) if horizontal else (1, length))
    strip.putdata([tuple(bytes.fromhex(mix_color(start, end, i/max(1, length-1))[1:])) + (255,)
                   for i in range(length)])
    return strip


def gradient_image(width: int, height: int, start: str, end: str, horizontal: bool = False) -> Image.Image:
    return _gradient_strip(width if horizontal else height,start,end,horizontal).resize((width,height))


@lru_cache(maxsize=128)
def _render_rounded_direct(width: int, height: int, radius: int, fill: str,
                           end_fill: str | None = None, outline: str | None = None,
                           shadow: bool = False) -> Image.Image:
    scale = 3
    size = (max(1, width) * scale, max(1, height) * scale)
    inset = 7 * scale if shadow else 0
    bottom = size[1] - 1 - (9 * scale if shadow else 0)
    box = (inset, inset, size[0] - 1 - inset, bottom)
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius * scale, fill=255)
    if end_fill is None or end_fill == fill:
        image = Image.new("RGBA", size, fill)
    else:
        image = gradient_image(*size, fill, end_fill).copy()
    image.putalpha(mask)
    if outline:
        ImageDraw.Draw(image).rounded_rectangle(box, radius=radius * scale,
                                               outline=outline, width=scale)
    if shadow:
        under = Image.new("RGBA", size)
        ImageDraw.Draw(under).rounded_rectangle((box[0], box[1] + round(1.5 * scale), box[2], box[3] + round(1.5 * scale)),
                                               radius=radius * scale, fill=(0, 0, 0, 12))
        under = under.filter(ImageFilter.GaussianBlur(3 * scale))
        under.alpha_composite(image)
        image = under
    return image.resize((max(1, width), max(1, height)), Image.Resampling.LANCZOS)


def _rounded_tile_spec(
    width: int, height: int, radius: int, shadow: bool
) -> tuple[int, int, int, int, int, int] | None:
    cap_x = radius + (17 if shadow else 2)
    cap_top = radius + (17 if shadow else 2)
    cap_bot = radius + (20 if shadow else 2)
    if width <= 2 * cap_x + 2 and height <= cap_top + cap_bot + 2:
        return None
    if shadow and (width < 2 * cap_x + 4 or height < cap_top + cap_bot + 4):
        return None
    tile_w = min(width, 2 * cap_x + 4)
    tile_h = min(height, cap_top + cap_bot + 4)
    lx = min(cap_x, tile_w // 2)
    rx = min(cap_x, tile_w - lx)
    ty = min(cap_top, tile_h // 2)
    by = min(cap_bot, tile_h - ty)
    return tile_w, tile_h, lx, rx, ty, by


def _assemble_9slice(
    tile: Image.Image, width: int, height: int, lx: int, rx: int, ty: int, by: int, fill: str
) -> Image.Image:
    tile_w, tile_h = tile.size
    out = Image.new(tile.mode, (width, height), fill)
    out.paste(tile.crop((0, 0, lx, ty)), (0, 0))
    out.paste(tile.crop((tile_w - rx, 0, tile_w, ty)), (width - rx, 0))
    out.paste(tile.crop((0, tile_h - by, lx, tile_h)), (0, height - by))
    out.paste(tile.crop((tile_w - rx, tile_h - by, tile_w, tile_h)), (width - rx, height - by))
    inner_w = width - lx - rx
    inner_h = height - ty - by
    if inner_w > 0:
        out.paste(tile.crop((lx, 0, lx + 1, ty)).resize((inner_w, ty), Image.Resampling.NEAREST), (lx, 0))
        out.paste(
            tile.crop((lx, tile_h - by, lx + 1, tile_h)).resize((inner_w, by), Image.Resampling.NEAREST),
            (lx, height - by),
        )
    if inner_h > 0:
        out.paste(tile.crop((0, ty, lx, ty + 1)).resize((lx, inner_h), Image.Resampling.NEAREST), (0, ty))
        out.paste(
            tile.crop((tile_w - rx, ty, tile_w, ty + 1)).resize((rx, inner_h), Image.Resampling.NEAREST),
            (width - rx, ty),
        )
    return out


@lru_cache(maxsize=64)
def _rounded_tile_rgb(
    tile_w: int, tile_h: int, radius: int, fill: str, outline: str | None, shadow: bool, background: str
) -> Image.Image:
    tile = _render_rounded_direct(tile_w, tile_h, radius, fill, None, outline, shadow)
    backing = Image.new("RGBA", tile.size, background)
    backing.alpha_composite(tile)
    return backing.convert("RGB")


def _assemble_h3slice(
    tile: Image.Image, width: int, lx: int, rx: int
) -> Image.Image:
    tile_w, height = tile.size
    out = Image.new(tile.mode, (width, height))
    out.paste(tile.crop((0, 0, lx, height)), (0, 0))
    out.paste(tile.crop((tile_w - rx, 0, tile_w, height)), (width - rx, 0))
    inner_w = width - lx - rx
    if inner_w > 0:
        out.paste(tile.crop((lx, 0, lx + 1, height)).resize((inner_w, height), Image.Resampling.NEAREST), (lx, 0))
    return out


def _vgradient_3slice_spec(width: int, radius: int) -> tuple[int, int, int] | None:
    cap_x = max(1, radius + 3)
    tile_w = 2 * cap_x + 4
    if width <= tile_w:
        return None
    return tile_w, cap_x, cap_x


@lru_cache(maxsize=64)
def _rounded_vgrad_tile_rgb(
    tile_w: int, height: int, radius: int, fill: str, end_fill: str, outline: str | None, background: str
) -> Image.Image:
    tile = _render_rounded_direct(tile_w, height, radius, fill, end_fill, outline, False)
    backing = Image.new("RGBA", tile.size, background)
    backing.alpha_composite(tile)
    return backing.convert("RGB")


@lru_cache(maxsize=128)
def rounded_image(width: int, height: int, radius: int, fill: str,
                  end_fill: str | None = None, outline: str | None = None,
                  shadow: bool = False) -> Image.Image:
    w, h = max(1, width), max(1, height)
    eff_shadow = bool(shadow and w > 15 and h > 17)
    if end_fill is None or end_fill == fill:
        spec = _rounded_tile_spec(w, h, radius, eff_shadow)
        if spec is not None:
            tile_w, tile_h, lx, rx, ty, by = spec
            tile = _render_rounded_direct(tile_w, tile_h, radius, fill, None, outline, eff_shadow)
            return _assemble_9slice(tile, w, h, lx, rx, ty, by, fill)
    elif not eff_shadow:
        hspec = _vgradient_3slice_spec(w, radius)
        if hspec is not None:
            tile_w, lx, rx = hspec
            tile = _render_rounded_direct(tile_w, h, radius, fill, end_fill, outline, False)
            return _assemble_h3slice(tile, w, lx, rx)
    return _render_rounded_direct(w, h, radius, fill, end_fill, outline, eff_shadow)


def rounded_photo(width: int, height: int, *, radius: int, fill: str,
                  outline: str | None = None, background: str | None = None,
                  end_fill: str | None = None, shadow: bool = False,
                  master: tk.Misc | None = None, cache: bool = True) -> ImageTk.PhotoImage:
    w, h = max(1, width), max(1, height)
    eff_shadow = bool(shadow and w > 15 and h > 17)
    if background is not None and (end_fill is None or end_fill == fill):
        spec = _rounded_tile_spec(w, h, radius, eff_shadow)
        if spec is not None:
            tile_w, tile_h, lx, rx, ty, by = spec
            if cache:
                tile = _rounded_tile_rgb(tile_w, tile_h, radius, fill, outline, eff_shadow, background)
            else:
                raw_tile = _render_rounded_direct(tile_w, tile_h, radius, fill, None, outline, eff_shadow)
                backing = Image.new("RGBA", raw_tile.size, background)
                backing.alpha_composite(raw_tile)
                tile = backing.convert("RGB")
            return ImageTk.PhotoImage(_assemble_9slice(tile, w, h, lx, rx, ty, by, fill), master=master)
    if background is not None and not eff_shadow and end_fill is not None and end_fill != fill:
        hspec = _vgradient_3slice_spec(w, radius)
        if hspec is not None:
            tile_w, lx, rx = hspec
            if cache:
                tile = _rounded_vgrad_tile_rgb(tile_w, h, radius, fill, end_fill, outline, background)
            else:
                raw_tile = _render_rounded_direct(tile_w, h, radius, fill, end_fill, outline, False)
                backing = Image.new("RGBA", raw_tile.size, background)
                backing.alpha_composite(raw_tile)
                tile = backing.convert("RGB")
            return ImageTk.PhotoImage(_assemble_h3slice(tile, w, lx, rx), master=master)
    if cache:
        image = rounded_image(w, h, radius, fill, end_fill, outline, eff_shadow)
    else:
        image = _render_rounded_direct(w, h, radius, fill, end_fill, outline, eff_shadow)
    if background is not None:
        backing = Image.new("RGBA", image.size, background)
        backing.alpha_composite(image)
        image = backing
    return ImageTk.PhotoImage(image, master=master)


def pill_photo(width: int, height: int, *, fill: str,
               outline: str | None = None, background: str | None = None,
               radius: int | None = None, shadow: bool = False,
               master: tk.Misc | None = None, cache: bool = True) -> ImageTk.PhotoImage:
    """Render a 3x supersampled anti-aliased capsule/pill PhotoImage."""
    r = max(1, height // 2) if radius is None else max(1, radius)
    return rounded_photo(
        max(1, width), max(1, height), radius=r, fill=fill,
        outline=outline, background=background, shadow=shadow, master=master, cache=cache,
    )


@lru_cache(maxsize=256)
def quota_ring_image(diameter: int, stroke: int, remaining: float, track: str,
                     color: str, *, end_color: str | None = None,
                     threshold: float | None = None, show_ticks: bool = True,
                     show_tip: bool = True, depleted_track: str | None = None,
                     tick_color: str | None = None,
                     threshold_color: str | None = None) -> Image.Image:
    scale = 3
    size = diameter * scale
    inset = scale
    box = (inset, inset, size - inset - 1, size - inset - 1)
    cx = (size - 1) / 2.0
    outer_r = (size - 2 * inset - 1) / 2.0
    stroke_px = stroke * scale
    mid_r = outer_r - stroke_px / 2.0
    cap_r = stroke_px / 2.0
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    clamped = min(100.0, max(0.0, remaining))
    active_track = depleted_track if (clamped <= 0.0 and depleted_track) else track
    draw.ellipse(box, outline=active_track, width=stroke_px)

    if show_ticks and diameter >= 40:
        tick_rgb = tick_color or mix_color(active_track, "#808590", 0.35)
        dot_r = max(1.0, stroke_px * 0.14)
        for frac in (0.0, 0.25, 0.50, 0.75):
            rad = radians(-90.0 + frac * 360.0)
            tx = cx + mid_r * cos(rad)
            ty = cx + mid_r * sin(rad)
            draw.ellipse((tx - dot_r, ty - dot_r, tx + dot_r, ty + dot_r), fill=tick_rgb)

    if clamped >= 100.0 and (end_color is None or end_color == color):
        draw.ellipse(box, outline=color, width=stroke_px)
    elif clamped > 0.0:
        total_deg = clamped * 3.6
        if end_color is None or end_color == color:
            draw.arc(box, -90.0, -90.0 + total_deg, fill=color, width=stroke_px)
        else:
            steps = max(12, min(48, round(clamped * 0.48)))
            for idx in range(steps):
                t0 = idx / steps
                t1 = (idx + 1) / steps
                a0 = -90.0 + t0 * total_deg
                a1 = -90.0 + min(total_deg, t1 * total_deg + 1.0)
                seg_color = mix_color(color, end_color, (t0 + t1) * 0.5)
                draw.arc(box, a0, a1, fill=seg_color, width=stroke_px)
        if clamped < 100.0:
            s_rad = radians(-90.0)
            sx, sy = cx + mid_r * cos(s_rad), cx + mid_r * sin(s_rad)
            draw.ellipse((sx - cap_r, sy - cap_r, sx + cap_r, sy + cap_r), fill=color)
            e_rad = radians(-90.0 + total_deg)
            ex, ey = cx + mid_r * cos(e_rad), cx + mid_r * sin(e_rad)
            draw.ellipse((ex - cap_r, ey - cap_r, ex + cap_r, ey + cap_r), fill=end_color or color)
        if show_tip and diameter >= 40 and clamped < 100.0:
            tip_rad = radians(-90.0 + total_deg)
            tx = cx + mid_r * cos(tip_rad)
            ty = cx + mid_r * sin(tip_rad)
            bead_r = max(1.5, stroke_px * 0.24)
            tip_fill = mix_color(end_color or color, "#FFFFFF", 0.55)
            draw.ellipse((tx - bead_r, ty - bead_r, tx + bead_r, ty + bead_r), fill=tip_fill)

    if threshold is not None and 0.0 < threshold < 100.0 and diameter >= 40:
        rad = radians(-90.0 + threshold * 3.6)
        inner_r = mid_r - stroke_px * 0.52
        outer_t_r = mid_r + stroke_px * 0.52
        t_color = threshold_color or "#F59E0B"
        p1 = (cx + inner_r * cos(rad), cx + inner_r * sin(rad))
        p2 = (cx + outer_t_r * cos(rad), cx + outer_t_r * sin(rad))
        tw = max(2, round(1.3 * scale))
        draw.line([p1, p2], fill=t_color, width=tw)
        tr = tw / 2.0
        for px, py in (p1, p2):
            draw.ellipse((px - tr, py - tr, px + tr, py + tr), fill=t_color)
    return image.resize((diameter, diameter), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def _cached_progress_bar_image(
    width: int,
    height: int,
    clamped: float,
    trough: str,
    start: str,
    end: str,
    threshold: float | None,
    show_ticks: bool,
    show_tip: bool,
    depleted_trough: str | None,
    tick_color: str | None,
    threshold_color: str | None,
) -> Image.Image:
    scale = 3
    active_trough = depleted_trough if (clamped <= 0.0 and depleted_trough) else trough
    image = Image.new("RGBA", (width * scale, height * scale))
    ImageDraw.Draw(image).rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1),
        radius=(height * scale) // 2,
        fill=active_trough,
    )
    draw = ImageDraw.Draw(image)
    if show_ticks and width >= 48 and height >= 4:
        tick_rgb = tick_color or mix_color(active_trough, "#808590", 0.35)
        pad = max(scale, round(height * scale * 0.18))
        for frac in (0.25, 0.50, 0.75):
            tx = round(width * scale * frac)
            draw.line((tx, pad, tx, height * scale - 1 - pad), fill=tick_rgb, width=scale)

    filled = round(width * scale * clamped / 100)
    if filled > 0:
        mask = Image.new("L", image.size)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, max(height * scale, filled) - 1, height * scale - 1),
            radius=height * scale // 2,
            fill=255,
        )
        # Crop after rounding so a tiny positive quota never overstates its width.
        ImageDraw.Draw(mask).rectangle((filled, 0, width * scale, height * scale), fill=0)
        overlay = Image.new("RGBA", image.size)
        overlay.paste(gradient_image(filled, image.height, start, end, True), (0, 0))
        if show_tip and clamped < 100.0 and filled >= 6 * scale and height >= 4:
            tip_w = 2 * scale
            tip_x = max(scale, filled - tip_w - scale)
            tip_pad = scale
            tip_fill = mix_color(end, "#FFFFFF", 0.68)
            ImageDraw.Draw(overlay).rounded_rectangle(
                (tip_x, tip_pad, tip_x + tip_w - 1, height * scale - 1 - tip_pad),
                radius=scale,
                fill=tip_fill,
            )
        image.paste(overlay, (0, 0), mask)

    if threshold is not None and 0.0 < threshold < 100.0 and width >= 24:
        tx = max(scale, min(width * scale - scale - 1, round(width * scale * threshold / 100.0)))
        t_color = threshold_color or "#F59E0B"
        draw.line((tx, 0, tx, height * scale - 1), fill=t_color, width=max(2, round(1.5 * scale)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def progress_bar_image(width: int, height: int, value: float, trough: str,
                       start: str, end: str, *, threshold: float | None = None,
                       show_ticks: bool = True, show_tip: bool = True,
                       depleted_trough: str | None = None, tick_color: str | None = None,
                       threshold_color: str | None = None) -> Image.Image:
    """Render a rounded horizontal progress bar image with 3x supersampling."""
    clamped = round(min(100.0, max(0.0, float(value))) * 2.0) / 2.0
    width, height = max(1, width), max(1, height)
    return _cached_progress_bar_image(
        width,
        height,
        clamped,
        trough,
        start,
        end,
        threshold,
        show_ticks,
        show_tip,
        depleted_trough,
        tick_color,
        threshold_color,
    )


def _render_checkbox_indicator(
    box_px: int,
    pad_px: int,
    gap_px: int,
    radius_px: int,
    stroke_px: int,
    check_px: int,
    focus_px: int,
    *,
    fill: str,
    outline: str | None,
    check_color: str | None,
    focus_color: str | None,
    background: str,
) -> Image.Image:
    total_w = box_px + 2 * pad_px + gap_px
    total_h = box_px + 2 * pad_px
    ss = 3
    img = Image.new("RGBA", (total_w * ss, total_h * ss), background)
    draw = ImageDraw.Draw(img)
    if focus_color:
        outer_r = (radius_px + pad_px) * ss
        draw.rounded_rectangle(
            (0, 0, (box_px + 2 * pad_px) * ss - 1, total_h * ss - 1),
            radius=outer_r,
            outline=focus_color,
            width=max(1, focus_px * ss),
        )
    x0 = pad_px * ss
    y0 = pad_px * ss
    bw = box_px * ss
    bh = box_px * ss
    draw.rounded_rectangle(
        (x0, y0, x0 + bw - 1, y0 + bh - 1),
        radius=radius_px * ss,
        fill=fill,
        outline=outline,
        width=max(1, stroke_px * ss) if outline else 0,
    )
    if check_color:
        p1 = (x0 + bw * 0.25, y0 + bh * 0.52)
        p2 = (x0 + bw * 0.43, y0 + bh * 0.70)
        p3 = (x0 + bw * 0.76, y0 + bh * 0.33)
        w = max(2, check_px * ss)
        draw.line([p1, p2, p3], fill=check_color, width=w, joint="curve")
        r = w / 2.0
        for px, py in (p1, p2, p3):
            draw.ellipse((px - r, py - r, px + r, py + r), fill=check_color)
    return img.resize((total_w, total_h), Image.Resampling.LANCZOS).convert("RGB")


def checkbox_indicator_image(
    scale: float,
    *,
    checked: bool,
    hovered: bool = False,
    pressed: bool = False,
    focused: bool = False,
    disabled: bool = False,
    colors: Mapping[str, str],
    background: str,
) -> Image.Image:
    """Render a 3x supersampled rounded checkbox indicator for Windows Tk."""
    box_px = max(12, round(16 * scale))
    pad_px = max(2, round(2 * scale))
    gap_px = max(5, round(7 * scale))
    radius_px = max(3, round(4.5 * scale))
    stroke_px = max(1, round(1.5 * scale))
    check_px = max(2, round(2.1 * scale))
    focus_px = max(1, round(1.5 * scale))

    outline: str | None = None
    check_color: str | None = None
    if disabled and checked:
        fill = colors["button_disabled"]
        check_color = mix_color(colors["button_text"], colors["button_disabled"], 0.35)
    elif disabled:
        fill = colors["trough"]
        outline = colors["border"]
    elif checked:
        if pressed:
            fill = colors["button_pressed"]
        elif hovered:
            fill = colors["accent_active"]
        else:
            fill = colors["accent"]
        check_color = colors["button_text"]
    else:
        field_outline = colors.get("field_outline", colors["muted"])
        if pressed:
            fill = colors["pressed"]
            outline = colors["accent"]
        elif hovered:
            fill = colors["hover"]
            outline = mix_color(colors["accent"], field_outline, 0.35)
        else:
            fill = colors.get("field", colors["card"])
            outline = field_outline

    focus_color = colors["focus"] if (focused and not disabled) else None
    return _render_checkbox_indicator(
        box_px,
        pad_px,
        gap_px,
        radius_px,
        stroke_px,
        check_px,
        focus_px,
        fill=fill,
        outline=outline,
        check_color=check_color,
        focus_color=focus_color,
        background=background,
    )
