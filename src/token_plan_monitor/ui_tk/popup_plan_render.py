"""Plan overview rendering, empty-panel creation, and primary quota CTA helpers for PopupController."""
from __future__ import annotations

from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.brand_icons import provider_brand_icon
from ..core.models import MonitorViewState, is_keyless_auth_mode
from ..core.plan_presentation import (
    latest_plan_updated_text,
    plan_aggregate_status_meta,
    plan_display_title,
    resolved_plan_status,
)
from ..core.presentation import display_remaining
from ..providers import get_provider
from .brand_icons import set_ttk_label_brand_icon
from .popup_plans import clear_all_plans_overview, render_all_plans_overview, render_plan_switcher
from .popup_quota import layout_ring_grid
from .tk_widgets import RoundedPanel


def create_empty_panel(ui: Any, parent: ttk.Frame, *, popup_width: int) -> None:
    panel = RoundedPanel(
        parent,
        radius=14,
        fill=ui.colors["card"],
        outline=None,
        background=ui.colors["surface"],
        padding=(12, 8),
    )
    ui.empty_frame = panel
    frame = panel.content
    ui.empty_title_label = ttk.Label(
        frame,
        text="尚未配置用量查询",
        style="EmptyTitle.TLabel",
    )
    ui.empty_title_label.pack(anchor="w")
    ui.empty_text_label = ttk.Label(
        frame, text="", style="CardMuted.TLabel",
        wraplength=ui.px(popup_width - 112), justify="left",
    )
    ui.empty_text_label.pack(anchor="w", fill="x", pady=(ui.px(7), ui.px(14)))


def quota_action(ui: Any) -> None:
    if getattr(ui, "view_mode", "plan") == "metered":
        m_state = getattr(ui, "_metered_state", None)
        if not (m_state is not None and getattr(m_state, "accounts", ())):
            ui.open_settings("metered")
            return
        if getattr(ui, "metered_monitor", None) is not None:
            ui.metered_monitor.request_refresh()
        return
    multi = getattr(ui, "_multi_state", None)
    overview_mode = getattr(
        ui, "_overview_mode",
        multi.overview_mode if multi is not None else "single",
    )
    if multi is not None and multi.has_multiple and overview_mode == "all":
        if any(it.status != "unconfigured" for it in multi.items):
            ui._request_refresh()
        else:
            ui.open_settings("account")
        return
    if ui._display.command == "check-credentials":
        ui.open_settings("account")
    else:
        ui._request_refresh()


def render_empty_state(ui: Any, state: MonitorViewState) -> None:
    if state.status == "unconfigured":
        spec = get_provider(state.provider)
        title = "连接服务商账号"
        if is_keyless_auth_mode(spec.auth_mode):
            text = (
                "确保 Codex CLI 已登录，或点击下方「立即刷新」重新探测。"
                if spec.auth_mode == "local_cli"
                else f"确保 {state.provider_label} 本地客户端已运行并登录，或点击下方「立即刷新」重新探测。"
            )
        elif spec.auth_mode == "api_key":
            text = f"添加{state.provider_label}的 Token Plan API Key 后即可查看套餐余量。"
        else:
            text = f"添加{state.provider_label}账号的 AK/SK 后即可查看套餐余量。"
    elif state.status == "error":
        title = "暂时无法获取用量"
        text = "可使用下方操作恢复查询。"
    elif state.is_refreshing:
        title = "正在查询套餐余量"
        text = "查询成功后会在这里显示服务商提供的周期。"
    else:
        title = "尚无套餐余量记录"
        text = "可立即刷新查询。"
    ui.empty_title_label.config(text=title)
    ui.empty_text_label.config(text=text)


