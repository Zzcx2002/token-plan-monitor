from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from math import cos, radians, sin
import tkinter as tk
try:
    import winreg
except ModuleNotFoundError:
    winreg = None
from dataclasses import dataclass
from functools import lru_cache
from tkinter import ttk
from typing import Any, Callable, Mapping

from PIL import Image, ImageDraw, ImageFilter, ImageTk
from .appearance import LIGHT, RING_ACTION_HEIGHT, Theme


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("monitor", wt.RECT),
        ("work", wt.RECT),
        ("flags", wt.DWORD),
    ]


_WORK_AREA_USER: Any = None


def dpi_scale(widget: tk.Misc) -> float:
    return max(0.75, float(widget.tk.call("tk", "scaling")) / (96 / 72))


def work_area_for_hwnd(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return monitor work area for a native HWND without calling into Tcl."""
    global _WORK_AREA_USER
    if not hwnd:
        return None
    try:
        user = ctypes.windll.user32
        if user is not _WORK_AREA_USER:
            user.MonitorFromWindow.argtypes = [ctypes.c_void_p, wt.DWORD]
            user.MonitorFromWindow.restype = ctypes.c_void_p
            user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            _WORK_AREA_USER = user
        monitor = user.MonitorFromWindow(hwnd, 2)
        info = _MONITORINFO()
        info.size = ctypes.sizeof(info)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.work
            return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        return None
    return None


def window_work_area(window: tk.Misc) -> tuple[int, int, int, int]:
    try:
        area = work_area_for_hwnd(native_handle(window))
        if area is not None:
            return area
    except (AttributeError, OSError, tk.TclError):
        pass
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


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


@lru_cache(maxsize=16)
def rounded_image(width: int, height: int, radius: int, fill: str,
                  end_fill: str | None = None, outline: str | None = None,
                  shadow: bool = False) -> Image.Image:
    scale = 3
    size = (max(1, width)*scale, max(1, height)*scale)
    inset = 7*scale if shadow else 0
    bottom = size[1]-1-(9*scale if shadow else 0)
    box = (inset, inset, size[0]-1-inset, bottom)
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius*scale, fill=255)
    image = gradient_image(*size, fill, end_fill or fill).copy()
    image.putalpha(mask)
    if outline:
        ImageDraw.Draw(image).rounded_rectangle(box, radius=radius*scale,
                                               outline=outline, width=scale)
    if shadow:
        under = Image.new("RGBA", size)
        ImageDraw.Draw(under).rounded_rectangle((box[0],box[1]+2*scale,box[2],box[3]+2*scale),
                                               radius=radius*scale, fill=(0,0,0,16))
        under = under.filter(ImageFilter.GaussianBlur(3*scale))
        under.alpha_composite(image)
        image = under
    return image.resize((max(1,width), max(1,height)), Image.Resampling.LANCZOS)


def rounded_photo(width: int, height: int, *, radius: int, fill: str,
                  outline: str | None = None, background: str | None = None,
                  end_fill: str | None = None, shadow: bool = False) -> ImageTk.PhotoImage:
    image = rounded_image(width,height,radius,fill,end_fill,outline,shadow)
    if background is not None:
        backing = Image.new("RGBA", image.size, background)
        backing.alpha_composite(image)
        image = backing
    return ImageTk.PhotoImage(image)


@lru_cache(maxsize=96)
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
    radius = (size - 2 * inset - 1) / 2.0
    stroke_px = stroke * scale
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    clamped = min(100.0, max(0.0, remaining))
    active_track = depleted_track if (clamped <= 0.0 and depleted_track) else track
    draw.ellipse(box, outline=active_track, width=stroke_px)

    if show_ticks and diameter >= 40:
        tick_rgb = tick_color or mix_color(active_track, "#808590", 0.35)
        inner_r = radius - stroke_px / 2.0
        outer_r = radius + stroke_px / 2.0
        for frac in (0.0, 0.25, 0.50, 0.75):
            rad = radians(-90.0 + frac * 360.0)
            draw.line(
                (cx + inner_r * cos(rad), cx + inner_r * sin(rad),
                 cx + outer_r * cos(rad), cx + outer_r * sin(rad)),
                fill=tick_rgb,
                width=max(1, scale),
            )

    if clamped >= 100.0 and (end_color is None or end_color == color):
        draw.ellipse(box, outline=color, width=stroke_px)
    elif clamped > 0.0:
        if end_color is None or end_color == color:
            draw.arc(box, -90.0, -90.0 + clamped * 3.6, fill=color, width=stroke_px)
        else:
            steps = max(8, min(36, round(clamped * 0.36)))
            total_deg = clamped * 3.6
            for idx in range(steps):
                t0 = idx / steps
                t1 = (idx + 1) / steps
                a0 = -90.0 + t0 * total_deg
                a1 = -90.0 + min(total_deg, t1 * total_deg + 1.0)
                seg_color = mix_color(color, end_color, (t0 + t1) * 0.5)
                draw.arc(box, a0, a1, fill=seg_color, width=stroke_px)
        if show_tip and diameter >= 40 and clamped < 100.0:
            tip_rad = radians(-90.0 + clamped * 3.6)
            tx = cx + radius * cos(tip_rad)
            ty = cx + radius * sin(tip_rad)
            bead_r = max(2.0, stroke_px * 0.42)
            tip_fill = mix_color(end_color or color, "#FFFFFF", 0.68)
            draw.ellipse((tx - bead_r, ty - bead_r, tx + bead_r, ty + bead_r), fill=tip_fill)

    if threshold is not None and 0.0 < threshold < 100.0 and diameter >= 40:
        rad = radians(-90.0 + threshold * 3.6)
        inner_r = radius - stroke_px * 0.65
        outer_r = radius + stroke_px * 0.65
        t_color = threshold_color or "#F59E0B"
        draw.line(
            (cx + inner_r * cos(rad), cx + inner_r * sin(rad),
             cx + outer_r * cos(rad), cx + outer_r * sin(rad)),
            fill=t_color,
            width=max(2, round(1.5 * scale)),
        )
    return image.resize((diameter, diameter), Image.Resampling.LANCZOS)


class QuotaRing(tk.Label):
    def __init__(self, master: tk.Misc, diameter: int, stroke: int, background: str):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0,
                         padx=0, pady=0)
        self.diameter, self.stroke = diameter, stroke
        self._ring_image = None
        self._photo = None

    def set(self, remaining: float, track: str, color: str, *,
            end_color: str | None = None, threshold: float | None = None,
            show_ticks: bool = True, show_tip: bool = True,
            depleted_track: str | None = None, tick_color: str | None = None,
            threshold_color: str | None = None) -> None:
        image = quota_ring_image(
            self.diameter, self.stroke, remaining, track, color,
            end_color=end_color, threshold=threshold, show_ticks=show_ticks,
            show_tip=show_tip, depleted_track=depleted_track,
            tick_color=tick_color, threshold_color=threshold_color,
        )
        if image is not self._ring_image:
            self._ring_image = image
            self._photo = ImageTk.PhotoImage(image, master=self)
            self.configure(image=self._photo)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors["card"])


def progress_bar_image(width: int, height: int, value: float, trough: str,
                       start: str, end: str, *, threshold: float | None = None,
                       show_ticks: bool = True, show_tip: bool = True,
                       depleted_trough: str | None = None, tick_color: str | None = None,
                       threshold_color: str | None = None) -> Image.Image:
    """Render a rounded horizontal progress bar image with 3x supersampling."""
    clamped = min(100.0, max(0.0, value))
    width, height = max(1, width), max(1, height)
    scale = 3
    active_trough = depleted_trough if (clamped <= 0.0 and depleted_trough) else trough
    image = rounded_image(width, height, height // 2, active_trough).resize((width * scale, height * scale))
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


class RoundedPanel(tk.Frame):
    def __init__(self, master: tk.Misc, *, radius: int = 14, fill: str,
                 outline: str, background: str, padding: int | tuple[int,int] = (16,14)):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0)
        self.radius, self.fill, self.outline = round(radius*dpi_scale(master)), fill, None
        self._image = None
        self._image_size = (0,0)
        self._redraw_after: str | None = None
        self._background = tk.Label(self, background=background, borderwidth=0, highlightthickness=0)
        self._background.place(x=0,y=0,relwidth=1,relheight=1)
        self.content = tk.Frame(self,background=fill,borderwidth=0,highlightthickness=0)
        inset = max(round(14*dpi_scale(master)),self.radius//2)
        self.content.pack(fill="both",expand=True,padx=inset,pady=inset,
                          ipadx=round((padding[0] if isinstance(padding,tuple) else padding)*dpi_scale(master)),
                          ipady=round((padding[1] if isinstance(padding,tuple) else padding)*dpi_scale(master)))
        self.bind("<Configure>", self._schedule_redraw)
        self.bind("<Destroy>", self._on_destroy)

    def _cancel_redraw(self) -> None:
        if self._redraw_after is not None:
            try:
                self.after_cancel(self._redraw_after)
            except tk.TclError:
                pass
            self._redraw_after = None

    def _on_destroy(self, event: tk.Event | None = None) -> None:
        if event is None or event.widget is self:
            self._cancel_redraw()

    def _schedule_redraw(self, event: tk.Event | None = None) -> None:
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size) <= 1:
            return
        if self._image is None:
            self._redraw()
            return
        self._cancel_redraw()
        self._redraw_after = self.after(50, self._redraw)

    def _redraw(self, event: tk.Event | None = None) -> None:
        self._redraw_after = None
        if not self.winfo_exists():
            return
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size)<=1:
            return
        self._image_size = size
        self._image = rounded_photo(*size,radius=self.radius,fill=self.fill,shadow=True,
                                    background=str(self.cget("background")))
        self._background.configure(image=self._image)

    def set_theme(self, colors: Mapping[str,str]) -> None:
        self._cancel_redraw()
        self.fill,self.outline = colors["card"],None
        self.configure(background=colors["surface"])
        self._background.configure(background=colors["surface"])
        self.content.configure(background=self.fill)
        self._image_size = (0,0)
        self._redraw()


class RoundedProgress(tk.Canvas):
    def __init__(self, master: tk.Misc, *, background: str, trough: str, height: int = 6):
        super().__init__(master,height=height,width=1,background=background,borderwidth=0,highlightthickness=0)
        self.trough,self.value,self.color,self.start_color = trough,0.0,"#007AFF","#55B2FF"
        self.threshold: float | None = None
        self.show_ticks = True
        self.show_tip = True
        self.depleted_trough: str | None = None
        self.tick_color: str | None = None
        self.threshold_color: str | None = None
        self._image = None
        self._key = None
        self.bind("<Configure>",lambda event:self._redraw())

    def set(self, value: float, color: str, start: str | None = None, *,
            threshold: float | None = None, show_ticks: bool = True,
            show_tip: bool = True, depleted_trough: str | None = None,
            tick_color: str | None = None, threshold_color: str | None = None) -> None:
        self.value = min(100.0,max(0.0,value))
        self.color,self.start_color = color,start or mix_color(color,"#FFFFFF",0.3)
        self.threshold = threshold
        self.show_ticks = show_ticks
        self.show_tip = show_tip
        self.depleted_trough = depleted_trough
        self.tick_color = tick_color
        self.threshold_color = threshold_color
        self._redraw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors["card"])
        self.trough = colors["trough"]
        self.depleted_trough = colors.get("depleted_trough")
        self.tick_color = colors.get("headroom_tick")
        self.threshold_color = colors.get("headroom_threshold")
        self._key = None
        self._redraw()

    def _redraw(self) -> None:
        width,height = self.winfo_width(),self.winfo_height()
        key = (width, height, self.value, self.color, self.start_color, self.trough,
               self.threshold, self.show_ticks, self.show_tip, self.depleted_trough,
               self.tick_color, self.threshold_color)
        if min(width,height)<=1 or key==self._key:
            return
        self._key = key
        image = progress_bar_image(
            width, height, self.value, self.trough, self.start_color, self.color,
            threshold=self.threshold, show_ticks=self.show_ticks, show_tip=self.show_tip,
            depleted_trough=self.depleted_trough, tick_color=self.tick_color,
            threshold_color=self.threshold_color,
        )
        self._image=ImageTk.PhotoImage(image)
        self.delete("all")
        self.create_image(0,0,image=self._image,anchor="nw")


def configure_rounded_buttons(style: ttk.Style, theme: Theme = LIGHT) -> None:
    colors=theme.colors
    scale=dpi_scale(style.master)
    px=lambda value:max(1,round(value*scale))
    tag=f"{theme.name}{round(scale*100)}"
    cache=getattr(style.master,"_mac_button_images",{})
    button_heights = {"Primary": 38, "Secondary": 38, "RingCard.Primary": RING_ACTION_HEIGHT,
                      "RingDetail.Primary": RING_ACTION_HEIGHT, "RingDetail.Secondary": RING_ACTION_HEIGHT}
    for name, height in button_heights.items():
        element=f"Mac{tag}{name}.background"
        if element not in style.element_names():
            images=[]
            for state in ("normal","disabled","pressed","active","focus"):
                if name.endswith("Primary"):
                    top=colors[{"normal":"button_top","focus":"button_top","active":"button_hover",
                                "pressed":"button_pressed","disabled":"button_disabled"}[state]]
                    bottom=colors["button_bottom"] if state in ("normal","focus","active") else top
                else:
                    top=bottom=colors[{"normal":"card","focus":"card","active":"hover",
                                       "pressed":"pressed","disabled":"surface"}[state]]
                images.append(rounded_photo(px(88),px(height),radius=px(9),fill=top,end_fill=bottom,
                    outline=colors["focus"] if state=="focus" else None,
                    background=colors["surface"],shadow=False))
            style.element_create(element,"image",images[0],("disabled",images[1]),
                                 ("pressed",images[2]),("active",images[3]),("focus",images[4]),
                                 border=px(12),padding=0,sticky="nsew")
            cache[element]=images
        style.layout(f"{name}.TButton",[(element,{"sticky":"nsew","children":[
            ("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":"nsew"})]})]})])
    # No raster backing: its baked corners form a halo over acrylic surfaces.
    style.layout("Toolbar.TButton",[("Button.padding",{"sticky":"nsew","children":[
        ("Button.label",{"sticky":"nsew"})]})])
    style.map("Toolbar.TButton", background=[("pressed",colors["pressed"]),
              ("active",colors["hover"]), ("focus",colors["info_surface"])])
    entry=f"Mac{tag}.entry"
    if entry not in style.element_names():
        images=[rounded_photo(px(80),px(36),radius=px(8),fill=colors["hover"],outline=None if key=="border" else colors[key],
                              background=colors["card"]) for key in ("border","focus","error")]
        style.element_create(entry,"image",images[0],("invalid",images[2]),("focus",images[1]),border=px(10),padding=0,sticky="nsew")
        cache[entry]=images
    style.layout("TEntry",[(entry,{"sticky":"nsew","children":[
        ("Entry.padding",{"sticky":"nsew","children":[("Entry.textarea",{"sticky":"nsew"})]})]})])
    segment=f"Mac{tag}.segment"
    if segment not in style.element_names():
        images=[rounded_photo(px(90),px(34),radius=px(8),fill=colors[fill],outline=colors[border] if border=="focus" else None,
                              background=colors["card"])
                for fill,border in (("card","border"),("info_surface","accent"),("hover","border"),("card","focus"))]
        style.element_create(segment,"image",images[0],("focus",images[3]),
                             ("selected",images[1]),("active",images[2]),border=px(10),padding=0,sticky="nsew")
        cache[segment]=images
    style.layout("Theme.TRadiobutton",[(segment,{"sticky":"nsew","children":[
        ("Radiobutton.padding",{"sticky":"nsew","children":[("Radiobutton.label",{"sticky":"nsew"})]})]})])
    style.master._mac_button_images=cache


def combobox_palette(theme: Theme) -> dict[str, str]:
    """Pure colour derivation for themed ttk comboboxes and their popdown."""
    colors = theme.colors
    return {
        "field": colors["card"],
        "background": colors["card"],
        "foreground": colors["text"],
        "border": colors["border"],
        "arrow": colors["text"],
        "muted": colors["muted"],
        "hover": colors["hover"],
        "pressed": colors["pressed"],
        "disabled_field": colors["trough"],
        "select_background": colors["accent"],
        "select_foreground": colors["button_text"],
    }


def configure_combobox(style: ttk.Style, theme: Theme = LIGHT) -> None:
    """Restyle clam's TCombobox and its classic popdown Listbox per theme."""
    palette = combobox_palette(theme)
    style.configure(
        "TCombobox",
        fieldbackground=palette["field"],
        background=palette["background"],
        foreground=palette["foreground"],
        bordercolor=palette["border"],
        lightcolor=palette["border"],
        darkcolor=palette["border"],
        arrowcolor=palette["arrow"],
        insertcolor=palette["foreground"],
        selectbackground=palette["select_background"],
        selectforeground=palette["select_foreground"],
        relief="flat",
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("disabled", palette["disabled_field"]),
            (("readonly", "focus"), palette["field"]),
            ("readonly", palette["field"]),
        ],
        foreground=[
            ("disabled", palette["muted"]),
            (("readonly", "focus"), palette["foreground"]),
            ("readonly", palette["foreground"]),
        ],
        background=[
            ("disabled", palette["field"]),
            ("pressed", palette["pressed"]),
            ("active", palette["hover"]),
        ],
        bordercolor=[("focus", palette["select_background"])],
        arrowcolor=[("disabled", palette["muted"])],
    )
    master = style.master
    if master is not None:
        master.option_add("*TCombobox*Listbox.background", palette["field"])
        master.option_add("*TCombobox*Listbox.foreground", palette["foreground"])
        master.option_add("*TCombobox*Listbox.selectBackground", palette["select_background"])
        master.option_add("*TCombobox*Listbox.selectForeground", palette["select_foreground"])


