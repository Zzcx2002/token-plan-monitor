"""Static document section construction and responsive relayout helpers for macOS TokenStatsWindowController."""
from __future__ import annotations

import AppKit as A
import Foundation as F

from ..metered.token_presentation import DIMENSION_COLOR_ROLES
from . import theme as T
from .controls import StatusPill
from .metered_views import SegmentedPillView
from .token_stats_views import (
    CacheHitRingView,
    FourSegmentTokenBarView,
    ModelShareBarView,
    TokenSparklineView,
    TokenStatsViewHelper,
)
from .widgets import SECONDARY, button, rect, text_label

_DIM_LEGEND_ITEMS: tuple[tuple[str, str], ...] = (
    ("input", "输入"),
    ("cache_read", "缓存读"),
    ("cache_write", "缓存写"),
    ("pure_output", "输出"),
    ("reasoning", "思考"),
)


def build_static_document_sections(ctrl, doc, doc_w: float) -> None:
    ctrl._kpi_cards = []
    for idx in range(4):
        card = T.surface(
            doc, 0, 0, 120, 78, fill="card", corner=T.RADIUS_CARD,
            border="hairline", border_width=1.0,
        )
        t_lbl = text_label(card, "", 10.0, 9.0, 100.0, size=10.5, color=SECONDARY)
        v_lbl = text_label(card, "0", 10.0, 26.0, 100.0, size=20.0, bold=True, numeric=True)
        v_lbl.setFont_(T.label_font(role="kpi_hero", numeric=True))
        s_lbl = text_label(card, "", 10.0, 54.0, 100.0, size=10.0, color=SECONDARY, numeric=True)
        for lbl in (t_lbl, v_lbl, s_lbl):
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        d_pill = StatusPill.alloc().initWithFrame_(rect(10.0, 6.0, 48.0, 20.0))
        d_pill.setHidden_(True)
        card.addSubview_(d_pill)
        if idx == 3:
            ring = CacheHitRingView.alloc().initWithFrame_(rect(78.0, 18.0, 36.0, 36.0))
            card.addSubview_(ring)
            ctrl._cache_ring = ring
        ctrl._kpi_cards.append((card, t_lbl, v_lbl, s_lbl, d_pill))

    ctrl._global_card = T.surface(
        doc, 0, 0, doc_w - 2 * T.PAGE_INSET, 240.0,
        fill="card", corner=T.RADIUS_CARD, border="hairline", border_width=1.0,
    )
    ctrl._share_title = text_label(ctrl._global_card, "模型占比", 12.0, 10.0, 160.0, size=11.5, bold=True)
    ctrl._share_bar = ModelShareBarView.alloc().initWithFrame_(rect(12.0, 30.0, 480.0, 34.0))
    ctrl._global_card.addSubview_(ctrl._share_bar)

    ctrl._global_sep1 = T.surface(ctrl._global_card, 12.0, 72.0, 480.0, 1.0, fill="seam", behind=False)

    ctrl._dim_title = text_label(ctrl._global_card, "Token 构成", 12.0, 82.0, 160.0, size=11.5, bold=True)
    ctrl._global_dim_bar = FourSegmentTokenBarView.alloc().initWithFrame_(rect(12.0, 102.0, 480.0, 8.0))
    ctrl._global_card.addSubview_(ctrl._global_dim_bar)

    ctrl._dim_legend_items = []
    lx = 12.0
    for dim_key, dim_label in _DIM_LEGEND_ITEMS:
        mkey = DIMENSION_COLOR_ROLES[dim_key][1]
        dot = T.surface(ctrl._global_card, lx, 118.0, 7.0, 7.0, fill=f"metered-{mkey}", corner="pill", behind=False)
        lbl = text_label(ctrl._global_card, dim_label, lx + 11.0, 114.0, 48.0, size=10.0, color=SECONDARY)
        lbl.setMaximumNumberOfLines_(1)
        ctrl._dim_legend_items.append((dot, lbl))
        lx += 62.0

    ctrl._global_sep2 = T.surface(ctrl._global_card, 12.0, 134.0, 480.0, 1.0, fill="seam", behind=False)

    ctrl._trend_title = text_label(ctrl._global_card, "活跃趋势", 12.0, 144.0, 120.0, size=11.5, bold=True)
    ctrl._mode_toggle = SegmentedPillView.alloc().initWithFrame_(rect(80.0, 141.0, 136.0, 22.0))
    ctrl._mode_toggle.configure(
        ("按维度", "按模型"),
        0 if ctrl._sparkline_mode == "dimension" else 1,
        ctrl._on_sparkline_mode_changed,
    )
    ctrl._mode_toggle.setAccessibilityLabel_("趋势图堆叠模式")
    ctrl._global_card.addSubview_(ctrl._mode_toggle)

    ctrl._sparkline = TokenSparklineView.alloc().initWithFrame_(rect(12.0, 168.0, 480.0, 84.0))
    ctrl._global_card.addSubview_(ctrl._sparkline)

    ctrl._models_header = text_label(doc, "分模型明细", T.PAGE_INSET, 0.0, 240.0, size=12.5, bold=True)

    ctrl._empty_card = T.surface(
        doc, T.PAGE_INSET, 0.0, doc_w - 2 * T.PAGE_INSET, 128.0,
        fill="card", corner=T.RADIUS_CARD, border="hairline", border_width=1.0,
    )
    ctrl._empty_title_lbl = text_label(ctrl._empty_card, "", 16.0, 20.0, 400.0, size=14.0, bold=True, color=T.TEXT)
    ctrl._empty_sub_lbl = text_label(ctrl._empty_card, "", 16.0, 46.0, 400.0, size=12.0, color=SECONDARY)
    ctrl._empty_sub_lbl.setMaximumNumberOfLines_(2)
    ctrl._empty_cta_btn = button(
        ctrl._empty_card, "前往开启本机日志", 16.0, 86.0, 152.0,
        ctrl._ui.actions, "open-metered-settings", accent=True, height=28,
    )
    ctrl._empty_card.setHidden_(True)


