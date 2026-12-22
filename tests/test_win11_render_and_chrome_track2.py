"""Comprehensive unit tests for Track 2: Win11 native DWM 8px/4px corners & shadows,
converged neutral gray & dark RoundedPanel slimming, Fluent rectangular caption buttons,
DPI rescaling, and full AA text/primitives without GDI leaks.
"""
from __future__ import annotations

import ast
import ctypes
import inspect
import sys
import tkinter as tk
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.agent.models import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.models import MonitorViewState
from token_plan_monitor.core.presentation import quota_display
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.ui_tk import (
    aa_text,
    agent_island_renderer,
    brand_icons,
    chrome_buttons,
    overlay_utils,
    popup_agents_rows,
    popup_dpi,
    tk_icons,
    tk_select_popover,
    tk_widgets,
    win32_effects,
    window_chrome,
)
from token_plan_monitor.ui_tk import motion as motion_tk

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Track 2 rendering & DWM tests")


def _luminance(hex_color: str) -> float:
    vals = [v / 255.0 for v in bytes.fromhex(hex_color[1:])]
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
    return lin[0] * 0.2126 + lin[1] * 0.7152 + lin[2] * 0.0722


def _contrast(fg: str, bg: str) -> float:
    l1, l2 = sorted((_luminance(fg), _luminance(bg)))
    return (l2 + 0.05) / (l1 + 0.05)


class _CallRecorder:
    def __init__(self, result: int = 0) -> None:
        self.result = result
        self.calls: list[tuple[object, ...]] = []

    def __call__(self, *args: object) -> int:
        self.calls.append(args)
        return self.result


class _FakeWindow:
    def __init__(self, hwnd: int = 456, *, override: bool = False) -> None:
        self._hwnd = hwnd
        self._override = override
        self.options: dict[str, object] = {"-transparentcolor": "stale", "-alpha": 1.0}

    def update_idletasks(self) -> None:
        pass

    def winfo_id(self) -> int:
        return self._hwnd

    def winfo_width(self) -> int:
        return 320

    def winfo_height(self) -> int:
        return 140

    def overrideredirect(self) -> bool:
        return self._override

    def attributes(self, key: str, value: object = None) -> object:
        if value is not None:
            self.options[key] = value
        return self.options.get(key)


def _mock_native(monkeypatch: pytest.MonkeyPatch, *, build: int = 22621, exstyle: int = 0x00080000):
    user = SimpleNamespace(
        GetAncestor=_CallRecorder(456),
        GetClassLongPtrW=_CallRecorder(0x00020000),
        SetClassLongPtrW=_CallRecorder(0),
        GetWindowLongPtrW=_CallRecorder(exstyle),
        SetWindowLongPtrW=_CallRecorder(0),
        SetWindowPos=_CallRecorder(1),
        SetWindowRgn=_CallRecorder(1),
        SetWindowCompositionAttribute=_CallRecorder(1),
    )
    gdi = SimpleNamespace(
        CreateRoundRectRgn=_CallRecorder(777),
        DeleteObject=_CallRecorder(1),
    )
    dwm = SimpleNamespace(
        DwmSetWindowAttribute=_CallRecorder(0),
        DwmExtendFrameIntoClientArea=_CallRecorder(0),
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user, gdi32=gdi, dwmapi=dwm))
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: build)
    return user, gdi, dwm


# ---------------------------------------------------------------------------
# 1. Native Win11 DWM composition, Acrylic retirement, WS_EX_LAYERED cleanup, Win10 fallback
# ---------------------------------------------------------------------------


