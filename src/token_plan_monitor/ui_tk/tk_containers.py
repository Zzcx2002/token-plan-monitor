"""Segmented bar, tooltip, and scrollable body Canvas containers for Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
import weakref
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .tk_surfaces import pill_photo
from .win32_display import dpi_scale, hide_from_taskbar
from .win32_effects import apply_window_effects, set_rounded_region


class SegmentedBar(tk.Canvas):
    """macOS-style segmented pill control with sliding thumb and keyboard nav."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        items: Sequence[tuple[str, str]],
        *,
        selected_key: str | None = None,
        on_select: Callable[[str], None] | None = None,
        variant: str = "compact",
        bg_key: str = "surface",
        variable: tk.StringVar | None = None,
        width: int | None = None,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.items = tuple(items)
        self.on_select = on_select
        self._variant = variant
        self._bg_key = bg_key
        self._variable = variable
        self._logical_height = 32 if variant == "nav" else 28
        font_size = 10 if variant == "nav" else 9
        self._font = tkfont.Font(root=master, family=font_family, size=font_size, weight="bold")
        self._hover_idx: int | None = None
        self._trough_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._trough_cache_key: tuple[Any, ...] | None = None
        self._thumb_cache_key: tuple[Any, ...] | None = None
        self._trough_item: int | None = None
        self._thumb_item: int | None = None
        self._label_items: list[int] = []
        self._segments: list[tuple[str, float, float]] = []

        keys = [k for k, _ in self.items]
        init_key = selected_key if selected_key in keys else (variable.get() if variable and variable.get() in keys else (keys[0] if keys else ""))
        self._selected_idx = keys.index(init_key) if init_key in keys else 0

        pad_x = 14 if variant == "nav" else 11
        max_label = max((self._font.measure(lbl) for _, lbl in self.items), default=40)
        seg_w = max(round((54 if variant == "compact" else 68) * self.scale), max_label + round(2 * pad_x * self.scale))
        total_w = round(width * self.scale) if width is not None else (seg_w * max(1, len(self.items)) + round(6 * self.scale))
        total_h = round(self._logical_height * self.scale)
        self._total_w = total_w
        self._total_h = total_h

        super().__init__(
            master,
            width=total_w,
            height=total_h,
            bg=colors.get(bg_key, colors["surface"]),
            highlightthickness=0,
            borderwidth=0,
            takefocus=1,
            cursor="hand2",
        )
        self._thumb_pos = float(self._selected_idx)
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_FAST, easing=motion_tk.ease_enter,
            initial=self._thumb_pos,
        )
        self._trace_id: str | None = None
        if variable is not None:
            self._trace_id = variable.trace_add("write", self._on_var_write)
        self.bind("<Destroy>", self._on_destroy, add=True)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._variable is not None and self._trace_id is not None:
            try:
                self._variable.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def _on_var_write(self, *_args: Any) -> None:
        if self._variable is None or not self.winfo_exists():
            return
        val = self._variable.get()
        for idx, (k, _) in enumerate(self.items):
            if k == val and idx != self._selected_idx:
                self._selected_idx = idx
                self._animator.animate_to(float(idx))
                break

    def set_selected(self, key: str, *, animate: bool = True) -> None:
        for idx, (k, _) in enumerate(self.items):
            if k == key:
                if idx != self._selected_idx:
                    self._selected_idx = idx
                    if self._variable is not None and self._variable.get() != key:
                        self._variable.set(key)
                    if animate:
                        self._animator.animate_to(float(idx))
                    else:
                        self._animator.snap(float(idx))
                return

    def invoke_key(self, key: str) -> None:
        """Programmatically select and fire callback (useful for keyboard/test parity)."""
        self.set_selected(key, animate=False)
        if self.on_select is not None:
            self.on_select(key)

    def _step(self, delta: int) -> str:
        if not self.items:
            return "break"
        nxt = max(0, min(len(self.items) - 1, self._selected_idx + delta))
        if nxt != self._selected_idx:
            self._select_index(nxt)
        return "break"

    def _select_index(self, idx: int) -> None:
        if not (0 <= idx < len(self.items)):
            return
        key = self.items[idx][0]
        if idx != self._selected_idx:
            self._selected_idx = idx
            if self._variable is not None and self._variable.get() != key:
                self._variable.set(key)
            if self.on_select is not None:
                self.on_select(key)
            if self.winfo_exists():
                self._animator.animate_to(float(idx))

    def _on_click(self, event: tk.Event) -> str:
        self.focus_set()
        for idx, (_key, x1, x2) in enumerate(self._segments):
            if x1 <= event.x <= x2:
                self._select_index(idx)
                break
        return "break"

    def _on_motion(self, event: tk.Event) -> None:
        hovered = None
        for idx, (_key, x1, x2) in enumerate(self._segments):
            if x1 <= event.x <= x2:
                hovered = idx
                break
        if hovered != self._hover_idx:
            self._hover_idx = hovered
            self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self._draw()

    def _on_anim_frame(self, pos: float) -> None:
        self._thumb_pos = pos
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors.get(self._bg_key, colors["surface"]))
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c, s = self.colors, self.scale
        w, h = self._total_w, self._total_h
        n = max(1, len(self.items))
        pad = round(3 * s)
        bg = c.get(self._bg_key, c["surface"])
        focused = False
        try:
            focused = str(self.focus_get()) == str(self)
        except tk.TclError:
            pass
        outline = c["focus"] if focused else None
        radius = round((10 if self._variant == "nav" else 8) * s)
        trough_fill = c.get("well_inset", c["trough"]) if self._bg_key == "card" else c["trough"]
        trough_key = (w, h, trough_fill, outline, bg, radius)
        if trough_key != self._trough_cache_key or self._trough_photo is None:
            self._trough_photo = pill_photo(
                w, h, fill=trough_fill, outline=outline, background=bg, radius=radius, master=self,
            )
            self._trough_cache_key = trough_key

        seg_w = (w - 2 * pad) / n
        thumb_w = max(8, round(seg_w))
        thumb_h = max(8, h - 2 * pad)
        thumb_r = max(4, radius - pad)
        thumb_key = (thumb_w, thumb_h, c["card"], None, thumb_r)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            self._thumb_photo = pill_photo(
                thumb_w, thumb_h, fill=c["card"], outline=None, background=None, radius=thumb_r, master=self,
            )
            self._thumb_cache_key = thumb_key

        tx = pad + self._thumb_pos * seg_w
        if self._trough_item is None or self._thumb_item is None or len(self._label_items) != len(self.items):
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._thumb_item = self.create_image(tx, pad, image=self._thumb_photo, anchor="nw")
            self._segments = []
            self._label_items = []
            for idx, (key, label) in enumerate(self.items):
                x1 = pad + idx * seg_w
                x2 = x1 + seg_w
                self._segments.append((key, x1, x2))
                fg = c["text"] if (idx == self._selected_idx or idx == self._hover_idx) else c["muted"]
                self._label_items.append(
                    self.create_text((x1 + x2) / 2, h / 2, text=label, font=self._font, fill=fg, anchor="center")
                )
            return

        self.itemconfigure(self._trough_item, image=self._trough_photo)
        self.itemconfigure(self._thumb_item, image=self._thumb_photo)
        self.coords(self._thumb_item, tx, pad)
        for idx, item_id in enumerate(self._label_items):
            fg = c["text"] if (idx == self._selected_idx or idx == self._hover_idx) else c["muted"]
            self.itemconfigure(item_id, fill=fg)


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, colors: Callable[[],Mapping[str,str]]):
        self.widget,self.text,self.colors=widget,text,colors
        self.window=None
        self.pending=None
        widget.bind("<Enter>",self._enter,add=True)
        widget.bind("<Leave>",self.hide,add=True)
        widget.bind("<ButtonPress>",self.hide,add=True)
        widget.bind("<Destroy>",self.hide,add=True)

    def _enter(self, event: tk.Event) -> None:
        self.hide()
        self.pending=self.widget.after(450,self._show)

    def _show(self) -> None:
        self.pending=None
        try:
            if not self.widget.winfo_exists():
                return
        except tk.TclError:
            return
        c=self.colors()
        self.window=tk.Toplevel(self.widget)
        self.window.withdraw()
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.attributes("-topmost",True)
        self.window.configure(background=c["card"])
        holder = tk.Frame(
            self.window, bg=c["card"],
            highlightbackground=c.get("border_subtle", c["border"]), highlightthickness=1, borderwidth=0,
        )
        holder.pack(fill="both", expand=True)
        tk.Label(holder,text=self.text,bg=c["card"],fg=c["text"],padx=10,pady=6).pack()
        self.window.update_idletasks()
        self.window.geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty()+self.widget.winfo_height()+6}")
        self.window.deiconify()
        apply_window_effects(self.window, c["surface"], glass=False)
        set_rounded_region(self.window, 8)

    def hide(self, event: tk.Event | None = None) -> None:
        if self.pending:
            try:
                self.widget.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending=None
        if self.window:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window=None


