"""Floating hover telemetry preview panel for the macOS desktop card."""
from __future__ import annotations

from dataclasses import dataclass

import AppKit as A
import Foundation as F
import Quartz

from ..agent.grouping import group_agent_sessions
from ..agent.presentation import agent_hover_line
from ..core.brand_icons import agent_brand_icon, metered_account_brand_icon, provider_brand_icon
from ..core.plan_presentation import multi_plan_summary_rows, plan_display_title
from ..core.presentation import window_label
from ..metered.presentation import metered_card_view_model, metered_hover_line
from . import motion as M
from . import theme as T
from .brand_icons import add_brand_icon
from .controls import FlippedView
from .widgets import SECONDARY, TEXT, StatusPill, rect, text_label
from .window_views import AppearanceEffectView

HOVER_DELAY_SEC = 0.35
HOVER_ENTER_DURATION = 0.18
HOVER_EXIT_DURATION = 0.12
_PREVIEW_WIDTH = 280.0
_MAX_ROWS = 4


@dataclass(frozen=True)
class CardHoverPreviewData:
    """Pure view-model for the floating card hover preview panel."""

    title: str
    badge: str
    badge_tone: str
    rows: tuple[tuple[str, str, str], ...]
    footer: str
    title_icon: str | None = None
    row_icons: tuple[str | None, ...] = ()
    footer_icon: str | None = None


def build_card_hover_preview_data(ui) -> CardHoverPreviewData:
    """Build compact telemetry rows for plan or metered desktop card hover preview."""
    view_mode = getattr(ui, "view_mode", "plan")
    agent_snap = getattr(ui, "agent_snapshot", None)
    agent_line = agent_hover_line(agent_snap)
    agent_groups = group_agent_sessions(agent_snap, include_idle=False) if agent_line and agent_snap is not None else ()
    agent_icon = agent_brand_icon(agent_groups[0].agent_id) if agent_groups else None

    if view_mode == "metered":
        m_state = getattr(ui, "metered_state", None)
        if m_state is None:
            return CardHoverPreviewData("API 按量监控", "未配置", "muted", (), agent_line, footer_icon=agent_icon)
        vm = metered_card_view_model(m_state)
        row_icons: tuple[str | None, ...] = ()
        if vm.account_rows:
            shown_accts = vm.account_rows[:_MAX_ROWS]
            rows = tuple(
                (r.label, r.primary_value, r.secondary_text or "")
                for r in shown_accts
            )
            row_icons = tuple(metered_account_brand_icon(r.provider, r.account_id) for r in shown_accts)
            if len(vm.account_rows) > _MAX_ROWS:
                rows = rows + ((f"另有 {len(vm.account_rows) - _MAX_ROWS} 个账号", "", ""),)
                row_icons = row_icons + (None,)
            title_icon = (
                metered_account_brand_icon(vm.account_rows[0].provider, vm.account_rows[0].account_id)
                if len(vm.account_rows) == 1 else None
            )
        else:
            rows = tuple((c.title, c.value, c.subtitle) for c in vm.columns[:3])
            single_acct = m_state.accounts[0].config if len(m_state.accounts) == 1 else None
            title_icon = (
                metered_account_brand_icon(single_acct.provider, single_acct.account_id)
                if single_acct is not None else None
            )
        footer = agent_line or metered_hover_line(m_state) or vm.updated_text
        return CardHoverPreviewData(
            vm.title, vm.status_badge, vm.status_tone, rows, footer,
            title_icon=title_icon, row_icons=row_icons, footer_icon=agent_icon if agent_line else None,
        )

    multi = getattr(ui, "multi_state", None)
    if multi is not None and getattr(multi, "has_multiple", False):
        summary_rows = multi_plan_summary_rows(multi)
        shown_plans = summary_rows[:_MAX_ROWS]
        rows = tuple(
            (r.short_label, r.lowest_text, r.readings_summary)
            for r in shown_plans
        )
        row_icons = tuple(provider_brand_icon(r.provider) for r in shown_plans)
        if len(summary_rows) > _MAX_ROWS:
            rows = rows + ((f"另有 {len(summary_rows) - _MAX_ROWS} 个套餐", "", ""),)
            row_icons = row_icons + (None,)
        active = multi.active_state
        title = f"多套餐概览（{len(summary_rows)}）"
        badge = f"当前：{plan_display_title(active, compact=True)}" if active is not None else "全部套餐"
        footer = agent_line or (ui.display.updated if getattr(ui, "display", None) is not None else "")
        return CardHoverPreviewData(
            title, badge, "info", rows, footer,
            title_icon=None,
            row_icons=row_icons,
            footer_icon=agent_icon if agent_line else None,
        )

    state = getattr(ui, "state", None)
    display = getattr(ui, "display", None)
    title = plan_display_title(state) if state is not None else "套餐监控"
    badge = display.status if display is not None else ""
    badge_tone = display.tone if display is not None else "neutral"
    readings = getattr(display, "readings", ()) or ()
    rows = tuple((window_label(r), r.value, r.risk) for r in readings[:_MAX_ROWS])
    footer = agent_line or (display.updated if display is not None else "")
    return CardHoverPreviewData(
        title, badge, badge_tone, rows, footer,
        title_icon=provider_brand_icon(state.provider) if state is not None else None,
        footer_icon=agent_icon if agent_line else None,
    )


