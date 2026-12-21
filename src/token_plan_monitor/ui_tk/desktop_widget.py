from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import replace
from tkinter import ttk

from ..agent.activity import AgentActivitySnapshot
from ..core.appearance import (
    RING_ACTION_HEIGHT,
    RING_CARD_FOOTER_INSET,
    RING_CARD_MARGIN,
    RING_CARD_MIN_HEIGHT,
)
from ..core.models import APP_DISPLAY_TITLE, CARD_MIN_WIDTH, CacheError, MonitorViewState, WidgetPreferences
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    QuotaDisplay,
    quota_display,
)
from ..core.storage import Storage
from ..metered.models import MeteredViewState
from . import motion as motion_tk
from .card_hover import CardHoverPreview, build_menu_summary_header
from .desktop_widget_input import (
    apply_widget_agent_activity,
    apply_widget_metered_state,
    handle_widget_drag,
    handle_widget_press,
    handle_widget_release,
    handle_widget_resize_cursor,
    sync_button_hover,
)
from .popup_menu import FloatingMenu
from .popup_plans import build_desktop_widget_menu_items
from .quota_card import QuotaCard
from .quota_card_plans import (
    card_is_refreshing,
    is_stacked_multi_mode,
    sync_widget_min_height,
    widget_min_size,
)
from .win32_display import RECT, dpi_scale, load_win32_dll, work_area_for_point
from .win32_effects import (
    apply_window_effects,
    hide_from_taskbar,
    install_window_effects,
    set_rounded_region,
    sync_rounded_region_deferred,
)
from .window_chrome import resize_hit
from .window_geometry import WindowGeometry

logger = logging.getLogger(__name__)
BAR_CARD_MIN_HEIGHT = 124
_HT_TO_EDGE: dict[int, str] = {
    10: "w",
    11: "e",
    12: "n",
    13: "nw",
    14: "ne",
    15: "s",
    16: "sw",
    17: "se",
}

