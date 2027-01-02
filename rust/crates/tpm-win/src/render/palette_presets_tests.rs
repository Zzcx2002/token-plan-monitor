#![forbid(unsafe_code)]

use super::*;
use crate::render::surface_tokens::{
    rgb_tuple, wcag_contrast_hex, wcag_contrast_rgb, L0_BOTTOM_DARK, L0_BOTTOM_LIGHT, SIDEBAR_DARK,
    SOFT_MAIN_DARK, SOFT_MAIN_LIGHT,
};
use tpm_core::presentation::parse_hex_rgb;

#[test]
fn polarity_names_and_blue_surface_tokens_locked() {
    assert_eq!(resolve_palette_preset(false, PaletteId::Blue).name, "light");
    assert_eq!(resolve_palette_preset(true, PaletteId::Blue).name, "dark");
    assert!(std::ptr::eq(
        resolve_palette_preset(false, PaletteId::Blue),
        resolve_palette_preset(false, PaletteId::Blue)
    ));
    assert!(std::ptr::eq(
        resolve_palette_preset(true, PaletteId::Blue),
        resolve_palette_preset(true, PaletteId::Blue)
    ));
    let blue_sb = resolve_sidebar_tokens(false, PaletteId::Blue);
    assert_eq!(blue_sb.active_icon, [0x00, 0x60, 0xD1, 255]);
    assert_eq!(blue_sb.indicator, [0x00, 0x60, 0xD1, 255]);
    assert_eq!(blue_sb.focus, [0x00, 0x60, 0xD1, 255]);
    assert_eq!(resolve_sidebar_tokens(true, PaletteId::Blue), &SIDEBAR_DARK);
    assert_eq!(
        resolve_soft_main_tokens(false, PaletteId::Blue),
        &SOFT_MAIN_LIGHT
    );
    assert_eq!(
        resolve_soft_main_tokens(true, PaletteId::Blue),
        &SOFT_MAIN_DARK
    );
    assert_eq!(resolve_l0_bottom(false, PaletteId::Blue), L0_BOTTOM_LIGHT);
    assert_eq!(resolve_l0_bottom(true, PaletteId::Blue), L0_BOTTOM_DARK);
    assert_eq!(
        resolve_card_outer_border_rgb(false, PaletteId::Blue),
        (0xDC, 0xE0, 0xE7)
    );
    assert_eq!(
        resolve_card_outer_border_rgb(true, PaletteId::Blue),
        (0x2B, 0x2D, 0x34)
    );
    for id in PaletteId::ALL {
        assert_eq!(resolve_palette_preset(false, id).name, "light");
        assert_eq!(resolve_palette_preset(true, id).name, "dark");
    }
}

#[test]
fn monochromatic_3step_replaces_green_and_alerts_stay_universal() {
    let std_warn_light = "#C76A00";
    let std_crit_light = "#C92A39";
    let std_warn_dark = "#F59E0B";
    let std_crit_dark = "#F87171";

    for id in PaletteId::ALL {
        let pl = resolve_palette_preset(false, id);
        let pd = resolve_palette_preset(true, id);
        let cl = resolve_chart_colors(false, id);
        let cd = resolve_chart_colors(true, id);
        // Healthy abundant/steady tones follow preset Tone-1/Tone-2 (no inherited green).
        assert_eq!(pl.headroom_abundant, cl[0], "light {id:?}");
        assert_eq!(pl.headroom_steady, cl[1], "light {id:?}");
        assert_eq!(pd.headroom_abundant, cd[0], "dark {id:?}");
        assert_eq!(pd.headroom_steady, cd[1], "dark {id:?}");
        assert_ne!(pl.headroom_abundant, "#34C759");
        assert_ne!(pd.headroom_abundant, "#4ADE80");
        // Standard presets share exact warn/crit bars; warm/hc use their §3.2 tuned stops.
        if !matches!(id, PaletteId::Warm | PaletteId::Hc) {
            assert_eq!(pl.headroom_tight, std_warn_light);
            assert_eq!(pl.headroom_critical, std_crit_light);
        }
        if id != PaletteId::Hc {
            assert_eq!(pd.headroom_tight, std_warn_dark);
            assert_eq!(pd.headroom_critical, std_crit_dark);
        }
        // 3-step window color resolver maps 5h/week/month to Tone-1/2/3 and <30%/<15% to warn/crit.
        assert_eq!(
            resolve_quota_window_color(false, id, "5h", 0, 80.0, "normal", "", pl),
            cl[0]
        );
        assert_eq!(
            resolve_quota_window_color(false, id, "周", 1, 54.0, "normal", "", pl),
            cl[1]
        );
        assert_eq!(
            resolve_quota_window_color(false, id, "月", 2, 70.0, "normal", "", pl),
            cl[2]
        );
        assert_eq!(
            resolve_quota_window_color(false, id, "5h", 0, 29.0, "normal", "", pl),
            pl.headroom_tight
        );
        assert_eq!(
            resolve_quota_window_color(true, id, "周", 1, 14.0, "normal", "", pd),
            pd.headroom_critical
        );
    }
}

