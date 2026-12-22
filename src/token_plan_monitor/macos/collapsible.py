"""Unified collapsible section primitive for macOS AppKit settings pages."""
from __future__ import annotations

import AppKit as A
import Foundation as F
import objc

from . import controls as _controls
from . import theme as T
from . import widgets as _w

HEADER_HEIGHT, SEAM_PAD_TOP, BODY_INDENT = 32.0, 4.0, 12.0
_objc_super = getattr(objc, "super", super)
_NSObject = getattr(A, "NSObject", getattr(F, "NSObject", object))


class _CollapsibleTarget(_NSObject):
    def initWithCallback_(self, callback):
        self = _objc_super(_CollapsibleTarget, self).init()
        if self is not None: self._callback = callback  # noqa: E701
        return self

    def toggleSection_(self, _sender):
        if getattr(self, "_callback", None) is not None: self._callback()  # noqa: E701


class CollapsibleSection:
    """Pre-built AppKit disclosure section using pure FlippedView frame stacking (zero NSStackView)."""

    def __init__(
        self, parent, y: float, width: float, title: str, *,
        summary: str = "", summary_tone: str = "default", expanded: bool = False,
        section_key: str | None = None, state_store: dict[str, bool] | None = None,
        page: str | None = None, ctrl=None, on_toggle=None,
    ) -> None:
        self.parent, self.title, self._summary_text, self._summary_tone = parent, title, summary, summary_tone
        self._section_key, self._state_store, self._page, self._ctrl, self._on_toggle = section_key, state_store, page, ctrl, on_toggle
        self.expanded = bool(state_store[section_key]) if (state_store is not None and section_key in state_store) else bool(expanded)
        self.key_views: list = []
        fw, hdr_y = width - 2 * T.PAGE_INSET, SEAM_PAD_TOP + T.SEAM_HEIGHT
        self.header_total = hdr_y + HEADER_HEIGHT
        flipped_cls = getattr(_controls, "FlippedView", A.NSView)
        btn_cls = getattr(_controls, "FocusButton", A.NSButton)
        self.container = _w._stretch(flipped_cls.alloc().initWithFrame_(_w.rect(0, y, width, self.header_total)))
        parent.addSubview_(self.container)
        self.seam = _w._stretch(T.surface(self.container, T.PAGE_INSET, SEAM_PAD_TOP, fw, T.SEAM_HEIGHT, fill="seam", behind=False))
        self.summary_pill = _w._pin_right(T.surface(self.container, width - T.PAGE_INSET - 60, hdr_y + 6, 60, 20, fill="clear", corner="pill", behind=False))
        slbl = A.NSTextField.labelWithString_(summary)
        slbl.setFont_(T.label_font(11))
        slbl.setTextColor_(_w.SECONDARY)
        if hasattr(slbl, "setMaximumNumberOfLines_"): slbl.setMaximumNumberOfLines_(1)  # noqa: E701
        if hasattr(slbl, "setLineBreakMode_"): slbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)  # noqa: E701
        if hasattr(slbl, "cell") and slbl.cell() is not None and hasattr(slbl.cell(), "setUsesSingleLineMode_"):
            slbl.cell().setUsesSingleLineMode_(True)
        if hasattr(slbl, "setAlignment_"): slbl.setAlignment_(A.NSTextAlignmentRight)  # noqa: E701
        slbl.setFrame_(_w.rect(width - T.PAGE_INSET - 56, hdr_y + 8, 56, 16))
        self.container.addSubview_(slbl)
        self.summary_label = _w._pin_right(slbl)
        self._target = _CollapsibleTarget.alloc().initWithCallback_(self.toggle)
        btn = _w._stretch(btn_cls.alloc().initWithFrame_(_w.rect(T.PAGE_INSET, hdr_y, fw, HEADER_HEIGHT)))
        btn.setBordered_(False); btn.setWantsLayer_(True); btn.setButtonType_(A.NSButtonTypeMomentaryChange)  # noqa: E702
        if btn.layer() is not None:
            btn.layer().setCornerRadius_(8.0)
            if hasattr(btn.layer(), "setCornerCurve_"):
                btn.layer().setCornerCurve_(T.CORNER_CURVE)
        btn.setTitle_("  " + title); btn.setFont_(T.sized_font(12.5, "semibold"))  # noqa: E702
        btn.setAlignment_(A.NSTextAlignmentLeft); btn.setImagePosition_(A.NSImageLeft)  # noqa: E702
        btn.setTarget_(self._target); btn.setAction_("toggleSection:"); btn._toggle_target = self._target  # noqa: E702
        self.container.addSubview_(btn)
        self.header_button = btn
        self.guide_rail = T.surface(self.container, T.PAGE_INSET + 4, self.header_total + 4, 2.0, 10.0, fill="seam", corner=1.0, behind=False)
        self.body_view = _w._stretch(flipped_cls.alloc().initWithFrame_(_w.rect(BODY_INDENT, self.header_total, max(1.0, width - BODY_INDENT), 1.0)))
        self.container.addSubview_(self.body_view)
        self.content_width = max(1.0, fw - BODY_INDENT)
        self._apply_header_state()

    def expand(self, *, animate: bool = True) -> None: self.set_expanded(True, animate=animate)  # noqa: E701
    def collapse(self, *, animate: bool = False) -> None: self.set_expanded(False, animate=animate)  # noqa: E701
    def toggle(self) -> None: self.set_expanded(not self.expanded, animate=True)  # noqa: E701
    def set_summary(self, text: str, *, tone: str = "default") -> None: self._summary_text, self._summary_tone = text, tone; self._apply_header_state()  # noqa: E701,E702

    def finish_body(self, bottom_y: float) -> float:
        self.body_view.setFrameSize_(F.NSMakeSize(self.body_view.frame().size.width, max(1.0, float(bottom_y))))
        self._apply_visibility()
        cf = self.container.frame()
        return float(cf.origin.y + cf.size.height)

    def _apply_header_state(self) -> None:
        self.header_button.setImage_(_w.disclosure_image(self.expanded, 11))
        self.header_button.setAccessibilityExpanded_(self.expanded)
        self.header_button.setAccessibilityLabel_(f"收起{self.title}" if self.expanded else f"展开{self.title}")
        show = (not self.expanded) and bool(self._summary_text)
        self.summary_label.setHidden_(not show)
        if not show:
            self.summary_pill.setHidden_(True); return  # noqa: E702
        self.summary_label.setStringValue_(self._summary_text)
        is_pill = self._summary_tone in ("info", "warning")
        self.summary_label.setTextColor_(T.tone(self._summary_tone) if is_pill else _w.SECONDARY)
        cw, hdr_y = float(self.container.frame().size.width), SEAM_PAD_TOP + T.SEAM_HEIGHT
        sz = self.summary_label.attributedStringValue().size()
        pad = 14.0 if is_pill else 0.0
        max_tw = max(40.0, cw - 2 * T.PAGE_INSET - 110.0 - pad)
        tw = min(max_tw, max(24.0, float(sz.width) + 4.0))
        th = max(14.0, min(20.0, float(sz.height) + 2.0))
        pw = tw + pad
        px = max(T.PAGE_INSET + 80.0, cw - T.PAGE_INSET - pw)
        self.summary_pill.setHidden_(not is_pill)
        if is_pill:
            self.summary_pill.fill = f"{self._summary_tone}-tint"
            self.summary_pill.setFrame_(_w.rect(px, hdr_y + 6.0, pw, 20.0)); self.summary_pill.setNeedsDisplay_(True)  # noqa: E702
        self.summary_label.setFrame_(_w.rect(px + (7.0 if is_pill else 0.0), hdr_y + (HEADER_HEIGHT - th) / 2.0, tw, th))

    def _apply_visibility(self) -> float:
        self.body_view.setHidden_(not self.expanded); self.guide_rail.setHidden_(not self.expanded)  # noqa: E702
        body_h = float(self.body_view.frame().size.height)
        self.guide_rail.setFrame_(_w.rect(T.PAGE_INSET + 4, self.header_total + 4, 2.0, max(1.0, body_h - 8.0)))
        total_h = self.header_total + body_h if self.expanded else self.header_total
        self.container.setFrameSize_(F.NSMakeSize(self.container.frame().size.width, total_h))
        return total_h

    def set_expanded(self, value: bool, *, animate: bool = True) -> None:
        target = bool(value)
        if target == self.expanded: return  # noqa: E701
        if self._ctrl is not None and hasattr(self._ctrl, "clear_field_errors"): self._ctrl.clear_field_errors(page=self._page)  # noqa: E701
        self.expanded = target
        if self._state_store is not None and self._section_key is not None: self._state_store[self._section_key] = target  # noqa: E701
        self._apply_header_state()
        relayout_sections(self.parent)
        if target and animate and hasattr(self.body_view, "window") and self.body_view.window() is not None:
            from . import motion as M
            M.animate_disclosure_reveal(M.ensure_layer(self.body_view), opening=True)
        if self._ctrl is not None and hasattr(self._ctrl, "update_settings_key_order"): self._ctrl.update_settings_key_order()  # noqa: E701
        if self._on_toggle is not None: self._on_toggle(target)  # noqa: E701