def layout_header_controls(ctrl, w: float) -> None:
    range_w = 246.0
    ctrl._range_seg.setFrame_(rect(T.PAGE_INSET, 10.0, range_w, 28.0))
    reset_w = 74.0
    ctrl._reset_btn.setFrame_(rect(w - T.PAGE_INSET - reset_w, 11.0, reset_w, 26.0))
    right_limit = (w - T.PAGE_INSET - reset_w - 8.0) if not ctrl._reset_btn.isHidden() else (w - T.PAGE_INSET)
    left_limit = T.PAGE_INSET + range_w + 8.0
    max_pill_w = max(40.0, right_limit - left_limit)
    pill_w = min(float(ctrl._live_pill.frame().size.width), max_pill_w)
    pill_x = max(left_limit, right_limit - pill_w)
    ctrl._live_pill.setFrame_(rect(pill_x, 14.0, pill_w, 20.0))
    if hasattr(ctrl._live_pill, "_label") and ctrl._live_pill._label is not None:
        lf = ctrl._live_pill._label.frame()
        lbl_w = max(12.0, pill_w - 19.0 - 9.0)
        ctrl._live_pill._label.setMaximumNumberOfLines_(1)
        ctrl._live_pill._label.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        ctrl._live_pill._label.setFrame_(rect(19.0, lf.origin.y, lbl_w, lf.size.height))

    avail_w = max(240.0, w - 2 * T.PAGE_INSET)
    clear_visible = not ctrl._clear_focus_btn.isHidden()
    clear_w = 72.0
    if clear_visible:
        ctrl._clear_focus_btn.setFrame_(rect(w - T.PAGE_INSET - clear_w, 49.0, clear_w, 24.0))
    row2_w = avail_w - (clear_w + 8.0 if clear_visible else 0.0)
    gap = 8.0
    src_w = min(120.0, max(92.0, row2_w * 0.27))
    sort_w = min(114.0, max(96.0, row2_w * 0.28))
    model_w = max(120.0, row2_w - src_w - sort_w - 2 * gap)
    ctrl._model_popup.setFrame_(rect(T.PAGE_INSET, 48.0, model_w, 26.0))
    ctrl._source_popup.setFrame_(rect(T.PAGE_INSET + model_w + gap, 48.0, src_w, 26.0))
    ctrl._sort_popup.setFrame_(rect(T.PAGE_INSET + model_w + src_w + 2 * gap, 48.0, sort_w, 26.0))


