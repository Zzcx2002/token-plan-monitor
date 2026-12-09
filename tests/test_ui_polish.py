"""Unit tests for Windows Fluent scrollbar, hover/overlay motion, typography, and layout polish."""
from __future__ import annotations

import gc
import sys
import tkinter as tk
import tkinter.font as tkfont
from datetime import UTC, datetime
from tkinter import ttk
from types import SimpleNamespace

import pytest

from token_plan_monitor.core.appearance import (
    DARK,
    LIGHT,
    installed_mono_font,
    installed_numeric_font,
)


@pytest.fixture(scope="module")
def tk_root():
    if sys.platform != "win32":
        pytest.skip("Windows Tk GUI")
    root = tk.Tk()
    root.withdraw()
    try:
        yield root
    finally:
        gc.collect()
        root.destroy()
        gc.collect()


def test_installed_numeric_and_mono_font_selection():
    assert installed_numeric_font(("Segoe UI", "Segoe UI Variable Text", "Microsoft YaHei UI")) == "Segoe UI"
    assert installed_numeric_font(("SF Pro Text", "Segoe UI")) == "SF Pro Text"
    assert installed_numeric_font(()) == "Segoe UI"

    assert installed_mono_font(("Consolas", "Cascadia Mono", "Courier New")) == "Cascadia Mono"
    assert installed_mono_font(("Consolas", "Courier New")) == "Consolas"
    assert installed_mono_font(()) == "Consolas"


def test_numeric_font_has_tabular_digits_on_windows(tk_root):
    numeric = installed_numeric_font(tkfont.families(tk_root))
    font = tkfont.Font(root=tk_root, family=numeric, size=14, weight="bold")
    assert font.measure("111111") == font.measure("888888")


