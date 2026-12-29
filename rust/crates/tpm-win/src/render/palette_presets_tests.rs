#![forbid(unsafe_code)]

use super::*;
use crate::render::surface_tokens::{
    rgb_tuple, wcag_contrast_hex, wcag_contrast_rgb, L0_BOTTOM_DARK, L0_BOTTOM_LIGHT, SIDEBAR_DARK,
    SIDEBAR_LIGHT, SOFT_MAIN_DARK, SOFT_MAIN_LIGHT,
};
use tpm_core::presentation::parse_hex_rgb;

#[test]
fn blue_reuses_exact_legacy_statics_and_polarity_names_locked() {
    // `LIGHT_PALETTE` / `DARK_PALETTE` are `pub const` (not `static`); assert exact value equality
    // and stable returned address from the `const` lookup table.
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Blue),
        &LIGHT_PALETTE
    );
    assert_eq!(resolve_palette_preset(true, PaletteId::Blue), &DARK_PALETTE);
    assert!(std::ptr::eq(
        resolve_palette_preset(false, PaletteId::Blue),
        resolve_palette_preset(false, PaletteId::Blue)
    ));
    assert!(std::ptr::eq(
        resolve_palette_preset(true, PaletteId::Blue),
        resolve_palette_preset(true, PaletteId::Blue)
    ));
    assert_eq!(
        resolve_sidebar_tokens(false, PaletteId::Blue),
        &SIDEBAR_LIGHT
    );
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
fn alert_semantic_colors_stay_identical_across_all_12_presets() {
    for (is_dark, base) in [(false, &LIGHT_PALETTE), (true, &DARK_PALETTE)] {
        for id in PaletteId::ALL {
            let p = resolve_palette_preset(is_dark, id);
            assert_eq!(p.success, base.success);
            assert_eq!(p.warning, base.warning);
            assert_eq!(p.warning_start, base.warning_start);
            assert_eq!(p.error, base.error);
            assert_eq!(p.status_ok_dot, base.status_ok_dot);
            assert_eq!(p.status_ok_text, base.status_ok_text);
            assert_eq!(p.status_warning_dot, base.status_warning_dot);
            assert_eq!(p.status_warning_text, base.status_warning_text);
            assert_eq!(p.status_error_dot, base.status_error_dot);
            assert_eq!(p.status_error_text, base.status_error_text);
            assert_eq!(p.headroom_abundant, base.headroom_abundant);
            assert_eq!(p.headroom_abundant_start, base.headroom_abundant_start);
            assert_eq!(p.headroom_tight, base.headroom_tight);
            assert_eq!(p.headroom_tight_start, base.headroom_tight_start);
            assert_eq!(p.headroom_critical, base.headroom_critical);
            assert_eq!(p.headroom_critical_start, base.headroom_critical_start);
            assert_eq!(p.headroom_threshold, base.headroom_threshold);
            assert_eq!(p.danger_text, base.danger_text);
        }
    }
}

#[test]
fn all_12_presets_pass_wcag_21_and_hc_aaa_and_errata_hexes() -> Result<(), &'static str> {
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Teal).button_top,
        "#0B6E65"
    );
    assert_eq!(
        resolve_palette_preset(false, PaletteId::Teal).button_text,
        "#FFFFFF"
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
        "#78C8FF"
    );
    assert_eq!(
        resolve_palette_preset(true, PaletteId::Hc).button_text,
        "#000000"
    );

    for is_dark in [false, true] {
        for id in PaletteId::ALL {
            let p = resolve_palette_preset(is_dark, id);
            let sb = resolve_sidebar_tokens(is_dark, id);
            let min_text = if id == PaletteId::Hc { 7.0 } else { 4.5 };
            let min_acc = if id == PaletteId::Hc { 7.0 } else { 3.0 };
            let bgs = [
                ("l0", parse_hex_rgb(p.surface).ok_or("l0")?),
                ("sb", rgb_tuple(sb.bg)),
                ("l1", parse_hex_rgb(p.card).ok_or("l1")?),
                ("l2", parse_hex_rgb(p.well_inset).ok_or("l2")?),
            ];
            for (bg_name, bg_rgb) in bgs {
                for (fg_name, fg_hex) in [("tx", p.text), ("sub", p.muted), ("link", p.accent_link)]
                {
                    let r = wcag_contrast_rgb(parse_hex_rgb(fg_hex).ok_or(fg_name)?, bg_rgb);
                    assert!(
                        r >= min_text,
                        "{is_dark}/{id:?} {fg_name}({fg_hex}) vs {bg_name}: {r:.2} < {min_text}"
                    );
                }
                if bg_name != "l2" {
                    let ra = wcag_contrast_rgb(parse_hex_rgb(p.accent).ok_or("acc")?, bg_rgb);
                    assert!(
                        ra >= min_acc,
                        "{is_dark}/{id:?} acc({}) vs {bg_name}: {ra:.2} < {min_acc}",
                        p.accent
                    );
                }
            }
            for (bname, bhex) in [("btn_top", p.button_top), ("btn_bot", p.button_bottom)] {
                let rb = wcag_contrast_hex(p.button_text, bhex).ok_or("btn contrast")?;
                assert!(
                    rb >= min_text,
                    "{is_dark}/{id:?} btn_tx({}) vs {bname}({bhex}): {rb:.2} < {min_text}",
                    p.button_text
                );
            }
            for h in resolve_chart_colors(is_dark, id) {
                assert!(parse_hex_rgb(h).is_some(), "bad chart hex {h}");
            }
            for h in resolve_heatmap_colors(is_dark, id) {
                assert!(parse_hex_rgb(h).is_some(), "bad hm hex {h}");
            }
        }
    }
    Ok(())
}