#[test]
fn all_12_presets_pass_dashboard_v2_wcag_aa_and_hc_aaa() -> Result<(), &'static str> {
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Blue).accent_link,
        "#0056BD"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Blue).button_top,
        "#005EC9"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Teal).accent_link,
        "#0A665E"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Teal).button_top,
        "#0B6E65"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Hc).accent,
        "#083EA0"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Hc).muted,
        "#353840"
    );
    assert_eq!(
        resolve_palette_preset(true, PaletteId::Hc).accent,
        "#7CC9FF"
    );
    assert_eq!(
        resolve_palette_preset(true, PaletteId::Hc).button_text,
        "#000000"
    );

    for is_dark in [false, true] {
        for id in PaletteId::ALL {
            let p = resolve_palette_preset(is_dark, id);
            let min_text = if id == PaletteId::Hc { 7.0 } else { 4.5 };
            let min_gfx = if id == PaletteId::Hc { 4.5 } else { 3.0 };
            let card = parse_hex_rgb(p.card).ok_or("card")?;
            let well = parse_hex_rgb(p.well_inset).ok_or("well")?;
            let page = parse_hex_rgb(p.surface).ok_or("page")?;
            let hover = parse_hex_rgb(p.hover).ok_or("hover")?;

            for (bg_name, bg_rgb) in [
                ("page", page),
                ("card", card),
                ("well", well),
                ("hover", hover),
            ] {
                for (fg_name, fg_hex) in [
                    ("t1", p.text),
                    ("t4", p.text_secondary),
                    ("t5", p.muted),
                    ("link", p.accent_link),
                ] {
                    let r = wcag_contrast_rgb(parse_hex_rgb(fg_hex).ok_or(fg_name)?, bg_rgb);
                    assert!(
                        r >= min_text,
                        "{is_dark}/{id:?} {fg_name}({fg_hex}) vs {bg_name}: {r:.2} < {min_text}"
                    );
                }
            }
            let rb = wcag_contrast_hex(p.button_text, p.button_top).ok_or("btn")?;
            assert!(rb >= min_text, "{is_dark}/{id:?} btn {rb:.2} < {min_text}");

            let (tbg, tfg, tbdr) = resolve_tier_badge_colors(is_dark, id);
            let rt = wcag_contrast_hex(tfg, tbg).ok_or("tier")?;
            assert!(
                rt >= min_text,
                "{is_dark}/{id:?} tier badge {rt:.2} < {min_text}"
            );
            if id == PaletteId::Hc {
                assert!(tbdr.is_some());
                let br = wcag_contrast_rgb(parse_hex_rgb(p.border).ok_or("hc border")?, card);
                assert!(br >= 4.5, "{is_dark} HC border/card {br:.2} < 4.5");
            } else {
                assert!(tbdr.is_none());
            }

            let c = resolve_chart_colors(is_dark, id);
            for (ci, ch) in c.iter().enumerate() {
                let rc = wcag_contrast_rgb(parse_hex_rgb(ch).ok_or("chart")?, card);
                assert!(
                    rc >= min_gfx,
                    "{is_dark}/{id:?} c[{ci}]({ch})/card {rc:.2} < {min_gfx}"
                );
            }
            for h in resolve_heatmap_colors(is_dark, id) {
                assert!(parse_hex_rgb(h).is_some(), "bad hm hex {h}");
            }
            let sb = resolve_sidebar_tokens(is_dark, id);
            assert_eq!(sb.bg[3], 255);
            assert!(wcag_contrast_rgb(rgb_tuple(sb.text), rgb_tuple(sb.bg)) >= min_text);
            let lum = |(r, g, b): (u8, u8, u8)| {
                let c = |v: u8| {
                    let s = v as f64 / 255.0;
                    if s <= 0.03928 {
                        s / 12.92
                    } else {
                        ((s + 0.055) / 1.055).powf(2.4)
                    }
                };
                0.2126 * c(r) + 0.7152 * c(g) + 0.0722 * c(b)
            };
            assert!(
                lum(well) < lum(page) && lum(page) < lum(card),
                "{is_dark}/{id:?} luminance order well<page<card failed"
            );
            let ok_tint_r = wcag_contrast_hex(p.status_ok_text, p.status_ok_tint).ok_or("ok_t")?;
            let ok_card_r = wcag_contrast_hex(p.status_ok_text, p.card).ok_or("ok_c")?;
            assert!(
                ok_tint_r >= min_text && ok_card_r >= min_text,
                "{is_dark}/{id:?} ok contrast"
            );
        }
    }
    Ok(())
}

