"""Unit tests for FluentSelect and _SelectPopover (API parity, layout, scroll, motion, modal grab, theme)."""
from __future__ import annotations

import sys
import tkinter as tk
from types import SimpleNamespace

import pytest

from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.ui_tk import motion as motion_tk
from token_plan_monitor.ui_tk.tk_containers import ScrollableBody
from token_plan_monitor.ui_tk.tk_scrollbar import FluentScrollbar
from token_plan_monitor.ui_tk.tk_select import FluentSelect

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk GUI")


def test_fluent_select_combobox_api_parity_and_var_sync(tk_root):
    win = tk.Toplevel(tk_root)
    win.geometry("360x180+60+60")
    try:
        var = tk.StringVar(win, "Beta")
        sel = FluentSelect(
            win,
            LIGHT.colors,
            "Microsoft YaHei UI",
            values=("Alpha", "Beta", "Gamma"),
            textvariable=var,
            width=18,
            bg_key="card",
        )
        sel.pack(fill="x", padx=12, pady=12)
        win.update()

        assert sel.cget("values") == ("Alpha", "Beta", "Gamma")
        assert sel["values"] == ("Alpha", "Beta", "Gamma")
        assert sel.cget("state") == "readonly"
        assert sel.cget("width") == 18
        assert sel.current() == 1
        assert sel.get() == "Beta"

        # Programmatic current(idx) updates value & var without firing <<ComboboxSelected>>
        fired: list[str] = []
        sel.bind("<<ComboboxSelected>>", lambda _e: fired.append(sel.get()))
        sel.current(2)
        assert sel.current() == 2
        assert sel.get() == "Gamma"
        assert var.get() == "Gamma"
        assert fired == []

        # Out of range raises TclError like ttk.Combobox
        with pytest.raises(tk.TclError):
            sel.current(99)

        # Two-way textvariable write sync
        var.set("Alpha")
        assert sel.current() == 0
        assert sel.get() == "Alpha"

        # Dynamic values update preserves matching text
        sel.configure(values=("Delta", "Alpha", "Epsilon"))
        assert sel.cget("values") == ("Delta", "Alpha", "Epsilon")
        assert sel.current() == 1

        # Disabled state blocks opening
        sel.configure(state="disabled")
        assert sel.cget("state") == "disabled"
        sel.open_popover()
        assert not sel.is_open
    finally:
        win.destroy()


