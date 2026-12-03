"""Pay-as-you-go (metered) overview section renderer for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..core.appearance import POPUP_BAR_HEIGHT
from ..metered.presentation import format_money, format_tokens, metered_details_view_model
from .metered_views import CopyPillButton, StackedBreakdownBar
from .tk_widgets import RoundedPanel, RoundedProgress, StatusPill

POPUP_WIDTH = 440


def _render_kpi_row(app: Any, frame: ttk.Frame, kpis: tuple[Any, ...]) -> None:
    kpi_row = ttk.Frame(frame)
    kpi_row.pack(fill="x", pady=(0, app.px(8)))
    for idx, kpi in enumerate(kpis):
        kpi_row.columnconfigure(idx, weight=1)
        card = RoundedPanel(
            kpi_row, radius=12, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(8, 6),
        )
        card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else app.px(6), 0))
        ttk.Label(card.content, text=kpi.title, style="CardCaption.TLabel").pack(anchor="w")
        val_style = {
            "ok": "MetricKPIOk.TLabel",
            "warning": "MetricKPIWarning.TLabel",
            "error": "MetricKPIError.TLabel",
        }.get(kpi.tone, "MetricKPI.TLabel")
        ttk.Label(card.content, text=kpi.value, style=val_style).pack(anchor="w", pady=(2, 1))
        ttk.Label(card.content, text=kpi.subtitle, style="CardCaption.TLabel").pack(anchor="w")


def _render_proxy_banner(app: Any, frame: ttk.Frame, vm: Any, metered_state: Any) -> None:
    banner_key = f"status_{vm.proxy_tone}_tint" if vm.proxy_tone in ("info", "ok", "error") else "well_inset"
    banner_bg = app.colors.get(banner_key, app.colors["card"])
    banner = RoundedPanel(
        frame, radius=10, fill=banner_bg,
        outline=None, background=app.colors["surface"],
        padding=(10, 6), fill_key=banner_key, bg_key="surface", shadow=False,
    )
    banner.pack(fill="x", pady=(0, app.px(8)))
    fg_key = f"status_{vm.proxy_tone}_text" if vm.proxy_tone in ("info", "ok", "error") else "muted"
    tk.Label(
        banner.content, text=vm.proxy_banner,
        bg=banner_bg, fg=app.colors.get(fg_key, app.colors["muted"]),
        font=(app.font_family, 9, "bold" if vm.proxy_tone == "error" else "normal"),
        wraplength=app.px(POPUP_WIDTH - 80), justify="left", anchor="w",
    ).pack(anchor="w", fill="x")
    if metered_state is not None and metered_state.proxy_running:
        copy_bar = ttk.Frame(banner.content, style="Card.TFrame")
        copy_bar.pack(fill="x", pady=(app.px(4), 0))
        acct_id = metered_state.accounts[0].config.account_id if metered_state.accounts else "default"
        proxy_url = f"http://127.0.0.1:{metered_state.proxy_port}/p/{acct_id}"
        CopyPillButton(copy_bar, "复制代理地址", proxy_url).pack(side="left", padx=(0, app.px(6)))
        token = app.metered_monitor.get_proxy_token() if hasattr(app, "metered_monitor") else None
        if token:
            CopyPillButton(copy_bar, "复制代理令牌", token).pack(side="left")


def _render_account_breakdown(app: Any, acard: RoundedPanel, acct: Any, expanded: set[str]) -> None:
    if not acct.model_rows:
        return
    is_open = acct.account_id in expanded
    toggle_text = f"▾ 收起模型拆解 ({len(acct.model_rows)})" if is_open else f"▸ 按模型拆解 ({len(acct.model_rows)})"
    ttk.Button(
        acard.content, text=toggle_text, style="Secondary.TButton",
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
        m_row_f.pack(fill="x", pady=1)
        ttk.Label(m_row_f, text=mrow.model, style="Well.TLabel").pack(side="left")
        m_right = f"{format_tokens(mrow.usage.total_tokens)} · {format_money(mrow.cost, mrow.currency)}"
        ttk.Label(m_row_f, text=m_right, style="WellMuted.TLabel").pack(side="right")


def _render_account_card(app: Any, frame: ttk.Frame, acct: Any, expanded: set[str]) -> None:
    acard = RoundedPanel(
        frame, radius=14, fill=app.colors["card"],
        outline=app.colors["border"], background=app.colors["surface"],
        padding=(10, 8),
    )
    acard.pack(fill="x", pady=(0, app.px(6)))
    top = ttk.Frame(acard.content, style="Card.TFrame")
    top.pack(fill="x")
    ttk.Label(top, text=acct.title, style="Section.TLabel").pack(side="left")
    ttk.Label(top, text=acct.balance_value, style="Section.TLabel").pack(side="right")

    sub = ttk.Frame(acard.content, style="Card.TFrame")
    sub.pack(fill="x", pady=(app.px(2), 0))
    ttk.Label(sub, text=f"{acct.provider_label} · {acct.source_badge}", style="CardMuted.TLabel").pack(side="left")
    acct_pill = StatusPill(sub, app.colors, app.font_family, bg_key="card", height=18)
    acct_pill.set_status(acct.status_label, acct.status_tone)
    acct_pill.pack(side="right")

    if acct.balance_breakdown:
        ttk.Label(acard.content, text=acct.balance_breakdown, style="CardCaption.TLabel").pack(anchor="w", pady=(2, 0))
    if acct.points_chips:
        chips_row = ttk.Frame(acard.content, style="Card.TFrame")
        chips_row.pack(fill="x", pady=(app.px(4), 0))
        for chip_text in acct.points_chips:
            tk.Label(
                chips_row, text=chip_text,
                bg=app.colors["metered_points_tint"], fg=app.colors["metered_points"],
                font=(app.font_family, 8, "bold"), padx=app.px(6), pady=1,
            ).pack(side="left", padx=(0, app.px(5)))
    spend_parts = [acct.today_text, acct.month_text]
    if acct.cache_text:
        spend_parts.append(acct.cache_text)
    ttk.Label(
        acard.content, text=" · ".join(spend_parts), style="Card.TLabel",
        wraplength=app.px(POPUP_WIDTH - 90),
    ).pack(anchor="w", pady=(app.px(4), 0))

    if acct.budget_ratio is not None:
        if acct.budget_text:
            ttk.Label(acard.content, text=acct.budget_text, style="CardMuted.TLabel").pack(anchor="w", pady=(2, 0))
        bar = RoundedProgress(
            acard.content,
            background=app.colors["card"],
            trough=app.colors["trough"],
            height=app.px(POPUP_BAR_HEIGHT),
        )
        bar.pack(fill="x", pady=(2, 2))
        bar_color = app.colors["warning"] if acct.budget_ratio >= 0.8 else app.colors["metered_official"]
        bar.set(max(0.0, min(100.0, acct.budget_ratio * 100.0)), bar_color, app.colors["accent"], show_ticks=False)

    if acct.error_text:
        ttk.Label(
            acard.content, text=acct.error_text, style="CardError.TLabel",
            wraplength=app.px(POPUP_WIDTH - 90),
        ).pack(anchor="w", pady=(2, 0))
    _render_account_breakdown(app, acard, acct, expanded)


def render_popup_metered_inner(app: Any, frame: ttk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()
    metered_state = getattr(app, "_metered_state", None)
    vm = metered_details_view_model(metered_state)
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
    app.refresh_button.configure(text="立即刷新", state="normal")

    _render_kpi_row(app, frame, vm.kpis)
    _render_proxy_banner(app, frame, vm, metered_state)

    if not vm.accounts:
        empty_card = RoundedPanel(
            frame, radius=14, fill=app.colors["card"],
            outline=app.colors["border"], background=app.colors["surface"],
            padding=(12, 10),
        )
        empty_card.pack(fill="x")
        ttk.Label(
            empty_card.content, text=vm.empty_hint, style="CardMuted.TLabel",
            wraplength=app.px(POPUP_WIDTH - 90), justify="left",
        ).pack(anchor="w")
        ttk.Button(
            empty_card.content, text="前往按量设置…", style="Primary.TButton",
            command=lambda: app.open_settings("metered"),
        ).pack(anchor="w", pady=(app.px(8), 0))
    else:
        expanded = getattr(app, "metered_expanded_accounts", set())
        for acct in vm.accounts:
            _render_account_card(app, frame, acct, expanded)

    frame.pack(fill="x")
    app._render_popup_agents()
