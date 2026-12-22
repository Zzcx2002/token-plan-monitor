"""Inline field validation, layout resizing, and account-query state sync for macOS SettingsWindowController."""
from __future__ import annotations

import logging

import Foundation as F
import Quartz

from ..core.settings_rules import account_query_result
from . import motion as M
from . import theme as T
from .collapsible import relayout_sections
from .settings_account_page import refresh_plan_account_popup
from .widgets import SETTINGS_FOOTER_HEIGHT, _stretch, rect, text_label

logger = logging.getLogger(__name__)


def clear_field_errors(ctrl, key: str | None = None, *, page: str | None = None) -> None:
    """Clear inline validation border & caption for one field, one page, or all fields."""
    ui = ctrl._ui
    states = getattr(ui, "_field_error_states", None)
    if not states:
        return
    targets = (
        [key] if key is not None
        else [k for k, st in states.items() if page is None or st.get("page") == page]
    )
    for target_key in targets:
        st = states.pop(target_key, None)
        if not st:
            continue
        err_layer = st.get("layer")
        if err_layer is not None:
            try:
                err_layer.removeFromSuperlayer()
            except (AttributeError, RuntimeError):
                logger.debug("Failed to remove field error layer for %s", target_key, exc_info=True)
        lbl = st.get("label")
        if lbl is not None:
            try:
                lbl.removeFromSuperview()
            except (AttributeError, RuntimeError):
                logger.debug("Failed to remove field error label for %s", target_key, exc_info=True)
        delta = st.get("delta", 0.0)
        if delta:
            for v in st.get("shifted", ()):
                try:
                    f = v.frame()
                    v.setFrameOrigin_(F.NSMakePoint(f.origin.x, f.origin.y - delta))
                except (AttributeError, RuntimeError):
                    logger.debug("Failed to restore shifted view origin for %s", target_key, exc_info=True)
            for v in st.get("expanded", ()):
                try:
                    f = v.frame()
                    v.setFrameSize_(F.NSMakeSize(f.size.width, max(1.0, f.size.height - delta)))
                except (AttributeError, RuntimeError):
                    logger.debug("Failed to restore expanded view size for %s", target_key, exc_info=True)
            body = getattr(ui, "settings_body", None)
            if body is not None and getattr(body, "_collapsible_sections", None):
                relayout_sections(body)


def show_field_error(ctrl, key: str, message: str) -> None:
    """Highlight an invalid field well and render a persistent caption below it."""
    ui = ctrl._ui
    ctrl.clear_field_errors()
    if not message or not key:
        return
    sec = getattr(ui, "_field_sections", {}).get(key)
    if sec is not None and not sec.expanded:
        sec.expand(animate=False)
    wells = getattr(ui, "field_wells", None) or {}
    well = wells.get(key)
    if well is None:
        return
    states = getattr(ui, "_field_error_states", None)
    if states is None:
        states = {}
        ui._field_error_states = states
    err_layer = None
    try:
        host_layer = M.ensure_layer(well)
        if host_layer is not None:
            err_layer = Quartz.CALayer.layer()
            radius = host_layer.cornerRadius() or T.RADIUS_FIELD
            err_layer.setCornerRadius_(radius)
            if hasattr(err_layer, "setCornerCurve_"):
                err_layer.setCornerCurve_(T.CORNER_CURVE)
            err_layer.setBorderWidth_(1.5)
            err_c = T.tone("error")
            captured: list = []
            app = well.effectiveAppearance() if hasattr(well, "effectiveAppearance") else None
            if app is not None and hasattr(app, "performAsCurrentDrawingAppearance_"):
                app.performAsCurrentDrawingAppearance_(lambda: captured.append(err_c.CGColor()))
            err_layer.setBorderColor_(captured[0] if captured else err_c.CGColor())
            err_layer.setFrame_(well.bounds())
            err_layer.setAutoresizingMask_(
                Quartz.kCALayerWidthSizable | Quartz.kCALayerHeightSizable
            )
            host_layer.addSublayer_(err_layer)
    except Exception:
        err_layer = None
    parent = well.superview() if hasattr(well, "superview") else None
    lbl = None
    shifted: list = []
    expanded: list = []
    delta = 0.0
    if parent is not None and hasattr(well, "frame") and hasattr(parent, "subviews"):
        wf = well.frame()
        well_bottom = float(F.NSMaxY(wf))
        lbl = _stretch(text_label(
            parent, message, wf.origin.x, well_bottom + 2.0,
            max(60.0, wf.size.width), role="caption", color=T.tone("error"),
        ))
        lbl.setMaximumNumberOfLines_(2)
        lbl_h = max(14.0, float(ctrl.settings_message_height(lbl)))
        lbl.setFrameSize_(F.NSMakeSize(max(60.0, wf.size.width), lbl_h))
        delta = lbl_h + 2.0
        for sib in list(parent.subviews()):
            if sib is lbl or sib is well:
                continue
            sf = sib.frame()
            if float(sf.origin.y) >= well_bottom - 0.5:
                sib.setFrameOrigin_(F.NSMakePoint(sf.origin.x, sf.origin.y + delta))
                shifted.append(sib)
            elif float(sf.origin.y) <= float(wf.origin.y) + 0.5 and float(F.NSMaxY(sf)) >= well_bottom - 0.5:
                sib.setFrameSize_(F.NSMakeSize(sf.size.width, sf.size.height + delta))
                expanded.append(sib)
        pf = parent.frame()
        parent.setFrameSize_(F.NSMakeSize(pf.size.width, pf.size.height + delta))
        expanded.append(parent)
        body = getattr(ui, "settings_body", None)
        if body is not None and getattr(body, "_collapsible_sections", None):
            relayout_sections(body)
        elif body is not None and body is not parent:
            bf = body.frame()
            body.setFrameSize_(F.NSMakeSize(bf.size.width, bf.size.height + delta))
            expanded.append(body)
    states[key] = {
        "page": getattr(ui, "settings_page", None),
        "layer": err_layer,
        "label": lbl,
        "shifted": shifted,
        "expanded": expanded,
        "delta": delta,
    }


