"""Token usage summary helpers and native buttons for the macOS Agent Island."""
from __future__ import annotations

from datetime import UTC, datetime

import AppKit as A

from ..metered.models import MeteredViewState
from ..metered.token_presentation import (
    format_island_compact_token_text,
    format_island_model_rows,
    format_island_token_header,
)
from ..metered.token_stats import TokenIslandSummary, build_token_island_summary
from . import theme as T
from .agent_widgets import measure_label_size
from .widgets import SECONDARY, rect, text_label

_HEADER_ROW_H = 22.0
_MODEL_ROW_H = 20.0
_SECTION_PAD = 6.0


def current_island_token_summary(ui, *, now: datetime | None = None) -> TokenIslandSummary:
    """Build the current ``TokenIslandSummary`` from ``ui.metered_state``."""
    state = getattr(ui, "metered_state", None) or MeteredViewState()
    rt = getattr(ui, "runtime", None)
    sess_start = getattr(rt, "session_started_at", None) if rt is not None else None
    return build_token_island_summary(
        state,
        now=now or datetime.now(UTC),
        session_started_at=sess_start,
    )


def _is_working(ui) -> bool:
    snap = getattr(ui, "agent_snapshot", None)
    if getattr(snap, "has_live_activity", False):
        return True
    return any(getattr(s, "phase", "") in ("running", "waiting_approval") for s in (getattr(snap, "sessions", ()) or ()))


def token_signature(ui, *, summary: TokenIslandSummary | None = None) -> tuple:
    """Return a hashable signature of the island token summary."""
    summary = summary or current_island_token_summary(ui)
    return (
        summary.has_data,
        summary.today_total,
        summary.recent_delta,
        summary.active_model,
        summary.is_live,
        tuple((r.model, r.total_tokens, r.is_active, r.recent_delta) for r in summary.top_models),
    )


def ensure_token_views(ui) -> None:
    """Create reusable compact label and expanded NSButton views on ``ui.island_view``."""
    view = getattr(ui, "island_view", None)
    if view is None:
        return

    compact = text_label(view, "", 0.0, 8.0, 96.0, size=10.5, bold=True, color=SECONDARY, numeric=True)
    compact.setAlignment_(A.NSTextAlignmentRight)
    compact.setHidden_(True)
    ui.island_compact_token = compact

    sep = T.surface(view, 12.0, 0.0, 320.0, 1.0, fill="seam", behind=False)
    sep.setHidden_(True)
    ui.island_token_sep = sep

    def _enable_truncation(btn) -> None:
        if hasattr(btn, "cell"):
            cell = btn.cell()
            if cell is not None:
                cell.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

    hdr = A.NSButton.alloc().initWithFrame_(rect(12.0, 0.0, 320.0, _HEADER_ROW_H))
    hdr.setBordered_(False)
    hdr.setTitle_("")
    hdr.setAlignment_(A.NSTextAlignmentLeft)
    hdr.setFont_(T.sized_font(11.0, "semibold"))
    hdr.setTarget_(ui.actions)
    hdr.setAction_("menuAction:")
    hdr.setIdentifier_("island-open-tokens")
    hdr.setHidden_(True)
    _enable_truncation(hdr)
    view.addSubview_(hdr)
    ui.island_token_header_btn = hdr

    row_btns = []
    for _ in range(3):
        btn = A.NSButton.alloc().initWithFrame_(rect(12.0, 0.0, 320.0, _MODEL_ROW_H))
        btn.setBordered_(False)
        btn.setTitle_("")
        btn.setAlignment_(A.NSTextAlignmentLeft)
        btn.setFont_(T.sized_font(10.5, "regular"))
        btn.setTarget_(ui.actions)
        btn.setAction_("menuAction:")
        btn.setHidden_(True)
        _enable_truncation(btn)
        view.addSubview_(btn)
        row_btns.append(btn)
    ui.island_token_row_btns = row_btns