def relayout_document(
    ctrl,
    doc_w: float,
    *,
    ordered_keys: list[str] | None = None,
    rebuild_charts: bool = True,
) -> None:
    if not hasattr(ctrl, "_doc") or ctrl._doc is None:
        return
    content_w = max(240.0, doc_w - 2 * T.PAGE_INSET)
    y = 14.0

    gap = 8.0
    two_by_two = doc_w < 640.0
    cols = 2 if two_by_two else 4
    kpi_w = (content_w - (cols - 1) * gap) / float(cols)
    kpi_h = 78.0
    for idx, (card, t_lbl, v_lbl, s_lbl, d_pill) in enumerate(ctrl._kpi_cards):
        col = idx % cols
        row = idx // cols
        cx = T.PAGE_INSET + col * (kpi_w + gap)
        cy = y + row * (kpi_h + gap)
        card.setFrame_(rect(cx, cy, kpi_w, kpi_h))
        text_w = max(40.0, kpi_w - (54.0 if idx == 3 else 18.0))
        title_w = text_w
        if not d_pill.isHidden():
            pw = float(d_pill.frame().size.width)
            d_pill.setFrame_(rect(max(50.0, kpi_w - pw - 8.0), 6.0, pw, 20.0))
            title_w = max(36.0, kpi_w - pw - 22.0)
        t_lbl.setFrame_(rect(10.0, 9.0, title_w, 15.0))
        v_lbl.setFrame_(rect(10.0, 26.0, text_w, 26.0))
        s_lbl.setFrame_(rect(10.0, 54.0, max(40.0, kpi_w - 18.0), 14.0))
        if idx == 3 and ctrl._cache_ring is not None:
            ctrl._cache_ring.setFrame_(rect(kpi_w - 44.0, 18.0, 36.0, 36.0))
    rows = 2 if two_by_two else 1
    y += rows * kpi_h + (rows - 1) * gap + 12.0

    inner_w = max(120.0, content_w - 24.0)
    share_h = ctrl._share_bar.preferred_height(inner_w)
    cy = 10.0
    ctrl._share_title.setFrame_(rect(12.0, cy, inner_w, 16.0))
    cy += 20.0
    ctrl._share_bar.setFrame_(rect(12.0, cy, inner_w, share_h))
    cy += share_h + 10.0
    ctrl._global_sep1.setFrame_(rect(12.0, cy, inner_w, 1.0))
    cy += 9.0
    ctrl._dim_title.setFrame_(rect(12.0, cy, inner_w, 16.0))
    cy += 20.0
    ctrl._global_dim_bar.setFrame_(rect(12.0, cy, inner_w, 8.0))
    cy += 14.0
    lx = 12.0
    step_x = min(72.0, max(54.0, inner_w / max(1, len(ctrl._dim_legend_items))))
    for dot, lbl in ctrl._dim_legend_items:
        dot.setFrame_(rect(lx, cy + 3.5, 7.0, 7.0))
        lbl.setFrame_(rect(lx + 11.0, cy, max(36.0, step_x - 14.0), 15.0))
        lx += step_x
    cy += 22.0
    ctrl._global_sep2.setFrame_(rect(12.0, cy, inner_w, 1.0))
    cy += 9.0
    ctrl._trend_title.setFrame_(rect(12.0, cy + 2.0, 64.0, 16.0))
    ctrl._mode_toggle.setFrame_(rect(78.0, cy - 1.0, 136.0, 22.0))
    cy += 28.0
    ctrl._sparkline.setFrame_(rect(12.0, cy, inner_w, 84.0))
    cy += 84.0 + 12.0
    gh = cy
    ctrl._global_card.setFrame_(rect(T.PAGE_INSET, y, content_w, gh))
    if rebuild_charts and ctrl._last_snapshot is not None and ctrl._last_vm is not None:
        ctrl._share_bar.set_segments(ctrl._last_vm.model_share_segments, on_select=ctrl.focus_token_model)
        ctrl._global_dim_bar.set_segments(ctrl._last_vm.global_segments, animate=False)
        ctrl._sparkline.set_snapshot(ctrl._last_snapshot, mode=ctrl._sparkline_mode, animate=False)
    y += gh + 14.0

    if ordered_keys is not None:
        keys = ordered_keys
    elif ctrl._last_vm is not None:
        keys = [m.model_key for m in ctrl._last_vm.models]
    else:
        keys = list(ctrl._model_cards.keys())
    if keys:
        ctrl._models_header.setFrame_(rect(T.PAGE_INSET, y, content_w, 18.0))
        y += 24.0
        for key in keys:
            view = ctrl._model_cards.get(key)
            if view is None:
                continue
            view.setFrame_(rect(T.PAGE_INSET, y, content_w, TokenStatsViewHelper.CARD_HEIGHT))
            y += TokenStatsViewHelper.CARD_HEIGHT + 10.0
    else:
        eh = 128.0
        ctrl._empty_card.setFrame_(rect(T.PAGE_INSET, y, content_w, eh))
        ctrl._empty_title_lbl.setFrame_(rect(16.0, 20.0, content_w - 32.0, 20.0))
        ctrl._empty_sub_lbl.setFrame_(rect(16.0, 46.0, content_w - 32.0, 34.0))
        y += eh + 12.0

    ctrl._doc.setFrameSize_(F.NSMakeSize(max(240.0, doc_w), y + 8.0))
