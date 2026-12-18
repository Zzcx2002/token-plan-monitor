"""Centralized Windows logical-pixel type ramp and Tk font helpers."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from ..core.appearance import (
    installed_latin_semibold_font,
    installed_mono_font,
    installed_numeric_font,
)
from .tk_surfaces import cached_font_families, shared_font


@dataclass(frozen=True)
class FontSpec:
    """Logical-pixel font specification before DPI scaling."""

    px: int
    weight: Literal["normal", "bold"] = "normal"
    family_role: str = "ui"


WINDOWS_TYPE_RAMP: Mapping[str, FontSpec] = MappingProxyType({
    "kpi_hero": FontSpec(26, "bold", "numeric"),
    "kpi_card": FontSpec(22, "bold", "numeric"),
    "page_title": FontSpec(20, "bold", "ui"),
    "section": FontSpec(17, "bold", "ui"),
    "metric_inline": FontSpec(16, "bold", "numeric"),
    "subhead": FontSpec(14, "bold", "ui"),
    "subhead_latin": FontSpec(14, "normal", "latin_semibold"),
    "body": FontSpec(13, "normal", "ui"),
    "body_bold": FontSpec(13, "bold", "ui"),
    "caption": FontSpec(12, "normal", "ui"),
    "caption_bold": FontSpec(12, "bold", "ui"),
    "caption_num": FontSpec(12, "normal", "numeric"),
    "caption_num_bold": FontSpec(12, "bold", "numeric"),
    "micro": FontSpec(11, "normal", "ui"),
    "micro_bold": FontSpec(11, "bold", "ui"),
    "mono": FontSpec(12, "normal", "mono"),
})


@dataclass(frozen=True)
class FontBundle:
    """Resolved font family bundle for one Tk shell or widget tree."""

    ui: str
    numeric: str
    mono: str
    latin_semibold: str


def _safe_families(master: tk.Misc | None) -> tuple[str, ...]:
    if master is not None and not isinstance(master, tk.Misc):
        return ()
    try:
        return cached_font_families(master)
    except (tk.TclError, AttributeError, RuntimeError):
        return ()


def make_font_bundle(source: Any = None, master: tk.Misc | None = None) -> FontBundle:
    """Build a ``FontBundle`` from a UI controller/SimpleNamespace or fallback defaults."""
    if isinstance(source, FontBundle):
        return source
    if isinstance(source, str):
        ui_family = source
        source_obj = None
    else:
        source_obj = source
        ui_family = str(getattr(source_obj, "font_family", "") or "Microsoft YaHei UI")
    families: tuple[str, ...] | None = None

    def _fams() -> tuple[str, ...]:
        nonlocal families
        if families is None:
            families = _safe_families(master)
        return families

    numeric = getattr(source_obj, "numeric_font", None) if source_obj is not None else None
    if not isinstance(numeric, str) or not numeric:
        numeric = installed_numeric_font(_fams())
    mono = getattr(source_obj, "mono_font", None) if source_obj is not None else None
    if not isinstance(mono, str) or not mono:
        mono = installed_mono_font(_fams())
    latin_semi = getattr(source_obj, "latin_semibold_font", None) if source_obj is not None else None
    if not isinstance(latin_semi, str) or not latin_semi:
        latin_semi = installed_latin_semibold_font(_fams())
    return FontBundle(ui=ui_family, numeric=numeric, mono=mono, latin_semibold=latin_semi)


def px_size(logical_px: int, scale: float = 1.0) -> int:
    """Convert a 100%-DPI logical pixel size into a Tk negative pixel size."""
    return -max(8, round(logical_px * max(0.5, float(scale))))


def _resolve_family_weight(bundle: FontBundle, spec: FontSpec) -> tuple[str, Literal["normal", "bold"]]:
    if spec.family_role == "numeric":
        return bundle.numeric, spec.weight
    if spec.family_role == "mono":
        return bundle.mono, spec.weight
    if spec.family_role == "latin_semibold":
        fam = bundle.latin_semibold
        weight: Literal["normal", "bold"] = "normal" if "semibold" in fam.casefold() else "bold"
        return fam, weight
    return bundle.ui, spec.weight


def font_tuple(bundle: FontBundle, role: str, scale: float = 1.0) -> tuple[str, int] | tuple[str, int, str]:
    """Return a Tk font tuple for ``role`` at ``scale``."""
    spec = WINDOWS_TYPE_RAMP[role]
    fam, weight = _resolve_family_weight(bundle, spec)
    size = px_size(spec.px, scale)
    return (fam, size, weight) if weight != "normal" else (fam, size)


def role_font(master: tk.Misc, bundle: FontBundle, role: str, scale: float = 1.0) -> Any:
    """Return a cached ``tkfont.Font`` on ``master``'s toplevel for ``role``."""
    spec = WINDOWS_TYPE_RAMP[role]
    fam, weight = _resolve_family_weight(bundle, spec)
    return shared_font(master, fam, px_size(spec.px, scale), weight)


def apply_default_tk_fonts(root: tk.Misc, bundle: FontBundle, scale: float = 1.0) -> None:
    """Configure Tk's named default fonts without overriding ``ttk.Label`` styles via ``*Font``."""
    if not isinstance(root, tk.Misc):
        return
    sz = px_size(WINDOWS_TYPE_RAMP["body"].px, scale)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkCaptionFont"):
        with suppress(tk.TclError, RuntimeError):
            tkfont.nametofont(name, root=root).configure(family=bundle.ui, size=sz, weight="normal")


def _set_card_font(
    card: Any,
    attr: str,
    master: tk.Misc,
    family: str,
    size: int,
    weight: Literal["normal", "bold"] = "normal",
) -> tkfont.Font:
    existing = getattr(card, attr, None)
    if isinstance(existing, tkfont.Font):
        existing.configure(family=family, size=size, weight=weight)
        return existing
    created = tkfont.Font(root=master, family=family, size=size, weight=weight)
    setattr(card, attr, created)
    return created


def apply_quota_card_fonts(card: Any, master: tk.Misc, font_family: str, scale: float) -> None:
    """Initialize or rescale all ``QuotaCard`` fonts using unified logical pixels."""
    bundle = make_font_bundle(font_family, master)
    s = max(0.5, float(scale))
    _set_card_font(card, "title_font", master, bundle.ui, px_size(13, s), "bold")
    _set_card_font(card, "label_font", master, bundle.ui, px_size(12, s), "normal")
    _set_card_font(card, "_label_bold_font", master, bundle.ui, px_size(12, s), "bold")
    _set_card_font(card, "_compact_label_font", master, bundle.ui, px_size(11, s), "normal")
    _set_card_font(card, "_stacked_num_font", master, bundle.numeric, px_size(12, s), "bold")
    _set_card_font(card, "value_font", master, bundle.numeric, px_size(22, s), "bold")
    _set_card_font(card, "_bar_value_font", master, bundle.numeric, px_size(22, s), "bold")

    _set_card_font(card, "ring_title_font", master, bundle.ui, px_size(13, s), "bold")
    _set_card_font(card, "ring_period_font", master, bundle.ui, px_size(12, s), "normal")
    _set_card_font(card, "ring_caption_font", master, bundle.ui, px_size(11, s), "normal")
    _set_card_font(card, "_ring_caption_bold_font", master, bundle.ui, px_size(11, s), "bold")
    _set_card_font(card, "ring_value_font", master, bundle.numeric, px_size(14, s), "bold")
    _set_card_font(card, "ring_percent_font", master, bundle.numeric, px_size(10, s), "normal")
    card._bar_font_key = None
    card._ring_font_key = None
