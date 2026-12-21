"""Redesigned Windows desktop card hover preview (Canvas-only telemetry surface)."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass

from PIL import Image, ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import AgentChip, agent_chips
from ..core.appearance import headroom_palette, headroom_threshold_color
from ..core.brand_icons import agent_brand_icon, metered_account_brand_icon, provider_brand_icon
from ..core.models import APP_DISPLAY_TITLE, MonitorViewState
from ..core.plan_presentation import PlanSummaryRow, multi_plan_summary_rows, resolved_plan_status
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    QuotaDisplay,
    QuotaReading,
    card_title,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from ..metered.models import MeteredAccountState, MeteredViewState
from ..metered.presentation import format_currency_pairs, format_money, format_points_chip, metered_card_view_model
from . import motion as motion_tk
from .aa_text import clear_aa_text_meta, draw_canvas_text
from .brand_icons import draw_canvas_brand_icon, draw_canvas_generic_network_icon, is_dark_colors
from .card_hover_summary import build_menu_summary_header as build_menu_summary_header
from .tk_icons import dot_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import fit_text as _fit_text
from .tk_surfaces import mix_color, pill_photo, progress_bar_image, rounded_photo
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale, hide_from_taskbar
from .win32_effects import apply_window_effects, install_window_effects, set_rounded_region

__all__ = ["CardHoverPreview", "build_menu_summary_header", "compute_hover_geometry"]

# Keep distinct from the widget title: FindWindowW(title) matches hidden windows newest-first,
# so a shared title would hijack tests/manual_gui/gui_shell_smoke.py's widget lookups after the first hover.
HOVER_WINDOW_TITLE = f"{APP_DISPLAY_TITLE} · 摘要"
HOVER_CARD_WIDTH = 304
HOVER_CARD_RADIUS = 14
HOVER_SLOT_RADIUS = 10
HOVER_MAX_METERED_ACCOUNTS = 3


def compute_hover_geometry(
    anchor: tuple[int, int, int, int],
    size: tuple[int, int],
    work_area: tuple[int, int, int, int],
    *,
    gap: int = 10,
    margin: int = 8,
) -> tuple[int, int]:
    """Center hover preview above anchor, flipping below when clipped and clamping to work area."""
    ax, ay, aw, ah = anchor
    w, h = size
    left, top, right, bottom = work_area
    x, y = ax + (aw - w) // 2, ay - h - gap
    if y < top + margin:
        y = ay + ah + gap
    min_x, max_x = left + margin, max(left + margin, right - w - margin)
    min_y, max_y = top + margin, max(top + margin, bottom - h - margin)
    return max(min_x, min(x, max_x)), max(min_y, min(y, max_y))


@dataclass(frozen=True)
class _RenderPayload:
    anchor_rect: tuple[int, int, int, int]
    work_area: tuple[int, int, int, int]
    state: MonitorViewState
    display: QuotaDisplay
    metered_state: MeteredViewState | None
    agent_snapshot: AgentActivitySnapshot | None
    view_mode: str
    multi_state: MultiPlanViewState | None = None


def _status_role(tone: str) -> str:
    return tone if tone in ("ok", "warning", "error", "info") else "muted"


def _resolved_plan_status(state: MonitorViewState, display: QuotaDisplay) -> tuple[str, str]:
    return resolved_plan_status(state, display)


def _empty_state_copy(state: MonitorViewState) -> tuple[str, str, str]:
    if state.status == "unconfigured":
        return "muted", "尚未连接账号", "点击桌面卡片打开设置连接账号"
    if state.is_refreshing:
        return "info", "正在获取最新容量", "完成后将自动刷新剩余额度"
    if state.status == "error":
        return "error", "容量查询失败", "右键卡片可立即重试"
    return "muted", "尚无容量记录", "点击卡片查看详情或右键立即刷新"


def _metered_account_row_info(acct: MeteredAccountState, colors: Mapping[str, str]) -> tuple[str, str, str]:
    avail = acct.balance.effective_available if acct.balance is not None else None
    thresh = acct.config.balance_alert_threshold
    low = avail is not None and acct.balance is not None and thresh is not None and acct.balance.currency == acct.config.currency and avail < thresh
    pts = acct.balance.points if acct.balance is not None else ()
    if acct.status == "error" or (avail is not None and avail <= 0):
        dot_col = colors["status_error_dot"]
    elif acct.status == "stale" or low:
        dot_col = colors["status_warning_dot"]
    elif avail is None and pts:
        dot_col = colors["status_info_dot"]
    elif acct.status == "ok" or avail is not None:
        dot_col = colors["status_ok_dot"]
    else:
        dot_col = colors["status_muted_dot"]

    if avail is not None and acct.balance is not None:
        right = f"余 {format_money(avail, acct.balance.currency)}"
        r_col = colors["error"] if avail <= 0 else (colors["warning"] if low else colors["text"])
    elif pts:
        right, r_col = format_points_chip(pts[0]), colors["accent"]
    elif acct.today_cost > 0:
        right, r_col = f"今日 {format_money(acct.today_cost, acct.display_currency)}", colors["text"]
    else:
        right = f"本月 {format_money(acct.month_cost, acct.display_currency)}"
        r_col = colors["text"] if acct.month_cost > 0 else colors["muted"]
    return dot_col, right, r_col


class CardHoverPreview:
    """Floating Canvas-rendered telemetry hover summary for the Windows desktop card."""

    def __init__(self, root: tk.Tk, colors: Mapping[str, str], font_family: str) -> None:
        self.root, self.colors, self.font_family = root, colors, font_family
        self.scale = dpi_scale(root)
        self._font_bundle = make_font_bundle(font_family, root)
        self._apply_fonts(self.scale)
        self._win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._visible = self._closed = False
        self._images: list[ImageTk.PhotoImage] = []
        self._surface: ImageTk.PhotoImage | None = None
        self._surface_key: tuple[int, int, int, str, str, str, str] | None = None
        self._last_payload: _RenderPayload | None = None
        self._rendered_sig: tuple[object, ...] | None = None

    @property
    def window(self) -> tk.Toplevel | None:
        try:
            return self._win if self._win is not None and self._win.winfo_exists() else None
        except tk.TclError:
            return None

    @property
    def visible(self) -> bool:
        win = self.window
        if not self._visible or self._closed or win is None:
            return False
        try:
            return win.state() != "withdrawn"
        except tk.TclError:
            return False

    def _ensure_window(self) -> tuple[tk.Toplevel, tk.Canvas]:
        win = self.window
        if win is not None and self._canvas is not None and self._canvas.winfo_exists():
            return win, self._canvas
        surface, radius = self.colors["surface"], round(HOVER_CARD_RADIUS * self.scale)
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(HOVER_WINDOW_TITLE)
        win.overrideredirect(True)
        hide_from_taskbar(win)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        win.configure(background=surface)
        install_window_effects(win, surface, radius, glass=False)
        win.bind("<Configure>", lambda e: self._sync_dpi_scale() if e.widget == win else None, add=True)
        canvas = tk.Canvas(win, background=surface, highlightthickness=0, borderwidth=0)
        canvas.pack(fill="both", expand=True)
        self._win, self._canvas, self._surface, self._surface_key = win, canvas, None, None
        return win, canvas

    def _apply_fonts(self, scale: float) -> None:
        root = getattr(self, "root", None)
        if not isinstance(root, tk.Misc):
            return
        bundle = getattr(self, "_font_bundle", None) or make_font_bundle(
            getattr(self, "font_family", "Microsoft YaHei UI"), root
        )
        self._font_bundle = bundle
        self._title_font = role_font(root, bundle, "subhead", scale)
        self._value_font = role_font(root, bundle, "metric_inline", scale)
        self._label_font = role_font(root, bundle, "caption", scale)
        self._meta_font = role_font(root, bundle, "micro", scale)
        self._badge_font = role_font(root, bundle, "micro_bold", scale)
        self._footer_font = self._meta_font

    def _sync_dpi_scale(self) -> bool:
        win = self.window
        new_scale = dpi_scale(win if win is not None else self.root)
        if abs(new_scale - self.scale) < 1e-3:
            return False
        self.scale = new_scale
        self._apply_fonts(new_scale)
        self._surface = self._surface_key = self._rendered_sig = None
        radius = round(HOVER_CARD_RADIUS * new_scale)
        if win is not None:
            win._rounded_radius = radius
        if self.visible and self._last_payload is not None and win is not None and self._canvas is not None:
            w, h = self._render(self._canvas, self._last_payload)
            x, y = compute_hover_geometry(self._last_payload.anchor_rect, (w, h), self._last_payload.work_area)
            win.geometry(f"{w}x{h}+{x}+{y}")
            win.update_idletasks()
            set_rounded_region(win, radius, width=w, height=h)
        return True

    def _show_payload(self, payload: _RenderPayload) -> None:
        if self._closed:
            return
        sig = (payload, id(self.colors))
        if self.visible and sig == self._rendered_sig and self.window is not None:
            return
        self._last_payload = payload
        try:
            was_visible = self.visible
            win, canvas = self._ensure_window()
            self._sync_dpi_scale()
            w, h = self._render(canvas, payload)
            self._rendered_sig = sig
            x, y = compute_hover_geometry(payload.anchor_rect, (w, h), payload.work_area)
            if not was_visible:
                motion_tk.cancel_window_fade(win)
                with suppress(tk.TclError):
                    win.attributes("-alpha", 0.0)
            else:
                fade_anim = getattr(win, "_motion_fade_anim", None)
                if fade_anim is not None and fade_anim.is_running:
                    motion_tk.cancel_window_fade(win)
                    with suppress(tk.TclError):
                        win.attributes("-alpha", 1.0)
            win.geometry(f"{w}x{h}+{x}+{y}")
            win.update_idletasks()
            apply_window_effects(win, self.colors["surface"], glass=False)
            set_rounded_region(win, round(HOVER_CARD_RADIUS * self.scale), width=w, height=h)
            win.deiconify()
            win.lift()
            if not was_visible:
                motion_tk.fade_in_overlay(
                    win,
                    duration_ms=110,
                    start_alpha=0.0,
                    offset_y=round(4 * self.scale),
                    target_x=x,
                    target_y=y,
                )
            self._visible = True
        except tk.TclError:
            self._visible = False

    def show(
        self, *, anchor_rect: tuple[int, int, int, int], work_area: tuple[int, int, int, int],
        state: MonitorViewState, display: QuotaDisplay, metered_state: MeteredViewState | None = None,
        agent_snapshot: AgentActivitySnapshot | None = None, view_mode: str = "plan",
        multi_state: MultiPlanViewState | None = None,
    ) -> None:
        self._show_payload(_RenderPayload(anchor_rect, work_area, state, display, metered_state, agent_snapshot, view_mode, multi_state))

    def hide(self) -> None:
        self._visible = False
        if (win := self.window) is not None:
            motion_tk.cancel_window_fade(win)
            try:
                win._rounded_region_key = None
                win.withdraw()
            except tk.TclError:
                pass

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._surface = self._surface_key = None
        self._rendered_sig = None
        if (win := self.window) is not None:
            try:
                win.configure(background=colors["surface"])
                win._material_surface = colors["surface"]
                win._rounded_region_key = None
                if self._canvas is not None and self._canvas.winfo_exists():
                    self._canvas.configure(background=colors["surface"])
            except tk.TclError:
                return
        if self.visible and self._last_payload is not None:
            self._show_payload(self._last_payload)

    def close(self) -> None:
        self._closed, self._visible, self._last_payload = True, False, None
        self._images.clear()
        self._surface = self._surface_key = None
        win, self._win, self._canvas = self._win, None, None
        if win is not None:
            motion_tk.cancel_window_fade(win)
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

    def _lh(self, font: tkfont.Font, min_dp: float, pad_dp: float = 0.0) -> int:
        return max(round(min_dp * self.scale), font.metrics("linespace") + round(pad_dp * self.scale))

    def _place_img(self, canvas: tk.Canvas, img: Image.Image | ImageTk.PhotoImage, x: float, y: float, anchor: str = "nw") -> None:
        photo = img if isinstance(img, ImageTk.PhotoImage) else ImageTk.PhotoImage(img, master=canvas)
        self._images.append(photo)
        canvas.create_image(x, y, image=photo, anchor=anchor)

    def _slot_divider(self) -> str:
        c = self.colors
        return mix_color(c["border"], c.get("well_inset", c["hud_slot"]), 0.25)

    def _draw_slot(self, canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float) -> None:
        c = self.colors
        fill = mix_color(c.get("hud_slot", c["card"]), c.get("well_inset", c["surface"]), 0.45)
        slot = pill_photo(
            max(4, round(x2 - x1)), max(4, round(y2 - y1)), fill=fill,
            outline=c["border"], background=None, radius=round(HOVER_SLOT_RADIUS * self.scale), master=canvas,
        )
        self._place_img(canvas, slot, x1, y1)

    def _render(self, canvas: tk.Canvas, payload: _RenderPayload) -> tuple[int, int]:
        c, s = self.colors, self.scale
        w, pad_x, pad_top, pad_bottom, gap, sgap = round(HOVER_CARD_WIDTH * s), round(14 * s), round(12 * s), round(12 * s), round(8 * s), round(7 * s)
        metered = payload.metered_state
        is_metered = bool(payload.view_mode == "metered")
        m_vm = metered_card_view_model(metered or MeteredViewState()) if is_metered else None
        has_m_strip = bool(not is_metered and metered is not None and metered.accounts)
        other_plans = (
            tuple(r for r in multi_plan_summary_rows(payload.multi_state) if not r.is_active)
            if (not is_metered and payload.multi_state is not None and payload.multi_state.has_multiple)
            else ()
        )
        chips, overflow = agent_chips(payload.agent_snapshot, max_visible=2, include_idle=False) if payload.agent_snapshot is not None else ((), 0)

        header_h = self._lh(self._title_font, 20, 4)
        body_h = self._metered_layout(metered or MeteredViewState(), payload.display)[1] if is_metered else self._measure_plan_body(payload.display)
        other_h = self._measure_other_plans(other_plans) if other_plans else 0.0
        m_strip_h, a_strip_h, footer_h = self._lh(self._meta_font, 16), self._lh(self._badge_font, 19, 4), self._lh(self._footer_font, 14)
        has_between_sep = bool(has_m_strip and chips)
        h = round(
            pad_top + header_h + gap + body_h
            + (gap + other_h if other_plans else 0)
            + (gap + m_strip_h if has_m_strip else 0)
            + ((sgap * 2 + 1 if has_between_sep else gap) + a_strip_h if chips else 0)
            + gap + footer_h + pad_bottom
        )

        canvas.configure(width=w, height=h, background=c["surface"])
        canvas.delete("all")
        clear_aa_text_meta(canvas)
        self._images = []
        radius, outline = round(HOVER_CARD_RADIUS * s), c["border"]
        surface_key = (w, h, radius, c["card_top"], c["card_bottom"], outline, c["surface"])
        if surface_key != self._surface_key or self._surface is None:
            self._surface = rounded_photo(w, h, radius=radius, fill=c["card_top"], end_fill=c["card_bottom"], outline=outline, background=c["surface"], master=canvas)
            self._surface_key = surface_key
        self._place_img(canvas, self._surface, 0, 0)

        y = float(pad_top)
        title = m_vm.title if m_vm is not None else card_title(payload.state)
        if m_vm is not None:
            status, role = m_vm.status_badge, _status_role(m_vm.status_tone)
            if len(m_vm.account_rows) == 1:
                acct0 = m_vm.account_rows[0]
                header_icon = metered_account_brand_icon(acct0.provider, acct0.account_id)
                if header_icon is None and acct0.provider == "openai_compatible":
                    header_icon = "__network__"
            elif not m_vm.account_rows and metered is not None and len(metered.accounts) == 1:
                single_cfg = metered.accounts[0].config
                header_icon = metered_account_brand_icon(single_cfg.provider, single_cfg.account_id)
                if header_icon is None and single_cfg.provider == "openai_compatible":
                    header_icon = "__network__"
            else:
                header_icon = None
        else:
            status, role = _resolved_plan_status(payload.state, payload.display)
            header_icon = provider_brand_icon(payload.state.provider)
        self._draw_header(canvas, pad_x, w - pad_x, y + header_h / 2.0, title, status, role, brand_icon=header_icon)
        y += header_h + gap
        y = self._draw_metered_body(canvas, pad_x, w - pad_x, y, metered or MeteredViewState(), payload.display) if is_metered else self._draw_plan_body(canvas, pad_x, w - pad_x, y, payload.state, payload.display)
        if other_plans:
            y += gap
            y = self._draw_other_plans(canvas, pad_x, w - pad_x, y, other_plans)
        if has_m_strip and metered is not None:
            y += gap
            self._draw_metered_strip(canvas, pad_x, w - pad_x, y + m_strip_h / 2.0, metered)
            y += m_strip_h
        if chips:
            if has_between_sep:
                canvas.create_line(pad_x, y + sgap, w - pad_x, y + sgap, fill=self._slot_divider(), width=1)
                y += sgap * 2 + 1
            else:
                y += gap
            self._draw_agent_strip(canvas, pad_x, w - pad_x, y + a_strip_h / 2.0, a_strip_h, chips, overflow)
            y += a_strip_h
        updated = (m_vm.updated_text or payload.display.updated) if m_vm is not None else payload.display.updated
        self._draw_footer(canvas, pad_x, w - pad_x, y + gap + footer_h / 2.0, updated)
        return w, h

    def _draw_header(
        self, canvas: tk.Canvas, left_x: float, right_x: float, cy: float,
        title: str, status: str, role: str, *, brand_icon: str | None = None,
    ) -> None:
        c, s = self.colors, self.scale
        dot_d = max(6, round(6 * s))
        pill_w = max(round(36 * s), round(7 * s + dot_d + 5 * s + self._badge_font.measure(status) + 8 * s))
        pill_h, px1 = self._lh(self._badge_font, 18, 4), right_x - pill_w
        self._place_img(canvas, pill_photo(pill_w, pill_h, fill=c.get(f"status_{role}_tint", c["trough"]), outline=None, background=None, master=canvas), round(px1), round(cy - pill_h / 2.0))
        self._place_img(canvas, dot_image(dot_d, c.get(f"status_{role}_dot", c["muted"])), round(px1 + 7 * s), round(cy - dot_d / 2.0))
        draw_canvas_text(canvas, self._images, px1 + 7 * s + dot_d + 5 * s, cy - round(0.5 * s), text=status, font=self._badge_font, fill=c.get(f"status_{role}_text", c["text"]), anchor="w")
        if brand_icon == "__network__":
            title_x = left_x + draw_canvas_generic_network_icon(
                canvas, self._images, left_x, cy, max(12, round(15 * s)), colors=c, gap=5.0 * s,
            )
        else:
            title_x = left_x + draw_canvas_brand_icon(
                canvas, self._images, left_x, cy, brand_icon, max(12, round(15 * s)), dark=is_dark_colors(c), gap=5.0 * s,
            )
        draw_canvas_text(canvas, self._images, title_x, cy, text=_fit_text(title, self._title_font, px1 - 8 * s - title_x), font=self._title_font, fill=c["text"], anchor="w")

    def _reading_row_height(self, row: QuotaReading) -> float:
        s = self.scale
        return float(self._lh(self._value_font, 18) + round(5 * s) + max(4, round(4 * s)) + ((round(5 * s) + self._lh(self._meta_font, 13)) if (row.reset or row.forecast) else 0))

    def _measure_plan_body(self, display: QuotaDisplay) -> float:
        s = self.scale
        if not display.readings:
            return float(2 * round(10 * s) + self._lh(self._label_font, 16) + round(4 * s) + self._lh(self._meta_font, 14))
        return float(2 * round(9 * s) + sum(self._reading_row_height(r) for r in display.readings) + (round(7 * s) * 2 + 1) * (len(display.readings) - 1))

    def _draw_plan_body(self, canvas: tk.Canvas, left_x: float, right_x: float, top_y: float, state: MonitorViewState, display: QuotaDisplay) -> float:
        c, s = self.colors, self.scale
        body_h = self._measure_plan_body(display)
        self._draw_slot(canvas, left_x, top_y, right_x, top_y + body_h)
        inner_x, inner_right = left_x + round(10 * s), right_x - round(10 * s)
        inner_w = max(20.0, inner_right - inner_x)

        if not display.readings:
            role, primary, hint = _empty_state_copy(state)
            dot_d, l1_h, l2_h = max(6, round(7 * s)), self._lh(self._label_font, 16), self._lh(self._meta_font, 14)
            content_h = l1_h + round(4 * s) + l2_h
            start_y = top_y + (body_h - content_h) / 2.0
            cy1 = start_y + l1_h / 2.0
            self._place_img(canvas, dot_image(dot_d, c.get(f"status_{role}_dot", c["muted"])), round(inner_x), round(cy1 - dot_d / 2.0))
            tx, avail_w = inner_x + dot_d + round(7 * s), max(20.0, inner_right - (inner_x + dot_d + round(7 * s)))
            draw_canvas_text(canvas, self._images, tx, cy1, text=_fit_text(primary, self._label_font, avail_w), font=self._label_font, fill=c["text"], anchor="w")
            draw_canvas_text(canvas, self._images, tx, start_y + l1_h + round(4 * s) + l2_h / 2.0, text=_fit_text(hint, self._meta_font, avail_w), font=self._meta_font, fill=c["muted"], anchor="w")
            return top_y + body_h

        threshold = float(state.alert_threshold_percent)
        top_h, bar_h, meta_h, sep_half = self._lh(self._value_font, 18), max(4, round(4 * s)), self._lh(self._meta_font, 13), round(7 * s)
        div_col = self._slot_divider()
        y = top_y + round(9 * s)
        for idx, row in enumerate(display.readings):
            if idx > 0:
                canvas.create_line(inner_x, y + sep_half, inner_right, y + sep_half, fill=div_col, width=1)
                y += sep_half * 2 + 1
            top_cy, used_text = y + top_h / 2.0, f"已用 {row.window.used_percent:.1f}%"
            draw_canvas_text(canvas, self._images, inner_right, top_cy, text=used_text, font=self._meta_font, fill=c["muted"], anchor="e")
            val_x = inner_right - self._meta_font.measure(used_text) - round(7 * s)
            val_col = c["text"] if row.tone == "neutral" else c.get(row.tone, c["text"])
            draw_canvas_text(canvas, self._images, val_x, top_cy, text=row.value, font=self._value_font, fill=val_col, anchor="e")
            left_limit = val_x - self._value_font.measure(row.value) - round(8 * s)

            r_w = max(round(24 * s), round(self._badge_font.measure(row.risk) + 10 * s)) if row.risk else 0
            label = _fit_text(window_label(row), self._label_font, left_limit - inner_x - (r_w + round(5 * s) if row.risk else 0))
            draw_canvas_text(canvas, self._images, inner_x, top_cy, text=label, font=self._label_font, fill=c["text"], anchor="w")
            if row.risk and (rx := inner_x + self._label_font.measure(label) + round(5 * s)) + r_w <= left_limit + round(2 * s):
                r_role, r_h = ("error" if row.tone == "error" else "warning"), self._lh(self._badge_font, 15, 2)
                self._place_img(canvas, pill_photo(r_w, r_h, fill=c.get(f"status_{r_role}_tint", c["warning_surface"]), outline=None, background=None, master=canvas), rx, top_cy - r_h / 2.0)
                draw_canvas_text(canvas, self._images, rx + r_w / 2.0, top_cy, text=row.risk, font=self._badge_font, fill=c.get(f"status_{r_role}_text", c.get(r_role, c["warning"])), anchor="center")

            bar_y, remaining = y + top_h + round(5 * s), display_remaining(row.window)
            start_col, end_col = headroom_palette(c, headroom_for_reading(row, threshold))
            show_thresh = threshold if (remaining <= max(25.0, threshold + 15.0) or bool(row.risk)) else None
            bar = progress_bar_image(
                max(1, round(inner_w)), bar_h, remaining, c["trough"], start_col, end_col,
                threshold=show_thresh, show_ticks=False, show_tip=True, depleted_trough=c.get("depleted_trough"),
                tick_color=c.get("headroom_tick"), threshold_color=headroom_threshold_color(c, remaining, threshold),
            )
            self._place_img(canvas, bar, inner_x, bar_y)
            if row.reset or row.forecast:
                meta_cy, f_col = bar_y + bar_h + round(5 * s) + meta_h / 2.0, c["error"] if row.tone == "error" else c["warning"]
                if row.reset and row.forecast:
                    f_text = _fit_text(row.forecast, self._meta_font, inner_w * 0.58)
                    draw_canvas_text(canvas, self._images, inner_right, meta_cy, text=f_text, font=self._meta_font, fill=f_col, anchor="e")
                    draw_canvas_text(canvas, self._images, inner_x, meta_cy, text=_fit_text(row.reset, self._meta_font, inner_w - self._meta_font.measure(f_text) - round(8 * s)), font=self._meta_font, fill=c["muted"], anchor="w")
                else:
                    txt, col = (row.reset, c["muted"]) if row.reset else (row.forecast, f_col)
                    draw_canvas_text(canvas, self._images, inner_x, meta_cy, text=_fit_text(txt, self._meta_font, inner_w), font=self._meta_font, fill=col, anchor="w")
            y += self._reading_row_height(row)
        return top_y + body_h

    def _metered_layout(self, metered_state: MeteredViewState, display: QuotaDisplay) -> tuple[float, float, list[MeteredAccountState], int, int, int]:
        s = self.scale
        if not metered_state.accounts:
            slot_h = float(2 * round(12 * s) + self._lh(self._label_font, 18))
            return slot_h, slot_h, [], 0, 0, 0
        enabled = [a for a in metered_state.accounts if a.config.enabled]
        source = sorted(enabled, key=lambda a: 0 if (a.balance and (a.balance.effective_available is not None or a.balance.points)) else 1)
        shown, extra = source[:HOVER_MAX_METERED_ACCOUNTS], max(0, len(source) - HOVER_MAX_METERED_ACCOUNTS)
        label_lh = self._meta_font.metrics("linespace")
        kpi_h, acct_row_h = label_lh + round(2 * s) + self._value_font.metrics("linespace"), self._lh(self._label_font, 19, 3)
        slot_h = float(2 * round(9 * s) + kpi_h)
        if shown:
            slot_h += round(7 * s) + 1 + round(6 * s) + len(shown) * acct_row_h + (round(2 * s) + label_lh if extra > 0 else 0)
        return slot_h, slot_h + (round(7 * s) + self._lh(self._meta_font, 15) if display.readings else 0), shown, extra, kpi_h, acct_row_h

    def _draw_metered_body(self, canvas: tk.Canvas, left_x: float, right_x: float, top_y: float, metered_state: MeteredViewState, display: QuotaDisplay) -> float:
        c, s = self.colors, self.scale
        slot_h, total_h, shown, extra, kpi_h, acct_row_h = self._metered_layout(metered_state, display)
        self._draw_slot(canvas, left_x, top_y, right_x, top_y + slot_h)
        inner_x, inner_right = left_x + round(10 * s), right_x - round(10 * s)
        if not metered_state.accounts:
            draw_canvas_text(
                canvas, self._images, inner_x, top_y + slot_h / 2.0,
                text="在「按量」设置页添加 API 账号", font=self._label_font, fill=c["muted"], anchor="w",
            )
            return top_y + total_h
        mid_x, label_lh = (inner_x + inner_right) / 2.0, self._meta_font.metrics("linespace")
        today_text, _ = format_currency_pairs(metered_state.totals_today, approx=metered_state.approx_today)
        month_text, _ = format_currency_pairs(metered_state.totals_month, approx=metered_state.approx_month)

        div_col = self._slot_divider()
        y = top_y + round(9 * s)
        draw_canvas_text(canvas, self._images, inner_x, y, text="今日花费", font=self._meta_font, fill=c["muted"], anchor="nw")
        draw_canvas_text(canvas, self._images, inner_x, y + label_lh + round(2 * s), text=_fit_text(today_text, self._value_font, max(20.0, mid_x - inner_x - round(6 * s))), font=self._value_font, fill=c["metered_official"], anchor="nw")
        canvas.create_line(mid_x, y + round(2 * s), mid_x, y + kpi_h - round(2 * s), fill=div_col, width=1)
        col2_x = mid_x + round(8 * s)
        draw_canvas_text(canvas, self._images, col2_x, y, text="本月累计", font=self._meta_font, fill=c["muted"], anchor="nw")
        draw_canvas_text(canvas, self._images, col2_x, y + label_lh + round(2 * s), text=_fit_text(month_text, self._value_font, max(20.0, inner_right - col2_x)), font=self._value_font, fill=c["text"], anchor="nw")
        y += kpi_h

        if shown:
            canvas.create_line(inner_x, y + round(7 * s), inner_right, y + round(7 * s), fill=div_col, width=1)
            y += round(7 * s) + 1 + round(6 * s)
            dot_d = max(6, round(6 * s))
            for acct in shown:
                cy = y + acct_row_h / 2.0
                dot_col, right_text, right_col = _metered_account_row_info(acct, c)
                self._place_img(canvas, dot_image(dot_d, dot_col), round(inner_x), round(cy - dot_d / 2.0))
                draw_canvas_text(canvas, self._images, inner_right, cy, text=right_text, font=self._meta_font, fill=right_col, anchor="e")
                name_x = inner_x + dot_d + round(6 * s)
                acct_icon = metered_account_brand_icon(acct.config.provider, acct.config.account_id)
                if acct_icon is not None:
                    name_x += draw_canvas_brand_icon(
                        canvas, self._images, name_x, cy, acct_icon, max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
                    )
                elif acct.config.provider == "openai_compatible":
                    name_x += draw_canvas_generic_network_icon(
                        canvas, self._images, name_x, cy, max(11, round(13 * s)), colors=c, gap=4.0 * s,
                    )
                draw_canvas_text(canvas, self._images, name_x, cy, text=_fit_text(acct.config.label, self._label_font, inner_right - self._meta_font.measure(right_text) - round(8 * s) - name_x), font=self._label_font, fill=c["text"], anchor="w")
                y += acct_row_h
            if extra > 0:
                draw_canvas_text(canvas, self._images, inner_x, y + round(2 * s), text=f"另有 {extra} 个按量账号", font=self._meta_font, fill=c["muted"], anchor="nw")
        if display.readings:
            strip_y = top_y + slot_h + round(7 * s) + self._lh(self._meta_font, 15) / 2.0
            parts = " · ".join(f"{window_label(row)} {row.value}" for row in display.readings)
            draw_canvas_text(canvas, self._images, left_x, strip_y, text=_fit_text(f"套餐 · {parts}", self._meta_font, right_x - left_x), font=self._meta_font, fill=c["muted"], anchor="w")
        return top_y + total_h

    def _measure_other_plans(self, rows: tuple[PlanSummaryRow, ...]) -> float:
        s = self.scale
        shown = rows[:4]
        extra = max(0, len(rows) - 4)
        title_h = self._lh(self._meta_font, 14)
        row_h = self._lh(self._label_font, 18, 2)
        return float(
            2 * round(8 * s) + title_h + round(4 * s) + len(shown) * row_h
            + (round(2 * s) + title_h if extra > 0 else 0)
        )

    def _draw_other_plans(
        self, canvas: tk.Canvas, left_x: float, right_x: float, top_y: float, rows: tuple[PlanSummaryRow, ...],
    ) -> float:
        c, s = self.colors, self.scale
        slot_h = self._measure_other_plans(rows)
        self._draw_slot(canvas, left_x, top_y, right_x, top_y + slot_h)
        inner_x, inner_right = left_x + round(10 * s), right_x - round(10 * s)
        title_h, row_h, dot_d = self._lh(self._meta_font, 14), self._lh(self._label_font, 18, 2), max(6, round(6 * s))
        y = top_y + round(8 * s)
        draw_canvas_text(canvas, self._images, inner_x, y + title_h / 2.0, text="其他监控套餐", font=self._meta_font, fill=c["muted"], anchor="w")
        y += title_h + round(4 * s)
        for row in rows[:4]:
            cy = y + row_h / 2.0
            role = _status_role(row.tone)
            self._place_img(canvas, dot_image(dot_d, c.get(f"status_{role}_dot", c["muted"])), round(inner_x), round(cy - dot_d / 2.0))
            val_col = c["error"] if role == "error" else (c["warning"] if role == "warning" else c["text"])
            avail_w = inner_right - inner_x
            raw_summary = row.readings_summary or row.lowest_text
            if self._meta_font.measure(raw_summary) > avail_w * 0.44 and row.lowest_text:
                raw_summary = row.lowest_text
            summary = _fit_text(raw_summary, self._meta_font, avail_w * 0.48)
            draw_canvas_text(canvas, self._images, inner_right, cy, text=summary, font=self._meta_font, fill=val_col, anchor="e")
            name_x = inner_x + dot_d + round(6 * s)
            name_x += draw_canvas_brand_icon(
                canvas, self._images, name_x, cy,
                provider_brand_icon(row.provider),
                max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
            )
            name_w = max(20.0, inner_right - self._meta_font.measure(summary) - round(8 * s) - name_x)
            draw_canvas_text(canvas, self._images, name_x, cy, text=_fit_text(row.short_label, self._label_font, name_w), font=self._label_font, fill=c["text"], anchor="w")
            y += row_h
        if len(rows) > 4:
            draw_canvas_text(canvas, self._images, inner_x, y + round(2 * s), text=f"另有 {len(rows) - 4} 个套餐", font=self._meta_font, fill=c["muted"], anchor="nw")
        return top_y + slot_h

    def _draw_metered_strip(self, canvas: tk.Canvas, left_x: float, right_x: float, cy: float, metered_state: MeteredViewState) -> None:
        c, s = self.colors, self.scale
        label = "按量 API"
        draw_canvas_text(canvas, self._images, left_x, cy, text=label, font=self._meta_font, fill=c["muted"], anchor="w")
        today_text, _ = format_currency_pairs(metered_state.totals_today, approx=metered_state.approx_today)
        month_text, _ = format_currency_pairs(metered_state.totals_month, approx=metered_state.approx_month)
        summary = _fit_text(f"今日 {today_text} · 本月 {month_text}", self._meta_font, (right_x - left_x) - self._meta_font.measure(label) - round(8 * s))
        draw_canvas_text(canvas, self._images, right_x, cy, text=summary, font=self._meta_font, fill=c["metered_official"], anchor="e")

    def _draw_agent_strip(self, canvas: tk.Canvas, left_x: float, right_x: float, cy: float, pill_h: int, chips: tuple[AgentChip, ...], overflow: int) -> None:
        c, s = self.colors, self.scale
        icon_sz, dot_sz, x, hidden = max(9, round(10 * s)), max(6, round(6 * s)), left_x, overflow
        for idx, chip in enumerate(chips):
            leading_sub = chip.is_subagent
            promoted_sub = chip.lead_is_subagent and not chip.is_subagent
            trailing_sub = (not chip.is_subagent) and (chip.subagent_count > 1 if promoted_sub else chip.subagent_count > 0)
            if leading_sub:
                base_text = f"{chip.short_label} · {chip.subagent_type} {chip.phase_label}"
            elif promoted_sub:
                base_text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
            else:
                base_text = f"{chip.short_label} {chip.phase_label}"
            brand_id = agent_brand_icon(chip.agent_id)
            brand_w = (icon_sz + 3 * s) if brand_id else 0.0
            sub_count_str = f" {chip.subagent_count}" if trailing_sub else ""
            sub_extra_w = (round(6 * s) + icon_sz + self._badge_font.measure(sub_count_str)) if trailing_sub else 0.0
            lead_branch_w = (icon_sz + 4 * s) if leading_sub else 0.0
            extra_after = hidden + (len(chips) - idx - 1)
            ov_w = (self._badge_font.measure(f"+{extra_after}") + round(14 * s)) if extra_after > 0 else 0.0
            avail = right_x - x - (ov_w if (hidden > 0 or (idx == 0 and len(chips) > 1)) else 0.0)
            max_text_w = avail - 20 * s - brand_w - lead_branch_w - sub_extra_w
            if idx > 0 and max_text_w < round(36 * s):
                hidden += len(chips) - idx
                break
            text = _fit_text(base_text, self._badge_font, max(24.0, max_text_w))
            text_w = self._badge_font.measure(text)
            pill_w = min(round(right_x - x), max(round(24 * s), round(text_w + 20 * s + brand_w + lead_branch_w + sub_extra_w)))

            if chip.tone_role == "warning" or chip.phase == "waiting_approval":
                dot_c, bg_c = c["warning"], c["warning_surface"]
            elif chip.tone_role == "ok" or chip.phase == "completed":
                dot_c, bg_c = c["success"], c.get("status_ok_tint", c["info_surface"])
            elif chip.is_subagent or chip.lead_is_subagent:
                dot_c, bg_c = c["subagent"], c["subagent_surface"]
            elif chip.tone_role == "info":
                dot_c, bg_c = c["accent"], c["info_surface"]
            else:
                dot_c, bg_c = c["muted"], c.get("status_muted_tint", c["trough"])

            self._place_img(canvas, pill_photo(pill_w, pill_h, fill=bg_c, outline=None, background=None, master=canvas), round(x), round(cy - pill_h / 2.0))
            if chip.phase in ("waiting_approval", "completed"):
                ind_sz = max(9, round(10 * s))
                self._place_img(canvas, phase_icon_image(chip.phase, ind_sz, dot_c), round(x + 9 * s - ind_sz / 2.0), round(cy - ind_sz / 2.0))
            else:
                self._place_img(canvas, dot_image(dot_sz, dot_c), round(x + 9 * s - dot_sz / 2.0), round(cy - dot_sz / 2.0))
            tx = x + 16 * s
            tx += draw_canvas_brand_icon(
                canvas, self._images, tx, cy, brand_id, icon_sz, dark=is_dark_colors(c), gap=3.0 * s,
            )
            text_cy = cy - round(0.5 * s)
            if leading_sub:
                b_col = c["warning"] if chip.phase == "waiting_approval" else c["subagent"]
                self._place_img(canvas, subagent_branch_image(icon_sz, b_col), round(tx), round(cy - icon_sz / 2.0))
                tx += icon_sz + 4 * s
            draw_canvas_text(canvas, self._images, tx, text_cy, text=text, font=self._badge_font, fill=c["text"], anchor="w")
            if trailing_sub:
                sub_col = c["warning"] if chip.subagent_waiting_count > 0 else c["subagent"]
                bx = tx + text_w + round(5 * s)
                self._place_img(canvas, subagent_branch_image(icon_sz, sub_col), round(bx), round(cy - icon_sz / 2.0))
                draw_canvas_text(canvas, self._images, bx + icon_sz + round(1 * s), text_cy, text=str(chip.subagent_count), font=self._badge_font, fill=sub_col, anchor="w")
            x += pill_w + 6 * s
        if hidden > 0 and x + 2 * s + self._badge_font.measure(f"+{hidden}") <= right_x:
            draw_canvas_text(canvas, self._images, x + 2 * s, cy - round(0.5 * s), text=f"+{hidden}", font=self._badge_font, fill=c["muted"], anchor="w")

    def _draw_footer(self, canvas: tk.Canvas, left_x: float, right_x: float, cy: float, updated: str) -> None:
        c, s = self.colors, self.scale
        hint = "点击详情 · 右键更多"
        draw_canvas_text(canvas, self._images, right_x, cy, text=hint, font=self._footer_font, fill=c["muted"], anchor="e")
        if updated:
            budget = (right_x - left_x) - self._footer_font.measure(hint) - round(8 * s)
            draw_canvas_text(canvas, self._images, left_x, cy, text=_fit_text(updated, self._footer_font, budget), font=self._footer_font, fill=c["muted"], anchor="w")
