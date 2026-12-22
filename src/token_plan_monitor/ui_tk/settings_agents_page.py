"""Agents settings tab builder and hook-installation handlers for SettingsDialog."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from tkinter import messagebox, ttk
from typing import Any

from ..agent.activity import (
    AGENT_CATALOG,
    AgentPreferences,
    format_custom_patterns,
    parse_custom_patterns,
)
from ..agent.hook_cli import default_hook_command
from ..agent.hook_install import (
    antigravity_hooks_path,
    apply_antigravity_hook_install,
    apply_claude_hook_install,
    claude_hooks_support_subagents,
    codex_hook_snippet,
    generic_hook_guide,
    inspect_antigravity_hooks,
    inspect_claude_hooks,
    plan_antigravity_hook_install,
    plan_claude_hook_install,
    remove_antigravity_hook_install,
    remove_claude_hook_install,
)
from ..core.agent_discovery_probe import AgentProbeStatus, probe_local_agents
from ..core.brand_icons import agent_brand_icon
from ..core.claude_code import ClaudeConfigError
from ..core.models import CacheError, QueryError
from .brand_icons import cached_brand_photo, is_dark_colors, make_brand_icon_label
from .metered_views import CopyPillButton
from .tk_collapsible import CollapsibleSection
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill


def build_agents_page(dialog: Any) -> None:
    app = dialog.app
    prefs = getattr(app, "agent_preferences", None) or app.storage.load_agent_preferences()

    carriers = dialog._panel("agents", "运行提示载体")
    dialog._agent_enabled_var = tk.BooleanVar(dialog.window, prefs.enabled)
    dialog._agent_card_var = tk.BooleanVar(dialog.window, prefs.show_on_card)
    dialog._agent_island_var = tk.BooleanVar(dialog.window, prefs.show_floating_island)
    dialog._agent_island_idle_var = tk.BooleanVar(dialog.window, prefs.island_show_idle)
    for row_idx, (text, var) in enumerate((
        ("启用本机 AI Agent 运行状态提示", dialog._agent_enabled_var),
        ("在桌面额度卡片内显示紧凑 Agent 状态条", dialog._agent_card_var),
        ("显示独立悬浮胶囊（有活跃 Agent 时浮现）", dialog._agent_island_var),
    ), start=1):
        ttk.Checkbutton(carriers, text=text, variable=var, style="Card.TCheckbutton").grid(
            row=row_idx,
            column=0,
            sticky="w",
            padx=0 if row_idx == 1 else (app.px(16), 0),
            pady=(app.px(2), app.px(2)),
        )

    dialog._agent_notify_complete_var = tk.BooleanVar(dialog.window, prefs.notify_on_complete)
    dialog._agent_notify_subagent_complete_var = tk.BooleanVar(
        dialog.window, prefs.notify_on_subagent_complete
    )
    dialog._agent_notify_approval_var = tk.BooleanVar(dialog.window, prefs.notify_on_approval)
    notif_count = sum(
        bool(v)
        for v in (
            prefs.notify_on_complete,
            prefs.notify_on_subagent_complete,
            prefs.notify_on_approval,
            prefs.island_show_idle,
        )
    )
    notif_summary = f"{notif_count} 项已开启 · 冷却 {prefs.notify_cooldown_seconds}s" if notif_count else "已关闭"
    notif_sec = CollapsibleSection(
        carriers, app.colors, app.font_family, "任务通知与载体进阶",
        summary=notif_summary, summary_tone="info" if notif_count else "default",
        section_key="agents:notif", state_store=getattr(dialog, "_section_expanded_state", None),
        scroll_body=getattr(dialog, "body", None), bg_key="card", px=app.px,
    )
    notif_sec.grid(row=4, column=0, sticky="ew", pady=(app.px(4), 0))
    ttk.Checkbutton(
        notif_sec.body, text="Agent 完成任务或结束长运行后发送通知",
        variable=dialog._agent_notify_complete_var, style="Card.TCheckbutton",
    ).grid(row=0, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    ttk.Checkbutton(
        notif_sec.body, text="子代理完成任务时也发送通知",
        variable=dialog._agent_notify_subagent_complete_var, style="Card.TCheckbutton",
    ).grid(row=1, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    ttk.Checkbutton(
        notif_sec.body, text="Agent 等待权限确认/审批时提醒",
        variable=dialog._agent_notify_approval_var, style="Card.TCheckbutton",
    ).grid(row=2, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    ttk.Checkbutton(
        notif_sec.body, text="待机时也保持显示悬浮胶囊",
        variable=dialog._agent_island_idle_var, style="Card.TCheckbutton",
    ).grid(row=3, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    HairlineSeam(notif_sec.body, app.colors).grid(row=4, column=0, sticky="ew", pady=(app.px(6), app.px(4)))
    dialog._entry(
        notif_sec.body, "agent_cooldown", "同类通知冷却时间",
        str(prefs.notify_cooldown_seconds), 5,
        style="Mono.TEntry",
        hint="秒，5–600",
    )
    notif_sec.register_fields(dialog, "agent_cooldown")
    dialog.agents_notif_section = notif_sec

    monitored = dialog._panel("agents", "监控的 Agent")
    grid_frame = ttk.Frame(monitored, style="Card.TFrame")
    grid_frame.grid(row=1, column=0, sticky="ew")
    grid_frame.columnconfigure(0, weight=1, uniform="agent_col")
    grid_frame.columnconfigure(1, weight=1, uniform="agent_col")
    dialog._agent_catalog_vars = {}
    icon_sz = max(13, app.px(16))
    dot_sz = max(6, app.px(6))
    dialog._agent_brand_photos = []
    brand_widgets: list[tuple[Any, str, str]] = []
    dot_widgets: list[tuple[tk.Canvas, int, bool]] = []
    badge_widgets: list[tuple[tk.Label, bool]] = []
    is_dark = is_dark_colors(app.colors)

    snap = getattr(app, "_agent_snapshot", None)
    active_ids = {
        s.agent_id
        for s in getattr(snap, "sessions", ())
        if getattr(s, "phase", "") in ("running", "waiting_approval")
    }
    extra_detected: set[str] = set()
    try:
        c_settings_path, _ = app.claude_ctrl.resolve_claude_paths()
        if inspect_claude_hooks(c_settings_path):
            extra_detected.add("claude_code")
    except Exception:
        pass
    try:
        if inspect_antigravity_hooks(antigravity_hooks_path()):
            extra_detected.add("antigravity")
    except Exception:
        pass
    probe_map = probe_local_agents(active_ids, extra_detected_ids=extra_detected)
    dialog._agent_probe_cache = probe_map

    card_bg = str(app.colors.get("card") or app.colors.get("surface") or "#ffffff")
    ok_dot_color = str(app.colors.get("status_ok_dot") or app.colors.get("success") or "#16a34a")
    muted_dot_color = str(app.colors.get("muted") or "#94a3b8")
    pill_bg = str(app.colors.get("well_inset") or app.colors.get("surface") or "#f1f5f9")
    pill_ok_fg = str(app.colors.get("status_ok_text") or app.colors.get("success") or "#15803d")
    pill_muted_fg = str(app.colors.get("muted") or "#64748b")

    def _populate_agent_grid(host: ttk.Frame, items: list[Any]) -> None:
        for idx, entry in enumerate(items):
            var = tk.BooleanVar(dialog.window, entry.agent_id in prefs.enabled_agents)
            dialog._agent_catalog_vars[entry.agent_id] = var
            status = probe_map.get(entry.agent_id, AgentProbeStatus(False, "进程", "未发现"))
            cell = ttk.Frame(host, style="Card.TFrame")
            cell.grid(
                row=idx // 2,
                column=idx % 2,
                sticky="ew",
                padx=(0, app.px(12)) if idx % 2 == 0 else (0, 0),
                pady=app.px(2),
            )
            dot = tk.Canvas(
                cell, width=dot_sz, height=dot_sz, bg=card_bg,
                highlightthickness=0, borderwidth=0,
            )
            oval_id = dot.create_oval(
                0, 0, dot_sz - 1, dot_sz - 1,
                fill=ok_dot_color if status.detected else muted_dot_color,
                outline="",
            )
            dot.pack(side="left", padx=(0, app.px(5)))
            dot_widgets.append((dot, oval_id, status.detected))

            icon_id = agent_brand_icon(entry.agent_id)
            photo = cached_brand_photo(
                host, icon_id, icon_sz, dark=is_dark, background=card_bg,
            )
            cb_kwargs: dict[str, Any] = {"image": photo, "compound": "left"} if photo is not None else {}
            cb = ttk.Checkbutton(
                cell,
                text=f" {entry.label}" if photo is not None else entry.label,
                variable=var,
                style="Card.TCheckbutton",
                **cb_kwargs,
            )
            cb.pack(side="left")
            if photo is not None and icon_id is not None:
                dialog._agent_brand_photos.append(photo)
                brand_widgets.append((cb, icon_id, "card"))

            badge_lbl = tk.Label(
                cell,
                text=status.badge,
                bg=pill_bg,
                fg=pill_ok_fg if status.detected else pill_muted_fg,
                font=(app.font_family, 8),
                padx=app.px(5),
                pady=app.px(1),
                borderwidth=0,
                highlightthickness=0,
            )
            badge_lbl.pack(side="right", padx=(app.px(4), 0))
            badge_widgets.append((badge_lbl, status.detected))

    # Build-time one-shot partition: active/enabled or locally detected agents stay in L1;
    # remaining agents go into L2-2 so checkboxes never jump across sections while editing.
    l1_entries = [
        e for e in AGENT_CATALOG
        if e.agent_id in prefs.enabled_agents
        or probe_map.get(e.agent_id, AgentProbeStatus(False, "进程", "未发现")).detected
    ]
    l1_ids = {e.agent_id for e in l1_entries}
    l2_entries = [e for e in AGENT_CATALOG if e.agent_id not in l1_ids]

    if l1_entries:
        _populate_agent_grid(grid_frame, l1_entries)
    else:
        ttk.Label(
            grid_frame,
            text="暂未启用或探测到本机 Agent，可展开下方扩展列表选择。",
            style="CardCaption.TLabel",
            wraplength=app.px(420),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(app.px(2), app.px(4)))

    ext_parts: list[str] = []
    if prefs.custom_agents:
        ext_parts.append(f"自定义 {len(prefs.custom_agents)} 项")
    if prefs.monitor_orca_sessions:
        ext_parts.append("Orca 已开启")
    ext_summary = " · ".join(ext_parts) if ext_parts else (f"其余 {len(l2_entries)} 项未启用" if l2_entries else "默认")
    ext_sec = CollapsibleSection(
        monitored, app.colors, app.font_family, "扩展 Agent、自定义进程与通用 Hook",
        summary=ext_summary, summary_tone="info" if ext_parts else "default",
        section_key="agents:extended", state_store=getattr(dialog, "_section_expanded_state", None),
        scroll_body=getattr(dialog, "body", None), bg_key="card", px=app.px,
    )
    ext_sec.grid(row=2, column=0, sticky="ew", pady=(app.px(6), 0))
    ext_row = 0
    if l2_entries:
        l2_grid = ttk.Frame(ext_sec.body, style="Card.TFrame")
        l2_grid.grid(row=ext_row, column=0, sticky="ew")
        l2_grid.columnconfigure(0, weight=1, uniform="agent_l2_col")
        l2_grid.columnconfigure(1, weight=1, uniform="agent_l2_col")
        _populate_agent_grid(l2_grid, l2_entries)
        ext_row += 1
        HairlineSeam(ext_sec.body, app.colors).grid(row=ext_row, column=0, sticky="ew", pady=(app.px(6), app.px(4)))
        ext_row += 1

    dialog._agent_orca_var = tk.BooleanVar(dialog.window, prefs.monitor_orca_sessions)
    orca_photo = cached_brand_photo(
        ext_sec.body, "orca", icon_sz, dark=is_dark, background=app.colors["card"],
    )
    orca_kw: dict[str, Any] = {"image": orca_photo, "compound": "left"} if orca_photo is not None else {}
    orca_cb = ttk.Checkbutton(
        ext_sec.body,
        text=" 监控 Orca 托管会话（工作区/Bot 识别与审批提醒）" if orca_photo is not None else "监控 Orca 托管会话（工作区/Bot 识别与审批提醒）",
        variable=dialog._agent_orca_var,
        style="Card.TCheckbutton",
        **orca_kw,
    )
    orca_cb.grid(row=ext_row, column=0, sticky="w", pady=(app.px(4), 0))
    if orca_photo is not None:
        dialog._agent_brand_photos.append(orca_photo)
        brand_widgets.append((orca_cb, "orca", "card"))
    ext_row += 1
    HairlineSeam(ext_sec.body, app.colors).grid(row=ext_row, column=0, sticky="ew", pady=(app.px(8), app.px(4)))
    ext_row += 1
    dialog._entry(
        ext_sec.body, "agent_custom", "自定义进程关键字",
        format_custom_patterns(prefs.custom_agents), ext_row,
        style="Mono.TEntry",
        hint="逗号分隔，例如 aider, goose",
    )
    ext_row += 4
    CopyPillButton(
        ext_sec.body,
        "复制 Codex / 通用 Hook 命令",
        _agent_hook_snippet(app),
        style="CompactCardSecondary.TButton",
        on_copied=lambda: dialog.show_form_message("已复制 Codex / 通用 Hook 命令到剪贴板", "ok"),
    ).grid(row=ext_row, column=0, sticky="w", pady=(app.px(8), 0))
    ext_sec.register_fields(dialog, "agent_custom")
    dialog.agents_extended_section = ext_sec

    hooks = dialog._panel(
        "agents",
        "Hook 精确状态接入",
        subtitle="可选；未安装时通过进程活跃度与本地日志识别",
    )
    well_bg = app.colors.get("well_inset", app.colors["surface"])
    well_border = app.colors.get("border_subtle", app.colors["border"])

    claude_well = RoundedPanel(
        hooks, radius=10, fill=well_bg, outline=well_border, outline_key="border_subtle",
        background=app.colors["card"], fill_key="well_inset", bg_key="card",
        shadow=False, padding=(12, 10),
    )
    claude_well.grid(row=1, column=0, sticky="ew", pady=(0, app.px(8)))
    cw = claude_well.content
    cw_hdr = ttk.Frame(cw, style="Well.TFrame")
    cw_hdr.pack(fill="x")
    cw_icon = make_brand_icon_label(
        cw_hdr, agent_brand_icon("claude_code"), icon_sz, colors=app.colors, bg_key="well_inset",
    )
    if cw_icon is not None:
        cw_icon[0].pack(side="left", padx=(0, app.px(6)))
        dialog._agent_brand_photos.append(cw_icon[1])
        brand_widgets.append((cw_icon[0], "claude_code", "well_inset"))
    ttk.Label(cw_hdr, text="Claude Code", style="WellSubhead.TLabel").pack(side="left")
    dialog._agent_hook_pill = StatusPill(cw_hdr, app.colors, app.font_family, bg_key="well_inset")
    dialog._agent_hook_pill.pack(side="right")
    dialog._agent_hook_status = ttk.Label(
        cw, text="", style="WellMono.TLabel", wraplength=app.px(400), justify="left",
    )
    dialog._agent_hook_status.pack(anchor="w", pady=(app.px(6), 0))

    btn_row = ttk.Frame(hooks, style="Card.TFrame")
    btn_row.grid(row=2, column=0, sticky="ew")
    dialog._agent_install_hook_btn = ttk.Button(
        btn_row, text="", style="CardSecondary.TButton", command=lambda: install_claude_hook(dialog)
    )
    dialog._agent_install_hook_btn.pack(side="left", padx=(0, app.px(8)))
    dialog._agent_remove_hook_btn = ttk.Button(
        btn_row, text="移除 Hook", style="CardDanger.TButton", command=lambda: remove_claude_hook(dialog)
    )
    dialog._agent_remove_hook_btn.pack(side="left")

    HairlineSeam(hooks, app.colors).grid(row=3, column=0, sticky="ew", pady=(app.px(10), app.px(10)))

    agy_well = RoundedPanel(
        hooks, radius=10, fill=well_bg, outline=well_border, outline_key="border_subtle",
        background=app.colors["card"], fill_key="well_inset", bg_key="card",
        shadow=False, padding=(12, 10),
    )
    agy_well.grid(row=4, column=0, sticky="ew", pady=(0, app.px(8)))
    aw = agy_well.content
    aw_hdr = ttk.Frame(aw, style="Well.TFrame")
    aw_hdr.pack(fill="x")
    aw_icon = make_brand_icon_label(
        aw_hdr, agent_brand_icon("antigravity"), icon_sz, colors=app.colors, bg_key="well_inset",
    )
    if aw_icon is not None:
        aw_icon[0].pack(side="left", padx=(0, app.px(6)))
        dialog._agent_brand_photos.append(aw_icon[1])
        brand_widgets.append((aw_icon[0], "antigravity", "well_inset"))
    ttk.Label(aw_hdr, text="Antigravity", style="WellSubhead.TLabel").pack(side="left")
    dialog.agy_hook_pill = StatusPill(aw_hdr, app.colors, app.font_family, bg_key="well_inset")
    dialog.agy_hook_pill.pack(side="right")
    dialog.agy_hook_status = ttk.Label(
        aw, text="", style="WellMono.TLabel", wraplength=app.px(400), justify="left",
    )
    dialog.agy_hook_status.pack(anchor="w", pady=(app.px(6), 0))

    agy_row = ttk.Frame(hooks, style="Card.TFrame")
    agy_row.grid(row=5, column=0, sticky="ew")
    dialog.agy_install_hook_btn = ttk.Button(
        agy_row, text="", style="CardSecondary.TButton", command=lambda: install_antigravity_hook(dialog)
    )
    dialog.agy_install_hook_btn.pack(side="left", padx=(0, app.px(8)))
    dialog.agy_remove_hook_btn = ttk.Button(
        agy_row, text="移除 Antigravity Hook", style="CardDanger.TButton", command=lambda: remove_antigravity_hook(dialog)
    )
    dialog.agy_remove_hook_btn.pack(side="left")
    ttk.Label(
        hooks,
        text="注：Codex、MiMo Code、OpenCode、Hermes、Trae、Qoder、OpenClaw 等通过本地日志或数据库免 Hook 自动识别，无需额外配置。",
        style="CardCaption.TLabel",
        wraplength=app.px(440),
        justify="left",
    ).grid(row=6, column=0, sticky="w", pady=(app.px(8), 0))

    def _retheme_agent_icons(colors: Mapping[str, str]) -> None:
        dark_now = is_dark_colors(colors)
        next_card_bg = str(colors.get("card") or colors.get("surface") or "#ffffff")
        next_ok_dot = str(colors.get("status_ok_dot") or colors.get("success") or "#16a34a")
        next_muted_dot = str(colors.get("muted") or "#94a3b8")
        next_pill_bg = str(colors.get("well_inset") or colors.get("surface") or "#f1f5f9")
        next_ok_fg = str(colors.get("status_ok_text") or colors.get("success") or "#15803d")
        next_muted_fg = str(colors.get("muted") or "#64748b")
        for dot_cv, oval_id, detected in dot_widgets:
            if dot_cv.winfo_exists():
                dot_cv.configure(bg=next_card_bg)
                dot_cv.itemconfigure(oval_id, fill=next_ok_dot if detected else next_muted_dot)
        for badge_lbl, detected in badge_widgets:
            if badge_lbl.winfo_exists():
                badge_lbl.configure(bg=next_pill_bg, fg=next_ok_fg if detected else next_muted_fg)
        next_photos: list[Any] = []
        for widget, icon_id, bg_key in brand_widgets:
            if not widget.winfo_exists():
                continue
            bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
            next_photo = cached_brand_photo(widget, icon_id, icon_sz, dark=dark_now, background=bg)
            if next_photo is None:
                continue
            next_photos.append(next_photo)
            if isinstance(widget, tk.Label):
                widget.configure(image=next_photo, bg=bg)
            else:
                widget.configure(image=next_photo)
        dialog._agent_brand_photos = next_photos

    grid_frame.set_theme = _retheme_agent_icons  # type: ignore[attr-defined]
    refresh_agent_hook_status(dialog)


def _agent_hook_snippet(app: Any) -> str:
    agent_mon = getattr(app, "agent_monitor", None)
    state_dir = getattr(agent_mon, "state_dir", None)
    return f"{codex_hook_snippet()}\n\n# 通用 CLI 接入指南:\n{generic_hook_guide(state_dir)}"


def install_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.claude_ctrl.resolve_claude_paths()
    command = default_hook_command("claude_code")
    if not dialog.app.claude_ctrl.confirm_claude_write(plan_claude_hook_install(settings_path, command)):
        return
    try:
        apply_claude_hook_install(settings_path, command)
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    dialog.show_form_message("已安装 Claude Code 状态 Hook（主代理 + Subagent 追踪）", "ok")


def remove_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.claude_ctrl.resolve_claude_paths()
    try:
        remove_claude_hook_install(settings_path)
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    dialog.show_form_message("已移除 Claude Code 状态 Hook", "ok")


def copy_agent_hook(dialog: Any) -> None:
    snippet = _agent_hook_snippet(dialog.app)
    dialog.window.clipboard_clear()
    dialog.window.clipboard_append(snippet)
    dialog.show_form_message("已复制 Codex / 通用 Hook 命令到剪贴板", "ok")


def refresh_agent_hook_status(dialog: Any) -> None:
    settings_path, _ = dialog.app.claude_ctrl.resolve_claude_paths()
    installed = inspect_claude_hooks(settings_path)
    sub_ready = installed and claude_hooks_support_subagents(settings_path)
    if getattr(dialog, "_agent_hook_pill", None) is not None:
        if sub_ready:
            dialog._agent_hook_pill.set_status("已安装 · 含 Subagent", "ok")
        elif installed:
            dialog._agent_hook_pill.set_status("旧版（可升级）", "warning")
        else:
            dialog._agent_hook_pill.set_status("未安装", "muted")
    if getattr(dialog, "_agent_hook_status", None) is not None:
        dialog._agent_hook_status.configure(text=str(settings_path))
    if getattr(dialog, "_agent_install_hook_btn", None) is not None:
        btn_txt = "重装 Hook" if sub_ready else ("升级 Hook" if installed else "安装 Claude Code Hook")
        dialog._agent_install_hook_btn.configure(
            text=btn_txt,
            style="CardPrimary.TButton" if not installed else "CardSecondary.TButton",
        )
    if getattr(dialog, "_agent_remove_hook_btn", None) is not None:
        dialog._agent_remove_hook_btn.configure(state="normal" if installed else "disabled")

    agy_path = antigravity_hooks_path()
    agy_installed = inspect_antigravity_hooks(agy_path)
    if getattr(dialog, "agy_hook_pill", None) is not None:
        dialog.agy_hook_pill.set_status("已安装" if agy_installed else "未安装", "ok" if agy_installed else "muted")
    if getattr(dialog, "agy_hook_status", None) is not None:
        dialog.agy_hook_status.configure(text=str(agy_path))
    if getattr(dialog, "agy_install_hook_btn", None) is not None:
        dialog.agy_install_hook_btn.configure(
            text="重装 Antigravity Hook" if agy_installed else "安装 Antigravity Hook",
            style="CardPrimary.TButton" if not agy_installed else "CardSecondary.TButton",
        )
    if getattr(dialog, "agy_remove_hook_btn", None) is not None:
        dialog.agy_remove_hook_btn.configure(state="normal" if agy_installed else "disabled")


def _confirm_antigravity_write(dialog: Any, lines: list[str]) -> bool:
    override = getattr(dialog.app, "_confirm_override", None)
    if override is not None:
        return bool(override(lines)) if callable(override) else bool(override)
    parent = dialog.window or getattr(dialog.app, "settings_window", None) or dialog.app.root
    return messagebox.askyesno("写入 Antigravity Hook 配置？", "\n".join(lines), parent=parent)


def install_antigravity_hook(dialog: Any) -> None:
    agy_path = antigravity_hooks_path()
    command = default_hook_command("antigravity")
    if not _confirm_antigravity_write(dialog, plan_antigravity_hook_install(agy_path, command)):
        return
    try:
        apply_antigravity_hook_install(agy_path, command)
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    dialog.show_form_message("已安装 Antigravity 状态 Hook", "ok")


def remove_antigravity_hook(dialog: Any) -> None:
    agy_path = antigravity_hooks_path()
    try:
        remove_antigravity_hook_install(agy_path)
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    dialog.show_form_message("已移除 Antigravity 状态 Hook", "ok")


def save_agents_page(dialog: Any) -> None:
    app = dialog.app
    dialog._clear_errors(("agent_custom", "agent_cooldown"))
    raw_cooldown = dialog.entries["agent_cooldown"].get().strip() if "agent_cooldown" in dialog.entries else ""
    cooldown: int | None = None
    if raw_cooldown:
        try:
            parsed = int(raw_cooldown)
        except ValueError:
            dialog._show_validation_error("通知冷却时间必须是 5–600 之间的整数秒", "agent_cooldown")
            return
        if not 5 <= parsed <= 600:
            dialog._show_validation_error("通知冷却时间必须在 5–600 秒之间", "agent_cooldown")
            return
        cooldown = parsed
    try:
        custom_specs = parse_custom_patterns(dialog.entries["agent_custom"].get())
        enabled_agents = tuple(
            entry.agent_id for entry in AGENT_CATALOG
            if dialog.agent_catalog_vars[entry.agent_id].get()
        )
        current = getattr(app, "agent_preferences", None) or app.storage.load_agent_preferences()
        prefs = AgentPreferences(
            enabled=dialog.agent_enabled_var.get(),
            show_on_card=dialog.agent_card_var.get(),
            show_floating_island=dialog.agent_island_var.get(),
            island_show_idle=dialog.agent_island_idle_var.get(),
            island_x=current.island_x,
            island_y=current.island_y,
            notify_on_complete=dialog.agent_notify_complete_var.get(),
            notify_on_subagent_complete=dialog.agent_notify_subagent_complete_var.get(),
            notify_on_approval=dialog.agent_notify_approval_var.get(),
            notify_cooldown_seconds=current.notify_cooldown_seconds if cooldown is None else cooldown,
            enabled_agents=enabled_agents,
            custom_agents=custom_specs,
            monitor_orca_sessions=(
                bool(dialog.agent_orca_var.get())
                if getattr(dialog, "agent_orca_var", None) is not None
                else current.monitor_orca_sessions
            ),
        )
        app.storage.save_agent_preferences(prefs)
        app.agent_preferences = prefs
        app.agent_monitor.update_preferences(prefs)
        app._render_agents(app._agent_snapshot)
    except ValueError as exc:
        dialog._show_validation_error(str(exc), "agent_custom")
        return
    except QueryError as exc:
        dialog.show_form_message(exc.message)
        return
    dialog.show_form_message("Agent 监控配置已保存", "ok")
