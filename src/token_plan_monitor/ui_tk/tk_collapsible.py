"""Unified collapsible section primitive for Windows Tk settings pages."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

from .tk_containers import ScrollableBody
from .tk_widgets import HairlineSeam
from .win32_effects import freeze_widget_redraw

_PILL = {"info": ("status_info_tint", "#E7F1FF", "status_info_text", "#0056B3"), "warning": ("status_warning_tint", "#FFF3E2", "status_warning_text", "#964A00")}


class CollapsibleSection(tk.Frame):
    """Pre-built disclosure section toggling visibility via grid/grid_remove only."""

    def __init__(
        self, parent: tk.Misc, colors: Mapping[str, str], font_family: str, title: str, *,
        summary: str = "", summary_tone: str = "default", expanded: bool = False,
        section_key: str | None = None, state_store: dict[str, bool] | None = None,
        scroll_body: Any = None, bg_key: str = "card",
        px: Callable[[int], int] | None = None, on_toggle: Callable[[bool], None] | None = None,
    ) -> None:
        self._colors, self._bg_key, self._px = colors, bg_key, px or (lambda n: n)
        self._section_key, self._state_store, self._scroll_body, self._on_toggle = section_key, state_store, scroll_body, on_toggle
        self._summary_text, self._summary_tone, self._hovered = summary, summary_tone, False
        self._expanded = bool(state_store[section_key]) if (state_store is not None and section_key in state_store) else bool(expanded)
        bg = str(colors.get(bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
        super().__init__(parent, bg=bg, highlightthickness=0, borderwidth=0)
        self.columnconfigure(0, weight=1)
        self._seam = HairlineSeam(self, colors)
        self._seam.grid(row=0, column=0, sticky="ew", pady=(self._px(6), self._px(2)))
        self.header = tk.Frame(self, bg=bg, cursor="hand2", takefocus=True, highlightthickness=1, highlightbackground=bg, highlightcolor=colors.get("focus", colors.get("accent", "#007AFF")), borderwidth=0)
        self.header.grid(row=1, column=0, sticky="ew")
        self.header.columnconfigure(1, weight=1)
        self.header.rowconfigure(0, weight=1, minsize=max(28, self._px(32)))
        self._arrow_lbl = tk.Label(self.header, text="▾" if self._expanded else "▸", bg=bg, fg=colors.get("muted", "#5E6675"), font=(font_family, 9), cursor="hand2")
        self._title_lbl = tk.Label(self.header, text=title, bg=bg, fg=colors.get("text", "#14171F"), font=(font_family, 10, "bold"), cursor="hand2")
        self._summary_lbl = tk.Label(self.header, text=summary, bg=bg, fg=colors.get("muted", "#5E6675"), font=(font_family, 8), cursor="hand2")
        self._arrow_lbl.grid(row=0, column=0, sticky="w", padx=(self._px(6), self._px(5)))
        self._title_lbl.grid(row=0, column=1, sticky="w")
        self._summary_lbl.grid(row=0, column=2, sticky="e", padx=(self._px(8), self._px(6)))
        for w in (self.header, self._arrow_lbl, self._title_lbl, self._summary_lbl):
            w.bind("<Button-1>", self.toggle)
            w.bind("<Enter>", lambda _e: self._set_hover(True))
            w.bind("<Leave>", lambda _e: self._set_hover(False))
        self.header.bind("<space>", self.toggle)
        self.header.bind("<Return>", self.toggle)
        self._body_wrap = tk.Frame(self, bg=bg, highlightthickness=0, borderwidth=0)
        self._body_wrap.grid(row=2, column=0, sticky="ew", padx=(self._px(12), 0), pady=(self._px(4), self._px(4)))
        self._body_wrap.columnconfigure(1, weight=1)
        self._guide_rail = tk.Frame(self._body_wrap, width=max(2, self._px(2)), bg=colors.get("border_subtle", colors.get("border", "#E3E7EF")), highlightthickness=0, borderwidth=0)
        self._guide_rail.grid(row=0, column=0, sticky="ns", padx=(0, self._px(10)), pady=(self._px(2), self._px(2)))
        self.body = ttk.Frame(self._body_wrap, style="Card.TFrame")
        self.body.grid(row=0, column=1, sticky="nsew")
        self.body.columnconfigure(0, weight=1)
        if not self._expanded:
            self._body_wrap.grid_remove()
        self._sync_summary()

    @property
    def expanded(self) -> bool: return self._expanded  # noqa: E701
    def expand(self) -> None: self.set_expanded(True)  # noqa: E701
    def collapse(self) -> None: self.set_expanded(False)  # noqa: E701
    def toggle(self, _event: Any = None) -> str: self.set_expanded(not self._expanded); return "break"  # noqa: E701,E702
    def set_summary(self, text: str, *, tone: str = "default") -> None: self._summary_text, self._summary_tone = text, tone; self._sync_summary()  # noqa: E701,E702

    def _set_hover(self, hovered: bool) -> None:
        self._hovered = hovered
        base = str(self._colors.get(self._bg_key) or self._colors.get("card") or self._colors.get("surface") or "#ffffff")
        bg = self._colors.get("hover", base) if hovered else base
        for w in (self.header, self._arrow_lbl, self._title_lbl):
            w.configure(bg=bg)
        self.header.configure(highlightbackground=bg)
        if self._summary_tone not in _PILL:
            self._summary_lbl.configure(bg=bg)

    def _sync_summary(self) -> None:
        if self._expanded or not self._summary_text:
            self._summary_lbl.grid_remove()
            return
        self._summary_lbl.grid()
        c = self._colors
        if self._summary_tone in _PILL:
            bk, bd, fk, fd = _PILL[self._summary_tone]
            self._summary_lbl.configure(text=self._summary_text, bg=c.get(bk, bd), fg=c.get(fk, fd), padx=self._px(7), pady=self._px(1))
            return
        base = str(c.get(self._bg_key) or c.get("card") or c.get("surface") or "#ffffff")
        self._summary_lbl.configure(text=self._summary_text, bg=c.get("hover", base) if self._hovered else base, fg=c.get("muted", "#5E6675"), padx=0, pady=0)

    def set_expanded(self, value: bool) -> None:
        target = bool(value)
        if target == self._expanded:
            return
        if self._scroll_body is None:
            cur: Any = self.master
            while cur is not None and not isinstance(cur, ScrollableBody):
                cur = getattr(cur, "master", None)
            self._scroll_body = cur
        sb = self._scroll_body
        with freeze_widget_redraw(sb):
            self._expanded = target
            if self._state_store is not None and self._section_key is not None: self._state_store[self._section_key] = target  # noqa: E701
            self._arrow_lbl.configure(text="▾" if target else "▸")
            self._body_wrap.grid() if target else self._body_wrap.grid_remove()
            self._sync_summary()
        if sb is not None:
            sb._wrap_dirty = True
            if hasattr(sb, "_content_changed"): sb._content_changed(SimpleNamespace(height=-1))  # noqa: E701
            if hasattr(sb, "_schedule_bind_children"): sb._schedule_bind_children()  # noqa: E701
        if self._on_toggle is not None: self._on_toggle(target)  # noqa: E701

    def register_fields(self, dialog: Any, *keys: str) -> None:
        mapping = getattr(dialog, "_field_sections", None) or {}
        dialog._field_sections = mapping
        mapping.update(dict.fromkeys(keys, self))

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors, bg = colors, str(colors.get(self._bg_key) or colors.get("card") or colors.get("surface") or "#ffffff")
        self.configure(bg=bg); self._body_wrap.configure(bg=bg); self._seam.set_theme(colors)  # noqa: E702
        self.header.configure(highlightcolor=colors.get("focus", colors.get("accent", "#007AFF")))
        self._arrow_lbl.configure(fg=colors.get("muted", "#5E6675")); self._title_lbl.configure(fg=colors.get("text", "#14171F"))  # noqa: E702
        self._guide_rail.configure(bg=colors.get("border_subtle", colors.get("border", "#E3E7EF")))
        self._set_hover(self._hovered); self._sync_summary()  # noqa: E702
