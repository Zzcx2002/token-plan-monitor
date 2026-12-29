"""Custom AppKit window and desktop card view subclasses for macOS."""
from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

import AppKit as A
import Foundation as F
import objc
from objc import super

from ..core.export import build_redacted_diagnostics
from ..core.models import CacheError
from ..core.paths import data_directory, log_directory
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from .controls import CardRefreshButton, FlippedView, _rect, install_tracking_area
from .layout import resize_card_frame
from .metered_views import CopyPillButton

logger = logging.getLogger(__name__)


class AppearanceEffectView(A.NSVisualEffectView):
    """NSVisualEffectView that re-applies materials when effective appearance changes."""

    def viewDidChangeEffectiveAppearance(self):
        super().viewDidChangeEffectiveAppearance()
        cb = getattr(self, "_on_appearance_change", None)
        if cb is None:
            return
        if F.NSThread.isMainThread():
            cb()
        else:
            F.NSOperationQueue.mainQueue().addOperationWithBlock_(cb)


class CardPanel(A.NSPanel):
    def canBecomeKeyWindow(self):
        return True

    def cancelOperation_(self, sender):
        owner = getattr(self, "owner", None)
        if owner is not None:
            owner.card_ctrl.hide_card()


class DetailsWindow(A.NSWindow):
    def cancelOperation_(self, sender):
        self.performClose_(sender)

    @objc.python_method
    def _should_cancel_on_escape(self, event) -> bool:
        def _flag(name: str, default: int) -> int:
            val = getattr(A, name, default)
            return val if isinstance(val, int) and not isinstance(val, bool) else default

        mask = (
            _flag("NSEventModifierFlagShift", 1 << 17)
            | _flag("NSEventModifierFlagControl", 1 << 18)
            | _flag("NSEventModifierFlagOption", 1 << 19)
            | _flag("NSEventModifierFlagCommand", 1 << 20)
        )
        if int(event.modifierFlags()) & mask:
            return False
        key_code = getattr(event, "keyCode", lambda: None)()
        chars_ign = getattr(event, "charactersIgnoringModifiers", lambda: None)()
        chars = getattr(event, "characters", lambda: None)()
        if key_code != 53 and chars_ign != "\x1b" and chars != "\x1b":
            return False
        fr = self.firstResponder()
        if callable(getattr(fr, "hasMarkedText", None)) and bool(fr.hasMarkedText()):
            return False
        if callable(getattr(fr, "isEditable", None)) and bool(fr.isEditable()):
            return False
        return True

    def performKeyEquivalent_(self, event):
        flags = event.modifierFlags() & A.NSDeviceIndependentModifierFlagsMask
        if flags == A.NSEventModifierFlagCommand:
            chars = str(event.charactersIgnoringModifiers() or "")
            owner = getattr(self, "owner", None)
            if chars == "1" and owner is not None and hasattr(owner, "set_view_mode"):
                owner.set_view_mode("plan", animate=False)
                return True
            if chars == "2" and owner is not None and hasattr(owner, "set_view_mode"):
                owner.set_view_mode("metered", animate=False)
                return True
            if chars.lower() == "r" and owner is not None and hasattr(owner, "command"):
                cmd = "metered-refresh" if getattr(owner, "view_mode", "plan") == "metered" else "refresh"
                owner.command(cmd)
                return True
        if objc.super(DetailsWindow, self).performKeyEquivalent_(event):
            return True
        if self._should_cancel_on_escape(event):
            self.cancelOperation_(None)
            return True
        return False

    def keyDown_(self, event):
        if self._should_cancel_on_escape(event):
            self.cancelOperation_(None)
            return
        objc.super(DetailsWindow, self).keyDown_(event)


def load_persisted_window_size(
    storage, name: str, width: float, height: float, min_h: float, *, min_w: float | None = None,
) -> tuple[float, float]:
    """Load saved window size from storage, clamped to minimum dimensions."""
    saved = storage.load_window_size(name)
    if saved is None:
        return float(width), float(height)
    floor_w = float(width) if min_w is None else float(min_w)
    return max(floor_w, saved[0]), max(float(min_h), saved[1])


