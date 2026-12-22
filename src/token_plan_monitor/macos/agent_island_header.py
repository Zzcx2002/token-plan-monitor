"""Header, semantic color, and expanded content layout helpers for macOS Dynamic Island."""
from __future__ import annotations

import AppKit as A

from ..agent.presentation import compute_island_max_rows, group_agent_sessions, island_headline_info
from ..agent.presentation import plan_island_rows as _plan_island_rows
from . import agent_island_tokens as IT
from . import motion as M
from . import theme as T
from .agent_widgets import measure_label_size
from .brand_icons import layout_island_brand_icon
from .widgets import button, rect

_FOOTER_HEIGHT = 34.0
_WHITE_TEXT = A.NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.94)


def clear_island_rows(ui) -> None:
    for ind in getattr(ui, "_island_row_indicators", ()):
        ind.set_phase("none", visible=False)
    if hasattr(ui, "_island_row_indicators"):
        ui._island_row_indicators.clear()
    if hasattr(ui, "_island_row_elapsed_labels"):
        ui._island_row_elapsed_labels.clear()
    for view in getattr(ui, "_island_rows_views", ()):
        if hasattr(view, "removeFromSuperview"):
            view.removeFromSuperview()
    if hasattr(ui, "_island_rows_views"):
        ui._island_rows_views.clear()
    IT.clear_token_views(ui)


def _semantic_island_colors(info, *, has_sessions: bool):
    if not has_sessions:
        return _WHITE_TEXT, None
    if info.phase == "waiting_approval" or getattr(info, "subagent_waiting_count", 0) > 0:
        amber = T.tone("warning")
        return amber, amber
    if info.lead_is_subagent or info.subagent_count > 0:
        purple = T.tone("subagent")
        return purple, purple
    return _WHITE_TEXT, None


