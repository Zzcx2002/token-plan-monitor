"""Native effects fail closed: no transparent holes or faded foreground."""
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows native effects", allow_module_level=True)

import ctypes
import tkinter as tk
from types import SimpleNamespace

from token_plan_monitor.ui_tk import (
    tk_containers,
    tk_surfaces,
    tk_ttk_styles,
    tk_widgets,
    win32_display,
    win32_effects,
)

graphics = SimpleNamespace(
    WindowEffects=win32_effects.WindowEffects,
    apply_window_effects=win32_effects.apply_window_effects,
    hide_from_taskbar=win32_effects.hide_from_taskbar,
    native_handle=win32_display.native_handle,
    pill_photo=tk_surfaces.pill_photo,
    rounded_image=tk_surfaces.rounded_image,
    _render_rounded_direct=tk_surfaces._render_rounded_direct,
    checkbox_indicator_image=tk_surfaces.checkbox_indicator_image,
    configure_checkbuttons=tk_ttk_styles.configure_checkbuttons,
    SegmentedBar=tk_containers.SegmentedBar,
    Tooltip=tk_containers.Tooltip,
    HairlineSeam=tk_widgets.HairlineSeam,
    StatusPill=tk_widgets.StatusPill,
    RoundedPanel=tk_widgets.RoundedPanel,
)


class NativeCall:
    def __init__(self, result=0):
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class Window:
    def __init__(self, reject_colour=False):
        self.options = {"-transparentcolor": "old-colour", "-alpha": 1.0}
        self.reject_colour = reject_colour

    def update_idletasks(self):
        pass

    def winfo_id(self):
        return 123

    def attributes(self, key, value):
        if self.reject_colour and value:
            raise tk.TclError("colour key unavailable")
        self.options[key] = value


def native(monkeypatch, *, composition=1):
    user = SimpleNamespace(GetAncestor=NativeCall(456), GetClassLongPtrW=NativeCall(),
                           SetClassLongPtrW=NativeCall(),
                           SetWindowCompositionAttribute=NativeCall(composition))
    dwm = SimpleNamespace(DwmSetWindowAttribute=NativeCall(),
                          DwmExtendFrameIntoClientArea=NativeCall())
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user, dwmapi=dwm))
    return user, dwm


def test_uses_outer_hwnd_and_never_fades_foreground(monkeypatch):
    user, dwm = native(monkeypatch)
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: True)
    window = Window()
    result = graphics.apply_window_effects(window, "#F3F4F6")
    assert result.rounded and not result.glass and result.shadow
    assert dwm.DwmSetWindowAttribute.calls[0][0].value == 456
    assert not user.SetWindowCompositionAttribute.calls
    assert window.options == {"-transparentcolor": "", "-alpha": 1.0}


def test_disabled_transparency_restores_solid_background(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: False)
    window = Window()
    assert not graphics.apply_window_effects(window, "#F3F4F6").glass
    assert window.options["-transparentcolor"] == ""
    assert not user.SetWindowCompositionAttribute.calls


def test_native_effects_disable_outer_shadow(monkeypatch):
    user, dwm = native(monkeypatch)
    user.GetClassLongPtrW.result = 0x00020000
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: False)
    result = graphics.apply_window_effects(Window(), "#1C1E24")
    assert result.rounded and result.shadow and not result.glass
    assert user.SetClassLongPtrW.calls[-1][2] & 0x00020000 == 0
    policy_call = next(call for call in dwm.DwmSetWindowAttribute.calls if call[1] == 2)
    assert policy_call[2]._obj.value == 2  # DWMNCRP_ENABLED
    border_call = next(call for call in dwm.DwmSetWindowAttribute.calls if call[1] == 34)
    assert border_call[2]._obj.value == 0x00403531  # #313540 in 0x00BBGGRR
    margins = dwm.DwmExtendFrameIntoClientArea.calls[0][1]._obj
    assert (margins.left, margins.right, margins.top, margins.bottom) == (0, 0, 1, 0)


