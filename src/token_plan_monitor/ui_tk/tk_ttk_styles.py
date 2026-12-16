"""ttk style configuration helpers for buttons, checkbuttons, and comboboxes."""
from __future__ import annotations

from collections.abc import Mapping
from tkinter import ttk

from PIL import ImageTk

from ..core.appearance import LIGHT, RING_ACTION_HEIGHT, Theme
from .tk_surfaces import checkbox_indicator_image, mix_color, rounded_photo
from .win32_display import dpi_scale


def _button_state_colors(
    colors: Mapping[str, str], kind: str, state: str, bg_key: str
) -> tuple[str, str, str | None]:
    """Return (top_fill, bottom_fill, outline) for a ttk button variant and state."""
    if kind == "primary":
        top = colors[{
            "normal": "button_top", "focus": "button_top", "active": "button_hover",
            "pressed": "button_pressed", "disabled": "button_disabled",
        }[state]]
        bottom = colors["button_bottom"] if state in ("normal", "focus", "active") else top
        return top, bottom, colors["focus"] if state == "focus" else None
    if kind == "danger":
        fill = colors[{
            "normal": "danger_bg", "focus": "danger_bg", "active": "danger_hover",
            "pressed": "danger_pressed",
            "disabled": "card_sec_btn_disabled_bg" if bg_key == "card" else "sec_btn_disabled_bg",
        }[state]]
        if state == "focus":
            outline: str | None = colors["focus"]
        elif state == "disabled":
            outline = colors.get("border_subtle", colors["border"])
        else:
            outline = colors.get("danger_border", colors["error"])
        return fill, fill, outline
    if kind == "ghost":
        host = colors.get(bg_key, colors["surface"])
        if state in ("normal", "disabled"):
            return host, host, None
        if state == "focus":
            return host, host, colors["focus"]
        if state == "active":
            return colors.get("ghost_hover", colors["hover"]), colors.get("ghost_hover", colors["hover"]), colors.get("border_subtle", colors["border"])
        return colors.get("ghost_pressed", colors["pressed"]), colors.get("ghost_pressed", colors["pressed"]), colors["border"]
    if kind == "toggle_active":
        base = colors.get("status_info_tint", colors["info_surface"])
        if state == "active":
            fill = mix_color(base, colors["accent"], 0.10)
        elif state == "pressed":
            fill = mix_color(base, colors["accent"], 0.18)
        elif state == "disabled":
            fill = colors.get("sec_btn_disabled_bg", colors["surface"])
        else:
            fill = base
        outline = colors["focus"] if state == "focus" else (
            colors.get("border_subtle", colors["border"]) if state == "disabled" else colors["accent"]
        )
        return fill, fill, outline
    # secondary / card_secondary
    is_card = bg_key == "card"
    fill = colors[{
        "normal": "card_sec_btn_bg" if is_card else "sec_btn_bg",
        "focus": "card_sec_btn_bg" if is_card else "sec_btn_bg",
        "active": "card_sec_btn_hover" if is_card else "sec_btn_hover",
        "pressed": "card_sec_btn_pressed" if is_card else "sec_btn_pressed",
        "disabled": "card_sec_btn_disabled_bg" if is_card else "sec_btn_disabled_bg",
    }[state]]
    if state == "focus":
        outline = colors["focus"]
    elif state == "disabled":
        outline = colors.get("border_subtle", colors["border"])
    elif state == "pressed":
        outline = colors["border"]
    else:
        outline = colors.get("sec_btn_border", colors["border"])
    return fill, fill, outline


def configure_rounded_buttons(style: ttk.Style, theme: Theme = LIGHT, scale: float | None = None) -> None:
    colors=theme.colors
    scale=dpi_scale(style.master) if scale is None else scale
    def px(value):
        return max(1, round(value * scale))
    tag=f"{theme.name}{round(scale*100)}"
    cache=getattr(style.master,"_mac_button_images",{})
    button_specs = {
        "Primary": (32, 8, "surface", "primary"),
        "Secondary": (32, 8, "surface", "secondary"),
        "Danger": (32, 8, "surface", "danger"),
        "Ghost": (32, 8, "surface", "ghost"),
        "CardPrimary": (32, 8, "card", "primary"),
        "CardSecondary": (32, 8, "card", "secondary"),
        "CardDanger": (32, 8, "card", "danger"),
        "CardGhost": (32, 8, "card", "ghost"),
        "CompactPrimary": (26, 7, "surface", "primary"),
        "CompactSecondary": (26, 7, "surface", "secondary"),
        "CompactDanger": (26, 7, "surface", "danger"),
        "CompactGhost": (26, 7, "surface", "ghost"),
        "CompactCardPrimary": (26, 7, "card", "primary"),
        "CompactCardSecondary": (26, 7, "card", "secondary"),
        "CompactCardDanger": (26, 7, "card", "danger"),
        "CompactCardGhost": (26, 7, "card", "ghost"),
        "CompactWellDanger": (26, 7, "well_inset", "danger"),
        "ToggleActive": (30, 7, "surface", "toggle_active"),
        "ToggleSecondary": (30, 7, "surface", "secondary"),
        "RingCard.Primary": (RING_ACTION_HEIGHT, 8, "card_bottom", "primary"),
        "RingDetail.Primary": (RING_ACTION_HEIGHT, 8, "surface", "primary"),
        "RingDetail.Secondary": (RING_ACTION_HEIGHT, 8, "surface", "secondary"),
    }
    for name, (height, radius, bg_key, kind) in button_specs.items():
        element=f"Mac{tag}{name}.background"
        if element not in style.element_names():
            images=[]
            btn_bg = colors.get(bg_key, colors["surface"])
            for state in ("normal","disabled","pressed","active","focus"):
                top, bottom, outline = _button_state_colors(colors, kind, state, bg_key)
                images.append(rounded_photo(px(88),px(height),radius=px(radius),fill=top,end_fill=bottom,
                    outline=outline,background=btn_bg,shadow=False,master=style.master))
            style.element_create(element,"image",images[0],("disabled",images[1]),
                                 ("pressed",images[2]),("active",images[3]),("focus",images[4]),
                                 border=px(10 if height <= 26 else 12),padding=0,sticky="nsew")
            cache[element]=images
        style.layout(f"{name}.TButton",[(element,{"sticky":"nsew","children":[
            ("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":"nsew"})]})]})])
    entry=f"Mac{tag}.entry"
    if entry not in style.element_names():
        field_bg = colors.get("field", colors["hover"])
        field_outline = colors.get("field_outline", colors["border"])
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
