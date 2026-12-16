"""Desktop card Canvas widget (bar and ring styles + metered summary mode)."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from collections.abc import Callable, Mapping

from PIL import ImageTk

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import visible_hud_sessions
from ..core.appearance import (
    RING_CARD_FONTS,
    RING_CARD_HEADER_CENTER,
    RING_CARD_MARGIN,
    RING_CARD_PERCENT_SIZE,
    RING_CARD_VALUE_WIDTH,
    installed_numeric_font,
)
from ..core.brand_icons import provider_brand_icon
from ..core.models import MonitorViewState
from ..core.plan_presentation import resolved_plan_status
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    QuotaDisplay,
    card_shows_updated,
    card_title,
    display_remaining,
    quota_display,
)
from ..metered.models import MeteredViewState
from ..metered.presentation import metered_card_view_model
from . import motion as motion_tk
from .brand_icons import draw_card_header_brand_icon
from .quota_card_plans import (
    card_is_refreshing,
    draw_agent_strip,
    draw_mode_pill,
    draw_plan_switcher_chip,
    draw_stacked_plans,
    draw_status_badge,
)
from .quota_card_render import draw_card_bars, draw_card_metered, draw_card_rings
from .tk_icons import dot_image, refresh_icon_image, spinner_frame_image
from .tk_surfaces import cached_font_families, fit_text, mix_color, pill_photo, rounded_photo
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
        self._label_bold_font = tkfont.Font(root=master, family=font_family, size=9, weight="bold")
        self._compact_label_font = tkfont.Font(root=master, family=font_family, size=8)
        numeric_font = installed_numeric_font(cached_font_families(master))
        self._stacked_num_font = tkfont.Font(root=master, family=numeric_font, size=9, weight="bold")
        self.value_font = tkfont.Font(root=master, family=numeric_font, size=18, weight="bold")
        self._bar_value_font = tkfont.Font(root=master, family=numeric_font, size=18, weight="bold")
        sizes = RING_CARD_FONTS
        self.ring_title_font = tkfont.Font(
            root=master, family=font_family, size=-round(sizes.title * self.scale), weight="bold",
        )
        self.ring_period_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.period * self.scale))
        self.ring_caption_font = tkfont.Font(root=master, family=font_family, size=-round(sizes.caption * self.scale))
        self._ring_caption_bold_font = tkfont.Font(
            root=master, family=font_family, size=-round(sizes.caption * self.scale), weight="bold",
        )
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
        self.multi_state: MultiPlanViewState | None = None
        self.card_plan_mode: str = "single"
        self.card_metered_mode: str = "stacked"
        self.view_mode = "plan"
        self._mode_rects: dict[str, tuple[float, float, float, float]] = {}
        self._refresh_rect: tuple[float, float, float, float] | None = None
        self._plan_prev_rect: tuple[float, float, float, float] | None = None
        self._plan_next_rect: tuple[float, float, float, float] | None = None
        self._plan_row_rects: list[tuple[tuple[float, float, float, float], str]] = []
        self._metered_row_rects: list[tuple[tuple[float, float, float, float], str]] = []
        self._plan_nav_hovered: int = 0
        self._plan_row_hovered: str | None = None
        self._metered_row_hovered: str | None = None
        self._card_hovered = False
        self._refresh_hovered = False
        self._refresh_pressed = False
        self._mode_hovered: str | None = None
        self._mode_pressed: str | None = None
        self._mode_thumb_t = 0.0
        self._refresh_hover_t = 0.0
        self._refresh_press_t = 0.0
        self._refresh_reveal_t = 0.0
        self.agent_snapshot, self.show_agents, self.phase = AgentActivitySnapshot(), True, 0
        self._surface_key = self._surface = None
        self._photo_cache: OrderedDict[tuple[object, ...], ImageTk.PhotoImage] = OrderedDict()
        self._progress_images, self._slot_images, self._pill_images = [], [], []
        self._refresh_photo, self._refresh_center, self._refresh_icon_size = None, None, 12
        self._ring_font_key = self._bar_font_key = None
        self._animated_values, self._animators = {}, {}
        self._metered_anim_values, self._metered_animators = {}, {}
        self._draw_scheduled, self._draw_after_id, self._configure_after, self._in_render = False, None, None, False
        self._mode_anim = motion_tk.ValueAnimator(
            self, self._on_mode_thumb_frame, duration_ms=motion_tk.DUR_FAST, easing=motion_tk.ease_enter, initial=0.0,
        )
        self._refresh_hover_driver = motion_tk.HoverPressDriver(self, self._on_refresh_motion_frame)
        self._refresh_reveal_anim = motion_tk.ValueAnimator(
            self, self._on_refresh_reveal_frame, duration_ms=110, easing=motion_tk.ease_enter, initial=0.0,
        )
        self.bind("<Configure>", self._schedule_configure_draw)
        self.bind("<Destroy>", self._on_destroy, add=True)

    def rescale(self, new_scale: float) -> None:
        """Update pixel-sized ring fonts and reset cached surface/font keys for a new DPI scale."""
        self.scale = new_scale
        self._surface_key = self._ring_font_key = self._bar_font_key = None
        for font, pt in (
            (self.ring_title_font, RING_CARD_FONTS.title),
            (self.ring_period_font, RING_CARD_FONTS.period),
            (self.ring_caption_font, RING_CARD_FONTS.caption),
            (self._ring_caption_bold_font, RING_CARD_FONTS.caption),
        ):
            font.configure(size=-round(pt * new_scale))

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._cancel_scheduled_draw()
            if self._configure_after is not None:
                try:
                    self.after_cancel(self._configure_after)
                except tk.TclError:
                    pass
                self._configure_after = None
            self._photo_cache.clear()
            self._surface = None
            self._surface_key = None

    def _schedule_configure_draw(self, _event: tk.Event) -> None:
        if self._configure_after is not None:
            try:
                self.after_cancel(self._configure_after)
            except tk.TclError:
                pass
        self._configure_after = self.after(16, self._flush_configure_draw)

    def _flush_configure_draw(self) -> None:
        self._configure_after = None
        if self.winfo_exists():
            self.draw()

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
        target = 1.0 if (want or card_is_refreshing(self)) else 0.0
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
            reveal_target = 1.0 if (self._card_hovered or card_is_refreshing(self)) else 0.0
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
        self, state: MonitorViewState, display: QuotaDisplay, *,
        agent_snapshot: AgentActivitySnapshot | None = None, show_agents: bool | None = None,
        multi_state: MultiPlanViewState | None = None, card_plan_mode: str | None = None,
    ) -> None:
        self.state=state
        self.display=display
        if agent_snapshot is not None:
            self.agent_snapshot = agent_snapshot
        if show_agents is not None:
            self.show_agents = show_agents
        if multi_state is not None:
            self.multi_state = multi_state
        if card_plan_mode is not None:
            self.card_plan_mode = card_plan_mode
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
            reveal_target = 1.0 if (self._card_hovered or card_is_refreshing(self)) else 0.0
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
        if max_width <= 0:
            return ""
        if font.measure("…") > max_width:
            return ""
        return fit_text(text, font, max_width)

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

    def plan_nav_hit(self, x: float, y: float) -> int:
        if self._plan_prev_rect is not None:
            x1, y1, x2, y2 = self._plan_prev_rect
            if x1 <= x <= x2 and y1 <= y <= y2:
                return -1
        if self._plan_next_rect is not None:
            x1, y1, x2, y2 = self._plan_next_rect
            if x1 <= x <= x2 and y1 <= y <= y2:
                return 1
        return 0

    def plan_row_hit(self, x: float, y: float) -> str | None:
        for (x1, y1, x2, y2), target_id in self._plan_row_rects:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return target_id
        return None

    def metered_row_hit(self, x: float, y: float) -> str | None:
        for (x1, y1, x2, y2), account_id in self._metered_row_rects:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return account_id
        return None

    def set_plan_nav_hovered(self, direction: int) -> None:
        if direction != self._plan_nav_hovered:
            self._plan_nav_hovered = direction
            self.draw()

    def set_plan_row_hovered(self, target_id: str | None) -> None:
        if target_id != self._plan_row_hovered:
            self._plan_row_hovered = target_id
            self.draw()

    def set_metered_row_hovered(self, account_id: str | None) -> None:
        if account_id != self._metered_row_hovered:
            self._metered_row_hovered = account_id
            self.draw()

    _PHOTO_CACHE_MAX = 192

    def _theme_cache_id(self) -> tuple[str | None, ...]:
        c = self.colors
        return (c.get("surface"), c.get("card_top"), c.get("card_bottom"), c.get("accent"))

    def cached_photo(
        self, kind: str, width: int, height: int, visual_key: object, builder: Callable[[], ImageTk.PhotoImage],
    ) -> ImageTk.PhotoImage:
        """Return a bounded-LRU cached PhotoImage keyed by theme, size, scale, and visual key."""
        key = (self._theme_cache_id(), width, height, round(self.scale, 3), kind, visual_key)
        cache = getattr(self, "_photo_cache", None)
        if cache is None:
            cache = self._photo_cache = OrderedDict()
        cached = cache.get(key)
        if cached is not None:
            cache.move_to_end(key)
            return cached
        img = builder()
        cache[key] = img
        while len(cache) > self._PHOTO_CACHE_MAX:
            cache.popitem(last=False)
        return img

    def _draw_bento_slot(self, x1: float, y1: float, x2: float, y2: float, *, active: bool = False) -> None:
        c, s = self.colors, self.scale
        w = max(4, round(x2 - x1))
        h = max(4, round(y2 - y1))
        rad = round(12 * s)
        fill = c.get("hud_slot_active" if active else "hud_slot", c["card"])
        outline = c.get("border", c["border_subtle"])
        img = self.cached_photo(
            "slot", w, h, (fill, outline, rad),
            lambda: pill_photo(w, h, fill=fill, outline=outline, background=None, radius=rad, master=self),
        )
        self._slot_images.append(img)
        self.create_image(x1, y1, image=img, anchor="nw")

    def _draw_status_badge(self, right_x: float, header_y: float, text: str, tone_role: str, font: tkfont.Font) -> float:
        return draw_status_badge(self, right_x, header_y, text, tone_role, font)

    def _refresh_reveal_factor(self) -> float:
        if card_is_refreshing(self):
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
        def _q(t: float) -> float:
            return round(max(0.0, min(1.0, t)) * 5.0) / 5.0

        q_reveal = _q(reveal_t)
        q_hover = _q(hover_t)
        q_press = _q(press_t)
        disc_t = _q(max(q_hover, q_press, 0.55 if card_is_refreshing(self) else 0.0) * q_reveal)
        if disc_t > 0.02:
            target_bg = mix_color(c["hover"], c["pressed"], q_press) if q_press > 0.01 else c["hover"]
            bg = mix_color(c["card_top"], target_bg, disc_t)
            img = self.cached_photo(
                "refresh-disc", size, size, bg,
                lambda: pill_photo(size, size, fill=bg, outline=None, background=None, master=self),
            )
            self._pill_images.append(img)
            self.create_image(x1, y1, image=img, anchor="nw")
        cx, cy = (x1 + right_x) / 2, header_y
        icon_sz = max(12, round(13 * s))
        self._refresh_center = (cx, cy)
        self._refresh_icon_size = icon_sz
        if card_is_refreshing(self):
            self._refresh_photo = self.cached_photo(
                "spinner", icon_sz, icon_sz, (c["accent"], c["trough"], self.phase),
                lambda: ImageTk.PhotoImage(spinner_frame_image(icon_sz, c["accent"], c["trough"], self.phase), master=self),
            )
        else:
            base_col = mix_color(c["muted"], c["text"], max(q_hover, q_press))
            icon_col = mix_color(c["card_top"], base_col, q_reveal)
            y_off = round(q_press * 1.0 * 2.0) / 2.0
            self._refresh_photo = self.cached_photo(
                "refresh-icon", icon_sz, icon_sz, (icon_col, y_off),
                lambda: ImageTk.PhotoImage(refresh_icon_image(icon_sz, icon_col, y_offset=y_off), master=self),
            )
        self.create_image(cx, cy, image=self._refresh_photo, anchor="center", tags=("refresh-icon",))
        self._refresh_rect = (x1, y1, right_x, y1 + size)
        return x1 - 6 * s

    def update_spinner_frame(self) -> None:
        """Update only the spinner icon item without redrawing the entire card."""
        if self._refresh_center is None or not self.find_withtag("refresh-icon"):
            self.draw()
            return
        c, sz = self.colors, self._refresh_icon_size
        self._refresh_photo = self.cached_photo(
            "spinner", sz, sz, (c["accent"], c["trough"], self.phase),
            lambda: ImageTk.PhotoImage(spinner_frame_image(sz, c["accent"], c["trough"], self.phase), master=self),
        )
        self.itemconfigure("refresh-icon", image=self._refresh_photo)

    def _draw_mode_pill(self, right_x: float, header_y: float) -> float:
        return draw_mode_pill(self, right_x, header_y)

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
        draw_card_metered(self, width, height, inset, header_y)

    def draw(self) -> None:
        self._cancel_scheduled_draw()
        c,s=self.colors,self.scale
        width = self.winfo_width() if self.winfo_width() > 1 else self.winfo_reqwidth()
        height = self.winfo_height() if self.winfo_height() > 1 else self.winfo_reqheight()
        if min(width, height) <= 1:
            return
        self.configure(background=c["surface"])
        edge_color = c.get("border_subtle", c["border"])
        rad = round(16 * s)
        key = width, height, c["card_top"], c["card_bottom"], edge_color, round(s, 3)
        if key != self._surface_key:
            self._surface = self.cached_photo(
                "card-bg", width, height, (c["card_top"], c["card_bottom"], edge_color, rad),
                lambda: rounded_photo(
                    width, height, radius=rad, fill=c["card_top"],
                    end_fill=c["card_bottom"], outline=edge_color, master=self,
                ),
            )
            self._surface_key = key
        self._slot_images = []
        self._pill_images = []
        self._progress_images = []
        self._plan_prev_rect = None
        self._plan_next_rect = None
        self._plan_row_rects = []
        self._metered_row_rects = []
        self.delete("all")
        self.create_image(0,0,image=self._surface,anchor="nw")
        extra=max(0,height-BAR_CARD_MIN_HEIGHT*s)
        state=self.state
        display=self.display
        use_rings = self.quota_style == "ring"
        inset = (RING_CARD_MARGIN if use_rings else 16) * s
        header_y = RING_CARD_HEADER_CENTER * s
        if self.view_mode == "metered":
            self._draw_metered(width, height, inset, header_y)
            return
        show_updated = card_shows_updated(state, display)
        if self.multi_state is not None and self.multi_state.has_multiple and self.card_plan_mode == "stacked":
            draw_stacked_plans(
                self, width, height, inset, header_y, self.multi_state,
                show_agent_strip=self.has_agent_strip, show_updated=show_updated,
            )
            return
        title_font = self.ring_title_font if use_rings else self.title_font
        caption_font = self.ring_caption_font if use_rings else self.label_font
        status_text, pill_role = resolved_plan_status(state, display)
        tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent"}
        right_edge = width - inset
        right_edge = self._draw_refresh_button(right_edge, header_y)
        min_title_span = 64 * s + 8 * s
        if status_text != "数据正常":
            est_badge_w = max(36 * s, caption_font.measure(status_text) + 28 * s)
            if right_edge - est_badge_w - inset >= min_title_span:
                right_edge = self._draw_status_badge(right_edge, header_y, status_text, pill_role, caption_font)
            else:
                dot_x = right_edge - 3 * s
                d = max(5, round(6 * s))
                dot_col = c.get(tone_map.get(pill_role, "muted"), c["muted"])
                dot_img = self.cached_photo(
                    "dot", d, d, dot_col,
                    lambda: ImageTk.PhotoImage(dot_image(d, dot_col), master=self),
                )
                self._pill_images.append(dot_img)
                self.create_image(dot_x, header_y, image=dot_img, anchor="center")
                right_edge = dot_x - 8 * s
        elif self._refresh_reveal_factor() <= 0.01 and not state.is_refreshing:
            dot_x = right_edge - 3 * s
            d = max(5, round(6 * s))
            dot_col = c.get(tone_map.get(pill_role, "success"), c["success"])
            dot_img = self.cached_photo(
                "dot", d, d, dot_col,
                lambda: ImageTk.PhotoImage(dot_image(d, dot_col), master=self),
            )
            self._pill_images.append(dot_img)
            self.create_image(dot_x, header_y, image=dot_img, anchor="center")
            right_edge = dot_x - 8 * s
        if right_edge - inset > min_title_span:
            right_edge = self._draw_mode_pill(right_edge, header_y)
        if self.multi_state is not None and self.multi_state.has_multiple and right_edge - inset > min_title_span:
            right_edge = draw_plan_switcher_chip(self, right_edge, header_y, self.multi_state, caption_font)
        title_x = inset + draw_card_header_brand_icon(self, inset, header_y, provider_brand_icon(state.provider), avail_w=right_edge - 8 * s - inset)
        title = self._fit_title(card_title(state), right_edge - 8*s - title_x, title_font)
        self.create_text(title_x, header_y, text=title, font=title_font, fill=c["text"], anchor="w")
        agent_reserve = 24 * s if self.has_agent_strip else 0
        if self.has_agent_strip:
            self._draw_agent_strip(width, height, inset, show_updated=show_updated)
        if show_updated:
            footer_y = min(height - 12 * s, height - caption_font.metrics("linespace") / 2.0 - 2.0)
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
        draw_card_bars(self, width, height, show_updated=show_updated)

    def _draw_agent_strip(self, width: float, height: float, inset: float, *, show_updated: bool) -> None:
        draw_agent_strip(self, width, height, inset, show_updated=show_updated)

    def _draw_rings(self, width: float, height: float, *, show_updated: bool = True, agent_reserve: float = 0.0) -> None:
        draw_card_rings(self, width, height, show_updated=show_updated, agent_reserve=agent_reserve)