def _layout_island_header(ctrl, width: float, info, *, visible: bool, summary=None, has_sessions: bool = True) -> None:
    ui = ctrl._ui
    plan = getattr(ui, "_island_layout_plan", None) or ctrl._fallback_plan(width, 32.0)
    expanded = bool(getattr(ui, "_island_expanded", False))
    pinned = bool(getattr(ui, "_island_pinned", False))
    pin_icon = getattr(ui, "island_pin_icon", None)
    head_color, rim_color = ctrl._semantic_island_colors(info, has_sessions=has_sessions)
    ui.island_headline.setTextColor_(head_color)
    view = getattr(ui, "island_view", None)
    if view is not None and hasattr(view, "set_rim_tint"):
        view.set_rim_tint(rim_color)

    if not expanded and plan.has_notch:
        lx0, _ly, lw, lh = plan.left_wing_rect
        rx0, _ry, rw, rh = plan.right_wing_rect
        mid_y = lh * 0.5

        ui.island_indicator.set_phase(
            info.phase, visible=visible, animate=True, is_subagent=info.lead_is_subagent,
        )
        ui.island_indicator.setFrame_(rect(lx0 + 10.0, mid_y - 7.0, 14.0, 14.0))

        head_max_x = min(lx0 + lw - 4.0, plan.notch_dead_x0)
        head_x = layout_island_brand_icon(
            ui, info.lead_agent_id, lx0 + 27.0, mid_y - 6.5, lx0 + 28.0,
            avail_after_shift=head_max_x - (lx0 + 44.0),
        )
        ui.island_headline.setStringValue_(info.headline or "Agent 运行中")
        ui.island_headline.setFrame_(rect(head_x, mid_y - 8.5, max(12.0, head_max_x - head_x), 17.0))

        min_rx = max(rx0 + 4.0, plan.notch_dead_x1)
        right_edge = rx0 + rw - 10.0
        avail_rx = max(0.0, right_edge - min_rx)

        eff_summary = summary or IT.current_island_token_summary(ui)
        tok_text = IT.format_island_compact_token_text(eff_summary, working=IT._is_working(ui))
        tok_reserve = 0.0
        tok_lbl = getattr(ui, "island_compact_token", None)
        if tok_text and tok_lbl is not None:
            tok_lbl.setStringValue_(tok_text)
            tw_raw, _ = measure_label_size(tok_lbl, pad_x=2.0)
            tok_reserve = min(112.0, max(36.0, tw_raw)) + 6.0

        want_sub = info.subagent_count > 0
        sub_bw = ui.island_subagent_badge.set_count(info.subagent_count, animate=False) if want_sub else 0.0
        sub_need = (sub_bw + 5.0) if want_sub else 0.0

        want_elapsed = bool(info.elapsed)
        el_need = 46.0 if want_elapsed else 0.0

        want_over = info.overflow > 0
        over_w = 0.0
        ow = 0.0
        if want_over:
            ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_w, _ = measure_label_size(ui.island_overflow_label, pad_x=4.0)
            ow = max(26.0, over_w + 10.0)
        over_need = (ow + 5.0) if want_over else 0.0

        badges_need = (over_need if want_over else 0.0) + (sub_need if want_sub else 0.0)
        tok_budget = max(36.0, avail_rx - badges_need) if badges_need > 0 else avail_rx
        show_tok = bool(tok_text and avail_rx >= 34.0 and tok_budget >= 34.0)
        tok_used = min(tok_budget, tok_reserve) if show_tok else 0.0
        rem = max(0.0, avail_rx - tok_used)
        show_over = want_over and rem >= over_need
        if show_over:
            rem -= over_need
        show_sub = want_sub and rem >= sub_need
        if show_sub:
            rem -= sub_need
        show_elapsed = want_elapsed and rem >= el_need

        if show_elapsed:
            ui.island_elapsed.setStringValue_(info.elapsed)
            ui.island_elapsed.setHidden_(False)
            ui.island_elapsed.setFrame_(rect(right_edge - 42.0, mid_y - 8.0, 42.0, 16.0))
            right_edge -= 46.0
        else:
            ui.island_elapsed.setHidden_(True)

        if show_sub:
            live_anim = bool(visible and getattr(ui, "_live_ui", False))
            prev_sub_count = getattr(ui, "_last_island_subagent_count", 0)
            ui.island_subagent_badge.setFrame_(rect(right_edge - sub_bw, mid_y - 9.0, sub_bw, 18.0))
            ui.island_subagent_badge.setHidden_(False)
            if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                M.animate_badge_bump(ui.island_subagent_badge.layer())
            ui._last_island_subagent_count = info.subagent_count
            right_edge -= sub_bw + 5.0
        else:
            ui.island_subagent_badge.setHidden_(True)
            if not want_sub:
                ui._last_island_subagent_count = 0

        if show_over:
            ui.island_overflow.setFrame_(rect(right_edge - ow, mid_y - 9.0, ow, 18.0))
            ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
            ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
            ui.island_overflow.setHidden_(False)
            right_edge -= ow + 5.0
        else:
            ui.island_overflow.setHidden_(True)

        IT.layout_compact_token(
            ui, right_edge, min_x=min_rx, top_y=mid_y - 7.5, summary=eff_summary,
        )
        if pin_icon is not None:
            pin_icon.setHidden_(True)
        return

    if not expanded:
        bx = plan.body_x
        bw_total = plan.body_width
        mid_y = plan.top_offset + plan.body_height * 0.5
        ui.island_indicator.set_phase(
            info.phase, visible=visible, animate=True, is_subagent=info.lead_is_subagent,
        )
        ui.island_indicator.setFrame_(rect(bx + 10.0, mid_y - 7.0, 14.0, 14.0))
        ui.island_headline.setStringValue_(info.headline or "Agent 运行中")

        right_edge = bx + bw_total - 12.0
        if info.elapsed:
            ui.island_elapsed.setStringValue_(info.elapsed)
            ui.island_elapsed.setHidden_(False)
            ui.island_elapsed.setFrame_(rect(right_edge - 42.0, mid_y - 8.0, 42.0, 16.0))
            right_edge -= 46.0
        else:
            ui.island_elapsed.setHidden_(True)

        if info.overflow > 0:
            ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_w, _ = measure_label_size(ui.island_overflow_label, pad_x=4.0)
            ow = max(26.0, over_w + 10.0)
            ui.island_overflow.setFrame_(rect(right_edge - ow, mid_y - 9.0, ow, 18.0))
            ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
            ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
            ui.island_overflow.setHidden_(False)
            right_edge -= ow + 5.0
        else:
            ui.island_overflow.setHidden_(True)

        if info.subagent_count > 0:
            live_anim = bool(visible and getattr(ui, "_live_ui", False))
            prev_sub_count = getattr(ui, "_last_island_subagent_count", 0)
            bw = ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
            ui.island_subagent_badge.setFrame_(rect(right_edge - bw, mid_y - 9.0, bw, 18.0))
            ui.island_subagent_badge.setHidden_(False)
            if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                M.animate_badge_bump(ui.island_subagent_badge.layer())
            ui._last_island_subagent_count = info.subagent_count
            right_edge -= bw + 5.0
        else:
            ui.island_subagent_badge.setHidden_(True)
            ui._last_island_subagent_count = 0

        right_edge = IT.layout_compact_token(
            ui, right_edge, min_x=bx + 58.0, top_y=mid_y - 7.5, summary=summary,
        )
        head_x = layout_island_brand_icon(
            ui, info.lead_agent_id, bx + 28.0, mid_y - 6.5, bx + 30.0,
            avail_after_shift=right_edge - (bx + 45.0),
        )
        ui.island_headline.setFrame_(rect(head_x, mid_y - 8.5, max(20.0, right_edge - head_x), 17.0))
        if pin_icon is not None:
            pin_icon.setHidden_(True)
        return

    # Expanded header layout
    bx = plan.body_x
    bw_total = plan.body_width
    phase = info.phase if has_sessions else "idle"
    ui.island_indicator.set_phase(
        phase, visible=visible, animate=has_sessions, is_subagent=info.lead_is_subagent if has_sessions else False,
    )
    headline_txt = (info.headline or "Agent 运行中") if has_sessions else "灵动岛 · 待机"
    ui.island_headline.setStringValue_(headline_txt)

    if plan.has_notch:
        notch_mid_y = max(14.0, (plan.content_top_y - 6.0) * 0.5)
        ui.island_indicator.setFrame_(rect(bx + 14.0, notch_mid_y - 7.0, 14.0, 14.0))
        notch_right_edge = bx + bw_total - 14.0
        if has_sessions and info.elapsed:
            ui.island_elapsed.setStringValue_(info.elapsed)
            ui.island_elapsed.setHidden_(False)
            ui.island_elapsed.setFrame_(rect(notch_right_edge - 42.0, notch_mid_y - 8.0, 42.0, 16.0))
            notch_right_edge -= 46.0
        else:
            ui.island_elapsed.setHidden_(True)
        if pin_icon is not None:
            if pinned:
                pin_icon.setFrame_(rect(notch_right_edge - 12.0, notch_mid_y - 5.5, 11.0, 11.0))
                pin_icon.setHidden_(False)
            else:
                pin_icon.setHidden_(True)
        hy = plan.content_top_y
        head_right_edge = bx + bw_total - 14.0
        if has_sessions and info.overflow > 0:
            ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_w, _ = measure_label_size(ui.island_overflow_label, pad_x=4.0)
            ow = max(26.0, over_w + 10.0)
            ui.island_overflow.setFrame_(rect(head_right_edge - ow, hy, ow, 18.0))
            ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
            ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
            ui.island_overflow.setHidden_(False)
            head_right_edge -= ow + 5.0
        else:
            ui.island_overflow.setHidden_(True)
        if has_sessions and info.subagent_count > 0:
            live_anim = bool(visible and getattr(ui, "_live_ui", False))
            prev_sub_count = getattr(ui, "_last_island_subagent_count", 0)
            bw_sub = ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
            ui.island_subagent_badge.setFrame_(rect(head_right_edge - bw_sub, hy, bw_sub, 18.0))
            ui.island_subagent_badge.setHidden_(False)
            if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                M.animate_badge_bump(ui.island_subagent_badge.layer())
            ui._last_island_subagent_count = info.subagent_count
            head_right_edge -= bw_sub + 5.0
        else:
            ui.island_subagent_badge.setHidden_(True)
            ui._last_island_subagent_count = 0
        head_x = layout_island_brand_icon(ui, info.lead_agent_id if has_sessions else None, bx + 14.0, hy + 2.5, bx + 14.0)
        ui.island_headline.setFrame_(rect(head_x, hy, max(40.0, head_right_edge - head_x - 4.0), 18.0))
    else:
        hy = plan.content_top_y
        ui.island_indicator.setFrame_(rect(bx + 14.0, hy + 2.0, 14.0, 14.0))
        right_edge = bx + bw_total - 14.0
        if has_sessions and info.elapsed:
            ui.island_elapsed.setStringValue_(info.elapsed)
            ui.island_elapsed.setHidden_(False)
            ui.island_elapsed.setFrame_(rect(right_edge - 42.0, hy + 1.0, 42.0, 16.0))
            right_edge -= 46.0
        else:
            ui.island_elapsed.setHidden_(True)
        if pin_icon is not None:
            if pinned:
                pin_icon.setFrame_(rect(right_edge - 12.0, hy + 3.5, 11.0, 11.0))
                pin_icon.setHidden_(False)
                right_edge -= 16.0
            else:
                pin_icon.setHidden_(True)
        if has_sessions and info.overflow > 0:
            ui.island_overflow_label.setStringValue_(f"+{info.overflow}")
            over_w, _ = measure_label_size(ui.island_overflow_label, pad_x=4.0)
            ow = max(26.0, over_w + 10.0)
            ui.island_overflow.setFrame_(rect(right_edge - ow, hy, ow, 18.0))
            ui.island_overflow_label.setAlignment_(A.NSTextAlignmentCenter)
            ui.island_overflow_label.setFrame_(rect(5.0, 1.5, over_w, 15.0))
            ui.island_overflow.setHidden_(False)
            right_edge -= ow + 5.0
        else:
            ui.island_overflow.setHidden_(True)
        if has_sessions and info.subagent_count > 0:
            live_anim = bool(visible and getattr(ui, "_live_ui", False))
            prev_sub_count = getattr(ui, "_last_island_subagent_count", 0)
            bw_sub = ui.island_subagent_badge.set_count(info.subagent_count, animate=False)
            ui.island_subagent_badge.setFrame_(rect(right_edge - bw_sub, hy, bw_sub, 18.0))
            ui.island_subagent_badge.setHidden_(False)
            if live_anim and prev_sub_count > 0 and info.subagent_count != prev_sub_count:
                M.animate_badge_bump(ui.island_subagent_badge.layer())
            ui._last_island_subagent_count = info.subagent_count
            right_edge -= bw_sub + 5.0
        else:
            ui.island_subagent_badge.setHidden_(True)
            ui._last_island_subagent_count = 0
        head_x = layout_island_brand_icon(ui, info.lead_agent_id if has_sessions else None, bx + 32.0, hy + 2.5, bx + 34.0)
        ui.island_headline.setFrame_(rect(head_x, hy + 0.5, max(24.0, right_edge - head_x - 4.0), 18.0))


