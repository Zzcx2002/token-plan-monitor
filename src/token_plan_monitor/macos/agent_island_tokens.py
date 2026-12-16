"""Token usage summary helpers and native buttons for the macOS Agent Island."""
from __future__ import annotations

from datetime import UTC, datetime

import AppKit as A
from objc import super

from ..core.brand_icons import model_brand_icon
from ..metered.models import MeteredViewState
from ..metered.token_presentation import (
    format_island_compact_token_text,
    format_island_model_rows,
    format_island_token_header,
)
from ..metered.token_stats import TokenIslandSummary, build_token_island_summary
from . import motion as M
from . import theme as T
from .agent_widgets import measure_label_size
from .brand_icons import BrandIconView
from .widgets import SECONDARY, TEXT, rect, text_label

_HEADER_ROW_H = 22.0
_MODEL_ROW_H = 24.0
_MODEL_ROW_GAP = 3.0
_SECTION_PAD = 6.0


class AgentIslandTokenRowButton(A.NSButton):
    """Transparent NSButton overlay that drives Bento slot hover highlight."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._bento_slot = None
        self._tracking_area = None
        return self

    def updateTrackingAreas(self):
        if getattr(self, "_tracking_area", None) is not None:
            self.removeTrackingArea_(self._tracking_area)
        opts = (
            A.NSTrackingMouseEnteredAndExited
            | A.NSTrackingActiveAlways
            | A.NSTrackingInVisibleRect
        )
        self._tracking_area = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None,
        )
        self.addTrackingArea_(self._tracking_area)
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        slot = getattr(self, "_bento_slot", None)
        if slot is not None:
            slot.fill = "slot-active"
            slot.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        slot = getattr(self, "_bento_slot", None)
        if slot is not None:
            slot.fill = "slot"
            slot.setNeedsDisplay_(True)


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
    """Create reusable compact label and expanded NSButton views on ``ui.island_content_view``."""
    view = getattr(ui, "island_content_view", None) or getattr(ui, "island_view", None)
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
    row_slots = []
    for _ in range(3):
        slot = T.surface(
            view, 12.0, 0.0, 320.0, _MODEL_ROW_H,
            fill="slot", corner=7.0, border="hairline", border_width=0.5, behind=False,
        )
        slot.setHidden_(True)
        dot = T.surface(slot, 8.0, 9.0, 6.0, 6.0, fill="ok-dot", corner="pill", behind=False)
        dot.setHidden_(True)
        b_icon = BrandIconView.alloc().initWithFrame_(rect(9.0, 6.0, 12.0, 12.0))
        b_icon.setHidden_(True)
        slot.addSubview_(b_icon)
        m_lbl = text_label(slot, "", 18.0, 4.0, 120.0, size=10.5, bold=False, color=TEXT)
        m_lbl.setMaximumNumberOfLines_(1)
        m_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        tot_lbl = text_label(slot, "", 140.0, 4.0, 68.0, size=10.5, bold=True, color=TEXT, numeric=True)
        tot_lbl.setAlignment_(A.NSTextAlignmentRight)
        tot_lbl.setMaximumNumberOfLines_(1)
        det_lbl = text_label(slot, "", 212.0, 4.5, 98.0, size=9.5, color=SECONDARY, numeric=True)
        det_lbl.setAlignment_(A.NSTextAlignmentRight)
        det_lbl.setMaximumNumberOfLines_(1)
        det_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        row_slots.append((slot, dot, b_icon, m_lbl, tot_lbl, det_lbl))

        btn = AgentIslandTokenRowButton.alloc().initWithFrame_(rect(12.0, 0.0, 320.0, _MODEL_ROW_H))
        btn._bento_slot = slot
        btn.setBordered_(False)
        btn.setTitle_("")
        btn.setAlignment_(A.NSTextAlignmentLeft)
        btn.setFont_(T.sized_font(10.5, "regular"))
        if hasattr(btn, "setTransparent_"):
            btn.setTransparent_(True)
        btn.setTarget_(ui.actions)
        btn.setAction_("menuAction:")
        btn.setHidden_(True)
        _enable_truncation(btn)
        view.addSubview_(btn)
        row_btns.append(btn)
    ui.island_token_row_slots = row_slots
    ui.island_token_row_btns = row_btns


def clear_token_views(ui) -> None:
    """Hide expanded island token views when rows are cleared."""
    for attr in ("island_token_sep", "island_token_header_btn"):
        v = getattr(ui, attr, None)
        if v is not None:
            v.setHidden_(True)
    for slot, dot, *_ in getattr(ui, "island_token_row_slots", ()) or ():
        M.set_pulse_animation(dot.layer(), False)
        slot.setHidden_(True)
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
    rows_h = len(rows) * _MODEL_ROW_H + max(0, len(rows) - 1) * _MODEL_ROW_GAP
    return _SECTION_PAD + 1.0 + 4.0 + _HEADER_ROW_H + rows_h + 6.0


def layout_compact_token(
    ui,
    right_edge: float,
    *,
    min_x: float = 32.0,
    top_y: float = 8.5,
    summary: TokenIslandSummary | None = None,
) -> float:
    """Position compact token suffix to the left of ``right_edge`` and return updated edge."""
    compact = getattr(ui, "island_compact_token", None)
    if compact is None:
        return right_edge
    avail = right_edge - min_x
    if avail < 34.0:
        compact.setHidden_(True)
        return right_edge
    summary = summary or current_island_token_summary(ui)
    text = format_island_compact_token_text(summary, working=_is_working(ui))
    if not text:
        compact.setHidden_(True)
        return right_edge
    compact.setStringValue_(text)
    cw, _ = measure_label_size(compact, pad_x=2.0)
    cw = min(112.0, max(34.0, cw), avail)
    x = max(min_x, right_edge - cw)
    compact.setFrame_(rect(x, top_y, cw, 15.0))
    compact.setHidden_(False)
    return x - 6.0


def layout_token_section(
    ui,
    width: float,
    height: float,
    *,
    expanded: bool = True,
    summary: TokenIslandSummary | None = None,
    origin_x: float = 0.0,
    footer_height: float = 32.0,
) -> None:
    """Position expanded clickable token summary rows inside the island content container."""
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

    inner_x = origin_x + 12.0
    inner_w = max(80.0, width - 24.0)
    y = height - footer_height - sec_h + _SECTION_PAD
    if sep is not None:
        sep.setFrame_(rect(inner_x, y, inner_w, 1.0))
        sep.setHidden_(False)
    y += 5.0

    left_txt, right_txt = format_island_token_header(summary)
    hdr.setTitle_(f"{left_txt}   {right_txt}")
    hdr.setIdentifier_("island-open-tokens")
    hdr.setFrame_(rect(inner_x, y, inner_w, _HEADER_ROW_H))
    hdr.setHidden_(False)
    y += _HEADER_ROW_H

    rows = format_island_model_rows(summary)
    row_slots = getattr(ui, "island_token_row_slots", ()) or ()
    for idx, btn in enumerate(row_btns):
        slot_tuple = row_slots[idx] if idx < len(row_slots) else None
        if idx < len(rows):
            model, label, total_txt, detail_txt, is_active = rows[idx]
            dot = "● " if is_active else ""
            btn.setTitle_(f"{dot}{label}  {total_txt}  ({detail_txt})")
            btn.setIdentifier_(f"island-open-token-model:{model}")
            btn.setFrame_(rect(inner_x, y, inner_w, _MODEL_ROW_H))
            btn.setHidden_(False)
            if slot_tuple is not None:
                slot, dot_view, b_icon, m_lbl, tot_lbl, det_lbl = slot_tuple
                slot.fill = "slot"
                slot.setFrame_(rect(inner_x, y, inner_w, _MODEL_ROW_H))
                slot.setHidden_(False)
                dot_view.setHidden_(not is_active)
                M.set_pulse_animation(dot_view.layer(), bool(is_active))
                name_x = 18.0 if is_active else 9.0
                if b_icon.set_brand(model_brand_icon(model), size=12.0, force_dark=True):
                    b_icon.setFrame_(rect(name_x, 6.0, 12.0, 12.0))
                    label_x = name_x + 16.0
                else:
                    label_x = name_x
                det_w = min(98.0, max(56.0, inner_w * 0.30))
                tot_w = min(64.0, max(44.0, inner_w * 0.20))
                det_x = inner_w - 8.0 - det_w
                tot_x = det_x - 4.0 - tot_w
                m_lbl.setStringValue_(label)
                m_lbl.setFont_(T.sized_font(10.5, "semibold" if is_active else "regular"))
                m_lbl.setFrame_(rect(label_x, 4.5, max(40.0, tot_x - label_x - 6.0), 15.0))
                tot_lbl.setStringValue_(total_txt)
                tot_lbl.setFrame_(rect(tot_x, 4.5, tot_w, 15.0))
                det_lbl.setStringValue_(detail_txt)
                det_lbl.setFrame_(rect(det_x, 5.0, det_w, 14.0))
                slot.setNeedsDisplay_(True)
            y += _MODEL_ROW_H + _MODEL_ROW_GAP
        else:
            btn.setHidden_(True)
            if slot_tuple is not None:
                slot, dot_view, *_ = slot_tuple
                M.set_pulse_animation(dot_view.layer(), False)
                slot.setHidden_(True)