def test_fluent_select_popover_commit_keyboard_and_escape(tk_root):
    win = tk.Toplevel(tk_root)
    win.geometry("360x200+80+80")
    try:
        motion_tk.set_reduced_motion_override(True)
        parent_escapes: list[str] = []
        win.bind("<Escape>", lambda _e: parent_escapes.append("parent"))

        sel = FluentSelect(
            win,
            LIGHT.colors,
            "Microsoft YaHei UI",
            values=("Option A", "Option B", "Option C"),
            bg_key="surface",
            compact=True,
        )
        sel.current(0)
        sel.pack(fill="x", padx=16, pady=16)
        win.update()

        selected_events: list[tuple[int, str]] = []
        sel.bind("<<ComboboxSelected>>", lambda _e: selected_events.append((sel.current(), sel.get())))

        # Open via keyboard & navigate down -> Return commits Option B
        sel.open_popover()
        win.update()
        assert sel.is_open
        pop = sel._popover
        assert pop is not None
        assert pop._active_idx == 0

        pop._step(1)
        assert pop._active_idx == 1
        res = pop._on_return(SimpleNamespace())
        assert res == "break"
        win.update()
        assert not sel.is_open
        assert sel.current() == 1
        assert sel.get() == "Option B"
        assert selected_events == [(1, "Option B")]

        # Escape closes popover without propagating to parent dialog
        sel.open_popover()
        win.update()
        pop2 = sel._popover
        assert pop2 is not None
        esc_res = pop2._on_escape(SimpleNamespace())
        assert esc_res == "break"
        assert not sel.is_open
        assert parent_escapes == []

        # Type-ahead prefix jump
        sel.open_popover()
        win.update()
        pop3 = sel._popover
        assert pop3 is not None
        # Focus starts at Option B (1); pressing 'o' jumps to Option C (2)
        pop3._on_keypress(SimpleNamespace(char="o"))
        assert pop3._active_idx == 2
        pop3.close(animate=False, restore_focus=False)

        # Outside-dismiss suppresses immediate reopen on trigger press, whereas _commit does not
        sel.open_popover()
        win.update()
        assert sel._popover is not None
        sel._popover.close(animate=False, restore_focus=False, from_outside_dismiss=True)
        assert sel._on_press(SimpleNamespace()) == "break"
        assert not sel.is_open

        sel.open_popover()
        win.update()
        assert sel._popover is not None
        sel._popover._commit(0)
        assert not sel.is_open
        assert sel._on_press(SimpleNamespace()) == "break"
        assert sel.is_open
        sel.close_popover(animate=False)

        # Selected-row z-order: sel_bg_layer < hover_layer < sel_accent_layer < fg_layer
        sel.open_popover()
        win.update()
        pop4 = sel._popover
        assert pop4 is not None and pop4._list_canvas is not None
        pop4._set_active(0, animate=False)
        pop4._apply_hover_pill(1.0, pressed=False)
        order = pop4._list_canvas.find_all()
        tags_in_order = [pop4._list_canvas.gettags(item) for item in order]
        idx_bg = max(i for i, t in enumerate(tags_in_order) if "sel_bg_layer" in t)
        idx_hov = max(i for i, t in enumerate(tags_in_order) if "hover_layer" in t)
        idx_acc = max(i for i, t in enumerate(tags_in_order) if "sel_accent_layer" in t)
        idx_fg = max(i for i, t in enumerate(tags_in_order) if "fg_layer" in t)
        assert idx_bg < idx_hov < idx_acc < idx_fg
        pop4.close(animate=False, restore_focus=False)

        # unbind("<<ComboboxSelected>>") stops unmapped event_generate delivery
        unmapped = FluentSelect(win, LIGHT.colors, "Microsoft YaHei UI", values=("X", "Y"))
        seen_unmapped: list[str] = []
        unmapped.bind("<<ComboboxSelected>>", lambda _e: seen_unmapped.append("hit"))
        unmapped.event_generate("<<ComboboxSelected>>")
        assert seen_unmapped == ["hit"]
        unmapped.unbind("<<ComboboxSelected>>")
        unmapped.event_generate("<<ComboboxSelected>>")
        assert seen_unmapped == ["hit"]
    finally:
        motion_tk.set_reduced_motion_override(None)
        FluentSelect.close_active(animate=False)
        win.destroy()


def test_fluent_select_long_list_scrollbar_flip_and_scrollable_body_wheel(tk_root):
    win = tk.Toplevel(tk_root)
    win.geometry("360x240+80+80")
    try:
        motion_tk.set_reduced_motion_override(True)
        body = ScrollableBody(win, LIGHT.colors)
        body.pack(fill="both", expand=True)

        items = [f"Model-{i:02d} (Long Label Preview)" for i in range(15)]
        sel = FluentSelect(
            body.content,
            LIGHT.colors,
            "Microsoft YaHei UI",
            values=items,
            width=10,
            bg_key="card",
        )
        sel.current(12)
        sel.pack(anchor="w", padx=12, pady=12)
        for i in range(14):
            tk.Label(body.content, text=f"Spacer {i}").pack(pady=8)
        win.update()

        # Closed wheel over FluentSelect inside ScrollableBody scrolls page, NOT select value
        before_y = body.canvas.yview()[0]
        res = body._wheel(SimpleNamespace(widget=sel, delta=-120))
        assert res == "break"
        assert body.canvas.yview()[0] > before_y
        assert sel.current() == 12

        # Open popover -> enables FluentScrollbar for >8 items and expands wider than narrow trigger
        sel.open_popover()
        win.update()
        pop = sel._popover
        assert pop is not None
        assert pop._needs_scroll is True
        assert isinstance(pop._scrollbar, FluentScrollbar)
        assert pop._bounds[2] - pop._bounds[0] > sel.winfo_width()

        # Wheel inside popover scrolls list canvas
        assert pop._list_canvas is not None
        top_before = pop._list_canvas.yview()[0]
        pop._on_wheel(SimpleNamespace(delta=120))
        assert pop._list_canvas.yview()[0] < top_before
        pop.close(animate=False, restore_focus=False)
    finally:
        motion_tk.set_reduced_motion_override(None)
        FluentSelect.close_active(animate=False)
        win.destroy()


