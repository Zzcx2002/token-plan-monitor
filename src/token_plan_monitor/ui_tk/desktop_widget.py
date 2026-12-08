from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import sys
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
from ..core.models import CARD_MIN_WIDTH, CacheError, MonitorViewState, WidgetPreferences
from ..core.presentation import (
    QuotaDisplay,
    quota_display,
)
from ..core.storage import Storage
from ..metered.models import MeteredViewState
from . import motion as motion_tk
from .card_hover import CardHoverPreview, build_menu_summary_header
from .popup_menu import FloatingMenu, MenuAction, MenuEntry, MenuSeparator
from .quota_card import QuotaCard
from .win32_display import MONITORINFO, RECT, dpi_scale
from .win32_effects import (
    apply_window_effects,
    hide_from_taskbar,
    install_window_effects,
    set_rounded_region,
)
from .window_geometry import WindowGeometry

logger = logging.getLogger(__name__)
BAR_CARD_MIN_HEIGHT = 124

_user32: ctypes.WinDLL | None = None


def _user32_dll():
    global _user32
    windll = getattr(ctypes, "windll", None)
    loader = getattr(ctypes, "LibraryLoader", None)
    if windll is not None and (loader is None or not isinstance(windll, loader)):
        return windll.user32
    if _user32 is None:
        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return windll.user32 if windll is not None else None
        dll = win_dll("user32", use_last_error=True)
        dll.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        dll.MonitorFromPoint.restype = wintypes.HANDLE
        dll.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        dll.GetMonitorInfoW.restype = wintypes.BOOL
        dll.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
        dll.SystemParametersInfoW.restype = wintypes.BOOL
        _user32 = dll
    return _user32


