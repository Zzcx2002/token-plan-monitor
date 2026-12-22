"""Scrollable body Canvas container and control re-exports for Windows Tk."""
from __future__ import annotations

import tkinter as tk
import weakref
from collections.abc import Mapping
from tkinter import ttk

from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_controls import SegmentedBar, Tooltip
from .tk_scrollbar import FluentScrollbar
from .tk_select import FluentSelect
from .win32_display import dpi_scale

__all__ = ["ScrollableBody", "SegmentedBar", "Tooltip"]


class ScrollableBody(tk.Frame):
    """Only the body scrolls; window actions are packed separately."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str]):
        super().__init__(master, bg=colors["surface"])
        self.canvas = tk.Canvas(
            self,
            bg=colors["surface"],
            highlightthickness=0,
            # >=2 avoids Tcl/Tk ArrangeGrid bailing on reqheight <= 1 inside grid view stacks
            height=2,
            yscrollincrement=1,
        )
        self.bar = FluentScrollbar(
            self,
            colors,
            command=self.canvas.yview,
            bg_key="surface",
            overlay=True,
        )
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self.canvas, padding=round(16 * dpi_scale(master)))
        self.item = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._content_changed)
        self._wrap_pending = None
        self._bind_pending: str | None = None
        self._resize_batch_after: str | None = None
        self._scroll_sync_after: str | None = None
        self._pending_resize_width: int | None = None
        self._stage_a_anchor_y: float | None = None
        self._in_resize = False
        self._wrapping = False
        self._last_wrap_width = 0
        self._last_wrap_child_count = -1
        self._wrap_dirty = True
        self._last_content_height = 0
        self._wheel_accum = 0.0
        self._tree_wheel_accum: dict[int, float] = {}
        self._bound: weakref.WeakSet[tk.Misc] = weakref.WeakSet()
        self._bound_leaves: weakref.WeakSet[tk.Misc] = weakref.WeakSet()
        self.bar.bind("<MouseWheel>", self._wheel, add=True)
        self._bound.add(self.bar)
        self._bound_leaves.add(self.bar)
        self.content.bind("<Configure>", self._wrap_labels, add=True)
        self.bind("<Map>", self._on_map, add=True)
        self.bind("<Destroy>", self._cancel_wrap, add=True)

    def _on_map(self, event: tk.Event) -> None:
        if event.widget is not self or not self.winfo_exists():
            return
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self._update_scrollbar()
        except tk.TclError:
            pass

    def _cancel_wrap(self, event: tk.Event) -> None:
        if event.widget == self:
            for attr in ("_wrap_pending", "_bind_pending", "_resize_batch_after", "_scroll_sync_after"):
                token = getattr(self, attr, None)
                if token is not None:
                    try:
                        self.after_cancel(token)
                    except tk.TclError:
                        pass
                    setattr(self, attr, None)
            self._tree_wheel_accum.clear()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["surface"])
        self.canvas.configure(bg=colors["surface"])
        self.bar.set_theme(colors)

    def flush_wrap(self) -> None:
        if self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
            self._wrap_pending = None
        if self._bind_pending is not None:
            try:
                self.after_cancel(self._bind_pending)
            except tk.TclError:
                pass
            self._bind_pending = None
        self._apply_wrap(force=True)
        self._bind_children()

    def _wrap_labels(self, event: tk.Event) -> None:
        if self._wrapping or is_live_resizing(self):
            return
        if self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
        self._wrap_pending = self.after(50, self._apply_wrap)

    def _schedule_scrollregion_sync(self) -> None:
        if getattr(self, "_scroll_sync_after", None) is not None or not self.winfo_exists():
            return
        after_idle = getattr(self, "after_idle", None)
        if not callable(after_idle):
            return
        try:
            self._scroll_sync_after = after_idle(self._flush_scrollregion_sync)
        except (tk.TclError, AttributeError):
            self._scroll_sync_after = None

    def _flush_scrollregion_sync(self) -> None:
        self._scroll_sync_after = None
        if not self.winfo_exists():
            return
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self._update_scrollbar()
        except tk.TclError:
            pass

    def _apply_wrap(self, *, force: bool = False) -> None:
        self._wrap_pending = None
        if self._wrapping or not self.winfo_exists():
            return
        resizing = is_live_resizing(self)
        if resizing and not force:
            return
        cur_w = self.content.winfo_width()
        if cur_w <= 1:
            cur_w = self.canvas.winfo_width()
        cur_count = len(self.content.winfo_children())
        if (
            not force
            and not getattr(self, "_wrap_dirty", False)
            and cur_w > 1
            and abs(cur_w - self._last_wrap_width) <= 2
            and cur_count == self._last_wrap_child_count
        ):
            return
        self._wrapping = True
        try:
            if cur_w <= 1:
                if resizing:
                    return
                try:
                    self.update_idletasks()
                except tk.TclError:
                    return
                if not self.winfo_exists():
                    return
                measured_w = self.content.winfo_width()
                if measured_w <= 1:
                    measured_w = self.canvas.winfo_width()
            else:
                measured_w = cur_w
            self._last_wrap_width = measured_w
            self._last_wrap_child_count = len(self.content.winfo_children())
            scale = dpi_scale(self)
            master_w_cache: dict[int, int] = {}
            managed_cache: dict[int, list[tk.Misc]] = {}

            def _hpad(widget: tk.Misc, manager: str) -> int:
                try:
                    info = widget.pack_info() if manager == "pack" else widget.grid_info()
                    raw = info.get("padx", 0)
                    if isinstance(raw, (tuple, list)):
                        return sum(int(v) for v in raw[:2])
                    if isinstance(raw, str) and " " in raw:
                        return sum(int(v) for v in raw.split()[:2])
                    return 2 * int(raw or 0)
                except (tk.TclError, TypeError, ValueError):
                    return 0

            changed = False
            skipped_narrow = False

            def visit(parent: tk.Misc) -> None:
                nonlocal changed, skipped_narrow
                for child in parent.winfo_children():
                    if not child.winfo_manager():
                        continue
                    if (
                        isinstance(child, (tk.Label, ttk.Label))
                        and getattr(child, "_wrap_to_parent", True)
                        and float(str(child.cget("wraplength") or 0) or 0) > 0
                    ):
                        master = child.master
                        mid = id(master)
                        master_w = master_w_cache.get(mid)
                        if master_w is None:
                            master_w = master.winfo_width()
                            master_w_cache[mid] = master_w
                        if master_w < 100:
                            skipped_narrow = True
                            continue
                        inset = 64 if master == self.content else 24
                        available = max(40, master_w - round(inset * scale))
                        grid_info = child.grid_info()
                        allocated = child.winfo_width()
                        sticky = str(grid_info.get("sticky", ""))
                        cur_wrap = int(float(str(child.cget("wraplength") or 0) or 0))
                        if (
                            child.winfo_manager() == "grid"
                            and "e" in sticky
                            and "w" in sticky
                            and allocated > 1
                            and (allocated < cur_wrap or allocated > child.winfo_reqwidth() + 2)
                        ):
                            available = min(available, allocated)
                        else:
                            managed = managed_cache.get(mid)
                            if managed is None:
                                managed = [w for w in master.winfo_children() if w.winfo_manager()]
                                managed_cache[mid] = managed
                            if len(managed) > 1:
                                mgr = child.winfo_manager()
                                row_siblings: list[tk.Misc] = []
                                side_by_side = False
                                if mgr == "pack":
                                    if str(child.pack_info().get("side", "top")) in ("left", "right"):
                                        row_siblings = [
                                            w for w in managed
                                            if w is not child
                                            and w.winfo_manager() == "pack"
                                            and str(w.pack_info().get("side", "top")) in ("left", "right")
                                        ]
                                        side_by_side = bool(row_siblings)
                                elif mgr == "grid":
                                    row = grid_info.get("row")
                                    row_siblings = [
                                        w for w in managed
                                        if w is not child
                                        and w.winfo_manager() == "grid"
                                        and w.grid_info().get("row") == row
                                    ]
                                    side_by_side = bool(row_siblings)
                                if side_by_side:
                                    sib_w = sum(
                                        max(w.winfo_width(), w.winfo_reqwidth()) + _hpad(w, mgr)
                                        for w in row_siblings
                                    ) + _hpad(child, mgr)
                                    row_room = max(40, master_w - sib_w - round(4 * scale))
                                    available = min(available, row_room)
                        if cur_wrap != available:
                            child.configure(wraplength=available)
                            changed = True
                    visit(child)

            visit(self.content)
            self._wrap_dirty = skipped_narrow
            if changed and self.winfo_exists():
                if force:
                    try:
                        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
                        self._update_scrollbar()
                    except tk.TclError:
                        pass
                else:
                    self._schedule_scrollregion_sync()
        finally:
            self._wrapping = False

    def _apply_canvas_width(self, width: int) -> None:
        if width <= 1 or not self.winfo_exists():
            return
        self._in_resize = True
        try:
            self.canvas.itemconfigure(self.item, width=width)
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self._update_scrollbar()
        except tk.TclError:
            pass
        finally:
            self._in_resize = False

    def _flush_stage_a_resize(self) -> None:
        self._resize_batch_after = None
        width = self._pending_resize_width
        self._pending_resize_width = None
        if width is not None:
            self._apply_canvas_width(width)

    def _stage_b_settle(self) -> None:
        if self._resize_batch_after is not None:
            try:
                self.after_cancel(self._resize_batch_after)
            except tk.TclError:
                pass
            self._resize_batch_after = None
        self._pending_resize_width = None
        anchor_y = self._stage_a_anchor_y
        self._stage_a_anchor_y = None
        if not self.winfo_exists():
            return
        exact_w = self.canvas.winfo_width()
        if exact_w > 1:
            self._apply_canvas_width(exact_w)
        self._apply_wrap(force=True)
        try:
            bbox = self.canvas.bbox("all")
            self.canvas.configure(scrollregion=bbox)
            if anchor_y is not None and anchor_y > 0.0 and bbox is not None:
                total_h = max(1.0, float(bbox[3] - bbox[1]))
                ch = max(1.0, float(self.canvas.winfo_height()))
                if total_h > ch:
                    max_first = max(0.0, 1.0 - ch / total_h)
                    self.canvas.yview_moveto(min(max_first, max(0.0, anchor_y / total_h)))
            self._update_scrollbar()
        except tk.TclError:
            pass

    def _resize(self, event: tk.Event) -> None:
        width = int(getattr(event, "width", 0) or 0)
        if width <= 1:
            return
        if is_live_resizing(self):
            if self._stage_a_anchor_y is None:
                try:
                    self._stage_a_anchor_y = float(self.canvas.canvasy(0))
                except tk.TclError:
                    self._stage_a_anchor_y = 0.0
            if self._wrap_pending is not None:
                try:
                    self.after_cancel(self._wrap_pending)
                except tk.TclError:
                    pass
                self._wrap_pending = None
            self._pending_resize_width = width
            if self._resize_batch_after is None:
                try:
                    self._resize_batch_after = self.after(24, self._flush_stage_a_resize)
                except tk.TclError:
                    self._resize_batch_after = None
            coord = get_resize_coordinator(self, create=False)
            if coord is not None:
                coord.schedule_stage_b(("scrollbody", id(self)), self._stage_b_settle)
            return
        self._apply_canvas_width(width)
        self._wrap_labels(event)

    def _show_overlay_bar(self) -> None:
        if self.bar.winfo_manager() != "place":
            self.bar.place(
                relx=1.0,
                rely=0.0,
                relheight=1.0,
                anchor="ne",
                width=self.bar.track_width,
            )
        tk.Misc.tkraise(self.bar)

    def _update_scrollbar(self) -> None:
        ch = self.canvas.winfo_height()
        if ch <= 2 or not self.winfo_viewable():
            return
        content_h = self.content.winfo_reqheight()
        need = content_h > ch
        if need:
            self._show_overlay_bar()
            first, _last = self.canvas.yview()
            max_first = max(0.0, 1.0 - ch / max(1, content_h))
            if first > max_first + 1e-6:
                self.canvas.yview_moveto(max_first)
        else:
            if self.bar.winfo_manager():
                self.bar.place_forget()
            self.canvas.yview_moveto(0)

    def _on_child_destroy(self, widget: tk.Misc) -> None:
        self._bound.discard(widget)
        self._bound_leaves.discard(widget)
        self._tree_wheel_accum.pop(id(widget), None)
        self._wrap_dirty = True

    def _bind_children(self) -> None:
        added_new = False

        def visit(widget: tk.Misc) -> None:
            nonlocal added_new
            if widget in self._bound_leaves:
                return
            if (
                widget is not self
                and widget is not self.canvas
                and widget is not self.content
                and widget is not self.bar
                and getattr(widget, "_scroll_target", None) is None
                and not widget.winfo_manager()
            ):
                return
            if widget not in self._bound:
                widget.bind("<MouseWheel>", self._wheel, add=True)
                if widget not in (self, self.canvas, self.content, self.bar):
                    widget.bind("<FocusIn>", self._reveal_focus, add=True)
                    widget.bind("<Destroy>", lambda _e, w=widget: self._on_child_destroy(w), add=True)
                self._bound.add(widget)
                added_new = True
            children = widget.winfo_children()
            if not children and not isinstance(widget, (tk.Frame, ttk.Frame, ttk.LabelFrame, tk.Canvas)):
                self._bound_leaves.add(widget)
                return
            for child in children:
                visit(child)
        visit(self)
        if added_new:
            self._wrap_dirty = True

    def _schedule_bind_children(self) -> None:
        if self._bind_pending is not None or not self.winfo_exists():
            return
        try:
            self._bind_pending = self.after_idle(self._run_bind_children)
        except tk.TclError:
            self._bind_pending = None

    def _run_bind_children(self) -> None:
        self._bind_pending = None
        if self.winfo_exists():
            self._bind_children()

    def _content_changed(self, event: tk.Event) -> None:
        cur_h = getattr(event, "height", 0)
        if not self._wrapping and cur_h != getattr(self, "_last_content_height", 0):
            self._last_content_height = cur_h
            self._wrap_dirty = True
        if not getattr(self, "_in_resize", False):
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self._update_scrollbar()
        self._schedule_bind_children()

    def _reveal_focus(self, event: tk.Event) -> None:
        content_h = self.content.winfo_height()
        visible = self.canvas.winfo_height()
        if content_h <= visible or visible <= 0:
            return
        widget = event.widget
        if widget in (self, self.canvas, self.content, self.bar):
            return
        try:
            if self.focus_get() is not widget:
                return
            widget_h = widget.winfo_height()
            if widget_h <= 0 or widget_h >= visible:
                return
            top = widget.winfo_rooty() - self.content.winfo_rooty()
        except tk.TclError:
            return
        bottom = top + widget_h
        start = self.canvas.canvasy(0)
        if top < start:
            self.canvas.yview_moveto(max(0.0, (top - 12) / content_h))
        elif bottom > start + visible:
            self.canvas.yview_moveto(min(1.0, (bottom - visible + 12) / content_h))

    def _scroll_canvas_pixels(self, delta: int) -> bool:
        if self.content.winfo_reqheight() <= self.canvas.winfo_height():
            self._wheel_accum = 0.0
            return False
        step = -(delta / 120.0) * (42.0 * dpi_scale(self))
        if step * self._wheel_accum < 0:
            self._wheel_accum = 0.0
        self._wheel_accum += step
        pixels = int(self._wheel_accum)
        if pixels != 0:
            self._wheel_accum -= pixels
            first, last = self.canvas.yview()
            if (pixels < 0 and first <= 0.0001) or (pixels > 0 and last >= 0.9999):
                self._wheel_accum = 0.0
            else:
                self.canvas.yview_scroll(pixels, "units")
                self.bar.wake()
        return True

    def _consume_tree_wheel_steps(self, tree: ttk.Treeview, delta: int) -> int:
        key = id(tree)
        prev = self._tree_wheel_accum.get(key, 0.0)
        if prev * delta < 0:
            prev = 0.0
        accum = prev + float(delta)
        notches = int(accum / 120.0)
        if notches != 0:
            accum -= notches * 120.0
            steps = -notches
        elif abs(delta) >= 60:
            accum = 0.0
            steps = -1 if delta > 0 else 1
        else:
            steps = 0
        if accum == 0.0:
            self._tree_wheel_accum.pop(key, None)
        else:
            self._tree_wheel_accum[key] = accum
        return steps

    def _wheel(self, event: tk.Event) -> str | None:
        widget: tk.Misc | None = getattr(event, "widget", None)
        delta = int(getattr(event, "delta", 0) or 0)
        if delta == 0:
            return None

        if isinstance(widget, (ttk.Combobox, FluentSelect)):
            self._scroll_canvas_pixels(delta)
            return "break"

        target = getattr(widget, "_scroll_target", None)
        cur = target if isinstance(target, tk.Misc) else widget
        while cur is not None and cur is not self.content and cur is not self:
            if isinstance(cur, ttk.Treeview):
                first, last = cur.yview()
                can_up = delta > 0 and first > 0.0001
                can_down = delta < 0 and last < 0.9999
                if can_up or can_down:
                    steps = self._consume_tree_wheel_steps(cur, delta)
                    if steps != 0:
                        cur.yview_scroll(steps, "units")
                        sb = getattr(cur, "_fluent_scrollbar", None)
                        if sb is not None and hasattr(sb, "wake"):
                            sb.wake()
                    return "break"
                self._tree_wheel_accum.pop(id(cur), None)
                break
            cur = getattr(cur, "master", None)

        if self._scroll_canvas_pixels(delta):
            return "break"
        return None

    def fit(self, max_height: int) -> int:
        self.update_idletasks()
        desired = self.content.winfo_reqheight()
        height = min(desired, max_height)
        if desired > height:
            self._show_overlay_bar()
        else:
            if self.bar.winfo_manager():
                self.bar.place_forget()
            self.canvas.yview_moveto(0)
        self.canvas.configure(height=max(2, height))
        return height
