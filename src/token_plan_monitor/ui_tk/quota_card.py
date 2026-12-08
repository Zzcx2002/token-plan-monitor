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
    RING_CARD_FONTS,
    RING_CARD_HEADER_CENTER,
    RING_CARD_MARGIN,
    RING_CARD_PERCENT_SIZE,
    RING_CARD_VALUE_WIDTH,
    headroom_palette,
    headroom_threshold_color,
    installed_numeric_font,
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
from .tk_icons import (
    dot_image,
    refresh_icon_image,
    spinner_frame_image,
    subagent_branch_image,
)
from .tk_surfaces import mix_color, pill_photo, progress_bar_image, quota_ring_image, rounded_photo
from .win32_display import dpi_scale

BAR_CARD_MIN_HEIGHT = 124


class QuotaCard(tk.Canvas):
    """Draw labels on the gradient itself, without opaque label rectangles."""
    def __init__(self, master: tk.Misc, colors: Mapping[str,str], font_family: str,
                 quota_style: str = "default"):
        self.scale=dpi_scale(master)
        self.colors,self.font_family=colors,font_family
        self.quota_style = quota_style
        self.title_font=tkfont.Font(root=master,family=font_family,size=9,weight="bold")
        self.label_font=tkfont.Font(root=master,family=font_family,size=9)
        self._compact_label_font = tkfont.Font(root=master, family=font_family, size=8)
        numeric_font = installed_numeric_font(tkfont.families(master))
        self.value_font = tkfont.Font(root=master, family=numeric_font, size=18, weight="bold")
        self._bar_value_font = tkfont.Font(root=master, family=numeric_font, size=18, weight="bold")
        sizes = RING_CARD_FONTS
        self.ring_title_font = tkfont.Font(
            root=master, family=font_family, size=-round(sizes.title * self.scale), weight="bold",
        )
        self.ring_period_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.period * self.scale))
        self.ring_caption_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.caption * self.scale))
        self.ring_value_font = tkfont.Font(root=master, family=numeric_font,
                                           size=-round(sizes.value * self.scale), weight="bold")
        self.ring_percent_font = tkfont.Font(root=master, family=numeric_font,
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
        self._refresh_pressed = False
        self._mode_hovered: str | None = None
        self._mode_pressed: str | None = None
        self._mode_thumb_t = 0.0
        self._refresh_hover_t = 0.0
        self._refresh_press_t = 0.0
        self._refresh_reveal_t = 0.0
        self.agent_snapshot = AgentActivitySnapshot()
        self.show_agents = True
        self.phase=0
        self._surface_key=None
        self._surface=None
        self._progress_images=[]
        self._slot_images: list[ImageTk.PhotoImage] = []
        self._pill_images: list[ImageTk.PhotoImage] = []
        self._refresh_photo: ImageTk.PhotoImage | None = None
        self._refresh_center: tuple[float, float] | None = None
        self._refresh_icon_size: int = 12
        self._ring_font_key: tuple[int, int] | None = None
        self._bar_font_key: tuple[tuple[str, ...], int, int] | None = None
        self._animated_values: dict[str, float] = {}
        self._animators: dict[str, motion_tk.ValueAnimator] = {}
        self._metered_anim_values: dict[str, float] = {}
        self._metered_animators: dict[str, motion_tk.ValueAnimator] = {}
        self._draw_scheduled = False
        self._draw_after_id: str | None = None
        self._in_render = False
        self._mode_anim = motion_tk.ValueAnimator(
            self, self._on_mode_thumb_frame, duration_ms=motion_tk.DUR_FAST, easing=motion_tk.ease_enter, initial=0.0,
        )
        self._refresh_hover_driver = motion_tk.HoverPressDriver(self, self._on_refresh_motion_frame)
        self._refresh_reveal_anim = motion_tk.ValueAnimator(
            self, self._on_refresh_reveal_frame, duration_ms=110, easing=motion_tk.ease_enter, initial=0.0,
        )
        self.bind("<Configure>",lambda event:self.draw())
        self.bind("<Destroy>", self._on_destroy, add=True)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._cancel_scheduled_draw()

    def _cancel_scheduled_draw(self) -> None:
        if self._draw_after_id is not None:
            try:
                self.after_cancel(self._draw_after_id)
            except tk.TclError:
                pass
            self._draw_after_id = None
        self._draw_scheduled = False

    def _schedule_animated_draw(self) -> None:
        if self._draw_scheduled:
            return
        try:
            if not self.winfo_exists():
                return
            self._draw_scheduled = True
            self._draw_after_id = self.after_idle(self._flush_animated_draw)
        except tk.TclError:
            self._draw_scheduled = False
            self._draw_after_id = None

    def _flush_animated_draw(self) -> None:
        self._draw_after_id = None
        self._draw_scheduled = False
        try:
            if self.winfo_exists():
                self.draw()
        except tk.TclError:
            pass

    def _is_viewable(self) -> bool:
        try:
            return bool(self.winfo_exists() and self.winfo_viewable())
        except tk.TclError:
            return False

    def _on_mode_thumb_frame(self, val: float) -> None:
        self._mode_thumb_t = max(0.0, min(1.0, float(val)))
        if self._in_render:
            return
        if self._mode_anim.is_running:
            self._schedule_animated_draw()
        else:
            self.draw()

    def _on_refresh_motion_frame(self, hover_t: float, press_t: float) -> None:
        self._refresh_hover_t = hover_t
        self._refresh_press_t = press_t
        if self._in_render:
            return
        driver = self._refresh_hover_driver
        if driver._hover_anim.is_running or driver._press_anim.is_running:
            self._schedule_animated_draw()
        else:
            self.draw()

    def _on_refresh_reveal_frame(self, val: float) -> None:
        self._refresh_reveal_t = max(0.0, min(1.0, float(val)))
        if self._in_render:
            return
        if self._refresh_reveal_anim.is_running:
            self._schedule_animated_draw()
        else:
            self.draw()

    def set_card_hovered(self, hovered: bool) -> None:
        want = bool(hovered)
        if want == self._card_hovered:
            return
        self._card_hovered = want
        target = 1.0 if (want or self.state.is_refreshing) else 0.0
        self._refresh_reveal_anim.easing = motion_tk.ease_enter if target > 0.5 else motion_tk.ease_exit
        if self._is_viewable():
            self._refresh_reveal_anim.animate_to(target)
        else:
            self._refresh_reveal_anim.snap(target)

    def set_refresh_hovered(self, hovered: bool) -> None:
        want = bool(hovered)
        if want == self._refresh_hovered:
            return
        self._refresh_hovered = want
        self._refresh_hover_driver.set_hover(want)

    def set_refresh_pressed(self, pressed: bool) -> None:
        want = bool(pressed)
        if want == self._refresh_pressed:
            return
        self._refresh_pressed = want
        self._refresh_hover_driver.set_pressed(want)

    def set_mode_hovered(self, mode: str | None) -> None:
        if mode != self._mode_hovered:
            self._mode_hovered = mode
            self.draw()

    def set_mode_pressed(self, mode: str | None) -> None:
        if mode != self._mode_pressed:
            self._mode_pressed = mode
            self.draw()

    def set_view_mode(self, mode: str) -> None:
        self.view_mode = mode
        target = 1.0 if mode == "metered" else 0.0
        if abs(self._mode_anim.target - target) > 1e-6 or abs(self._mode_thumb_t - target) > 1e-6:
            if self._is_viewable():
                self._mode_anim.animate_to(target)
            else:
                self._mode_anim.snap(target)

    def snap_motion_states(self) -> None:
        prev_in_render = self._in_render
        self._in_render = True
        try:
            self._refresh_hover_driver.snap(
                1.0 if self._refresh_hovered else 0.0,
                1.0 if self._refresh_pressed else 0.0,
            )
            reveal_target = 1.0 if (self._card_hovered or self.state.is_refreshing) else 0.0
            self._refresh_reveal_anim.stop()
            self._refresh_reveal_anim.current = self._refresh_reveal_anim.target = self._refresh_reveal_t = reveal_target
            mode_target = 1.0 if self.view_mode == "metered" else 0.0
            self._mode_anim.stop()
            self._mode_anim.current = self._mode_anim.target = self._mode_thumb_t = mode_target
        finally:
            self._in_render = prev_in_render

    def _sync_metered_animators(self) -> None:
        if not self.metered_state.accounts:
            return
        vm = metered_card_view_model(self.metered_state)
        viewable = self._is_viewable() and self.view_mode == "metered"
        for idx, col in enumerate(vm.columns):
            if col.progress_ratio is None:
                continue
            key = f"{idx}:{col.title}"
            target = max(0.0, min(100.0, col.progress_ratio * 100.0))
            anim = self._metered_animators.get(key)
            if anim is None:
                def _on_m_frame(val: float, k: str = key) -> None:
                    self._metered_anim_values[k] = val
                    if self._in_render:
                        return
                    a = self._metered_animators.get(k)
                    if a is not None and a.is_running:
                        self._schedule_animated_draw()
                    else:
                        self.draw()
                anim = motion_tk.ValueAnimator(
                    self, _on_m_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter, initial=target,
                )
                self._metered_animators[key] = anim
                self._metered_anim_values[key] = target
            elif viewable:
                anim.animate_to(target)
            else:
                anim.snap(target)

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
        self._in_render = True
        try:
            viewable = self._is_viewable()
            for row in display.readings:
                target = display_remaining(row.window)
                anim = self._animators.get(row.kind)
                if anim is None:
                    def _on_frame(val: float, k: str = row.kind) -> None:
                        self._animated_values[k] = val
                        if self._in_render:
                            return
                        a = self._animators.get(k)
                        if a is not None and a.is_running:
                            self._schedule_animated_draw()
                        else:
                            self.draw()
                    anim = motion_tk.ValueAnimator(
                        self, _on_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter,
                        initial=target,
                    )
                    self._animators[row.kind] = anim
                    self._animated_values[row.kind] = target
                elif viewable:
                    anim.animate_to(target)
                else:
                    anim.snap(target)
            self._sync_metered_animators()
            mode_target = 1.0 if self.view_mode == "metered" else 0.0
            if abs(self._mode_anim.target - mode_target) > 1e-6:
                if viewable:
                    self._mode_anim.animate_to(mode_target)
                else:
                    self._mode_anim.snap(mode_target)
            reveal_target = 1.0 if (self._card_hovered or state.is_refreshing) else 0.0
            if abs(self._refresh_reveal_anim.target - reveal_target) > 1e-6:
                self._refresh_reveal_anim.easing = motion_tk.ease_enter if reveal_target > 0.5 else motion_tk.ease_exit
                if viewable:
                    self._refresh_reveal_anim.animate_to(reveal_target)
                else:
                    self._refresh_reveal_anim.snap(reveal_target)
        finally:
            self._in_render = False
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
            w, h, fill=fill, outline=None,
            background=None, radius=round(12 * s), master=self,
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
        img = pill_photo(pill_w, pill_h, fill=tint, background=None, master=self)
        self._pill_images.append(img)
        self.create_image(x1, y1, image=img, anchor="nw")
        d = max(5, round(6 * s))
        dot_img = ImageTk.PhotoImage(dot_image(d, dot), master=self)
        self._pill_images.append(dot_img)
        self.create_image(x1 + 10 * s, header_y, image=dot_img, anchor="center")
        self.create_text(x1 + 17 * s, header_y, text=text, font=font, fill=fg, anchor="w")
        return x1 - 6 * s

    def _refresh_reveal_factor(self) -> float:
        if self.state.is_refreshing:
            return 1.0
        if self._refresh_reveal_anim.is_running:
            return self._refresh_reveal_t
        return 1.0 if self._card_hovered else 0.0

    def _draw_refresh_button(self, right_x: float, header_y: float) -> float:
        self._refresh_rect = None
        self._refresh_center = None
        reveal_t = self._refresh_reveal_factor()
        if reveal_t <= 0.01:
            return right_x
        c, s = self.colors, self.scale
        size = round(22 * s)
        x1 = right_x - size
        y1 = header_y - size / 2
        driver = self._refresh_hover_driver
        hover_t = (
            self._refresh_hover_t
            if driver._hover_anim.is_running
            else max(self._refresh_hover_t, 1.0 if self._refresh_hovered else 0.0)
        )
        press_t = (
            self._refresh_press_t
            if driver._press_anim.is_running
            else max(self._refresh_press_t, 1.0 if self._refresh_pressed else 0.0)
        )
        disc_t = max(hover_t, press_t, 0.55 if self.state.is_refreshing else 0.0) * reveal_t
        if disc_t > 0.02:
            target_bg = mix_color(c["hover"], c["pressed"], press_t) if press_t > 0.01 else c["hover"]
            bg = mix_color(c["card_top"], target_bg, disc_t)
            img = pill_photo(size, size, fill=bg, outline=None, background=None, master=self)
            self._pill_images.append(img)
            self.create_image(x1, y1, image=img, anchor="nw")
        cx, cy = (x1 + right_x) / 2, header_y
        icon_sz = max(12, round(13 * s))
        self._refresh_center = (cx, cy)
        self._refresh_icon_size = icon_sz
        if self.state.is_refreshing:
            icon_img = spinner_frame_image(icon_sz, c["accent"], c["trough"], self.phase)
        else:
            base_col = mix_color(c["muted"], c["text"], max(hover_t, press_t))
            icon_col = mix_color(c["card_top"], base_col, reveal_t)
            y_off = round(press_t * 1.0 * 2.0) / 2.0
            icon_img = refresh_icon_image(icon_sz, icon_col, y_offset=y_off)
        self._refresh_photo = ImageTk.PhotoImage(icon_img, master=self)
        self.create_image(cx, cy, image=self._refresh_photo, anchor="center", tags=("refresh-icon",))
        self._refresh_rect = (x1, y1, right_x, y1 + size)
        return x1 - 6 * s

    def update_spinner_frame(self) -> None:
        """Update only the spinner icon item without redrawing the entire card."""
        if self._refresh_center is None or not self.find_withtag("refresh-icon"):
            self.draw()
            return
        c = self.colors
        icon_img = spinner_frame_image(self._refresh_icon_size, c["accent"], c["trough"], self.phase)
        self._refresh_photo = ImageTk.PhotoImage(icon_img, master=self)
        self.itemconfigure("refresh-icon", image=self._refresh_photo)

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
        trough_img = pill_photo(pill_w, pill_h, fill=c["trough"], outline=None, background=None, master=self)
        self._pill_images.append(trough_img)
        self.create_image(x1, y1, image=trough_img, anchor="nw")
        pad = round(2 * s)
        half = (pill_w - 2 * pad) / 2
        thumb_t = self._mode_thumb_t if self._mode_anim.is_running else (1.0 if self.view_mode == "metered" else 0.0)
        seg_w = max(6, round(half))
        seg_h = max(6, pill_h - 2 * pad)
        if self._mode_pressed is not None and self._mode_pressed != self.view_mode:
            p_idx = 0 if self._mode_pressed == "plan" else 1
            press_img = pill_photo(
                seg_w, seg_h, fill=mix_color(c["trough"], c["pressed"], 0.65),
                outline=None, background=None, master=self,
            )
            self._pill_images.append(press_img)
            self.create_image(x1 + pad + p_idx * half, y1 + pad, image=press_img, anchor="nw")
        elif self._mode_hovered is not None and self._mode_hovered != self.view_mode:
            h_idx = 0 if self._mode_hovered == "plan" else 1
            hov_img = pill_photo(
                seg_w, seg_h, fill=mix_color(c["trough"], c["hover"], 0.60),
                outline=None, background=None, master=self,
            )
            self._pill_images.append(hov_img)
            self.create_image(x1 + pad + h_idx * half, y1 + pad, image=hov_img, anchor="nw")
        thumb_fill = (
            mix_color(c["card"], c["pressed"], 0.45)
            if self._mode_pressed == self.view_mode
            else c["card"]
        )
        thumb_img = pill_photo(seg_w, seg_h, fill=thumb_fill, outline=None, background=None, master=self)
        self._pill_images.append(thumb_img)
        self.create_image(x1 + pad + thumb_t * half, y1 + pad, image=thumb_img, anchor="nw")
        for idx, (mode, text) in enumerate((("plan", "套餐"), ("metered", "按量"))):
            sx1 = x1 + pad + idx * half
            sx2 = sx1 + half
            weight = (1.0 - thumb_t) if idx == 0 else thumb_t
            if self._mode_hovered == mode:
                weight = max(weight, 0.6)
            if self._mode_pressed == mode:
                weight = 1.0
            fg = mix_color(c["muted"], c["text"], weight)
            ty = header_y + (0.5 * s if self._mode_pressed == mode else 0.0)
            self.create_text((sx1 + sx2) / 2, ty, text=text, font=font, fill=fg, anchor="center")
            self._mode_rects[mode] = (sx1, y1, sx2, y1 + pill_h)
        return x1 - 6 * s

    def _fit_bar_value_font(self, values: tuple[str, ...], max_w: float, max_h: float) -> tkfont.Font:
        font = self._bar_value_font
        key = (tuple(values), round(max_w), round(max_h))
        if self._bar_font_key == key:
            return font
        self._bar_font_key = key
        for pt in range(18, 8, -1):
            font.configure(size=pt)
            if font.metrics("linespace") <= max_h and all(font.measure(v) <= max_w for v in values):
                return font
        return font

    def _slot_bottom_bound(self, height: float, *, show_updated: bool) -> float:
        s = self.scale
        if self.has_agent_strip:
            reserve = 45 * s if show_updated else 29 * s
        else:
            reserve = 24 * s if show_updated else 12 * s
        return max(33 * s + 36 * s, height - reserve)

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
        elif self._refresh_reveal_factor() <= 0.01:
            dot_x = right_edge - 3 * s
            tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
            colour = c.get(tone_map.get(vm.status_tone, "muted"), c["muted"])
            d = max(5, round(6 * s))
            dot_img = ImageTk.PhotoImage(dot_image(d, colour), master=self)
            self._pill_images.append(dot_img)
            self.create_image(dot_x, header_y, image=dot_img, anchor="center")
            right_edge = dot_x - 8 * s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(vm.title, right_edge - 8 * s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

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
        slot_bottom = self._slot_bottom_bound(height, show_updated=True)
        slot_h = slot_bottom - slot_top
        inner_w = max(1.0, col_w - 16 * s)
        lbl_font = self._compact_label_font if slot_h < 58 * s else self.label_font
        sub_font = self._compact_label_font if slot_h < 76 * s else caption_font
        lbl_h = lbl_font.metrics("linespace")
        bar_h = max(4, round(CARD_BAR_HEIGHT * s))
        sub_h = sub_font.metrics("linespace")
        has_bar = any(col.progress_ratio is not None for col in vm.columns)
        has_sub = any(bool(col.subtitle) for col in vm.columns)
        pad_t = max(3 * s, min(6 * s, slot_h * 0.08))
        show_sub = bool(has_sub and (slot_h - pad_t - lbl_h - (bar_h + 4 * s if has_bar else 0) - sub_h - 6 * s) >= 16 * s)
        bottom_reserve = (bar_h + (sub_h + 6 * s if show_sub else 6 * s)) if has_bar else ((sub_h + 5 * s) if show_sub else 5 * s)
        avail_val_h = max(12.0, slot_h - pad_t - lbl_h - bottom_reserve - 3 * s)
        val_font = self._fit_bar_value_font(tuple(col.value for col in vm.columns), inner_w, avail_val_h)
        val_h = val_font.metrics("linespace")
        for idx, col in enumerate(vm.columns):
            x = margin + idx * (col_w + gutter)
            self._draw_bento_slot(x, slot_top, x + col_w, slot_bottom, active=(idx == 0 and count > 1))
            inner_x = x + 8 * s
            val_color = c["text"] if col.tone == "neutral" else c.get(col.tone, c["text"])
            title_y = slot_top + pad_t + lbl_h / 2.0
            shown_title = self._fit_title(col.title, inner_w, lbl_font)
            self.create_text(inner_x, title_y, text=shown_title, font=lbl_font, fill=c["muted"], anchor="w")
            shown_val = self._fit_title(col.value, inner_w, val_font)
            col_sub = col.subtitle if show_sub else ""
            if col.progress_ratio is not None:
                bar_w = max(1, round(inner_w))
                sub_space = (sub_h + 3 * s) if col_sub else 4 * s
                bar_y = slot_bottom - bar_h - sub_space
                val_top = max(slot_top + pad_t + lbl_h + 1 * s, min(slot_top + slot_h * 0.48 - val_h / 2.0, bar_y - val_h - 2 * s))
                self.create_text(inner_x, val_top + val_h / 2.0, text=shown_val, font=val_font, fill=val_color, anchor="w")
                key = f"{idx}:{col.title}"
                raw_pct = max(0.0, min(100.0, col.progress_ratio * 100.0))
                pct = self._metered_anim_values.get(key, raw_pct)
                bar = progress_bar_image(
                    bar_w, bar_h, pct, c["trough"], c["metered_official"], c["accent"],
                )
                image = ImageTk.PhotoImage(bar, master=self)
                self._progress_images.append(image)
                self.create_image(inner_x, bar_y, image=image, anchor="nw")
                if col_sub:
                    shown_sub = self._fit_title(col_sub, inner_w, sub_font)
                    self.create_text(inner_x, slot_bottom - sub_h / 2.0 - 2 * s, text=shown_sub,
                                     font=sub_font, fill=c["muted"], anchor="w")
            else:
                sub_space = (sub_h + 3 * s) if col_sub else 4 * s
                val_top = max(slot_top + pad_t + lbl_h + 1 * s, min(slot_top + slot_h * 0.50 - val_h / 2.0, slot_bottom - sub_space - val_h - 2 * s))
                self.create_text(inner_x, val_top + val_h / 2.0, text=shown_val, font=val_font, fill=val_color, anchor="w")
                if col_sub:
                    shown_sub = self._fit_title(col_sub, inner_w, sub_font)
                    self.create_text(inner_x, slot_bottom - sub_h / 2.0 - 2 * s, text=shown_sub,
                                     font=sub_font, fill=c["muted"], anchor="w")

    def draw(self) -> None:
        self._cancel_scheduled_draw()
        c,s=self.colors,self.scale
        width,height=self.winfo_width(),self.winfo_height()
        if min(width,height)<=1:
            return
        self.configure(background=c["surface"])
        edge_color = c.get("border_subtle", c["border"])
        key = width, height, c["card_top"], c["card_bottom"], edge_color
        if key != self._surface_key:
            self._surface = rounded_photo(
                width, height, radius=round(16 * s), fill=c["card_top"],
                end_fill=c["card_bottom"], outline=edge_color, master=self,
            )
            self._surface_key = key
        self._slot_images = []
        self._pill_images = []
        self._progress_images = []
        self.delete("all")
        self.create_image(0,0,image=self._surface,anchor="nw")
        extra=max(0,height-BAR_CARD_MIN_HEIGHT*s)
        state=self.state
        display=self.display
        use_rings = self.quota_style == "ring"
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
        elif self._refresh_reveal_factor() <= 0.01 and not state.is_refreshing:
            dot_x = right_edge - 3 * s
            d = max(5, round(6 * s))
            dot_img = ImageTk.PhotoImage(dot_image(d, c["success"]), master=self)
            self._pill_images.append(dot_img)
            self.create_image(dot_x, header_y, image=dot_img, anchor="center")
            right_edge = dot_x - 8 * s
        right_edge = self._draw_mode_pill(right_edge, header_y)
        title = self._fit_title(card_title(state), right_edge - 8*s - inset, title_font)
        self.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")
        show_updated = card_shows_updated(state, display)
        agent_reserve = 24 * s if self.has_agent_strip else 0
        if self.has_agent_strip:
            self._draw_agent_strip(width, height, inset, show_updated=show_updated)
        if show_updated:
            footer_y = height - 12 * s
            self.create_text(inset, footer_y, text=display.updated, font=caption_font, fill=c["muted"], anchor="w")
        if not display.readings:
            empty = "连接账号后查看套餐余量" if state.status == "unconfigured" else "尚无套餐余量记录"
            self.create_text(inset, height/2 if use_rings else 55*s+extra/2, text=empty,
                             font=caption_font, fill=c["muted"], anchor="w")
            return
        if use_rings:
            self._draw_rings(width, height, show_updated=show_updated, agent_reserve=agent_reserve)
            return
        self._draw_bars(width, height, show_updated=show_updated)

    def _draw_bars(self, width: float, height: float, *, show_updated: bool) -> None:
        c, s = self.colors, self.scale
        state, display = self.state, self.display
        margin, gutter = 14 * s, 8 * s
        count = len(display.readings)
        column_width = (width - 2 * margin - (count - 1) * gutter) / count
        slot_top = 33 * s
        slot_bottom = self._slot_bottom_bound(height, show_updated=show_updated)
        slot_h = slot_bottom - slot_top
        inner_w = max(1.0, column_width - 16 * s)
        bar_width, bar_height = max(1, round(inner_w)), max(4, round(CARD_BAR_HEIGHT * s))
        pad_t = max(3 * s, min(6 * s, slot_h * 0.08))
        pad_b = max(4 * s, min(7 * s, slot_h * 0.10))
        bar_y = slot_bottom - bar_height - pad_b
        avail_above_bar = max(12.0, bar_y - (slot_top + pad_t) - max(2 * s, 3 * s))

        tight = slot_h < 58 * s
        lbl_font = self._compact_label_font if tight else self.label_font
        risk_font = self._compact_label_font if slot_h < 76 * s else self.label_font
        lbl_h = lbl_font.metrics("linespace")
        risk_h = risk_font.metrics("linespace")
        has_any_risk = any(bool(r.risk) for r in display.readings)

        # Stack risk below value only when there is enough height for readable value + risk + gaps.
        min_stacked_val_h = 18 * s
        stack_risk = bool(has_any_risk and (avail_above_bar - lbl_h - risk_h - 4 * s) >= min_stacked_val_h)
        val_budget_h = max(12.0, avail_above_bar - lbl_h - (risk_h + 3 * s if stack_risk else 2 * s))
        val_font = self._fit_bar_value_font(tuple(r.value for r in display.readings), inner_w, val_budget_h)
        val_h = val_font.metrics("linespace")

        lowest_kind = (
            min(display.readings, key=lambda r: display_remaining(r.window)).kind
            if count > 1 else None
        )
        for index, row in enumerate(display.readings):
            x = margin + index * (column_width + gutter)
            self._draw_bento_slot(x, slot_top, x + column_width, slot_bottom, active=(row.kind == lowest_kind))
            inner_x = x + 8 * s
            label = window_label(row)
            value_color = c["text"] if row.tone == "neutral" else c[row.tone]
            remaining = self._animated_values.get(row.kind, display_remaining(row.window))
            headroom = headroom_for_reading(row, state.alert_threshold_percent)
            start, end = headroom_palette(c, headroom)

            label_cy = slot_top + pad_t + lbl_h / 2.0
            if row.risk and not stack_risk:
                risk_txt = self._fit_title(row.risk, inner_w * 0.55, risk_font)
                risk_w = risk_font.measure(risk_txt)
                label_txt = self._fit_title(label, max(8.0, inner_w - risk_w - 4 * s), lbl_font)
                self.create_text(inner_x, label_cy, text=label_txt, font=lbl_font, fill=c["muted"], anchor="w")
                if risk_txt:
                    self.create_text(inner_x + inner_w, label_cy, text=risk_txt, font=risk_font, fill=value_color, anchor="e")
            else:
                label_txt = self._fit_title(label, inner_w, lbl_font)
                self.create_text(inner_x, label_cy, text=label_txt, font=lbl_font, fill=c["muted"], anchor="w")

            content_top = slot_top + pad_t + lbl_h + 1 * s
            if row.risk and stack_risk:
                risk_cy = bar_y - 2 * s - risk_h / 2.0
                val_max_cy = risk_cy - risk_h / 2.0 - 1 * s - val_h / 2.0
                val_cy = max(content_top + val_h / 2.0, min(val_max_cy, (content_top + (risk_cy - risk_h / 2.0)) / 2.0))
                risk_txt = self._fit_title(row.risk, inner_w, risk_font)
                self.create_text(inner_x, risk_cy, text=risk_txt, font=risk_font, fill=value_color, anchor="w")
            else:
                val_zone_bottom = bar_y - 2 * s
                desired_cy = slot_top + max(lbl_h + val_h / 2.0 + pad_t, slot_h * 0.48)
                val_cy = max(content_top + val_h / 2.0, min(val_zone_bottom - val_h / 2.0, desired_cy))

            shown_val = self._fit_title(row.value, inner_w, val_font)
            self.create_text(inner_x, val_cy, text=shown_val, font=val_font, fill=value_color, anchor="w")

            thresh_color = headroom_threshold_color(c, remaining, state.alert_threshold_percent)
            bar = progress_bar_image(
                bar_width, bar_height, remaining, c["trough"], start, end,
                threshold=float(state.alert_threshold_percent), show_ticks=True, show_tip=True,
                depleted_trough=c.get("depleted_trough"), tick_color=c.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            image = ImageTk.PhotoImage(bar, master=self)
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
        icon_sz = max(9, round(10 * s))
        dot_sz = max(5, round(6 * s))
        for chip in chips:
            has_branch = chip.is_subagent or chip.subagent_count > 0
            if chip.is_subagent:
                text = f"{chip.short_label} · {chip.subagent_type} {chip.phase_label}"
            elif chip.subagent_count > 0:
                text = f"{chip.short_label} {chip.phase_label} · {chip.subagent_count}"
            else:
                text = f"{chip.short_label} {chip.phase_label}"
            tw = font.measure(text)
            branch_w = (icon_sz + 4 * s) if has_branch else 0
            pill_w = tw + 22 * s + branch_w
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
                max(20, round(pill_w)), pill_h, fill=bg_c, outline=None, background=None, master=self,
            )
            self._pill_images.append(pill_img)
            self.create_image(x, cy - pill_h / 2, image=pill_img, anchor="nw")
            dot_img = ImageTk.PhotoImage(dot_image(dot_sz, dot_c), master=self)
            self._pill_images.append(dot_img)
            self.create_image(x + 9 * s, cy, image=dot_img, anchor="center")
            tx = x + 16 * s
            if has_branch:
                b_col = c["warning"] if (chip.is_subagent and chip.phase == "waiting_approval") else c["subagent"]
                b_img = ImageTk.PhotoImage(subagent_branch_image(icon_sz, b_col), master=self)
                self._pill_images.append(b_img)
                self.create_image(tx + icon_sz / 2, cy, image=b_img, anchor="center")
                tx += icon_sz + 4 * s
            self.create_text(tx, cy, text=text, font=font, fill=c["text"], anchor="w")
            x += pill_w + 6 * s
        if overflow > 0 and x + 28 * s <= width - inset:
            self.create_text(x + 2 * s, cy, text=f"+{overflow}", font=font, fill=c["muted"], anchor="w")

    def _draw_rings(
        self,
        width: float,
        height: float,
        *,
        show_updated: bool = True,
        agent_reserve: float = 0.0,
    ) -> None:
        s, colors = self.scale, self.colors
        readings = self.display.readings
        count = len(readings)
        margin = 14 * s
        gutter = 8 * s
        slot_top = 34 * s
        bottom_pad = (22 * s if show_updated else 10 * s) + agent_reserve
        slot_bottom = max(slot_top + 96 * s, height - bottom_pad)
        slot_h = slot_bottom - slot_top
        if count == 1:
            col_w = min(220 * s, max(80 * s, width - 2 * margin))
            start_x = (width - col_w) / 2.0
        else:
            col_w = max(72 * s, (width - 2 * margin - (count - 1) * gutter) / count)
            start_x = margin

        label_h = self.ring_period_font.metrics("linespace")
        risk_line_h = self.ring_caption_font.metrics("linespace")
        has_any_risk = any(r.risk for r in readings)
        risk_h = (risk_line_h + 4 * s) if has_any_risk else 0.0
        gap_top_label = 5 * s
        max_d_h = slot_h - 14 * s - label_h - gap_top_label - risk_h
        max_d_w = col_w - 16 * s
        diameter = max(round(52 * s), min(round(74 * s), round(min(max_d_h, max_d_w))))
        stroke = max(4, round(diameter * 0.088))

        threshold = float(self.state.alert_threshold_percent)
        lowest_kind = (
            min(readings, key=lambda r: display_remaining(r.window)).kind
            if count > 1 else None
        )
        number_font = self.ring_value_font
        unit_font = self.ring_percent_font
        if self._ring_font_key != (diameter, stroke):
            self._ring_font_key = (diameter, stroke)
            num_size = max(10, round(diameter * 0.21))
            unit_size = max(8, round(diameter * 0.14))
            number_font.configure(size=-num_size)
            unit_font.configure(size=-unit_size)
            value_budget = max(16.0, diameter - 2 * (stroke + 5 * s))
            while number_font.measure("100.0") + unit_font.measure("%") > value_budget and number_font.cget("size") < -7:
                number_font.configure(size=number_font.cget("size") + 1)
                if unit_font.cget("size") < -6:
                    unit_font.configure(size=unit_font.cget("size") + 1)

        for idx, row in enumerate(readings):
            sx1 = start_x + idx * (col_w + gutter)
            sx2 = sx1 + col_w
            cx = (sx1 + sx2) / 2.0
            self._draw_bento_slot(sx1, slot_top, sx2, slot_bottom, active=(row.kind == lowest_kind))

            row_risk_h = (risk_line_h + 4 * s) if row.risk else 0.0
            block_h = label_h + gap_top_label + diameter + row_risk_h
            block_top = slot_top + max(6 * s, (slot_h - block_h) / 2.0)

            period_y = block_top + label_h / 2.0
            period_txt = self._fit_title(window_label(row), col_w - 12 * s, self.ring_period_font)
            self.create_text(
                cx, period_y, text=period_txt,
                font=self.ring_period_font, fill=colors["muted"], anchor="center",
            )

            ring_top = block_top + label_h + gap_top_label
            value_color = colors["text" if row.tone == "neutral" else row.tone]
            unit_color = mix_color(value_color, colors["muted"], 0.35)
            remaining = self._animated_values.get(row.kind, display_remaining(row.window))
            headroom = headroom_for_reading(row, threshold)
            start, end = headroom_palette(colors, headroom)
            thresh_color = headroom_threshold_color(colors, remaining, threshold)
            arc = quota_ring_image(
                diameter, stroke, remaining,
                colors["trough"], start, end_color=end, threshold=threshold,
                show_ticks=False, show_tip=True,
                depleted_track=colors.get("depleted_trough"),
                tick_color=colors.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            image = ImageTk.PhotoImage(arc, master=self)
            self._progress_images.append(image)
            self.create_image(cx, ring_top, image=image, anchor="n", tags=("quota-ring", row.kind))

            ring_cy = ring_top + diameter / 2.0
            baseline = ring_cy + number_font.metrics("ascent") - number_font.metrics("linespace") / 2.0
            number, unit = (row.value[:-1], "%") if row.value.endswith("%") else (row.value, "")
            number_width = number_font.measure(number)
            left = cx - (number_width + unit_font.measure(unit)) / 2.0
            self.create_text(
                left, baseline - number_font.metrics("ascent"), text=number,
                font=number_font, fill=value_color, anchor="nw", tags=("quota-ring-value", row.kind),
            )
            if unit:
                self.create_text(
                    left + number_width, baseline - unit_font.metrics("ascent"), text=unit,
                    font=unit_font, fill=unit_color, anchor="nw", tags=("quota-ring-unit", row.kind),
                )
            if row.risk:
                risk_y = ring_top + diameter + 4 * s + risk_line_h / 2.0
                self.create_text(
                    cx, risk_y, text=row.risk,
                    font=self.ring_caption_font, fill=value_color, anchor="center",
                )