def test_win11_dwm_attributes_border_shadow_no_setwindowrgn_and_glass_default(monkeypatch: pytest.MonkeyPatch) -> None:
    sig_apply = inspect.signature(win32_effects.apply_window_effects)
    sig_install = inspect.signature(win32_effects.install_window_effects)
    assert sig_apply.parameters["glass"].default is False
    assert sig_install.parameters["glass"].default is False

    # ui_theme.py must not fall back to glass=True
    ui_theme_src = Path(inspect.getsourcefile(window_chrome)).with_name("ui_theme.py").read_text(encoding="utf-8")  # type: ignore[arg-type]
    assert 'getattr(window, "_material_glass", True)' not in ui_theme_src

    user, gdi, dwm = _mock_native(monkeypatch, build=22621)
    win_light = _FakeWindow()
    eff_light = win32_effects.apply_window_effects(win_light, LIGHT.colors["surface"], glass=True)  # type: ignore[arg-type]
    assert eff_light == win32_effects.WindowEffects(rounded=True, glass=False, shadow=True)
    assert win_light._material_glass is False
    assert win_light.options["-transparentcolor"] == ""
    assert not user.SetWindowCompositionAttribute.calls
    assert not user.SetWindowRgn.calls
    assert not gdi.CreateRoundRectRgn.calls

    attrs = {call[1]: call[2]._obj.value for call in dwm.DwmSetWindowAttribute.calls}
    assert attrs[33] == win32_effects.DWMWCP_ROUND
    assert attrs[2] == win32_effects.DWMNCRP_ENABLED
    assert attrs[34] == 0x00E3DCD8  # #D8DCE3 in COLORREF 0x00BBGGRR
    assert attrs[20] == 0
    margins = dwm.DwmExtendFrameIntoClientArea.calls[0][1]._obj
    assert (margins.left, margins.right, margins.top, margins.bottom) == (0, 0, 1, 0)

    # Dark theme updates DWMWA_BORDER_COLOR to #313540
    dwm.DwmSetWindowAttribute.calls.clear()
    win_dark = _FakeWindow()
    eff_dark = win32_effects.apply_window_effects(win_dark, DARK.colors["surface"])  # type: ignore[arg-type]
    assert eff_dark == win32_effects.WindowEffects(rounded=True, glass=False, shadow=True)
    dark_attrs = {call[1]: call[2]._obj.value for call in dwm.DwmSetWindowAttribute.calls}
    assert dark_attrs[34] == 0x00403531  # #313540
    assert dark_attrs[20] == 1

    # set_rounded_region on Win11 is a pure no-op (never mixes SetWindowRgn with DWMWCP_ROUND)
    win32_effects.set_rounded_region(win_dark, 16, width=320, height=140)  # type: ignore[arg-type]
    assert not gdi.CreateRoundRectRgn.calls
    assert not user.SetWindowRgn.calls


def test_fade_in_clears_ws_ex_layered_on_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    user, _gdi, _dwm = _mock_native(monkeypatch, build=22621, exstyle=0x00080080)
    win = _FakeWindow(override=True)
    win.winfo_exists = lambda: True  # type: ignore[attr-defined]
    win.after = lambda _ms, _cb: "t1"  # type: ignore[attr-defined]
    win.after_cancel = lambda _tok: None  # type: ignore[attr-defined]
    win.bind = lambda *_a, **_kw: None  # type: ignore[attr-defined]

    motion_tk.set_reduced_motion_override(True)
    try:
        motion_tk.fade_in_overlay(win, duration_ms=100, start_alpha=0.1)  # type: ignore[arg-type]
        assert win.options["-alpha"] == 1.0
        assert any((call[2] & 0x00080000) == 0 for call in user.SetWindowLongPtrW.calls)

        user.SetWindowLongPtrW.calls.clear()
        motion_tk.fade_in_window(win, duration_ms=100, start_alpha=0.0)  # type: ignore[arg-type]
        assert any((call[2] & 0x00080000) == 0 for call in user.SetWindowLongPtrW.calls)
    finally:
        motion_tk.set_reduced_motion_override(None)