def persist_window_geometry(storage, window, mapping: tuple[tuple[str, object], ...]) -> None:
    """Persist content size of ``window`` if it matches any entry in ``mapping``."""
    if window is None:
        return
    for key, win in mapping:
        if win is not None and window == win:
            size = win.contentView().bounds().size if win.contentView() is not None else win.frame().size
            try:
                storage.save_window_size(key, (round(size.width, 1), round(size.height, 1)))
            except (CacheError, OSError):
                logger.warning("Failed to persist window geometry for %s", key, exc_info=True)
            return


def _invalidate_copy_btn_timer(btn) -> None:
    timer = getattr(btn, "_timer", None) if btn is not None else None
    if timer is not None:
        timer.invalidate()
        btn._timer = None


def cleanup_macos_windows_and_observers(ui) -> None:
    """Remove notification observers, clear delegates/owner cycles, and hide windows."""
    if hasattr(ui, "token_stats_ctrl"):
        ui.token_stats_ctrl.stop_token_stats_animations()
    ts_ctrl = getattr(ui, "token_stats_ctrl", None)
    if ts_ctrl is not None:
        _invalidate_copy_btn_timer(getattr(ts_ctrl, "_copy_btn", None))
        target = getattr(ts_ctrl, "_target", None)
        if target is not None and hasattr(target, "_ctrl"):
            target._ctrl = None
    for attr in ("metered_copy_proxy_btn", "metered_copy_token_btn", "agent_copy_hook_btn"):
        _invalidate_copy_btn_timer(getattr(ui, attr, None))
    details_scroll = getattr(ui, "details_scroll", None)
    doc_view = details_scroll.documentView() if details_scroll is not None and hasattr(details_scroll, "documentView") else None
    if doc_view is not None and hasattr(doc_view, "subviews"):
        stack = list(doc_view.subviews())
        while stack:
            sub = stack.pop()
            if isinstance(sub, CopyPillButton) or getattr(sub, "_timer", None) is not None:
                _invalidate_copy_btn_timer(sub)
            if hasattr(sub, "subviews"):
                stack.extend(sub.subviews())
    theme_target = getattr(ui, "_details_theme_target", None)
    if theme_target is not None and hasattr(theme_target, "_ctrl"):
        theme_target._ctrl = None
    for target in getattr(ui, "_metered_price_delete_targets", ()) or ():
        if hasattr(target, "_callback"):
            target._callback = None
    if hasattr(ui, "_metered_price_delete_targets"):
        ui._metered_price_delete_targets.clear()
    app = getattr(ui, "app", None)
    if app is not None and hasattr(app, "setDelegate_"):
        app.setDelegate_(None)
    F.NSNotificationCenter.defaultCenter().removeObserver_(ui.actions)
    A.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(ui.actions)
    A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(ui.actions)
    if hasattr(ui, "island_ctrl"):
        ui.island_ctrl._remove_island_mouse_monitors()
    for window in (ui.details, ui.settings, ui.card, ui.history, ui.agent_island, getattr(ui, "token_stats_window", None)):
        if window:
            window.setDelegate_(None)
            window.orderOut_(None)
    for obj in (
        ui.actions, ui.card, getattr(ui, "card_view", None),
        ui.details, ui.history, getattr(ui, "island_view", None), getattr(ui, "token_stats_window", None),
    ):
        if obj is not None and hasattr(obj, "owner"):
            obj.owner = None
    for mat in getattr(ui, "materials", ()) or ():
        if mat is not None and hasattr(mat, "_on_appearance_change"):
            mat._on_appearance_change = None
    if ui.status_item:
        A.NSStatusBar.systemStatusBar().removeStatusItem_(ui.status_item)
        ui.status_item = None
    raise_obs = getattr(ui, "_raise_observer", None)
    hover_timer = getattr(ui, "_card_hover_timer", None)
    if hover_timer is not None:
        hover_timer.invalidate()
        ui._card_hover_timer = None
    hover_panel = getattr(ui, "_card_hover_panel", None)
    if hover_panel is not None and hasattr(hover_panel, "teardown"):
        hover_panel.teardown()
        ui._card_hover_panel = None
    if raise_obs is not None and hasattr(A, "NSDistributedNotificationCenter"):
        A.NSDistributedNotificationCenter.defaultCenter().removeObserver_(raise_obs)
        if hasattr(raise_obs, "owner"):
            raise_obs.owner = None
        ui._raise_observer = None