def _layout_island_contents(ctrl, width: float, height: float, sessions, *, visible: bool | None = None, summary=None, now=None) -> None:
    ui = ctrl._ui
    snap = getattr(ui, "agent_snapshot", None)
    include_idle = ui.agent_preferences.island_show_idle
    info = island_headline_info(snap, include_idle=include_idle, now=now)
    if visible is None:
        visible = ui.agent_island is not None and ui.agent_island.isVisible()
    has_sessions = bool(sessions)

    ctrl._layout_island_header(width, info, visible=visible, summary=summary, has_sessions=has_sessions)
    ctrl._clear_island_rows()

    if not ui._island_expanded:
        ui.island_rows_container.setHidden_(True)
        ui.island_details_btn.setHidden_(True)
        ui.island_settings_btn.setHidden_(True)
        ui._island_known_sub_keys = {s.session_key for s in sessions if s.is_subagent}
        return

    plan = getattr(ui, "_island_layout_plan", None) or ctrl._fallback_plan(width, height)
    bx = plan.body_x
    bw = plan.body_width
    bh = plan.body_height
    body_bottom_y = plan.top_offset + bh
    rows_y = plan.content_top_y + (24.0 if plan.has_notch else 26.0)
    row_w = max(80.0, bw - 24.0)

    if has_sessions:
        groups = group_agent_sessions(snap, include_idle=include_idle)
        metrics = ctrl._current_island_screen_metrics()
        rows, omitted = _plan_island_rows(groups, compute_island_max_rows(metrics.visible_frame[3]))
        total_rows_h = sum(32.0 if r[0] in ("parent", "orphan") else 26.0 for r in rows) + (22.0 if omitted > 0 else 0.0)
        ui.island_rows_container.setFrame_(rect(bx + 12.0, rows_y, row_w, max(28.0, total_rows_h)))
        ui.island_rows_container.setHidden_(False)

        known_subs = getattr(ui, "_island_known_sub_keys", set())
        new_sub_anim_idx = 0
        next_known_subs: set[str] = set()
        live_ui = bool(visible and getattr(ui, "_live_ui", False))

        ry = 0.0
        for kind, grp, session, has_more_siblings in rows:
            if kind == "parent":
                ry = ctrl._render_island_parent_row(ry, row_w, grp, session, visible=visible)
            elif kind == "sub":
                next_known_subs.add(session.session_key)
                delay: float | None = None
                if live_ui and session.session_key not in known_subs and new_sub_anim_idx < 4:
                    delay = new_sub_anim_idx * 0.035
                    new_sub_anim_idx += 1
                ry = ctrl._render_island_subagent_row(
                    ry, row_w, session,
                    has_more_siblings=has_more_siblings,
                    visible=visible,
                    animate_delay=delay,
                )
            else:
                next_known_subs.add(session.session_key)
                ry = ctrl._render_island_orphan_row(ry, row_w, grp, session, visible=visible)

        ui._island_known_sub_keys = next_known_subs

        if omitted > 0:
            cv = getattr(ui, "island_content_view", None) or ui.island_rows_container.superview() or ui.island_rows_container
            more_btn = button(
                cv,
                f"另有 {omitted} 个会话 · 查看全部 →",
                bx + 12.0, rows_y + ry + 1.0, row_w,
                ui.actions, "island-open-details",
                bezel="recessed", height=20.0,
            )
            more_btn.setFont_(T.sized_font(10.5, "medium"))
            ui._island_rows_views.append(more_btn)
    else:
        ui.island_rows_container.setFrame_(rect(bx + 12.0, rows_y, row_w, 32.0))
        ui.island_rows_container.setHidden_(False)
        ctrl._render_island_idle_row(0.0, row_w)
        ui._island_known_sub_keys = set()

    btn_y = body_bottom_y - 30.0
    ui.island_details_btn.setFrame_(rect(bx + 12.0, btn_y, 84.0, 22.0))
    ui.island_settings_btn.setFrame_(rect(bx + bw - 12.0 - 74.0, btn_y, 74.0, 22.0))
    ui.island_details_btn.setHidden_(False)
    ui.island_settings_btn.setHidden_(False)
    IT.layout_token_section(
        ui, bw, body_bottom_y, expanded=True, summary=summary,
        origin_x=bx, footer_height=_FOOTER_HEIGHT,
    )