def register_section(body, section: CollapsibleSection, *, ui=None, fields=()) -> CollapsibleSection:
    sections = getattr(body, "_collapsible_sections", None)
    if sections is None: sections = body._collapsible_sections = []  # noqa: E701
    if section not in sections: sections.append(section)  # noqa: E701
    if ui is not None and fields:
        mapping = getattr(ui, "_field_sections", None)
        if mapping is None: mapping = ui._field_sections = {}  # noqa: E701
        mapping.update(dict.fromkeys(fields, section))
    return section


def relayout_sections(body, sections=None) -> float:
    """Re-stack CollapsibleSections inside a FlippedView body and shift downstream siblings."""
    if body is None:
        return 0.0
    for sec in list(sections) if sections is not None else list(getattr(body, "_collapsible_sections", ())):
        cf = sec.container.frame()
        old_top, old_h = float(cf.origin.y), float(cf.size.height)
        delta = sec._apply_visibility() - old_h
        if abs(delta) > 0.25 and hasattr(body, "subviews"):
            for sib in list(body.subviews()):
                if sib is sec.container:
                    continue
                sf = sib.frame()
                sy, sh = float(sf.origin.y), float(sf.size.height)
                if sy >= old_top + old_h - 0.5:
                    sib.setFrameOrigin_(F.NSMakePoint(sf.origin.x, sy + delta))
                elif sy <= old_top + 0.5 and sy + sh >= old_top + old_h - 0.5:
                    sib.setFrameSize_(F.NSMakeSize(sf.size.width, max(1.0, sh + delta)))
    if callable(getattr(body, "_relayout_hook", None)):
        body._relayout_hook()
    max_y = max((float(s.frame().origin.y + s.frame().size.height) for s in (body.subviews() if hasattr(body, "subviews") else ()) if not (hasattr(s, "isHidden") and s.isHidden())), default=0.0)
    total_h = max(1.0, max_y + float(getattr(body, "_bottom_pad", T.GROUP_GAP)))
    body.setFrameSize_(F.NSMakeSize(body.frame().size.width, total_h))
    return total_h