def _user32_dll():
    """Return cached user32 WinDLL with SystemParametersInfoW signature configured."""
    dll = load_win32_dll("user32")
    if dll is not None:
        try:
            dll.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
            dll.SystemParametersInfoW.restype = wintypes.BOOL
        except AttributeError:
            pass
    return dll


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
        on_select_plan: Callable[[str], None] | None = None,
        on_cycle_plan: Callable[[int], None] | None = None,
        on_toggle_card_plan_mode: Callable[[], None] | None = None,
        on_toggle_card_metered_mode: Callable[[], None] | None = None,
        on_metered_refresh: Callable[[], None] | None = None,
        on_metered_settings: Callable[[], None] | None = None,
        colors: Mapping[str, str],
        font_family: str,
        shadow_opacity: float = 0.14,
        quota_style: str = "default",
        card_plan_mode: str = "single",
        card_metered_mode: str = "stacked",
    ):
        self.root = root
        self.storage = storage
        self.on_open = on_open
        self.on_refresh = on_refresh
        self.on_settings = on_settings
        self.on_exit = on_exit
        self.on_preferences_changed = on_preferences_changed
        self.on_mode_change = on_mode_change
        self.on_select_plan = on_select_plan
        self.on_cycle_plan = on_cycle_plan
        self.on_toggle_card_plan_mode = on_toggle_card_plan_mode
        self.on_toggle_card_metered_mode = on_toggle_card_metered_mode
        self.on_metered_refresh = on_metered_refresh
        self.on_metered_settings = on_metered_settings
        self.colors = colors
        self.font_family = font_family
        self._padding = 0
        self._scale = dpi_scale(root)
        self.MIN_WIDTH = round(CARD_MIN_WIDTH * self._scale)
        self._spinner_after = None
        self._region_after: str | None = None
        self._state = MonitorViewState(status="unconfigured")
        self._display = quota_display(self._state)
        self._multi_state: MultiPlanViewState | None = None
        self._card_plan_mode = card_plan_mode
        self._card_metered_mode = card_metered_mode
        self._metered_state = MeteredViewState()
        self._view_mode = "plan"
        self._mode_press: str | None = None
        self._refresh_press = False
        self._plan_nav_press = 0
        self._plan_row_press: str | None = None
        self._glide_anim: motion_tk.ValueAnimator | None = None
        self._glide_from: tuple[int, int] | None = None
        self._glide_to_pos: tuple[int, int] | None = None
        self._agent_snapshot = AgentActivitySnapshot()
        self._show_agents = True
        self._dirty_render = False
        self._preferences = storage.load_widget_preferences()
        self._hover_preview = CardHoverPreview(root, colors, font_family)
        self._hover: tk.Toplevel | None = None
        self._hover_after: str | None = None
        self._hover_leave_after: str | None = None
        self._press: tuple[int, int, int, int] | None = None
        self._dragged = False
        self._closed = False
        self._menu_open = False
        self._context_menu: FloatingMenu | None = None
        self._size = (self.MIN_WIDTH, 1)

        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title(APP_DISPLAY_TITLE)
        self.window._shadow_opacity = shadow_opacity
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.resizable(False, False)
        self.window.configure(background=colors["surface"])
        self.window.attributes("-topmost", self._preferences.topmost)
        install_window_effects(self.window, self.colors["surface"], round(16 * dpi_scale(self.window)), glass=False)
        self.geometry = WindowGeometry(self.window, storage, "widget", (
            CARD_MIN_WIDTH, RING_CARD_MIN_HEIGHT if quota_style == "ring" else BAR_CARD_MIN_HEIGHT))
        self._glide_anim = motion_tk.ValueAnimator(
            self.window, self._on_glide_frame, duration_ms=160, easing=motion_tk.ease_snap, initial=1.0,
        )
        self._resize_press=None
        self._create_card(quota_style)
        self.window.bind("<Configure>",self._on_size,add=True)
        self.window.bind("<Escape>", lambda _e: self.set_visible(False), add=True)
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

    @property
    def preferences(self) -> WidgetPreferences:
        return self._preferences

    def mark_onboarding_dismissed(self) -> None:
        if not self._preferences.onboarding_dismissed:
            self._preferences = replace(self._preferences, onboarding_dismissed=True)

    def _create_card(self, quota_style: str) -> None:
        self.card = QuotaCard(self.window, self.colors, self.font_family, quota_style)
        self.card.card_plan_mode = self._card_plan_mode
        self.card.card_metered_mode = self._card_metered_mode
        self.card.pack(fill="both", expand=True, padx=self._padding, pady=self._padding)
        self.action_button = ttk.Button(self.card, text="连接账号", style="RingCard.Primary.TButton", command=self._quota_action)

    def min_size(self) -> tuple[int, int]:
        return widget_min_size(self, bar_min_height=BAR_CARD_MIN_HEIGHT)

    def _sync_min_height(self) -> None:
        sync_widget_min_height(self)

    def set_multi_plan_state(self, multi_state: MultiPlanViewState | None, card_plan_mode: str | None = None, *, redraw: bool = False) -> None:
        if self._closed:
            return
        self._multi_state = multi_state
        if card_plan_mode is not None:
            self._card_plan_mode = card_plan_mode
        if hasattr(self.card, "multi_state"):
            self.card.multi_state = multi_state
        if hasattr(self.card, "card_plan_mode"):
            self.card.card_plan_mode = self._card_plan_mode
        self._sync_min_height()
        if redraw:
            self.render(self._state, self._display)
        elif not self.visible:
            self._dirty_render = True

    def set_card_plan_mode(self, mode: str) -> None:
        self.set_multi_plan_state(self._multi_state, mode, redraw=True)

    def set_card_metered_mode(self, mode: str) -> None:
        if self._closed:
            return
        self._card_metered_mode = mode
        if hasattr(self.card, "card_metered_mode"):
            self.card.card_metered_mode = mode
        self._sync_min_height()
        self.render(self._state, self._display)

    def set_quota_style(self, style: str) -> None:
        self._stop_glide()
        self.card.quota_style = style
        self._sync_min_height()
        self.render(self._state, self._display)

    def set_theme(self, colors: Mapping[str,str], shadow_opacity: float) -> None:
        if self._closed or not self.window.winfo_exists():
            return
        self.colors=colors
        self.window.configure(background=colors["surface"])
        self.window._shadow_opacity=shadow_opacity
        self.card.colors=colors
        self.card._surface_key=None
        if hasattr(self.card, "snap_motion_states"):
            self.card.snap_motion_states()
        if self.visible:
            self.card.draw()
            apply_window_effects(self.window, colors["surface"], glass=False)
            self.window._rounded_region_key = None
            if min(self._size) > 1:
                self._sync_rounded_region(self._size[0], self._size[1])
            else:
                set_rounded_region(self.window, round(16 * self._scale))
        else:
            self._dirty_render = True
        self._cancel_hover_timers()
        preview = getattr(self, "_hover_preview", None)
        if preview is not None:
            preview.set_theme(colors)
            self._hover = preview.window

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
        widget.bind("<MouseWheel>", self._on_mouse_wheel, add=True)
        for child in widget.winfo_children():
            self._bind_recursive(child)

    def _on_mouse_wheel(self, event: tk.Event) -> str | None:
        multi = getattr(self, "_multi_state", None)
        if getattr(self, "_view_mode", "plan") == "plan" and multi is not None and multi.has_multiple and self.on_cycle_plan is not None:
            delta = getattr(event, "delta", 0)
            if delta:
                self.on_cycle_plan(-1 if delta > 0 else 1)
                return "break"
        return None

    def _cancel_after(self, attr: str) -> None:
        token = getattr(self, attr, None)
        if token is not None:
            try:
                self.root.after_cancel(token)
            except tk.TclError:
                pass
            setattr(self, attr, None)

    def _cancel_spinner(self) -> None:
        self._cancel_after("_spinner_after")

    def set_agent_activity(self, snapshot: AgentActivitySnapshot, *, show_on_card: bool) -> None:
        apply_widget_agent_activity(self, snapshot, show_on_card=show_on_card)

    def set_metered_state(self, state: MeteredViewState, view_mode: str) -> None:
        apply_widget_metered_state(self, state, view_mode)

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
        is_stacked_multi = is_stacked_multi_mode(self)
        if getattr(self, "_view_mode", "plan") == "plan" and not is_stacked_multi and display.command == "check-credentials" and not display.readings:
            use_rings = self.card.quota_style == "ring"
            self.action_button.configure(text=display.action, style="RingCard.Primary.TButton")
            margin = RING_CARD_MARGIN if use_rings else 12
            bottom = RING_CARD_FOOTER_INSET if use_rings else 10
            self.action_button.place(relx=1, rely=1, x=-round(margin*self.card.scale),
                                     y=-round(bottom*self.card.scale), anchor="se",
                                     height=round(RING_ACTION_HEIGHT*self.card.scale))
        else:
            self.action_button.place_forget()
        self._fit_to_content()
        if card_is_refreshing(self) and self._spinner_after is None:
            self._spin()
        preview = getattr(self, "_hover_preview", None)
        if preview is not None and preview.visible:
            self._show_hover()
        elif self._hover is not None and self._hover.winfo_exists() and self._hover.winfo_viewable():
            self._show_hover()

    def _spin(self) -> None:
        self._spinner_after = None
        if self._closed or not card_is_refreshing(self) or not self.visible:
            return
        if motion_tk.prefers_reduced_motion():
            return
        try:
            if self.window.winfo_viewable():
                self.card.phase = (self.card.phase + 24) % 360
                self.card.update_spinner_frame()
        except Exception:
            logger.exception("Desktop widget spinner tick failed")
        finally:
            if not self._closed and card_is_refreshing(self) and self.visible and not motion_tk.prefers_reduced_motion():
                self._spinner_after = self.root.after(50, self._spin)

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
        self._stop_glide()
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
        apply_window_effects(self.window, self.colors["surface"], glass=False)
        self._sync_rounded_region(width, height)
        if card_is_refreshing(self) and self._spinner_after is None:
            self._spin()

    def set_visible(self, visible: bool) -> None:
        self._save_preferences(replace(self._preferences, visible=visible))
        if visible:
            self.show()
        else:
            self._stop_glide()
            self._cancel_spinner()
            self._cancel_after("_region_after")
            self._cancel_hover()
            self.window._rounded_region_key = None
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
        if self._closed:
            return
        self._cancel_hover()
        if hasattr(self.card, "set_card_hovered"):
            self.card.set_card_hovered(True)
        elif not self.card._card_hovered:
            self.card._card_hovered = True
            self.card.draw()
        if self.visible and FloatingMenu.active() is None:
            self._hover_after = self.root.after(350, self._show_hover)

    def _on_leave(self, event: tk.Event) -> None:
        self._cancel_after("_hover_leave_after")
        self._hover_leave_after = self.root.after(60, self._hide_hover_if_outside)

    def _hide_hover_if_outside(self) -> None:
        self._hover_leave_after = None
        if self._closed:
            return
        try:
            containing = self.root.winfo_containing(
                self.root.winfo_pointerx(), self.root.winfo_pointery()
            )
        except (KeyError, tk.TclError):
            containing = None
        while containing is not None:
            if containing == self.window:
                return
            containing = getattr(containing, "master", None)
        self._refresh_press = False
        self._mode_press = None
        self._plan_nav_press = 0
        self._plan_row_press = None
        for setter, arg in (("set_refresh_pressed", False), ("set_refresh_hovered", False), ("set_mode_pressed", None), ("set_mode_hovered", None), ("set_plan_nav_hovered", 0), ("set_plan_row_hovered", None), ("set_metered_row_hovered", None)):
            if hasattr(self.card, setter):
                getattr(self.card, setter)(arg)
        if hasattr(self.card, "set_card_hovered"):
            self.card.set_card_hovered(False)
        elif self.card._card_hovered or self.card._refresh_hovered:
            self.card._card_hovered = False
            self.card._refresh_hovered = False
            self.card.draw()
        self._cancel_hover()

    def _cancel_hover_timers(self) -> None:
        self._cancel_after("_hover_after")
        self._cancel_after("_hover_leave_after")

    def _cancel_hover(self) -> None:
        self._cancel_hover_timers()
        preview = getattr(self, "_hover_preview", None)
        if preview is not None:
            preview.hide()
            self._hover = preview.window

    def _show_hover(self) -> None:
        self._hover_after = None
        if self._closed or not self.visible or FloatingMenu.active() is not None:
            return
        try:
            if not self.window.winfo_viewable():
                return
        except tk.TclError:
            return
        preview = getattr(self, "_hover_preview", None)
        if preview is None:
            preview = CardHoverPreview(self.root, self.colors, self.font_family)
            self._hover_preview = preview
        ax, ay = self.window.winfo_x(), self.window.winfo_y()
        aw, ah = max(1, self.window.winfo_width()), max(1, self.window.winfo_height())
        work_area = self._work_area(ax, ay, aw, ah)
        preview.show(
            anchor_rect=(ax, ay, aw, ah),
            work_area=work_area,
            state=self._state,
            display=self._display,
            metered_state=getattr(self, "_metered_state", None),
            agent_snapshot=getattr(self, "_agent_snapshot", None) if getattr(self, "_show_agents", True) else None,
            view_mode=getattr(self, "_view_mode", "plan"),
            multi_state=getattr(self, "_multi_state", None),
        )
        self._hover = preview.window

    def _sync_rounded_region(self, width: int, height: int, *, radius: int | None = None, redraw: bool = True, defer: bool = True) -> None:
        sync_rounded_region_deferred(self, width, height, radius=radius, redraw=redraw, defer=defer, set_region_fn=set_rounded_region)

    def _sync_dpi_scale(self) -> bool:
        if self._closed or not self.window.winfo_exists():
            return False
        new_scale = dpi_scale(self.window)
        if abs(new_scale - getattr(self, "_scale", self.card.scale)) < 1e-3:
            self._scale = new_scale
            return False
        self._scale = new_scale
        self.MIN_WIDTH = round(CARD_MIN_WIDTH * new_scale)
        self.card.rescale(new_scale)
        if hasattr(self, "geometry"):
            self.geometry.set_minimum(self.min_size())
        self._sync_min_height()
        self.render(self._state, self._display)
        radius = round(16 * new_scale)
        self.window._rounded_radius = radius
        self.window._rounded_region_key = None
        sz = getattr(self, "_size", (0, 0))
        if min(sz) > 1:
            self._sync_rounded_region(sz[0], sz[1], radius=radius)
        else:
            set_rounded_region(self.window, radius)
        return True

    def _schedule_size_region(self, width: int, height: int) -> None:
        self._cancel_after("_region_after")
        root = getattr(self, "root", None)
        if root is None or not hasattr(root, "after"):
            set_rounded_region(self.window, round(16 * self._scale), width=width, height=height, redraw=False)
            return

        def _apply() -> None:
            self._region_after = None
            if self._closed or not self.visible:
                return
            try:
                if not self.window.winfo_exists():
                    return
            except tk.TclError:
                return
            w, h = self._size
            if min(w, h) > 1:
                set_rounded_region(self.window, round(16 * self._scale), width=w, height=h, redraw=False)

        try:
            self._region_after = root.after(16, _apply)
        except tk.TclError:
            self._region_after = None

    def _on_size(self, event: tk.Event) -> None:
        # Mapping can deliver a 1×1 placeholder event before the restored size.
        if event.widget != self.window or min(event.width, event.height) <= 1:
            return
        self._size = (event.width, event.height)
        if self._sync_dpi_scale():
            return
        self._schedule_size_region(event.width, event.height)

    def _edge(self, event: tk.Event) -> str:
        width, height = self.window.winfo_width(), self.window.winfo_height()
        if width <= 0 or height <= 0:
            return ""
        x = event.x_root - self.window.winfo_rootx()
        y = event.y_root - self.window.winfo_rooty()
        scale = dpi_scale(self.window)
        edge = max(6, round(7 * scale))
        corner = max(16, round(18 * scale))
        hit = resize_hit(x, y, width, height, edge, corner=corner)
        return _HT_TO_EDGE.get(hit, "")

    def _stop_glide(self) -> None:
        anim = getattr(self, "_glide_anim", None)
        if anim is not None:
            anim.stop()
        self._glide_from = None
        self._glide_to_pos = None

    def _on_glide_frame(self, progress: float) -> None:
        if self._closed or self._glide_from is None or self._glide_to_pos is None:
            return
        fx, fy = self._glide_from
        tx, ty = self._glide_to_pos
        anim = getattr(self, "_glide_anim", None)
        if anim is None or not anim.is_running:
            x, y = tx, ty
            self._glide_from = self._glide_to_pos = None
        else:
            x, y = round(fx + (tx - fx) * progress), round(fy + (ty - fy) * progress)
        try:
            if self.window.winfo_exists():
                self.window.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _glide_to(self, start_x: int, start_y: int, target_x: int, target_y: int) -> None:
        if (start_x, start_y) == (target_x, target_y):
            self._stop_glide()
            self.window.geometry(f"+{target_x}+{target_y}")
            return
        anim = getattr(self, "_glide_anim", None)
        if anim is None or motion_tk.prefers_reduced_motion():
            self._stop_glide()
            self.window.geometry(f"+{target_x}+{target_y}")
            return
        self._glide_from = (start_x, start_y)
        self._glide_to_pos = (target_x, target_y)
        anim.stop()
        anim.current = anim.target = 0.0
        anim.animate_to(1.0, duration_ms=160)

    def _resize_cursor(self, event: tk.Event) -> None:
        handle_widget_resize_cursor(self, event)

    def _on_press(self, event: tk.Event) -> None:
        handle_widget_press(self, event)

    def _sync_button_hover(self, event: tk.Event) -> None:
        sync_button_hover(self, event)

    def _on_drag(self, event: tk.Event) -> None:
        handle_widget_drag(self, event)

    def _on_release(self, event: tk.Event) -> None:
        handle_widget_release(self, event)

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            try:
                self._context_menu.close()
            except tk.TclError:
                pass
            self._context_menu = None

    def _on_menu_closed(self) -> None:
        self._menu_open, self._context_menu = False, None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or getattr(self, "_menu_opening", False):
            return "break"
        self._cancel_hover()
        self._destroy_context_menu()
        metered_state = getattr(self, "_metered_state", None)
        agent_snap = getattr(self, "_agent_snapshot", None) if getattr(self, "_show_agents", True) else None
        header = build_menu_summary_header(
            self._state, self._display, metered_state=metered_state,
            agent_snapshot=agent_snap, multi_state=getattr(self, "_multi_state", None), on_click=self.on_open,
        )
        items = build_desktop_widget_menu_items(self)
        menu = FloatingMenu(
            self.root, colors=self.colors, font_family=self.font_family,
            items=items, header=header, min_width=244, on_close=self._on_menu_closed,
        )
        self._context_menu = menu
        self._menu_open = True
        self._menu_opening = True
        try:
            menu.popup(event.x_root, event.y_root, align_x="left", align_y="below")
        except Exception:
            self._menu_open = False
            raise
        finally:
            self._menu_opening = False
        return "break"

    def _quota_action(self) -> None:
        if getattr(self, "_view_mode", "plan") == "metered":
            m_state = getattr(self, "_metered_state", None)
            has_accounts = bool(m_state is not None and getattr(m_state, "accounts", ()))
            if not has_accounts:
                cb = getattr(self, "on_metered_settings", None) or self.on_settings
                cb()
                return
            cb = getattr(self, "on_metered_refresh", None) or self.on_refresh
            cb()
            return
        if self._display.command == "check-credentials":
            self.on_settings()
        else:
            self.on_refresh()

    def reclamp(self) -> None:
        if self._closed or not self.visible or not self.window.winfo_exists():
            return
        self._stop_glide()
        width, height = self._size
        if self.window.winfo_viewable():
            x, y = self.window.winfo_x(), self.window.winfo_y()
        elif self._preferences.x is not None and self._preferences.y is not None:
            x, y = self._preferences.x, self._preferences.y
        else:
            x, y = self._default_position()
        new_x, new_y = self._clamp_position(x, y, width, height)
        if (new_x, new_y) != (x, y):
            self._cancel_hover()
            self.window.geometry(f"{width}x{height}+{new_x}+{new_y}")
            self._sync_rounded_region(width, height)
            self._save_preferences(replace(self._preferences, x=new_x, y=new_y))

    def _default_position(self) -> tuple[int, int]:
        width, height = self._size
        rect = RECT()
        user32 = _user32_dll()
        if user32 is not None and user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.right - width - 24, rect.bottom - height - 24
        return (self.root.winfo_screenwidth() - width - 24, self.root.winfo_screenheight() - height - 80)

    def _clamp_position(self, x: int, y: int, width: int, height: int) -> tuple[int, int]:
        left, top, right, bottom = self._work_area(x, y, width, height)
        max_x, max_y = max(left, right - width), max(top, bottom - height)
        return min(max(x, left), max_x), min(max(y, top), max_y)

    def _work_area(self, x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
        area, _ = work_area_for_point(self.root, x + width // 2, y + height // 2)
        return area

    def close(self) -> None:
        if self._closed:
            return
        self.geometry.flush()
        self._closed = True
        self._stop_glide()
        self._cancel_spinner()
        self._cancel_after("_region_after")
        self._cancel_hover()
        self._destroy_context_menu()
        preview = getattr(self, "_hover_preview", None)
        if preview is not None:
            preview.close()
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
        self._hover = None