def layout_settings(ctrl) -> None:
    """Follow the settings window size without rebuilding form inputs."""
    ui = ctrl._ui
    if not all(hasattr(ui, name) for name in (
            "settings_root", "settings_scroll", "settings_footer", "settings_body",
            "settings_header_height", "claude_feedback_scroll")):
        return
    size = ui.settings_root.bounds().size
    feedback_height = ui.claude_ctrl._layout_claude_feedback(size.width)
    footer_height = SETTINGS_FOOTER_HEIGHT + feedback_height
    footer_top = size.height - footer_height
    ui.settings_header.setFrame_(rect(0, 0, size.width, ui.settings_header_height))
    if hasattr(ui, "settings_header_seam"):
        ui.settings_header_seam.setFrame_(rect(
            0, ui.settings_header_height - T.SEAM_HEIGHT, size.width, T.SEAM_HEIGHT))
    ui.settings_footer.setFrame_(rect(0, footer_top, size.width, footer_height))
    action_width = 146 if ui.settings_page == "claude" else 112
    action_x = size.width - T.PAGE_INSET - action_width
    button_y = feedback_height + 12
    ui.save_button.setFrame_(rect(action_x, button_y, action_width, T.BUTTON_HEIGHT))
    ui.cancel_button.setFrame_(rect(action_x - T.GUTTER - 86, button_y, 86, T.BUTTON_HEIGHT))
    ui.settings_scroll.setFrame_(rect(
        0, ui.settings_header_height, size.width,
        max(0, footer_top - ui.settings_header_height)))
    clip_width = ui.settings_scroll.contentView().bounds().size.width
    ui.settings_body.setFrameSize_(F.NSMakeSize(
        max(1, clip_width), ui.settings_body.frame().size.height))
    if ui.settings_page == "account":
        ctrl._layout_credential_help()
    elif ui.settings_page == "preferences" and getattr(ui, "quota_style_cards", None):
        field_width = max(1, clip_width - 2 * T.PAGE_INSET)
        card_gap = 10
        card_w = max(120, (field_width - card_gap) / 2)
        card_y = getattr(ui, "_quota_style_cards_y", 0)
        for idx, style_key in enumerate(("ring", "default")):
            card = ui.quota_style_cards.get(style_key)
            if card is not None:
                card.setFrame_(rect(T.PAGE_INSET + idx * (card_w + card_gap), card_y, card_w, 56))


def update_account_query(ctrl, state) -> None:
    ui = ctrl._ui
    if ui._account_query is None:
        return
    query_acct_id = getattr(ui, "_account_query_id", None)
    target_state = state
    if query_acct_id and getattr(ui, "multi_state", None) is not None:
        matched = next(
            (item for item in ui.multi_state.items if item.account_id == query_acct_id),
            None,
        )
        if matched is not None:
            target_state = matched
    result = account_query_result(target_state, ui._account_query)
    if result is None:
        return
    ui._account_query = None
    ui._account_query_id = None
    if not ui.settings.isVisible():
        return
    ctrl.set_account_editable(True)
    if result == "success":
        if "sk" in ui.fields:
            ui.fields["sk"].setStringValue_("")
        ui.settings_messages["account"] = ("连接成功", "ok")
        if ui.storage.load_settings().alert.enabled:
            ui.notifier.request_authorization()
        if ui.settings_page == "account":
            ctrl.close_settings()
            ui.details_ctrl.show_details()
        else:
            refresh_plan_account_popup(ui)
        return
    refresh_plan_account_popup(ui)
    message = "查询来源已切换，请再次查询。" if result == "superseded" else (
        f"已保存，查询失败。{target_state.error or '请稍后重试。'}")
    ui.settings_messages["account"] = (message, "error")
    if ui.settings_page == "account":
        ctrl.render_settings_message()
        if target_state.error_category in ("authentication", "configuration"):
            target_field = "ak" if "ak" in ui.fields else ("sk" if "sk" in ui.fields else None)
            if target_field is not None:
                (ui.__dict__.get("focus_settings_field") or ctrl.focus_settings_field)(target_field)
        elif target_state.error_category == "no_active_plan" and "region" in ui.fields:
            (ui.__dict__.get("focus_settings_field") or ctrl.focus_settings_field)("region")
        else:
            ui.settings.makeFirstResponder_(ui.save_button)
