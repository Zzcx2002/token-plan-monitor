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
def refresh_icon_image(size: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 3x supersampled clockwise refresh icon with crisp arrowhead."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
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
        md.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
        cut_r = dim * 0.29
        ocx = cx + dim * 0.15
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
    """Render a 3x supersampled phase indicator icon (waiting_approval, completed, idle)."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0

    if phase == "idle":
        r = dim * 0.31
        stroke = max(3.0, dim * 0.13)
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


@lru_cache(maxsize=128)
def chevron_image(direction: str, size: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 3x supersampled rounded chevron ('right' or 'down')."""
    s = max(8, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = (dim - 1) / 2.0
    stroke = max(2.5, dim * 0.14)
    if direction == "down":
        pts = ((cx - dim * 0.24, cy - dim * 0.10), (cx, cy + dim * 0.14), (cx + dim * 0.24, cy - dim * 0.10))
    else:
        pts = ((cx - dim * 0.10, cy - dim * 0.24), (cx + dim * 0.14, cy), (cx - dim * 0.10, cy + dim * 0.24))
    _round_line(draw, pts, color, stroke)
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def chrome_glyph_image(
    kind: str,
    size: int,
    color: str,
    *,
    hover_fill: str | None = None,
    background: str | None = None,
) -> Image.Image:
    """Render a 3x supersampled window chrome button (minimize/maximize/restore/close)."""
    s = max(16, size)
    ss = 3
    dim = s * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if hover_fill:
        pad = 2 * ss
        draw.ellipse((pad, pad, dim - 1 - pad, dim - 1 - pad), fill=hover_fill)
    stroke = max(2.8, dim * 0.055)
    u = dim / 28.0
    if kind == "close":
        _round_line(draw, ((10.2 * u, 10.2 * u), (17.8 * u, 17.8 * u)), color, stroke)
        _round_line(draw, ((17.8 * u, 10.2 * u), (10.2 * u, 17.8 * u)), color, stroke)
    elif kind == "minimize":
        _round_line(draw, ((9.2 * u, 14.0 * u), (18.8 * u, 14.0 * u)), color, stroke)
    elif kind == "restore":
        _round_line(draw, ((11.8 * u, 9.2 * u), (18.6 * u, 9.2 * u), (18.6 * u, 16.0 * u)), color, stroke)
        draw.rounded_rectangle(
            (9.2 * u, 11.4 * u, 16.4 * u, 18.6 * u),
            radius=round(1.6 * u),
            outline=color,
            width=max(2, round(stroke)),
        )
    else:
        draw.rounded_rectangle(
            (9.4 * u, 9.4 * u, 18.6 * u, 18.6 * u),
            radius=round(1.8 * u),
            outline=color,
            width=max(2, round(stroke)),
        )
    img = _composite_bg(img, background)
    return img.resize((s, s), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def dot_image(diameter: int, color: str, *, background: str | None = None) -> Image.Image:
    """Render a 3x supersampled anti-aliased status dot."""
    d = max(4, diameter)
    ss = 3
    dim = d * ss
    img = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((1, 1, dim - 2, dim - 2), fill=color)
    img = _composite_bg(img, background)
    return img.resize((d, d), Image.Resampling.LANCZOS)
