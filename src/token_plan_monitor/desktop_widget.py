from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import replace
from tkinter import ttk
from typing import Any, Callable, Mapping

from PIL import ImageTk

from . import motion_tk
from .agent_activity import AgentActivitySnapshot
from .agent_presentation import agent_chips, visible_hud_sessions
from .metered_models import MeteredViewState
from .metered_presentation import metered_card_view_model, metered_hover_line, metered_menu_lines
from .appearance import (
    CARD_BAR_HEIGHT, CARD_RING_SIZE, CARD_RING_STROKE, RING_ACTION_HEIGHT, RING_CARD_FONTS,
    RING_CARD_FOOTER_INSET, RING_CARD_HEADER_CENTER, RING_CARD_MARGIN, RING_CARD_MIN_HEIGHT,
    RING_CARD_PERCENT_SIZE, RING_CARD_VALUE_WIDTH, RING_GAP, RingCardLayout, headroom_palette,
    headroom_threshold_color, installed_fonts, ring_card_layout,
)
from .models import CARD_MIN_WIDTH, CacheError, MonitorViewState, WidgetPreferences
from .presentation import (
    QuotaDisplay,
    WINDOW_LABELS,
    card_shows_updated,
    card_title,
    display_remaining,
    headroom_for_reading,
    hover_summary,
    menu_lines,
    quota_display,
    window_label,
)
from .storage import Storage
from .ui_graphics import (
    RoundedPanel, apply_window_effects, dpi_scale, hide_from_taskbar, install_window_effects,
    pill_photo, progress_bar_image, quota_ring_image, rounded_photo, set_rounded_region,
)
from .window_geometry import WindowGeometry

logger = logging.getLogger(__name__)
BAR_CARD_MIN_HEIGHT = 124


class RECT(ctypes.Structure):
    _fields_ = (
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    )


class MONITORINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    )


_user32 = ctypes.windll.user32
_user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
_user32.MonitorFromPoint.restype = wintypes.HANDLE
_user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.DWORD,
]
_user32.SystemParametersInfoW.restype = wintypes.BOOL