def test_fluent_select_modal_grab_deferred_destroy_and_theme(tk_root):
    win = tk.Toplevel(tk_root)
    win.geometry("320x180+100+100")
    try:
        motion_tk.set_reduced_motion_override(False)
        win.grab_set()
        sel = FluentSelect(
            win,
            LIGHT.colors,
            "Microsoft YaHei UI",
            values=("cn-beijing", "cn-shanghai"),
            bg_key="surface",
        )
        sel.current(0)
        sel.pack(fill="x", padx=12, pady=12)
        win.update()

        # Opening popover transfers grab temporarily and restores modal grab on close
        sel.open_popover()
        win.update()
        pop = sel._popover
        assert pop is not None
        assert pop._grab_owned is True
        assert win.grab_current() is pop._window

        pop._commit(1)
        win.update()
        assert sel.current() == 1
        assert win.grab_current() is win

        # Theme switch closes active popover and updates bg without error
        sel.open_popover()
        win.update()
        assert sel.is_open
        sel.set_theme(DARK.colors)
        assert not sel.is_open
        assert sel.cget("bg") == DARK.colors["surface"]

        # No delete("all") churn during hover/chevron animation frames
        deletes: list[object] = []
        sel.delete = lambda *a, **kw: deletes.append(a)  # type: ignore[method-assign]
        sel._on_hover_press_frame(0.5, 0.0)
        sel._on_chevron_frame(180.0)
        assert deletes == []

        # Deferred destroy inside <<ComboboxSelected>> after_idle must not raise TclError
        def _rebuild_on_select(_e):
            win.after_idle(lambda: sel.destroy() if sel.winfo_exists() else None)

        sel.bind("<<ComboboxSelected>>", _rebuild_on_select)
        sel.open_popover()
        win.update()
        assert sel._popover is not None
        sel._popover._commit(0)
        win.update()
        assert not sel.winfo_exists()
    finally:
        motion_tk.set_reduced_motion_override(None)
        FluentSelect.close_active(animate=False)
        if win.winfo_exists():
            with tk.TclError if False else __import__("contextlib").suppress(tk.TclError):
                win.grab_release()
            win.destroy()


