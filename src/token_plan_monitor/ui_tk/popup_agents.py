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
    _ChevronToggleButton,
    _create_pill_chip,
    _phase_color,
    _popup_scale,
    _render_subagent_card,
    cached_phase_photo,
    fit_label_text,
)
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import subagent_branch_image
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill
from .typography import FontBundle, make_font_bundle, role_font
from .win32_effects import freeze_widget_redraw

POPUP_MAX_DEFAULT_GROUPS = 24
POPUP_MAX_DEFAULT_SUBAGENTS = 12

__all__ = [
    "POPUP_MAX_DEFAULT_GROUPS",
    "POPUP_MAX_DEFAULT_SUBAGENTS",
    "_BranchRailCanvas",
    "_ChevronToggleButton",
    "_attach_phase_pulse",
    "_create_pill_chip",
    "_render_subagent_card",
    "create_agent_panel",
    "refresh_popup_agent_widths",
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
    app._agent_title_bindings = []


def _group_shape(
    app: Any,
    g: Any,
    is_collapsed: bool,
    *,
    scale: float | None = None,
    subs_expanded: bool = False,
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
    shown_subs = g.subagents if subs_expanded else g.subagents[:POPUP_MAX_DEFAULT_SUBAGENTS]
    subs = tuple(
        (
            s.session_key, s.agent_id, s.phase, s.label, s.started_at, s.source, s.detail, s.subagent_type,
            getattr(s, "host_app", ""),
        )
        for s in shown_subs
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
        bool(subs_expanded),
        g.effective_phase,
        g.parent_waiting_subagents,
    )


def _toggle_subagents_expanded(app: Any, group_key: str) -> None:
    exp = getattr(app, "_expanded_subagent_groups", None)
    if not isinstance(exp, set):
        exp = set()
        app._expanded_subagent_groups = exp
    if group_key in exp:
        exp.remove(group_key)
    else:
        exp.add(group_key)
    render_popup_agents(app)


def refresh_popup_agent_widths(app: Any, popup_width: int) -> None:
    """Refresh agent title pixel ellipsis in-place on popup resize (zero widget/PhotoImage rebuild)."""
    bindings = getattr(app, "_agent_title_bindings", None)
    if not bindings or popup_width <= 1:
        return
    row_px = max(app.px(220), popup_width - app.px(56))
    for lbl, full_title, title_font, reserve_px, is_narrow in bindings:
        try:
            if not lbl.winfo_exists():
                continue
            budget = max(app.px(64), row_px - reserve_px if is_narrow else min(row_px - reserve_px, int(row_px * 0.50)))
            fitted = fit_label_text(full_title, budget, title_font)
            if lbl.cget("text") != fitted:
                lbl.configure(text=fitted)
        except tk.TclError:
            continue


def _build_group_widget(
    app: Any,
    rows_frame: ttk.Frame,
    g: Any,
    *,
    is_collapsed: bool,
    subs_expanded: bool,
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
    title_bindings: list[tuple[Any, ...]],
    avail_width: int,
    bundle: FontBundle | None = None,
) -> ttk.Frame:
    resolved_bundle = bundle if bundle is not None else make_font_bundle(app, rows_frame)
    group_box = ttk.Frame(rows_frame, style="Card.TFrame")
    is_orphan = g.parent is None
    if is_orphan:
        visible_orphans = g.subagents if subs_expanded else g.subagents[:POPUP_MAX_DEFAULT_SUBAGENTS]
        for sub in visible_orphans:
            orphan_card = _render_subagent_card(
                app, group_box, sub,
                dot_sz=dot_sz, branch_sz=branch_sz,
                icon_refs=icon_refs, pulse_drivers=pulse_drivers,
                elapsed_bindings=elapsed_bindings, orphan=True,
                orphan_title=g.parent_title(),
                scale=scale,
                bundle=resolved_bundle,
                title_bindings=title_bindings,
                avail_width=avail_width,
            )
            orphan_card.pack(fill="x", pady=(0, app.px(3)))
        if len(g.subagents) > POPUP_MAX_DEFAULT_SUBAGENTS:
            rem = len(g.subagents) - POPUP_MAX_DEFAULT_SUBAGENTS
            ttk.Button(
                group_box,
                text="收起子代理 ▴" if subs_expanded else f"展开其余 {rem} 个子代理 ▾",
                style="CompactCardGhost.TButton",
                cursor="hand2",
                command=lambda gk=g.group_key: _toggle_subagents_expanded(app, gk),
            ).pack(anchor="w", padx=(app.px(6), 0), pady=(0, app.px(3)))
        return group_box

    lead = g.parent
    has_subs = bool(g.subagents)
    parent_block = ttk.Frame(group_box, style="Card.TFrame")
    parent_block.pack(fill="x", pady=(0, app.px(3)))
    row = ttk.Frame(parent_block, style="Card.TFrame")
    row.pack(fill="x")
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

    full_title = g.parent_title()
    title_font = role_font(row, resolved_bundle, "subhead", scale)
    has_orca = getattr(g, "host_app", "") == "orca"
    reserve_px = app.px(52) + (app.px(66) if has_subs else 0) + (app.px(52) if has_orca else 0)
    narrow = avail_width < app.px(380) or (avail_width - reserve_px - app.px(140)) < app.px(96)
    title_budget = max(app.px(72), avail_width - reserve_px if narrow else min(avail_width - reserve_px, int(avail_width * 0.50)))
    title_lbl = ttk.Label(row, text=fit_label_text(full_title, title_budget, title_font), style="CardSubhead.TLabel")
    title_lbl.pack(side="left")
    title_bindings.append((title_lbl, full_title, title_font, reserve_px, narrow))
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
    if has_orca:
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
    if narrow:
        meta_lbl = ttk.Label(
            parent_block, text=meta_txt, style="CardCaption.TLabel",
            wraplength=max(app.px(160), avail_width - app.px(24)),
        )
        _bind_self_wrap(meta_lbl, app.px(140), app.px(4))
        meta_lbl.pack(fill="x", anchor="w", padx=(app.px(24 if has_subs else 18), 0), pady=(app.px(2), 0))
        if lead.phase in ("running", "waiting_approval") and lead.started_at is not None:
            elapsed_bindings.append((meta_lbl, lead, "", meta_txt, g.parent_waiting_subagents))
    else:
        full_meta = f"  {meta_txt}"
        meta_lbl = ttk.Label(
            row, text=full_meta, style="CardCaption.TLabel",
            wraplength=max(app.px(140), avail_width - reserve_px - title_budget),
        )
        _bind_self_wrap(meta_lbl, app.px(120), app.px(4))
        meta_lbl.pack(side="left", fill="x", expand=True, anchor="w")
        if lead.phase in ("running", "waiting_approval") and lead.started_at is not None:
            elapsed_bindings.append((meta_lbl, lead, "  ", full_meta, g.parent_waiting_subagents))

    if has_subs and not is_collapsed:
        sub_box = ttk.Frame(group_box, style="Card.TFrame")
        sub_box.pack(fill="x", padx=(app.px(8), 0), pady=(0, app.px(3)))
        visible_subs = g.subagents if subs_expanded else g.subagents[:POPUP_MAX_DEFAULT_SUBAGENTS]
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
                title_bindings=title_bindings,
                avail_width=max(app.px(200), avail_width - rail_w - app.px(16)),
            )
            sub_card.pack(side="left", fill="x", expand=True)
        if len(g.subagents) > POPUP_MAX_DEFAULT_SUBAGENTS:
            rem = len(g.subagents) - POPUP_MAX_DEFAULT_SUBAGENTS
            ttk.Button(
                sub_box,
                text="收起子代理 ▴" if subs_expanded else f"展开其余 {rem} 个子代理 ▾",
                style="CompactCardGhost.TButton",
                cursor="hand2",
                command=lambda gk=g.group_key: _toggle_subagents_expanded(app, gk),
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
    popup = getattr(app, "popup", None)
    if isinstance(popup, tk.Misc):
        try:
            if not popup.winfo_exists():
                return
            if is_live_resizing(popup):
                app._popup_dirty = True
                if (coord := get_resize_coordinator(popup, create=False)) is not None:
                    coord.schedule_stage_b("popup_agents_render", lambda: render_popup_agents(app))
                return
            if getattr(app, "_active_view", "overview") != "overview":
                app._popup_dirty = True
                _stop_popup_agent_timers(app)
                return
        except tk.TclError:
            return
    collapsed = getattr(app, "collapsed_agent_groups", set())
    expanded_subs = getattr(app, "_expanded_subagent_groups", set())
    expanded_all = bool(getattr(app, "_agent_groups_expanded_all", False))
    scale = _popup_scale(app, rows_frame)
    sig = (
        id(app.colors),
        round(scale, 3),
        snap.sessions,
        tuple(sorted(collapsed)),
        tuple(sorted(expanded_subs)),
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
    title_bindings: list[tuple[Any, ...]] = app._agent_title_bindings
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
            raw_rw = rows_frame.winfo_width() if rows_frame is not None else 0
            avail_width = max(
                app.px(260),
                raw_rw if raw_rw > 40 else (getattr(app, "_popup_wrap_width", app.px(420)) - app.px(56)),
            )

            existing_widgets: dict[str, tuple[tuple[Any, ...], ttk.Frame, list[Any], list[motion_tk.PulseDriver], list[tuple[Any, ...]], list[tuple[Any, ...]]]] = dict(
                getattr(app, "_agent_group_widgets", {})
            )
            prev_order: tuple[str, ...] = tuple(getattr(app, "_agent_group_order", ()))
            prev_expand_btn: bool = bool(getattr(app, "_agent_has_expand_btn", False))
            visible_groups = groups if expanded_all else groups[:POPUP_MAX_DEFAULT_GROUPS]
            new_order = tuple(g.group_key for g in visible_groups)
            need_expand_btn = len(groups) > POPUP_MAX_DEFAULT_GROUPS
            any_rebuilt = False

            next_widgets: dict[str, Any] = {}
            for g in visible_groups:
                is_collapsed = g.group_key in collapsed
                subs_exp = g.group_key in expanded_subs
                shape = _group_shape(app, g, is_collapsed, scale=scale, subs_expanded=subs_exp)
                prev = existing_widgets.get(g.group_key)
                if prev is not None and prev[0] == shape and prev[1].winfo_exists():
                    _, box, g_icons, g_pulses, g_elapsed, g_titles = prev
                    icon_refs.extend(g_icons)
                    for drv in g_pulses:
                        drv.set_active(True)
                    pulse_drivers.extend(g_pulses)
                    elapsed_bindings.extend(g_elapsed)
                    title_bindings.extend(g_titles)
                    if g.parent is not None and g.subagents:
                        next_angles[g.group_key] = 0.0 if is_collapsed else 90.0
                    next_widgets[g.group_key] = prev
                else:
                    any_rebuilt = True
                    if prev is not None and prev[1].winfo_exists():
                        prev[1].destroy()
                    g_icons = []
                    g_pulses = []
                    g_elapsed = []
                    g_titles = []
                    box = _build_group_widget(
                        app, rows_frame, g,
                        is_collapsed=is_collapsed,
                        subs_expanded=subs_exp,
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
                        title_bindings=g_titles,
                        avail_width=avail_width,
                        bundle=bundle,
                    )
                    box._is_agent_group_box = True
                    icon_refs.extend(g_icons)
                    pulse_drivers.extend(g_pulses)
                    elapsed_bindings.extend(g_elapsed)
                    title_bindings.extend(g_titles)
                    next_widgets[g.group_key] = (shape, box, g_icons, g_pulses, g_elapsed, g_titles)
            for gk, prev in existing_widgets.items():
                if gk not in next_widgets and prev[1].winfo_exists():
                    prev[1].destroy()
                    any_rebuilt = True
            same_order_and_boxes = (
                not any_rebuilt
                and new_order == prev_order
                and need_expand_btn == prev_expand_btn
                and all(bool(entry[1].winfo_manager()) for entry in next_widgets.values())
            )
            if not same_order_and_boxes:
                for child in list(rows_frame.winfo_children()):
                    if not getattr(child, "_is_agent_group_box", False):
                        child.destroy()
                for entry in next_widgets.values():
                    entry[1].pack_forget()
                for idx, entry in enumerate(next_widgets.values()):
                    if idx > 0:
                        HairlineSeam(rows_frame, app.colors).pack(fill="x", pady=app.px(4))
                    entry[1].pack(fill="x")
                if need_expand_btn:
                    def _toggle_expand_all() -> None:
                        app._agent_groups_expanded_all = not bool(
                            getattr(app, "_agent_groups_expanded_all", False)
                        )
                        render_popup_agents(app)

                    ttk.Button(
                        rows_frame,
                        text="收起" if expanded_all else f"展开全部 (+{len(groups) - POPUP_MAX_DEFAULT_GROUPS})",
                        style="CompactCardGhost.TButton",
                        cursor="hand2",
                        command=_toggle_expand_all,
                    ).pack(anchor="w", pady=(app.px(4), 0))
            app._agent_group_widgets = next_widgets
            app._agent_group_order = new_order
            app._agent_has_expand_btn = need_expand_btn
            app._agent_chevron_angles = next_angles
    agent_panel.pack(fill="x", pady=(app.px(8), 0))
    popup_body = getattr(app, "popup_body", None)
    if popup_body is not None and getattr(popup_body, "canvas", None) is not None:
        def _sync_agent_scroll() -> None:
            app._agent_scroll_sync_after = None
            try:
                if popup_body.winfo_exists():
                    popup_body.canvas.configure(scrollregion=popup_body.canvas.bbox("all"))
                    if hasattr(popup_body, "_update_scrollbar"):
                        popup_body._update_scrollbar()
            except tk.TclError:
                pass

        if getattr(app, "_agent_scroll_sync_after", None) is None:
            after_idle = getattr(popup_body, "after_idle", None)
            if callable(after_idle):
                try:
                    app._agent_scroll_sync_after = after_idle(_sync_agent_scroll)
                except tk.TclError:
                    app._agent_scroll_sync_after = None
            else:
                _sync_agent_scroll()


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