if hasattr(F, "NSObject"):
    class RaiseObserver(F.NSObject):
        def raiseExisting_(self, _notification):
            owner = getattr(self, "owner", None)
            if owner is not None and not getattr(owner, "closed", False):
                owner.details_ctrl.show_details()
else:
    class RaiseObserver:  # pragma: no cover - test stub fallback
        pass


def signal_existing_macos(notification_name: str) -> bool:
    """Post a distributed notification to raise an already-running macOS instance."""
    if not hasattr(A, "NSDistributedNotificationCenter"):
        return False
    center = A.NSDistributedNotificationCenter.defaultCenter()
    center.postNotificationName_object_userInfo_deliverImmediately_(
        notification_name, None, None, True
    )
    return True


def register_raise_observer(ui) -> None:
    instance = getattr(ui, "_instance", None)
    if instance is None or not hasattr(A, "NSDistributedNotificationCenter"):
        return
    try:
        observer = RaiseObserver.alloc().init() if hasattr(RaiseObserver, "alloc") else RaiseObserver()
        observer.owner = ui
        ui._raise_observer = observer
        A.NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            observer, "raiseExisting:", instance.raise_notification_name, None,
        )
    except (AttributeError, RuntimeError):
        logger.debug("Failed to register macOS raise observer", exc_info=True)


def _add_menu_item(menu, title: str, action: str | None, key: str, *, target=None, cmd: str | None = None):
    item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
    if target is not None and hasattr(item, "setTarget_"):
        item.setTarget_(target)
    if cmd is not None and hasattr(item, "setRepresentedObject_"):
        item.setRepresentedObject_(cmd)
    menu.addItem_(item)
    return item


def build_macos_main_menu(ui) -> None:
    """Build native App/File/Edit/View menu bar with standard Cmd shortcuts."""
    main = A.NSMenu.alloc().init()
    for menu_title, items in (
        ("Token Plan Monitor", (
            ("偏好设置…", "menuAction:", ",", "settings"),
            None,
            ("退出 Token Plan Monitor", "terminate:", "q", None),
        )),
        ("文件", (
            ("关闭窗口", "menuAction:", "w", "close-active-window"),
        )),
        ("编辑", (
            ("撤销", "undo:", "z", None),
            ("剪切", "cut:", "x", None),
            ("复制", "copy:", "c", None),
            ("粘贴", "paste:", "v", None),
            ("全选", "selectAll:", "a", None),
        )),
        ("视图", (
            ("立即刷新", "menuAction:", "r", "refresh"),
            ("Token 统计", "menuAction:", "t", "token-stats"),
            None,
            ("切换到套餐视图", "menuAction:", "1", "show-history-plan"),
            ("切换到按量视图", "menuAction:", "2", "show-history-metered"),
        )),
    ):
        top_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(menu_title, None, "")
        sub = A.NSMenu.alloc().initWithTitle_(menu_title)
        for spec in items:
            if spec is None:
                sub.addItem_(A.NSMenuItem.separatorItem())
            else:
                title, sel, key, cmd = spec
                _add_menu_item(sub, title, sel, key, target=ui.actions if cmd else None, cmd=cmd)
        top_item.setSubmenu_(sub)
        main.addItem_(top_item)
    ui.app.setMainMenu_(main)


