"""Pay-as-you-go (metered) overview section renderer for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from tkinter import ttk
from typing import Any, Literal

from ..core.appearance import POPUP_BAR_HEIGHT
from ..core.brand_icons import metered_account_brand_icon, model_brand_icon
from ..core.model_display import format_model_display_name
from ..metered import presentation as metered_pres
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..metered.presentation import (
    build_metered_proxy_url,
    format_metered_model_row_meta,
    metered_details_view_model,
)
from . import motion as motion_tk
from .brand_icons import make_brand_icon_label, make_generic_network_icon_label
from .metered_views import CopyPillButton, StackedBreakdownBar
from .tk_surfaces import pill_photo
from .tk_widgets import HairlineSeam, RoundedPanel, RoundedProgress, StatusPill
from .typography import FontBundle, font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale
from .win32_effects import freeze_widget_redraw


def _popup_scale(app: Any, widget: tk.Misc | None = None) -> float:
    raw = getattr(app, "_popup_scale", None)
    if isinstance(raw, (int, float)) and raw > 0:
        return float(raw)
    target = widget if widget is not None else (getattr(app, "popup", None) or getattr(app, "root", None))
    if target is not None:
        try:
            return float(dpi_scale(target))
        except (tk.TclError, AttributeError, TypeError, ValueError, RuntimeError):
            pass
    return 1.0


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
        self._bg_photo = pill_photo(
            w, h, fill=colors["metered_points_tint"], background=bg, master=self,
        )
        self._img_item = self.create_image(0, 0, image=self._bg_photo, anchor="nw")
        self._txt_item = self.create_text(
            w / 2, h / 2, text=text, font=font, fill=colors["metered_points"], anchor="center",
        )

    def set_theme(self, colors: Mapping[str, str]) -> None:
        if not self.winfo_exists():
            return
        bg = colors.get(self._bg_key, colors["card"])
        self.configure(bg=bg)
        self._bg_photo = pill_photo(
            self._w, self._h, fill=colors["metered_points_tint"], background=bg, master=self,
        )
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
    canvas._bg_photo = bg_photo
    canvas._font = font
    canvas.create_image(0, 0, image=bg_photo, anchor="nw")
    canvas.create_text(w / 2, h / 2, text=text, font=font, fill=fg, anchor="center")
    return canvas


def _pick_proxy_banner_account(metered_state: Any) -> Any:
    if metered_state is None:
        return None
    accounts = getattr(metered_state, "accounts", ())
    selector = getattr(metered_pres, "select_proxy_banner_account", None)
    if callable(selector):
        return selector(accounts)
    for acct in accounts:
        cfg = getattr(acct, "config", None)
        if cfg is not None and getattr(cfg, "enabled", True) and cfg.account_id not in LOCAL_LOG_ACCOUNT_IDS:
            return acct
    return None


def _render_kpi_row(app: Any, frame: ttk.Frame, kpis: tuple[Any, ...]) -> list[tuple[ttk.Label, ttk.Label, ttk.Label]]:
    kpi_row = ttk.Frame(frame)
    kpi_row.pack(fill="x", padx=app.px(7), pady=(0, app.px(8)))
    refs: list[tuple[ttk.Label, ttk.Label, ttk.Label]] = []
    for idx, kpi in enumerate(kpis):
        kpi_row.columnconfigure(idx, weight=1)
        card = RoundedPanel(
            kpi_row, radius=12, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(10, 8), shadow=False, outline_key="border",
        )
        card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else app.px(8), 0))
        t_lbl = ttk.Label(card.content, text=kpi.title, style="CardMicro.TLabel")
        t_lbl.pack(anchor="w")
        val_style = {
            "ok": "MetricKPIOk.TLabel",
            "warning": "MetricKPIWarning.TLabel",
            "error": "MetricKPIError.TLabel",
        }.get(kpi.tone, "MetricKPI.TLabel")
        v_lbl = ttk.Label(card.content, text=kpi.value, style=val_style)
        v_lbl.pack(anchor="w", pady=(app.px(2), app.px(1)))
        s_lbl = ttk.Label(card.content, text=kpi.subtitle, style="CardCaption.TLabel")
        s_lbl.pack(anchor="w")
        refs.append((t_lbl, v_lbl, s_lbl))
    return refs


def _update_kpi_row(refs: list[tuple[ttk.Label, ttk.Label, ttk.Label]], kpis: tuple[Any, ...]) -> None:
    for (t_lbl, v_lbl, s_lbl), kpi in zip(refs, kpis, strict=True):
        val_style = {
            "ok": "MetricKPIOk.TLabel",
            "warning": "MetricKPIWarning.TLabel",
            "error": "MetricKPIError.TLabel",
        }.get(kpi.tone, "MetricKPI.TLabel")
        t_lbl.configure(text=kpi.title)
        v_lbl.configure(text=kpi.value, style=val_style)
        s_lbl.configure(text=kpi.subtitle)


def _render_proxy_banner(app: Any, frame: ttk.Frame, vm: Any, metered_state: Any) -> RoundedPanel:
    banner_key = f"status_{vm.proxy_tone}_tint" if vm.proxy_tone in ("info", "ok", "error") else "well_inset"
    banner_bg = app.colors.get(banner_key, app.colors["card"])
    outline_key = {"info": "accent", "ok": "success", "error": "error"}.get(vm.proxy_tone, "border_subtle")
    banner = RoundedPanel(
        frame, radius=10, fill=banner_bg,
        outline=app.colors.get(outline_key, app.colors["border_subtle"]),
        background=app.colors["surface"],
        padding=(10, 8), fill_key=banner_key, bg_key="surface", shadow=False,
        outline_key=outline_key,
    )
    banner.pack(fill="x", padx=app.px(7), pady=(0, app.px(8)))
    fg_key = f"status_{vm.proxy_tone}_text" if vm.proxy_tone in ("info", "ok", "error") else "muted"
    banner_fg = app.colors.get(fg_key, app.colors["muted"])
    scale = _popup_scale(app, frame)
    bundle = make_font_bundle(app, frame)
    banner_lbl = tk.Label(
        banner.content, text=vm.proxy_banner,
        bg=banner_bg, fg=banner_fg,
        font=font_tuple(bundle, "caption_bold" if vm.proxy_tone == "error" else "caption", scale),
        wraplength=app.px(320), justify="left", anchor="w",
    )
    banner_lbl.pack(anchor="w", fill="x")
    orig_banner_set_theme = banner.set_theme

    def _retheme_banner(colors: Mapping[str, str], *, _orig=orig_banner_set_theme, _lbl=banner_lbl, _bk=banner_key, _fk=fg_key) -> None:
        _orig(colors)
        if _lbl.winfo_exists():
            _lbl.configure(
                bg=colors.get(_bk, colors["card"]),
                fg=colors.get(_fk, colors["muted"]),
            )

    banner.set_theme = _retheme_banner  # type: ignore[method-assign]
    banner_acct = _pick_proxy_banner_account(metered_state)
    if metered_state is not None and metered_state.proxy_running and banner_acct is not None:
        proxy_url = build_metered_proxy_url(metered_state.proxy_port, banner_acct)
        copy_strip = RoundedPanel(
            banner.content,
            radius=8,
            fill=app.colors["card"],
            outline=app.colors["border_subtle"],
            background=banner_bg,
            padding=(8, 6),
            fill_key="card",
            bg_key=banner_key,
            shadow=False,
            outline_key="border_subtle",
        )
        copy_strip.pack(fill="x", pady=(app.px(6), 0))
        ttk.Label(
            copy_strip.content,
            text=proxy_url,
            style="CardMono.TLabel",
            wraplength=app.px(304),
            justify="left",
        ).pack(anchor="w", fill="x")
        copy_bar = ttk.Frame(copy_strip.content, style="Card.TFrame")
        copy_bar.pack(fill="x", pady=(app.px(5), 0))
        CopyPillButton(
            copy_bar, "复制代理地址", proxy_url, style="CompactCardSecondary.TButton",
        ).pack(side="left", padx=(0, app.px(8)))
        token = getattr(metered_state, "proxy_token", None) or (
            app.metered_monitor.get_proxy_token()
            if hasattr(app, "metered_monitor") and app.metered_monitor is not None
            else None
        )
        if token:
            CopyPillButton(
                copy_bar, "复制代理令牌", token, style="CompactCardSecondary.TButton",
            ).pack(side="left")
    return banner


def _breakdown_bar_rows(model_rows: tuple[Any, ...]) -> list[Any]:
    if all(float(r.cost or 0) <= 0 for r in model_rows) and any(r.usage.total_tokens > 0 for r in model_rows):
        return [replace(r, cost=Decimal(max(0, r.usage.total_tokens))) for r in model_rows]
    return list(model_rows)


def _breakdown_bar_mode(model_rows: tuple[Any, ...]) -> Literal["cost", "tokens"]:
    if all(float(r.cost or 0) <= 0 for r in model_rows) and any(r.usage.total_tokens > 0 for r in model_rows):
        return "tokens"
    return "cost"


def _format_model_cost(mrow: Any) -> str:
    target = (
        replace(mrow, has_unpriced=True)
        if Decimal(mrow.cost or 0) <= 0 and mrow.usage.total_tokens > 0
        else mrow
    )
    return format_metered_model_row_meta(target, precise=True).split(" · ", 1)[-1]


def _render_account_breakdown(app: Any, acard: RoundedPanel, acct: Any, expanded: set[str]) -> dict[str, Any] | None:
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
        return {"btn": btn, "sbar": None, "rows": []}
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
    row_lbls: list[tuple[ttk.Label, ttk.Label]] = []
    icon_refs: list[Any] = []
    for mrow in acct.model_rows:
        m_row_f = ttk.Frame(well.content, style="Well.TFrame")
        m_row_f.pack(fill="x", pady=app.px(1))
        m_icon = make_brand_icon_label(
            m_row_f, model_brand_icon(mrow.model), max(10, app.px(12)),
            colors=app.colors, bg_key="well_inset",
        )
        if m_icon is not None:
            m_icon[0].pack(side="left", padx=(0, app.px(4)))
            icon_refs.append(m_icon[1])
        name_lbl = ttk.Label(m_row_f, text=format_model_display_name(mrow.model), style="Well.TLabel")
        name_lbl.pack(side="left")
        m_right = format_metered_model_row_meta(mrow, precise=True)
        val_lbl = ttk.Label(m_row_f, text=m_right, style="WellNumeric.TLabel")
        val_lbl.pack(side="right")
        row_lbls.append((name_lbl, val_lbl))
    return {"btn": btn, "sbar": sbar, "rows": row_lbls, "icon_refs": icon_refs}


def _account_card_shape(
    app: Any, acct: Any, expanded: set[str], *, scale: float | None = None
) -> tuple[Any, ...]:
    is_open = acct.account_id in expanded
    scale_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else _popup_scale(app)
    return (
        id(app.colors),
        round(scale_val, 3),
        acct.provider,
        bool(acct.balance_breakdown),
        tuple(acct.points_chips),
        acct.budget_ratio is not None,
        bool(acct.budget_text),
        bool(acct.error_text),
        bool(acct.model_rows),
        is_open,
        tuple(r.model for r in acct.model_rows) if is_open else (),
    )


def _render_account_card(
    app: Any,
    frame: ttk.Frame,
    acct: Any,
    expanded: set[str],
    prev_progress: dict[str, float],
    next_progress: dict[str, float],
) -> RoundedPanel:
    acard = RoundedPanel(
        frame, radius=14, fill=app.colors["card"],
        outline=None, background=app.colors["surface"],
        padding=(10, 8),
    )
    acard.pack(fill="x", pady=(0, app.px(6)))
    top = ttk.Frame(acard.content, style="Card.TFrame")
    top.pack(fill="x")
    scale = _popup_scale(app, frame)
    bundle = make_font_bundle(app, frame)
    card_icon_refs: list[Any] = []
    p_icon = make_brand_icon_label(
        top, metered_account_brand_icon(acct.provider, acct.account_id), max(12, app.px(16)),
        colors=app.colors, bg_key="card",
    )
    if p_icon is None and getattr(acct, "provider", None) == "openai_compatible":
        p_icon = make_generic_network_icon_label(
            top, max(13, app.px(16)), colors=app.colors, bg_key="card",
        )
    if p_icon is not None:
        p_icon[0].pack(side="left", padx=(0, app.px(6)))
        card_icon_refs.append(p_icon[1])
    title_lbl = ttk.Label(top, text=acct.title, style="Section.TLabel")
    title_lbl.pack(side="left")
    bal_lbl = ttk.Label(top, text=acct.balance_value, style="MetricKPI.TLabel")
    bal_lbl.pack(side="right")

    sub = ttk.Frame(acard.content, style="Card.TFrame")
    sub.pack(fill="x", pady=(app.px(2), 0))
    sub_lbl = ttk.Label(sub, text=f"{acct.provider_label} · {acct.source_badge}", style="CardCaption.TLabel")
    sub_lbl.pack(side="left")
    acct_pill = StatusPill(sub, app.colors, app.font_family, bg_key="card", height=18)
    acct_pill.set_status(acct.status_label, acct.status_tone)
    acct_pill.pack(side="right")

    bd_lbl = None
    if acct.balance_breakdown:
        bd_lbl = ttk.Label(acard.content, text=acct.balance_breakdown, style="CardCaption.TLabel")
        bd_lbl.pack(anchor="w", pady=(app.px(2), 0))
    if acct.points_chips:
        chips_row = ttk.Frame(acard.content, style="Card.TFrame")
        chips_row.pack(fill="x", pady=(app.px(4), 0))
        for chip_text in acct.points_chips:
            _create_points_chip(
                chips_row,
                chip_text,
                fill=app.colors["metered_points_tint"],
                fg=app.colors["metered_points"],
                bg=app.colors["card"],
                font_family=app.font_family,
                colors=app.colors,
                scale=scale,
                bundle=bundle,
            ).pack(side="left", padx=(0, app.px(5)))
    spend_parts = [acct.today_text, acct.month_text]
    if acct.cache_text:
        spend_parts.append(acct.cache_text)
    spend_lbl = ttk.Label(
        acard.content, text=" · ".join(spend_parts), style="CardSecondaryText.TLabel",
        wraplength=app.px(320),
    )
    spend_lbl.pack(anchor="w", pady=(app.px(4), 0))

    budget_lbl = None
    bar = None
    if acct.budget_ratio is not None:
        if acct.budget_text:
            budget_lbl = ttk.Label(acard.content, text=acct.budget_text, style="CardCaption.TLabel")
            budget_lbl.pack(anchor="w", pady=(app.px(2), 0))
        bar = RoundedProgress(
            acard.content,
            background=app.colors["card"],
            trough=app.colors["trough"],
            height=app.px(POPUP_BAR_HEIGHT),
        )
        bar.pack(fill="x", pady=(app.px(2), app.px(2)))
        bar_color = app.colors["warning"] if acct.budget_ratio >= 0.8 else app.colors["metered_official"]
        new_val = max(0.0, min(100.0, acct.budget_ratio * 100.0))
        prev_val = prev_progress.get(acct.account_id)
        if prev_val is not None:
            bar._has_value = True
            bar._animator.snap(prev_val)
            popup_visible = bool(
                getattr(app, "popup", None) is not None
                and app.popup.winfo_exists()
                and app.popup.winfo_viewable()
            )
            if (
                abs(new_val - prev_val) > 1e-6
                and not bar.winfo_viewable()
                and popup_visible
                and not motion_tk.prefers_reduced_motion()
            ):
                accent = app.colors["accent"]
                bar.set(prev_val, bar_color, accent, show_ticks=False)
                bar.value = new_val
                bar._deferred_set_after = None

                def _animate_now(
                    b: RoundedProgress = bar,
                    v: float = new_val,
                    col: str = bar_color,
                    acc: str = accent,
                ) -> None:
                    b._deferred_set_after = None
                    try:
                        if b.winfo_exists():
                            b.set(v, col, acc, show_ticks=False)
                    except tk.TclError:
                        pass

                def _cancel_deferred(event: tk.Event, b: RoundedProgress = bar) -> None:
                    if event.widget is not b:
                        return
                    after_id = getattr(b, "_deferred_set_after", None)
                    if after_id is not None:
                        b._deferred_set_after = None
                        try:
                            b.after_cancel(after_id)
                        except tk.TclError:
                            pass

                bar.bind("<Destroy>", _cancel_deferred, add=True)
                bar._deferred_set_after = bar.after_idle(_animate_now)
            else:
                bar.set(new_val, bar_color, app.colors["accent"], show_ticks=False)
        else:
            bar.set(new_val, bar_color, app.colors["accent"], show_ticks=False)
        next_progress[acct.account_id] = new_val

    err_lbl = None
    if acct.error_text:
        err_lbl = ttk.Label(
            acard.content, text=acct.error_text, style="CardError.TLabel",
            wraplength=app.px(320),
        )
        err_lbl.pack(anchor="w", pady=(app.px(2), 0))
    bd_refs = _render_account_breakdown(app, acard, acct, expanded)
    acard._metered_refs = {
        "shape": _account_card_shape(app, acct, expanded, scale=scale),
        "title_lbl": title_lbl,
        "bal_lbl": bal_lbl,
        "sub_lbl": sub_lbl,
        "acct_pill": acct_pill,
        "bd_lbl": bd_lbl,
        "spend_lbl": spend_lbl,
        "budget_lbl": budget_lbl,
        "bar": bar,
        "err_lbl": err_lbl,
        "breakdown": bd_refs,
        "icon_refs": card_icon_refs,
    }
    return acard


def _update_account_card(
    app: Any,
    acard: RoundedPanel,
    acct: Any,
    next_progress: dict[str, float],
) -> None:
    refs = acard._metered_refs
    refs["title_lbl"].configure(text=acct.title)
    refs["bal_lbl"].configure(text=acct.balance_value)
    refs["sub_lbl"].configure(text=f"{acct.provider_label} · {acct.source_badge}")
    refs["acct_pill"].set_status(acct.status_label, acct.status_tone)
    if refs["bd_lbl"] is not None and acct.balance_breakdown:
        refs["bd_lbl"].configure(text=acct.balance_breakdown)
    spend_parts = [acct.today_text, acct.month_text]
    if acct.cache_text:
        spend_parts.append(acct.cache_text)
    refs["spend_lbl"].configure(text=" · ".join(spend_parts))
    if refs["budget_lbl"] is not None and acct.budget_text:
        refs["budget_lbl"].configure(text=acct.budget_text)
    if refs["bar"] is not None and acct.budget_ratio is not None:
        bar_color = app.colors["warning"] if acct.budget_ratio >= 0.8 else app.colors["metered_official"]
        new_val = max(0.0, min(100.0, acct.budget_ratio * 100.0))
        refs["bar"].set(new_val, bar_color, app.colors["accent"], show_ticks=False)
        next_progress[acct.account_id] = new_val
    if refs["err_lbl"] is not None and acct.error_text:
        refs["err_lbl"].configure(text=acct.error_text)
    bd_refs = refs["breakdown"]
    if bd_refs is not None and acct.model_rows:
        if bd_refs["sbar"] is not None:
            bd_refs["btn"].configure(text=f"▾ 收起模型拆解 ({len(acct.model_rows)})")
            bd_refs["sbar"].set_rows(acct.model_rows, value_mode=_breakdown_bar_mode(acct.model_rows))
            for (name_lbl, val_lbl), mrow in zip(bd_refs["rows"], acct.model_rows, strict=True):
                name_lbl.configure(text=format_model_display_name(mrow.model))
                val_lbl.configure(text=format_metered_model_row_meta(mrow, precise=True))
        else:
            bd_refs["btn"].configure(text=f"▸ 按模型拆解 ({len(acct.model_rows)})")


def render_popup_metered_inner(app: Any, frame: ttk.Frame, *, focus_account_id: str | None = None) -> bool:
    metered_state = getattr(app, "_metered_state", None)
    vm = metered_details_view_model(metered_state)
    is_refreshing = bool(metered_state and metered_state.is_refreshing)
    expanded = getattr(app, "metered_expanded_accounts", set())
    focus_id = focus_account_id if focus_account_id is not None else getattr(app, "_focus_metered_account_id", None)
    if focus_id and isinstance(expanded, set):
        expanded.add(focus_id)
    if hasattr(app, "_focus_metered_account_id"):
        app._focus_metered_account_id = None
    banner_acct = _pick_proxy_banner_account(metered_state)
    banner_acct_id = banner_acct.config.account_id if banner_acct is not None else ""
    scale = _popup_scale(app, frame)
    scale_key = round(scale, 3)
    sig = (
        id(app.colors),
        scale_key,
        vm,
        bool(metered_state and metered_state.proxy_running),
        metered_state.proxy_port if metered_state else 0,
        metered_state.proxy_error if metered_state else "",
        is_refreshing,
        tuple(sorted(expanded)),
        banner_acct_id,
    )
    app.plan_label.configure(text="按量用量监控")
    if getattr(app, "header_status_pill", None) is not None:
        if metered_state and metered_state.proxy_error:
            app.header_status_pill.set_status("代理异常", "error")
            app.header_status_pill.set_pulsing(False)
        elif metered_state and metered_state.proxy_running:
            app.header_status_pill.set_status("实时计量", "info")
            app.header_status_pill.set_pulsing(True)
        elif vm.accounts:
            app.header_status_pill.set_status("按量正常", "ok")
            app.header_status_pill.set_pulsing(False)
        else:
            app.header_status_pill.set_status("未配置", "muted")
            app.header_status_pill.set_pulsing(False)
    app.header_status_label.pack_forget()
    if getattr(app, "status_banner", None) is not None:
        app.status_banner.pack_forget()
    err_panel = getattr(app, "error_details_panel", None)
    if err_panel is not None:
        err_panel.pack_forget()
    else:
        app.error_details.pack_forget()
    app.quota_frame.pack_forget()
    app.empty_frame.pack_forget()
    app.updated_label.configure(text="实时按量遥测" if vm.accounts else "尚未配置按量账号")
    if not vm.accounts:
        app.refresh_button.configure(text="配置按量 API", state="normal")
    else:
        app.refresh_button.configure(
            text="刷新中…" if is_refreshing else "立即刷新",
            state="disabled" if is_refreshing else "normal",
        )

    changed = sig != getattr(app, "_metered_render_sig", None) or not frame.winfo_children()
    if changed:
        app._metered_render_sig = sig
        prev_progress: dict[str, float] = getattr(app, "_metered_progress_values", {})
        next_progress: dict[str, float] = {}
        existing_cards: dict[str, RoundedPanel] = dict(getattr(app, "_metered_account_cards", {}))
        can_reconcile = bool(
            vm.accounts
            and getattr(app, "_metered_theme_id", None) == id(app.colors)
            and getattr(app, "_metered_scale_key", None) == scale_key
            and getattr(app, "_metered_kpi_refs", None)
            and len(getattr(app, "_metered_kpi_refs", ())) == len(vm.kpis)
            and getattr(app, "_metered_banner_panel", None) is not None
            and app._metered_banner_panel.winfo_exists()
            and getattr(app, "_metered_banner_sig", None) == (
                vm.proxy_banner,
                vm.proxy_tone,
                bool(metered_state and metered_state.proxy_running),
                metered_state.proxy_port if metered_state else 0,
                banner_acct_id,
            )
            and existing_cards
        )
        with freeze_widget_redraw(frame):
            if can_reconcile:
                _update_kpi_row(app._metered_kpi_refs, vm.kpis)
                next_cards: dict[str, RoundedPanel] = {}
                reordered = False
                for acct in vm.accounts:
                    shape = _account_card_shape(app, acct, expanded, scale=scale)
                    prev_card = existing_cards.get(acct.account_id)
                    if (
                        prev_card is not None
                        and prev_card.winfo_exists()
                        and getattr(prev_card, "_metered_refs", {}).get("shape") == shape
                    ):
                        _update_account_card(app, prev_card, acct, next_progress)
                        next_cards[acct.account_id] = prev_card
                    else:
                        if prev_card is not None and prev_card.winfo_exists():
                            prev_card.destroy()
                        next_cards[acct.account_id] = _render_account_card(
                            app, frame, acct, expanded, prev_progress, next_progress,
                        )
                        reordered = True
                for aid, old_card in existing_cards.items():
                    if aid not in next_cards and old_card.winfo_exists():
                        old_card.destroy()
                        reordered = True
                if reordered or list(next_cards) != list(existing_cards):
                    for card in next_cards.values():
                        card.pack_forget()
                    for card in next_cards.values():
                        card.pack(fill="x", pady=(0, app.px(6)))
                app._metered_account_cards = next_cards
            else:
                for child in frame.winfo_children():
                    child.destroy()
                app._metered_theme_id = id(app.colors)
                app._metered_scale_key = scale_key
                app._metered_kpi_refs = _render_kpi_row(app, frame, vm.kpis)
                app._metered_banner_panel = _render_proxy_banner(app, frame, vm, metered_state)
                app._metered_banner_sig = (
                    vm.proxy_banner,
                    vm.proxy_tone,
                    bool(metered_state and metered_state.proxy_running),
                    metered_state.proxy_port if metered_state else 0,
                    banner_acct_id,
                )
                next_cards = {}
                if not vm.accounts:
                    empty_card = RoundedPanel(
                        frame, radius=14, fill=app.colors["card"],
                        outline=app.colors["border"], background=app.colors["surface"],
                        padding=(12, 10),
                    )
                    empty_card.pack(fill="x")
                    ttk.Label(
                        empty_card.content, text="连接按量服务账号", style="EmptyTitle.TLabel",
                    ).pack(anchor="w")
                    ttk.Label(
                        empty_card.content, text=vm.empty_hint, style="CardMuted.TLabel",
                        wraplength=app.px(320), justify="left",
                    ).pack(anchor="w", pady=(app.px(4), 0))
                    ttk.Button(
                        empty_card.content, text="前往按量设置…", style="CardPrimary.TButton",
                        command=lambda: app.open_settings("metered"),
                    ).pack(anchor="w", pady=(app.px(8), 0))
                else:
                    for acct in vm.accounts:
                        next_cards[acct.account_id] = _render_account_card(
                            app, frame, acct, expanded, prev_progress, next_progress,
                        )
                app._metered_account_cards = next_cards
        app._metered_progress_values = next_progress

    agent_panel = getattr(app, "agent_panel", None)
    if agent_panel is not None and agent_panel.winfo_manager():
        frame.pack(fill="x", before=agent_panel)
    else:
        frame.pack(fill="x")
    app._render_popup_agents()
    return changed
