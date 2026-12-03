"""Native effects fail closed: no transparent holes or faded foreground."""
import sys
import pytest

if sys.platform != "win32":
    pytest.skip("Windows native effects", allow_module_level=True)

import ctypes
import tkinter as tk
from types import SimpleNamespace

from token_plan_monitor import ui_graphics as graphics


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
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: True)
    window = Window()
    result = graphics.apply_window_effects(window, "#F2F3F6")
    assert result.glass and result.rounded
    assert dwm.DwmSetWindowAttribute.calls[0][0].value == 456
    assert window.options == {"-transparentcolor": "#F2F3F6", "-alpha": 1.0}


def test_disabled_transparency_restores_solid_background(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: False)
    window = Window()
    assert not graphics.apply_window_effects(window, "#F2F3F6").glass
    assert window.options["-transparentcolor"] == ""
    assert not user.SetWindowCompositionAttribute.calls


def test_native_effects_disable_outer_shadow(monkeypatch):
    user, dwm = native(monkeypatch)
    user.GetClassLongPtrW.result = 0x00020000
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: False)
    result = graphics.apply_window_effects(Window(), "#18191D")
    assert not result.shadow
    assert user.SetClassLongPtrW.calls[-1][2] & 0x00020000 == 0
    policy_call = next(call for call in dwm.DwmSetWindowAttribute.calls if call[1] == 2)
    assert policy_call[2]._obj.value == 1
    margins = dwm.DwmExtendFrameIntoClientArea.calls[0][1]._obj
    assert (margins.left, margins.right, margins.top, margins.bottom) == (0, 0, 0, 0)


def test_rejected_composition_keeps_solid_background(monkeypatch):
    native(monkeypatch, composition=0)
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: True)
    window = Window()
    assert not graphics.apply_window_effects(window, "#F2F3F6").glass
    assert window.options["-transparentcolor"] == ""


def test_colour_key_failure_disables_composition(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: True)
    window = Window(reject_colour=True)
    assert not graphics.apply_window_effects(window, "#F2F3F6").glass
    assert len(user.SetWindowCompositionAttribute.calls) == 2
    assert window.options["-transparentcolor"] == ""


def test_unavailable_native_api_keeps_solid_background(monkeypatch):
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace())
    window = Window()
    assert graphics.apply_window_effects(window, "#F2F3F6") == graphics.WindowEffects()
    assert window.options["-transparentcolor"] == ""


def test_glass_false_keeps_rounded_corners_without_colorkey_composition(monkeypatch):
    user, _ = native(monkeypatch)
    monkeypatch.setattr(graphics, "transparency_enabled", lambda: True)
    window = Window()
    result = graphics.apply_window_effects(window, "#F2F3F6", glass=False)
    assert result == graphics.WindowEffects(rounded=True, glass=False, shadow=False)
    assert window._material_glass is False
    assert not user.SetWindowCompositionAttribute.calls
    assert window.options["-transparentcolor"] == ""


def test_shared_widgets_pill_segmented_seam_and_stacked_bar():
    from token_plan_monitor.appearance import DARK, LIGHT
    from token_plan_monitor.metered_models import ModelCostSummary, TokenUsageBreakdown
    from token_plan_monitor.metered_views_tk import StackedBreakdownBar

    root = tk.Tk()
    root.withdraw()
    try:
        photo = graphics.pill_photo(80, 24, fill=LIGHT.colors["card"], outline=LIGHT.colors["border"])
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
        var = tk.StringVar(root, "a")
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
        assert delete_calls == []
        assert bar._trough_item == trough_id
        assert bar._thumb_item == thumb_id
        assert bar._label_items == label_ids
        assert bar._trough_photo is trough_photo
        assert bar._thumb_photo is thumb_photo
        bar.set_theme(DARK.colors)

        from token_plan_monitor.metered_views_tk import SegmentedPill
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
    from token_plan_monitor import ui_graphics as graphics
    from token_plan_monitor.appearance import DARK, LIGHT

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


def test_checkbox_indicator_sprites_and_ttk_layout():
    import tkinter as tk
    from tkinter import ttk
    from PIL import ImageChops
    from token_plan_monitor import ui_graphics as graphics
    from token_plan_monitor.appearance import DARK, LIGHT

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

    root = tk.Tk()
    root.withdraw()
    try:
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        graphics.configure_checkbuttons(style, LIGHT)
        for style_name in ("TCheckbutton", "Card.TCheckbutton"):
            layout = str(style.layout(style_name))
            assert "checkindicator" in layout
            assert "Checkbutton.indicator" not in layout
        graphics.configure_checkbuttons(style, DARK)
        assert "Macdark" in str(style.layout("Card.TCheckbutton"))
    finally:
        root.destroy()