def handle_macos_extra_command(ui, command: str) -> bool:
    if command == "open-logs-dir":
        d = log_directory()
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["open", str(d)])
        return True
    if command == "open-data-dir":
        d = getattr(ui.storage, "data_dir", None) or data_directory()
        Path(d).mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["open", str(d)])
        return True
    if command == "copy-diagnostics":
        summary = build_redacted_diagnostics(
            ui.storage, ui.storage.load_settings(),
            getattr(ui, "metered_preferences", None), getattr(ui, "agent_preferences", None),
        )
        if hasattr(A, "NSPasteboard") and hasattr(A.NSPasteboard, "generalPasteboard"):
            pb = A.NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(summary, A.NSPasteboardTypeString)
        ui.settings_ctrl.show_form_message("已复制诊断摘要到剪贴板", "ok")
        return True
    if command == "export-history-csv":
        ui.history_ctrl.export_history("csv")
        return True
    if command == "export-history-json":
        ui.history_ctrl.export_history("json")
        return True
    if command == "close-active-window":
        key_win = ui.app.keyWindow() if hasattr(ui.app, "keyWindow") else None
        if key_win is not None and hasattr(key_win, "performClose_"):
            key_win.performClose_(None)
        return True
    if command == "show-history-plan":
        ui.set_view_mode("plan", animate=False)
        return True
    if command == "show-history-metered":
        ui.set_view_mode("metered", animate=False)
        return True
    return False