#[test]
fn hig23_hc_overrides_and_disabled_primary_buttons_meet_wcag() -> Result<(), &'static str> {
    let std_l_off = SOFT_MAIN_LIGHT.toggle_off_track;
    assert!(wcag_contrast_rgb((std_l_off[0], std_l_off[1], std_l_off[2]), (255, 255, 255)) >= 3.0);
    for (is_dark, card_hex) in [(false, "#FFFFFF"), (true, "#1D1E24")] {
        let p = resolve_palette_preset(is_dark, PaletteId::Hc);
        let card = parse_hex_rgb(card_hex).ok_or("card")?;
        for (lbl, fg) in [
            ("success", p.success),
            ("sec_btn_disabled_fg", p.sec_btn_disabled_fg),
        ] {
            let r = wcag_contrast_rgb(parse_hex_rgb(fg).ok_or(lbl)?, card);
            assert!(r >= 7.0, "hc {is_dark} {lbl} {fg}: {r:.2} < 7.0");
        }
        for (lbl, bd) in [
            ("danger_border", p.danger_border),
            ("warning_border", p.warning_border),
            ("sec_btn_border", p.sec_btn_border),
        ] {
            let r = wcag_contrast_rgb(parse_hex_rgb(bd).ok_or(lbl)?, card);
            assert!(r >= 4.5, "hc {is_dark} {lbl} {bd}: {r:.2} < 4.5");
        }
        let sb = resolve_sidebar_tokens(is_dark, PaletteId::Hc);
        let sm = resolve_soft_main_tokens(is_dark, PaletteId::Hc);
        assert!(wcag_contrast_rgb(rgb_tuple(sm.toggle_off_track), card) >= 4.5);
        assert!(wcag_contrast_rgb(rgb_tuple(sb.divider), card) >= 4.5);
        let (dbg, dfg) = resolve_disabled_primary_btn_colors(is_dark, PaletteId::Hc);
        assert!(wcag_contrast_hex(dfg, dbg).ok_or("hc dis")? >= 7.0);
        let (sbg, sfg) = resolve_disabled_primary_btn_colors(is_dark, PaletteId::Blue);
        assert!(wcag_contrast_hex(sfg, sbg).ok_or("std dis")? >= 4.5);
    }
    assert!(wcag_contrast_hex("#064E49", "#DDF3F1").ok_or("botL")? >= 7.0);
    assert!(wcag_contrast_hex("#7CF4FF", "#0F2A2E").ok_or("botD")? >= 7.0);
    assert!(wcag_contrast_hex("#6B2F04", "#FEF3C7").ok_or("ambL")? >= 7.0);
    assert!(wcag_contrast_hex("#FFD27D", "#2A1E08").ok_or("ambD")? >= 7.0);
    assert!(wcag_contrast_hex("#083EA0", "#E6EEFF").ok_or("ddL")? >= 7.0);
    assert!(wcag_contrast_hex("#93D5FF", "#132238").ok_or("ddD")? >= 7.0);
    assert!(wcag_contrast_hex("#0D4F26", "#E3F4E9").ok_or("savL")? >= 7.0);
    assert!(wcag_contrast_hex("#86EFAC", "#162E20").ok_or("savD")? >= 7.0);
    Ok(())
}