def test_win10_fallback_square_floating_windows_and_windowchrome_deleteobject(monkeypatch: pytest.MonkeyPatch) -> None:
    user, gdi, dwm = _mock_native(monkeypatch, build=19045)
    win = _FakeWindow(override=True)
    eff = win32_effects.apply_window_effects(win, DARK.colors["card"])  # type: ignore[arg-type]
    assert eff == win32_effects.WindowEffects(rounded=False, glass=False, shadow=False)
    # Win10 must not call DWMWCP_ROUND (33) or DWMWA_BORDER_COLOR (34) or 1-bit CreateRoundRectRgn
    called_attrs = {call[1] for call in dwm.DwmSetWindowAttribute.calls}
    assert 33 not in called_attrs
    assert 34 not in called_attrs
    win32_effects.set_rounded_region(win, 16, width=320, height=140)  # type: ignore[arg-type]
    assert not gdi.CreateRoundRectRgn.calls
    assert not user.SetWindowRgn.calls

    # WindowChrome Win10 fallback still frees failed HRGN via DeleteObject
    from ctypes import wintypes as wt

    chrome = window_chrome.WindowChrome.__new__(window_chrome.WindowChrome)
    chrome.hwnd = 0x8888
    chrome._corner_radius = 20
    chrome.last_region = None
    chrome._use_dwm_round = False

    def _rect(_h: int, ptr: object) -> int:
        r = ctypes.cast(ptr, ctypes.POINTER(wt.RECT)).contents  # type: ignore[arg-type]
        r.left, r.top, r.right, r.bottom = 0, 0, 400, 300
        return 1

    chrome.user = SimpleNamespace(
        IsIconic=lambda _h: 0,
        IsZoomed=lambda _h: 0,
        GetWindowRect=_rect,
        SetWindowRgn=lambda *_a: 0,
    )
    del_mock = MagicMock()
    chrome.gdi = SimpleNamespace(CreateRoundRectRgn=lambda *_a: 999, DeleteObject=del_mock)
    chrome.sync_region(redraw=False)
    del_mock.assert_called_once_with(999)
    assert chrome.last_region is None


# ---------------------------------------------------------------------------
# 2. All 6 overrideredirect floating windows: 8px/4px DWM policy & zero surface corner halo
# ---------------------------------------------------------------------------