def test_hover_press_driver_and_fade_in_overlay(tk_root):
    from token_plan_monitor.ui_tk import motion as motion_tk

    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        motion_tk.set_reduced_motion_override(False)
        canvas = tk.Canvas(host, width=40, height=40)
        canvas.pack()
        seen: list[tuple[float, float]] = []
        driver = motion_tk.HoverPressDriver(canvas, lambda h, p: seen.append((h, p)))

        # Press feedback must commit at 0ms synchronously.
        driver.set_pressed(True)
        assert driver.press == 1.0
        assert seen[-1][1] == 1.0

        # Rapid hover retargeting and release.
        driver.set_hover(True)
        driver.set_hover(False)
        driver.set_pressed(False)
        driver.snap(0.0, 0.0)
        assert (driver.hover, driver.press) == (0.0, 0.0)

        # Reduced motion snaps hover immediately without running timers.
        motion_tk.set_reduced_motion_override(True)
        driver.set_hover(True)
        assert driver.hover == 1.0
        assert not driver._hover_anim.is_running

        # Overlay fade-in preserves overrideredirect window, reuses _motion_fade_anim, and snaps under reduced motion.
        overlay = tk.Toplevel(tk_root)
        overlay.overrideredirect(True)
        overlay.geometry("120x60+80+80")
        overlay.update_idletasks()
        motion_tk.fade_in_overlay(overlay, duration_ms=100, offset_y=4, target_x=80, target_y=80)
        first_anim = overlay._motion_fade_anim
        motion_tk.fade_in_overlay(overlay, duration_ms=100, offset_y=4, target_x=80, target_y=80)
        assert overlay._motion_fade_anim is first_anim
        assert float(overlay.attributes("-alpha")) == pytest.approx(1.0)
        motion_tk.cancel_window_fade(overlay)
        overlay.destroy()

        # PulseDriver stays active across transient suppress_transitions (e.g. live theme switch).
        motion_tk.set_reduced_motion_override(False)
        pulse = motion_tk.PulseDriver(canvas, lambda _p: None)
        with motion_tk.suppress_transitions():
            pulse.set_active(True)
            assert pulse.active
        assert pulse.active
        pulse.set_active(False)

        # Fallback Vertical.TScrollbar uses a .thumb tail so ttk recognizes thumb & trough.
        from token_plan_monitor.ui_tk.tk_ttk_styles import configure_scrollbars

        style = ttk.Style(tk_root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        configure_scrollbars(style, LIGHT)
        layout_str = str(style.layout("Vertical.TScrollbar"))
        assert ".thumb" in layout_str and ".vthumb" not in layout_str
    finally:
        motion_tk.set_reduced_motion_override(None)
        host.destroy()


def test_fluent_scrollbar_protocol_drag_theme_and_reduced_motion(tk_root):
    from token_plan_monitor.ui_tk import motion as motion_tk
    from token_plan_monitor.ui_tk.tk_scrollbar import FluentScrollbar

    win = tk.Toplevel(tk_root)
    win.geometry("200x200+60+60")
    try:
        motion_tk.set_reduced_motion_override(True)
        commands: list[tuple[object, ...]] = []
        bar = FluentScrollbar(
            win,
            LIGHT.colors,
            command=lambda *args: commands.append(args),
            bg_key="surface",
            overlay=False,
            auto_hide=True,
        )
        win.update()
        # Non-overflow keeps auto_hide bar unmapped.
        bar.set(0.0, 1.0)
        assert not bar.is_scrollable
        assert not bar.winfo_manager()

        # Overflow maps bar and draws thumb.
        bar.set(0.0, 0.4)
        win.update()
        assert bar.is_scrollable
        assert bar.winfo_manager() == "pack"

        # Hover expands and drag invokes moveto.
        bar._on_enter(SimpleNamespace())
        assert bar._hovered
        y1, y2 = bar._thumb_rect
        assert y2 > y1
        bar._on_press(SimpleNamespace(y=(y1 + y2) / 2))
        bar._on_drag(SimpleNamespace(y=(y1 + y2) / 2 + 40))
        bar._on_release(SimpleNamespace(x=4, y=(y1 + y2) / 2 + 40))
        assert any(cmd[0] == "moveto" for cmd in commands)

        # Track click outside thumb jumps via moveto.
        commands.clear()
        bar._on_press(SimpleNamespace(y=bar.winfo_height() - 4))
        bar._on_release(SimpleNamespace(x=4, y=bar.winfo_height() - 4))
        assert any(cmd[0] == "moveto" for cmd in commands)

        # Theme switching updates background and preserves state.
        bar.set_theme(DARK.colors)
        assert bar.cget("bg") == DARK.colors["surface"]

        # Returning to full range hides non-overlay bar.
        bar.set(0.0, 1.0)
        assert not bar.winfo_manager()
    finally:
        motion_tk.set_reduced_motion_override(None)
        win.destroy()


def test_scrollable_body_overlay_wheel_and_nested_treeview(tk_root):
    from token_plan_monitor.ui_tk import motion as motion_tk
    from token_plan_monitor.ui_tk.tk_containers import ScrollableBody
    from token_plan_monitor.ui_tk.tk_scrollbar import FluentScrollbar

    win = tk.Toplevel(tk_root)
    win.geometry("320x220+60+60")
    try:
        motion_tk.set_reduced_motion_override(True)
        body = ScrollableBody(win, LIGHT.colors)
        body.pack(fill="both", expand=True)
        assert isinstance(body.bar, FluentScrollbar)

        # Initially empty -> fits without scrollbar.
        win.update()
        w_without_bar = body.canvas.winfo_width()
        assert not body.bar.winfo_ismapped()

        # Add overflowing content + a nested scrollable Treeview.
        for i in range(12):
            ttk.Label(body.content, text=f"Row {i}").pack(anchor="w", pady=6)
        tree = ttk.Treeview(body.content, columns=("v",), show="headings", height=3)
        tree.heading("v", text="Val")
        for i in range(15):
            tree.insert("", "end", values=(f"item-{i}",))
        tree.pack(fill="x", pady=6)
        win.update()

        # Overlay bar must be mapped without shrinking canvas width.
        assert body.bar.winfo_ismapped()
        assert body.canvas.winfo_width() == w_without_bar

        # Precision touchpad small delta accumulates smoothly.
        assert body.canvas.yview()[0] == pytest.approx(0.0)
        body._wheel(SimpleNamespace(widget=body.canvas, delta=-30))
        win.update_idletasks()
        assert body.canvas.yview()[0] > 0.0

        # Wheel over nested scrollable Treeview scrolls the Treeview, not outer canvas.
        outer_before = body.canvas.yview()[0]
        tree_before = tree.yview()[0]
        res = body._wheel(SimpleNamespace(widget=tree, delta=-120))
        win.update_idletasks()
        assert res == "break"
        assert tree.yview()[0] > tree_before
        assert body.canvas.yview()[0] == pytest.approx(outer_before)

        # Theme update propagates to overlay scrollbar.
        body.set_theme(DARK.colors)
        assert body.bar.cget("bg") == DARK.colors["surface"]
    finally:
        motion_tk.set_reduced_motion_override(None)
        win.destroy()


def test_segmented_bar_proportional_rounded_panel_progress_and_chrome_buttons(tk_root):
    from token_plan_monitor.ui_tk import motion as motion_tk
    from token_plan_monitor.ui_tk.tk_containers import SegmentedBar
    from token_plan_monitor.ui_tk.tk_icons import chevron_image
    from token_plan_monitor.ui_tk.tk_widgets import RoundedPanel, RoundedProgress
    from token_plan_monitor.ui_tk.window_chrome import ChromeButton, ThemeIconButton

    win = tk.Toplevel(tk_root)
    win.geometry("620x240+60+60")
    try:
        motion_tk.set_reduced_motion_override(False)
        items = (("a", "账号"), ("m", "按量"), ("p", "偏好"), ("g", "Agent 监控"), ("c", "Claude Code"))
        prop = SegmentedBar(win, LIGHT.colors, "Microsoft YaHei UI", items, proportional=True)
        equal = SegmentedBar(win, LIGHT.colors, "Microsoft YaHei UI", items, proportional=False)
        assert prop._total_w < equal._total_w
        assert str(prop.itemcget(prop._label_items[0], "font")) == str(prop._font)
        assert str(prop.itemcget(prop._label_items[1], "font")) == str(prop._font_normal)

        # RoundedPanel symmetric content padding (no ipadx/ipady bottom skew).
        card = RoundedPanel(win, radius=14, fill=LIGHT.colors["card"], background=LIGHT.colors["surface"], padding=(12, 10))
        well = RoundedPanel(win, radius=8, fill=LIGHT.colors["well_inset"], background=LIGHT.colors["surface"], fill_key="well_inset", shadow=False, padding=(12, 10))
        assert int(card.content.pack_info()["ipadx"]) == 0
        assert int(card.content.pack_info()["ipady"]) == 0
        assert int(well.content.pack_info()["padx"]) < int(card.content.pack_info()["padx"])

        # RoundedProgress commits true model value immediately even while animating.
        prog = RoundedProgress(win, background=LIGHT.colors["card"], trough=LIGHT.colors["trough"])
        prog.pack(fill="x")
        win.update()
        prog.set(80.0, LIGHT.colors["accent"])
        prog.set(25.0, LIGHT.colors["warning"])
        assert prog.value == pytest.approx(25.0)

        # ChromeButton & ThemeIconButton update canvas items in-place during motion frames.
        cbtn = ChromeButton(win, "close", lambda: None, LIGHT.colors)
        tbtn = ThemeIconButton(win, lambda: None, LIGHT.colors, mode="light")
        cbtn.pack(side="left")
        tbtn.pack(side="left")
        win.update()
        c_deletes: list[object] = []
        t_deletes: list[object] = []
        cbtn.delete = lambda *a, **kw: c_deletes.append(a)  # type: ignore[method-assign]
        tbtn.delete = lambda *a, **kw: t_deletes.append(a)  # type: ignore[method-assign]
        cbtn._on_motion_frame(0.5, 0.0)
        cbtn._on_motion_frame(1.0, 1.0)
        tbtn._on_motion_frame(0.5, 0.0)
        tbtn._on_motion_frame(1.0, 1.0)
        assert c_deletes == []
        assert t_deletes == []

        # Quantized chevron rotation generates distinct frames for 0 and 90 degrees.
        img0 = chevron_image("right", 14, LIGHT.colors["text"], angle_deg=0.0)
        img45 = chevron_image("right", 14, LIGHT.colors["text"], angle_deg=45.0)
        img90 = chevron_image("right", 14, LIGHT.colors["text"], angle_deg=90.0)
        assert img0.size == img45.size == img90.size == (14, 14)
        assert img0.tobytes() != img90.tobytes()
    finally:
        motion_tk.set_reduced_motion_override(None)
        win.destroy()


def test_history_tables_use_fluent_scrollbar_and_comfortable_rowheight(tk_root):
    from token_plan_monitor.ui_tk.history_metered import build_metered_table
    from token_plan_monitor.ui_tk.history_table import build_plan_table, configure_treeview_style
    from token_plan_monitor.ui_tk.tk_scrollbar import FluentScrollbar

    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        app = SimpleNamespace(
            root=tk_root,
            colors=LIGHT.colors,
            font_family="Microsoft YaHei UI",
            latin_font="Segoe UI",
            numeric_font="Segoe UI",
            px=lambda v: max(1, round(v)),
        )
        win = SimpleNamespace(app=app, window=host, table=None, px=lambda v: max(1, round(v)))
        configure_treeview_style(win)
        style = ttk.Style(tk_root)
        rowheight = int(style.lookup("History.Treeview", "rowheight"))
        assert rowheight >= 28

        # Plan table: right-aligned numeric columns + FluentScrollbar.
        p_parent = ttk.Frame(host)
        samples = [
            SimpleNamespace(
                queried_at=datetime(2026, 12, 8, 10, i, tzinfo=UTC),
                used_percent=20.0 + i,
                used=200 + i * 10,
                quota=1000,
            )
            for i in range(12)
        ]
        geom = SimpleNamespace(samples=samples, has_absolute=True, kind="five_hour")
        build_plan_table(win, p_parent, geom, "AFP")
        assert isinstance(getattr(win.table, "_fluent_scrollbar", None), FluentScrollbar)
        for col in ("remaining", "percent", "absolute"):
            assert str(win.table.column(col, "anchor")) == "e"

        # Metered table: also wired with FluentScrollbar inside Card.TFrame.
        m_parent = ttk.Frame(host)
        m_rows = [
            SimpleNamespace(
                bucket_label=f"12-{i + 1:02d}",
                source_label="本地统计",
                cost_text=f"¥{i + 1:.2f}",
                tokens_text=f"{(i + 1) * 1000}",
                cache_text="45%",
            )
            for i in range(12)
        ]
        m_geom = SimpleNamespace(rows=m_rows)
        build_metered_table(win, m_parent, m_geom)
        assert isinstance(getattr(win.table, "_fluent_scrollbar", None), FluentScrollbar)
    finally:
        host.destroy()