def recolor_combobox_popdown(combo: ttk.Combobox, palette: Mapping[str, str]) -> None:
    """Re-theme a popdown Listbox that already exists."""
    listbox_path = f"{combo}.popdown.f.l"
    try:
        if not combo.tk.call("winfo", "exists", listbox_path):
            return
        combo.tk.call(
            listbox_path, "configure",
            "-background", palette["field"],
            "-foreground", palette["foreground"],
            "-selectbackground", palette["select_background"],
            "-selectforeground", palette["select_foreground"],
        )
    except tk.TclError:
        pass


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, colors: Callable[[],Mapping[str,str]]):
        self.widget,self.text,self.colors=widget,text,colors
        self.window=None
        self.pending=None
        widget.bind("<Enter>",self._enter,add=True)
        widget.bind("<Leave>",self.hide,add=True)
        widget.bind("<ButtonPress>",self.hide,add=True)
        widget.bind("<Destroy>",self.hide,add=True)

    def _enter(self, event: tk.Event) -> None:
        self.hide()
        self.pending=self.widget.after(450,self._show)

    def _show(self) -> None:
        self.pending=None
        c=self.colors()
        self.window=tk.Toplevel(self.widget)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost",True)
        tk.Label(self.window,text=self.text,bg=c["card"],fg=c["text"],padx=10,pady=6).pack()
        self.window.geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty()+self.widget.winfo_height()+6}")
        install_window_effects(self.window,c["surface"],8)

    def hide(self, event: tk.Event | None = None) -> None:
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending=None
        if self.window:
            self.window.destroy()
            self.window=None


