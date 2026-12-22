"""3x supersampled Pillow vector icon engine for the Windows Tk UI."""
from __future__ import annotations

import tkinter as tk
from functools import lru_cache
from math import cos, radians, sin

from PIL import Image, ImageChops, ImageDraw, ImageTk

from .tk_surfaces import mix_color


def _composite_bg(image: Image.Image, background: str | None) -> Image.Image:
    if background is None:
        return image
    backing = Image.new("RGBA", image.size, background)
    backing.alpha_composite(image)
    return backing


def _round_line(
    draw: ImageDraw.ImageDraw,
    points: tuple[tuple[float, float], ...],
    fill: str,
    width: float,
) -> None:
    if len(points) < 2:
        return
    w = max(2, round(width))
    draw.line(list(points), fill=fill, width=w, joint="curve")
    r = w / 2.0
    for px, py in points:
        draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)


def _round_arc(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    start_deg: float,
    end_deg: float,
    fill: str,
    width: float,
) -> None:
    w = max(2, round(width))
    box = (cx - radius - w / 2.0, cy - radius - w / 2.0, cx + radius + w / 2.0, cy + radius + w / 2.0)
    draw.arc(box, start_deg, end_deg, fill=fill, width=w)
    r = w / 2.0
    for deg in (start_deg, end_deg):
        rad = radians(deg)
        px, py = cx + radius * cos(rad), cy + radius * sin(rad)
        draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)


def to_photo(img: Image.Image, master: tk.Misc | None = None) -> ImageTk.PhotoImage:
    """Convert a PIL image to an ImageTk.PhotoImage bound to master."""
    return ImageTk.PhotoImage(img, master=master)