def clear_token_views(ui) -> None:
    """Hide expanded island token views when rows are cleared."""
    for attr in ("island_token_sep", "island_token_header_btn"):
        v = getattr(ui, attr, None)
        if v is not None:
            v.setHidden_(True)
    for btn in getattr(ui, "island_token_row_btns", ()) or ():
        btn.setHidden_(True)


def compact_token_extra_width(ui, *, summary: TokenIslandSummary | None = None) -> float:
    """Measure compact token suffix width for collapsed island geometry."""
    lbl = getattr(ui, "island_compact_token", None)
    if lbl is None:
        return 0.0
    summary = summary or current_island_token_summary(ui)
    text = format_island_compact_token_text(summary, working=_is_working(ui))
    if not text:
        return 0.0
    lbl.setStringValue_(text)
    w, _ = measure_label_size(lbl, pad_x=2.0)
    return min(112.0, max(36.0, w)) + 6.0


def expanded_token_height(ui, *, summary: TokenIslandSummary | None = None) -> float:
    """Compute vertical height needed for the expanded token summary section."""
    summary = summary or current_island_token_summary(ui)
    if not summary.has_data and not getattr(getattr(ui, "metered_state", None), "accounts", ()):
        return 0.0
    rows = format_island_model_rows(summary)
    return _SECTION_PAD + 1.0 + 4.0 + _HEADER_ROW_H + len(rows) * _MODEL_ROW_H + 4.0


def layout_compact_token(ui, right_edge: float, *, summary: TokenIslandSummary | None = None) -> float:
    """Position compact token suffix to the left of ``right_edge`` and return updated edge."""
    compact = getattr(ui, "island_compact_token", None)
    if compact is None:
        return right_edge
    summary = summary or current_island_token_summary(ui)
    text = format_island_compact_token_text(summary, working=_is_working(ui))
    if not text:
        compact.setHidden_(True)
        return right_edge
    compact.setStringValue_(text)
    cw, _ = measure_label_size(compact, pad_x=2.0)
    cw = min(112.0, max(36.0, cw))
    x = max(32.0, right_edge - cw)
    compact.setFrame_(rect(x, 8.5, cw, 15.0))
    compact.setHidden_(False)
    return x - 6.0


def layout_token_section(
    ui,
    width: float,
    height: float,
    *,
    expanded: bool = True,
    summary: TokenIslandSummary | None = None,
) -> None:
    """Position expanded clickable token summary rows on ``ui.island_view``."""
    _ = expanded
    compact = getattr(ui, "island_compact_token", None)
    hdr = getattr(ui, "island_token_header_btn", None)
    sep = getattr(ui, "island_token_sep", None)
    row_btns = getattr(ui, "island_token_row_btns", ()) or ()

    if compact is not None:
        compact.setHidden_(True)

    summary = summary or current_island_token_summary(ui)
    sec_h = expanded_token_height(ui, summary=summary)
    if sec_h <= 0.0 or hdr is None:
        clear_token_views(ui)
        return

    inner_w = max(80.0, width - 24.0)
    y = height - 28.0 - sec_h + _SECTION_PAD
    if sep is not None:
        sep.setFrame_(rect(12.0, y, inner_w, 1.0))
        sep.setHidden_(False)
    y += 5.0

    left_txt, right_txt = format_island_token_header(summary)
    hdr.setTitle_(f"{left_txt}   {right_txt}")
    hdr.setIdentifier_("island-open-tokens")
    hdr.setFrame_(rect(12.0, y, inner_w, _HEADER_ROW_H))
    hdr.setHidden_(False)
    y += _HEADER_ROW_H

    rows = format_island_model_rows(summary)
    for idx, btn in enumerate(row_btns):
        if idx < len(rows):
            model, label, total_txt, detail_txt, is_active = rows[idx]
            dot = "● " if is_active else ""
            btn.setTitle_(f"{dot}{label}  {total_txt}  ({detail_txt})")
            btn.setIdentifier_(f"island-open-token-model:{model}")
            btn.setFrame_(rect(12.0, y, inner_w, _MODEL_ROW_H))
            btn.setHidden_(False)
            y += _MODEL_ROW_H
        else:
            btn.setHidden_(True)