def test_rejected_composition_keeps_solid_background(monkeypatch):
    user, _ = native(monkeypatch, composition=0)
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: True)
    window = Window()
    assert not graphics.apply_window_effects(window, "#F3F4F6", glass=True).glass
    assert not user.SetWindowCompositionAttribute.calls
    assert window.options["-transparentcolor"] == ""


def test_colour_key_failure_disables_composition(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: True)
    window = Window(reject_colour=True)
    assert not graphics.apply_window_effects(window, "#F3F4F6", glass=True).glass
    assert not user.SetWindowCompositionAttribute.calls
    assert window.options["-transparentcolor"] == ""


def test_unavailable_native_api_keeps_solid_background(monkeypatch):
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace())
    window = Window()
    assert graphics.apply_window_effects(window, "#F3F4F6") == graphics.WindowEffects()
    assert window.options["-transparentcolor"] == ""


def test_glass_false_keeps_rounded_corners_without_colorkey_composition(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(win32_effects, "_win_build_number", lambda: 22621)
    monkeypatch.setattr(win32_effects, "transparency_enabled", lambda: True)
    window = Window()
    result = graphics.apply_window_effects(window, "#F3F4F6", glass=False)
    assert result == graphics.WindowEffects(rounded=True, glass=False, shadow=True)
    assert window._material_glass is False
    assert not user.SetWindowCompositionAttribute.calls
    assert window.options["-transparentcolor"] == ""


def test_shared_widgets_pill_segmented_seam_and_stacked_bar(tk_root: tk.Tk):
    from token_plan_monitor.core.appearance import DARK, LIGHT
    from token_plan_monitor.metered.models import ModelCostSummary, TokenUsageBreakdown
    from token_plan_monitor.ui_tk.metered_views import StackedBreakdownBar

    root = tk.Frame(tk_root)
    try:
        photo = graphics.pill_photo(80, 24, fill=LIGHT.colors["card"], outline=LIGHT.colors["border"], master=tk_root)
        assert photo.width() == 80 and photo.height() == 24

        seam = graphics.HairlineSeam(root, LIGHT.colors)
        assert seam.cget("background") == LIGHT.colors["seam"]
        seam.set_theme(DARK.colors)
        assert seam.cget("background") == DARK.colors["seam"]

        pill = graphics.StatusPill(root, LIGHT.colors, "Segoe UI")
        pill.set_status("数据正常", "ok")
        assert pill._text == "数据正常"
        pill.set_theme(DARK.colors)

        selected: list[str] = []
        var = tk.StringVar(tk_root, "a")
        bar = graphics.SegmentedBar(
            root, LIGHT.colors, "Segoe UI",
            [("a", "概览"), ("b", "历史"), ("c", "设置")],
            on_select=selected.append, variable=var, variant="nav",
        )
        bar._step(1)
        assert var.get() == "b"
        assert selected == ["b"]
        bar.invoke_key("c")
        assert var.get() == "c"
        assert selected == ["b", "c"]
        trough_id = bar._trough_item
        thumb_id = bar._thumb_item
        label_ids = list(bar._label_items)
        trough_photo = bar._trough_photo
        thumb_photo = bar._thumb_photo
        delete_calls = []
        orig_delete = bar.delete
        bar.delete = lambda *args: (delete_calls.append(args), orig_delete(*args))
        bar._on_anim_frame(1.5)
        bar._hover_idx = 1
        bar._draw()
        bar.delete = orig_delete
        assert delete_calls == []
        assert bar._trough_item == trough_id
        assert bar._thumb_item == thumb_id
        assert bar._label_items == label_ids
        assert bar._trough_photo is trough_photo
        assert bar._thumb_photo is thumb_photo
        bar.set_theme(DARK.colors)

        from token_plan_monitor.ui_tk.metered_views import SegmentedPill
        spill = SegmentedPill(root, LIGHT.colors, "Segoe UI", labels=("套餐", "按量"))
        p_trough, p_thumb = spill._trough_item, spill._thumb_item
        p_labels = list(spill._label_items)
        p_trough_photo, p_thumb_photo = spill._trough_photo, spill._thumb_photo
        pill_deletes = []
        orig_pdel = spill.delete
        spill.delete = lambda *args: (pill_deletes.append(args), orig_pdel(*args))
        spill._on_anim_frame(0.6)
        spill._hover_idx = 1
        spill._draw()
        spill.delete = orig_pdel
        assert pill_deletes == []
        assert spill._trough_item == p_trough
        assert spill._thumb_item == p_thumb
        assert spill._label_items == p_labels
        assert spill._trough_photo is p_trough_photo
        assert spill._thumb_photo is p_thumb_photo

        sbar = StackedBreakdownBar(root, LIGHT.colors, "Segoe UI")
        sbar.set_rows([
            ModelCostSummary(model="m1", cost=3.0, currency="CNY", usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50)),
            ModelCostSummary(model="m2", cost=1.0, currency="CNY", usage=TokenUsageBreakdown(input_tokens=50, output_tokens=20)),
        ])
        assert len(sbar._segments) == 2
        sbar.set_theme(DARK.colors)

        card_panel = graphics.RoundedPanel(
            root, radius=14, fill=LIGHT.colors["card"], outline=LIGHT.colors["border"],
            background=LIGHT.colors["surface"],
        )
        well_panel = graphics.RoundedPanel(
            root, radius=8, fill=LIGHT.colors["well_inset"], outline=None,
            background=LIGHT.colors["surface"], fill_key="well_inset", shadow=False,
        )
        assert int(well_panel.content.pack_info()["padx"]) < int(card_panel.content.pack_info()["padx"])

        # Destroying SegmentedBar must remove its StringVar trace cleanly
        bar.destroy()
        var.set("a")
    finally:
        root.destroy()


