"""Agents settings tab builder and hook-installation handlers for SettingsDialog."""
from __future__ import annotations

import tkinter as tk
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
from ..core.claude_code import ClaudeConfigError
from ..core.models import CacheError, QueryError
from .metered_views import CopyPillButton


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
        ("待机时也保持显示悬浮胶囊", dialog._agent_island_idle_var),
    ), start=1):
        ttk.Checkbutton(carriers, text=text, variable=var, style="Card.TCheckbutton").grid(
            row=row_idx, column=0, sticky="w", pady=(app.px(2), app.px(2))
        )

    notif = dialog._panel("agents", "任务状态通知")
    dialog._agent_notify_complete_var = tk.BooleanVar(dialog.window, prefs.notify_on_complete)
    dialog._agent_notify_subagent_complete_var = tk.BooleanVar(
        dialog.window, prefs.notify_on_subagent_complete
    )
    dialog._agent_notify_approval_var = tk.BooleanVar(dialog.window, prefs.notify_on_approval)
    ttk.Checkbutton(
        notif, text="Agent 完成任务或结束长运行后发送通知",
        variable=dialog._agent_notify_complete_var, style="Card.TCheckbutton",
    ).grid(row=1, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    ttk.Checkbutton(
        notif, text="子代理完成任务时也发送通知",
        variable=dialog._agent_notify_subagent_complete_var, style="Card.TCheckbutton",
    ).grid(row=2, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    ttk.Checkbutton(
        notif, text="Agent 等待权限确认/审批时提醒",
        variable=dialog._agent_notify_approval_var, style="Card.TCheckbutton",
    ).grid(row=3, column=0, sticky="w", pady=(app.px(2), app.px(2)))
    dialog._entry(
        notif, "agent_cooldown", "同类通知冷却时间（秒，5–600）",
        str(prefs.notify_cooldown_seconds), 4,
    )

    monitored = dialog._panel("agents", "监控的 Agent")
    grid_frame = ttk.Frame(monitored, style="Card.TFrame")
    grid_frame.grid(row=1, column=0, sticky="ew")
    grid_frame.columnconfigure(0, weight=1)
    grid_frame.columnconfigure(1, weight=1)
    dialog._agent_catalog_vars = {}
    for idx, entry in enumerate(AGENT_CATALOG):
        var = tk.BooleanVar(dialog.window, entry.agent_id in prefs.enabled_agents)
        dialog._agent_catalog_vars[entry.agent_id] = var
        ttk.Checkbutton(
            grid_frame, text=entry.label, variable=var, style="Card.TCheckbutton"
        ).grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, app.px(16)), pady=app.px(2))
    dialog._entry(
        monitored, "agent_custom", "自定义进程关键字（逗号分隔，例如 aider, goose）",
        format_custom_patterns(prefs.custom_agents), 2,
    )

    hooks = dialog._panel("agents", "Hook 精确状态接入（可选）")
    dialog._agent_hook_status = ttk.Label(
        hooks, text="", style="CardMuted.TLabel", wraplength=app.px(440), justify="left"
    )
    dialog._agent_hook_status.grid(row=1, column=0, sticky="w", pady=(app.px(2), app.px(6)))
    btn_row = ttk.Frame(hooks, style="Card.TFrame")
    btn_row.grid(row=2, column=0, sticky="ew")
    dialog._agent_install_hook_btn = ttk.Button(
        btn_row, text="", style="CardSecondary.TButton", command=lambda: install_claude_hook(dialog)
    )
    dialog._agent_install_hook_btn.pack(side="left")
    dialog._agent_remove_hook_btn = ttk.Button(
        btn_row, text="移除 Hook", style="CardSecondary.TButton", command=lambda: remove_claude_hook(dialog)
    )
    dialog._agent_remove_hook_btn.pack(side="left", padx=(app.px(6), 0))
    CopyPillButton(
        btn_row,
        "复制 Codex / 通用命令",
        _agent_hook_snippet(app),
        style="CardSecondary.TButton",
        on_copied=lambda: dialog.show_form_message("已复制 Codex / 通用 Hook 命令到剪贴板", "ok"),
    ).pack(side="left", padx=(app.px(6), 0))

    dialog.agy_hook_status = ttk.Label(
        hooks, text="", style="CardMuted.TLabel", wraplength=app.px(440), justify="left"
    )
    dialog.agy_hook_status.grid(row=3, column=0, sticky="w", pady=(app.px(10), app.px(6)))
    agy_row = ttk.Frame(hooks, style="Card.TFrame")
    agy_row.grid(row=4, column=0, sticky="ew")
    dialog.agy_install_hook_btn = ttk.Button(
        agy_row, text="", style="CardSecondary.TButton", command=lambda: install_antigravity_hook(dialog)
    )
    dialog.agy_install_hook_btn.pack(side="left")
    dialog.agy_remove_hook_btn = ttk.Button(
        agy_row, text="移除 Antigravity Hook", style="CardSecondary.TButton", command=lambda: remove_antigravity_hook(dialog)
    )
    dialog.agy_remove_hook_btn.pack(side="left", padx=(app.px(6), 0))
    refresh_agent_hook_status(dialog)


