from unittest.mock import patch

import pytest

from token_plan_monitor.core.appearance import (
    DARK,
    LIGHT,
    AppearancePreferences,
    resolve_theme,
    system_theme,
)
from token_plan_monitor.core.storage import Storage


@pytest.mark.parametrize("value",[None,{},[],{"theme":"invalid"},{"theme":False},{"theme":[]},"dark"])
def test_invalid_or_missing_appearance_uses_system(value):
    assert AppearancePreferences.from_dict(value).theme=="system"


@pytest.mark.parametrize("value", [None, {}, [], {"theme": "dark"},
                                   {"quota_style": False}, {"quota_style": []},
                                   {"quota_style": "other"}])
def test_missing_or_invalid_quota_style_uses_default(value):
    assert AppearancePreferences.from_dict(value).quota_style == "default"


def test_quota_style_and_theme_fall_back_independently():
    assert AppearancePreferences.from_dict({"theme": "dark", "quota_style": 1}) == AppearancePreferences("dark")
    assert AppearancePreferences.from_dict({"theme": [], "quota_style": "ring"}) == AppearancePreferences(
        "system", "ring")


@pytest.mark.parametrize("mode",["light","dark","system"])
@pytest.mark.parametrize("quota_style", ["default", "ring"])
def test_appearance_roundtrip_is_independent_of_account_files(tmp_path, mode, quota_style):
    storage=Storage(tmp_path)
    storage.config_path.write_text("existing account settings",encoding="utf-8")
    storage.widget_path.write_text("existing widget settings",encoding="utf-8")
    (tmp_path / 'snapshot.json').write_text("existing snapshot",encoding="utf-8")
    preferences = AppearancePreferences(mode, quota_style)
    storage.save_appearance(preferences)
    assert storage.load_appearance() == preferences
    assert storage.config_path.read_text()=="existing account settings"
    assert storage.widget_path.read_text()=="existing widget settings"
    assert (tmp_path / 'snapshot.json').read_text()=="existing snapshot"


def test_corrupt_appearance_recovers_without_rewriting_file(tmp_path):
    storage=Storage(tmp_path)
    storage.appearance_path.write_text("{broken",encoding="utf-8")
    assert storage.load_appearance().theme=="system"
    assert storage.appearance_path.read_text()=="{broken"


def test_system_selection_and_failed_registry_access():
    with patch("token_plan_monitor.core.appearance.system_theme",return_value="dark"):
        assert resolve_theme("system") is DARK
        assert resolve_theme("light") is LIGHT
    with patch("token_plan_monitor.core.appearance.winreg") as registry:
        registry.OpenKey.side_effect=OSError
        assert system_theme()=="light"


def luminance(colour):
    values=[v/255 for v in bytes.fromhex(colour[1:])]
    linear=[v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in values]
    return sum(v*w for v,w in zip(linear,(0.2126,0.7152,0.0722)))


@pytest.mark.parametrize("theme",[LIGHT,DARK])
def test_body_text_contrast(theme):
    for text in ("text","muted"):
        for background in ("surface","card"):
            first,second=sorted([luminance(theme.colors[text]),luminance(theme.colors[background])])
            assert (second+0.05)/(first+0.05)>=4.5


@pytest.mark.parametrize("theme", [LIGHT, DARK])
def test_subagent_tokens_clear_wcag_aa_contrast(theme):
    for bg in ("card", "surface", "subagent_surface"):
        first, second = sorted([luminance(theme.colors["subagent"]), luminance(theme.colors[bg])])
        assert (second + 0.05) / (first + 0.05) >= 4.5, (theme.name, bg)


@pytest.mark.parametrize("theme",[LIGHT,DARK])
def test_primary_button_text_contrast(theme):
    for key in ("button_top","button_bottom","button_hover","button_pressed"):
        first,second=sorted([luminance(theme.colors["button_text"]),luminance(theme.colors[key])])
        assert (second+0.05)/(first+0.05)>=4.5


def test_font_selection_prefers_local_apple_fonts_and_handles_missing_families():
    from token_plan_monitor.core.appearance import installed_fonts
    assert installed_fonts(("Segoe UI", "Microsoft YaHei UI", "SF Pro Text", "PingFang SC")) == ("PingFang SC", "SF Pro Text")
    assert installed_fonts(()) == ("Microsoft YaHei UI", "Segoe UI")
    assert installed_fonts(("sf pro display", "苹方-简")) == ("苹方-简", "sf pro display")
    assert installed_fonts(("Segoe UI", "Segoe UI Variable Text", "Microsoft YaHei UI")) == (
        "Microsoft YaHei UI", "Segoe UI Variable Text"
    )


@pytest.mark.parametrize("theme", [LIGHT, DARK])
def test_surface_and_status_pill_wcag_aa_contrast(theme):
    for bg in ("well_inset", "hud_slot", "hud_slot_active", "island_surface"):
        for text in ("text", "muted"):
            first, second = sorted([luminance(theme.colors[text]), luminance(theme.colors[bg])])
            assert (second + 0.05) / (first + 0.05) >= 4.5, (theme.name, text, bg)
    for role in ("ok", "warning", "error", "info", "muted"):
        fg = theme.colors[f"status_{role}_text"]
        bg = theme.colors[f"status_{role}_tint"]
        first, second = sorted([luminance(fg), luminance(bg)])
        assert (second + 0.05) / (first + 0.05) >= 4.5, (theme.name, role)


@pytest.mark.parametrize("theme", [LIGHT, DARK])
def test_ui_overhaul_tokens_wcag_aa_and_segmented_elevation(theme):
    c = theme.colors
    assert "text_tertiary" in c
    for bg in ("surface", "card", "well_inset", "hud_slot", "hud_slot_active", "island_surface"):
        first, second = sorted([luminance(c["text_secondary"]), luminance(c[bg])])
        assert (second + 0.05) / (first + 0.05) >= 4.5, (theme.name, "text_secondary", bg)
    card_lum = luminance(c["card"])
    c_text = (max(luminance(c["text"]), card_lum) + 0.05) / (min(luminance(c["text"]), card_lum) + 0.05)
    c_sec = (max(luminance(c["text_secondary"]), card_lum) + 0.05) / (min(luminance(c["text_secondary"]), card_lum) + 0.05)
    c_muted = (max(luminance(c["muted"]), card_lum) + 0.05) / (min(luminance(c["muted"]), card_lum) + 0.05)
    assert c_text / c_sec >= 1.5
    assert c_sec / c_muted >= 1.5
    for pair in (
        (c["danger_text"], c["danger_bg"]),
        (c["text"], c["sec_btn_bg"]),
        (c["text"], c["card_sec_btn_bg"]),
    ):
        first, second = sorted([luminance(pair[0]), luminance(pair[1])])
        assert (second + 0.05) / (first + 0.05) >= 4.5, (theme.name, pair)
    # Segmented thumb must always be brighter than track so active tab reads elevated in both Light and Dark.
    assert luminance(c["seg_thumb"]) > luminance(c["seg_track"]), theme.name


def test_installed_latin_semibold_font_selection():
    from token_plan_monitor.core.appearance import installed_latin_semibold_font

    assert installed_latin_semibold_font(("Segoe UI", "Segoe UI Semibold", "Segoe UI Variable Text Semibold")) == "Segoe UI Variable Text Semibold"
    assert installed_latin_semibold_font(("Segoe UI", "Segoe UI Semibold")) == "Segoe UI Semibold"
    assert installed_latin_semibold_font(()) == "Segoe UI"
