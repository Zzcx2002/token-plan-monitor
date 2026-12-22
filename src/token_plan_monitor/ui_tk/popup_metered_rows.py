"""Points chip and clickable model-breakdown row helpers for Windows Tk metered popup."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import ttk
from typing import Any, Literal

from ..core.brand_icons import model_brand_icon
from ..core.model_display import format_model_display_name
from ..metered.presentation import format_metered_model_row_meta
from .brand_icons import make_brand_icon_label
from .metered_views import StackedBreakdownBar
from .tk_surfaces import pill_photo
from .tk_widgets import HairlineSeam, RoundedPanel
from .typography import FontBundle, make_font_bundle, role_font
from .win32_display import dpi_scale


class _PointsChip(tk.Canvas):
    """Theme-aware rounded 3x supersampled pill chip for metered points."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        colors: Mapping[str, str],
        font_family: str,
        *,
        bg_key: str = "card",
        scale: float | None = None,
        bundle: FontBundle | None = None,
    ) -> None:
        self._text = text
        self._bg_key = bg_key
        s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
        resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
        font = role_font(master, resolved_bundle, "micro_bold", s)
        tw = font.measure(text) if text else 0
        h = max(16, round(18 * s))
        w = max(h, tw + round(14 * s))
        self._w, self._h = w, h
        self._font = font
        bg = colors.get(bg_key, colors["card"])
        super().__init__(master, width=w, height=h, bg=bg, highlightthickness=0, borderwidth=0)
        self._bg_photo = pill_photo(w, h, fill=colors["metered_points_tint"], background=bg, master=self)
        self._img_item = self.create_image(0, 0, image=self._bg_photo, anchor="nw")
        self._txt_item = self.create_text(w / 2, h / 2, text=text, font=font, fill=colors["metered_points"], anchor="center")

    def set_theme(self, colors: Mapping[str, str]) -> None:
        if not self.winfo_exists():
            return
        bg = colors.get(self._bg_key, colors["card"])
        self.configure(bg=bg)
        self._bg_photo = pill_photo(self._w, self._h, fill=colors["metered_points_tint"], background=bg, master=self)
        self.itemconfigure(self._img_item, image=self._bg_photo)
        self.itemconfigure(self._txt_item, fill=colors["metered_points"])


def _create_points_chip(
    master: tk.Misc,
    text: str,
    *,
    fill: str,
    fg: str,
    bg: str,
    font_family: str,
    colors: Mapping[str, str] | None = None,
    scale: float | None = None,
    bundle: FontBundle | None = None,
) -> tk.Canvas:
    """Render a rounded 3x supersampled pill chip for metered points."""
    if colors is not None:
        return _PointsChip(master, text, colors, font_family, scale=scale, bundle=bundle)
    s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
    resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
    font = role_font(master, resolved_bundle, "micro_bold", s)
    tw = font.measure(text) if text else 0
    h = max(16, round(18 * s))
    w = max(h, tw + round(14 * s))
    canvas = tk.Canvas(master, width=w, height=h, bg=bg, highlightthickness=0, borderwidth=0)
    bg_photo = pill_photo(w, h, fill=fill, background=bg, master=canvas)
    canvas._bg_photo = bg_photo  # type: ignore[attr-defined]
    canvas._font = font  # type: ignore[attr-defined]
    canvas.create_image(0, 0, image=bg_photo, anchor="nw")
    canvas.create_text(w / 2, h / 2, text=text, font=font, fill=fg, anchor="center")
    return canvas


def _breakdown_bar_mode(model_rows: tuple[Any, ...]) -> Literal["cost", "tokens"]:
    if all(float(r.cost or 0) <= 0 for r in model_rows) and any(r.usage.total_tokens > 0 for r in model_rows):
        return "tokens"
    return "cost"


