"""Agent activity panel creation and rendering for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from ..agent.presentation import (
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
from .tk_icons import chevron_image, phase_icon_image, subagent_branch_image
from .tk_widgets import RoundedPanel, StatusPill

POPUP_WIDTH = 440


def create_agent_panel(app: Any, container: tk.Misc) -> None:
    app.agent_panel = RoundedPanel(
        container,
        radius=16,
        fill=app.colors["card"],
        outline=None,
        background=app.colors["surface"],
        padding=(12, 10),
    )
    agent_head = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    agent_head.pack(fill="x", pady=(0, app.px(4)))
    ttk.Label(agent_head, text="本地 AI Agent", style="Section.TLabel").pack(side="left")
    app.agent_status_pill = StatusPill(
        agent_head, app.colors, app.font_family, bg_key="card", height=20
    )
    app.agent_status_pill.pack(side="right")
    app.agent_status_label = ttk.Label(
        app.agent_panel.content, text="", style="CardMuted.TLabel"
    )
    app.agent_rows_frame = ttk.Frame(app.agent_panel.content, style="Card.TFrame")
    app.agent_rows_frame.pack(fill="x", pady=(app.px(4), 0))


def render_popup_agents(app: Any) -> None:
    elapsed_bindings: list[tuple[ttk.Label, Any, str, str]] = []
    app._agent_elapsed_bindings = elapsed_bindings
    agent_panel = getattr(app, "agent_panel", None)
    if agent_panel is None:
        return
    prefs = getattr(app, "agent_preferences", None)
    if prefs is not None and not prefs.enabled:
        agent_panel.pack_forget()
        return
    snap = getattr(app, "_agent_snapshot", None)
    rows_frame = getattr(app, "agent_rows_frame", None)
    if snap is None:
        agent_panel.pack_forget()
        return
    pill_text, pill_tone = agent_summary_pill(snap)
    pill = getattr(app, "agent_status_pill", None)
    if pill is not None:
        pill.set_status(pill_text, pill_tone)
        pill.set_pulsing(pill_tone == "info")
    if rows_frame is not None:
        for child in rows_frame.winfo_children():
            child.destroy()
        groups = group_agent_sessions(snap, include_idle=True)
        if not groups:
            ttk.Label(
                rows_frame,
                text="暂无运行中的本地 Agent（可点击设置安装 Hook）",
                style="CardMuted.TLabel",
                wraplength=app.px(POPUP_WIDTH - 90),
            ).pack(anchor="w")
        else:
            collapsed = getattr(app, "collapsed_agent_groups", set())
            icon_refs: list[ImageTk.PhotoImage] = []
            app._agent_panel_icons = icon_refs
            chev_sz = max(10, app.px(11))
            branch_sz = max(10, app.px(11))
            dot_sz = max(8, app.px(9))
            for g in groups[:6]:
                lead = g.parent if g.parent is not None else g.subagents[0]
                is_orphan = g.parent is None
                has_subs = bool(g.parent is not None and g.subagents)
                is_collapsed = g.group_key in collapsed

                row = ttk.Frame(rows_frame, style="Card.TFrame")
                row.pack(fill="x", pady=(0, app.px(3)))
                if has_subs:
                    c_photo = ImageTk.PhotoImage(
                        chevron_image("right" if is_collapsed else "down", chev_sz, app.colors["muted"], background=app.colors["card"]),
                        master=row,
                    )
                    icon_refs.append(c_photo)
                    btn = tk.Label(row, image=c_photo, bg=app.colors["card"], cursor="hand2", borderwidth=0)
                    btn.pack(side="left", padx=(0, app.px(4)))
                    btn.bind("<Button-1>", lambda _e, gk=g.group_key: app.toggle_agent_group_collapse(gk))

                p_color = {
                    "waiting_approval": app.colors["warning"],
                    "running": app.colors["subagent"] if is_orphan else app.colors["accent"],
                    "completed": app.colors["success"],
                }.get(lead.phase, app.colors["muted"])
                p_photo = ImageTk.PhotoImage(
                    phase_icon_image(lead.phase, dot_sz, p_color, background=app.colors["card"]),
                    master=row,
                )
                icon_refs.append(p_photo)
                tk.Label(row, image=p_photo, bg=app.colors["card"], borderwidth=0).pack(side="left", padx=(0, app.px(5)))

                if is_orphan:
                    ttk.Label(row, text=lead.label, style="Card.TLabel").pack(side="left")
                    b_photo = ImageTk.PhotoImage(
                        subagent_branch_image(branch_sz, app.colors["subagent"], background=app.colors["card"]),
                        master=row,
                    )
                    icon_refs.append(b_photo)
                    tk.Label(row, image=b_photo, bg=app.colors["card"], borderwidth=0).pack(side="left", padx=(app.px(4), app.px(2)))
                    ttk.Label(row, text=subagent_display_role(lead), style="CardSubagent.TLabel").pack(side="left")
                else:
                    ttk.Label(row, text=lead.label, style="Card.TLabel").pack(side="left")
                if has_subs:
                    sub_badge = tk.Frame(row, bg=app.colors["subagent_surface"], borderwidth=0, highlightthickness=0)
                    sub_badge.pack(side="left", padx=(app.px(6), 0))
                    b_photo = ImageTk.PhotoImage(
                        subagent_branch_image(branch_sz, app.colors["subagent"], background=app.colors["subagent_surface"]),
                        master=sub_badge,
                    )
                    icon_refs.append(b_photo)
                    tk.Label(sub_badge, image=b_photo, bg=app.colors["subagent_surface"], borderwidth=0).pack(
                        side="left", padx=(app.px(4), app.px(1)), pady=1
                    )
                    tk.Label(
                        sub_badge, text=f"{len(g.subagents)}",
                        bg=app.colors["subagent_surface"], fg=app.colors["subagent"],
                        font=(app.font_family, 8, "bold"), padx=app.px(3), pady=1,
                    ).pack(side="left")
                meta_txt = format_session_meta(lead, include_source=False)
                full_meta = f"  {meta_txt}"
                meta_lbl = ttk.Label(
                    row, text=full_meta, style="CardMuted.TLabel",
                    wraplength=app.px(POPUP_WIDTH - 165),
                )
                meta_lbl.pack(side="left", anchor="w")
                if lead.phase in ("running", "waiting_approval") and lead.started_at is not None:
                    elapsed_bindings.append((meta_lbl, lead, "  ", full_meta))

                if has_subs and not is_collapsed:
                    sub_box = ttk.Frame(rows_frame, style="Card.TFrame")
                    sub_box.pack(fill="x", padx=(app.px(12), 0), pady=(0, app.px(3)))
                    rail = tk.Frame(sub_box, width=max(2, app.px(2)), bg=app.colors["subagent_rail"])
                    rail.pack(side="left", fill="y", padx=(0, app.px(8)))
                    container = ttk.Frame(sub_box, style="Card.TFrame")
                    container.pack(side="left", fill="x", expand=True)
                    for sub in g.subagents[:4]:
                        sub_row = ttk.Frame(container, style="Card.TFrame")
                        sub_row.pack(fill="x", pady=1)
                        sub_meta = format_session_meta(sub, include_source=False)
                        tk.Label(
                            sub_row, text=subagent_display_role(sub),
                            bg=app.colors["subagent_surface"], fg=app.colors["subagent"],
                            font=(app.font_family, 8, "bold"), padx=app.px(5), pady=1,
                        ).pack(side="left", padx=(0, app.px(6)))
                        sub_lbl = ttk.Label(
                            sub_row, text=sub_meta,
                            style="CardMuted.TLabel", wraplength=app.px(POPUP_WIDTH - 150),
                        )
                        sub_lbl.pack(side="left", anchor="w")
                        if sub.phase in ("running", "waiting_approval") and sub.started_at is not None:
                            elapsed_bindings.append((sub_lbl, sub, "", sub_meta))
                    if len(g.subagents) > 4:
                        ttk.Label(
                            container,
                            text=f"另有 {len(g.subagents) - 4} 个子代理",
                            style="CardCaption.TLabel",
                        ).pack(anchor="w", padx=(app.px(18), 0), pady=(2, 0))
            if len(groups) > 6:
                ttk.Label(
                    rows_frame,
                    text=f"另有 {len(groups) - 6} 组会话未展开",
                    style="CardCaption.TLabel",
                ).pack(anchor="w", pady=(3, 0))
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
    for idx, (label, session, prefix, last_text) in enumerate(bindings):
        new_text = f"{prefix}{format_session_meta(session, include_source=False, now=now)}"
        if new_text == last_text:
            continue
        try:
            if not label.winfo_exists():
                continue
            label.configure(text=new_text)
        except tk.TclError:
            continue
        bindings[idx] = (label, session, prefix, new_text)
