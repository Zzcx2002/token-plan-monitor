"""ttk style configuration helpers for buttons, checkbuttons, and comboboxes."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk

from PIL import ImageTk

from ..core.appearance import LIGHT, RING_ACTION_HEIGHT, Theme
from .tk_surfaces import checkbox_indicator_image, rounded_photo
from .win32_display import dpi_scale


def configure_rounded_buttons(style: ttk.Style, theme: Theme = LIGHT) -> None:
    colors=theme.colors
    scale=dpi_scale(style.master)
    def px(value):
        return max(1, round(value * scale))
    tag=f"{theme.name}{round(scale*100)}"
    cache=getattr(style.master,"_mac_button_images",{})
    button_heights = {"Primary": 32, "Secondary": 32, "RingCard.Primary": RING_ACTION_HEIGHT,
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
                    top=bottom=colors[{"normal":"well_inset","focus":"well_inset","active":"hover",
                                       "pressed":"pressed","disabled":"surface"}[state]]
                images.append(rounded_photo(px(88),px(height),radius=px(8),fill=top,end_fill=bottom,
                    outline=colors["focus"] if state=="focus" else None,
                    background=colors["surface"],shadow=False,master=style.master))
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
        field_bg = colors.get("field", colors["hover"])
        field_outline = colors.get("border_subtle", colors.get("field_outline", colors["border"]))
        images=[rounded_photo(px(80),px(32),radius=px(7),fill=field_bg,
                              outline=field_outline if key=="border" else colors[key],
                              background=colors["card"],master=style.master) for key in ("border","focus","error")]
        style.element_create(entry,"image",images[0],("invalid",images[2]),("focus",images[1]),border=px(10),padding=0,sticky="nsew")
        cache[entry]=images
    style.layout("TEntry",[(entry,{"sticky":"nsew","children":[
        ("Entry.padding",{"sticky":"nsew","children":[("Entry.textarea",{"sticky":"nsew"})]})]})])
    segment=f"Mac{tag}.segment"
    if segment not in style.element_names():
        images=[rounded_photo(px(90),px(34),radius=px(8),fill=colors[fill],outline=colors[border] if border=="focus" else None,
                              background=colors["card"],master=style.master)
                for fill,border in (("card","border"),("info_surface","accent"),("hover","border"),("card","focus"))]
        style.element_create(segment,"image",images[0],("focus",images[3]),
                             ("selected",images[1]),("active",images[2]),border=px(10),padding=0,sticky="nsew")
        cache[segment]=images
    style.layout("Theme.TRadiobutton",[(segment,{"sticky":"nsew","children":[
        ("Radiobutton.padding",{"sticky":"nsew","children":[("Radiobutton.label",{"sticky":"nsew"})]})]})])
    style.master._mac_button_images=cache


def configure_checkbuttons(style: ttk.Style, theme: Theme = LIGHT) -> None:
    """Replace clam's 'x' Checkbutton indicator with 3x supersampled theme sprites."""
    colors = theme.colors
    scale = dpi_scale(style.master)
    tag = f"{theme.name}{round(scale * 100)}"
    cache = getattr(style.master, "_mac_button_images", {})
    state_specs: tuple[tuple[str, ...], ...] = (
        ("disabled", "selected"),
        ("disabled",),
        ("selected", "pressed"),
        ("selected", "active"),
        ("selected", "focus"),
        ("selected",),
        ("pressed",),
        ("active",),
        ("focus",),
    )
    for style_name, bg_key in (("TCheckbutton", "surface"), ("Card.TCheckbutton", "card")):
        element = f"Mac{tag}{bg_key}.checkindicator"
        if element not in style.element_names():
            bg = colors[bg_key]
            base = ImageTk.PhotoImage(
                checkbox_indicator_image(scale, checked=False, colors=colors, background=bg),
                master=style.master,
            )
            photos = [base]
            for spec in state_specs:
                img = checkbox_indicator_image(
                    scale,
                    checked="selected" in spec,
                    hovered="active" in spec,
                    pressed="pressed" in spec,
                    focused="focus" in spec,
                    disabled="disabled" in spec,
                    colors=colors,
                    background=bg,
                )
                photos.append(ImageTk.PhotoImage(img, master=style.master))
            style.element_create(
                element,
                "image",
                photos[0],
                *((spec, photo) for spec, photo in zip(state_specs, photos[1:])),
                sticky="w",
            )
            cache[element] = photos
        style.layout(
            style_name,
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            (element, {"side": "left", "sticky": ""}),
                            ("Checkbutton.label", {"sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
    style.master._mac_button_images = cache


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