def _build_clickable_model_row(
    app: Any, parent: tk.Misc, mrow: Any, icon_refs: list[Any],
) -> tuple[tk.Label, tk.Label, tk.Frame]:
    """Create a hoverable, clickable model breakdown row jumping to open_token_stats(model_filter=...)."""
    well_bg = str(app.colors.get("well_inset") or app.colors["surface"])
    hover_bg = str(app.colors.get("hover") or well_bg)
    fg_main = str(app.colors.get("text") or "#14171F")
    fg_muted = str(app.colors.get("muted") or "#5E6675")
    row_f = tk.Frame(parent, bg=well_bg, cursor="hand2", highlightthickness=0, borderwidth=0)
    row_f.pack(fill="x", pady=app.px(1))
    row_f._model_name = mrow.model  # type: ignore[attr-defined]

    icon_lbl: tk.Label | None = None
    m_icon = make_brand_icon_label(
        row_f, model_brand_icon(mrow.model), max(10, app.px(12)),
        colors=app.colors, bg_key="well_inset",
    )
    if m_icon is not None:
        icon_lbl = m_icon[0]
        icon_lbl.configure(cursor="hand2")
        icon_lbl.pack(side="left", padx=(app.px(4), app.px(4)))
        icon_refs.append(m_icon[1])

    name_lbl = tk.Label(
        row_f, text=format_model_display_name(mrow.model), bg=well_bg, fg=fg_main,
        font=(app.font_family, 9), cursor="hand2", anchor="w",
    )
    name_lbl.pack(side="left", padx=(0 if icon_lbl is not None else app.px(4), app.px(4)), pady=app.px(2))

    chevron_lbl = tk.Label(
        row_f, text="›", bg=well_bg, fg=fg_muted, font=(app.font_family, 10), cursor="hand2",
    )
    chevron_lbl.pack(side="right", padx=(app.px(4), app.px(4)), pady=app.px(1))

    val_lbl = tk.Label(
        row_f, text=format_metered_model_row_meta(mrow, precise=True), bg=well_bg, fg=fg_muted,
        font=(app.font_family, 9), cursor="hand2", anchor="e",
    )
    val_lbl.pack(side="right", pady=app.px(2))

    parts: tuple[tk.Widget, ...] = tuple(w for w in (row_f, icon_lbl, name_lbl, val_lbl, chevron_lbl) if w is not None)

    def _apply_bg(bg: str) -> None:
        for w in parts:
            if w.winfo_exists():
                w.configure(bg=bg)

    def _on_click(_event: tk.Event[Any] | None = None, _rf=row_f) -> str:
        opener = getattr(app, "open_token_stats", None)
        if callable(opener):
            opener(model_filter=getattr(_rf, "_model_name", None))
        return "break"

    def _retheme(colors: Mapping[str, str]) -> None:
        wb = str(colors.get("well_inset") or colors["surface"])
        _apply_bg(wb)
        if name_lbl.winfo_exists():
            name_lbl.configure(fg=str(colors.get("text") or "#14171F"))
        for lbl in (val_lbl, chevron_lbl):
            if lbl.winfo_exists():
                lbl.configure(fg=str(colors.get("muted") or "#5E6675"))

    row_f.set_theme = _retheme  # type: ignore[attr-defined]
    for w in parts:
        w.bind("<Button-1>", _on_click)
        w.bind("<Enter>", lambda _e, _h=hover_bg: _apply_bg(str(app.colors.get("hover") or _h)))
        w.bind("<Leave>", lambda _e, _w=well_bg: _apply_bg(str(app.colors.get("well_inset") or _w)))
    return name_lbl, val_lbl, row_f


def _render_account_breakdown(
    app: Any, acard: RoundedPanel, acct: Any, expanded: set[str],
) -> dict[str, Any] | None:
    if not acct.model_rows:
        return None
    HairlineSeam(acard.content, app.colors).pack(fill="x", pady=(app.px(6), app.px(4)))
    is_open = acct.account_id in expanded
    toggle_text = f"▾ 收起模型拆解 ({len(acct.model_rows)})" if is_open else f"▸ 按模型拆解 ({len(acct.model_rows)})"
    btn = ttk.Button(
        acard.content, text=toggle_text, style="CompactCardGhost.TButton", cursor="hand2",
        command=lambda aid=acct.account_id: app.toggle_metered_account_expand(aid),
    )
    btn.pack(anchor="w")
    if not is_open:
        return {"btn": btn, "sbar": None, "rows": [], "row_frames": []}
    well = RoundedPanel(
        acard.content, radius=10,
        fill=app.colors.get("well_inset", app.colors["surface"]),
        outline=app.colors["border_subtle"],
        background=app.colors["card"],
        padding=(8, 6), fill_key="well_inset", bg_key="card", shadow=False,
        outline_key="border_subtle",
    )
    well.pack(fill="x", pady=(app.px(4), 0))
    sbar = StackedBreakdownBar(well.content, app.colors, app.font_family)
    sbar.pack(fill="x", pady=(0, app.px(6)))
    sbar.set_rows(acct.model_rows, value_mode=_breakdown_bar_mode(acct.model_rows))
    row_lbls: list[tuple[tk.Label, tk.Label]] = []
    row_frames: list[tk.Frame] = []
    icon_refs: list[Any] = []
    for mrow in acct.model_rows:
        name_lbl, val_lbl, row_f = _build_clickable_model_row(app, well.content, mrow, icon_refs)
        row_lbls.append((name_lbl, val_lbl))
        row_frames.append(row_f)
    return {"btn": btn, "sbar": sbar, "rows": row_lbls, "row_frames": row_frames, "icon_refs": icon_refs}
