"""ttk style configuration helpers for buttons, checkbuttons, and comboboxes."""
from __future__ import annotations

from tkinter import ttk

from PIL import ImageTk

from ..core.appearance import LIGHT, RING_ACTION_HEIGHT, Theme
from .tk_surfaces import checkbox_indicator_image, mix_color, rounded_photo
from .win32_display import dpi_scale


def configure_rounded_buttons(style: ttk.Style, theme: Theme = LIGHT, scale: float | None = None) -> None:
    colors=theme.colors
    scale=dpi_scale(style.master) if scale is None else scale
    def px(value):
        return max(1, round(value * scale))
    tag=f"{theme.name}{round(scale*100)}"
    cache=getattr(style.master,"_mac_button_images",{})
    button_specs = {
        "Primary": (32, "surface"),
        "Secondary": (32, "surface"),
        "CardPrimary": (32, "card"),
        "CardSecondary": (32, "card"),
        "RingCard.Primary": (RING_ACTION_HEIGHT, "surface"),
        "RingDetail.Primary": (RING_ACTION_HEIGHT, "surface"),
        "RingDetail.Secondary": (RING_ACTION_HEIGHT, "surface"),
    }
    for name, (height, bg_key) in button_specs.items():
        element=f"Mac{tag}{name}.background"
        if element not in style.element_names():
            images=[]
            btn_bg = colors.get(bg_key, colors["surface"])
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
                    background=btn_bg,shadow=False,master=style.master))
            style.element_create(element,"image",images[0],("disabled",images[1]),
                                 ("pressed",images[2]),("active",images[3]),("focus",images[4]),
                                 border=px(12),padding=0,sticky="nsew")
            cache[element]=images
        style.layout(f"{name}.TButton",[(element,{"sticky":"nsew","children":[
            ("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":"nsew"})]})]})])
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
    style.layout("Mono.TEntry",[(entry,{"sticky":"nsew","children":[
        ("Entry.padding",{"sticky":"nsew","children":[("Entry.textarea",{"sticky":"nsew"})]})]})])
    style.master._mac_button_images=cache


def configure_checkbuttons(style: ttk.Style, theme: Theme = LIGHT, scale: float | None = None) -> None:
    """Replace clam's 'x' Checkbutton indicator with 3x supersampled theme sprites."""
    colors = theme.colors
    scale = dpi_scale(style.master) if scale is None else scale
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


def configure_scrollbars(style: ttk.Style, theme: Theme = LIGHT, scale: float | None = None) -> None:
    """Restyle fallback clam ttk.Scrollbars (e.g. Combobox popdowns) as arrowless flat capsules."""
    colors = theme.colors
    scale = dpi_scale(style.master) if scale is None else scale
    tag = f"{theme.name}{round(scale * 100)}"
    cache = getattr(style.master, "_mac_button_images", {})
    trough = colors.get("field", colors["card"])
    thumb_idle = mix_color(trough, colors["muted"], 0.42)
    thumb_hover = mix_color(trough, colors["muted"], 0.72)
    thumb_press = colors["muted"]
    w = max(8, round(8 * scale))
    r = max(3, w // 2)
    v_elem = f"Mac{tag}.thumb"
    if v_elem not in style.element_names():
        photos = [
            rounded_photo(w, max(24, round(28 * scale)), radius=r, fill=col, background=trough, shadow=False, master=style.master)
            for col in (thumb_idle, thumb_hover, thumb_press)
        ]
        style.element_create(
            v_elem, "image", photos[0],
            ("pressed", photos[2]), ("active", photos[1]),
            border=(0, r, 0, r), sticky="ns",
        )
        cache[v_elem] = photos
    style.layout(
        "Vertical.TScrollbar",
        [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [(v_elem, {"expand": "1", "sticky": "ns"})]})],
    )
    style.configure(
        "Vertical.TScrollbar",
        troughcolor=trough,
        background=thumb_idle,
        bordercolor=trough,
        lightcolor=trough,
        darkcolor=trough,
        troughrelief="flat",
        relief="flat",
        borderwidth=0,
        arrowsize=0,
        width=max(10, round(10 * scale)),
    )
    style.master._mac_button_images = cache