class QuotaCard(tk.Canvas):
    """Draw labels on the gradient itself, without opaque label rectangles."""
    def __init__(self, master: tk.Misc, colors: Mapping[str,str], font_family: str,
                 quota_style: str = "default"):
        self.scale=dpi_scale(master)
        self.colors,self.font_family=colors,font_family
        self.quota_style = quota_style
        self.title_font=tkfont.Font(family=font_family,size=9,weight="bold")
        self.label_font=tkfont.Font(family=font_family,size=9)
        latin_font = installed_fonts(tkfont.families(master))[1]
        self.value_font = tkfont.Font(family=latin_font, size=18, weight="bold")
        sizes = RING_CARD_FONTS
        self.ring_title_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.title * self.scale))
        self.ring_period_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.period * self.scale))
        self.ring_caption_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.caption * self.scale))
        self.ring_value_font = tkfont.Font(root=master, family=latin_font,
                                           size=-round(sizes.value * self.scale), weight="bold")
        self.ring_percent_font = tkfont.Font(root=master, family=latin_font,
                                             size=-round(RING_CARD_PERCENT_SIZE * self.scale), weight="bold")
        value_budget = RING_CARD_VALUE_WIDTH * self.scale - self.ring_percent_font.measure("%")
        while self.ring_value_font.measure("100.0") > value_budget and self.ring_value_font.cget("size") < -1:
            self.ring_value_font.configure(size=self.ring_value_font.cget("size") + 1)
        width=max(round(304*self.scale),self.value_font.measure("100.0%")*3+round(52*self.scale))
        super().__init__(master,width=width,height=round(BAR_CARD_MIN_HEIGHT*self.scale),bg=colors["surface"],
                         highlightthickness=0,borderwidth=0)
        self.state=MonitorViewState(status="unconfigured")
        self.display=quota_display(self.state)
        self.metered_state = MeteredViewState()
        self.view_mode = "plan"
        self._mode_rects: dict[str, tuple[float, float, float, float]] = {}
        self._refresh_rect: tuple[float, float, float, float] | None = None
        self._card_hovered = False
        self._refresh_hovered = False
        self.agent_snapshot = AgentActivitySnapshot()
        self.show_agents = True
        self.phase=0
        self._surface_key=None
        self._surface=None
        self._progress_images=[]
        self._slot_images: list[ImageTk.PhotoImage] = []
        self._pill_images: list[ImageTk.PhotoImage] = []
        self._animated_values: dict[str, float] = {}
        self._animators: dict[str, motion_tk.ValueAnimator] = {}
        self.bind("<Configure>",lambda event:self.draw())

    def render(
        self,
        state: MonitorViewState,
        display: QuotaDisplay,
        *,
        agent_snapshot: AgentActivitySnapshot | None = None,
        show_agents: bool | None = None,
    ) -> None:
        self.state=state
        self.display=display
        if agent_snapshot is not None:
            self.agent_snapshot = agent_snapshot
        if show_agents is not None:
            self.show_agents = show_agents
        for row in display.readings:
            target = display_remaining(row.window)
            anim = self._animators.get(row.kind)
            if anim is None:
                def _on_frame(val: float, k: str = row.kind) -> None:
                    self._animated_values[k] = val
                    self.draw()
                anim = motion_tk.ValueAnimator(
                    self, _on_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter,
                    initial=target,
                )
                self._animators[row.kind] = anim
                self._animated_values[row.kind] = target
            elif self.winfo_viewable():
                anim.animate_to(target)
            else:
                anim.snap(target)
        self.draw()

    @property
    def has_agent_strip(self) -> bool:
        return bool(self.show_agents and visible_hud_sessions(self.agent_snapshot, include_idle=False))

    def _fit_title(self, text: str, max_width: float, font: tkfont.Font) -> str:
        """Ellipsize the card title so it never reaches the status dot/message."""
        if max_width<=0:
            return ""
        if font.measure(text)<=max_width:
            return text
        if font.measure("…")>max_width:
            return ""
        while text and font.measure(text+"…")>max_width:
            text=text[:-1]
        return text+"…"

    def mode_hit(self, x: float, y: float) -> str | None:
        for mode, (x1, y1, x2, y2) in self._mode_rects.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return mode
        return None

    def refresh_hit(self, x: float, y: float) -> bool:
        if self._refresh_rect is None:
            return False
        x1, y1, x2, y2 = self._refresh_rect
        return x1 <= x <= x2 and y1 <= y <= y2

    def _draw_bento_slot(self, x1: float, y1: float, x2: float, y2: float, *, active: bool = False) -> None:
        c, s = self.colors, self.scale
        w = max(4, round(x2 - x1))
        h = max(4, round(y2 - y1))
        fill = c.get("hud_slot_active" if active else "hud_slot", c["card"])
        img = pill_photo(
            w, h, fill=fill, outline=c["border"],
            background=None, radius=round(12 * s),
        )
        self._slot_images.append(img)
        self.create_image(x1, y1, image=img, anchor="nw")

    def _draw_status_badge(self, right_x: float, header_y: float, text: str, tone_role: str, font: tkfont.Font) -> float:
        c, s = self.colors, self.scale
        key = tone_role if tone_role in ("ok", "warning", "error", "info") else "muted"
        tint = c.get(f"status_{key}_tint", c["trough"])
        dot = c.get(f"status_{key}_dot", c["muted"])
        fg = c.get(f"status_{key}_text", c["text"])
        tw = font.measure(text)
        pill_w = max(round(36 * s), round(8 * s + 6 * s + 5 * s + tw + 9 * s))
        pill_h = round(20 * s)
        x1 = right_x - pill_w
        y1 = header_y - pill_h / 2
        img = pill_photo(pill_w, pill_h, fill=tint, background=None)
        self._pill_images.append(img)
        self.create_image(x1, y1, image=img, anchor="nw")
        d = max(5, round(5.5 * s))
        dx1 = x1 + 7 * s
        dy1 = header_y - d / 2
        self.create_oval(dx1, dy1, dx1 + d, dy1 + d, fill=dot, outline="")
        self.create_text(x1 + 17 * s, header_y, text=text, font=font, fill=fg, anchor="w")
        return x1 - 6 * s

    def _draw_refresh_button(self, right_x: float, header_y: float) -> float:
        self._refresh_rect = None
        if not self._card_hovered and not self.state.is_refreshing:
            return right_x
        c, s = self.colors, self.scale
        size = round(22 * s)
        x1 = right_x - size
        y1 = header_y - size / 2
        if self._refresh_hovered or self.state.is_refreshing:
            bg = c["pressed"] if self._refresh_hovered else c["hover"]
            img = pill_photo(size, size, fill=bg, outline=c["border"], background=None)
            self._pill_images.append(img)
            self.create_image(x1, y1, image=img, anchor="nw")
        cx, cy = (x1 + right_x) / 2, header_y
        if self.state.is_refreshing:
            r = 5 * s
            self.create_arc(cx - r, cy - r, cx + r, cy + r, start=self.phase, extent=270,
                            style="arc", outline=c["accent"], width=max(1, round(1.8 * s)))
        else:
            r = 4.5 * s
            self.create_arc(cx - r, cy - r, cx + r, cy + r, start=35, extent=290,
                            style="arc", outline=c["muted"], width=max(1, round(1.6 * s)))
        self._refresh_rect = (x1, y1, right_x, y1 + size)
        return x1 - 6 * s

    def _draw_mode_pill(self, right_x: float, header_y: float) -> float:
        self._mode_rects.clear()
        if not self.metered_state.accounts:
            return right_x
        c, s = self.colors, self.scale
        font = self.ring_caption_font if self.quota_style == "ring" else self.label_font
        pill_w = round(74 * s)
        pill_h = round(20 * s)
        x1 = right_x - pill_w
        y1 = header_y - pill_h / 2
        x2 = right_x
        trough_img = pill_photo(pill_w, pill_h, fill=c["trough"], outline=c["border"], background=None)
        self._pill_images.append(trough_img)
        self.create_image(x1, y1, image=trough_img, anchor="nw")
        pad = round(2 * s)
        half = (pill_w - 2 * pad) / 2
        sel_idx = 0 if self.view_mode == "plan" else 1
        thumb_img = pill_photo(
            max(6, round(half)), max(6, pill_h - 2 * pad),
            fill=c["card"], outline=c["border"], background=None,
        )
        self._pill_images.append(thumb_img)
        self.create_image(x1 + pad + sel_idx * half, y1 + pad, image=thumb_img, anchor="nw")
        for idx, (mode, text) in enumerate((("plan", "套餐"), ("metered", "按量"))):
            sx1 = x1 + pad + idx * half
            sx2 = sx1 + half
            fg = c["text"] if self.view_mode == mode else c["muted"]
            self.create_text((sx1 + sx2) / 2, header_y, text=text, font=font, fill=fg, anchor="center")
            self._mode_rects[mode] = (sx1, y1, sx2, y1 + pill_h)
        return x1 - 6 * s

    def _draw_metered(self, width: float, height: float, inset: float, header_y: float) -> None:
        c, s = self.colors, self.scale
        vm = metered_card_view_model(self.metered_state)
        use_rings = self.quota_style == "ring"
        title_font = self.ring_title_font if use_rings else self.title_font
        caption_font = self.ring_caption_font if use_rings else self.label_font
        right_edge = width - inset
        right_edge = self._draw_refresh_button(right_edge, header_y)
        if vm.status_badge != "按量正常":
            right_edge = self._draw_status_badge(right_edge, header_y, vm.status_badge, vm.status_tone, caption_font)
        elif not self._card_hovered:
            dot_x = right_edge - 3 * s
            tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
            colour = c.get(tone_map.get(vm.status_tone, "muted"), c["muted"])
            self.create_oval(dot_x - 3 * s, header_y - 3 * s, dot_x + 3 * s, header_y + 3 * s, fill=colour, outline="")
            right_edge = dot_x - 8 * s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(vm.title, right_edge - 8 * s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

        agent_reserve = 24 * s if self.has_agent_strip else 0
        if self.has_agent_strip:
            self._draw_agent_strip(width, height, inset, show_updated=True)
        footer_y = height - 12 * s
        self.create_text(inset, footer_y, text=vm.updated_text, font=caption_font, fill=c["muted"], anchor="w")
        if vm.live_rate_pill:
            self.create_text(width - inset, footer_y, text=vm.live_rate_pill, font=caption_font,
                             fill=c["metered_official"], anchor="e")

        self._progress_images = []
        if not vm.columns:
            self.create_text(inset, height / 2, text="在「按量」设置页添加 API 账号",
                             font=caption_font, fill=c["muted"], anchor="w")
            return
        margin, gutter = 14 * s, 8 * s
        count = len(vm.columns)
        col_w = (width - 2 * margin - (count - 1) * gutter) / count
        slot_top = 33 * s
        slot_bottom = max(slot_top + 48 * s, height - 24 * s - agent_reserve)
        slot_h = slot_bottom - slot_top
        for idx, col in enumerate(vm.columns):
            x = margin + idx * (col_w + gutter)
            self._draw_bento_slot(x, slot_top, x + col_w, slot_bottom, active=(idx == 0 and count > 1))
            inner_x = x + 8 * s
            inner_w = max(1.0, col_w - 16 * s)
            val_color = c["text"] if col.tone == "neutral" else c.get(col.tone, c["text"])
            self.create_text(inner_x, slot_top + max(9 * s, slot_h * 0.19), text=col.title,
                             font=self.label_font, fill=c["muted"], anchor="w")
            self.create_text(inner_x, slot_top + max(28 * s, slot_h * 0.50), text=col.value,
                             font=self.value_font, fill=val_color, anchor="w")
            if col.progress_ratio is not None:
                bar_w = max(1, round(inner_w))
                bar_h = max(4, round(CARD_BAR_HEIGHT * s))
                pct = max(0.0, min(100.0, col.progress_ratio * 100.0))
                bar = progress_bar_image(
                    bar_w, bar_h, pct, c["trough"], c["metered_official"], c["accent"],
                )
                image = ImageTk.PhotoImage(bar)
                self._progress_images.append(image)
                bar_y = slot_bottom - bar_h - (18 * s if col.subtitle else 7 * s)
                self.create_image(inner_x, bar_y, image=image, anchor="nw")
                if col.subtitle:
                    self.create_text(inner_x, slot_bottom - 8 * s, text=col.subtitle,
                                     font=caption_font, fill=c["muted"], anchor="w")
            elif col.subtitle:
                self.create_text(inner_x, slot_bottom - 10 * s, text=col.subtitle,
                                 font=caption_font, fill=c["muted"], anchor="w")

    def draw(self) -> None:
        c,s=self.colors,self.scale
        width,height=self.winfo_width(),self.winfo_height()
        if min(width,height)<=1:
            return
        self.configure(background=c["surface"])
        key=width,height,c["card_top"],c["card_bottom"],c["border"]
        if key!=self._surface_key:
            self._surface=rounded_photo(width,height,radius=round(16*s),fill=c["card_top"],
                                        end_fill=c["card_bottom"],outline=c["border"])
            self._surface_key=key
        self._slot_images = []
        self._pill_images = []
        self._progress_images = []
        self.delete("all")
        self.create_image(0,0,image=self._surface,anchor="nw")
        extra=max(0,height-BAR_CARD_MIN_HEIGHT*s)
        state=self.state
        display=self.display
        use_rings = self.quota_style == "ring"
        layout = ring_card_layout(width/s, height/s, len(display.readings)) if use_rings else None
        inset = (RING_CARD_MARGIN if use_rings else 16) * s
        header_y = RING_CARD_HEADER_CENTER * s
        if self.view_mode == "metered" and self.metered_state.accounts:
            self._draw_metered(width, height, inset, header_y)
            return
        title_font = self.ring_title_font if use_rings else self.title_font
        caption_font = self.ring_caption_font if use_rings else self.label_font
        tone=display.tone
        right_edge = width - inset
        right_edge = self._draw_refresh_button(right_edge, header_y)
        if display.status != "数据正常":
            pill_role = "info" if state.is_refreshing else tone
            right_edge = self._draw_status_badge(right_edge, header_y, display.status, pill_role, caption_font)
        elif not self._card_hovered and not state.is_refreshing:
            dot_x = right_edge - 3 * s
            self.create_oval(dot_x - 3 * s, header_y - 3 * s, dot_x + 3 * s, header_y + 3 * s,
                             fill=c["success"], outline="")
            right_edge = dot_x - 8 * s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(card_title(state), right_edge - 8*s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")
        show_updated = card_shows_updated(state, display)
        agent_reserve = 24 * s if self.has_agent_strip else 0
        if self.has_agent_strip:
            self._draw_agent_strip(width, height, inset, show_updated=show_updated)
        if show_updated:
            footer_y = layout.footer_center*s if layout is not None else height-12*s
            self.create_text(inset, footer_y, text=display.updated, font=caption_font, fill=c["muted"], anchor="w")
        if not display.readings:
            empty = "连接账号后查看套餐余量" if state.status == "unconfigured" else "尚无套餐余量记录"
            self.create_text(inset, height/2 if use_rings else 55*s+extra/2, text=empty,
                             font=caption_font, fill=c["muted"], anchor="w")
            return
        if layout is not None:
            self._draw_rings(layout, show_updated=show_updated)
            return
        margin,gutter=14*s,8*s
        count=len(display.readings)
        column_width=(width-2*margin-(count-1)*gutter)/count
        slot_top = 33 * s
        bottom_pad = (24 * s if show_updated else 12 * s) + agent_reserve
        slot_bottom = max(slot_top + 48 * s, height - bottom_pad)
        slot_h = slot_bottom - slot_top
        lowest_kind = (
            min(display.readings, key=lambda r: display_remaining(r.window)).kind
            if count > 1 else None
        )
        for index,row in enumerate(display.readings):
            x=margin+index*(column_width+gutter)
            self._draw_bento_slot(x, slot_top, x + column_width, slot_bottom, active=(row.kind == lowest_kind))
            inner_x = x + 8 * s
            inner_w = max(1.0, column_width - 16 * s)
            label = window_label(row)
            value_color = c["text"] if row.tone == "neutral" else c[row.tone]
            remaining = self._animated_values.get(row.kind, display_remaining(row.window))
            headroom = headroom_for_reading(row, state.alert_threshold_percent)
            start, end = headroom_palette(c, headroom)
            bar_width, bar_height = max(1, round(inner_w)), max(4, round(CARD_BAR_HEIGHT * s))
            bar_y = slot_bottom - bar_height - 7 * s
            label_y = slot_top + max(9 * s, slot_h * 0.19)
            value_y = slot_top + max(28 * s, slot_h * 0.50)
            self.create_text(inner_x,label_y,text=label,font=self.label_font,fill=c["muted"],anchor="w")
            self.create_text(inner_x,value_y,text=row.value,font=self.value_font,fill=value_color,anchor="w")
            if row.risk:
                risk_y = min(bar_y - 7 * s, value_y + 17 * s)
                self.create_text(inner_x,risk_y,text=row.risk,font=self.label_font,fill=value_color,anchor="w")
            thresh_color = headroom_threshold_color(c, remaining, state.alert_threshold_percent)
            bar = progress_bar_image(
                bar_width, bar_height, remaining, c["trough"], start, end,
                threshold=float(state.alert_threshold_percent), show_ticks=True, show_tip=True,
                depleted_trough=c.get("depleted_trough"), tick_color=c.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            image = ImageTk.PhotoImage(bar)
            self._progress_images.append(image)
            self.create_image(inner_x, bar_y, image=image, anchor="nw")

    def _draw_agent_strip(self, width: float, height: float, inset: float, *, show_updated: bool) -> None:
        s, c = self.scale, self.colors
        chips, overflow = agent_chips(self.agent_snapshot, max_visible=2, include_idle=False)
        if not chips:
            return
        cy = height - (32 * s if show_updated else 16 * s)
        x = inset
        font = self.ring_caption_font if self.quota_style == "ring" else self.label_font
        for chip in chips:
            if chip.is_subagent:
                text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
            elif chip.subagent_count > 0:
                text = f"{chip.short_label} {chip.phase_label} · ↳{chip.subagent_count}"
            else:
                text = f"{chip.short_label} {chip.phase_label}"
            tw = font.measure(text)
            pill_w = tw + 22 * s
            if x + pill_w > width - inset:
                break
            dot_c = {"warning": c["warning"], "info": c["accent"], "ok": c["success"]}.get(chip.tone_role, c["muted"])
            if chip.is_subagent and chip.phase != "waiting_approval":
                dot_c = c["subagent"]
                bg_c = c["subagent_surface"]
            else:
                bg_c = c["warning_surface"] if chip.tone_role == "warning" else c["info_surface"]
            pill_h = max(14, round(18 * s))
            pill_img = pill_photo(
                max(20, round(pill_w)), pill_h, fill=bg_c, outline=c["border"], background=None,
            )
            self._pill_images.append(pill_img)
            self.create_image(x, cy - pill_h / 2, image=pill_img, anchor="nw")
            self.create_oval(x + 6 * s, cy - 3 * s, x + 12 * s, cy + 3 * s, fill=dot_c, outline="")
            self.create_text(x + 16 * s, cy, text=text, font=font, fill=c["text"], anchor="w")
            x += pill_w + 6 * s
        if overflow > 0 and x + 28 * s <= width - inset:
            self.create_text(x + 2 * s, cy, text=f"+{overflow}", font=font, fill=c["muted"], anchor="w")

    def _draw_rings(self, layout: RingCardLayout, *, show_updated: bool = True) -> None:
        s, colors = self.scale, self.colors
        diameter = round(CARD_RING_SIZE * s)
        ring_top = (layout.ring_top + (0 if show_updated else 6)) * s
        threshold = float(self.state.alert_threshold_percent)
        number_font, unit_font = self.ring_value_font, self.ring_percent_font
        baseline = ring_top + diameter / 2 + number_font.metrics("ascent") - number_font.metrics("linespace") / 2
        lowest_kind = (
            min(self.display.readings, key=lambda r: display_remaining(r.window)).kind
            if len(self.display.readings) > 1 else None
        )
        slot_top = max(32 * s, ring_top - 16 * s)
        slot_bottom = ring_top + diameter + RING_GAP * s + 10 * s
        for row, center in zip(self.display.readings, layout.centers):
            x = center * s
            col_half = layout.column_width * s / 2
            self._draw_bento_slot(x - col_half, slot_top, x + col_half, slot_bottom, active=(row.kind == lowest_kind))
            value_color = colors["text" if row.tone == "neutral" else row.tone]
            remaining = self._animated_values.get(row.kind, display_remaining(row.window))
            headroom = headroom_for_reading(row, threshold)
            start, end = headroom_palette(colors, headroom)
            thresh_color = headroom_threshold_color(colors, remaining, threshold)
            arc = quota_ring_image(
                diameter, round(CARD_RING_STROKE * s), remaining,
                colors["trough"], start, end_color=end, threshold=threshold,
                show_ticks=True, show_tip=True,
                depleted_track=colors.get("depleted_trough"),
                tick_color=colors.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            image = ImageTk.PhotoImage(arc, master=self)
            self._progress_images.append(image)
            self.create_image(x, ring_top, image=image, anchor="n", tags=("quota-ring", row.kind))
            self.create_text(x, ring_top - RING_GAP*s, text=window_label(row),
                             font=self.ring_period_font, fill=colors["muted"])
            number, unit = (row.value[:-1], "%") if row.value.endswith("%") else (row.value, "")
            number_width = number_font.measure(number)
            left = x - (number_width + unit_font.measure(unit)) / 2
            self.create_text(left, baseline - number_font.metrics("ascent"), text=number,
                             font=number_font, fill=value_color, anchor="nw", tags=("quota-ring-value", row.kind))
            self.create_text(left + number_width, baseline - unit_font.metrics("ascent"), text=unit,
                             font=unit_font, fill=value_color, anchor="nw", tags=("quota-ring-unit", row.kind))
            if row.risk:
                self.create_text(x, ring_top + diameter + RING_GAP*s, text=row.risk,
                                 font=self.ring_caption_font, fill=value_color)


class DesktopWidget:
    MIN_WIDTH = CARD_MIN_WIDTH
    DRAG_THRESHOLD = 5

    def __init__(
        self,
        root: tk.Tk,
        storage: Storage,
        *,
        on_open: Callable[[], None],
        on_refresh: Callable[[], None],
        on_settings: Callable[[], None],
        on_exit: Callable[[], None],
        on_preferences_changed: Callable[[], None],
        on_mode_change: Callable[[str], None] | None = None,
        colors: Mapping[str, str],
        font_family: str,
        shadow_opacity: float = 0.14,
        quota_style: str = "default",
    ):
        self.root = root
        self.storage = storage
        self.on_open = on_open
        self.on_refresh = on_refresh
        self.on_settings = on_settings
        self.on_exit = on_exit
        self.on_preferences_changed = on_preferences_changed
        self.on_mode_change = on_mode_change
        self.colors = colors
        self.font_family = font_family
        self._padding = 0
        self.MIN_WIDTH = round(CARD_MIN_WIDTH*dpi_scale(root))
        self._spinner_after = None
        self._state = MonitorViewState(status="unconfigured")
        self._display = quota_display(self._state)
        self._metered_state = MeteredViewState()
        self._view_mode = "plan"
        self._mode_press: str | None = None
        self._agent_snapshot = AgentActivitySnapshot()
        self._show_agents = True
        self._dirty_render = False
        self._preferences = storage.load_widget_preferences()
        self._hover: tk.Toplevel | None = None
        self._hover_label: tk.Label | None = None
        self._hover_after: str | None = None
        self._press: tuple[int, int, int, int] | None = None
        self._dragged = False
        self._closed = False
        self._menu_open = False
        self._context_menu: tk.Menu | None = None
        self._menu_topmost: tk.BooleanVar | None = None
        self._size = (self.MIN_WIDTH, 1)

        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title("火山方舟桌面容量")
        self.window._shadow_opacity = shadow_opacity
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.resizable(False, False)
        self.window.configure(background=colors["surface"])
        self.window.attributes("-topmost", self._preferences.topmost)
        install_window_effects(self.window, self.colors["surface"], round(16*dpi_scale(self.window)))
        self.geometry = WindowGeometry(self.window, storage, "widget", (
            CARD_MIN_WIDTH, RING_CARD_MIN_HEIGHT if quota_style == "ring" else BAR_CARD_MIN_HEIGHT))
        self._resize_press=None
        self._create_card(quota_style)
        self.window.bind("<Configure>",self._on_size,add=True)
        self._bind_recursive(self.card)
        self.render(self._state)
        if self._preferences.visible:
            self.show()
        else:
            self.window.withdraw()

    @property
    def visible(self) -> bool:
        return self._preferences.visible

    @property
    def topmost(self) -> bool:
        return self._preferences.topmost

    def _create_card(self, quota_style: str) -> None:
        self.card=QuotaCard(self.window,self.colors,self.font_family,quota_style)
        self.card.pack(fill="both",expand=True,padx=self._padding,pady=self._padding)
        self.action_button=ttk.Button(self.card,text="连接账号",style="Primary.TButton",command=self._quota_action)

    def set_quota_style(self, style: str) -> None:
        self.card.quota_style = style
        minimum_height = RING_CARD_MIN_HEIGHT if style == "ring" else BAR_CARD_MIN_HEIGHT
        self.geometry.set_minimum((CARD_MIN_WIDTH, minimum_height))
        width, height = self._size
        target_height = round(minimum_height * dpi_scale(self.window))
        if height < target_height:
            if self.window.winfo_viewable():
                x, y = self.window.winfo_x(), self.window.winfo_y()
            elif self._preferences.x is not None and self._preferences.y is not None:
                x, y = self._preferences.x, self._preferences.y
            else:
                x, y = self._default_position()
            _, top, _, bottom = self._work_area(x, y, width, height)
            height = min(target_height, bottom - top)
            x, y = self._clamp_position(x, y, width, height)
            self._size = (width, height)
            self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.render(self._state, self._display)

    def set_theme(self, colors: Mapping[str,str], shadow_opacity: float) -> None:
        self.colors=colors
        self.window.configure(background=colors["surface"])
        self.window._shadow_opacity=shadow_opacity
        self.card.colors=colors
        self.card._surface_key=None
        if self.visible:
            self.card.draw()
            apply_window_effects(self.window,colors["surface"])
        else:
            self._dirty_render = True
        if self._hover is not None:
            self._hover.destroy()
            self._hover=None
            self._hover_label=None

    def _bind_recursive(self, widget: tk.Misc) -> None:
        if widget is self.action_button:
            return
        widget.bind("<Motion>",self._resize_cursor,add=True)
        widget.bind("<Enter>", self._on_enter, add=True)
        widget.bind("<Leave>", self._on_leave, add=True)
        widget.bind("<ButtonPress-1>", self._on_press, add=True)
        widget.bind("<B1-Motion>", self._on_drag, add=True)
        widget.bind("<ButtonRelease-1>", self._on_release, add=True)
        widget.bind("<Button-3>", self._show_menu, add=True)
        for child in widget.winfo_children():
            self._bind_recursive(child)

    def _cancel_spinner(self) -> None:
        if self._spinner_after is not None:
            try:
                self.root.after_cancel(self._spinner_after)
            except tk.TclError:
                pass
            self._spinner_after = None

    def set_agent_activity(
        self,
        snapshot: AgentActivitySnapshot,
        *,
        show_on_card: bool,
    ) -> None:
        if self._closed:
            return
        self._agent_snapshot = snapshot
        self._show_agents = show_on_card
        if hasattr(self.card, "agent_snapshot"):
            self.card.agent_snapshot = snapshot
        if hasattr(self.card, "show_agents"):
            self.card.show_agents = show_on_card
        self.render(self._state, self._display)

    def set_metered_state(self, state: MeteredViewState, view_mode: str) -> None:
        if self._closed:
            return
        self._metered_state = state
        self._view_mode = view_mode
        if hasattr(self.card, "metered_state"):
            self.card.metered_state = state
        if hasattr(self.card, "view_mode"):
            self.card.view_mode = view_mode
        self.render(self._state, self._display)

    def render(self, state: MonitorViewState, display: QuotaDisplay | None = None) -> None:
        if self._closed:
            return
        self._state = state
        display = display or quota_display(state)
        self._display = display
        if not self.visible:
            self._dirty_render = True
            self._cancel_spinner()
            return
        self._dirty_render = False
        self.card.render(state, display)
        if getattr(self, "_view_mode", "plan") == "plan" and display.command == "check-credentials" and not display.readings:
            use_rings = self.card.quota_style == "ring"
            style = "RingCard.Primary.TButton" if use_rings else "Primary.TButton"
            self.action_button.configure(text=display.action, style=style)
            margin = RING_CARD_MARGIN if use_rings else 12
            bottom = RING_CARD_FOOTER_INSET if use_rings else 10
            self.action_button.place(relx=1, rely=1, x=-round(margin*self.card.scale),
                                     y=-round(bottom*self.card.scale), anchor="se",
                                     height=round(RING_ACTION_HEIGHT*self.card.scale))
        else:
            self.action_button.place_forget()
        self._fit_to_content()
        if state.is_refreshing and self._spinner_after is None:
            self._spin()
        if self._hover is not None and self._hover.winfo_viewable():
            self._show_hover()

    def _spin(self) -> None:
        self._spinner_after = None
        if self._closed or not self._state.is_refreshing or not self.visible:
            return
        if motion_tk.prefers_reduced_motion():
            return
        try:
            if self.window.winfo_viewable():
                self.card.phase = (self.card.phase - 30) % 360
                self.card.draw()
        except Exception:
            logger.exception("Desktop widget spinner tick failed")
        finally:
            if not self._closed and self._state.is_refreshing and self.visible and not motion_tk.prefers_reduced_motion():
                self._spinner_after = self.root.after(90, self._spin)

    def _fit_to_content(self) -> None:
        if self._closed or self.geometry.initialized:
            return
        self.window.update_idletasks()
        width=max(self.MIN_WIDTH,self.card.winfo_reqwidth())
        height=max(1,self.card.winfo_reqheight())
        self.geometry.fit((width,height))
        self._size=self.geometry.pixel_size

    def show(self) -> None:
        if self._closed:
            return
        if self._dirty_render:
            self.render(self._state, self._display)
        self._fit_to_content()
        width, height = self._size
        if self._preferences.x is None or self._preferences.y is None:
            x, y = self._default_position()
        else:
            x, y = self._preferences.x, self._preferences.y
        x, y = self._clamp_position(x, y, width, height)
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.window.update_idletasks()
        self.window.attributes("-topmost", self._preferences.topmost)
        self.window.deiconify()
        apply_window_effects(self.window, self.colors["surface"])
        set_rounded_region(self.window, round(20*dpi_scale(self.window)))
        if self._state.is_refreshing and self._spinner_after is None:
            self._spin()

    def set_visible(self, visible: bool) -> None:
        self._save_preferences(replace(self._preferences, visible=visible))
        if visible:
            self.show()
        else:
            self._cancel_spinner()
            self._cancel_hover()
            self.window.withdraw()

    def toggle_topmost(self) -> None:
        topmost = not self._preferences.topmost
        self._save_preferences(replace(self._preferences, topmost=topmost))
        self.window.attributes("-topmost", topmost)

    def _save_preferences(self, preferences: WidgetPreferences) -> None:
        self._preferences = preferences
        try:
            self.storage.save_widget_preferences(preferences)
        except CacheError as exc:
            logger.warning("Could not save desktop widget preferences: %s", exc.message)
        self.on_preferences_changed()

    def _on_enter(self, event: tk.Event) -> None:
        self._cancel_hover()
        if not self.card._card_hovered:
            self.card._card_hovered = True
            self.card.draw()
        if self.visible:
            self._hover_after = self.root.after(350, self._show_hover)

    def _on_leave(self, event: tk.Event) -> None:
        self.root.after(60, self._hide_hover_if_outside)

    def _hide_hover_if_outside(self) -> None:
        if self._closed:
            return
        containing = self.root.winfo_containing(
            self.root.winfo_pointerx(), self.root.winfo_pointery()
        )
        while containing is not None:
            if containing == self.window:
                return
            containing = getattr(containing, "master", None)
        if self.card._card_hovered or self.card._refresh_hovered:
            self.card._card_hovered = False
            self.card._refresh_hovered = False
            self.card.draw()
        self._cancel_hover()

    def _cancel_hover(self) -> None:
        if self._hover_after is not None:
            try:
                self.root.after_cancel(self._hover_after)
            except tk.TclError:
                pass
            self._hover_after = None
        if self._hover is not None and self._hover.winfo_exists():
            self._hover.withdraw()

    def _show_hover(self) -> None:
        self._hover_after = None
        if self._closed or not self.visible or not self.window.winfo_viewable():
            return
        if self._hover is None:
            hover = tk.Toplevel(self.root)
            hover.withdraw()
            hover.title("火山方舟容量摘要")
            hover.overrideredirect(True)
            hide_from_taskbar(hover)
            hover.attributes("-topmost", True)
            hover.configure(background=self.colors["surface"])
            install_window_effects(hover, self.colors["surface"], round(16*dpi_scale(hover)))
            panel = RoundedPanel(
                hover,
                radius=13,
                fill=self.colors["card"],
                outline=self.colors["border"],
                background=self.colors["card"],
                padding=(10, 7),
            )
            panel.pack(padx=6, pady=6)
            self._hover_label = tk.Label(
                panel.content,
                justify="left",
                background=self.colors["card"],
                foreground=self.colors["text"],
                font=(self.font_family, 9),
            )
            self._hover_label.pack()
            self._hover = hover
        summary = hover_summary(self._state, self._display)
        m_line = metered_hover_line(getattr(self, "_metered_state", None))
        if m_line:
            summary = f"{summary}\n{m_line}"
        self._hover_label.config(text=summary)
        self._hover.update_idletasks()
        width = self._hover.winfo_reqwidth()
        height = self._hover.winfo_reqheight()
        x = self.window.winfo_x()
        y = self.window.winfo_y() - height - 8
        left, top, right, bottom = self._work_area(x, y, width, height)
        if y < top:
            y = self.window.winfo_y() + self.window.winfo_height() + 8
        x, y = self._clamp_position(x, y, width, height)
        self._hover.geometry(f"{width}x{height}+{x}+{y}")
        self._hover.deiconify()
        apply_window_effects(self._hover, self.colors["surface"])
        set_rounded_region(self._hover, round(16*dpi_scale(self._hover)))

    def _on_size(self,event:tk.Event) -> None:
        # Mapping can deliver a 1×1 placeholder event before the restored size.
        if event.widget != self.window or min(event.width, event.height) <= 1:
            return
        if self._size != (event.width, event.height):
            self._size = (event.width, event.height)
            set_rounded_region(self.window, round(16*dpi_scale(self.window)))

    def _edge(self,event:tk.Event) -> str:
        x,y=event.x_root-self.window.winfo_rootx(),event.y_root-self.window.winfo_rooty()
        edge=round(7*dpi_scale(self.window))
        return ("n" if y<edge else "s" if y>=self.window.winfo_height()-edge else "") + (
            "w" if x<edge else "e" if x>=self.window.winfo_width()-edge else "")

    def _resize_cursor(self,event:tk.Event) -> None:
        edge=self._edge(event)
        cursors={"n":"size_ns","s":"size_ns","e":"size_we","w":"size_we",
                 "ne":"size_ne_sw","sw":"size_ne_sw","nw":"size_nw_se","se":"size_nw_se"}
        if edge:
            event.widget.configure(cursor=cursors[edge])
            return
        if getattr(event, "widget", None) is self.card:
            ref_hit = self.card.refresh_hit(event.x, event.y)
            mode_hit = self.card.mode_hit(event.x, event.y) is not None
            if ref_hit != self.card._refresh_hovered:
                self.card._refresh_hovered = ref_hit
                self.card.draw()
            event.widget.configure(cursor="hand2" if (ref_hit or mode_hit) else "")
            return
        event.widget.configure(cursor="")

    def _on_press(self, event: tk.Event) -> None:
        self._cancel_hover()
        if getattr(event, "widget", None) is self.card:
            if self.card.refresh_hit(event.x, event.y):
                self._refresh_press = True
                return
            hit_mode = self.card.mode_hit(event.x, event.y)
            if hit_mode is not None:
                self._mode_press = hit_mode
                return
        self._refresh_press = False
        self._mode_press = None
        edge=self._edge(event)
        if edge:
            self._resize_press=(edge,event.x_root,event.y_root,self.window.winfo_x(),
                                self.window.winfo_y(),self.window.winfo_width(),self.window.winfo_height())
            return
        self._press = (
            event.x_root,
            event.y_root,
            self.window.winfo_x(),
            self.window.winfo_y(),
        )
        self._dragged = False

    def _on_drag(self, event: tk.Event) -> None:
        if self._resize_press is not None:
            edge,sx,sy,x,y,w,h=self._resize_press
            dx,dy=event.x_root-sx,event.y_root-sy
            left,top,right,bottom=self._work_area(x,y,w,h)
            scale = dpi_scale(self.window)
            minw, minh = (round(n * scale) for n in self.geometry.minimum)
            nw=min(max(minw,w+dx if "e" in edge else w-dx if "w" in edge else w),right-left)
            nh=min(max(minh,h+dy if "s" in edge else h-dy if "n" in edge else h),bottom-top)
            nx=x+w-nw if "w" in edge else x
            ny=y+h-nh if "n" in edge else y
            nx,ny=self._clamp_position(nx,ny,nw,nh)
            self.window.geometry(f"{nw}x{nh}+{nx}+{ny}")
            return
        if self._press is None:
            return
        start_x, start_y, window_x, window_y = self._press
        dx = event.x_root - start_x
        dy = event.y_root - start_y
        if not self._dragged and max(abs(dx), abs(dy)) < self.DRAG_THRESHOLD:
            return
        self._dragged = True
        self.window.geometry(f"+{window_x + dx}+{window_y + dy}")

    def _on_release(self, event: tk.Event) -> None:
        if getattr(self, "_refresh_press", False):
            self._refresh_press = False
            if getattr(event, "widget", None) is self.card and self.card.refresh_hit(event.x, event.y):
                self.on_refresh()
            return
        if self._mode_press is not None:
            mode = self._mode_press
            self._mode_press = None
            if getattr(event, "widget", None) is self.card and self.card.mode_hit(event.x, event.y) == mode:
                if self.on_mode_change is not None:
                    self.on_mode_change(mode)
            return
        if self._resize_press is not None:
            self._resize_press=None
            self.geometry.flush()
            self._save_preferences(replace(self._preferences,x=self.window.winfo_x(),y=self.window.winfo_y()))
            return
        if self._press is None:
            return
        dragged = self._dragged
        self._press = None
        self._dragged = False
        if dragged:
            x, y = self._clamp_position(
                self.window.winfo_x(),
                self.window.winfo_y(),
                self.window.winfo_width(),
                self.window.winfo_height(),
            )
            self.window.geometry(f"+{x}+{y}")
            self._save_preferences(replace(self._preferences, x=x, y=y))
        elif getattr(self, "_view_mode", "plan") == "plan" and self._state.status == "unconfigured":
            self.on_settings()
        else:
            self.on_open()

    def _defer_menu_action(self, callback: Callable[[], None]) -> Callable[[], None]:
        def dispatch() -> None:
            def run() -> None:
                if not self._closed:
                    callback()

            try:
                self.root.after(0, run)
            except tk.TclError:
                pass

        return dispatch

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            try:
                self._context_menu.destroy()
            except tk.TclError:
                pass
            self._context_menu = None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or self._menu_open:
            return "break"
        self._cancel_hover()
        self._destroy_context_menu()
        menu = tk.Menu(self.window, tearoff=False, font=(self.font_family, 9))
        self._context_menu = menu
        for line in menu_lines(self._state):
            menu.add_command(label=line, state="disabled")
        metered_state = getattr(self, "_metered_state", None)
        for line in metered_menu_lines(metered_state):
            menu.add_command(label=line, state="disabled")
        menu.add_separator()
        menu.add_command(label="打开详细用量", command=self._defer_menu_action(self.on_open))
        if metered_state and metered_state.accounts and getattr(self, "on_mode_change", None) is not None:
            target = "plan" if getattr(self, "_view_mode", "plan") == "metered" else "metered"
            label = "切换到套餐卡片" if target == "plan" else "切换到按量卡片"
            menu.add_command(
                label=label,
                command=self._defer_menu_action(lambda m=target: self.on_mode_change(m)),
            )
        display = self._display
        menu.add_command(
            label=display.action,
            command=self._defer_menu_action(self._quota_action),
            state="normal" if display.action_enabled else "disabled",
        )
        self._menu_topmost = tk.BooleanVar(self.window, self.topmost)
        menu.add_checkbutton(
            label="置顶显示",
            variable=self._menu_topmost,
            command=self._defer_menu_action(self.toggle_topmost),
        )
        menu.add_command(
            label="隐藏桌面卡片",
            command=self._defer_menu_action(lambda: self.set_visible(False)),
        )
        menu.add_command(label="设置", command=self._defer_menu_action(self.on_settings))
        menu.add_separator()
        menu.add_command(label="退出", command=self._defer_menu_action(self.on_exit))
        self._menu_open = True
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu_open = False
            menu.grab_release()
        return "break"

    def _quota_action(self) -> None:
        if self._display.command == "check-credentials":
            self.on_settings()
        else:
            self.on_refresh()

    def reclamp(self) -> None:
        if self._closed or not self.visible or not self.window.winfo_exists():
            return
        width, height = self._size
        if self.window.winfo_viewable():
            x, y = self.window.winfo_x(), self.window.winfo_y()
        elif self._preferences.x is not None and self._preferences.y is not None:
            x, y = self._preferences.x, self._preferences.y
        else:
            x, y = self._default_position()
        new_x, new_y = self._clamp_position(x, y, width, height)
        if (new_x, new_y) != (x, y):
            self.window.geometry(f"{width}x{height}+{new_x}+{new_y}")
            set_rounded_region(self.window, round(20 * dpi_scale(self.window)))
            self._save_preferences(replace(self._preferences, x=new_x, y=new_y))

    def _default_position(self) -> tuple[int, int]:
        width, height = self._size
        rect = RECT()
        if _user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.right - width - 24, rect.bottom - height - 24
        return (
            self.root.winfo_screenwidth() - width - 24,
            self.root.winfo_screenheight() - height - 80,
        )

    def _clamp_position(
        self, x: int, y: int, width: int, height: int
    ) -> tuple[int, int]:
        left, top, right, bottom = self._work_area(x, y, width, height)
        max_x = max(left, right - width)
        max_y = max(top, bottom - height)
        return min(max(x, left), max_x), min(max(y, top), max_y)

    def _work_area(self, x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
        user32 = _user32
        point = wintypes.POINT(x + width // 2, y + height // 2)
        monitor = user32.MonitorFromPoint(point, 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.rcWork
            return rect.left, rect.top, rect.right, rect.bottom
        rect = RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def close(self) -> None:
        if self._closed:
            return
        self.geometry.flush()
        self._closed = True
        if self._spinner_after is not None:
            self.root.after_cancel(self._spinner_after)
            self._spinner_after = None
        self._cancel_hover()
        self._destroy_context_menu()
        for window in (self._hover, self.window):
            if window is not None:
                try:
                    window.destroy()
                except tk.TclError:
                    pass
        self._hover = None