def test_rounded_image_9slice_matches_direct_rendering():
    from PIL import ImageChops

    from token_plan_monitor.core.appearance import DARK, LIGHT

    for theme in (LIGHT, DARK):
        for shadow in (True, False):
            cases = ((560, 220, 14), (420, 96, 12)) if shadow else ((560, 220, 14), (420, 96, 12), (240, 6, 3))
            for w, h, r in cases:
                for outline in (None, theme.colors["border"]):
                    sliced = graphics.rounded_image(w, h, r, theme.colors["card"], outline=outline, shadow=shadow)
                    direct = graphics._render_rounded_direct(w, h, r, theme.colors["card"], outline=outline, shadow=shadow)
                    assert sliced.size == (w, h)
                    assert sliced.mode == "RGBA"
                    diff = ImageChops.difference(sliced, direct)
                    max_diff = max(hi for _, hi in diff.getextrema())
                    assert max_diff <= 1, f"diff={max_diff} for {theme.name} shadow={shadow} outline={outline} size={(w, h)}"


def test_checkbox_indicator_sprites_and_ttk_layout(tk_root: tk.Tk):
    from tkinter import ttk

    from PIL import ImageChops

    from token_plan_monitor.core.appearance import DARK, LIGHT

    for theme in (LIGHT, DARK):
        unchecked = graphics.checkbox_indicator_image(
            1.0, checked=False, colors=theme.colors, background=theme.colors["card"],
        )
        checked = graphics.checkbox_indicator_image(
            1.0, checked=True, colors=theme.colors, background=theme.colors["card"],
        )
        hovered = graphics.checkbox_indicator_image(
            1.0, checked=True, hovered=True, colors=theme.colors, background=theme.colors["card"],
        )
        disabled = graphics.checkbox_indicator_image(
            1.0, checked=True, disabled=True, colors=theme.colors, background=theme.colors["card"],
        )
        assert unchecked.size == checked.size == hovered.size == disabled.size
        assert unchecked.mode == "RGB"
        assert ImageChops.difference(unchecked, checked).getbbox() is not None
        assert ImageChops.difference(checked, hovered).getbbox() is not None
        assert ImageChops.difference(checked, disabled).getbbox() is not None
        # Center region of checked box must contain bright checkmark pixels
        cx, cy = checked.height // 2, checked.height // 2
        patch = checked.crop((cx - 4, cy - 4, cx + 5, cy + 5))
        bright = [
            patch.getpixel((x, y))
            for y in range(patch.height)
            for x in range(patch.width)
            if all(ch > 200 for ch in patch.getpixel((x, y))[:3])
        ]
        assert len(bright) >= 3

    style = ttk.Style(tk_root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    graphics.configure_checkbuttons(style, LIGHT)
    for style_name in ("TCheckbutton", "Card.TCheckbutton"):
        layout = str(style.layout(style_name))
        assert "checkindicator" in layout
        assert "Checkbutton.indicator" not in layout
    graphics.configure_checkbuttons(style, DARK)
    assert "Macdark" in str(style.layout("Card.TCheckbutton"))


def test_overlay_windows_preserve_toolwindow_across_effects_and_popup_keeps_taskbar(tk_root: tk.Tk):
    from token_plan_monitor.core.appearance import DARK, LIGHT
    from token_plan_monitor.ui_tk.window_chrome import WindowChrome

    user32 = ctypes.windll.user32

    def exstyle_of(win) -> int:
        hwnd = graphics.native_handle(win)
        return user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF

    root = tk_root
    overlay = None
    fallback = None
    popup = None
    tooltip = None
    try:
        # 1. Borderless overlay with hide_from_taskbar retains WS_EX_TOOLWINDOW across effects & focus
        overlay = tk.Toplevel(root)
        overlay.withdraw()
        overlay.overrideredirect(True)
        graphics.hide_from_taskbar(overlay)
        overlay.attributes("-topmost", True)
        overlay.configure(bg=DARK.colors["surface"])
        overlay.geometry("200x100+40+40")
        overlay.deiconify()
        overlay.update()

        graphics.apply_window_effects(overlay, DARK.colors["surface"], glass=True)
        overlay.update()
        assert exstyle_of(overlay) & 0x00000080
        assert not (exstyle_of(overlay) & 0x00040000)

        graphics.apply_window_effects(overlay, LIGHT.colors["surface"], glass=False)
        overlay.update()
        assert exstyle_of(overlay) & 0x00000080

        overlay.attributes("-topmost", False)
        overlay.update()
        overlay.attributes("-topmost", True)
        overlay.update()
        overlay.withdraw()
        overlay.update()
        overlay.deiconify()
        overlay.update()
        overlay.focus_force()
        overlay.update()
        assert exstyle_of(overlay) & 0x00000080
        assert not (exstyle_of(overlay) & 0x00040000)

        # 2. Fallback guard: overrideredirect(True) without hide_from_taskbar still keeps WS_EX_TOOLWINDOW
        fallback = tk.Toplevel(root)
        fallback.withdraw()
        fallback.overrideredirect(True)
        fallback.configure(bg=DARK.colors["surface"])
        fallback.geometry("160x80+60+60")
        fallback.deiconify()
        fallback.update()
        graphics.apply_window_effects(fallback, DARK.colors["surface"], glass=True)
        fallback.update()
        assert exstyle_of(fallback) & 0x00000080
        graphics.apply_window_effects(fallback, LIGHT.colors["surface"], glass=False)
        fallback.update()
        assert exstyle_of(fallback) & 0x00000080

        # 3. Tooltip keeps WS_EX_TOOLWINDOW after _show()
        anchor = tk.Label(overlay, text="x")
        tooltip = graphics.Tooltip(anchor, "hint", lambda: LIGHT.colors)
        tooltip._show()
        root.update()
        assert exstyle_of(tooltip.window) & 0x00000080

        # 4. Control: normal popup with WindowChrome must NOT gain WS_EX_TOOLWINDOW
        popup = tk.Toplevel(root)
        popup.withdraw()
        WindowChrome(popup, "Test", LIGHT.colors, "Segoe UI", lambda: None)
        popup.geometry("300x200+80+80")
        popup.deiconify()
        popup.update()
        graphics.apply_window_effects(popup, LIGHT.colors["surface"], glass=False)
        popup.update()
        assert not (exstyle_of(popup) & 0x00000080)
    finally:
        if tooltip is not None:
            tooltip.hide()
        for win in (popup, fallback, overlay):
            if win is not None:
                try:
                    win.destroy()
                except tk.TclError:
                    pass


def test_tk_icons_render_exact_sizes_and_transparency():
    from token_plan_monitor.ui_tk import tk_icons

    checks = (
        tk_icons.refresh_icon_image(14, "#007AFF"),
        tk_icons.spinner_frame_image(14, "#007AFF", "#E5E8EE", 48),
        tk_icons.theme_icon_image("light", 16, "#191B20"),
        tk_icons.theme_icon_image("dark", 16, "#191B20"),
        tk_icons.theme_icon_image("system", 16, "#191B20"),
        tk_icons.phase_icon_image("waiting_approval", 12, "#B85A00"),
        tk_icons.phase_icon_image("completed", 12, "#248A3D"),
        tk_icons.phase_icon_image("idle", 12, "#646975"),
        tk_icons.subagent_branch_image(11, "#6129A8"),
        tk_icons.chevron_image("right", 11, "#646975"),
        tk_icons.chevron_image("down", 11, "#646975"),
        tk_icons.chrome_glyph_image("close", 28, "#191B20"),
        tk_icons.chrome_glyph_image("minimize", 28, "#191B20"),
        tk_icons.chrome_glyph_image("maximize", 28, "#191B20"),
        tk_icons.chrome_glyph_image("restore", 28, "#191B20"),
        tk_icons.dot_image(6, "#248A3D"),
    )
    expected_sizes = (14, 14, 16, 16, 16, 12, 12, 12, 11, 11, 11, 28, 28, 28, 28, 6)
    for img, dim in zip(checks, expected_sizes):
        assert img.size == (dim, dim)
        assert img.mode == "RGBA"
        assert img.getbbox() is not None
        assert img.getpixel((0, 0))[3] == 0
    close_hover = tk_icons.chrome_glyph_image("close", 28, "#FFFFFF", hover_fill="#C42B1C", width=46, height=32, corner_radius=0)
    assert close_hover.size == (46, 32)
    assert close_hover.mode == "RGBA"
    assert close_hover.getpixel((0, 0)) == (0xC4, 0x2B, 0x1C, 255)


def test_quota_card_ring_layout_avoids_agent_strip_and_updates_spinner_in_place(tk_root: tk.Tk):
    from datetime import UTC, datetime

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.core.appearance import LIGHT
    from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.ui_tk.quota_card import QuotaCard

    root = tk.Frame(tk_root)
    try:
        card = QuotaCard(root, LIGHT.colors, "Segoe UI", quota_style="ring")
        card.configure(width=380, height=196)
        card.winfo_width = lambda: 380
        card.winfo_height = lambda: 196
        state = MonitorViewState(
            status="ok",
            is_refreshing=True,
            snapshot=UsageSnapshot(
                "agent_plan",
                datetime.now(UTC),
                (
                    QuotaWindow("five_hour", 20.0),
                    QuotaWindow("weekly", 45.0),
                    QuotaWindow("monthly", 60.0),
                ),
            ),
        )
        snap = AgentActivitySnapshot(
            sessions=(AgentSession(session_key="s1", agent_id="codex", source="hook", label="Codex", phase="running", detail="editing"),),
        )
        card.render(state, quota_display(state), agent_snapshot=snap, show_agents=True)
        tk_root.update_idletasks()
        ring_bbox = card.bbox("quota-ring")
        assert ring_bbox is not None
        assert ring_bbox[3] < 196 - 30

        draw_calls = 0
        orig_draw = card.draw

        def _count_draw():
            nonlocal draw_calls
            draw_calls += 1
            orig_draw()

        card.draw = _count_draw
        card.phase = 72
        card.update_spinner_frame()
        card.draw = orig_draw
        assert draw_calls == 0
    finally:
        root.destroy()