class ScrollableBody(tk.Frame):
    """Only the body scrolls; window actions are packed separately."""
    def __init__(self,master:tk.Misc,colors:Mapping[str,str]):
        super().__init__(master,bg=colors["surface"])
        self.canvas=tk.Canvas(self,bg=colors["surface"],highlightthickness=0,height=1)
        self.bar=ttk.Scrollbar(self,orient="vertical",command=self.canvas.yview)
        self.canvas.pack(side="left",fill="both",expand=True)
        self.content=ttk.Frame(self.canvas,padding=round(16*dpi_scale(master)))
        self.item=self.canvas.create_window(0,0,window=self.content,anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>",self._resize)
        self.content.bind("<Configure>",self._content_changed)
        self._wrap_pending=None
        self._bound=set()
        self.content.bind("<Configure>",self._wrap_labels,add=True)
        self.bind("<Destroy>",self._cancel_wrap,add=True)

    def _cancel_wrap(self,event:tk.Event) -> None:
        if event.widget==self and self._wrap_pending is not None:
            self.after_cancel(self._wrap_pending)
            self._wrap_pending=None

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["surface"])
        self.canvas.configure(bg=colors["surface"])

    def _wrap_labels(self,event:tk.Event) -> None:
        if self._wrap_pending is None:
            self._wrap_pending=self.after_idle(self._apply_wrap)

    def _apply_wrap(self) -> None:
        self._wrap_pending=None
        def visit(parent:tk.Misc) -> None:
            for child in parent.winfo_children():
                if (isinstance(child, (tk.Label, ttk.Label)) and getattr(child, "_wrap_to_parent", True)
                        and float(child.cget("wraplength") or 0) > 0):
                    if child.master.winfo_width()<100:
                        continue
                    inset=64 if child.master==self.content else 24
                    available=max(40,child.master.winfo_width()-round(inset*dpi_scale(self)))
                    grid_info=child.grid_info()
                    allocated=child.winfo_width()
                    sticky=str(grid_info.get("sticky",""))
                    if allocated>1 and "e" in sticky and "w" in sticky:
                        available=min(available,allocated)
                    if int(float(child.cget("wraplength")))!=available:
                        child.configure(wraplength=available)
                visit(child)
        visit(self.content)

    def _resize(self,event:tk.Event) -> None:
        self.canvas.itemconfigure(self.item,width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()

    def _update_scrollbar(self) -> None:
        if self.content.winfo_reqheight()>self.canvas.winfo_height():
            self.bar.pack(side="right",fill="y")
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _content_changed(self,event:tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()
        def visit(widget:tk.Misc) -> None:
            if str(widget) not in self._bound:
                widget.bind("<MouseWheel>",self._wheel,add=True)
                widget.bind("<FocusIn>",self._reveal_focus,add=True)
                widget.bind("<Configure>",self._wrap_labels,add=True)
                self._bound.add(str(widget))
            for child in widget.winfo_children():
                visit(child)
        visit(self)

    def _reveal_focus(self,event:tk.Event) -> None:
        if self.content.winfo_height()<=self.canvas.winfo_height():
            return
        y=event.widget.winfo_rooty()-self.canvas.winfo_rooty()
        bottom=y+event.widget.winfo_height()
        visible=self.canvas.winfo_height()
        start=self.canvas.canvasy(0)
        if y<0:
            self.canvas.yview_moveto(max(0,(start+y-12)/self.content.winfo_height()))
        elif bottom>visible:
            self.canvas.yview_moveto((start+bottom-visible+12)/self.content.winfo_height())

    def _wheel(self,event:tk.Event) -> str | None:
        if self.content.winfo_reqheight()>self.canvas.winfo_height():
            self.canvas.yview_scroll(-(int(event.delta/120) or (1 if event.delta>0 else -1)),"units")
            return "break"
        return None

    def fit(self,max_height:int) -> int:
        self.update_idletasks()
        desired=self.content.winfo_reqheight()
        height=min(desired,max_height)
        if desired>height:
            self.bar.pack(side="right",fill="y")
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)
        self.canvas.configure(height=max(1,height))
        return height


def set_rounded_region(window: tk.Toplevel, radius: int) -> None:
    """Clip a borderless window to a native rounded region without color-key halos."""
    try:
        width = window.winfo_width()
        height = window.winfo_height()
        if width <= 1 or height <= 1:
            return
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowRgn.restype = ctypes.c_int
        region = gdi32.CreateRoundRectRgn(
            0, 0, width + 1, height + 1, radius * 2, radius * 2
        )
        if region:
            result = user32.SetWindowRgn(
                ctypes.c_void_p(native_handle(window)), region, True
            )
            if not result:
                gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
                gdi32.DeleteObject(region)
    except (AttributeError, OSError, tk.TclError):
        return


def enable_rounded_corners(window: tk.Toplevel | tk.Tk) -> bool:
    """Request native Windows 11 rounded corners; older versions simply ignore it."""
    try:
        window.update_idletasks()
        dwmapi = ctypes.windll.dwmapi
        function: Any = dwmapi.DwmSetWindowAttribute
        function.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        function.restype = ctypes.c_long
        preference = ctypes.c_uint32(2)  # DWMWCP_ROUND
        hwnd = ctypes.c_void_p(native_handle(window))
        return function(hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)) == 0
    except (AttributeError, OSError, tk.TclError):
        return False