class ScrollableBody(tk.Frame):
    """Only the body scrolls; window actions are packed separately."""
    def __init__(self,master:tk.Misc,colors:Mapping[str,str]):
        super().__init__(master,bg=colors["surface"])
        self.canvas=tk.Canvas(self,bg=colors["surface"],highlightthickness=0,height=1)
        self.bar=ttk.Scrollbar(self,orient="vertical",command=self.canvas.yview)
        self.canvas.pack(side="left",fill="both",expand=True)
        self.content=ttk.Frame(self.canvas,padding=round(16*dpi_scale(master)))
        self.item=self.canvas.create_window(0,0,window=self.content,anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>",self._resize)
        self.content.bind("<Configure>",self._content_changed)
        self._wrap_pending=None
        self._bound: weakref.WeakSet[tk.Misc] = weakref.WeakSet()
        self.content.bind("<Configure>",self._wrap_labels,add=True)
        self.bind("<Destroy>",self._cancel_wrap,add=True)

    def _cancel_wrap(self,event:tk.Event) -> None:
        if event.widget==self and self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
            self._wrap_pending=None

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["surface"])
        self.canvas.configure(bg=colors["surface"])

    def flush_wrap(self) -> None:
        if self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
            self._wrap_pending = None
        self._apply_wrap()
        self._bind_children()

    def _wrap_labels(self,event:tk.Event) -> None:
        if self._wrap_pending is None:
            self._wrap_pending=self.after_idle(self._apply_wrap)

    def _apply_wrap(self) -> None:
        self._wrap_pending=None
        if not self.winfo_exists():
            return
        def visit(parent:tk.Misc) -> None:
            for child in parent.winfo_children():
                if not child.winfo_manager():
                    continue
                if (isinstance(child, (tk.Label, ttk.Label)) and getattr(child, "_wrap_to_parent", True)
                        and float(child.cget("wraplength") or 0) > 0):
                    if child.master.winfo_width()<100:
                        continue
                    inset=64 if child.master==self.content else 24
                    available=max(40,child.master.winfo_width()-round(inset*dpi_scale(self)))
                    grid_info=child.grid_info()
                    allocated=child.winfo_width()
                    sticky=str(grid_info.get("sticky",""))
                    if allocated>1 and "e" in sticky and "w" in sticky:
                        available=min(available,allocated)
                    if int(float(child.cget("wraplength")))!=available:
                        child.configure(wraplength=available)
                visit(child)
        visit(self.content)

    def _resize(self,event:tk.Event) -> None:
        self.canvas.itemconfigure(self.item,width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()

    def _update_scrollbar(self) -> None:
        ch = self.canvas.winfo_height()
        if ch <= 2 or not self.winfo_viewable():
            return
        need = self.content.winfo_reqheight() > ch
        if need:
            if not self.bar.winfo_manager():
                self.bar.pack(side="right", fill="y")
        else:
            if self.bar.winfo_manager():
                self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _bind_children(self) -> None:
        def visit(widget:tk.Misc) -> None:
            if widget is not self and widget is not self.canvas and widget is not self.content and not widget.winfo_manager():
                return
            if widget not in self._bound:
                widget.bind("<MouseWheel>",self._wheel,add=True)
                widget.bind("<FocusIn>",self._reveal_focus,add=True)
                self._bound.add(widget)
            for child in widget.winfo_children():
                visit(child)
        visit(self)

    def _content_changed(self,event:tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()
        self._bind_children()

    def _reveal_focus(self,event:tk.Event) -> None:
        if self.content.winfo_height()<=self.canvas.winfo_height():
            return
        y=event.widget.winfo_rooty()-self.canvas.winfo_rooty()
        bottom=y+event.widget.winfo_height()
        visible=self.canvas.winfo_height()
        start=self.canvas.canvasy(0)
        if y<0:
            self.canvas.yview_moveto(max(0,(start+y-12)/self.content.winfo_height()))
        elif bottom>visible:
            self.canvas.yview_moveto((start+bottom-visible+12)/self.content.winfo_height())

    def _wheel(self,event:tk.Event) -> str | None:
        if self.content.winfo_reqheight()>self.canvas.winfo_height():
            self.canvas.yview_scroll(-(int(event.delta/120) or (1 if event.delta>0 else -1)),"units")
            return "break"
        return None

    def fit(self,max_height:int) -> int:
        self.update_idletasks()
        desired=self.content.winfo_reqheight()
        height=min(desired,max_height)
        if desired>height:
            self.bar.pack(side="right",fill="y")
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)
        self.canvas.configure(height=max(1,height))
        return height
