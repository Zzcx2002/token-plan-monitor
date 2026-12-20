"""Floating hover telemetry preview panel for the macOS desktop card."""
from __future__ import annotations

from dataclasses import dataclass

import AppKit as A
import Foundation as F
import Quartz

from ..agent.presentation import AgentChip, agent_chips
from ..core.brand_icons import agent_brand_icon, metered_account_brand_icon, provider_brand_icon
from ..core.plan_presentation import (
    latest_plan_updated_text,
    multi_plan_summary_rows,
    plan_display_title,
)
from ..core.presentation import (
    QuotaReading,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from ..metered.presentation import format_currency_pairs, metered_card_view_model
from . import motion as M
from . import theme as T
from .brand_icons import add_brand_icon
from .controls import FlippedView
from .quota_bar import QuotaBar
from .widgets import SECONDARY, TEXT, StatusPill, rect, text_label
from .window_views import AppearanceEffectView

HOVER_DELAY_SEC = 0.35
HOVER_ENTER_DURATION = 0.18
HOVER_EXIT_DURATION = 0.12
_PREVIEW_WIDTH = 304.0
_MAX_ROWS = 4
_MAX_METERED_ROWS = 3


@dataclass(frozen=True)
class CardHoverPlanBarRow:
    """Structured quota reading row with inline headroom progress metadata."""

    label: str
    value: str
    used_text: str
    reset: str
    forecast: str
    remaining: float
    threshold: float
    tone: str
    risk: str
    headroom: str
    reading: QuotaReading | None = None


@dataclass(frozen=True)
class CardHoverOtherPlanRow:
    """Compact summary row for a non-active monitored plan."""

    label: str
    summary: str
    tone: str
    icon_id: str | None = None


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
    plan_bars: tuple[CardHoverPlanBarRow, ...] = ()
    empty_copy: tuple[str, str, str] | None = None
    other_plans: tuple[CardHoverOtherPlanRow, ...] = ()
    other_plans_overflow: int = 0
    metered_kpis: tuple[tuple[str, str], ...] = ()
    metered_empty_text: str = ""
    title_fallback_symbol: str | None = None
    row_fallback_symbols: tuple[str | None, ...] = ()
    row_dot_tones: tuple[str, ...] = ()
    row_value_tones: tuple[str, ...] = ()
    extra_rows_note: str = ""
    cross_mode_strip: tuple[str, str, str] | None = None
    agent_chips: tuple[AgentChip, ...] = ()
    agent_overflow: int = 0


def _empty_state_copy(state) -> tuple[str, str, str]:
    if state is None or getattr(state, "status", None) == "unconfigured":
        return "muted", "尚未连接账号", "点击桌面卡片打开设置连接账号"
    if getattr(state, "is_refreshing", False):
        return "info", "正在获取最新容量", "完成后将自动刷新剩余额度"
    if getattr(state, "status", None) == "error":
        return "error", "容量查询失败", "右键卡片可立即重试"
    return "muted", "尚无容量记录", "点击卡片查看详情或右键立即刷新"


def _allow_card_agents(ui) -> bool:
    agent_prefs = getattr(ui, "agent_preferences", None)
    if agent_prefs is None:
        return True
    return bool(getattr(agent_prefs, "enabled", False) and getattr(agent_prefs, "show_on_card", False))


def _resolve_plan_bars(state, display) -> tuple[CardHoverPlanBarRow, ...]:
    readings = getattr(display, "readings", ()) or ()
    threshold = float(getattr(state, "alert_threshold_percent", 10.0) if state is not None else 10.0)
    out: list[CardHoverPlanBarRow] = []
    for row in readings[:_MAX_ROWS]:
        out.append(
            CardHoverPlanBarRow(
                label=window_label(row),
                value=row.value,
                used_text=f"已用 {row.window.used_percent:.1f}%",
                reset=row.reset or "",
                forecast=row.forecast or "",
                remaining=display_remaining(row.window),
                threshold=threshold,
                tone=row.tone,
                risk=row.risk or "",
                headroom=headroom_for_reading(row, threshold),
                reading=row,
            )
        )
    return tuple(out)


def _metered_cross_strip(m_state) -> tuple[str, str, str] | None:
    if m_state is None or not getattr(m_state, "accounts", ()):
        return None
    today_text, _ = format_currency_pairs(m_state.totals_today, approx=m_state.approx_today)
    month_text, _ = format_currency_pairs(m_state.totals_month, approx=m_state.approx_month)
    return ("按量 API", f"今日 {today_text} · 本月 {month_text}", "metered")


def build_card_hover_preview_data(ui) -> CardHoverPreviewData:
    """Build structured telemetry data for plan or metered desktop card hover preview."""
    view_mode = getattr(ui, "view_mode", "plan")
    agent_snap = getattr(ui, "agent_snapshot", None) if _allow_card_agents(ui) else None
    chips, a_overflow = (
        agent_chips(agent_snap, max_visible=2, include_idle=False)
        if agent_snap is not None else ((), 0)
    )
    display = getattr(ui, "display", None)

    if view_mode == "metered":
        m_state = getattr(ui, "metered_state", None)
        plan_readings = getattr(display, "readings", ()) or ()
        cross_strip = (
            (f"套餐 · {' · '.join(f'{window_label(r)} {r.value}' for r in plan_readings)}", "", "muted")
            if plan_readings else None
        )
        if m_state is None or not getattr(m_state, "accounts", ()):
            return CardHoverPreviewData(
                "API 按量监控",
                "未配置",
                "muted",
                (),
                (display.updated if display is not None else ""),
                metered_empty_text="在「按量」设置页添加 API 账号",
                cross_mode_strip=cross_strip,
                agent_chips=chips,
                agent_overflow=a_overflow,
            )

        vm = metered_card_view_model(m_state)
        today_text, _ = format_currency_pairs(m_state.totals_today, approx=m_state.approx_today)
        month_text, _ = format_currency_pairs(m_state.totals_month, approx=m_state.approx_month)
        kpis = (("今日花费", today_text), ("本月累计", month_text))

        row_icons: list[str | None] = []
        row_fallbacks: list[str | None] = []
        row_dot_tones: list[str] = []
        row_val_tones: list[str] = []
        extra_note = ""
        if vm.account_rows:
            shown_accts = vm.account_rows[:_MAX_METERED_ROWS]
            rows_list: list[tuple[str, str, str]] = []
            for r in shown_accts:
                icon = metered_account_brand_icon(r.provider, r.account_id)
                fb = "network" if (icon is None and r.provider == "openai_compatible") else None
                rows_list.append((r.label, r.primary_value, r.secondary_text or ""))
                row_icons.append(icon)
                row_fallbacks.append(fb)
                row_dot_tones.append(r.dot_tone)
                row_val_tones.append(r.primary_tone)
            if len(vm.account_rows) > _MAX_METERED_ROWS:
                extra_note = f"另有 {len(vm.account_rows) - _MAX_METERED_ROWS} 个按量账号"
            rows = tuple(rows_list)
            single_acct = vm.account_rows[0] if len(vm.account_rows) == 1 else None
        else:
            rows = tuple((c.title, c.value, c.subtitle) for c in vm.columns[:3])
            single_acct = m_state.accounts[0].config if len(m_state.accounts) == 1 else None

        if single_acct is not None:
            title_icon = metered_account_brand_icon(single_acct.provider, single_acct.account_id)
            title_fb = "network" if (title_icon is None and single_acct.provider == "openai_compatible") else None
        else:
            title_icon = None
            title_fb = None

        footer = vm.updated_text or (display.updated if display is not None else "")
        return CardHoverPreviewData(
            vm.title,
            vm.status_badge,
            vm.status_tone,
            rows,
            footer,
            title_icon=title_icon,
            row_icons=tuple(row_icons),
            title_fallback_symbol=title_fb,
            row_fallback_symbols=tuple(row_fallbacks),
            row_dot_tones=tuple(row_dot_tones),
            row_value_tones=tuple(row_val_tones),
            extra_rows_note=extra_note,
            metered_kpis=kpis,
            cross_mode_strip=cross_strip,
            agent_chips=chips,
            agent_overflow=a_overflow,
        )

    multi = getattr(ui, "multi_state", None)
    m_state = getattr(ui, "metered_state", None)
    cross_strip = _metered_cross_strip(m_state)
    state = getattr(ui, "state", None)
    active_state = (
        multi.active_state
        if (multi is not None and getattr(multi, "has_multiple", False) and getattr(multi, "active_state", None) is not None)
        else state
    )
    readings = getattr(display, "readings", ()) or ()
    plan_bars = _resolve_plan_bars(active_state, display)
    empty_copy = _empty_state_copy(active_state) if not plan_bars else None
    rows = tuple((window_label(r), r.value, r.risk) for r in readings[:_MAX_ROWS])
    title = plan_display_title(active_state) if active_state is not None else "套餐监控"
    badge = display.status if display is not None else ""
    badge_tone = display.tone if display is not None else "neutral"
    title_icon = provider_brand_icon(active_state.provider) if active_state is not None else None

    other_plans: tuple[CardHoverOtherPlanRow, ...] = ()
    other_overflow = 0
    if multi is not None and getattr(multi, "has_multiple", False):
        summary_rows = tuple(r for r in multi_plan_summary_rows(multi) if not r.is_active)
        shown_other = summary_rows[:_MAX_ROWS]
        other_plans = tuple(
            CardHoverOtherPlanRow(
                label=r.short_label,
                summary=r.lowest_text or r.readings_summary,
                tone=r.tone,
                icon_id=provider_brand_icon(r.provider),
            )
            for r in shown_other
        )
        other_overflow = max(0, len(summary_rows) - _MAX_ROWS)
        footer = (display.updated if (display is not None and display.updated) else "") or latest_plan_updated_text(multi)
    else:
        footer = display.updated if display is not None else ""

    return CardHoverPreviewData(
        title,
        badge,
        badge_tone,
        rows,
        footer,
        title_icon=title_icon,
        plan_bars=plan_bars,
        empty_copy=empty_copy,
        other_plans=other_plans,
        other_plans_overflow=other_overflow,
        cross_mode_strip=cross_strip,
        agent_chips=chips,
        agent_overflow=a_overflow,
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


def _tone_text_color(role: str):
    if role == "neutral":
        return TEXT
    if role == "metered":
        return T.metered_tone("cost_official")
    return T.tone(role) if role in ("ok", "warning", "error", "info") else SECONDARY


def _measure_text_width(text: str, font) -> float:
    if not text:
        return 0.0
    lbl = A.NSTextField.labelWithString_(text)
    lbl.setFont_(font)
    cell_w = float(lbl.cell().cellSizeForBounds_(rect(0.0, 0.0, 10000.0, 10000.0)).width)
    return max(float(lbl.intrinsicContentSize().width), cell_w) + 4.0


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
                    lambda: captured.append((bg.CGColor(), T.HUD_BORDER.CGColor()))
                )
                if captured:
                    layer.setBackgroundColor_(captured[0][0])
                    layer.setBorderColor_(captured[0][1])
                T.apply_layer_scale(layer, T.backing_scale(self._effect))
        finally:
            Quartz.CATransaction.commit()

    def _clear_dynamic_subviews(self) -> None:
        for view in list(self._content.subviews()):
            if view is not self._effect and hasattr(view, "removeFromSuperview"):
                view.removeFromSuperview()

    def _render_plan_bars_slot(self, pad: float, y: float, slot_w: float, data: CardHoverPreviewData) -> float:
        inner_pad = 10.0
        inner_w = max(20.0, slot_w - 2 * inner_pad)
        box = T.surface(self._content, pad, y, slot_w, 40.0, fill="slot", corner=8.0, behind=False)
        by = 9.0
        empty_copy = getattr(data, "empty_copy", None)
        if empty_copy is not None:
            role, primary, hint = empty_copy
            dot = T.surface(box, inner_pad, by + 4.0, 6.0, 6.0, fill=f"{role}-dot", corner="pill", behind=False)
            dot.setAccessibilityElement_(False)
            tx = inner_pad + 13.0
            tw = max(20.0, slot_w - tx - inner_pad)
            p_lbl = text_label(box, primary, tx, by, tw, role="caption", bold=True, color=TEXT)
            p_lbl.setMaximumNumberOfLines_(1)
            p_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            by += 17.0
            h_lbl = text_label(box, hint, tx, by, tw, size=10.5, color=SECONDARY)
            h_lbl.setMaximumNumberOfLines_(1)
            h_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            by += 15.0 + 9.0
            box.setFrameSize_(F.NSMakeSize(slot_w, by))
            return y + by

        for idx, bar_row in enumerate(getattr(data, "plan_bars", ())):
            if idx > 0:
                T.surface(box, inner_pad, by + 5.0, inner_w, T.SEAM_HEIGHT, fill="seam", behind=False)
                by += 11.0
            used_w = _measure_text_width(bar_row.used_text, T.label_font(size=10.0, numeric=True)) + 4.0
            used_lbl = text_label(
                box, bar_row.used_text, slot_w - inner_pad - used_w, by + 1.5, used_w,
                size=10.0, color=SECONDARY, numeric=True,
            )
            used_lbl.setAlignment_(A.NSTextAlignmentRight)
            used_lbl.setMaximumNumberOfLines_(1)

            val_col = TEXT if bar_row.tone == "neutral" else T.tone(bar_row.tone)
            val_w = _measure_text_width(bar_row.value, T.metric_sized(13.0, "bold")) + 4.0
            val_x = slot_w - inner_pad - used_w - 6.0 - val_w
            val_lbl = text_label(
                box, bar_row.value, val_x, by - 1.0, val_w,
                size=13.0, bold=True, color=val_col, numeric=True,
            )
            val_lbl.setAlignment_(A.NSTextAlignmentRight)
            val_lbl.setMaximumNumberOfLines_(1)

            left_limit = val_x - 6.0
            risk_w = 0.0
            if bar_row.risk:
                risk_w = max(24.0, _measure_text_width(bar_row.risk, T.sized_font(9.5, "semibold")) + 10.0)
            name_max_w = max(24.0, left_limit - inner_pad - (risk_w + 5.0 if bar_row.risk else 0.0))
            name_lbl = text_label(box, bar_row.label, inner_pad, by + 1.0, name_max_w, role="caption", bold=True, color=TEXT)
            name_lbl.setMaximumNumberOfLines_(1)
            name_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            if bar_row.risk:
                measured_name = min(name_max_w, _measure_text_width(bar_row.label, name_lbl.font()) + 2.0)
                rx = inner_pad + measured_name + 5.0
                if rx + risk_w <= left_limit + 2.0:
                    r_role = "error" if bar_row.tone == "error" else "warning"
                    r_pill = T.surface(box, rx, by + 0.5, risk_w, 15.0, fill=f"{r_role}-tint", corner="pill", behind=False)
                    r_lbl = text_label(r_pill, bar_row.risk, 0.0, 0.5, risk_w, size=9.5, bold=True, color=T.tone(r_role))
                    r_lbl.setAlignment_(A.NSTextAlignmentCenter)
                    r_lbl.setMaximumNumberOfLines_(1)
            by += 19.0

            bar = QuotaBar.alloc().initWithFrame_(rect(inner_pad, by, inner_w, 5.0))
            bar.setAccessibilityElement_(False)
            if bar_row.reading is not None:
                bar.set_reading(
                    bar_row.reading,
                    threshold_percent=bar_row.threshold,
                    animate=False,
                    show_ticks=False,
                    show_tip=True,
                )
            T.apply_layer_scale(bar.layer(), T.backing_scale(self._content))
            box.addSubview_(bar)
            by += 9.0

            if bar_row.reset or bar_row.forecast:
                f_col = T.tone("error") if bar_row.tone == "error" else T.tone("warning")
                if bar_row.reset and bar_row.forecast:
                    fw = min(inner_w * 0.58, _measure_text_width(bar_row.forecast, T.sized_font(10.0)) + 4.0)
                    f_lbl = text_label(
                        box, bar_row.forecast, slot_w - inner_pad - fw, by, fw,
                        size=10.0, color=f_col, numeric=True,
                    )
                    f_lbl.setAlignment_(A.NSTextAlignmentRight)
                    f_lbl.setMaximumNumberOfLines_(1)
                    f_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                    rw = max(20.0, inner_w - fw - 8.0)
                    r_lbl = text_label(box, bar_row.reset, inner_pad, by, rw, size=10.0, color=SECONDARY, numeric=True)
                    r_lbl.setMaximumNumberOfLines_(1)
                    r_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                else:
                    txt, col = (bar_row.reset, SECONDARY) if bar_row.reset else (bar_row.forecast, f_col)
                    m_lbl = text_label(box, txt, inner_pad, by, inner_w, size=10.0, color=col, numeric=True)
                    m_lbl.setMaximumNumberOfLines_(1)
                    m_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                by += 15.0

        by += 8.0
        box.setFrameSize_(F.NSMakeSize(slot_w, by))
        return y + by

    def _render_other_plans_slot(self, pad: float, y: float, slot_w: float, data: CardHoverPreviewData) -> float:
        inner_pad = 10.0
        inner_w = max(20.0, slot_w - 2 * inner_pad)
        box = T.surface(self._content, pad, y, slot_w, 36.0, fill="slot", corner=8.0, behind=False)
        by = 8.0
        hdr = text_label(box, "其他监控套餐", inner_pad, by, inner_w, size=10.5, color=SECONDARY)
        hdr.setMaximumNumberOfLines_(1)
        by += 17.0
        for row in data.other_plans:
            dot_role = row.tone if row.tone in ("ok", "warning", "error", "info") else "muted"
            T.surface(box, inner_pad, by + 6.0, 6.0, 6.0, fill=f"{dot_role}-dot", corner="pill", behind=False)
            sum_w = min(inner_w * 0.48, max(36.0, _measure_text_width(row.summary, T.sized_font(10.5)) + 4.0))
            sum_col = T.tone("error") if dot_role == "error" else (T.tone("warning") if dot_role == "warning" else TEXT)
            s_lbl = text_label(
                box, row.summary, slot_w - inner_pad - sum_w, by + 1.0, sum_w,
                size=10.5, color=sum_col, numeric=True,
            )
            s_lbl.setAlignment_(A.NSTextAlignmentRight)
            s_lbl.setMaximumNumberOfLines_(1)
            s_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            icon_x = inner_pad + 12.0
            add_brand_icon(box, row.icon_id, icon_x, by + 2.5, 13.0)
            name_x = icon_x + 17.0
            name_w = max(20.0, slot_w - inner_pad - sum_w - 8.0 - name_x)
            n_lbl = text_label(box, row.label, name_x, by + 0.5, name_w, role="caption", bold=True, color=TEXT)
            n_lbl.setMaximumNumberOfLines_(1)
            n_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            by += 20.0
        if data.other_plans_overflow > 0:
            ov = text_label(box, f"另有 {data.other_plans_overflow} 个套餐", inner_pad, by + 1.0, inner_w, size=10.0, color=SECONDARY)
            ov.setMaximumNumberOfLines_(1)
            by += 15.0
        by += 6.0
        box.setFrameSize_(F.NSMakeSize(slot_w, by))
        return y + by

    def _render_metered_slot(self, pad: float, y: float, slot_w: float, data: CardHoverPreviewData) -> float:
        inner_pad = 10.0
        inner_w = max(20.0, slot_w - 2 * inner_pad)
        box = T.surface(self._content, pad, y, slot_w, 36.0, fill="slot", corner=8.0, behind=False)
        if getattr(data, "metered_empty_text", ""):
            lbl = text_label(box, data.metered_empty_text, inner_pad, 10.0, inner_w, role="caption", color=SECONDARY)
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            box.setFrameSize_(F.NSMakeSize(slot_w, 36.0))
            return y + 36.0

        by = 9.0
        metered_kpis = getattr(data, "metered_kpis", ())
        if metered_kpis:
            col_w = max(20.0, (inner_w - 17.0) / 2.0)
            mid_x = inner_pad + col_w + 8.0
            for idx, (k_title, k_val) in enumerate(metered_kpis[:2]):
                kx = inner_pad if idx == 0 else (mid_x + 9.0)
                t_lbl = text_label(box, k_title, kx, by, col_w, size=10.0, color=SECONDARY)
                t_lbl.setMaximumNumberOfLines_(1)
                v_col = T.metered_tone("cost_official") if idx == 0 else TEXT
                v_lbl = text_label(box, k_val, kx, by + 13.0, col_w, size=13.5, bold=True, color=v_col, numeric=True)
                v_lbl.setMaximumNumberOfLines_(1)
                v_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            T.surface(box, mid_x, by + 2.0, 1.0, 28.0, fill="seam", behind=False)
            by += 33.0

        rows = getattr(data, "rows", ())
        row_dot_tones = getattr(data, "row_dot_tones", ())
        row_value_tones = getattr(data, "row_value_tones", ())
        row_icons = getattr(data, "row_icons", ())
        row_fallback_symbols = getattr(data, "row_fallback_symbols", ())
        if rows:
            if metered_kpis:
                T.surface(box, inner_pad, by + 6.0, inner_w, T.SEAM_HEIGHT, fill="seam", behind=False)
                by += 12.0
            for idx, (label_txt, val_txt, meta_txt) in enumerate(rows):
                dot_role = row_dot_tones[idx] if idx < len(row_dot_tones) else "muted"
                val_role = row_value_tones[idx] if idx < len(row_value_tones) else "neutral"
                T.surface(box, inner_pad, by + 6.5, 6.0, 6.0, fill=f"{dot_role}-dot", corner="pill", behind=False)
                r_icon_id = row_icons[idx] if idx < len(row_icons) else None
                r_fb = row_fallback_symbols[idx] if idx < len(row_fallback_symbols) else None
                icon_x = inner_pad + 12.0
                add_brand_icon(
                    box,
                    r_icon_id,
                    icon_x,
                    by + 3.0,
                    13.0,
                    fallback_symbol=r_fb,
                    fallback_tint=SECONDARY,
                )
                # Fixed text column offset whether icon is brand PNG or SF Symbol fallback.
                name_x = icon_x + 17.0
                r_text = val_txt or meta_txt
                r_w = min(inner_w * 0.46, max(44.0, _measure_text_width(r_text, T.sized_font(10.5)) + 4.0))
                r_lbl = text_label(
                    box, r_text, slot_w - inner_pad - r_w, by + 1.5, r_w,
                    size=10.5, color=_tone_text_color(val_role), numeric=True,
                )
                r_lbl.setAlignment_(A.NSTextAlignmentRight)
                r_lbl.setMaximumNumberOfLines_(1)
                r_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                l_w = max(20.0, slot_w - inner_pad - r_w - 8.0 - name_x)
                l_lbl = text_label(box, label_txt, name_x, by + 1.0, l_w, role="caption", bold=True, color=TEXT)
                l_lbl.setMaximumNumberOfLines_(1)
                l_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
                by += 21.0
            if getattr(data, "extra_rows_note", ""):
                ov = text_label(box, data.extra_rows_note, inner_pad, by + 1.0, inner_w, size=10.0, color=SECONDARY)
                ov.setMaximumNumberOfLines_(1)
                by += 15.0

        by += 8.0
        box.setFrameSize_(F.NSMakeSize(slot_w, by))
        return y + by

    def _render_agent_strip(self, pad: float, y: float, slot_w: float, chips: tuple[AgentChip, ...], overflow: int) -> float:
        x = pad
        right_x = pad + slot_w
        pill_h = 19.0
        hidden = overflow
        for idx, chip in enumerate(chips):
            if chip.is_subagent:
                base_text = f"{chip.short_label} · {chip.subagent_type} {chip.phase_label}"
            elif chip.lead_is_subagent:
                base_text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
            else:
                base_text = f"{chip.short_label} {chip.phase_label}"
            trailing_sub = (not chip.is_subagent) and (
                chip.subagent_count > 1 if chip.lead_is_subagent else chip.subagent_count > 0
            )
            sub_txt = f"↳{chip.subagent_count}" if trailing_sub else ""
            brand_id = agent_brand_icon(chip.agent_id)
            brand_w = 13.0 if brand_id else 0.0
            sub_w = (_measure_text_width(sub_txt, T.sized_font(9.5, "semibold")) + 5.0) if sub_txt else 0.0
            extra_after = hidden + (len(chips) - idx - 1)
            ov_w = (_measure_text_width(f"+{extra_after}", T.sized_font(10.0, "semibold")) + 12.0) if extra_after > 0 else 0.0
            avail = right_x - x - ov_w
            max_txt_w = avail - 20.0 - brand_w - sub_w
            if idx > 0 and max_txt_w < 36.0:
                hidden += len(chips) - idx
                break
            measured_w = _measure_text_width(base_text, T.sized_font(10.0, "medium")) + 2.0
            txt_w = min(max(24.0, max_txt_w), measured_w)
            pill_w = min(right_x - x, max(28.0, txt_w + 20.0 + brand_w + sub_w))

            if chip.tone_role == "warning" or chip.phase == "waiting_approval":
                dot_role, fill_role = "warning", "warning-tint"
            elif chip.tone_role == "ok" or chip.phase == "completed":
                dot_role, fill_role = "ok", "ok-tint"
            elif chip.is_subagent or chip.lead_is_subagent:
                dot_role, fill_role = "subagent", "subagent-tint"
            elif chip.tone_role == "info":
                dot_role, fill_role = "info", "info-tint"
            else:
                dot_role, fill_role = "muted", "well-inset"

            pill = T.surface(self._content, x, y, pill_w, pill_h, fill=fill_role, corner="pill", behind=False)
            T.surface(pill, 6.0, (pill_h - 6.0) / 2.0, 6.0, 6.0, fill=f"{dot_role}-dot", corner="pill", behind=False)
            tx = 15.0
            if brand_id:
                add_brand_icon(pill, brand_id, tx, (pill_h - 10.0) / 2.0, 10.0)
                tx += brand_w
            lbl = text_label(pill, base_text, tx, 2.5, txt_w, size=10.0, color=TEXT)
            lbl.setFont_(T.sized_font(10.0, "medium"))
            lbl.setMaximumNumberOfLines_(1)
            lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            if sub_txt:
                sub_col = T.tone("warning") if chip.subagent_waiting_count > 0 else T.tone("subagent")
                s_lbl = text_label(pill, sub_txt, tx + txt_w + 3.0, 3.0, sub_w, size=9.5, bold=True, color=sub_col, numeric=True)
                s_lbl.setMaximumNumberOfLines_(1)
            x += pill_w + 6.0

        if hidden > 0 and x + 16.0 <= right_x:
            ov = text_label(self._content, f"+{hidden}", x + 1.0, y + 2.5, max(16.0, right_x - x), size=10.0, bold=True, color=SECONDARY, numeric=True)
            ov.setMaximumNumberOfLines_(1)
        return y + pill_h

    def _render_and_position(self, ui, *, animate: bool) -> None:
        card = getattr(ui, "card", None)
        if card is None or not card.isVisible():
            return
        self._ensure_panel()
        self._clear_dynamic_subviews()

        data = build_card_hover_preview_data(ui)
        pw = _PREVIEW_WIDTH
        pad = 12.0
        slot_w = pw - 2 * pad
        y = 10.0

        h_icon = add_brand_icon(
            self._content,
            getattr(data, "title_icon", None),
            pad,
            y + 1.5,
            14.0,
            fallback_symbol=getattr(data, "title_fallback_symbol", None),
            fallback_tint=SECONDARY,
        )
        title_x = pad + 18.0 if h_icon is not None else pad
        title_lbl = text_label(
            self._content, data.title, title_x, y, max(40.0, pw - title_x - pad - 76.0),
            role="detail", bold=True, color=TEXT,
        )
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
        y += 24.0

        view_mode = getattr(ui, "view_mode", "plan")
        if view_mode == "metered":
            y = self._render_metered_slot(pad, y, slot_w, data)
        else:
            y = self._render_plan_bars_slot(pad, y, slot_w, data)
            if getattr(data, "other_plans", ()):
                y += 7.0
                y = self._render_other_plans_slot(pad, y, slot_w, data)

        cross_mode_strip = getattr(data, "cross_mode_strip", None)
        has_cross = cross_mode_strip is not None
        if has_cross:
            c_left, c_right, c_tone = cross_mode_strip
            y += 7.0
            if c_right:
                lw = min(slot_w * 0.35, _measure_text_width(c_left, T.sized_font(10.0)) + 4.0)
                ll = text_label(self._content, c_left, pad, y, lw, size=10.0, color=SECONDARY)
                ll.setMaximumNumberOfLines_(1)
                rl = text_label(
                    self._content, c_right, pad + lw + 6.0, y, max(20.0, slot_w - lw - 6.0),
                    size=10.0, color=_tone_text_color(c_tone), numeric=True,
                )
                rl.setAlignment_(A.NSTextAlignmentRight)
                rl.setMaximumNumberOfLines_(1)
                rl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            else:
                ll = text_label(self._content, c_left, pad, y, slot_w, size=10.0, color=SECONDARY, numeric=True)
                ll.setMaximumNumberOfLines_(1)
                ll.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            y += 15.0

        agent_chips = getattr(data, "agent_chips", ())
        if agent_chips:
            if has_cross:
                T.surface(self._content, pad, y + 5.0, slot_w, T.SEAM_HEIGHT, fill="seam", behind=False)
                y += 11.0
            else:
                y += 7.0
            y = self._render_agent_strip(pad, y, slot_w, agent_chips, getattr(data, "agent_overflow", 0))

        y += 7.0
        hint = "点击详情 · 右键更多"
        hw = _measure_text_width(hint, T.sized_font(10.0)) + 4.0
        h_lbl = text_label(self._content, hint, pw - pad - hw, y, hw, size=10.0, color=SECONDARY)
        h_lbl.setAlignment_(A.NSTextAlignmentRight)
        h_lbl.setMaximumNumberOfLines_(1)
        if data.footer:
            fw = max(20.0, slot_w - hw - 8.0)
            f_lbl = text_label(self._content, data.footer, pad, y, fw, size=10.0, color=SECONDARY, numeric=True)
            f_lbl.setMaximumNumberOfLines_(1)
            f_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        y += 16.0

        ph = max(56.0, y + 8.0)
        self._content.setFrameSize_(F.NSMakeSize(pw, ph))
        T.apply_layer_scale(self._content.layer(), T.backing_scale(self._panel))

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
        if animate:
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

    def show_for_card(self, ui) -> None:
        card = getattr(ui, "card", None)
        if card is None or not card.isVisible():
            return
        self._fade_token += 1
        self._hiding = False
        self._ensure_panel()
        M.cancel_window_fade(self._panel)
        self._last_refresh_sig = None
        self._render_and_position(ui, animate=True)

    def refresh_if_visible(self, ui) -> bool:
        """Re-render and reposition cleanly while visible without re-running entrance animation."""
        if getattr(self, "_hiding", False) or self._panel is None or not self._panel.isVisible():
            return False
        card = getattr(ui, "card", None)
        if card is None or not card.isVisible():
            self.hide(animate=False)
            return False
        cf = card.frame()
        card_key = (float(cf.origin.x), float(cf.origin.y), float(cf.size.width), float(cf.size.height))
        data = build_card_hover_preview_data(ui)
        sig = (getattr(ui, "view_mode", "plan"), card_key, data)
        if sig == getattr(self, "_last_refresh_sig", None):
            return False
        self._last_refresh_sig = sig
        self._render_and_position(ui, animate=False)
        return True

    def hide(self, *, animate: bool = True) -> None:
        if self._panel is None or not self._panel.isVisible():
            return
        self._fade_token += 1
        self._hiding = True
        self._last_refresh_sig = None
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