def render_popup_plan(
    ctrl: Any,
    *,
    plan_switcher: Any = render_plan_switcher,
    all_plans_overview: Any = render_all_plans_overview,
) -> None:
    ui = ctrl._ui
    ctrl._sync_footer_cta_style()
    state, display = ui._state, ui._display
    multi_state = getattr(ui, "_multi_state", None)
    overview_mode = getattr(
        ui, "_overview_mode",
        multi_state.overview_mode if multi_state is not None else "single",
    )
    plan_switcher(
        ui,
        multi_state,
        overview_mode,
        ui.set_overview_plan_mode,
        lambda tid: ui.select_plan_target(tid, switch_overview_to_single=True),
    )
    all_frame = getattr(ui, "all_plans_frame", None)
    agent_panel = getattr(ui, "agent_panel", None)
    if multi_state is not None and multi_state.has_multiple and overview_mode == "all" and all_frame is not None:
        if getattr(ui, "plan_hookup_button", None) is not None:
            ui.plan_hookup_button.pack_forget()
        ui.quota_frame.pack_forget()
        ui.empty_frame.pack_forget()
        if getattr(ui, "status_banner", None) is not None:
            ui.status_banner.pack_forget()
        (getattr(ui, "error_details_panel", None) or ui.error_details).pack_forget()
        ui._visible_quota_kinds = None
        ui_colors = getattr(ui, "colors", None)
        px_fn = getattr(ui, "px", None)
        icon_sz = max(14, px_fn(18)) if callable(px_fn) else 18
        set_ttk_label_brand_icon(ui.plan_label, None, icon_sz, colors=ui_colors)
        ui.plan_label.config(text="全部套餐余量")
        now = datetime.now(UTC)
        pill_text, pill_tone = plan_aggregate_status_meta(multi_state, now=now)
        if getattr(ui, "header_status_pill", None) is not None:
            ui.header_status_pill.set_status(pill_text, pill_tone)
            ui.header_status_pill.set_pulsing(pill_tone == "info")
        ui.header_status_label.pack_forget()
        # One pass over all plans; never reuse the active plan's older timestamp.
        ui.updated_label.config(text=latest_plan_updated_text(multi_state))
        any_cfg = any(it.status != "unconfigured" for it in multi_state.items)
        ui.refresh_button.config(
            text="刷新中…" if multi_state.is_refreshing else ("立即刷新" if any_cfg else "连接账号"),
            state="disabled" if multi_state.is_refreshing else "normal",
        )
        all_plans_overview(
            ui,
            multi_state,
            now,
            quota_style=ui.quota_style,
            on_focus_plan=lambda tid: ui.select_plan_target(tid, switch_overview_to_single=True),
        )
        if agent_panel is not None and agent_panel.winfo_manager():
            all_frame.pack(before=agent_panel, fill="x")
        else:
            all_frame.pack(fill="x")
        return
    if all_frame is not None and (all_frame.winfo_manager() or all_frame.winfo_children()):
        all_frame.pack_forget()
        clear_all_plans_overview(ui)
    ui_colors = getattr(ui, "colors", None)
    px_fn = getattr(ui, "px", None)
    icon_sz = max(14, px_fn(18)) if callable(px_fn) else 18
    set_ttk_label_brand_icon(
        ui.plan_label,
        provider_brand_icon(state.provider),
        icon_sz,
        colors=ui_colors,
    )
    ui.plan_label.config(text=plan_display_title(state))
    if getattr(ui, "header_status_pill", None) is not None:
        pill_text, pill_tone = resolved_plan_status(state, display)
        ui.header_status_pill.set_status(pill_text, pill_tone)
        ui.header_status_pill.set_pulsing(pill_tone == "info")
    if (hbtn := getattr(ui, "plan_hookup_button", None)) is not None:
        if get_provider(state.provider).supports_claude_hookup:
            if not hbtn.winfo_manager():
                hbtn.pack(side="right", anchor="e", padx=(0, ui.px(6)))
        elif hbtn.winfo_manager():
            hbtn.pack_forget()
    ui.header_status_label.pack_forget()
    if state.error:
        reason = " ".join(state.error.split())
        if state.status == "error":
            banner_key, outline_key, fg_key = "status_error_tint", "error", "status_error_text"
        elif state.status == "warning":
            banner_key, outline_key, fg_key = "status_warning_tint", "warning", "status_warning_text"
        else:
            banner_key, outline_key, fg_key = "status_warning_tint", "border_subtle", "status_warning_text"
        banner_fg = ui.colors.get(fg_key, ui.colors["error"])
        if getattr(ui, "status_banner", None) is not None:
            banner_fill = ui.colors.get(banner_key, ui.colors["surface"])
            if (
                ui.status_banner._fill_key != banner_key
                or ui.status_banner._outline_key != outline_key
                or ui.status_banner.fill != banner_fill
            ):
                ui.status_banner._fill_key = banner_key
                ui.status_banner._outline_key = outline_key
                ui.status_banner.set_theme(ui.colors)
            ui.status_label.configure(text=reason, foreground=banner_fg, background=banner_fill)
            ui.status_banner.pack(
                before=ui.content_frame, fill="x", padx=ui.px(7), pady=(ui.px(6), 0)
            )
            (getattr(ui, "error_details_panel", None) or ui.error_details).pack_forget()
        else:
            status_style = {"error": "Error.TLabel", "warning": "Warning.TLabel"}.get(display.tone, "Muted.TLabel")
            if ui.quota_style == "ring":
                status_style = "RingDetail." + status_style
            ui.error_details.configure(text=reason, style=status_style)
            err_panel = getattr(ui, "error_details_panel", None)
            if err_panel is not None:
                ui.error_details.configure(
                    background=ui.colors.get("well_inset", ui.colors["surface"])
                )
                err_panel.pack(fill="x", padx=ui.px(7), pady=(ui.px(6), 0))
            else:
                ui.error_details.pack(fill="x", pady=(ui.px(8), 0))
    else:
        if getattr(ui, "status_banner", None) is not None:
            ui.status_banner.pack_forget()
        (getattr(ui, "error_details_panel", None) or ui.error_details).pack_forget()
    ui.updated_label.config(text=display.updated)
    ui.refresh_button.config(text=display.action, state="normal" if display.action_enabled else "disabled")
    unit = get_provider(state.provider).unit_label
    use_rings = ui.quota_style == "ring"
    lowest_kind = (
        min(display.readings, key=lambda r: display_remaining(r.window)).kind
        if len(display.readings) > 1 else None
    )
    for reading in display.readings:
        ctrl._render_window(ui.rows[reading.kind], reading, unit, is_lowest=(reading.kind == lowest_kind))
    kinds = tuple(reading.kind for reading in display.readings)
    if not kinds:
        ctrl._render_empty_state(state)
    if kinds != ui._visible_quota_kinds:
        ui._visible_quota_kinds = kinds
        if kinds:
            ui.empty_frame.pack_forget()
            if agent_panel is not None and agent_panel.winfo_manager():
                ui.quota_frame.pack(before=agent_panel, fill="x")
            else:
                ui.quota_frame.pack(fill="x")
            for seam in getattr(ui, "row_seams", {}).values():
                seam.pack_forget()
            for _kind, row in ui.rows.items():
                row["frame"].pack_forget()
                row["ring_tile"].grid_forget()
            if use_rings:
                ui.ring_grid_frame.pack(fill="x")
                for idx, kind in enumerate(kinds):
                    ui.ring_grid_frame.columnconfigure(idx, weight=1, uniform="ring")
                    ui.rows[kind]["ring_tile"].grid(
                        row=0, column=idx, sticky="nsew",
                        padx=(0 if idx == 0 else ui.px(8), 0),
                    )
                for col in range(len(kinds), len(ui.rows)):
                    ui.ring_grid_frame.columnconfigure(col, weight=0, uniform="")
                grid_w = ui.ring_grid_frame.winfo_width()
                if grid_w > 1:
                    layout_ring_grid(ui, grid_w)
            else:
                ui.ring_grid_frame.pack_forget()
                for idx, kind in enumerate(kinds):
                    if idx > 0 and kind in getattr(ui, "row_seams", {}):
                        ui.row_seams[kind].pack(fill="x", padx=ui.px(12), pady=ui.px(2))
                    ui.rows[kind]["frame"].pack(fill="x")
        else:
            ui.quota_frame.pack_forget()
            if agent_panel is not None and agent_panel.winfo_manager():
                ui.empty_frame.pack(before=agent_panel, fill="x")
            else:
                ui.empty_frame.pack(fill="x")
