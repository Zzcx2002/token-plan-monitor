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
)
from .storage import Storage
from .ui_graphics import (
    RoundedPanel, apply_window_effects, dpi_scale, install_window_effects,
    progress_bar_image, quota_ring_image, rounded_photo, set_rounded_region,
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
        self.agent_snapshot = AgentActivitySnapshot()
        self.show_agents = True
        self.phase=0
        self._surface_key=None
        self._surface=None
        self._progress_images=[]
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

    def _draw_mode_pill(self, right_x: float, header_y: float) -> float:
        self._mode_rects.clear()
        if not self.metered_state.accounts:
            return right_x
        c, s = self.colors, self.scale
        font = self.ring_caption_font if self.quota_style == "ring" else self.label_font
        pill_w = round(72 * s)
        pill_h = round(18 * s)
        x1 = right_x - pill_w
        y1 = header_y - pill_h / 2
        x2 = right_x
        y2 = header_y + pill_h / 2
        self.create_rectangle(x1, y1, x2, y2, fill=c["trough"], outline=c["border"])
        half = pill_w / 2
        for idx, (mode, text) in enumerate((("plan", "套餐"), ("metered", "按量"))):
            sx1 = x1 + idx * half
            sx2 = sx1 + half
            if self.view_mode == mode:
                self.create_rectangle(sx1 + 1, y1 + 1, sx2 - 1, y2 - 1, fill=c["card"], outline="")
                fg = c["text"]
            else:
                fg = c["muted"]
            self.create_text((sx1 + sx2) / 2, header_y, text=text, font=font, fill=fg, anchor="center")
            self._mode_rects[mode] = (sx1, y1, sx2, y2)
        return x1 - 6 * s

    def _draw_metered(self, width: float, height: float, inset: float, header_y: float) -> None:
        c, s = self.colors, self.scale
        vm = metered_card_view_model(self.metered_state)
        use_rings = self.quota_style == "ring"
        title_font = self.ring_title_font if use_rings else self.title_font
        caption_font = self.ring_caption_font if use_rings else self.label_font
        dot_x = width - inset - 3 * s
        tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
        colour = c.get(tone_map.get(vm.status_tone, "muted"), c["muted"])
        self.create_oval(dot_x - 3 * s, 17 * s, dot_x + 3 * s, 23 * s, fill=colour, outline="")
        right_edge = dot_x - 8 * s
        if vm.status_badge != "按量正常":
            self.create_text(right_edge, header_y, text=vm.status_badge, font=caption_font, fill=colour, anchor="e")
            right_edge -= caption_font.measure(vm.status_badge) + 8 * s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(vm.title, right_edge - 8 * s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

        agent_reserve = 22 * s if self.has_agent_strip else 0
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
        extra = max(0, height - BAR_CARD_MIN_HEIGHT * s)
        margin, gutter = 18 * s, 8 * s
        count = len(vm.columns)
        col_w = (width - 2 * margin - (count - 1) * gutter) / count
        y_shift = -agent_reserve * 0.45
        for idx, col in enumerate(vm.columns):
            x = margin + idx * (col_w + gutter)
            val_color = c["text"] if col.tone == "neutral" else c.get(col.tone, c["text"])
            self.create_text(x, 43 * s + extra * 0.35 + y_shift, text=col.title,
                             font=self.label_font, fill=c["muted"], anchor="w")
            self.create_text(x, 65 * s + extra * 0.6 + y_shift, text=col.value,
                             font=self.value_font, fill=val_color, anchor="w")
            if col.progress_ratio is not None:
                bar_w = max(1, round(col_w))
                bar_h = max(4, round(CARD_BAR_HEIGHT * s))
                pct = max(0.0, min(100.0, col.progress_ratio * 100.0))
                bar = progress_bar_image(
                    bar_w, bar_h, pct, c["trough"], c["metered_official"], c["accent"],
                )
                image = ImageTk.PhotoImage(bar)
                self._progress_images.append(image)
                self.create_image(x, 86 * s + extra + y_shift, image=image, anchor="nw")
                if col.subtitle:
                    self.create_text(x, 100 * s + extra + y_shift, text=col.subtitle,
                                     font=caption_font, fill=c["muted"], anchor="w")
            elif col.subtitle:
                self.create_text(x, 88 * s + extra * 0.8 + y_shift, text=col.subtitle,
                                 font=caption_font, fill=c["muted"], anchor="w")

    def draw(self) -> None:
        c,s=self.colors,self.scale
        width,height=self.winfo_width(),self.winfo_height()
        if min(width,height)<=1:
            return
        self.configure(background=c["surface"])
        key=width,height,c["card_top"],c["card_bottom"]
        if key!=self._surface_key:
            self._surface=rounded_photo(width,height,radius=round(20*s),fill=c["card_top"],
                                        end_fill=c["card_bottom"])
            self._surface_key=key
        self.delete("all")
        self.create_image(0,0,image=self._surface,anchor="nw")
        extra=max(0,height-BAR_CARD_MIN_HEIGHT*s)
        state=self.state
        display=self.display
        use_rings = self.quota_style == "ring"
        layout = ring_card_layout(width/s, height/s, len(display.readings)) if use_rings else None
        inset = (RING_CARD_MARGIN if use_rings else 18) * s
        header_y = RING_CARD_HEADER_CENTER * s
        if self.view_mode == "metered" and self.metered_state.accounts:
            self._draw_metered(width, height, inset, header_y)
            return
        title_font = self.ring_title_font if use_rings else self.title_font
        caption_font = self.ring_caption_font if use_rings else self.label_font
        tone=display.tone
        colour=c[{"ok":"success","warning":"warning","error":"error","unconfigured":"muted"}[tone]]
        dot_x = width - inset - 3*s
        message=None
        if display.status != "数据正常":
            message=display.status
        right_edge=dot_x-10*s-caption_font.measure(message) if message else dot_x-4*s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(card_title(state), right_edge - 10*s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")
        if state.is_refreshing:
            self.create_arc(dot_x-4*s,16*s,dot_x+4*s,24*s,start=self.phase,extent=270,
                            style="arc",outline=c["accent"],width=max(1,round(2*s)))
        else:
            self.create_oval(dot_x-3*s,17*s,dot_x+3*s,23*s,fill=colour,outline="")
        if message:
            self.create_text(dot_x-10*s, header_y, text=message, font=caption_font,
                             fill=c["muted"] if state.is_refreshing else colour, anchor="e")
        show_updated = card_shows_updated(state, display)
        agent_reserve = 22 * s if self.has_agent_strip else 0
        if self.has_agent_strip:
            self._draw_agent_strip(width, height, inset, show_updated=show_updated)
        if show_updated:
            footer_y = layout.footer_center*s if layout is not None else height-12*s
            self.create_text(inset, footer_y, text=display.updated, font=caption_font, fill=c["muted"], anchor="w")
        self._progress_images=[]
        if not display.readings:
            empty = "连接账号后查看套餐余量" if state.status == "unconfigured" else "尚无套餐余量记录"
            self.create_text(inset, height/2 if use_rings else 55*s+extra/2, text=empty,
                             font=caption_font, fill=c["muted"], anchor="w")
            return
        if layout is not None:
            self._draw_rings(layout, show_updated=show_updated)
            return
        margin,gutter=18*s,8*s
        count=len(display.readings)
        column_width=(width-2*margin-(count-1)*gutter)/count
        y_shift = (0 if show_updated else 8 * s) - agent_reserve * 0.45
        for index,row in enumerate(display.readings):
            x=margin+index*(column_width+gutter)
            label=WINDOW_LABELS[row.kind]
            value_color = c["text"] if row.tone == "neutral" else c[row.tone]
            remaining = display_remaining(row.window)
            headroom = headroom_for_reading(row, state.alert_threshold_percent)
            start, end = headroom_palette(c, headroom)
            self.create_text(x,43*s+extra*.35+y_shift,text=label,font=self.label_font,fill=c["muted"],anchor="w")
            self.create_text(x,65*s+extra*.6+y_shift,text=row.value,font=self.value_font,fill=value_color,anchor="w")
            if row.risk:
                self.create_text(x,85*s+extra*.8+y_shift,text=row.risk,font=self.label_font,fill=value_color,anchor="w")
            bar_width, bar_height = max(1, round(column_width)), max(4, round(CARD_BAR_HEIGHT * s))
            thresh_color = headroom_threshold_color(c, remaining, state.alert_threshold_percent)
            bar = progress_bar_image(
                bar_width, bar_height, remaining, c["trough"], start, end,
                threshold=float(state.alert_threshold_percent), show_ticks=True, show_tip=True,
                depleted_trough=c.get("depleted_trough"), tick_color=c.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            image = ImageTk.PhotoImage(bar)
            self._progress_images.append(image)
            self.create_image(x, 95 * s + extra + y_shift - agent_reserve * 0.35, image=image, anchor="nw")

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
            self.create_rectangle(x, cy - 9 * s, x + pill_w, cy + 9 * s, fill=bg_c, outline=c["border"])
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
        for row, center in zip(self.display.readings, layout.centers):
            x = center * s
            value_color = colors["text" if row.tone == "neutral" else row.tone]
            remaining = display_remaining(row.window)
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
            self.create_text(x, ring_top - RING_GAP*s, text=WINDOW_LABELS[row.kind],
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
        self.window.resizable(False, False)
        self.window.configure(background=colors["surface"])
        self.window.attributes("-topmost", self._preferences.topmost)
        install_window_effects(self.window, self.colors["surface"], round(20*dpi_scale(self.window)))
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
        try:
            if self.window.winfo_viewable():
                self.card.phase = (self.card.phase - 30) % 360
                self.card.draw()
        except Exception:
            logger.exception("Desktop widget spinner tick failed")
        finally:
            if not self._closed and self._state.is_refreshing and self.visible:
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
        self.window.deiconify()
        self.window.attributes("-topmost", self._preferences.topmost)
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
            hover.title("火山方舟容量摘要")
            hover.overrideredirect(True)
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
            set_rounded_region(self.window, round(20*dpi_scale(self.window)))

    def _edge(self,event:tk.Event) -> str:
        x,y=event.x_root-self.window.winfo_rootx(),event.y_root-self.window.winfo_rooty()
        edge=round(7*dpi_scale(self.window))
        return ("n" if y<edge else "s" if y>=self.window.winfo_height()-edge else "") + (
            "w" if x<edge else "e" if x>=self.window.winfo_width()-edge else "")

    def _resize_cursor(self,event:tk.Event) -> None:
        edge=self._edge(event)
        cursors={"n":"size_ns","s":"size_ns","e":"size_we","w":"size_we",
                 "ne":"size_ne_sw","sw":"size_ne_sw","nw":"size_nw_se","se":"size_nw_se"}
        event.widget.configure(cursor=cursors.get(edge,""))

    def _on_press(self, event: tk.Event) -> None:
        self._cancel_hover()
        if getattr(event, "widget", None) is self.card:
            hit_mode = self.card.mode_hit(event.x, event.y)
            if hit_mode is not None:
                self._mode_press = hit_mode
                return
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
