"""Desktop card Canvas widget (bar and ring styles + metered summary mode)."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping

from PIL import ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import agent_chips, visible_hud_sessions
from ..core.appearance import (
    CARD_BAR_HEIGHT,
    CARD_RING_SIZE,
    CARD_RING_STROKE,
    RING_CARD_FONTS,
    RING_CARD_HEADER_CENTER,
    RING_CARD_MARGIN,
    RING_CARD_PERCENT_SIZE,
    RING_CARD_VALUE_WIDTH,
    RING_GAP,
    RingCardLayout,
    headroom_palette,
    headroom_threshold_color,
    installed_fonts,
    ring_card_layout,
)
from ..core.models import MonitorViewState
from ..core.presentation import (
    QuotaDisplay,
    card_shows_updated,
    card_title,
    display_remaining,
    headroom_for_reading,
    quota_display,
    window_label,
)
from ..metered.models import MeteredViewState
from ..metered.presentation import metered_card_view_model
from . import motion as motion_tk
from .tk_surfaces import pill_photo, progress_bar_image, quota_ring_image, rounded_photo
from .win32_display import dpi_scale

BAR_CARD_MIN_HEIGHT = 124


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