class CardView(FlippedView):
    resize_margin = 8

    def updateTrackingAreas(self):
        install_tracking_area(self, attr="_card_tracking_area")
        super().updateTrackingAreas()

    def mouseEntered_(self, event):
        if getattr(self, "owner", None) is not None and hasattr(self.owner, "card_ctrl"):
            self.owner.card_ctrl.set_card_hovered(True)

    def mouseExited_(self, event):
        if getattr(self, "owner", None) is not None and hasattr(self.owner, "card_ctrl"):
            self.owner.card_ctrl.set_card_hovered(False)

    def hitTest_(self, point):
        # Buttons stay interactive, including while disabled; labels remain draggable.
        if not F.NSPointInRect(point, self.frame()):
            return None
        local_point = self.convertPoint_fromView_(point, self.superview())
        for child in reversed(list(self.subviews())):
            if child.isHidden():
                continue
            if isinstance(child, A.NSButton):
                hit_frame = child.hitFrame() if isinstance(child, CardRefreshButton) else child.frame()
                if F.NSPointInRect(local_point, hit_frame):
                    return child
            elif getattr(child, "is_interactive_control", False):
                if F.NSPointInRect(local_point, child.frame()):
                    hit = child.hitTest_(local_point)
                    return hit if hit is not None else child
            elif getattr(child, "is_agent_strip", False):
                if not self._edges_at(local_point) and F.NSPointInRect(local_point, child.frame()):
                    hit = child.hitTest_(local_point)
                    return hit if hit is not None else child
        return self

    def acceptsFirstMouse_(self, event):
        return True

    def _mouse_location(self):
        return A.NSEvent.mouseLocation()

    def _event_screen_location(self, event=None):
        if event is not None and hasattr(event, "window") and hasattr(event, "locationInWindow"):
            win = event.window() or self.window()
            if win is not None and hasattr(win, "convertPointToScreen_"):
                return win.convertPointToScreen_(event.locationInWindow())
        return self._mouse_location()

    def resizeSubviewsWithOldSize_(self, old_size):
        super().resizeSubviewsWithOldSize_(old_size)
        owner = getattr(self, "owner", None)
        if owner is not None:
            owner.card_ctrl.layout_card()

    def _edges_at(self, point):
        size = self.bounds().size
        edges = set()
        if point.x <= self.resize_margin:
            edges.add("left")
        elif point.x >= size.width - self.resize_margin:
            edges.add("right")
        if point.y <= self.resize_margin:
            edges.add("top")
        elif point.y >= size.height - self.resize_margin:
            edges.add("bottom")
        return frozenset(edges)

    def resetCursorRects(self):
        super().resetCursorRects()
        size = self.bounds().size
        margin = self.resize_margin
        horizontal_height = max(0, size.height - margin * 2)
        vertical_width = max(0, size.width - margin * 2)
        self.addCursorRect_cursor_(_rect(0, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(_rect(size.width - margin, margin, margin, horizontal_height), A.NSCursor.resizeLeftRightCursor())
        self.addCursorRect_cursor_(_rect(margin, 0, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        self.addCursorRect_cursor_(_rect(margin, size.height - margin, vertical_width, margin), A.NSCursor.resizeUpDownCursor())
        for corner in (
            _rect(0, 0, margin, margin),
            _rect(size.width - margin, 0, margin, margin),
            _rect(0, size.height - margin, margin, margin),
            _rect(size.width - margin, size.height - margin, margin, margin),
        ):
            self.addCursorRect_cursor_(corner, A.NSCursor.crosshairCursor())

    def mouseDown_(self, event):
        if getattr(self, "owner", None) is not None and hasattr(self.owner, "card_ctrl"):
            self.owner.card_ctrl.hide_hover_preview(animate=False)
        self.context_click = bool(event.modifierFlags() & A.NSEventModifierFlagControl)
        if self.context_click:
            self.rightMouseDown_(event)
            return
        self.press = self._event_screen_location(event)
        frame = self.window().frame()
        self.origin = frame.origin
        self.initial_frame = (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        self.resize_edges = self._edges_at(point)
        self.dragged = False

    def mouseDragged_(self, event):
        if getattr(self, "context_click", False):
            return
        point = self._event_screen_location(event)
        dx, dy = point.x - self.press.x, point.y - self.press.y
        if not self.dragged and dx * dx + dy * dy < 16:
            return
        self.dragged = True
        if self.resize_edges:
            if getattr(self, "owner", None) is not None:
                self.owner._card_live_resizing = True
            native_screen = self.window().screen()
            screen = None
            if native_screen is not None:
                visible = native_screen.visibleFrame()
                screen = (visible.origin.x, visible.origin.y, visible.size.width, visible.size.height)
            min_h = self.owner.card_ctrl.card_min_height + (26 if getattr(self.owner, "_card_show_agents", False) else 0)
            frame = resize_card_frame(self.initial_frame, dx, dy, self.resize_edges, screen,
                                      min_height=min_h)
            self.window().setFrame_display_(_rect(*frame), True)
        else:
            self.window().setFrameOrigin_(F.NSMakePoint(self.origin.x + dx, self.origin.y + dy))

    def mouseUp_(self, event):
        if getattr(self, "context_click", False):
            return
        if getattr(self, "owner", None) is not None and getattr(self.owner, "_card_live_resizing", False):
            self.owner._card_live_resizing = False
        if getattr(self, "dragged", False):
            self.owner.card_ctrl.clamp_and_save_card()
        elif getattr(self, "owner", None) is not None:
            point = self.convertPoint_fromView_(event.locationInWindow(), None)
            if F.NSPointInRect(point, self.bounds()):
                has_metered = any(
                    getattr(getattr(a, "config", None), "account_id", None) not in LOCAL_LOG_ACCOUNT_IDS
                    for a in (getattr(getattr(self.owner, "metered_state", None), "accounts", ()) or ())
                )
                if (
                    getattr(self.owner, "view_mode", "plan") != "metered"
                    and self.owner.state.status == "unconfigured"
                    and not has_metered
                ):
                    self.owner.settings_ctrl.open_settings()
                else:
                    self.owner.details_ctrl.show_details()
        self.resize_edges = frozenset()

    def rightMouseDown_(self, event):
        owner = getattr(self, "owner", None)
        if owner is not None:
            A.NSMenu.popUpContextMenu_withEvent_forView_(owner.make_menu(include_details=True), event, self)

    def otherMouseDown_(self, event):
        self.rightMouseDown_(event)

    def scrollWheel_(self, event):
        owner = getattr(self, "owner", None)
        if (
            owner is not None
            and getattr(owner, "view_mode", "plan") == "plan"
            and getattr(getattr(owner, "multi_state", None), "has_multiple", False)
            and hasattr(owner, "cycle_plan_target")
        ):
            delta = float(event.scrollingDeltaY() or event.deltaY() or 0.0)
            if abs(delta) < 0.01:
                delta = float(event.scrollingDeltaX() or event.deltaX() or 0.0)
            if abs(delta) >= 0.5:
                now = time.monotonic()
                if now - getattr(self, "_last_wheel_switch", 0.0) >= 0.18:
                    self._last_wheel_switch = now
                    owner.cycle_plan_target(1 if delta < 0 else -1)
                return
        super().scrollWheel_(event)