if sys.platform == "win32":
    _user32_dll()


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
        self._refresh_press = False
        self._glide_anim: motion_tk.ValueAnimator | None = None
        self._glide_from: tuple[int, int] | None = None
        self._glide_to_pos: tuple[int, int] | None = None
        self._agent_snapshot = AgentActivitySnapshot()
        self._show_agents = True
        self._dirty_render = False
        self._preferences = storage.load_widget_preferences()
        self._hover_preview = CardHoverPreview(root, colors, font_family)
        self._hover: tk.Toplevel | None = None
        self._hover_label: tk.Label | None = None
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
        self._glide_anim = motion_tk.ValueAnimator(
            self.window, self._on_glide_frame, duration_ms=160, easing=motion_tk.ease_snap, initial=1.0,
        )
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
        self._stop_glide()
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
            apply_window_effects(self.window,colors["surface"])
        else:
            self._dirty_render = True
        self._cancel_hover_timers()
        preview = getattr(self, "_hover_preview", None)
        if preview is not None:
            preview.set_theme(colors)
            self._hover = preview.window
        elif self._hover is not None:
            try:
                self._hover.destroy()
            except tk.TclError:
                pass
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
        if hasattr(self.card, "set_view_mode"):
            self.card.set_view_mode(view_mode)
        elif hasattr(self.card, "view_mode"):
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
        preview = getattr(self, "_hover_preview", None)
        if preview is not None and preview.visible:
            self._show_hover()
        elif self._hover is not None and self._hover.winfo_exists() and self._hover.winfo_viewable():
            self._show_hover()

    def _spin(self) -> None:
        self._spinner_after = None
        if self._closed or not self._state.is_refreshing or not self.visible:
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
            if not self._closed and self._state.is_refreshing and self.visible and not motion_tk.prefers_reduced_motion():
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
        apply_window_effects(self.window, self.colors["surface"])
        set_rounded_region(self.window, round(16*dpi_scale(self.window)))
        if self._state.is_refreshing and self._spinner_after is None:
            self._spin()

    def set_visible(self, visible: bool) -> None:
        self._save_preferences(replace(self._preferences, visible=visible))
        if visible:
            self.show()
        else:
            self._stop_glide()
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
        if hasattr(self.card, "set_refresh_pressed"):
            self.card.set_refresh_pressed(False)
        if hasattr(self.card, "set_refresh_hovered"):
            self.card.set_refresh_hovered(False)
        if hasattr(self.card, "set_mode_pressed"):
            self.card.set_mode_pressed(None)
        if hasattr(self.card, "set_mode_hovered"):
            self.card.set_mode_hovered(None)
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
        elif self._hover is not None and self._hover.winfo_exists():
            self._hover.withdraw()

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
        )
        self._hover = preview.window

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

    def _resize_cursor(self,event:tk.Event) -> None:
        edge=self._edge(event)
        cursors={"n":"size_ns","s":"size_ns","e":"size_we","w":"size_we",
                 "ne":"size_ne_sw","sw":"size_ne_sw","nw":"size_nw_se","se":"size_nw_se"}
        if edge:
            if hasattr(self.card, "set_refresh_hovered"):
                self.card.set_refresh_hovered(False)
            if hasattr(self.card, "set_mode_hovered"):
                self.card.set_mode_hovered(None)
            event.widget.configure(cursor=cursors[edge])
            return
        if getattr(event, "widget", None) is self.card:
            ref_hit = self.card.refresh_hit(event.x, event.y)
            hit_mode = self.card.mode_hit(event.x, event.y)
            if hasattr(self.card, "set_refresh_hovered"):
                self.card.set_refresh_hovered(ref_hit)
            elif ref_hit != self.card._refresh_hovered:
                self.card._refresh_hovered = ref_hit
                self.card.draw()
            if hasattr(self.card, "set_mode_hovered"):
                self.card.set_mode_hovered(hit_mode)
            event.widget.configure(cursor="hand2" if (ref_hit or hit_mode is not None) else "")
            return
        event.widget.configure(cursor="")

    def _on_press(self, event: tk.Event) -> None:
        self._cancel_hover()
        self._stop_glide()
        if getattr(event, "widget", None) is self.card:
            if self.card.refresh_hit(event.x, event.y):
                self._refresh_press = True
                if hasattr(self.card, "set_refresh_pressed"):
                    self.card.set_refresh_pressed(True)
                return
            hit_mode = self.card.mode_hit(event.x, event.y)
            if hit_mode is not None:
                self._mode_press = hit_mode
                if hasattr(self.card, "set_mode_pressed"):
                    self.card.set_mode_pressed(hit_mode)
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

    def _sync_button_hover(self, event: tk.Event) -> None:
        if getattr(event, "widget", None) is self.card and hasattr(event, "x") and hasattr(event, "y"):
            try:
                w = self.card.winfo_width()
                h = self.card.winfo_height()
            except (AttributeError, tk.TclError):
                w = h = 0
            if w <= 1 or h <= 1:
                try:
                    w = max(w, int(self.card["width"]))
                    h = max(h, int(self.card["height"]))
                except (KeyError, TypeError, ValueError, tk.TclError):
                    pass
            inside_card = 0 <= event.x < w and 0 <= event.y < h
            if inside_card and hasattr(event, "x_root") and hasattr(event, "y_root"):
                self._resize_cursor(event)
                return
            ref_hit = inside_card and self.card.refresh_hit(event.x, event.y)
            hit_mode = self.card.mode_hit(event.x, event.y) if inside_card else None
        else:
            ref_hit = False
            hit_mode = None
        if hasattr(self.card, "set_refresh_hovered"):
            self.card.set_refresh_hovered(ref_hit)
        if hasattr(self.card, "set_mode_hovered"):
            self.card.set_mode_hovered(hit_mode)
        if hasattr(self.card, "configure"):
            try:
                self.card.configure(cursor="hand2" if (ref_hit or hit_mode is not None) else "")
            except tk.TclError:
                pass

    def _on_drag(self, event: tk.Event) -> None:
        if getattr(self, "_refresh_press", False):
            inside = self.card.refresh_hit(event.x, event.y)
            if hasattr(self.card, "set_refresh_pressed"):
                self.card.set_refresh_pressed(inside)
            if hasattr(self.card, "set_refresh_hovered"):
                self.card.set_refresh_hovered(inside)
            if hasattr(self.card, "configure"):
                try:
                    self.card.configure(cursor="hand2" if inside else "")
                except tk.TclError:
                    pass
            return
        if self._mode_press is not None:
            inside = self.card.mode_hit(event.x, event.y) == self._mode_press
            target = self._mode_press if inside else None
            if hasattr(self.card, "set_mode_pressed"):
                self.card.set_mode_pressed(target)
            if hasattr(self.card, "set_mode_hovered"):
                self.card.set_mode_hovered(target)
            if hasattr(self.card, "configure"):
                try:
                    self.card.configure(cursor="hand2" if inside else "")
                except tk.TclError:
                    pass
            return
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
            if hasattr(self.card, "set_refresh_pressed"):
                self.card.set_refresh_pressed(False)
            hit = getattr(event, "widget", None) is self.card and self.card.refresh_hit(event.x, event.y)
            self._sync_button_hover(event)
            if hit:
                self.on_refresh()
            return
        if self._mode_press is not None:
            mode = self._mode_press
            self._mode_press = None
            if hasattr(self.card, "set_mode_pressed"):
                self.card.set_mode_pressed(None)
            hit = getattr(event, "widget", None) is self.card and self.card.mode_hit(event.x, event.y) == mode
            self._sync_button_hover(event)
            if hit and self.on_mode_change is not None:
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
            cur_x, cur_y = self.window.winfo_x(), self.window.winfo_y()
            x, y = self._clamp_position(
                cur_x,
                cur_y,
                self.window.winfo_width(),
                self.window.winfo_height(),
            )
            self._glide_to(cur_x, cur_y, x, y)
            self._save_preferences(replace(self._preferences, x=x, y=y))
        elif getattr(self, "_view_mode", "plan") == "plan" and self._state.status == "unconfigured":
            self.on_settings()
        else:
            self.on_open()

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            try:
                self._context_menu.close()
            except tk.TclError:
                pass
            self._context_menu = None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or self._menu_open:
            return "break"
        self._cancel_hover()
        self._destroy_context_menu()
        metered_state = getattr(self, "_metered_state", None)
        agent_snap = getattr(self, "_agent_snapshot", None) if getattr(self, "_show_agents", True) else None
        header = build_menu_summary_header(
            self._state,
            self._display,
            metered_state=metered_state,
            agent_snapshot=agent_snap,
            on_click=self.on_open,
        )
        items: list[MenuEntry] = [
            MenuAction("打开详细用量", self.on_open, icon="details", primary=True),
        ]
        if metered_state and metered_state.accounts and getattr(self, "on_mode_change", None) is not None:
            target = "plan" if getattr(self, "_view_mode", "plan") == "metered" else "metered"
            label = "切换到套餐卡片" if target == "plan" else "切换到按量卡片"
            items.append(MenuAction(label, lambda m=target: self.on_mode_change(m), icon="switch"))
        display = self._display
        items.append(
            MenuAction(
                display.action,
                self._quota_action,
                icon="refresh" if display.command == "refresh" else "settings",
                enabled=display.action_enabled,
            )
        )
        items.extend([
            MenuSeparator(),
            MenuAction("置顶显示", self.toggle_topmost, icon="pin", checked=self.topmost),
            MenuAction("隐藏桌面卡片", lambda: self.set_visible(False), icon="hide"),
            MenuAction("设置", self.on_settings, icon="settings"),
            MenuSeparator(),
            MenuAction("退出", self.on_exit, icon="exit", danger=True),
        ])
        menu = FloatingMenu(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            items=items,
            header=header,
            min_width=244,
        )
        self._context_menu = menu
        self._menu_open = True
        try:
            menu.popup(event.x_root, event.y_root, align_x="left", align_y="below")
        finally:
            self._menu_open = False
        return "break"

    def _quota_action(self) -> None:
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
            set_rounded_region(self.window, round(16 * dpi_scale(self.window)))
            self._save_preferences(replace(self._preferences, x=new_x, y=new_y))

    def _default_position(self) -> tuple[int, int]:
        width, height = self._size
        rect = RECT()
        if _user32_dll().SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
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
        user32 = _user32_dll()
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
        self._stop_glide()
        self._cancel_spinner()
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