def test_six_floating_windows_native_dwm_corner_policy_and_no_surface_halo(
    tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from token_plan_monitor.ui_tk import agent_island as ai_mod
    from token_plan_monitor.ui_tk import card_hover as ch_mod
    from token_plan_monitor.ui_tk import desktop_widget as dw_mod
    from token_plan_monitor.ui_tk import popup_menu as pm_mod
    from token_plan_monitor.ui_tk import tk_controls, tk_select

    recorded: list[tuple[str, int | None]] = []

    def _wrap_apply(tag: str):
        orig = win32_effects.apply_window_effects

        def _spy(window, surface, *, glass=False, corner_preference=None, border_color=None):
            recorded.append((tag, corner_preference))
            return orig(
                window, surface, glass=glass, corner_preference=corner_preference, border_color=border_color
            )

        return _spy

    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(dw_mod, "apply_window_effects", _wrap_apply("desktop_widget"))
    monkeypatch.setattr(ai_mod, "apply_window_effects", _wrap_apply("agent_island"))
    monkeypatch.setattr(ch_mod, "apply_window_effects", _wrap_apply("card_hover"))
    monkeypatch.setattr(pm_mod, "apply_window_effects", _wrap_apply("floating_menu"))
    monkeypatch.setattr(tk_select_popover, "apply_window_effects", _wrap_apply("select_popover"))
    monkeypatch.setattr(overlay_utils, "apply_window_effects", _wrap_apply("tooltip"))

    # 1. DesktopWidget -> DWMWCP_ROUND (2), QuotaCard fills card bg directly (no rounded_photo surface halo)
    storage = Storage(tmp_path)
    dw = dw_mod.DesktopWidget(
        tk_root, storage,
        on_open=lambda: None, on_refresh=lambda: None, on_settings=lambda: None,
        on_exit=lambda: None, on_preferences_changed=lambda: None,
        colors=dict(DARK.colors), font_family="Microsoft YaHei UI",
    )
    try:
        dw.show()
        tk_root.update_idletasks()
        assert dw.card.cget("background") == DARK.colors["card"]
        assert dw.card._surface is None
    finally:
        dw.close()

    # 2. AgentIslandWindow -> DWMWCP_ROUND (2), canvas fills island_surface directly (no _photo halo)
    now = datetime.now(UTC)
    snap = AgentActivitySnapshot(
        sessions=(AgentSession("codex", "Codex", "running", "hook", "h1", "编辑中", now, now),),
        observed_at=now,
    )
    island = ai_mod.AgentIslandWindow(
        tk_root, colors=DARK.colors, font_family="Microsoft YaHei UI",
        on_open=lambda: None, on_save_position=lambda _x, _y: None,
    )
    try:
        island.update_state(snap, enabled=True, show_idle=False)
        island.set_theme(DARK.colors)
        assert island.canvas.cget("background") == DARK.colors["island_surface"]
        assert island._photo is None
    finally:
        island.close()

    # 3. CardHoverPreview -> DWMWCP_ROUND (2), canvas fills card bg directly
    hover = ch_mod.CardHoverPreview(tk_root, DARK.colors, "Microsoft YaHei UI")
    try:
        st = MonitorViewState(status="unconfigured")
        hover.show(anchor_rect=(100, 100, 300, 120), work_area=(0, 0, 1920, 1080), state=st, display=quota_display(st))
        assert hover._canvas is not None and hover._canvas.cget("background") == DARK.colors["card"]
        assert hover._surface is None
    finally:
        hover.close()

    # 4. FloatingMenu -> DWMWCP_ROUND (2), canvas fills card bg directly
    menu = pm_mod.FloatingMenu(
        tk_root, colors=DARK.colors, font_family="Microsoft YaHei UI",
        items=(pm_mod.MenuAction("刷新", lambda: None),),
    )
    try:
        menu.popup(120, 120, work_area=(0, 0, 1920, 1080))
        assert menu._canvas is not None and menu._canvas.cget("background") == DARK.colors["card"]
    finally:
        menu.close()

    # 5. FluentSelectPopover -> DWMWCP_ROUNDSMALL (3)
    host = tk.Toplevel(tk_root)
    host.geometry("300x120+80+80")
    try:
        sel = tk_select.FluentSelect(host, DARK.colors, "Microsoft YaHei UI", values=("A", "B"))
        sel.pack()
        host.update()
        sel.open_popover()
        assert sel._popover is not None
        sel.close_popover(animate=False)

        # 6. Tooltip -> DWMWCP_ROUNDSMALL (3) and zero inner border on Win11
        tip = tk_controls.Tooltip(sel, "提示", lambda: DARK.colors)
        tip._show()
        assert tip._hover_tip.holder is not None
        assert int(tip._hover_tip.holder.cget("highlightthickness")) == 0
        tip.hide()
    finally:
        host.destroy()

    by_tag = dict(recorded)
    assert by_tag["desktop_widget"] == win32_effects.DWMWCP_ROUND
    assert by_tag["agent_island"] == win32_effects.DWMWCP_ROUND
    assert by_tag["card_hover"] == win32_effects.DWMWCP_ROUND
    assert by_tag["floating_menu"] == win32_effects.DWMWCP_ROUND
    assert by_tag["select_popover"] == win32_effects.DWMWCP_ROUNDSMALL
    assert by_tag["tooltip"] == win32_effects.DWMWCP_ROUNDSMALL


# ---------------------------------------------------------------------------
# 3. Neutral gray tokens (Track 1 waiting preserved) & dark RoundedPanel slimming
# ---------------------------------------------------------------------------


def test_neutral_gray_tokens_track1_waiting_intact_and_dark_rounded_panel(tk_root: tk.Tk) -> None:
    assert LIGHT.colors["surface"] == "#F3F4F6"
    assert LIGHT.colors["card"] == "#FFFFFF"
    assert LIGHT.colors["border"] == "#D8DCE3"
    assert LIGHT.colors["border_subtle"] == "#E5E7EB"
    assert DARK.colors["surface"] == "#1C1E24"
    assert DARK.colors["card"] == "#252830"
    assert DARK.colors["card_elevated"] == "#2C303A"
    assert DARK.colors["border"] == "#313540"
    assert DARK.colors["border_subtle"] == "#2D313B"

    # Track 1 waiting tokens must remain untouched
    assert LIGHT.colors["status_waiting_tint"] == "#ECF2F8"
    assert LIGHT.colors["status_waiting_dot"] == "#5B7FA6"
    assert LIGHT.colors["status_waiting_text"] == "#3E5C7A"
    assert DARK.colors["status_waiting_tint"] == "#222C38"
    assert DARK.colors["status_waiting_dot"] == "#7BA3CC"
    assert DARK.colors["status_waiting_text"] == "#9EC0E2"

    # Close button token contrast >= 5:1 in both themes
    for theme in (LIGHT, DARK):
        assert theme.colors["chrome_close_hover"] == "#C42B1C"
        assert theme.colors["chrome_close_pressed"] == "#B22417"
        assert theme.colors["chrome_close_fg"] == "#FFFFFF"
        assert _contrast(theme.colors["chrome_close_fg"], theme.colors["chrome_close_hover"]) >= 5.0
        assert _contrast(theme.colors["chrome_close_fg"], theme.colors["chrome_close_pressed"]) >= 5.0

    # Dark RoundedPanel removes default 7-9px shadow margin and uses border_subtle outline
    host = tk.Frame(tk_root)
    try:
        light_card = tk_widgets.RoundedPanel(
            host, radius=14, fill=LIGHT.colors["card"], background=LIGHT.colors["surface"], padding=(12, 10),
        )
        dark_card = tk_widgets.RoundedPanel(
            host, radius=14, fill=DARK.colors["card"], background=DARK.colors["surface"], padding=(12, 10),
        )
        assert light_card._shadow is True
        assert dark_card._shadow is False
        assert int(dark_card.content.pack_info()["padx"]) == int(light_card.content.pack_info()["padx"]) - 7
        # Switching light -> dark drops shadow padding and picks border_subtle outline
        light_card.set_theme(DARK.colors)
        assert light_card._shadow is False
        assert light_card.outline == DARK.colors["border_subtle"]
        assert int(light_card.content.pack_info()["padx"]) == int(dark_card.content.pack_info()["padx"])
    finally:
        host.destroy()


# ---------------------------------------------------------------------------
# 4. Fluent rectangular caption buttons, no draw.ellipse, narrow compacting, ThemeIconButton
# ---------------------------------------------------------------------------


def test_fluent_rectangular_caption_buttons_and_theme_icon_button(tk_root: tk.Tk) -> None:
    # AST check: chrome_glyph_image must contain zero draw.ellipse or _round_line calls
    src = inspect.getsource(tk_icons.chrome_glyph_image)
    tree = ast.parse(src)
    called_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)
            elif isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
    assert "ellipse" not in called_names
    assert "_round_line" not in called_names

    # Backward-compatible signature + rectangular 46x32 opaque fill
    img_compat = tk_icons.chrome_glyph_image("close", 28, "#FFFFFF", hover_fill="#C42B1C")
    assert img_compat.size == (28, 28)
    assert img_compat.getpixel((0, 0)) == (0xC4, 0x2B, 0x1C, 255)
    img_rect = tk_icons.chrome_glyph_image(
        "maximize", 32, "#F5F7FA", hover_fill="#2F333E", width=46, height=32, corner_radius=0,
    )
    assert img_rect.size == (46, 32)
    assert img_rect.getpixel((0, 0)) == (0x2F, 0x33, 0x3E, 255)

    win = tk.Toplevel(tk_root)
    win.geometry("460x320+80+80")
    try:
        chrome = window_chrome.WindowChrome(win, "标题", DARK.colors, "Segoe UI", lambda: None)
        tbtn = chrome_buttons.ThemeIconButton(chrome.actions, lambda: None, DARK.colors, mode="dark")
        tbtn.pack(side="left")
        win.update()

        # Controls flush to top-right (padx=0, pady=0) with 0 spacing between buttons
        assert int(chrome.controls.pack_info()["padx"]) == 0
        assert int(chrome.controls.pack_info()["pady"]) == 0
        for btn in chrome.buttons.values():
            assert int(btn.pack_info()["padx"]) == 0
            assert btn._width_dp == 46 and btn._height_dp == 32 and btn._corner_radius == 0

        # Narrow window (<420dp) tightens caption buttons to 38x30dp
        s = chrome.buttons["close"].scale
        chrome._sync_compact_controls(round(380 * s))
        for btn in chrome.buttons.values():
            assert btn._width_dp == 38 and btn._height_dp == 30
        chrome._sync_compact_controls(round(460 * s))
        for btn in chrome.buttons.values():
            assert btn._width_dp == 46 and btn._height_dp == 32

        # ThemeIconButton is 28x26dp with 4px rounded rectangle (no circular pill_photo)
        assert tbtn._width_dp == 28 and tbtn._height_dp == 26
        tbtn._on_motion_frame(1.0, 0.0)
        assert tbtn._bg_photo is not None
        assert tbtn._bg_photo.width() == round(28 * tbtn.scale)
        assert tbtn._bg_photo.height() == round(26 * tbtn.scale)
        assert "pill_photo" not in inspect.getsource(chrome_buttons)
    finally:
        win.destroy()