def test_fluent_select_selected_value_and_popover_trigger_move(tk_root: tk.Tk) -> None:
    motion_tk.set_reduced_motion_override(True)
    win = tk.Toplevel(tk_root)
    win.geometry("360x220+90+90")
    try:
        host = tk.Frame(win)
        host.pack(fill="x", padx=20, pady=20)
        sel = FluentSelect(host, LIGHT.colors, "Microsoft YaHei UI", values=("Alpha", "Beta", "Gamma"))
        sel.pack(anchor="w")
        win.update()

        # Invalid selection falls back to the default instead of indexing -1.
        assert sel.selected_value() is None
        assert sel.selected_value("fallback") == "fallback"
        sel.current(1)
        assert sel.selected_value() == "Beta"
        assert sel.selected_value(values=("raw-a", "raw-b", "raw-c")) == "raw-b"
        sel.configure(values=())
        assert sel.selected_value("fallback") == "fallback"
        sel.configure(values=("Alpha", "Beta", "Gamma"))
        sel.current(0)
        win.update()

        sel.open_popover()
        win.update()
        pop = sel._popover
        assert pop is not None
        # Stationary trigger keeps the popover alive.
        assert pop._check_poll_alive() is True
        assert pop._trigger_pos is not None

        # Moving the trigger while the parent window stays put closes the popover.
        sel.pack_configure(padx=80)
        win.update_idletasks()
        assert (sel.winfo_rootx(), sel.winfo_rooty()) != pop._trigger_pos
        assert pop._check_poll_alive() is False
        assert pop._closed
        assert not sel.is_open
        assert pop._trigger_pos is None
    finally:
        motion_tk.set_reduced_motion_override(None)
        FluentSelect.close_active(animate=False)
        if win.winfo_exists():
            win.destroy()


def test_scrollable_body_focus_does_not_jump_to_top_on_entry_or_select(tk_root: tk.Tk) -> None:
    from tkinter import ttk

    from token_plan_monitor.ui_tk.tk_widgets import RoundedPanel

    motion_tk.set_reduced_motion_override(True)
    win = tk.Toplevel(tk_root)
    win.geometry("380x260+80+80")
    try:
        hdr = ttk.Button(win, text="Header")
        hdr.pack(anchor="w", padx=8, pady=6)
        body = ScrollableBody(win, LIGHT.colors)
        body.pack(fill="both", expand=True)

        p1 = RoundedPanel(body.content, radius=12, fill=LIGHT.colors["card"], background=LIGHT.colors["surface"])
        p1.pack(fill="x", padx=10, pady=6)
        e1 = ttk.Entry(p1.content)
        e1.pack(fill="x", pady=6)
        for i in range(6):
            ttk.Label(p1.content, text=f"Spacer 1-{i}").pack(anchor="w", pady=12)

        p2 = RoundedPanel(body.content, radius=12, fill=LIGHT.colors["card"], background=LIGHT.colors["surface"])
        p2.pack(fill="x", padx=10, pady=6)
        e2 = ttk.Entry(p2.content)
        e2.pack(fill="x", pady=6)
        sel = FluentSelect(
            p2.content, LIGHT.colors, "Microsoft YaHei UI",
            values=["Alpha", "Beta", "Gamma"], state="readonly", bg_key="card",
        )
        sel.pack(fill="x", pady=6)
        for i in range(6):
            ttk.Label(p2.content, text=f"Spacer 2-{i}").pack(anchor="w", pady=12)

        win.update()
        body.canvas.yview_moveto(0.5)
        win.update()
        scrolled_top = body.canvas.yview()[0]
        assert scrolled_top > 0.3

        # Focusing a visible Entry from outside ScrollableBody must not snap to top
        hdr.focus_force()
        win.update()
        e2.focus_set()
        win.update()
        assert body.canvas.yview()[0] >= scrolled_top - 0.05

        # Moving focus between panels must not overshoot upward
        e1.focus_set()
        win.update()
        body.canvas.yview_moveto(0.5)
        win.update()
        mid_top = body.canvas.yview()[0]
        e2.focus_set()
        win.update()
        assert abs(body.canvas.yview()[0] - mid_top) < 0.05

        # Opening and committing FluentSelect popover must not jump viewport to top
        sel.open_popover()
        win.update()
        assert sel._popover is not None
        sel._popover._commit(1)
        win.update()
        assert sel.current() == 1
        assert abs(body.canvas.yview()[0] - mid_top) < 0.05

        # Focusing a genuinely off-screen Entry above viewport still reveals it
        e1.focus_set()
        win.update()
        assert body.canvas.yview()[0] < mid_top
    finally:
        motion_tk.set_reduced_motion_override(None)
        FluentSelect.close_active(animate=False)
        if win.winfo_exists():
            win.destroy()
