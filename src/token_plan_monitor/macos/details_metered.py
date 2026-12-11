"""Metered billing details document renderer for macOS DetailsWindow."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..metered.presentation import format_money, format_tokens, metered_details_view_model
from . import motion as M
from . import theme as T
from .agent_widgets import measure_label_size
from .metered_views import CopyPillButton, StackedBreakdownBar
from .widgets import SECONDARY, TEXT, StatusPill, button, card_surface, label, rect, text_label


def render_metered_details_document(
    ctrl, content, y: float, content_width: float, width: float, *, visible: bool | None = None,
) -> float:
    """Render the API metered billing document into ``content`` and return the new ``y``."""
    vm = metered_details_view_model(ctrl.metered_state)
    card_w = max(1, content_width - T.PAGE_INSET)
    is_visible = ctrl.details.isVisible() if visible is None else bool(visible)

    # 1. Top 3-column KPI Bento row
    kpi_gap = T.BENTO_GAP
    kpi_w = max(1, (card_w - 2 * kpi_gap) / 3.0)
    kpi_h = 64
    for idx, kpi in enumerate(vm.kpis):
        kx = T.PAGE_INSET + idx * (kpi_w + kpi_gap)
        T.surface(content, kx, y, kpi_w, kpi_h, fill="card", corner=T.RADIUS_CARD, behind=True)
        t_lbl = text_label(content, kpi.title, kx + 10, y + 8, max(1, kpi_w - 20), role="caption", color=SECONDARY)
        t_lbl.setMaximumNumberOfLines_(1)
        val_color = TEXT if kpi.tone == "neutral" else T.tone(kpi.tone)
        v_lbl = text_label(
            content, kpi.value, kx + 10, y + 23, max(1, kpi_w - 20),
            role="plan", bold=True, color=val_color, numeric=True,
        )
        v_lbl.setMaximumNumberOfLines_(1)
        v_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        s_lbl = text_label(
            content, kpi.subtitle, kx + 10, y + 44, max(1, kpi_w - 20),
            role="caption", color=SECONDARY, numeric=True,
        )
        s_lbl.setMaximumNumberOfLines_(1)
        s_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    y += kpi_h + T.ROW_GAP

    # 2. Proxy / Passive Log Reader Status Banner
    banner_fill = f"{vm.proxy_tone}-tint" if vm.proxy_tone in ("info", "ok", "error") else "well-inset"
    banner_h = 28 if ctrl.metered_state.proxy_running else 26
    T.surface(content, T.PAGE_INSET, y, card_w, banner_h, fill=banner_fill, corner=7, behind=True)
    banner_color = SECONDARY if vm.proxy_tone == "neutral" else T.tone(vm.proxy_tone)
    copy_right = T.PAGE_INSET + card_w - 8
    if ctrl.metered_state.proxy_running and ctrl.metered_state.proxy_port:
        proxy_acct = next(
            (
                a
                for a in ctrl.metered_state.accounts
                if a.config.enabled and a.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
            ),
            None,
        )
        acct_id = proxy_acct.config.account_id if proxy_acct is not None else "default"
        proxy_url = f"http://127.0.0.1:{ctrl.metered_state.proxy_port}/p/{acct_id}"
        proxy_token = None
        if hasattr(ctrl, "metered_monitor") and ctrl.metered_monitor is not None:
            try:
                proxy_token = ctrl.metered_monitor.get_proxy_token()
            except Exception:
                proxy_token = None
        if proxy_token:
            tok_btn = CopyPillButton.alloc().initWithFrame_(rect(copy_right - 72, y + 4, 72, 20))
            tok_btn.setBezelStyle_(A.NSBezelStyleRounded)
            tok_btn.setFont_(T.sized_font(10.5, "medium"))
            tok_btn.configure("复制令牌", proxy_token)
            content.addSubview_(tok_btn)
            copy_right -= 78
        url_btn = CopyPillButton.alloc().initWithFrame_(rect(copy_right - 72, y + 4, 72, 20))
        url_btn.setBezelStyle_(A.NSBezelStyleRounded)
        url_btn.setFont_(T.sized_font(10.5, "medium"))
        url_btn.configure("复制地址", proxy_url)
        content.addSubview_(url_btn)
        copy_right -= 78
    banner_text_w = max(1, copy_right - (T.PAGE_INSET + 10))
    b_lbl = text_label(
        content, vm.proxy_banner, T.PAGE_INSET + 10, y + 6, banner_text_w,
        role="caption", color=banner_color,
    )
    b_lbl.setMaximumNumberOfLines_(1)
    b_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    y += banner_h + T.GUTTER

    # 3. Empty state or Per-account Cards
    if not vm.accounts:
        start_y = y
        y += T.CARD_PAD
        y += label(content, vm.empty_hint, T.PAGE_INSET + T.GUTTER, y, width, role="body", color=SECONDARY) + T.ROW_GAP
        open_btn = button(
            content, "前往按量设置…", T.PAGE_INSET + T.GUTTER, y, 128,
            ctrl.actions, "open-metered-settings", accent=True, height=28,
        )
        y += open_btn.frame().size.height + T.CARD_PAD
        card_surface(content, start_y, card_w, y - start_y, x=T.PAGE_INSET)
        return y + T.GROUP_GAP

    expanded = getattr(ctrl, "metered_expanded_accounts", set())
    just_expanded = getattr(ctrl, "_just_expanded_metered_account", None)
    ctrl._just_expanded_metered_account = None
    for acct in vm.accounts:
        start_y = y
        y += T.CARD_PAD
        x = T.PAGE_INSET + T.GUTTER

        # Header row: SF Symbol + title + provider/source + balance + status pill
        icon_view = A.NSImageView.alloc().initWithFrame_(rect(x, y + 2, 16, 16))
        sym = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(acct.sf_symbol, acct.provider_label)
        if sym is not None:
            icon_view.setImage_(sym)
            icon_view.setContentTintColor_(T.metered_tone("cost_official"))
        content.addSubview_(icon_view)

        bal_lbl = text_label(
            content, acct.balance_value, x + width - 140, y - 1, 140,
            role="plan", bold=True, color=TEXT, numeric=True,
        )
        bal_lbl.setAlignment_(A.NSTextAlignmentRight)
        bal_lbl.setMaximumNumberOfLines_(1)

        title_lbl = text_label(content, acct.title, x + 22, y, max(1, width - 170), role="kind", bold=True)
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        y += max(20, title_lbl.frame().size.height) + 2

        # Sub-header: provider + source micro-badge + status pill
        pill = StatusPill.alloc().initWithFrame_(rect(x + width - 84, y, 84, 20))
        pill_w = pill.set_status(acct.status_label, acct.status_tone)
        pill.setFrame_(rect(x + width - pill_w, y, pill_w, 20))
        content.addSubview_(pill)
        pill.set_pulsing(acct.status_tone == "info" and is_visible)
        if not hasattr(ctrl, "_details_document_pills"):
            ctrl._details_document_pills = []
        ctrl._details_document_pills.append(pill)
        meta_txt = f"{acct.provider_label} · {acct.source_badge}"
        meta_lbl = text_label(
            content, meta_txt, x + 22, y + 1, max(1, width - pill_w - 30),
            role="caption", color=SECONDARY,
        )
        meta_lbl.setMaximumNumberOfLines_(1)
        meta_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        y += 20

        # Cash / granted / credit breakdown
        if acct.balance_breakdown:
            y += label(
                content, acct.balance_breakdown, x, y, width,
                role="caption", color=SECONDARY, numeric=True,
            ) + 4

        # Points / Credits / Granted Chips (first-class prominence)
        if acct.points_chips:
            chip_x = x
            chip_row_h = 20
            for chip_text in acct.points_chips:
                c_lbl = A.NSTextField.labelWithString_(chip_text)
                c_lbl.setFont_(T.label_font(role="caption", numeric=True))
                c_lbl.setTextColor_(T.metered_tone("points"))
                c_lbl.setMaximumNumberOfLines_(1)
                c_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                measured_w, _ = measure_label_size(c_lbl, pad_x=0.0)
                chip_w = min(width, max(64.0, measured_w + 18.0))
                if chip_x + chip_w > x + width:
                    chip_x = x
                    y += chip_row_h + 4
                chip_bg = T.surface(
                    content, chip_x, y, chip_w, chip_row_h,
                    fill="metered-points-tint", corner=6, behind=False,
                )
                c_lbl.setFrame_(rect(8, 2, max(1, chip_w - 16), 16))
                chip_bg.addSubview_(c_lbl)
                chip_x += chip_w + 6
            y += chip_row_h + 6

        # Spend summary line
        spend_parts = [acct.today_text, acct.month_text]
        if acct.cache_text:
            spend_parts.append(acct.cache_text)
        y += label(content, " · ".join(spend_parts), x, y, width, role="detail", color=TEXT, numeric=True) + 4

        # Optional budget progress bar
        if acct.budget_ratio is not None:
            if acct.budget_text:
                y += label(content, acct.budget_text, x, y, width, role="caption", color=SECONDARY, numeric=True) + 3
            b_track = T.surface(content, x, y, width, 6, fill="well-inset", corner=3, behind=False)
            b_fill_role = "warning-dot" if acct.budget_ratio >= 0.8 else "metered-cost_official"
            T.surface(b_track, 0, 0, max(2.0, width * acct.budget_ratio), 6, fill=b_fill_role, corner=3, behind=False)
            y += 10

        if acct.error_text:
            y += label(content, acct.error_text, x, y, width, role="caption", color=T.tone("error")) + 4

        # Expandable Top Model Breakdown
        if acct.model_rows:
            is_open = acct.account_id in expanded
            arrow = "▾" if is_open else "▸"
            exp_btn = button(
                content, f"模型成本分布 {arrow}", x, y, 124,
                ctrl.actions, f"metered-expand:{acct.account_id}",
                bezel="recessed", height=22,
            )
            exp_btn.setFont_(T.sized_font(11.5, "medium"))
            y += 26
            if is_open:
                detail_box = T.surface(content, x, y, width, 10, fill="well-inset", corner=8, behind=False)
                box_y = 8
                bar = StackedBreakdownBar.alloc().initWithFrame_(rect(10, box_y, max(1, width - 20), 8))
                detail_box.addSubview_(bar)
                bar.set_rows(acct.model_rows)
                box_y += 14
                for m_row in acct.model_rows:
                    m_cost = format_money(m_row.cost, m_row.currency, precise=True)
                    if m_row.has_unpriced and m_row.cost == 0:
                        m_cost = "未配置单价"
                    m_tok = format_tokens(m_row.usage.total_tokens) if m_row.usage.total_tokens else "—"
                    row_lbl = text_label(
                        detail_box, f"{m_row.model}", 10, box_y, max(1, width - 160),
                        role="caption", color=TEXT,
                    )
                    row_lbl.setMaximumNumberOfLines_(1)
                    row_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                    val_lbl = text_label(
                        detail_box, f"{m_tok} · {m_cost}", max(10, width - 150), box_y, 140,
                        role="caption", color=SECONDARY, numeric=True,
                    )
                    val_lbl.setAlignment_(A.NSTextAlignmentRight)
                    box_y += 18
                box_y += 4
                detail_box.setFrameSize_(F.NSMakeSize(width, box_y))
                if just_expanded == acct.account_id and is_visible:
                    M.animate_disclosure_reveal(M.ensure_layer(detail_box), opening=True)
                y += box_y + 4

        y += T.CARD_PAD - 2
        card_surface(content, start_y, card_w, y - start_y, x=T.PAGE_INSET)
        y += T.ROW_GAP

    return y + T.GROUP_GAP
