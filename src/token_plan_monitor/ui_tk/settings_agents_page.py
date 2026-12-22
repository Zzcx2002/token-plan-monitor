"""Agents settings tab builder and hook-installation handlers for SettingsDialog."""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import suppress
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
from .tk_icons import dot_image, to_photo
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale

_PROBE_CACHE_TTL_SEC = 60.0


def _resolve_scale(app: Any, widget: tk.Misc) -> float:
    raw = getattr(app, "_popup_scale", None)
    if isinstance(raw, (int, float)) and raw > 0:
        return float(raw)
    return dpi_scale(widget)


def _active_agent_ids(app: Any) -> set[str]:
    snap = getattr(app, "_agent_snapshot", None)
    return {s.agent_id for s in getattr(snap, "sessions", ()) if getattr(s, "phase", "") in ("running", "waiting_approval")}


def _get_cached_probe(app: Any) -> dict[str, AgentProbeStatus] | None:
    cached = getattr(app, "_agent_probe_ttl_cache", None)
    if isinstance(cached, tuple) and len(cached) == 2 and (time.monotonic() - float(cached[0])) < _PROBE_CACHE_TTL_SEC and isinstance(cached[1], dict):
        return dict(cached[1])
    return None


def _set_cached_probe(app: Any, probe_map: Mapping[str, AgentProbeStatus]) -> None:
    with suppress(AttributeError):
        app._agent_probe_ttl_cache = (time.monotonic(), dict(probe_map))


def _placeholder_probe_map(app: Any) -> dict[str, AgentProbeStatus]:
    active_ids = _active_agent_ids(app)
    return {
        e.agent_id: (AgentProbeStatus(True, "运行中", "运行中") if e.agent_id in active_ids else AgentProbeStatus(False, "进程", "探测中…"))
        for e in AGENT_CATALOG
    }


def _probe_local_status(app: Any) -> dict[str, AgentProbeStatus]:
    active_ids, extra_detected = _active_agent_ids(app), set()
    with suppress(Exception):
        c_settings_path, _ = app.claude_ctrl.resolve_claude_paths()
        if inspect_claude_hooks(c_settings_path):
            extra_detected.add("claude_code")
    with suppress(Exception):
        if inspect_antigravity_hooks(antigravity_hooks_path()):
            extra_detected.add("antigravity")
    return probe_local_agents(active_ids, extra_detected_ids=extra_detected)


def _probe_palette(colors: Mapping[str, str]) -> tuple[str, str, str, str, str, str]:
    return (
        str(colors.get("card") or colors.get("surface") or "#ffffff"),
        str(colors.get("status_ok_dot") or colors.get("success") or "#16a34a"),
        str(colors.get("muted") or "#94a3b8"),
        str(colors.get("well_inset") or colors.get("surface") or "#f1f5f9"),
        str(colors.get("status_ok_text") or colors.get("success") or "#15803d"),
        str(colors.get("muted") or "#64748b"),
    )


