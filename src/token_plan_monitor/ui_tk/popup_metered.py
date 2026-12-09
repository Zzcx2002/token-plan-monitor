"""Pay-as-you-go (metered) overview section renderer for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Any

from ..core.appearance import POPUP_BAR_HEIGHT
from ..metered.presentation import format_money, format_tokens, metered_details_view_model
from . import motion as motion_tk
from .metered_views import CopyPillButton, StackedBreakdownBar
from .tk_surfaces import pill_photo
from .tk_widgets import RoundedPanel, RoundedProgress, StatusPill
from .win32_display import dpi_scale
from .win32_effects import freeze_widget_redraw


def _shared_chip_font(master: tk.Misc, font_family: str) -> tkfont.Font:
    host = master.winfo_toplevel()
    key = (font_family, 8, "bold")
    cache = getattr(host, "_shared_chip_fonts", None)
    if cache is None:
        cache = {}
        host._shared_chip_fonts = cache
    font = cache.get(key)
    if font is None:
        font = tkfont.Font(root=host, family=font_family, size=8, weight="bold")
        cache[key] = font
    return font


def _create_points_chip(
    master: tk.Misc,
    text: str,
    *,
    fill: str,
    fg: str,
    bg: str,
    font_family: str,
) -> tk.Canvas:
    """Render a rounded 3x supersampled pill chip for metered points."""
    scale = dpi_scale(master)
    font = _shared_chip_font(master, font_family)
    tw = font.measure(text) if text else 0
    h = max(16, round(18 * scale))
    w = max(h, tw + round(14 * scale))
    canvas = tk.Canvas(
        master,
        width=w,
        height=h,
        bg=bg,
        highlightthickness=0,
        borderwidth=0,
    )
    bg_photo = pill_photo(w, h, fill=fill, background=bg, master=canvas)
    canvas._bg_photo = bg_photo
    canvas._font = font
    canvas.create_image(0, 0, image=bg_photo, anchor="nw")
    canvas.create_text(w / 2, h / 2, text=text, font=font, fill=fg, anchor="center")
    return canvas


def _render_kpi_row(app: Any, frame: ttk.Frame, kpis: tuple[Any, ...]) -> None:
    kpi_row = ttk.Frame(frame)
    kpi_row.pack(fill="x", pady=(0, app.px(8)))
    for idx, kpi in enumerate(kpis):
        kpi_row.columnconfigure(idx, weight=1)
        card = RoundedPanel(
            kpi_row, radius=12, fill=app.colors["card"],
            outline=None, background=app.colors["surface"],
            padding=(8, 6),
        )
        card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else app.px(6), 0))
        ttk.Label(card.content, text=kpi.title, style="CardCaption.TLabel").pack(anchor="w")
        val_style = {
            "ok": "MetricKPIOk.TLabel",
            "warning": "MetricKPIWarning.TLabel",
            "error": "MetricKPIError.TLabel",
        }.get(kpi.tone, "MetricKPI.TLabel")
        ttk.Label(card.content, text=kpi.value, style=val_style).pack(anchor="w", pady=(app.px(2), app.px(1)))
        ttk.Label(card.content, text=kpi.subtitle, style="CardCaption.TLabel").pack(anchor="w")


def _render_proxy_banner(app: Any, frame: ttk.Frame, vm: Any, metered_state: Any) -> None:
    banner_key = f"status_{vm.proxy_tone}_tint" if vm.proxy_tone in ("info", "ok", "error") else "well_inset"
    banner_bg = app.colors.get(banner_key, app.colors["card"])
    banner = RoundedPanel(
        frame, radius=10, fill=banner_bg,
        outline=None, background=app.colors["surface"],
        padding=(10, 6), fill_key=banner_key, bg_key="surface", shadow=False,
    )
    banner.pack(fill="x", padx=7, pady=(0, app.px(8)))
    fg_key = f"status_{vm.proxy_tone}_text" if vm.proxy_tone in ("info", "ok", "error") else "muted"
    banner_fg = app.colors.get(fg_key, app.colors["muted"])
    tk.Label(
        banner.content, text=vm.proxy_banner,
        bg=banner_bg, fg=banner_fg,
        font=(app.font_family, 9, "bold" if vm.proxy_tone == "error" else "normal"),
        wraplength=app.px(320), justify="left", anchor="w",
    ).pack(anchor="w", fill="x")
    if metered_state is not None and metered_state.proxy_running:
        acct_id = metered_state.accounts[0].config.account_id if metered_state.accounts else "default"
        proxy_url = f"http://127.0.0.1:{metered_state.proxy_port}/p/{acct_id}"
        ttk.Label(
            banner.content,
            text=proxy_url,
            style="CardMono.TLabel",
            background=banner_bg,
            foreground=banner_fg,
            wraplength=app.px(320),
            justify="left",
        ).pack(anchor="w", fill="x", pady=(app.px(2), 0))
        copy_bar = tk.Frame(banner.content, bg=banner_bg, borderwidth=0, highlightthickness=0)
        copy_bar.pack(fill="x", pady=(app.px(4), 0))
        CopyPillButton(
            copy_bar, "复制代理地址", proxy_url, style="CardSecondary.TButton",
        ).pack(side="left", padx=(0, app.px(6)))
        token = app.metered_monitor.get_proxy_token() if hasattr(app, "metered_monitor") else None
        if token:
            CopyPillButton(
                copy_bar, "复制代理令牌", token, style="CardSecondary.TButton",
            ).pack(side="left")


def _render_account_breakdown(app: Any, acard: RoundedPanel, acct: Any, expanded: set[str]) -> None:
    if not acct.model_rows:
        return
    is_open = acct.account_id in expanded
    toggle_text = f"▾ 收起模型拆解 ({len(acct.model_rows)})" if is_open else f"▸ 按模型拆解 ({len(acct.model_rows)})"
    ttk.Button(
        acard.content, text=toggle_text, style="CardSecondary.TButton",
        command=lambda aid=acct.account_id: app.toggle_metered_account_expand(aid),
    ).pack(anchor="w", pady=(app.px(4), 0))
    if not is_open:
        return
    well = RoundedPanel(
        acard.content, radius=10,
        fill=app.colors.get("well_inset", app.colors["surface"]),
        background=app.colors["card"],
        padding=(8, 6), fill_key="well_inset", bg_key="card", shadow=False,
    )
    well.pack(fill="x", pady=(app.px(4), 0))
    sbar = StackedBreakdownBar(well.content, app.colors, app.font_family)
    sbar.pack(fill="x", pady=(0, app.px(6)))
    sbar.set_rows(acct.model_rows)
    for mrow in acct.model_rows[:5]:
        m_row_f = ttk.Frame(well.content, style="Well.TFrame")
        m_row_f.pack(fill="x", pady=app.px(1))
        ttk.Label(m_row_f, text=mrow.model, style="Well.TLabel").pack(side="left")
        m_right = f"{format_tokens(mrow.usage.total_tokens)} · {format_money(mrow.cost, mrow.currency)}"
        ttk.Label(m_row_f, text=m_right, style="WellMuted.TLabel").pack(side="right")


def _render_account_card(
    app: Any,
    frame: ttk.Frame,
    acct: Any,
    expanded: set[str],
    prev_progress: dict[str, float],
    next_progress: dict[str, float],
) -> None:
    acard = RoundedPanel(
        frame, radius=14, fill=app.colors["card"],
        outline=None, background=app.colors["surface"],
        padding=(10, 8),
    )
    acard.pack(fill="x", pady=(0, app.px(6)))
    top = ttk.Frame(acard.content, style="Card.TFrame")
    top.pack(fill="x")
    ttk.Label(top, text=acct.title, style="Section.TLabel").pack(side="left")
    ttk.Label(top, text=acct.balance_value, style="CardNumeric.TLabel").pack(side="right")

    sub = ttk.Frame(acard.content, style="Card.TFrame")
    sub.pack(fill="x", pady=(app.px(2), 0))
    ttk.Label(sub, text=f"{acct.provider_label} · {acct.source_badge}", style="CardMuted.TLabel").pack(side="left")
    acct_pill = StatusPill(sub, app.colors, app.font_family, bg_key="card", height=18)
    acct_pill.set_status(acct.status_label, acct.status_tone)
    acct_pill.pack(side="right")

    if acct.balance_breakdown:
        ttk.Label(acard.content, text=acct.balance_breakdown, style="CardCaption.TLabel").pack(anchor="w", pady=(app.px(2), 0))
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
            ).pack(side="left", padx=(0, app.px(5)))
    spend_parts = [acct.today_text, acct.month_text]
    if acct.cache_text:
        spend_parts.append(acct.cache_text)
    ttk.Label(
        acard.content, text=" · ".join(spend_parts), style="Card.TLabel",
        wraplength=app.px(320),
    ).pack(anchor="w", pady=(app.px(4), 0))

    if acct.budget_ratio is not None:
        if acct.budget_text:
            ttk.Label(acard.content, text=acct.budget_text, style="CardMuted.TLabel").pack(anchor="w", pady=(app.px(2), 0))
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

    if acct.error_text:
        ttk.Label(
            acard.content, text=acct.error_text, style="CardError.TLabel",
            wraplength=app.px(320),
        ).pack(anchor="w", pady=(app.px(2), 0))
    _render_account_breakdown(app, acard, acct, expanded)


def render_popup_metered_inner(app: Any, frame: ttk.Frame) -> None:
    metered_state = getattr(app, "_metered_state", None)
    vm = metered_details_view_model(metered_state)
    is_refreshing = bool(metered_state and metered_state.is_refreshing)
    expanded = getattr(app, "metered_expanded_accounts", set())
    sig = (
        id(app.colors),
        vm,
        bool(metered_state and metered_state.proxy_running),
        metered_state.proxy_port if metered_state else 0,
        metered_state.proxy_error if metered_state else "",
        is_refreshing,
        tuple(sorted(expanded)),
        metered_state.accounts[0].config.account_id if (metered_state and metered_state.accounts) else "",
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
    app.error_details.pack_forget()
    app.quota_frame.pack_forget()
    app.empty_frame.pack_forget()
    app.updated_label.configure(text="实时按量遥测" if vm.accounts else "尚未配置按量账号")
    app.refresh_button.configure(
        text="刷新中…" if is_refreshing else "立即刷新",
        state="disabled" if is_refreshing else "normal",
    )

    if sig != getattr(app, "_metered_render_sig", None) or not frame.winfo_children():
        app._metered_render_sig = sig
        with freeze_widget_redraw(frame):
            for child in frame.winfo_children():
                child.destroy()
            _render_kpi_row(app, frame, vm.kpis)
            _render_proxy_banner(app, frame, vm, metered_state)

            prev_progress: dict[str, float] = getattr(app, "_metered_progress_values", {})
            next_progress: dict[str, float] = {}
            if not vm.accounts:
                empty_card = RoundedPanel(
                    frame, radius=14, fill=app.colors["card"],
                    outline=app.colors["border"], background=app.colors["surface"],
                    padding=(12, 10),
                )
                empty_card.pack(fill="x")
                ttk.Label(
                    empty_card.content, text=vm.empty_hint, style="CardMuted.TLabel",
                    wraplength=app.px(320), justify="left",
                ).pack(anchor="w")
                ttk.Button(
                    empty_card.content, text="前往按量设置…", style="CardPrimary.TButton",
                    command=lambda: app.open_settings("metered"),
                ).pack(anchor="w", pady=(app.px(8), 0))
            else:
                for acct in vm.accounts:
                    _render_account_card(app, frame, acct, expanded, prev_progress, next_progress)
            app._metered_progress_values = next_progress

    agent_panel = getattr(app, "agent_panel", None)
    if agent_panel is not None and agent_panel.winfo_manager():
        frame.pack(fill="x", before=agent_panel)
    else:
        frame.pack(fill="x")
    app._render_popup_agents()