def compute_hover_preview_frame(
    card_frame: tuple[float, float, float, float],
    preview_size: tuple[float, float],
    screen_visible_frame: tuple[float, float, float, float],
    *,
    gap: float = 8.0,
) -> tuple[float, float, float, float]:
    """Compute screen-clamped AppKit frame placing preview above card, or below if clipped."""
    cx, cy, cw, ch = card_frame
    pw, ph = preview_size
    vx, vy, vw, vh = screen_visible_frame
    margin = 8.0

    raw_x = cx + (cw - pw) / 2.0
    x = max(vx + margin, min(vx + vw - pw - margin, raw_x))

    above_y = cy + ch + gap
    if above_y + ph <= vy + vh - margin:
        y = above_y
    else:
        below_y = cy - ph - gap
        y = max(vy + margin, min(vy + vh - ph - margin, below_y))
    return (round(x, 1), round(y, 1), round(pw, 1), round(ph, 1))


class CardHoverPreviewPanel:
    """Manages a borderless non-activating floating hover preview NSPanel."""

    def __init__(self) -> None:
        self._panel = None
        self._effect = None
        self._content = None
        self._fade_token = 0

    def _ensure_panel(self) -> None:
        if self._panel is not None:
            return
        panel = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0.0, 0.0, _PREVIEW_WIDTH, 110.0),
            A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered,
            False,
        )
        panel.setReleasedWhenClosed_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(A.NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setLevel_(A.NSFloatingWindowLevel)

        content = FlippedView.alloc().initWithFrame_(rect(0.0, 0.0, _PREVIEW_WIDTH, 110.0))
        content.setWantsLayer_(True)
        effect = AppearanceEffectView.alloc().initWithFrame_(content.bounds())
        effect._on_appearance_change = self.apply_materials
        effect.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        effect.setMaterial_(A.NSVisualEffectMaterialPopover)
        effect.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        effect.setWantsLayer_(True)
        effect.layer().setCornerRadius_(T.RADIUS_CARD)
        effect.layer().setCornerCurve_(T.CORNER_CURVE)
        effect.layer().setMasksToBounds_(True)
        effect.layer().setBorderWidth_(1.0)
        content.addSubview_(effect)
        panel.setContentView_(content)

        self._panel = panel
        self._effect = effect
        self._content = content

    def apply_materials(self) -> None:
        if self._effect is None:
            return
        reduced = A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency()
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._effect.setState_(
                A.NSVisualEffectStateInactive if reduced else A.NSVisualEffectStateActive
            )
            layer = self._effect.layer()
            if layer is not None:
                bg = A.NSColor.windowBackgroundColor() if reduced else A.NSColor.clearColor()
                captured: list = []
                self._effect.effectiveAppearance().performAsCurrentDrawingAppearance_(
                    lambda: captured.append((bg.CGColor(), T.CARD_BORDER.CGColor()))
                )
                if captured:
                    layer.setBackgroundColor_(captured[0][0])
                    layer.setBorderColor_(captured[0][1])
        finally:
            Quartz.CATransaction.commit()

    def show_for_card(self, ui) -> None:
        card = getattr(ui, "card", None)
        if card is None or not card.isVisible():
            return
        self._ensure_panel()
        self._fade_token += 1
        M.cancel_window_fade(self._panel)

        data = build_card_hover_preview_data(ui)
        for view in list(self._content.subviews()):
            if view is not self._effect and hasattr(view, "removeFromSuperview"):
                view.removeFromSuperview()

        pw = _PREVIEW_WIDTH
        pad = 12.0
        y = 10.0

        h_icon = add_brand_icon(self._content, getattr(data, "title_icon", None), pad, y + 1.0, 14.0)
        title_x = pad + 18.0 if h_icon is not None else pad
        title_lbl = text_label(self._content, data.title, title_x, y, max(40.0, pw - title_x - pad - 76.0), role="detail", bold=True, color=TEXT)
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        if data.badge:
            pill = StatusPill.alloc().initWithFrame_(rect(pw - pad - 82.0, y - 1.0, 82.0, 18.0))
            max_pill_w = max(36.0, pw - pad - (title_x + 90.0))
            pill_w = min(pill.set_status(data.badge, data.badge_tone), max_pill_w)
            pill_x = max(title_x + 90.0, pw - pad - pill_w)
            pill.setFrame_(rect(pill_x, y - 1.0, pill_w, 18.0))
            lbl = getattr(pill, "_label", None)
            if lbl is not None:
                lbl_frame = lbl.frame()
                max_lbl_w = max(12.0, pill_w - 28.0)
                if lbl_frame.size.width > max_lbl_w:
                    lbl.setFrameSize_(F.NSMakeSize(max_lbl_w, lbl_frame.size.height))
                    lbl.setMaximumNumberOfLines_(1)
                    lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                pill.setToolTip_(data.badge)
            self._content.addSubview_(pill)
            title_lbl.setFrameSize_(F.NSMakeSize(max(40.0, pill_x - title_x - 6.0), title_lbl.frame().size.height))
        y += 22.0

        row_icons = getattr(data, "row_icons", ())
        for idx, (label_txt, val_txt, meta_txt) in enumerate(data.rows):
            row_box = T.surface(self._content, pad, y, pw - 2 * pad, 24.0, fill="slot", corner=6.0, behind=False)
            r_icon_id = row_icons[idx] if idx < len(row_icons) else None
            r_icon = add_brand_icon(row_box, r_icon_id, 8.0, 5.5, 13.0)
            l_x = 25.0 if r_icon is not None else 8.0
            l_w = 93.0 if r_icon is not None else 110.0
            l_lbl = text_label(row_box, label_txt, l_x, 4.0, l_w, role="caption", bold=True, color=TEXT)
            l_lbl.setMaximumNumberOfLines_(1)
            l_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            r_text = f"{val_txt} · {meta_txt}" if (val_txt and meta_txt) else (val_txt or meta_txt)
            r_lbl = text_label(row_box, r_text, 116.0, 4.0, pw - 2 * pad - 124.0, role="caption", color=SECONDARY, numeric=True)
            r_lbl.setAlignment_(A.NSTextAlignmentRight)
            r_lbl.setMaximumNumberOfLines_(1)
            r_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            y += 28.0

        if data.footer:
            f_icon = add_brand_icon(self._content, getattr(data, "footer_icon", None), pad, y + 3.0, 12.0)
            f_x = pad + 16.0 if f_icon is not None else pad
            f_lbl = text_label(self._content, data.footer, f_x, y + 2.0, pw - f_x - pad, size=10.0, color=SECONDARY, numeric=True)
            f_lbl.setMaximumNumberOfLines_(1)
            f_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            y += 18.0

        ph = max(48.0, y + 8.0)
        self._content.setFrameSize_(F.NSMakeSize(pw, ph))

        cf = card.frame()
        card_rect = (float(cf.origin.x), float(cf.origin.y), float(cf.size.width), float(cf.size.height))
        screen = card.screen() or A.NSScreen.mainScreen()
        if screen is not None:
            vf = screen.visibleFrame()
            vis_rect = (float(vf.origin.x), float(vf.origin.y), float(vf.size.width), float(vf.size.height))
        else:
            vis_rect = (0.0, 0.0, 1440.0, 900.0)
        fx, fy, fw, fh = compute_hover_preview_frame(card_rect, (pw, ph), vis_rect)
        self._panel.setFrame_display_(rect(fx, fy, fw, fh), True)
        self._panel.setLevel_(card.level() + 1 if hasattr(card, "level") else A.NSFloatingWindowLevel)
        if hasattr(card, "collectionBehavior") and hasattr(self._panel, "setCollectionBehavior_"):
            self._panel.setCollectionBehavior_(card.collectionBehavior())
        self.apply_materials()
        self._panel.setAlphaValue_(1.0)
        self._panel.orderFrontRegardless()
        if getattr(ui, "_live_ui", False) and not M.prefers_reduced_motion():
            M.animate_entrance(
                M.ensure_layer(self._content),
                dy=4.0,
                from_scale=0.97,
                fade=True,
                duration=HOVER_ENTER_DURATION,
                timing_fn=M.curve_enter(),
                key="motion.card-hover",
            )

    def hide(self, *, animate: bool = True) -> None:
        if self._panel is None or not self._panel.isVisible():
            return
        self._fade_token += 1
        if animate and not M.prefers_reduced_motion():
            M.fade_out_window(self._panel, duration=HOVER_EXIT_DURATION)
        else:
            M.cancel_window_fade(self._panel)
            self._panel.orderOut_(None)

    def teardown(self) -> None:
        self._fade_token += 1
        if self._panel is not None:
            M.cancel_window_fade(self._panel)
            self._panel.orderOut_(None)
            self._panel = None
        if self._effect is not None and hasattr(self._effect, "_on_appearance_change"):
            self._effect._on_appearance_change = None
        self._effect = None
        self._content = None