# ---------------------------------------------------------------------------
# 5. popup_dpi rescaling for RoundedPanel, ChromeButton, ThemeIconButton
# ---------------------------------------------------------------------------


def test_popup_dpi_rescales_rounded_panel_chrome_button_and_theme_icon_button(tk_root: tk.Tk) -> None:
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        panel = tk_widgets.RoundedPanel(win, radius=14, fill=DARK.colors["card"], background=DARK.colors["surface"])
        cbtn = chrome_buttons.ChromeButton(win, "close", lambda: None, DARK.colors)
        tbtn = chrome_buttons.ThemeIconButton(win, lambda: None, DARK.colors, mode="system")
        panel.pack()
        cbtn.pack()
        tbtn.pack()

        target_scale = 1.75 if abs(cbtn.scale - 1.75) > 0.1 else 1.25
        popup_dpi._rescale_custom_controls(win, target_scale)

        assert panel.radius == round(14 * target_scale)
        assert cbtn.scale == pytest.approx(target_scale)
        assert int(cbtn.cget("width")) == round(46 * target_scale)
        assert int(cbtn.cget("height")) == round(32 * target_scale)
        assert tbtn.scale == pytest.approx(target_scale)
        assert int(tbtn.cget("width")) == round(28 * target_scale)
        assert int(tbtn.cget("height")) == round(26 * target_scale)
    finally:
        win.destroy()