@dataclass(frozen=True)
class WindowEffects:
    rounded: bool = False
    glass: bool = False
    shadow: bool = False


def native_handle(window: tk.Misc) -> int:
    """Tk exposes the client HWND; DWM needs its outer top-level wrapper."""
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    return user32.GetAncestor(window.winfo_id(), 2) or window.winfo_id()


def transparency_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except OSError:
        return False


def apply_window_effects(window: tk.Toplevel, surface: str, *, glass: bool = True) -> WindowEffects:
    """Keep foreground opaque, exposing acrylic only through the surface colour.

    Failed/disabled composition leaves the ordinary solid Tk background intact.
    No global alpha or extra shadow window is used.
    """
    window._material_surface = surface
    window._material_glass = glass
    rounded = enable_rounded_corners(window)
    glass_applied = shadow = False
    try:
        window.attributes("-transparentcolor", "")
    except tk.TclError:
        return WindowEffects(rounded)
    try:
        hwnd = ctypes.c_void_p(native_handle(window))
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_uint32(int(sum(bytes.fromhex(surface[1:])) < 384))
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        border = ctypes.c_uint32(0xFFFFFFFE)  # DWMWA_COLOR_NONE (Windows 11)
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
        # Suppress compositor and class drop shadows; never create a shadow HWND.
        policy = ctypes.c_int(1)  # DWMNCRP_DISABLED
        dwm.DwmSetWindowAttribute(hwnd, 2, ctypes.byref(policy), ctypes.sizeof(policy))
        class Margins(ctypes.Structure):
            _fields_ = [(name, ctypes.c_int) for name in ("left", "right", "top", "bottom")]
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(Margins(0, 0, 0, 0)))
        user32 = ctypes.windll.user32
        get_style, set_style = user32.GetClassLongPtrW, user32.SetClassLongPtrW
        get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_style.restype = ctypes.c_size_t
        set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
        set_style.restype = ctypes.c_size_t
        set_style(hwnd, -26, get_style(hwnd, -26) & ~0x00020000)
        if not glass or not transparency_enabled():
            return WindowEffects(rounded, False, shadow)

        class Accent(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint32) for name in ("state", "flags", "colour", "animation")]
        class CompositionData(ctypes.Structure):
            _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]
        # Acrylic tint in AABBGGRR; keep enough translucency to reveal the desktop.
        red, green, blue = bytes.fromhex(surface[1:])
        tint = (0xC8 << 24) | (blue << 16) | (green << 8) | red
        accent = Accent(4, 0, tint, 0)
        data = CompositionData(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        compose = ctypes.windll.user32.SetWindowCompositionAttribute
        compose.argtypes = [ctypes.c_void_p, ctypes.POINTER(CompositionData)]
        compose.restype = ctypes.c_int
        if compose(hwnd, ctypes.byref(data)):
            try:
                window.attributes("-transparentcolor", surface)
                glass_applied = True
            except tk.TclError:
                accent.state = 0
                compose(hwnd, ctypes.byref(data))
    except (AttributeError, OSError, tk.TclError):
        pass
    return WindowEffects(rounded, glass_applied, shadow)


def install_window_effects(window: tk.Toplevel, surface: str, radius: int | None = None, *, glass: bool = True) -> None:
    """Reapply after Tk has finished mapping/rebuilding the outer HWND."""
    pending: str | None = None
    window._material_glass = glass

    def apply() -> None:
        nonlocal pending
        pending = None
        if window.winfo_viewable():
            window._window_effects = apply_window_effects(
                window,
                getattr(window, "_material_surface", surface),
                glass=getattr(window, "_material_glass", glass),
            )
            if radius is not None:
                set_rounded_region(window, radius)

    def mapped(event: tk.Event) -> None:
        nonlocal pending
        if event.widget == window and pending is None:
            pending = window.after(30, apply)

    def destroyed(event: tk.Event) -> None:
        nonlocal pending
        if event.widget == window and pending is not None:
            window.after_cancel(pending)
            pending = None

    window.bind("<Map>", mapped, add=True)
    window.bind("<Destroy>", destroyed, add=True)
