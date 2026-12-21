"""Token usage summary helpers and native buttons for the macOS Agent Island."""
from __future__ import annotations

from datetime import UTC, datetime

import AppKit as A
from objc import python_method, super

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


class AgentIslandTokenHeaderButton(A.NSButton):
    """Transparent NSButton overlay driving split header hover and press states."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._hdr_bg = None
        self._left_lbl = None
        self._right_lbl = None
        self._right_normal_color = SECONDARY
        self._hovered = False
        self._pressed = False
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

    @python_method
    def _apply_style(self) -> None:
        bg = getattr(self, "_hdr_bg", None)
        left_lbl = getattr(self, "_left_lbl", None)
        right_lbl = getattr(self, "_right_lbl", None)
        hovered = bool(getattr(self, "_hovered", False))
        pressed = bool(getattr(self, "_pressed", False))
        if bg is not None:
            if pressed:
                bg.fill = "slot-active"
                bg.border_role = "accent"
                bg.border_width = 0.75
            elif hovered:
                bg.fill = "slot"
                bg.border_role = None
                bg.border_width = 0.0
            else:
                bg.fill = "clear"
                bg.border_role = None
                bg.border_width = 0.0
            bg.setNeedsDisplay_(True)
        if left_lbl is not None:
            left_lbl.setTextColor_(T.ACCENT if (hovered or pressed) else TEXT)
        if right_lbl is not None:
            normal = getattr(self, "_right_normal_color", SECONDARY)
            right_lbl.setTextColor_(T.ACCENT if (hovered or pressed) else normal)
        if hasattr(self, "layer") and bg is not None and bg.layer() is not None:
            bg.layer().setOpacity_(0.85 if pressed else 1.0)

    def mouseEntered_(self, event):
        self._hovered = True
        self._apply_style()

    def mouseExited_(self, event):
        self._hovered = False
        self._pressed = False
        self._apply_style()

    def mouseDown_(self, event):
        self._pressed = True
        self._apply_style()
        try:
            super().mouseDown_(event)
        finally:
            self._pressed = False
            self._apply_style()


class AgentIslandTokenRowButton(A.NSButton):
    """Transparent NSButton overlay that drives Bento slot hover and press highlight."""

    def initWithFrame_(self, frame):
        self = super().initWithFrame_(frame)
        if self is None:
            return None
        self._bento_slot = None
        self._hovered = False
        self._pressed = False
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

    @python_method
    def _apply_slot_style(self) -> None:
        slot = getattr(self, "_bento_slot", None)
        if slot is None:
            return
        hovered = bool(getattr(self, "_hovered", False))
        pressed = bool(getattr(self, "_pressed", False))
        if pressed:
            slot.fill = "slot-active"
            slot.border_role = "accent"
            slot.border_width = 1.0
        elif hovered:
            slot.fill = "slot-active"
            slot.border_role = "accent"
            slot.border_width = 0.75
        else:
            slot.fill = "slot"
            slot.border_role = "hairline"
            slot.border_width = 0.5
        if slot.layer() is not None:
            slot.layer().setOpacity_(0.86 if pressed else 1.0)
        slot.setNeedsDisplay_(True)

    def mouseEntered_(self, event):
        self._hovered = True
        self._apply_slot_style()

    def mouseExited_(self, event):
        self._hovered = False
        self._pressed = False
        self._apply_slot_style()

    def mouseDown_(self, event):
        self._pressed = True
        self._apply_slot_style()
        try:
            super().mouseDown_(event)
        finally:
            self._pressed = False
            self._apply_slot_style()


def current_island_token_summary(ui, *, now: datetime | None = None) -> TokenIslandSummary:
    """Build the current ``TokenIslandSummary`` from ``ui.metered_state``."""
    state = getattr(ui, "metered_state", None) or MeteredViewState()
    precomputed = getattr(state, "island_summary", None)
    if (
        now is None
        and precomputed is not None
        and not precomputed.is_live
        and precomputed.recent_delta == 0
        and state.updated_at is not None
        and state.updated_at.astimezone().date() == datetime.now(UTC).astimezone().date()
    ):
        return precomputed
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

    hdr_bg = T.surface(
        view, 12.0, 0.0, 320.0, _HEADER_ROW_H,
        fill="clear", corner=6.0, border=None, border_width=0.0, behind=False,
    )
    hdr_bg.setHidden_(True)
    hdr_left = text_label(hdr_bg, "", 6.0, 3.0, 200.0, size=11.0, bold=True, color=TEXT)
    hdr_left.setMaximumNumberOfLines_(1)
    hdr_left.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    hdr_right = text_label(hdr_bg, "", 210.0, 3.5, 104.0, size=10.0, bold=False, color=T.ACCENT)
    hdr_right.setAlignment_(A.NSTextAlignmentRight)
    hdr_right.setMaximumNumberOfLines_(1)
    ui.island_token_header_bg = hdr_bg
    ui.island_token_header_left = hdr_left
    ui.island_token_header_right = hdr_right

    hdr = AgentIslandTokenHeaderButton.alloc().initWithFrame_(rect(12.0, 0.0, 320.0, _HEADER_ROW_H))
    hdr._hdr_bg = hdr_bg
    hdr._left_lbl = hdr_left
    hdr._right_lbl = hdr_right
    hdr.setBordered_(False)
    hdr.setTitle_("")
    if hasattr(hdr, "setTransparent_"):
        hdr.setTransparent_(True)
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
        b_icon = BrandIconView.alloc().initWithFrame_(rect(19.0, 6.0, 12.0, 12.0))
        b_icon.setHidden_(True)
        slot.addSubview_(b_icon)
        m_lbl = text_label(slot, "", 35.0, 4.0, 120.0, size=10.5, bold=False, color=TEXT)
        m_lbl.setMaximumNumberOfLines_(1)
        m_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        tot_lbl = text_label(slot, "", 160.0, 4.0, 68.0, size=10.5, bold=True, color=TEXT, numeric=True)
        tot_lbl.setAlignment_(A.NSTextAlignmentRight)
        tot_lbl.setMaximumNumberOfLines_(1)
        det_lbl = text_label(slot, "", 232.0, 4.5, 80.0, size=9.5, color=SECONDARY, numeric=True)
        det_lbl.setAlignment_(A.NSTextAlignmentRight)
        det_lbl.setMaximumNumberOfLines_(1)
        det_lbl.setLineBreakMode_(A.NSLineBreakByClipping)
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
    for attr in ("island_token_sep", "island_token_header_bg", "island_token_header_btn"):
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
    summary = summary if summary is not None else current_island_token_summary(ui)
    if summary is None:
        return 0.0
    rows = format_island_model_rows(summary) if summary.has_data else ()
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
    if right_txt and not right_txt.endswith("▸"):
        right_txt = f"{right_txt} ▸"
    hdr_bg = getattr(ui, "island_token_header_bg", None)
    hdr_left = getattr(ui, "island_token_header_left", None)
    hdr_right = getattr(ui, "island_token_header_right", None)
    right_norm = T.ACCENT if summary.has_data else SECONDARY
    if hdr_bg is not None:
        hdr_bg.fill = "clear"
        hdr_bg.border_role = None
        hdr_bg.border_width = 0.0
        hdr_bg.setFrame_(rect(inner_x, y, inner_w, _HEADER_ROW_H))
        hdr_bg.setHidden_(False)
        hdr_bg.setNeedsDisplay_(True)
    if hdr_right is not None:
        hdr_right.setStringValue_(right_txt)
        hdr_right.setTextColor_(right_norm)
        rw, _ = measure_label_size(hdr_right, pad_x=4.0)
        rw = max(48.0, min(inner_w * 0.48, rw))
        hdr_right.setFrame_(rect(inner_w - 6.0 - rw, 4.0, rw, 14.0))
        hdr_right.setHidden_(False)
        left_w = max(40.0, inner_w - 18.0 - rw)
    else:
        left_w = max(40.0, inner_w - 12.0)
    if hdr_left is not None:
        hdr_left.setStringValue_(left_txt)
        hdr_left.setTextColor_(TEXT)
        hdr_left.setFrame_(rect(6.0, 3.5, left_w, 15.0))
        hdr_left.setHidden_(False)
    hdr._right_normal_color = right_norm
    hdr._hovered = False
    hdr._pressed = False
    hdr.setTitle_("")
    if hasattr(hdr, "setAccessibilityTitle_"):
        hdr.setAccessibilityTitle_(f"{left_txt} {right_txt}".strip())
    hdr.setIdentifier_("island-open-tokens")
    hdr.setFrame_(rect(inner_x, y, inner_w, _HEADER_ROW_H))
    hdr.setHidden_(False)
    y += _HEADER_ROW_H

    rows = format_island_model_rows(summary) if summary.has_data else ()
    row_slots = getattr(ui, "island_token_row_slots", ()) or ()
    for idx, btn in enumerate(row_btns):
        slot_tuple = row_slots[idx] if idx < len(row_slots) else None
        if idx < len(rows):
            model, label, total_txt, detail_txt, is_active = rows[idx]
            dot = "● " if is_active else ""
            btn._hovered = False
            btn._pressed = False
            btn.setTitle_("")
            if hasattr(btn, "setAccessibilityTitle_"):
                btn.setAccessibilityTitle_(f"{dot}{label} {total_txt} ({detail_txt})")
            btn.setIdentifier_(f"island-open-token-model:{model}")
            btn.setFrame_(rect(inner_x, y, inner_w, _MODEL_ROW_H))
            btn.setHidden_(False)
            if slot_tuple is not None:
                slot, dot_view, b_icon, m_lbl, tot_lbl, det_lbl = slot_tuple
                slot.fill = "slot"
                slot.border_role = "hairline"
                slot.border_width = 0.5
                if slot.layer() is not None:
                    slot.layer().setOpacity_(1.0)
                slot.setFrame_(rect(inner_x, y, inner_w, _MODEL_ROW_H))
                slot.setHidden_(False)
                dot_view.fill = "ok-dot" if is_active else "seam"
                dot_view.setHidden_(False)
                M.set_pulse_animation(dot_view.layer(), bool(is_active))
                if dot_view.layer() is not None:
                    dot_view.layer().setOpacity_(1.0 if is_active else 0.55)
                dot_view.setNeedsDisplay_(True)
                name_x = 19.0
                if b_icon.set_brand(model_brand_icon(model), size=12.0, force_dark=True):
                    b_icon.setFrame_(rect(name_x, 6.0, 12.0, 12.0))
                    label_x = name_x + 16.0
                else:
                    label_x = name_x
                tot_lbl.setStringValue_(total_txt)
                raw_tot_w, _ = measure_label_size(tot_lbl, pad_x=4.0)
                tot_w = max(40.0, min(72.0, raw_tot_w))
                tot_x = inner_w - 8.0 - tot_w
                space_mid = max(24.0, (tot_x - 4.0) - label_x)
                m_lbl.setStringValue_(label)
                m_lbl.setFont_(T.sized_font(10.5, "semibold" if is_active else "regular"))
                raw_lbl_w, _ = measure_label_size(m_lbl, pad_x=2.0)
                min_lbl = min(raw_lbl_w, max(48.0, space_mid * 0.42))
                det_avail = space_mid - min_lbl - 6.0
                if detail_txt and det_avail >= 40.0:
                    det_lbl.setStringValue_(detail_txt)
                    raw_det_w, _ = measure_label_size(det_lbl, pad_x=4.0)
                    if raw_det_w <= det_avail:
                        det_x = tot_x - 6.0 - raw_det_w
                        det_lbl.setFrame_(rect(det_x, 5.0, raw_det_w, 14.0))
                        det_lbl.setHidden_(False)
                        lbl_w = max(24.0, det_x - 6.0 - label_x)
                    else:
                        det_lbl.setStringValue_("")
                        det_lbl.setHidden_(True)
                        lbl_w = max(24.0, tot_x - 6.0 - label_x)
                else:
                    det_lbl.setStringValue_("")
                    det_lbl.setHidden_(True)
                    lbl_w = max(24.0, tot_x - 6.0 - label_x)
                m_lbl.setFrame_(rect(label_x, 4.5, lbl_w, 15.0))
                tot_lbl.setFrame_(rect(tot_x, 4.5, tot_w, 15.0))
                slot.setNeedsDisplay_(True)
            y += _MODEL_ROW_H + _MODEL_ROW_GAP
        else:
            btn.setHidden_(True)
            if slot_tuple is not None:
                slot, dot_view, *_ = slot_tuple
                M.set_pulse_animation(dot_view.layer(), False)
                slot.setHidden_(True)
