"""Agent activity panel creation and rendering for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from contextlib import ExitStack
from datetime import datetime
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from ..agent.activity import PHASE_PRIORITY
from ..agent.presentation import (
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
)
from ..core.brand_icons import agent_brand_icon, load_brand_icon_image
from . import motion as motion_tk
from .brand_icons import is_dark_colors, make_brand_icon_label
from .popup_agents_rows import (
    _attach_phase_pulse,
    _bind_self_wrap,
    _BranchRailCanvas,
    _cap_title,
    _ChevronToggleButton,
    _create_pill_chip,
    _phase_color,
    _popup_scale,
    _render_subagent_card,
    cached_phase_photo,
)
from .tk_icons import subagent_branch_image
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill
from .typography import FontBundle, make_font_bundle
from .win32_effects import freeze_widget_redraw

__all__ = [
    "_BranchRailCanvas",
    "_ChevronToggleButton",
    "_attach_phase_pulse",
    "_create_pill_chip",
    "_render_subagent_card",
    "create_agent_panel",
    "render_popup_agents",
    "tick_popup_agent_clocks",
]


def create_agent_panel(app: Any, container: tk.Misc) -> None:
    app.agent_panel = RoundedPanel(
        container,
        radius=14,
        fill=app.colors["card"],
        outline=None,
        background=app.colors["surface"],
        padding=(12, 10),
    )
    agent_head = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    agent_head.pack(fill="x", pady=(0, app.px(6)))
    ttk.Label(agent_head, text="本地 AI Agent", style="Section.TLabel").pack(side="left")
    app.agent_config_btn = ttk.Button(
        agent_head,
        text="配置…",
        style="CompactCardGhost.TButton",
        cursor="hand2",
        command=lambda: app.open_settings(page="agents"),
    )
    app.agent_config_btn.pack(side="right", padx=(app.px(8), 0))
    app.agent_status_pill = StatusPill(
        agent_head, app.colors, app.font_family, bg_key="card", height=20
    )
    app.agent_status_pill.pack(side="right")
    HairlineSeam(app.agent_panel.content, app.colors).pack(fill="x", pady=(0, app.px(6)))
    app.agent_rows_frame = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    app.agent_rows_frame.pack(fill="x")


def _stop_popup_agent_timers(app: Any) -> None:
    """Stop active agent pulse drivers and clear elapsed clock bindings."""
    for prev_driver in getattr(app, "_agent_pulse_drivers", ()):
        prev_driver.set_active(False)
    app._agent_pulse_drivers = []
    app._agent_elapsed_bindings = []


def _group_shape(
    app: Any, g: Any, is_collapsed: bool, *, scale: float | None = None
) -> tuple[Any, ...]:
    parent_sig = (
        (
            g.parent.session_key,
            g.parent.agent_id,
            g.parent.phase,
            g.parent.label,
            g.parent.started_at,
            g.parent.source,
            g.parent.detail,
            g.parent.subagent_type,
            getattr(g.parent, "host_app", ""),
        )
        if g.parent is not None
        else None
    )
    subs = tuple(
        (
            s.session_key, s.phase, s.label, s.started_at, s.source, s.detail, s.subagent_type,
            getattr(s, "host_app", ""),
        )
        for s in g.subagents[:6]
    )
    scale_val = (
        float(scale)
        if isinstance(scale, (int, float)) and scale > 0
        else _popup_scale(app, getattr(app, "agent_rows_frame", None))
    )
    return (
        id(app.colors),
        round(scale_val, 3),
        g.group_key,
        g.parent_title(),
        getattr(g, "host_app", ""),
        parent_sig,
        subs,
        len(g.subagents),
        is_collapsed,
        g.effective_phase,
        g.parent_waiting_subagents,
    )


def _build_group_widget(
    app: Any,
    rows_frame: ttk.Frame,
    g: Any,
    *,
    is_collapsed: bool,
    prev_angles: dict[str, float],
    next_angles: dict[str, float],
    dot_sz: int,
    branch_sz: int,
    chev_btn_sz: int,
    chev_sz: int,
    rail_w: int,
    scale: float,
    icon_refs: list[ImageTk.PhotoImage],
    pulse_drivers: list[motion_tk.PulseDriver],
    elapsed_bindings: list[tuple[Any, ...]],
    bundle: FontBundle | None = None,
) -> ttk.Frame:
    resolved_bundle = bundle if bundle is not None else make_font_bundle(app, rows_frame)
    group_box = ttk.Frame(rows_frame, style="Card.TFrame")
    is_orphan = g.parent is None
    if is_orphan:
        for sub in g.subagents[:6]:
            orphan_card = _render_subagent_card(
                app, group_box, sub,
                dot_sz=dot_sz, branch_sz=branch_sz,
                icon_refs=icon_refs, pulse_drivers=pulse_drivers,
                elapsed_bindings=elapsed_bindings, orphan=True,
                orphan_title=g.parent_title(),
                scale=scale,
                bundle=resolved_bundle,
            )
            orphan_card.pack(fill="x", pady=(0, app.px(3)))
        if len(g.subagents) > 6:
            ttk.Label(
                group_box,
                text=f"另有 {len(g.subagents) - 6} 个子代理",
                style="CardCaption.TLabel",
            ).pack(anchor="w", padx=(app.px(6), 0), pady=(0, app.px(3)))
        return group_box

    lead = g.parent
    has_subs = bool(g.subagents)
    row = ttk.Frame(group_box, style="Card.TFrame")
    row.pack(fill="x", pady=(0, app.px(3)))
    if has_subs:
        target_angle = 0.0 if is_collapsed else 90.0
        start_angle = prev_angles.get(g.group_key, target_angle)
        next_angles[g.group_key] = target_angle
        btn = _ChevronToggleButton(
            row,
            app.colors,
            size=chev_btn_sz,
            chev_size=chev_sz,
            start_angle=start_angle,
            target_angle=target_angle,
            on_click=lambda gk=g.group_key: app.toggle_agent_group_collapse(gk),
        )
        btn.pack(side="left", padx=(0, app.px(4)))

    elevated = bool(
        has_subs
        and is_collapsed
        and PHASE_PRIORITY.get(g.effective_phase, 99) < PHASE_PRIORITY.get(lead.phase, 99)
    )
    display_phase = g.effective_phase if elevated else lead.phase
    p_color = _phase_color(display_phase, app.colors, subagent=elevated)
    p_photo = cached_phase_photo(row.winfo_toplevel(), display_phase, dot_sz, p_color, app.colors["card"])
    icon_refs.append(p_photo)
    phase_lbl = tk.Label(row, image=p_photo, bg=app.colors["card"], borderwidth=0)
    phase_lbl.pack(side="left", padx=(0, app.px(5)))
    if display_phase in ("running", "waiting_approval"):
        pulse_drivers.append(
            _attach_phase_pulse(phase_lbl, display_phase, dot_sz, p_color, app.colors["card"])
        )

    brand_res = make_brand_icon_label(
        row, agent_brand_icon(lead.agent_id), max(12, app.px(14)),
        colors=app.colors, bg_key="card",
    )
    if brand_res is not None:
        brand_res[0].pack(side="left", padx=(0, app.px(4)))
        icon_refs.append(brand_res[1])

    title_cap = 22 if (has_subs or getattr(g, "host_app", "") == "orca") else 28
    ttk.Label(row, text=_cap_title(g.parent_title(), title_cap), style="CardSubhead.TLabel").pack(side="left")
    if has_subs:
        _create_pill_chip(
            row,
            "主",
            fill=app.colors.get("hud_slot", app.colors["trough"]),
            fg=app.colors["muted"],
            bg=app.colors["card"],
            font_family=app.font_family,
            scale=scale,
            bundle=resolved_bundle,
        ).pack(side="left", padx=(app.px(5), 0))
        has_wait_sub = any(s.phase == "waiting_approval" for s in g.subagents)
        cnt_fill = app.colors["warning_surface"] if has_wait_sub else app.colors["subagent_surface"]
        cnt_fg = app.colors["warning"] if has_wait_sub else app.colors["subagent"]
        branch_img = subagent_branch_image(branch_sz, cnt_fg, background=cnt_fill)
        _create_pill_chip(
            row,
            f"{len(g.subagents)}",
            fill=cnt_fill,
            fg=cnt_fg,
            bg=app.colors["card"],
            font_family=app.font_family,
            icon_img=branch_img,
            scale=scale,
            bundle=resolved_bundle,
        ).pack(side="left", padx=(app.px(4), 0))
    if getattr(g, "host_app", "") == "orca":
        orca_img = load_brand_icon_image("orca", max(9, app.px(10)), dark=is_dark_colors(app.colors))
        _create_pill_chip(
            row,
            "Orca",
            fill=app.colors.get("well_inset", app.colors["surface"]),
            fg=app.colors["muted"],
            bg=app.colors["card"],
            font_family=app.font_family,
            icon_img=orca_img,
            scale=scale,
            bundle=resolved_bundle,
        ).pack(side="left", padx=(app.px(5), 0))

    meta_txt = format_session_meta(
        lead,
        include_source=True,
        waiting_for_subagents=g.parent_waiting_subagents,
    )
    full_meta = f"  {meta_txt}"
    meta_lbl = ttk.Label(
        row, text=full_meta, style="CardCaption.TLabel",
        wraplength=app.px(180),
    )
    _bind_self_wrap(meta_lbl, app.px(72), app.px(4))
    meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
    if lead.phase in ("running", "waiting_approval") and lead.started_at is not None:
        elapsed_bindings.append((meta_lbl, lead, "  ", full_meta, g.parent_waiting_subagents))

    if has_subs and not is_collapsed:
        sub_box = ttk.Frame(group_box, style="Card.TFrame")
        sub_box.pack(fill="x", padx=(app.px(8), 0), pady=(0, app.px(3)))
        visible_subs = g.subagents[:6]
        rail_color = app.colors.get("subagent_rail", app.colors["subagent"])
        for s_idx, sub in enumerate(visible_subs):
            has_next = s_idx < len(visible_subs) - 1
            line_wrap = ttk.Frame(sub_box, style="Card.TFrame")
            line_wrap.pack(fill="x", pady=(0, app.px(2)))
            _BranchRailCanvas(
                line_wrap,
                rail_color,
                app.colors["card"],
                width=rail_w,
                has_next=has_next,
                scale=scale,
            ).pack(side="left", fill="y", padx=(0, app.px(3)))
            sub_card = _render_subagent_card(
                app, line_wrap, sub,
                dot_sz=dot_sz, branch_sz=branch_sz,
                icon_refs=icon_refs, pulse_drivers=pulse_drivers,
                elapsed_bindings=elapsed_bindings, orphan=False,
                scale=scale,
                bundle=resolved_bundle,
            )
            sub_card.pack(side="left", fill="x", expand=True)
        if len(g.subagents) > 6:
            ttk.Label(
                sub_box,
                text=f"另有 {len(g.subagents) - 6} 个子代理",
                style="CardCaption.TLabel",
            ).pack(anchor="w", padx=(rail_w + app.px(6), 0), pady=(app.px(2), 0))
    return group_box


def render_popup_agents(app: Any) -> None:
    pill = getattr(app, "agent_status_pill", None)
    agent_panel = getattr(app, "agent_panel", None)
    if agent_panel is None:
        if pill is not None:
            pill.set_pulsing(False)
        return
    prefs = getattr(app, "agent_preferences", None)
    if prefs is not None and not prefs.enabled:
        app._agents_render_sig = None
        _stop_popup_agent_timers(app)
        if pill is not None:
            pill.set_pulsing(False)
        agent_panel.pack_forget()
        return
    snap = getattr(app, "_agent_snapshot", None)
    rows_frame = getattr(app, "agent_rows_frame", None)
    if snap is None:
        app._agents_render_sig = None
        _stop_popup_agent_timers(app)
        if pill is not None:
            pill.set_pulsing(False)
        agent_panel.pack_forget()
        return
    collapsed = getattr(app, "collapsed_agent_groups", set())
    expanded_all = bool(getattr(app, "_agent_groups_expanded_all", False))
    scale = _popup_scale(app, rows_frame)
    sig = (
        id(app.colors),
        round(scale, 3),
        snap.sessions,
        tuple(sorted(collapsed)),
        bool(prefs.enabled if prefs else True),
        expanded_all,
    )
    if (
        sig == getattr(app, "_agents_render_sig", None)
        and rows_frame is not None
        and rows_frame.winfo_children()
        and agent_panel.winfo_manager()
    ):
        return
    app._agents_render_sig = sig
    _stop_popup_agent_timers(app)
    elapsed_bindings: list[tuple[Any, ...]] = app._agent_elapsed_bindings
    pulse_drivers: list[motion_tk.PulseDriver] = app._agent_pulse_drivers
    pill_text, pill_tone = agent_summary_pill(snap)
    if pill is not None:
        pill.set_status(pill_text, pill_tone)
        pill.set_pulsing(pill_tone in ("info", "subagent", "warning"))
    with ExitStack() as stack:
        if rows_frame is not None:
            stack.enter_context(freeze_widget_redraw(rows_frame))
            groups = group_agent_sessions(snap, include_idle=True)
            if not groups:
                for child in rows_frame.winfo_children():
                    child.destroy()
                app._agent_group_widgets = {}
                app._agent_chevron_angles = {}
                ttk.Label(
                    rows_frame,
                    text="暂无运行中的本地 Agent（可点击右上角「配置…」安装 Hook）",
                    style="CardMuted.TLabel",
                    wraplength=app.px(280),
                ).pack(anchor="w")
                groups = ()
        else:
            groups = ()
        if groups:
            collapsed = getattr(app, "collapsed_agent_groups", set())
            prev_angles: dict[str, float] = getattr(app, "_agent_chevron_angles", {})
            next_angles: dict[str, float] = {}
            icon_refs: list[ImageTk.PhotoImage] = []
            app._agent_panel_icons = icon_refs
            chev_btn_sz = max(18, app.px(20))
            chev_sz = max(10, app.px(11))
            branch_sz = max(10, app.px(11))
            dot_sz = max(8, app.px(9))
            rail_w = max(14, app.px(16))
            bundle = make_font_bundle(app, rows_frame)

            existing_widgets: dict[str, tuple[tuple[Any, ...], ttk.Frame, list[Any], list[motion_tk.PulseDriver], list[tuple[Any, ...]]]] = dict(
                getattr(app, "_agent_group_widgets", {})
            )
            # Destroy empty placeholder or overflow label if present
            for child in list(rows_frame.winfo_children()):
                if not getattr(child, "_is_agent_group_box", False):
                    child.destroy()

            next_widgets: dict[str, Any] = {}
            visible_groups = groups if expanded_all else groups[:6]
            for g in visible_groups:
                is_collapsed = g.group_key in collapsed
                shape = _group_shape(app, g, is_collapsed, scale=scale)
                prev = existing_widgets.get(g.group_key)
                if prev is not None and prev[0] == shape and prev[1].winfo_exists():
                    _, box, g_icons, g_pulses, g_elapsed = prev
                    icon_refs.extend(g_icons)
                    for drv in g_pulses:
                        drv.set_active(True)
                    pulse_drivers.extend(g_pulses)
                    elapsed_bindings.extend(g_elapsed)
                    if g.parent is not None and g.subagents:
                        next_angles[g.group_key] = 0.0 if is_collapsed else 90.0
                    next_widgets[g.group_key] = prev
                else:
                    if prev is not None and prev[1].winfo_exists():
                        prev[1].destroy()
                    g_icons = []
                    g_pulses = []
                    g_elapsed = []
                    box = _build_group_widget(
                        app, rows_frame, g,
                        is_collapsed=is_collapsed,
                        prev_angles=prev_angles,
                        next_angles=next_angles,
                        dot_sz=dot_sz,
                        branch_sz=branch_sz,
                        chev_btn_sz=chev_btn_sz,
                        chev_sz=chev_sz,
                        rail_w=rail_w,
                        scale=scale,
                        icon_refs=g_icons,
                        pulse_drivers=g_pulses,
                        elapsed_bindings=g_elapsed,
                        bundle=bundle,
                    )
                    box._is_agent_group_box = True
                    icon_refs.extend(g_icons)
                    pulse_drivers.extend(g_pulses)
                    elapsed_bindings.extend(g_elapsed)
                    next_widgets[g.group_key] = (shape, box, g_icons, g_pulses, g_elapsed)
            for gk, prev in existing_widgets.items():
                if gk not in next_widgets and prev[1].winfo_exists():
                    prev[1].destroy()
            for entry in next_widgets.values():
                entry[1].pack_forget()
            for idx, entry in enumerate(next_widgets.values()):
                if idx > 0:
                    HairlineSeam(rows_frame, app.colors).pack(fill="x", pady=app.px(4))
                entry[1].pack(fill="x")
            app._agent_group_widgets = next_widgets
            app._agent_chevron_angles = next_angles
            if len(groups) > 6:
                def _toggle_expand_all() -> None:
                    app._agent_groups_expanded_all = not bool(
                        getattr(app, "_agent_groups_expanded_all", False)
                    )
                    render_popup_agents(app)

                ttk.Button(
                    rows_frame,
                    text="收起" if expanded_all else f"展开全部 (+{len(groups) - 6})",
                    style="CompactCardGhost.TButton",
                    cursor="hand2",
                    command=_toggle_expand_all,
                ).pack(anchor="w", pady=(app.px(4), 0))
    agent_panel.pack(fill="x", pady=(app.px(8), 0))


def tick_popup_agent_clocks(app: Any, now: datetime | None = None) -> None:
    """Update active agent elapsed labels in-place inside a visible popup."""
    bindings = getattr(app, "_agent_elapsed_bindings", None)
    if not bindings:
        return
    popup = getattr(app, "popup", None)
    if popup is None:
        return
    try:
        if not popup.winfo_exists() or not popup.winfo_viewable():
            return
    except tk.TclError:
        return
    for idx, entry in enumerate(bindings):
        label, session, prefix, last_text = entry[:4]
        waiting_subs = entry[4] if len(entry) > 4 else False
        new_text = f"{prefix}{format_session_meta(session, include_source=True, now=now, waiting_for_subagents=waiting_subs)}"
        if new_text == last_text:
            continue
        try:
            if not label.winfo_exists():
                continue
            label.configure(text=new_text)
        except tk.TclError:
            continue
        bindings[idx] = (label, session, prefix, new_text, waiting_subs)