# ---------------------------------------------------------------------------
# 6. Full AA text / 4x+BOX primitives & zero GDI leak + cross-monitor DPI aa_text
# ---------------------------------------------------------------------------


def test_aa_text_primitives_zero_native_fallback_and_zero_gdi_leak(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = tk.Toplevel(tk_root)
    host.withdraw()
    try:
        # 1. QuotaRing._paint_value_text uses AA text (image item, not native text) & cleans cache
        ring = tk_widgets.QuotaRing(host, 82, 6, DARK.colors["card"], colors=DARK.colors)
        ring.set_value_text("88.5%", DARK.colors["text"])
        assert ring._value_item is not None and ring.type(ring._value_item) == "image"
        assert ring._unit_item is not None and ring.type(ring._unit_item) == "image"
        for pct in range(50, 95):
            ring.set_value_text(f"{pct}.0%", DARK.colors["text"])
        assert len(getattr(ring, "_aa_text_photos", {})) <= 2

        # 2. StatusPill uses AA text
        pill = tk_widgets.StatusPill(host, DARK.colors, "Microsoft YaHei UI")
        pill.set_status("运行中", "ok")
        assert all(pill.type(i) != "text" for i in pill.find_all())

        # 3. _create_pill_chip uses AA text
        chip = popup_agents_rows._create_pill_chip(
            host, "3 子任务", fill=DARK.colors["subagent_surface"],
            fg=DARK.colors["subagent"], bg=DARK.colors["card"], font_family="Microsoft YaHei UI",
        )
        assert all(chip.type(i) != "text" for i in chip.find_all())

        # 4. _BranchRailCanvas uses 4x+BOX image (no native create_line)
        rail = popup_agents_rows._BranchRailCanvas(
            host, DARK.colors["subagent_rail"], DARK.colors["card"], width=18, has_next=True, scale=1.0,
        )
        rail.pack()
        host.update_idletasks()
        rail._draw()
        assert rail._rail_photo is not None
        assert all(rail.type(i) == "image" for i in rail.find_all())

        # 5. AgentIsland 3-bar wave, branch rail, and snap indicator use 4x+BOX cached images
        now = datetime.now(UTC)
        parent = AgentSession("codex", "Codex", "running", "hook", "p1", "执行中", now - timedelta(seconds=10), now)
        sub = AgentSession(
            "codex", "Codex", "running", "hook", "s1", "检索", now - timedelta(seconds=5), now,
            is_subagent=True, parent_session_id="p1", subagent_id="s1", subagent_type="Worker",
        )
        from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow

        island = AgentIslandWindow(
            tk_root, colors=DARK.colors, font_family="Microsoft YaHei UI",
            on_open=lambda: None, on_save_position=lambda _x, _y: None,
        )
        try:
            island._last_snapshot = AgentActivitySnapshot(sessions=(parent, sub), observed_at=now)
            island._expanded = True
            island._snap_indicator_t = 1.0
            island._snap_indicator_strength = 1.0
            island._redraw_expanded()
            # Header + parent row + subagent row = 3 running indicators * 3 wave bars = 9
            assert len(island._wave_bars) == 9
            assert all(len(entry) >= 7 for entry in island._wave_bars)
            assert all(island.canvas.type(entry[0]) == "image" for entry in island._wave_bars)
            # Pulse 30 frames: bounded _pulse_photo_cache (<= 64) prevents GDI leak
            island._visible = True
            for step in range(30):
                agent_island_renderer.apply_pulse_frame(island, (step % 8) / 8.0)
            assert len(getattr(island, "_pulse_photo_cache", {})) <= 64
        finally:
            island.close()

        # 6. brand_icons._generic_network_image uses 4x supersampling
        assert "scale = 4" in inspect.getsource(brand_icons._generic_network_image)
        assert brand_icons._generic_network_image(15, "#939BA9").size == (15, 15)

        # 7. aa_text._extract_font_spec follows per-window dpi_scale for positive point sizes
        canvas = tk.Canvas(host, width=100, height=40)
        monkeypatch.setattr(aa_text, "dpi_scale", lambda _w: 1.5)
        _, px_150, _ = aa_text._extract_font_spec(canvas, ("Segoe UI", 12))
        monkeypatch.setattr(aa_text, "dpi_scale", lambda _w: 1.0)
        _, px_100, _ = aa_text._extract_font_spec(canvas, ("Segoe UI", 12))
        assert px_150 == round(12 * 1.5 * 96.0 / 72.0)
        assert px_100 == round(12 * 1.0 * 96.0 / 72.0)
    finally:
        host.destroy()


# ---------------------------------------------------------------------------
# 7. Blind-review regression tests (HIGH #3 DWM border across <Map>, MEDIUM #1 caption HTCLIENT)
# ---------------------------------------------------------------------------


def test_theme_switch_preserves_dwm_border_color_across_remap_and_hidden_windows(
    tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(c) Floating windows keep updated DWMWA_BORDER_COLOR on theme switch + <Map> (including hidden branch)."""
    from token_plan_monitor.ui_tk.agent_island import AgentIslandWindow
    from token_plan_monitor.ui_tk.card_hover import CardHoverPreview
    from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget

    # 1. Direct install_window_effects closure test: LIGHT init -> DARK theme -> <Map> keeps dark border
    with monkeypatch.context() as mp:
        _user, _gdi, dwm = _mock_native(mp, build=22621)
        win = tk.Toplevel(tk_root)
        win.withdraw()
        try:
            win32_effects.install_window_effects(
                win, LIGHT.colors["surface"], 16, glass=False,
                corner_preference=win32_effects.DWMWCP_ROUND,
                border_color=LIGHT.colors["border"],
            )
            win.deiconify()
            win.update()
            # Switch to DARK while hidden, then remap
            win.withdraw()
            win._material_surface = DARK.colors["surface"]
            win._dwm_border_color = DARK.colors["border"]
            dwm.DwmSetWindowAttribute.calls.clear()
            win.deiconify()
            win.update()
            border_calls = [c[2]._obj.value for c in dwm.DwmSetWindowAttribute.calls if c[1] == 34]
            assert border_calls
            assert border_calls[-1] == 0x00403531  # DARK.colors["border"] (#313540) in COLORREF 0x00BBGGRR
            assert win._dwm_border_color == DARK.colors["border"]
        finally:
            win.destroy()

    # 2. DesktopWidget (hidden branch), AgentIslandWindow (hidden), and CardHoverPreview (hidden) sync _dwm_border_color
    storage = Storage(tmp_path / "dwm_theme_cfg")
    widget = DesktopWidget(
        tk_root, storage,
        on_open=lambda: None, on_refresh=lambda: None, on_settings=lambda: None,
        on_exit=lambda: None, on_preferences_changed=lambda: None,
        colors=LIGHT.colors, font_family="Microsoft YaHei UI", shadow_opacity=0.2,
    )
    island = AgentIslandWindow(
        tk_root, colors=LIGHT.colors, font_family="Microsoft YaHei UI",
        on_open=lambda: None, on_save_position=lambda _x, _y: None,
    )
    preview = CardHoverPreview(tk_root, LIGHT.colors, "Microsoft YaHei UI")
    try:
        widget.set_visible(False)
        widget.set_theme(DARK.colors, 0.35)
        assert widget.window._material_surface == DARK.colors["surface"]
        assert widget.window._dwm_border_color == DARK.colors["border"]

        island.set_theme(DARK.colors)
        assert island.window._material_surface == DARK.colors["surface"]
        assert island.window._dwm_border_color == DARK.colors.get("island_border", DARK.colors["border"])

        preview._ensure_window()
        preview.set_theme(DARK.colors)
        assert preview.window is not None
        assert preview.window._material_surface == DARK.colors["card"]
        assert preview.window._dwm_border_color == DARK.colors["border"]
    finally:
        preview.close()
        island.close()
        widget.close()


def test_flush_fluent_caption_buttons_return_htclient_not_resize(tk_root: tk.Tk) -> None:
    """(d) Top/right edges of flush Fluent close/maximize/minimize buttons return HTCLIENT(1) in WM_NCHITTEST & _hit_from_root_xy."""
    win = tk.Toplevel(tk_root)
    try:
        win.geometry("460x340+120+120")
        chrome = window_chrome.WindowChrome(win, "订阅用量", DARK.colors, "Segoe UI", win.withdraw)
        win.update()
        assert chrome.hwnd != 0
        assert chrome._controls_size is not None and chrome._controls_size[0] > 1 and chrome._controls_size[1] > 1

        close_btn = chrome.buttons["close"]
        max_btn = chrome.buttons["maximize"]
        min_btn = chrome.buttons["minimize"]
        cx, cy, cw, ch = close_btn.winfo_rootx(), close_btn.winfo_rooty(), close_btn.winfo_width(), close_btn.winfo_height()
        mx, my, mw = max_btn.winfo_rootx(), max_btn.winfo_rooty(), max_btn.winfo_width()
        nx, ny, nw = min_btn.winfo_rootx(), min_btn.winfo_rooty(), min_btn.winfo_width()

        # Inside the 7px/18px top & right zones of flush Fluent buttons (inside 2px outer lip) must be HTCLIENT (1)
        for btn, px, py in (
            (close_btn, cx + cw // 2, cy + 3),
            (close_btn, cx + cw - 4, cy + 3),
            (close_btn, cx + cw - 4, cy + ch // 2),
            (max_btn, mx + mw // 2, my + 3),
            (min_btn, nx + nw // 2, ny + 3),
        ):
            assert chrome._hit_from_root_xy(px, py) == 1
            lparam = ((py & 0xFFFF) << 16) | (px & 0xFFFF)
            assert chrome._wndproc(chrome.hwnd, 0x84, 0, lparam) == 1
            assert chrome._on_resize_motion(SimpleNamespace(widget=btn, x_root=px, y_root=py)) is None
            assert chrome._on_resize_press(SimpleNamespace(widget=btn, x_root=px, y_root=py)) is None

        # Non-control window edges and 2px outer top-right corner lip still return native resize hit codes
        rect = ctypes.wintypes.RECT()
        chrome.user.GetWindowRect(chrome.hwnd, ctypes.byref(rect))
        assert chrome._hit_from_root_xy(rect.left + 40, rect.top + 1) == 12  # HTTOP left of controls
        assert chrome._hit_from_root_xy(rect.right - 2, rect.top + 1) == 14  # HTTOPRIGHT 2px outer lip
        assert chrome._hit_from_root_xy(rect.right - 1, cy + ch + 20) == 11  # HTRIGHT below close button
        assert chrome._hit_from_root_xy(rect.left + 2, rect.top + 2) == 13  # HTTOPLEFT
    finally:
        if win.winfo_exists():
            win.destroy()