def _bind_responsive_hook_row(
    row_frame: ttk.Frame, primary_btn: ttk.Button, secondary_btn: ttk.Button, *, gap: int, vgap: int,
) -> Callable[[], None]:
    """Grid-place two hook action buttons horizontally, wrapping to 2 rows if narrower."""
    row_frame.columnconfigure(0, weight=0)
    row_frame.columnconfigure(1, weight=0)
    state: dict[str, bool | None] = {"wrapped": None}

    def _reflow(_event: Any = None) -> None:
        if not row_frame.winfo_exists():
            return
        avail = row_frame.winfo_width()
        wrapped = avail > 1 and (primary_btn.winfo_reqwidth() + gap + secondary_btn.winfo_reqwidth()) > avail
        if wrapped == state["wrapped"]:
            return
        state["wrapped"] = wrapped
        if wrapped:
            primary_btn.grid(row=0, column=0, sticky="w", padx=0, pady=(0, vgap))
            secondary_btn.grid(row=1, column=0, sticky="w", padx=0, pady=0)
        else:
            primary_btn.grid(row=0, column=0, sticky="w", padx=(0, gap), pady=0)
            secondary_btn.grid(row=0, column=1, sticky="w", padx=0, pady=0)

    _reflow()
    row_frame.bind("<Configure>", _reflow, add=True)
    return _reflow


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
            row=row_idx, column=0, sticky="w",
            padx=0 if row_idx == 1 else (app.px(16), 0), pady=app.px(2),
        )

    dialog._agent_notify_complete_var = tk.BooleanVar(dialog.window, prefs.notify_on_complete)
    dialog._agent_notify_subagent_complete_var = tk.BooleanVar(dialog.window, prefs.notify_on_subagent_complete)
    dialog._agent_notify_approval_var = tk.BooleanVar(dialog.window, prefs.notify_on_approval)
    notif_count = sum(map(bool, (
        prefs.notify_on_complete, prefs.notify_on_subagent_complete,
        prefs.notify_on_approval, prefs.island_show_idle,
    )))
    notif_summary = f"{notif_count} 项已开启 · 冷却 {prefs.notify_cooldown_seconds}s" if notif_count else "已关闭"
    notif_sec = CollapsibleSection(
        carriers, app.colors, app.font_family, "任务通知与载体进阶",
        summary=notif_summary, summary_tone="info" if notif_count else "default",
        section_key="agents:notif", state_store=getattr(dialog, "_section_expanded_state", None),
        scroll_body=getattr(dialog, "body", None), bg_key="card", px=app.px,
    )
    notif_sec.grid(row=4, column=0, sticky="ew", pady=(app.px(4), 0))
    for n_row, (n_text, n_var) in enumerate((
        ("Agent 完成任务或结束长运行后发送通知", dialog._agent_notify_complete_var),
        ("子代理完成任务时也发送通知", dialog._agent_notify_subagent_complete_var),
        ("Agent 等待权限确认/审批时提醒", dialog._agent_notify_approval_var),
        ("待机时也保持显示悬浮胶囊", dialog._agent_island_idle_var),
    )):
        ttk.Checkbutton(
            notif_sec.body, text=n_text, variable=n_var, style="Card.TCheckbutton",
        ).grid(row=n_row, column=0, sticky="w", pady=app.px(2))
    HairlineSeam(notif_sec.body, app.colors).grid(row=4, column=0, sticky="ew", pady=(app.px(6), app.px(4)))
    dialog._entry(
        notif_sec.body, "agent_cooldown", "同类通知冷却时间",
        str(prefs.notify_cooldown_seconds), 5, style="Mono.TEntry", hint="秒，5–600",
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
    dot_photo_cache: dict[tuple[int, str, str], Any] = {}
    dialog._agent_dot_photos = dot_photo_cache
    brand_widgets: list[tuple[Any, str, str]] = []
    dialog._agent_brand_widgets = brand_widgets
    probe_widgets: dict[str, tuple[tk.Label, tk.Label]] = {}
    dialog._agent_probe_widgets = probe_widgets
    is_dark = is_dark_colors(app.colors)

    cached_probe = _get_cached_probe(app)
    probe_is_async = cached_probe is None
    probe_map = cached_probe if cached_probe is not None else _placeholder_probe_map(app)
    dialog._agent_probe_cache = probe_map
    dialog._agent_probe_gen = int(getattr(dialog, "_agent_probe_gen", 0)) + 1
    dialog._agent_probe_after = None

    card_bg, ok_dot_color, muted_dot_color, pill_bg, pill_ok_fg, pill_muted_fg = _probe_palette(app.colors)
    badge_font = role_font(
        grid_frame, make_font_bundle(app, grid_frame), "micro", _resolve_scale(app, grid_frame)
    )

    def _get_dot_photo(diameter: int, color: str, bg: str) -> Any:
        key = (diameter, color, bg)
        photo = dot_photo_cache.get(key)
        if photo is None:
            if len(dot_photo_cache) >= 32:
                dot_photo_cache.clear()
            photo = to_photo(dot_image(diameter, color, background=bg), master=grid_frame)
            dot_photo_cache[key] = photo
        return photo

    def _clear_dot_cache(event: Any) -> None:
        if getattr(event, "widget", None) is not grid_frame:
            return
        dialog._agent_probe_gen = int(getattr(dialog, "_agent_probe_gen", 0)) + 1
        token = getattr(dialog, "_agent_probe_after", None)
        if token is not None:
            with suppress(tk.TclError):
                grid_frame.after_cancel(token)
            dialog._agent_probe_after = None
        for dot_lbl, _badge_lbl in list(probe_widgets.values()):
            with suppress(tk.TclError):
                if dot_lbl.winfo_exists():
                    dot_lbl.configure(image="")
            with suppress(AttributeError):
                delattr(dot_lbl, "_dot_photo")
        for widget, _icon_id, _bg_key in list(brand_widgets):
            with suppress(tk.TclError):
                if widget.winfo_exists():
                    widget.configure(image="")
        dot_photo_cache.clear()
        probe_widgets.clear()
        brand_widgets.clear()
        dialog._agent_brand_photos = []

    with suppress(tk.TclError):
        grid_frame.bind("<Destroy>", _clear_dot_cache, add=True)

    def _populate_agent_grid(host: ttk.Frame, items: list[Any]) -> None:
        for idx, entry in enumerate(items):
            var = tk.BooleanVar(dialog.window, entry.agent_id in prefs.enabled_agents)
            dialog._agent_catalog_vars[entry.agent_id] = var
            status = probe_map.get(entry.agent_id, AgentProbeStatus(False, "进程", "未发现"))
            cell = ttk.Frame(host, style="Card.TFrame")
            cell.grid(
                row=idx // 2, column=idx % 2, sticky="ew",
                padx=(0, app.px(12)) if idx % 2 == 0 else (0, 0), pady=app.px(2),
            )
            cell.columnconfigure(0, weight=0)
            cell.columnconfigure(1, weight=1)
            cell.columnconfigure(2, weight=0)

            dot_photo = _get_dot_photo(dot_sz, ok_dot_color if status.detected else muted_dot_color, card_bg)
            dot_lbl = tk.Label(cell, image=dot_photo, bg=card_bg, borderwidth=0, highlightthickness=0, padx=0, pady=0)
            dot_lbl._dot_photo = dot_photo  # type: ignore[attr-defined]
            dot_lbl.grid(row=0, column=0, sticky="w", padx=(0, app.px(5)))

            icon_id = agent_brand_icon(entry.agent_id)
            photo = cached_brand_photo(host, icon_id, icon_sz, dark=is_dark, background=card_bg)
            cb_kwargs: dict[str, Any] = {"image": photo, "compound": "left"} if photo is not None else {}
            cb = ttk.Checkbutton(
                cell, text=f" {entry.label}" if photo is not None else entry.label,
                variable=var, style="Card.TCheckbutton", **cb_kwargs,
            )
            cb.grid(row=0, column=1, sticky="ew")
            if photo is not None and icon_id is not None:
                dialog._agent_brand_photos.append(photo)
                brand_widgets.append((cb, icon_id, "card"))

            badge_lbl = tk.Label(
                cell, text=status.badge, bg=pill_bg,
                fg=pill_ok_fg if status.detected else pill_muted_fg,
                font=badge_font, padx=app.px(5), pady=app.px(1), borderwidth=0, highlightthickness=0,
            )
            badge_lbl.grid(row=0, column=2, sticky="e", padx=(app.px(4), 0))
            probe_widgets[entry.agent_id] = (dot_lbl, badge_lbl)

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

    def _build_hook_block(
        well_row: int,
        agent_id: str,
        title: str,
        remove_label: str,
        on_install: Callable[[], None],
        on_remove: Callable[[], None],
    ) -> tuple[StatusPill, ttk.Label, ttk.Button, ttk.Button, Callable[[], None]]:
        well = RoundedPanel(
            hooks, radius=10, fill=well_bg, outline=well_border, outline_key="border_subtle",
            background=app.colors["card"], fill_key="well_inset", bg_key="card",
            shadow=False, padding=(12, 10),
        )
        well.grid(row=well_row, column=0, sticky="ew", pady=(0, app.px(8)))
        hdr = ttk.Frame(well.content, style="Well.TFrame")
        hdr.pack(fill="x")
        hdr.columnconfigure(0, weight=0)
        hdr.columnconfigure(1, weight=1)
        hdr.columnconfigure(2, weight=0)
        icon_id = agent_brand_icon(agent_id)
        icon = make_brand_icon_label(hdr, icon_id, icon_sz, colors=app.colors, bg_key="well_inset")
        if icon is not None and icon_id is not None:
            icon[0].grid(row=0, column=0, sticky="w", padx=(0, app.px(6)))
            dialog._agent_brand_photos.append(icon[1])
            brand_widgets.append((icon[0], icon_id, "well_inset"))
        ttk.Label(hdr, text=title, style="WellSubhead.TLabel").grid(row=0, column=1, sticky="w")
        pill = StatusPill(hdr, app.colors, app.font_family, bg_key="well_inset")
        pill.grid(row=0, column=2, sticky="e", padx=(app.px(8), 0))
        status_lbl = ttk.Label(well.content, text="", style="WellMono.TLabel", wraplength=app.px(400), justify="left")
        status_lbl.pack(fill="x", anchor="w", pady=(app.px(6), 0))
        action_row = ttk.Frame(hooks, style="Card.TFrame")
        action_row.grid(row=well_row + 1, column=0, sticky="ew")
        inst_btn = ttk.Button(action_row, text="", style="CompactCardSecondary.TButton", command=on_install)
        rem_btn = ttk.Button(action_row, text=remove_label, style="CompactCardDanger.TButton", command=on_remove)
        reflow = _bind_responsive_hook_row(action_row, inst_btn, rem_btn, gap=app.px(8), vgap=app.px(6))
        return pill, status_lbl, inst_btn, rem_btn, reflow

    (dialog._agent_hook_pill, dialog._agent_hook_status, dialog._agent_install_hook_btn,
     dialog._agent_remove_hook_btn, claude_reflow) = _build_hook_block(
        1, "claude_code", "Claude Code", "移除 Hook",
        lambda: install_claude_hook(dialog), lambda: remove_claude_hook(dialog),
    )
    HairlineSeam(hooks, app.colors).grid(row=3, column=0, sticky="ew", pady=(app.px(10), app.px(10)))
    (dialog.agy_hook_pill, dialog.agy_hook_status, dialog.agy_install_hook_btn,
     dialog.agy_remove_hook_btn, agy_reflow) = _build_hook_block(
        4, "antigravity", "Antigravity", "移除 Antigravity Hook",
        lambda: install_antigravity_hook(dialog), lambda: remove_antigravity_hook(dialog),
    )
    dialog._hook_row_reflows = (claude_reflow, agy_reflow)
    ttk.Label(
        hooks,
        text="注：Codex、MiMo Code、OpenCode、Hermes、Trae、Qoder、OpenClaw 等通过本地日志或数据库免 Hook 自动识别，无需额外配置。",
        style="CardCaption.TLabel",
        wraplength=app.px(440),
        justify="left",
    ).grid(row=6, column=0, sticky="ew", pady=(app.px(8), 0))

    def _scaled_px(value: int, scale: float | None = None) -> int:
        return round(value * float(scale)) if isinstance(scale, (int, float)) and scale > 0 else app.px(value)

    def _apply_probe_visuals(
        colors: Mapping[str, str],
        probes: Mapping[str, AgentProbeStatus],
        *,
        scale: float | None = None,
    ) -> None:
        s_val = float(scale) if isinstance(scale, (int, float)) and scale > 0 else _resolve_scale(app, grid_frame)
        cur_dot_sz = max(6, _scaled_px(6, scale))
        next_card_bg, next_ok_dot, next_muted_dot, next_pill_bg, next_ok_fg, next_muted_fg = _probe_palette(colors)
        next_badge_font = role_font(grid_frame, make_font_bundle(app, grid_frame), "micro", s_val)
        badge_px, badge_py = _scaled_px(5, scale), _scaled_px(1, scale)
        for agent_id, (dot_lbl, badge_lbl) in probe_widgets.items():
            status = probes.get(agent_id, AgentProbeStatus(False, "进程", "未发现"))
            if dot_lbl.winfo_exists():
                photo = _get_dot_photo(cur_dot_sz, next_ok_dot if status.detected else next_muted_dot, next_card_bg)
                dot_lbl.configure(image=photo, bg=next_card_bg)
                dot_lbl._dot_photo = photo  # type: ignore[attr-defined]
            if badge_lbl.winfo_exists():
                badge_lbl.configure(
                    text=status.badge, bg=next_pill_bg,
                    fg=next_ok_fg if status.detected else next_muted_fg,
                    font=next_badge_font, padx=badge_px, pady=badge_py,
                )

    active_colors: Mapping[str, str] = app.colors

    def _refresh_agent_probes(
        probe_override: Mapping[str, AgentProbeStatus] | None = None,
    ) -> dict[str, AgentProbeStatus]:
        dialog._agent_probe_gen = int(getattr(dialog, "_agent_probe_gen", 0)) + 1
        next_probes = dict(probe_override) if probe_override is not None else _probe_local_status(app)
        _set_cached_probe(app, next_probes)
        dialog._agent_probe_cache = next_probes
        if grid_frame.winfo_exists():
            _apply_probe_visuals(active_colors, next_probes)
        return next_probes

    if probe_is_async:
        probe_gen = dialog._agent_probe_gen
        result_q: queue.SimpleQueue[dict[str, AgentProbeStatus]] = queue.SimpleQueue()

        def _worker() -> None:
            try:
                res = _probe_local_status(app)
            except Exception:
                res = {e.agent_id: AgentProbeStatus(False, "进程", "未发现") for e in AGENT_CATALOG}
            result_q.put(res)

        def _poll_probe() -> None:
            dialog._agent_probe_after = None
            if getattr(dialog, "_agent_probe_gen", 0) != probe_gen or not grid_frame.winfo_exists():
                return
            try:
                res = result_q.get_nowait()
            except queue.Empty:
                with suppress(tk.TclError):
                    dialog._agent_probe_after = grid_frame.after(25, _poll_probe)
                return
            _set_cached_probe(app, res)
            dialog._agent_probe_cache = res
            _apply_probe_visuals(active_colors, res)

        threading.Thread(target=_worker, name="agent-probe-bg", daemon=True).start()
        with suppress(tk.TclError):
            dialog._agent_probe_after = grid_frame.after(25, _poll_probe)

    def _retheme_agent_icons(colors: Mapping[str, str], *, scale: float | None = None) -> None:
        nonlocal active_colors
        active_colors = colors
        dark_now = is_dark_colors(colors)
        cur_icon_sz = max(13, _scaled_px(16, scale))
        _apply_probe_visuals(colors, getattr(dialog, "_agent_probe_cache", probe_map), scale=scale)
        next_photos: list[Any] = []
        for widget, icon_id, bg_key in brand_widgets:
            if not widget.winfo_exists():
                continue
            bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
            next_photo = cached_brand_photo(widget, icon_id, cur_icon_sz, dark=dark_now, background=bg)
            if next_photo is None:
                continue
            next_photos.append(next_photo)
            if isinstance(widget, tk.Label):
                widget.configure(image=next_photo, bg=bg)
            else:
                widget.configure(image=next_photo)
        dialog._agent_brand_photos = next_photos

    def _rescale_agent_icons(new_scale: float) -> None:
        if not grid_frame.winfo_exists():
            return
        _retheme_agent_icons(active_colors, scale=max(0.5, float(new_scale)))
        for reflow in getattr(dialog, "_hook_row_reflows", ()):
            if callable(reflow):
                reflow()

    dialog._refresh_agent_probes = _refresh_agent_probes
    dialog._rescale_agent_icons = _rescale_agent_icons
    grid_frame.set_theme = _retheme_agent_icons  # type: ignore[attr-defined]
    grid_frame._rescale_dpi = _rescale_agent_icons  # type: ignore[attr-defined]
    refresh_agent_hook_status(dialog)


def _agent_hook_snippet(app: Any) -> str:
    agent_mon = getattr(app, "agent_monitor", None)
    state_dir = getattr(agent_mon, "state_dir", None)
    return f"{codex_hook_snippet()}\n\n# 通用 CLI 接入指南:\n{generic_hook_guide(state_dir)}"


def refresh_agent_probe_status(
    dialog: Any,
    probe_map: Mapping[str, AgentProbeStatus] | None = None,
) -> dict[str, AgentProbeStatus]:
    fn = getattr(dialog, "_refresh_agent_probes", None)
    if callable(fn):
        return fn(probe_map)
    resolved = dict(probe_map) if probe_map is not None else _probe_local_status(dialog.app)
    dialog._agent_probe_cache = resolved
    return resolved


def _run_hook_op(dialog: Any, op: Callable[[], Any], success_msg: str) -> None:
    try:
        op()
    except (ClaudeConfigError, CacheError) as exc:
        dialog.show_form_message(exc.message)
        return
    refresh_agent_hook_status(dialog)
    refresh_agent_probe_status(dialog)
    dialog.show_form_message(success_msg, "ok")


def install_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.claude_ctrl.resolve_claude_paths()
    command = default_hook_command("claude_code")
    if not dialog.app.claude_ctrl.confirm_claude_write(plan_claude_hook_install(settings_path, command)):
        return
    _run_hook_op(dialog, lambda: apply_claude_hook_install(settings_path, command), "已安装 Claude Code 状态 Hook（主代理 + Subagent 追踪）")


def remove_claude_hook(dialog: Any) -> None:
    settings_path, _ = dialog.app.claude_ctrl.resolve_claude_paths()
    _run_hook_op(dialog, lambda: remove_claude_hook_install(settings_path), "已移除 Claude Code 状态 Hook")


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
            style="CompactCardPrimary.TButton" if not installed else "CompactCardSecondary.TButton",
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
            style="CompactCardPrimary.TButton" if not agy_installed else "CompactCardSecondary.TButton",
        )
    if getattr(dialog, "agy_remove_hook_btn", None) is not None:
        dialog.agy_remove_hook_btn.configure(state="normal" if agy_installed else "disabled")
    for reflow in getattr(dialog, "_hook_row_reflows", ()):
        if callable(reflow):
            reflow()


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
    _run_hook_op(dialog, lambda: apply_antigravity_hook_install(agy_path, command), "已安装 Antigravity 状态 Hook")


def remove_antigravity_hook(dialog: Any) -> None:
    agy_path = antigravity_hooks_path()
    _run_hook_op(dialog, lambda: remove_antigravity_hook_install(agy_path), "已移除 Antigravity 状态 Hook")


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
            enabled=dialog.agent_enabled_var.get(), show_on_card=dialog.agent_card_var.get(),
            show_floating_island=dialog.agent_island_var.get(), island_show_idle=dialog.agent_island_idle_var.get(),
            island_x=current.island_x, island_y=current.island_y,
            notify_on_complete=dialog.agent_notify_complete_var.get(),
            notify_on_subagent_complete=dialog.agent_notify_subagent_complete_var.get(),
            notify_on_approval=dialog.agent_notify_approval_var.get(),
            notify_cooldown_seconds=current.notify_cooldown_seconds if cooldown is None else cooldown,
            enabled_agents=enabled_agents, custom_agents=custom_specs,
            monitor_orca_sessions=(bool(dialog.agent_orca_var.get()) if getattr(dialog, "agent_orca_var", None) is not None else current.monitor_orca_sessions),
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