def _agent_hook_snippet(app: Any) -> str:
    agent_mon = getattr(app, "agent_monitor", None)
    state_dir = getattr(agent_mon, "state_dir", None)
    return f"{codex_hook_snippet()}\n\n# 通用 CLI 接入指南:\n{generic_hook_guide(state_dir)}"


def install_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.resolve_claude_paths()
    command = default_hook_command("claude_code")
    if not dialog.app.confirm_claude_write(plan_claude_hook_install(settings_path, command)):
        return
    try:
        apply_claude_hook_install(settings_path, command)
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    dialog.show_form_message("已安装 Claude Code 状态 Hook（主代理 + Subagent 追踪）", "ok")


def remove_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.resolve_claude_paths()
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
    settings_path, _ = dialog.app.resolve_claude_paths()
    installed = inspect_claude_hooks(settings_path)
    sub_ready = installed and claude_hooks_support_subagents(settings_path)
    if getattr(dialog, "_agent_hook_status", None) is not None:
        if sub_ready:
            status_txt = f"Claude Code Hook：已安装（含 Subagent 追踪）（{settings_path}）"
        elif installed:
            status_txt = f"Claude Code Hook：已安装旧版（点击「升级 Hook」可追踪 Subagent）（{settings_path}）"
        else:
            status_txt = f"Claude Code Hook：未安装（当前通过进程活跃度识别）（{settings_path}）"
        dialog._agent_hook_status.configure(text=status_txt)
    if getattr(dialog, "_agent_install_hook_btn", None) is not None:
        btn_txt = "重装 Hook" if sub_ready else ("升级 Hook" if installed else "安装 Claude Code Hook")
        dialog._agent_install_hook_btn.configure(text=btn_txt)
    if getattr(dialog, "_agent_remove_hook_btn", None) is not None:
        dialog._agent_remove_hook_btn.configure(state="normal" if installed else "disabled")

    agy_path = antigravity_hooks_path()
    agy_installed = inspect_antigravity_hooks(agy_path)
    if getattr(dialog, "agy_hook_status", None) is not None:
        agy_txt = (
            f"Antigravity Hook：已安装（{agy_path}）"
            if agy_installed
            else f"Antigravity Hook：未安装（当前通过进程与本地日志识别）（{agy_path}）"
        )
        dialog.agy_hook_status.configure(text=agy_txt)
    if getattr(dialog, "agy_install_hook_btn", None) is not None:
        dialog.agy_install_hook_btn.configure(
            text="重装 Antigravity Hook" if agy_installed else "安装 Antigravity Hook"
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