@lru_cache(maxsize=256)
def refresh_icon_image(
    size: int,
    color: str,
    *,
    background: str | None = None,
    y_offset: float = 0.0,
) -> Image.Image:
    """Render a 3x supersampled clockwise refresh icon with crisp arrowhead."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    dy = round(y_offset * 2.0) / 2.0 * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = (dim - 1) / 2.0
    cy = (dim - 1) / 2.0 + dy
    stroke = max(3.0, dim * 0.125)
    radius = dim * 0.34
    tip_deg = -40.0
    start_deg = 25.0
    end_deg = 320.0
    _round_arc(draw, cx, cy, radius, start_deg, end_deg, color, stroke)
    tip_rad = radians(tip_deg)
    tx = cx + radius * cos(tip_rad)
    ty = cy + radius * sin(tip_rad)
    arm = dim * 0.165
    back = radians(tip_deg - 90.0)
    w1 = (tx + arm * cos(back - 0.60), ty + arm * sin(back - 0.60))
    w2 = (tx + arm * cos(back + 0.60), ty + arm * sin(back + 0.60))
    _round_line(draw, (w1, (tx, ty), w2), color, stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def spinner_frame_image(
    size: int,
    color: str,
    track_color: str,
    angle_deg: int,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled spinner frame quantized to 24-degree steps."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    q_angle = (round(angle_deg / 24) * 24) % 360
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    stroke = max(3.0, dim * 0.125)
    radius = dim * 0.34
    box = (cx - radius - stroke / 2.0, cy - radius - stroke / 2.0, cx + radius + stroke / 2.0, cy + radius + stroke / 2.0)
    draw.ellipse(box, outline=track_color, width=max(2, round(stroke * 0.85)))
    # Tapered gradient arc 210 deg
    steps = 10
    span = 210.0
    for idx in range(steps):
        t0 = idx / steps
        t1 = (idx + 1) / steps
        a0 = q_angle + t0 * span
        a1 = q_angle + t1 * span + 1.0
        seg_col = mix_color(track_color, color, 0.25 + 0.75 * ((t0 + t1) * 0.5))
        draw.arc(box, a0, a1, fill=seg_col, width=max(2, round(stroke)))
    # Round head cap at leading end
    head_rad = radians(q_angle + span)
    hx, hy = cx + radius * cos(head_rad), cy + radius * sin(head_rad)
    r = stroke / 2.0
    draw.ellipse((hx - r, hy - r, hx + r, hy + r), fill=color)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def theme_icon_image(mode: str, size: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 3x supersampled theme icon for 'light', 'dark', or 'system'."""
    s = max(10, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    stroke = max(3.0, dim * 0.105)

    if mode == "light":
        core_r = dim * 0.18
        draw.ellipse((cx - core_r, cy - core_r, cx + core_r, cy + core_r), outline=color, width=round(stroke))
        r_in = dim * 0.285
        r_out = dim * 0.385
        for i in range(8):
            rad = radians(i * 45.0)
            p1 = (cx + r_in * cos(rad), cy + r_in * sin(rad))
            p2 = (cx + r_out * cos(rad), cy + r_out * sin(rad))
            _round_line(draw, (p1, p2), color, stroke * 0.92)
    elif mode == "dark":
        mask = Image.new("L", (dim, dim), 0)
        md = ImageDraw.Draw(mask)
        r = dim * 0.34
        mcx = cx + dim * 0.04
        md.ellipse((mcx - r, cy - r, mcx + r, cy + r), fill=255)
        cut_r = dim * 0.29
        ocx = mcx + dim * 0.15
        ocy = cy - dim * 0.13
        md.ellipse((ocx - cut_r, ocy - cut_r, ocx + cut_r, ocy + cut_r), fill=0)
        crescent = Image.new("RGBA", (dim, dim), color)
        crescent.putalpha(mask)
        img.alpha_composite(crescent)
    else:
        # Crisp contrast circle for 'system'
        r = dim * 0.34
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=round(stroke))
        inner_r = r - stroke * 0.55
        draw.pieslice((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r), start=-90, end=90, fill=color)

    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def phase_icon_image(phase: str, size: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a supersampled phase indicator icon (waiting_approval, completed, waiting 4x hollow ring, idle)."""
    s = max(8, size)
    ss = 4 if phase == "waiting" else 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0

    if phase in ("waiting", "idle"):
        r = dim * (0.33 if phase == "waiting" else 0.31)
        stroke = max(float(ss), dim * (0.14 if phase == "waiting" else 0.13))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=round(stroke))
    elif phase in ("completed", "waiting_approval"):
        r = dim * 0.42
        # Solid circle with punched-out transparent glyph so it reads crisply on any surface
        mask = Image.new("L", (dim, dim), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
        glyph = Image.new("L", (dim, dim), 0)
        gd = ImageDraw.Draw(glyph)
        stroke = max(3.0, dim * 0.13)
        if phase == "completed":
            p1 = (cx - r * 0.42, cy + r * 0.04)
            p2 = (cx - r * 0.12, cy + r * 0.34)
            p3 = (cx + r * 0.44, cy - r * 0.30)
            w = max(2, round(stroke))
            gd.line([p1, p2, p3], fill=255, width=w, joint="curve")
            cr = w / 2.0
            for px, py in (p1, p2, p3):
                gd.ellipse((px - cr, py - cr, px + cr, py + cr), fill=255)
        else:
            # Exclamation mark
            w = max(2, round(stroke * 0.95))
            top_p = (cx, cy - r * 0.44)
            bot_p = (cx, cy + r * 0.08)
            gd.line([top_p, bot_p], fill=255, width=w)
            cr = w / 2.0
            for px, py in (top_p, bot_p):
                gd.ellipse((px - cr, py - cr, px + cr, py + cr), fill=255)
            dot_r = max(1.8, w * 0.56)
            dy = cy + r * 0.40
            gd.ellipse((cx - dot_r, dy - dot_r, cx + dot_r, dy + dot_r), fill=255)
        final_alpha = ImageChops.subtract(mask, glyph)
        fill_img = Image.new("RGBA", (dim, dim), color)
        fill_img.putalpha(final_alpha)
        img.alpha_composite(fill_img)
    else:
        r = dim * 0.34
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def subagent_branch_image(size: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 3x supersampled rounded branch-node icon replacing Unicode '↳'."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    stroke = max(2.5, dim * 0.13)
    x_left = dim * 0.25
    y_top = dim * 0.20
    y_mid = dim * 0.62
    x_right = dim * 0.76
    elbow = dim * 0.18
    # Vertical stem + curved elbow + horizontal branch (offset by w/2 so inward arc stroke aligns)
    w = max(2, round(stroke))
    _round_line(draw, ((x_left, y_top), (x_left, y_mid - elbow)), color, stroke)
    arc_box = (x_left - w / 2.0, y_mid - 2 * elbow - w / 2.0, x_left + 2 * elbow + w / 2.0, y_mid + w / 2.0)
    draw.arc(arc_box, 90, 180, fill=color, width=w)
    _round_line(draw, ((x_left + elbow, y_mid), (x_right, y_mid)), color, stroke)
    # Small arrowhead at x_right, y_mid
    ah = dim * 0.15
    _round_line(draw, ((x_right - ah, y_mid - ah), (x_right, y_mid), (x_right - ah, y_mid + ah)), color, stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def chevron_image(
    direction: str,
    size: int,
    color: str,
    *,
    background: str | None = None,
    angle_deg: float | None = None,
) -> Image.Image:
    """Render a 3x supersampled rounded chevron ('right', 'down', or quantized angle)."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    stroke = max(2.5, dim * 0.14)
    if angle_deg is not None:
        q = round(angle_deg / 22.5) * 22.5
        rad = radians(q)
        ca, sa = cos(rad), sin(rad)
        base = ((-dim * 0.10, -dim * 0.24), (dim * 0.14, 0.0), (-dim * 0.10, dim * 0.24))
        pts = tuple((cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in base)
    elif direction == "down":
        pts = ((cx - dim * 0.24, cy - dim * 0.10), (cx, cy + dim * 0.14), (cx + dim * 0.24, cy - dim * 0.10))
    else:
        pts = ((cx - dim * 0.10, cy - dim * 0.24), (cx + dim * 0.14, cy), (cx - dim * 0.10, cy + dim * 0.24))
    _round_line(draw, pts, color, stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=384)
def chrome_glyph_image(
    kind: str,
    size: int,
    color: str,
    *,
    hover_fill: str | None = None,
    background: str | None = None,
    y_offset: float = 0.0,
    width: int | None = None,
    height: int | None = None,
    corner_radius: int = 0,
) -> Image.Image:
    """Render a 4x+BOX Fluent rectangular window chrome button (minimize/maximize/restore/close)."""
    w = max(16, int(size if width is None else width))
    h = max(16, int(size if height is None else height))
    ss = 4
    dw, dh = w * ss, h * ss
    img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if hover_fill:
        if corner_radius > 0:
            draw.rounded_rectangle((0, 0, dw - 1, dh - 1), radius=corner_radius * ss, fill=hover_fill)
        else:
            draw.rectangle((0, 0, dw - 1, dh - 1), fill=hover_fill)
    scale_ref = max(1.0, min(w, h) / 32.0)
    glyph_span = max(8.0, min(w, h) * (10.0 / 32.0))
    sw = max(ss, round(scale_ref * ss))
    dy = round(y_offset * 2.0) / 2.0 * ss
    cx = dw / 2.0
    cy = dh / 2.0 + dy
    half = (glyph_span * ss) / 2.0
    x0, y0 = round(cx - half), round(cy - half)
    x1, y1 = round(cx + half), round(cy + half)
    if kind == "close":
        draw.line([(x0, y0), (x1, y1)], fill=color, width=sw)
        draw.line([(x1, y0), (x0, y1)], fill=color, width=sw)
    elif kind == "minimize":
        my = round(cy - sw / 2.0)
        draw.rectangle((x0, my, x1, my + sw - 1), fill=color)
    elif kind == "restore":
        off = max(ss * 2, round(glyph_span * 0.22 * ss))
        # Front square
        draw.rectangle((x0, y0 + off, x1 - off, y1), outline=color, width=sw)
        # Back top and right edges peeking behind the front square
        draw.rectangle((x0 + off, y0, x1, y0 + sw - 1), fill=color)
        draw.rectangle((x1 - sw + 1, y0, x1, y1 - off), fill=color)
    else:
        draw.rectangle((x0, y0, x1, y1), outline=color, width=sw)
    img = _composite_bg(img, background)
    return img.resize((w, h), Image.Resampling.BOX)


@lru_cache(maxsize=256)
def wave_bar_image(
    width: int,
    height: int,
    color: str,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 4x+BOX anti-aliased vertical rounded wave bar for the floating island."""
    w = max(2, int(width))
    h = max(3, int(height))
    ss = 4
    dw, dh = w * ss, h * ss
    img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, dw - 1, dh - 1), radius=dw // 2, fill=color)
    img = _composite_bg(img, background)
    return img.resize((w, h), Image.Resampling.BOX)


@lru_cache(maxsize=128)
def snap_indicator_image(
    width: int,
    height: int,
    color: str,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 4x+BOX anti-aliased horizontal pill for the top snap indicator."""
    w = max(6, int(width))
    h = max(2, int(height))
    ss = 4
    dw, dh = w * ss, h * ss
    img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, dw - 1, dh - 1), radius=dh // 2, fill=color)
    img = _composite_bg(img, background)
    return img.resize((w, h), Image.Resampling.BOX)


@lru_cache(maxsize=128)
def branch_rail_image(
    width: int,
    height: int,
    color: str,
    *,
    has_next: bool,
    rail_x: int,
    stroke: int = 2,
    elbow: int = 5,
    background: str | None = None,
) -> Image.Image:
    """Render a 4x+BOX anti-aliased L-shaped subagent branch connector."""
    w = max(8, int(width))
    h = max(12, int(height))
    ss = 4
    dw, dh = w * ss, h * ss
    rx = max(ss, min(dw - 2 * ss, int(rail_x) * ss))
    cy = dh / 2.0
    sw = max(ss, int(stroke) * ss)
    el = max(ss, min(int(elbow) * ss, int(cy) - ss, dw - rx - ss))
    half_sw = sw / 2.0
    img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Upper vertical stem down to curve start
    draw.rectangle((round(rx - half_sw), 0, round(rx + half_sw) - 1, round(cy - el)), fill=color)
    # Curved 90-degree bottom-left elbow
    arc_box = (
        round(rx - half_sw),
        round(cy - 2 * el - half_sw),
        round(rx + 2 * el + half_sw),
        round(cy + half_sw),
    )
    draw.arc(arc_box, 90, 180, fill=color, width=sw)
    # Horizontal branch arm to right edge
    draw.rectangle((round(rx + el), round(cy - half_sw), dw - 1, round(cy + half_sw) - 1), fill=color)
    if has_next:
        draw.rectangle((round(rx - half_sw), round(cy - el), round(rx + half_sw) - 1, dh - 1), fill=color)
    img = _composite_bg(img, background)
    return img.resize((w, h), Image.Resampling.BOX)


@lru_cache(maxsize=256)
def dot_image(diameter: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 4x supersampled anti-aliased status dot without LANCZOS ringing."""
    d = max(4, diameter)
    ss = 4
    dim = d * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((0, 0, dim - 1, dim - 1), fill=color)
    img = _composite_bg(img, background)
    return img.resize((d, d), Image.Resampling.BOX)


@lru_cache(maxsize=256)
def ring_halo_image(
    outer_diameter: int,
    inner_diameter: int,
    color: str,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 4x supersampled anti-aliased concentric halo ring."""
    d = max(4, outer_diameter)
    inner = max(0, min(d - 2, inner_diameter))
    ss = 4
    dim = d * ss
    mask = Image.new("L", (dim, dim), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((0, 0, dim - 1, dim - 1), fill=255)
    if inner > 0:
        inset = (dim - inner * ss) / 2.0
        md.ellipse((inset, inset, dim - 1 - inset, dim - 1 - inset), fill=0)
    img = Image.new("RGBA", (dim, dim), color)
    img.putalpha(mask)
    img = _composite_bg(img, background)
    return img.resize((d, d), Image.Resampling.BOX)


@lru_cache(maxsize=256)
def menu_icon_image(
    kind: str,
    size: int,
    color: str,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled minimal geometric vector icon for menus."""
    if kind in ("light", "dark", "system"):
        return theme_icon_image(kind, size, color, background=background)

    s = max(10, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    u = dim / 16.0
    stroke = max(2.6, 1.45 * u)
    w_int = max(2, round(stroke))

    if kind == "refresh":
        cx = cy = 8.0 * u
        radius = 4.9 * u
        tip_deg = -38.0
        _round_arc(draw, cx, cy, radius, 28.0, 322.0, color, stroke)
        tip_rad = radians(tip_deg)
        tx, ty = cx + radius * cos(tip_rad), cy + radius * sin(tip_rad)
        arm = 2.35 * u
        back = radians(tip_deg - 90.0)
        w1 = (tx + arm * cos(back - 0.62), ty + arm * sin(back - 0.62))
        w2 = (tx + arm * cos(back + 0.62), ty + arm * sin(back + 0.62))
        _round_line(draw, (w1, (tx, ty), w2), color, stroke)
    elif kind == "details":
        # Three telemetry bars over a baseline
        _round_line(draw, ((2.5 * u, 13.0 * u), (13.5 * u, 13.0 * u)), color, stroke * 0.9)
        _round_line(draw, ((4.5 * u, 10.5 * u), (4.5 * u, 8.2 * u)), color, stroke * 1.15)
        _round_line(draw, ((8.0 * u, 10.5 * u), (8.0 * u, 4.2 * u)), color, stroke * 1.15)
        _round_line(draw, ((11.5 * u, 10.5 * u), (11.5 * u, 6.4 * u)), color, stroke * 1.15)
    elif kind == "metered":
        # Activity pulse line
        pts = (
            (2.0 * u, 8.5 * u),
            (4.8 * u, 8.5 * u),
            (6.5 * u, 3.6 * u),
            (9.4 * u, 12.4 * u),
            (11.1 * u, 8.5 * u),
            (14.0 * u, 8.5 * u),
        )
        _round_line(draw, pts, color, stroke)
    elif kind == "history":
        cx = cy = 8.0 * u
        r = 5.6 * u
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=w_int)
        _round_line(draw, ((cx, 4.8 * u), (cx, cy), (10.8 * u, 9.6 * u)), color, stroke * 0.95)
    elif kind == "card":
        draw.rounded_rectangle(
            (2.2 * u, 3.4 * u, 13.8 * u, 12.6 * u),
            radius=round(2.2 * u),
            outline=color,
            width=w_int,
        )
        _round_line(draw, ((3.0 * u, 6.4 * u), (13.0 * u, 6.4 * u)), color, stroke * 0.85)
    elif kind == "island":
        draw.rounded_rectangle(
            (1.8 * u, 4.2 * u, 14.2 * u, 11.8 * u),
            radius=round(3.8 * u),
            outline=color,
            width=w_int,
        )
        dr = 1.3 * u
        draw.ellipse((5.2 * u - dr, 8.0 * u - dr, 5.2 * u + dr, 8.0 * u + dr), fill=color)
        _round_line(draw, ((8.0 * u, 8.0 * u), (11.4 * u, 8.0 * u)), color, stroke * 0.95)
    elif kind == "pin":
        _round_line(draw, ((5.2 * u, 3.0 * u), (10.8 * u, 3.0 * u)), color, stroke)
        _round_line(draw, ((6.2 * u, 3.4 * u), (5.2 * u, 8.4 * u), (10.8 * u, 8.4 * u), (9.8 * u, 3.4 * u)), color, stroke * 0.9)
        _round_line(draw, ((8.0 * u, 8.8 * u), (8.0 * u, 13.4 * u)), color, stroke)
    elif kind == "hide":
        # Eye outline with diagonal slash
        draw.arc((2.2 * u, 4.6 * u, 13.8 * u, 11.4 * u), 195, 345, fill=color, width=w_int)
        draw.arc((2.2 * u, 4.6 * u, 13.8 * u, 11.4 * u), 15, 165, fill=color, width=w_int)
        _round_line(draw, ((3.0 * u, 12.6 * u), (13.0 * u, 3.4 * u)), color, stroke)
    elif kind == "settings":
        # Dual horizontal sliders — razor-sharp at 14px
        _round_line(draw, ((2.4 * u, 5.2 * u), (13.6 * u, 5.2 * u)), color, stroke * 0.9)
        _round_line(draw, ((2.4 * u, 10.8 * u), (13.6 * u, 10.8 * u)), color, stroke * 0.9)
        kr = 1.75 * u
        draw.ellipse((6.2 * u - kr, 5.2 * u - kr, 6.2 * u + kr, 5.2 * u + kr), fill=color)
        draw.ellipse((10.2 * u - kr, 10.8 * u - kr, 10.2 * u + kr, 10.8 * u + kr), fill=color)
    elif kind == "tune":
        # Metered billing / coins card outline distinct from pulse & settings
        draw.rounded_rectangle(
            (2.2 * u, 3.6 * u, 13.8 * u, 12.4 * u),
            radius=round(2.0 * u),
            outline=color,
            width=w_int,
        )
        _round_line(draw, ((4.6 * u, 6.8 * u), (11.4 * u, 6.8 * u)), color, stroke * 0.9)
        _round_line(draw, ((4.6 * u, 9.6 * u), (8.6 * u, 9.6 * u)), color, stroke * 0.9)
    elif kind == "switch":
        _round_line(draw, ((3.0 * u, 5.6 * u), (13.0 * u, 5.6 * u)), color, stroke * 0.95)
        _round_line(draw, ((10.4 * u, 3.4 * u), (13.0 * u, 5.6 * u), (10.4 * u, 7.8 * u)), color, stroke * 0.95)
        _round_line(draw, ((13.0 * u, 10.4 * u), (3.0 * u, 10.4 * u)), color, stroke * 0.95)
        _round_line(draw, ((5.6 * u, 8.2 * u), (3.0 * u, 10.4 * u), (5.6 * u, 12.6 * u)), color, stroke * 0.95)
    elif kind == "snap":
        _round_line(draw, ((2.6 * u, 3.4 * u), (13.4 * u, 3.4 * u)), color, stroke)
        _round_line(draw, ((8.0 * u, 13.0 * u), (8.0 * u, 6.0 * u)), color, stroke)
        _round_line(draw, ((5.2 * u, 8.6 * u), (8.0 * u, 5.8 * u), (10.8 * u, 8.6 * u)), color, stroke)
    elif kind == "exit":
        # Power symbol
        _round_arc(draw, 8.0 * u, 8.6 * u, 4.7 * u, -48.0, 228.0, color, stroke)
        _round_line(draw, ((8.0 * u, 2.6 * u), (8.0 * u, 7.6 * u)), color, stroke)
    else:
        r = 2.4 * u
        draw.ellipse((8.0 * u - r, 8.0 * u - r, 8.0 * u + r, 8.0 * u + r), fill=color)

    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def toggle_switch_image(
    width: int,
    height: int,
    checked: bool,
    *,
    on_fill: str,
    off_fill: str,
    knob_fill: str,
    off_outline: str | None = None,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled pill toggle switch."""
    w = max(18, width)
    h = max(10, height)
    ss = 3
    dw, dh = w * ss, h * ss
    img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    track_fill = on_fill if checked else off_fill
    outline = None if checked else off_outline
    draw.rounded_rectangle(
        (0, 0, dw - 1, dh - 1),
        radius=dh // 2,
        fill=track_fill,
        outline=outline,
        width=ss if outline else 0,
    )
    pad = max(ss * 2, round(dh * 0.15))
    knob_d = max(ss * 4, dh - 2 * pad)
    kx = (dw - pad - knob_d) if checked else pad
    knob_outline = mix_color(off_fill, "#000000", 0.12) if (not checked and off_outline) else None
    draw.ellipse(
        (kx, pad, kx + knob_d - 1, pad + knob_d - 1),
        fill=knob_fill,
        outline=knob_outline,
        width=max(1, ss // 2) if knob_outline else 0,
    )
    img = _composite_bg(img, background)
    return img.resize((w, h), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def radio_indicator_image(
    size: int,
    selected: bool,
    *,
    accent: str,
    border: str,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled radio indicator dot/ring."""
    s = max(10, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    r = dim * 0.36
    stroke = max(2, round(dim * 0.11))
    if selected:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=accent, width=stroke)
        ir = dim * 0.19
        draw.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=accent)
    else:
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=border, width=stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def checkmark_image(
    size: int,
    color: str,
    *,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled rounded checkmark icon."""
    s = max(10, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    stroke = max(2.6, dim * 0.135)
    pts = (
        (cx - dim * 0.25, cy + dim * 0.02),
        (cx - dim * 0.06, cy + dim * 0.21),
        (cx + dim * 0.27, cy - dim * 0.18),
    )
    _round_line(draw, pts, color, stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)
