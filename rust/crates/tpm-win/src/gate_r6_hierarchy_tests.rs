#![forbid(unsafe_code)]

//! Wave R6 automated hierarchy, contrast, typography, and 91-scene pixel gates (R6-1/2/3 + R9).

use tpm_core::presentation::{mix_rgb, parse_hex_rgb, DARK_PALETTE, LIGHT_PALETTE};

use crate::render::layout_kit::TypeTier;
use crate::surfaces::island_geom::ISLAND_DARK;
use crate::win32_sys::dwrite::text_box_max_h_dp;

fn srgb_to_lin(c: u8) -> f64 {
    let v = f64::from(c) / 255.0;
    if v <= 0.03928 {
        v / 12.92
    } else {
        ((v + 0.055) / 1.055).powf(2.4)
    }
}

fn rel_luminance(rgb: (u8, u8, u8)) -> f64 {
    0.2126 * srgb_to_lin(rgb.0) + 0.7152 * srgb_to_lin(rgb.1) + 0.0722 * srgb_to_lin(rgb.2)
}

fn contrast_ratio(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
    let (la, lb) = (rel_luminance(a), rel_luminance(b));
    let (hi, lo) = if la >= lb { (la, lb) } else { (lb, la) };
    (hi + 0.05) / (lo + 0.05)
}

fn hex(s: &str) -> (u8, u8, u8) {
    parse_hex_rgb(s).unwrap_or((0, 0, 0))
}

const fn arr_to_tup(c: [u8; 3]) -> (u8, u8, u8) {
    (c[0], c[1], c[2])
}

fn blend_over(fg: (u8, u8, u8), bg: (u8, u8, u8), alpha: u8) -> (u8, u8, u8) {
    let a = f64::from(alpha) / 255.0;
    let ch = |f: u8, b: u8| -> u8 { (f64::from(f) * a + f64::from(b) * (1.0 - a)).round() as u8 };
    (ch(fg.0, bg.0), ch(fg.1, bg.1), ch(fg.2, bg.2))
}

#[test]
fn gate_r6_1_palette_wcag_aa_hierarchy_contrasts() {
    let light_l0_l1 = contrast_ratio(hex(LIGHT_PALETTE.surface), hex(LIGHT_PALETTE.card));
    assert!(light_l0_l1 >= 1.10, "Light L0->L1={light_l0_l1:.3}");
    let l0_light_bot = crate::main_window::render_sync::l0_bottom_color(false);
    let l0_dark_bot = crate::main_window::render_sync::l0_bottom_color(true);
    let l0_light_tup = (
        (l0_light_bot.red() * 255.0).round() as u8,
        (l0_light_bot.green() * 255.0).round() as u8,
        (l0_light_bot.blue() * 255.0).round() as u8,
    );
    let l0_dark_tup = (
        (l0_dark_bot.red() * 255.0).round() as u8,
        (l0_dark_bot.green() * 255.0).round() as u8,
        (l0_dark_bot.blue() * 255.0).round() as u8,
    );
    assert_eq!(l0_light_tup, (0xEC, 0xEE, 0xF2));
    assert_eq!(l0_dark_tup, (0x16, 0x16, 0x18));
    assert_eq!(DARK_PALETTE.hover, "#2F3036");
    assert_eq!(DARK_PALETTE.hud_slot_active, "#243247");
    let light_l0_l1_bot = contrast_ratio(l0_light_tup, hex(LIGHT_PALETTE.card_bottom));
    assert!(
        light_l0_l1_bot >= 1.11,
        "Light L0_bot->L1_bot={light_l0_l1_bot:.3}"
    );
    // D-37 concentric radii invariants via constants only.
    let island_outer_r = crate::surfaces::island_geom::ISLAND_EXPANDED_RADIUS_DP as f32;
    let island_pad = crate::surfaces::island_geom::ISLAND_PAD_DP as f32;
    let island_inner_r = crate::render::layout_kit::nested_radius_dp(island_outer_r, island_pad);
    assert!(island_outer_r > island_inner_r && island_inner_r >= 4.0);
    let card_r = crate::render::layout_kit::Space::CARD_R;
    let inner_card_r =
        crate::render::layout_kit::nested_radius_dp(card_r, crate::render::layout_kit::Space::XXS);
    assert!(card_r > inner_card_r && inner_card_r >= 4.0);

    let dark_l0_l1 = contrast_ratio(hex(DARK_PALETTE.surface), hex(DARK_PALETTE.card));
    assert!(dark_l0_l1 >= 1.12, "Dark L0->L1={dark_l0_l1:.3}");
    let dark_l0_l1_top = contrast_ratio(hex(DARK_PALETTE.surface), hex(DARK_PALETTE.card_top));
    assert!(
        dark_l0_l1_top >= 1.20,
        "Dark L0->L1_top={dark_l0_l1_top:.3}"
    );
    let dark_l0_l1_bot = contrast_ratio(hex(DARK_PALETTE.surface), hex(DARK_PALETTE.card_bottom));
    assert!(
        dark_l0_l1_bot >= 1.11,
        "Dark L0->L1_bot={dark_l0_l1_bot:.3}"
    );
    // R8-2B checked checkbox border (`palette.accent` >= 3.0:1 non-text WCAG AA) & checkmark fill.
    let dark_cb_top = contrast_ratio(hex(DARK_PALETTE.accent), hex(DARK_PALETTE.card_top));
    let dark_cb_card = contrast_ratio(hex(DARK_PALETTE.accent), hex(DARK_PALETTE.card));
    let light_cb_card = contrast_ratio(hex(LIGHT_PALETTE.accent), hex(LIGHT_PALETTE.card));
    let dark_btn_fg = contrast_ratio(hex(DARK_PALETTE.button_text), hex(DARK_PALETTE.button_top));
    let light_btn_fg = contrast_ratio(
        hex(LIGHT_PALETTE.button_text),
        hex(LIGHT_PALETTE.button_top),
    );
    assert!(dark_cb_top >= 4.5, "Dark accent/card_top={dark_cb_top:.2}");
    assert!(dark_cb_card >= 4.5, "Dark accent/card={dark_cb_card:.2}");
    assert!(light_cb_card >= 3.5, "Light accent/card={light_cb_card:.2}");
    assert!(dark_btn_fg >= 4.5, "Dark button_text/top={dark_btn_fg:.2}");
    assert!(
        light_btn_fg >= 4.5,
        "Light button_text/top={light_btn_fg:.2}"
    );

    let dark_br = hex(DARK_PALETTE.border);
    for (name, fill_hex, dot_hex) in [
        (
            "steady",
            DARK_PALETTE.hud_slot_active,
            DARK_PALETTE.status_info_dot,
        ),
        (
            "tight",
            DARK_PALETTE.status_warning_tint,
            DARK_PALETTE.status_warning_dot,
        ),
        (
            "critical",
            DARK_PALETTE.status_error_tint,
            DARK_PALETTE.status_error_dot,
        ),
    ] {
        let rim = mix_rgb(dark_br, hex(dot_hex), 0.40);
        let cr = contrast_ratio(rim, hex(fill_hex));
        assert!(cr >= 1.20, "Dark L1 Active ({name}) border CR={cr:.3}");
    }

    let shell = arr_to_tup(ISLAND_DARK.shell);
    let border = arr_to_tup(ISLAND_DARK.border);
    let shell_cr = contrast_ratio(shell, border);
    assert!(
        shell_cr >= 1.36,
        "ISLAND_DARK shell/border CR={shell_cr:.3}"
    );

    let parent_row = arr_to_tup(ISLAND_DARK.parent_row);
    let parent_border = arr_to_tup(ISLAND_DARK.parent_border);
    let parent_fill_cr = contrast_ratio(shell, parent_row);
    let parent_rim_cr = contrast_ratio(parent_row, parent_border);
    assert!(
        parent_fill_cr >= 1.17,
        "ISLAND_DARK parent fill CR={parent_fill_cr:.3}"
    );
    assert!(
        parent_rim_cr >= 1.34,
        "ISLAND_DARK parent border CR={parent_rim_cr:.3}"
    );

    let appr_cr = contrast_ratio(
        arr_to_tup(ISLAND_DARK.approval_pill),
        arr_to_tup(ISLAND_DARK.approval_pill_text),
    );
    assert!(appr_cr >= 4.5, "Approval pill CR={appr_cr:.3}");

    let delta_cr = contrast_ratio(
        arr_to_tup(ISLAND_DARK.delta_bg),
        arr_to_tup(ISLAND_DARK.delta_text),
    );
    assert!(delta_cr >= 4.5, "+Delta CR={delta_cr:.3}");

    let ov_cr = contrast_ratio(shell, arr_to_tup(ISLAND_DARK.overflow_link));
    assert!(ov_cr >= 4.5, "Island overflow link CR={ov_cr:.3}");

    let light_link_cr = contrast_ratio(hex(LIGHT_PALETTE.card), hex(LIGHT_PALETTE.accent_link));
    assert!(
        light_link_cr >= 4.5,
        "Light accent_link CR={light_link_cr:.3}"
    );
    for bg_hex in [
        LIGHT_PALETTE.well_inset,
        LIGHT_PALETTE.surface,
        LIGHT_PALETTE.card,
    ] {
        let cr = contrast_ratio(hex(bg_hex), hex(LIGHT_PALETTE.accent_link));
        assert!(cr >= 5.5, "Light accent_link vs {bg_hex} CR={cr:.3}");
    }

    // D-37 text & muted contrast floors across worst-case containers.
    for bg_hex in [DARK_PALETTE.hover, DARK_PALETTE.hud_slot_active] {
        let bg = hex(bg_hex);
        assert!(contrast_ratio(bg, hex(DARK_PALETTE.text)) >= 12.0);
        assert!(contrast_ratio(bg, hex(DARK_PALETTE.text_secondary)) >= 7.5);
        assert!(contrast_ratio(bg, hex(DARK_PALETTE.muted)) >= 5.5);
        assert!(contrast_ratio(bg, hex(DARK_PALETTE.text_tertiary)) >= 5.5);
        assert!(contrast_ratio(bg, hex(DARK_PALETTE.sec_btn_disabled_fg)) >= 3.2);
    }
    assert!(
        contrast_ratio(
            hex(DARK_PALETTE.status_muted_tint),
            hex(DARK_PALETTE.status_muted_text)
        ) >= 5.5
    );
    let lw = hex(LIGHT_PALETTE.well_inset);
    assert!(contrast_ratio(lw, hex(LIGHT_PALETTE.text)) >= 12.0);
    assert!(contrast_ratio(lw, hex(LIGHT_PALETTE.text_secondary)) >= 7.5);
    assert!(contrast_ratio(lw, hex(LIGHT_PALETTE.muted)) >= 5.5);
    assert!(contrast_ratio(lw, hex(LIGHT_PALETTE.text_tertiary)) >= 5.5);
    assert!(contrast_ratio(lw, hex(LIGHT_PALETTE.sec_btn_disabled_fg)) >= 3.2);
    assert!(
        contrast_ratio(
            hex(LIGHT_PALETTE.status_muted_tint),
            hex(LIGHT_PALETTE.status_muted_text)
        ) >= 5.5
    );

    let dark_stops = [
        DARK_PALETTE.island_surface,
        DARK_PALETTE.surface,
        "#1F2024",
        DARK_PALETTE.card_bottom,
        DARK_PALETTE.card,
        DARK_PALETTE.card_top,
        DARK_PALETTE.card_elevated,
        DARK_PALETTE.hover,
    ];
    for bg_hex in dark_stops {
        let bg = hex(bg_hex);
        let openclaw_bg = blend_over((255, 255, 255), bg, ISLAND_DARK.openclaw_backing_alpha);
        let openclaw_cr = contrast_ratio(openclaw_bg, bg);
        assert!(
            openclaw_cr >= 3.024,
            "openclaw alpha={} backing CR={openclaw_cr:.3} < 3.024 on {bg_hex}",
            ISLAND_DARK.openclaw_backing_alpha
        );
    }
}

fn strip_rust_comments(src: &str) -> String {
    let bytes = src.as_bytes();
    let mut out = String::with_capacity(src.len());
    let mut i = 0usize;
    let mut block_depth = 0usize;
    while i < bytes.len() {
        if block_depth > 0 {
            if bytes[i] == b'/' && bytes.get(i + 1) == Some(&b'*') {
                block_depth += 1;
                i += 2;
            } else if bytes[i] == b'*' && bytes.get(i + 1) == Some(&b'/') {
                block_depth -= 1;
                i += 2;
            } else {
                if bytes[i] == b'\n' {
                    out.push('\n');
                }
                i += 1;
            }
        } else if bytes[i] == b'/' && bytes.get(i + 1) == Some(&b'/') {
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
        } else if bytes[i] == b'/' && bytes.get(i + 1) == Some(&b'*') {
            block_depth = 1;
            i += 2;
        } else {
            out.push(bytes[i] as char);
            i += 1;
        }
    }
    out
}

fn find_fractional_font_after_role(src: &str) -> Option<&'static str> {
    let stripped = strip_rust_comments(src);
    let compact: String = stripped
        .chars()
        .filter(|c| !c.is_ascii_whitespace())
        .collect();
    let mut rest = compact.as_str();
    while let Some(pos) = rest.find("TextRole::") {
        let after = &rest[pos + "TextRole::".len()..];
        if let Some(comma) = after.find(',') {
            let val = &after[comma + 1..];
            for pat in ["9.5", "10.5", "11.5", "14.5"] {
                if let Some(tail) = val.strip_prefix(pat) {
                    if tail.starts_with([',', ')', ';']) {
                        return Some(pat);
                    }
                }
            }
            rest = after;
        } else {
            break;
        }
    }
    None
}

#[test]
fn gate_r6_2_pure_integer_typography_and_max_h_zero_clip() {
    let tiers = [
        TypeTier::HeroBar,
        TypeTier::HeroRing,
        TypeTier::HeroRingCompact,
        TypeTier::HeroMetered,
        TypeTier::Title,
        TypeTier::Body,
        TypeTier::Meta,
    ];
    for t in tiers {
        let dp = t.font_dp();
        assert!(dp >= 10.0, "TypeTier {t:?} below 10dp floor: {dp}");
        assert!(
            dp.fract().abs() < 1e-6,
            "TypeTier {t:?} is non-integer: {dp}"
        );
        let mh = text_box_max_h_dp(dp);
        assert!(
            mh >= 18.0 && mh >= dp * 1.45 - 1e-4,
            "TypeTier {t:?} max_h={mh} clips font_dp={dp}"
        );
    }

    // Scanner self-test: catches multi-line tuple fractional font literal while ignoring comments.
    assert_eq!(
        find_fractional_font_after_role("(\n  TextRole::Body,\n  10.5,\n)"),
        Some("10.5")
    );
    assert_eq!(
        find_fractional_font_after_role("// TextRole::Body, 10.5,\n(TextRole::Body,\n 11.0,)"),
        None
    );

    // Verify zero `.5` font_dp literals remain in Card / Island / HoverPreview renderers.
    let manifest = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/surfaces");
    for name in [
        "card_chips.rs",
        "card_chrome.rs",
        "card_render.rs",
        "card_render_metered.rs",
        "hover_render.rs",
        "island_geom.rs",
        "island_render.rs",
        "island_render_expanded.rs",
    ] {
        let src = std::fs::read_to_string(manifest.join(name)).unwrap_or_default();
        if let Some(pat) = find_fractional_font_after_role(&src) {
            panic!("{name}: fractional font literal {pat} after TextRole");
        }
    }
}

#[cfg(feature = "ui-snapshot")]
#[test]
fn gate_r6_3_all_91_scenes_alpha_and_obsidian_island() -> Result<(), String> {
    use crate::surfaces::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
    use crate::surfaces::SharedRenderer;
    use crate::ui_snapshot_scenes::build_snapshot_scenes;

    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 91, "expected 91 scenes, got {}", scenes.len());

    let mut light_islands = 0usize;
    for scene in scenes {
        let (_w_dp, h_dp, frame) = (scene.render)(&renderer)?;
        let (w, h) = (frame.width as usize, frame.height as usize);
        assert!(w > 0 && h > 0, "{} has zero dimensions", scene.id);
        let alpha_at = |x: usize, y: usize| frame.bgra[(y * w + x) * 4 + 3];
        let bgr_at = |x: usize, y: usize| {
            let off = (y * w + x) * 4;
            (frame.bgra[off + 2], frame.bgra[off + 1], frame.bgra[off])
        };

        if frame.opaque {
            assert!(
                scene.surface == "card" || scene.surface == "main",
                "{} unexpected opaque surface",
                scene.id
            );
            for x in 0..w {
                assert_eq!(alpha_at(x, 0), 255, "{} top alpha at x={x}", scene.id);
                assert_eq!(
                    alpha_at(x, h - 1),
                    255,
                    "{} bottom alpha at x={x}",
                    scene.id
                );
            }
        } else {
            let mut outer_max = 0u8;
            for x in 0..w {
                outer_max = outer_max.max(alpha_at(x, 0)).max(alpha_at(x, h - 1));
            }
            for y in 0..h {
                outer_max = outer_max.max(alpha_at(0, y)).max(alpha_at(w - 1, y));
            }
            assert_eq!(
                outer_max, 0,
                "{} layered outer 1px max alpha={outer_max}",
                scene.id
            );

            if scene.surface == "island" && scene.theme == "light" {
                light_islands += 1;
                let scale = (f64::from(scene.dpi_pct) / 100.0).max(0.5);
                let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, scale) as usize;
                let inner_w = w.saturating_sub(pad * 2);
                let inner_h = h.saturating_sub(pad * 2);
                // Sample inside top-center Obsidian shell rim (away from text/icons/border).
                let sy = pad + (3.0 * scale).round().max(2.0) as usize;
                let sx = pad + inner_w / 2;
                assert!(sy < pad + inner_h, "{} bad sample y", scene.id);
                let (r, g, b) = bgr_at(sx, sy);
                let (tr, tg, tb) = arr_to_tup(ISLAND_DARK.shell);
                assert!(
                    (i32::from(r) - i32::from(tr)).abs() <= 4
                        && (i32::from(g) - i32::from(tg)).abs() <= 4
                        && (i32::from(b) - i32::from(tb)).abs() <= 4,
                    "{} expected Obsidian #14161B at ({sx},{sy}), got ({r},{g},{b}) (h_dp={h_dp})",
                    scene.id
                );
            }
        }
    }
    assert!(
        light_islands >= 5,
        "expected >=5 island__*__light* scenes, got {light_islands}"
    );
    Ok(())
}

#[test]
fn gate_r6_4_side_nav_spec_wcag_and_light_accent_non_text() {
    use crate::main_window::sidebar::SIDE_NAV_SPEC;
    use crate::render::surface_tokens::{rgb_tuple, SIDEBAR_DARK, SIDEBAR_LIGHT};

    let s = SIDE_NAV_SPEC;
    assert_eq!(s.expanded_w, 184.0);
    assert_eq!(s.rail_w, 56.0);
    assert_eq!(s.auto_collapse_w, 800.0);
    assert_eq!(s.auto_restore_w, 840.0);
    assert_eq!(s.item_h, 34.0);
    assert_eq!(s.item_r, 8.0);
    assert!(s.pad_x >= 8.0, "pad_x={} must clear HTLEFT", s.pad_x);
    assert_eq!(s.icon_exp, 16.0);
    assert_eq!(s.icon_rail, 18.0);
    assert_eq!(s.indicator_w, 3.0);
    assert_eq!(s.indicator_h, 16.0);
    assert_eq!(s.focus_w, 2.0);
    assert_eq!(s.lockup_icon, 24.0);
    assert_eq!(s.footer_btn_h, 30.0);

    let max_delta = |a: (u8, u8, u8), b: (u8, u8, u8)| {
        a.0.abs_diff(b.0)
            .max(a.1.abs_diff(b.1))
            .max(a.2.abs_diff(b.2))
    };
    for (name, tok, surf_hex) in [
        ("dark", &SIDEBAR_DARK, DARK_PALETTE.surface),
        ("light", &SIDEBAR_LIGHT, LIGHT_PALETTE.surface),
    ] {
        for (field, c) in [
            ("bg", tok.bg),
            ("hover_bg", tok.hover_bg),
            ("active_bg", tok.active_bg),
            ("active_fg", tok.active_fg),
            ("active_icon", tok.active_icon),
            ("indicator", tok.indicator),
            ("text", tok.text),
            ("muted", tok.muted),
            ("focus", tok.focus),
            ("divider", tok.divider),
            ("obsidian_outline", tok.obsidian_outline),
        ] {
            assert_eq!(c[3], 255, "{name}.{field} must be opaque");
        }
        if let Some(bd) = tok.active_border {
            assert_eq!(bd[3], 255, "{name}.active_border must be opaque");
        }
        assert!(
            max_delta(rgb_tuple(tok.bg), hex(surf_hex)) <= 6,
            "{name} sidebar bg must be within 6 sRGB of surface {surf_hex}"
        );
    }
    assert!(SIDEBAR_DARK.active_border.is_none());
    assert_eq!(SIDEBAR_LIGHT.active_bg, [0xFF, 0xFF, 0xFF, 255]);
    assert_eq!(SIDEBAR_LIGHT.active_border, Some([0xD2, 0xD8, 0xE2, 255]));

    let d = &SIDEBAR_DARK;
    assert!(contrast_ratio(rgb_tuple(d.text), rgb_tuple(d.bg)) >= 12.40);
    assert!(contrast_ratio(rgb_tuple(d.text), rgb_tuple(d.hover_bg)) >= 9.25);
    assert!(contrast_ratio(rgb_tuple(d.active_fg), rgb_tuple(d.active_bg)) >= 12.30);
    assert!(contrast_ratio(rgb_tuple(d.active_icon), rgb_tuple(d.active_bg)) >= 6.85);
    assert!(contrast_ratio(rgb_tuple(d.indicator), rgb_tuple(d.active_bg)) >= 4.55);
    assert!(contrast_ratio(rgb_tuple(d.muted), rgb_tuple(d.bg)) >= 9.00);
    assert!(contrast_ratio(rgb_tuple(d.focus), rgb_tuple(d.bg)) >= 8.75);
    assert!(contrast_ratio(rgb_tuple(d.focus), rgb_tuple(d.active_bg)) >= 6.45);
    assert!(contrast_ratio(rgb_tuple(d.obsidian_outline), rgb_tuple(d.bg)) >= 4.85);

    let l = &SIDEBAR_LIGHT;
    assert!(contrast_ratio(rgb_tuple(l.text), rgb_tuple(l.bg)) >= 11.30);
    assert!(contrast_ratio(rgb_tuple(l.text), rgb_tuple(l.hover_bg)) >= 10.60);
    assert!(contrast_ratio(rgb_tuple(l.active_fg), rgb_tuple(l.active_bg)) >= 18.40);
    assert!(contrast_ratio(rgb_tuple(l.active_icon), rgb_tuple(l.active_bg)) >= 6.75);
    assert!(contrast_ratio(rgb_tuple(l.indicator), rgb_tuple(l.active_bg)) >= 4.00);
    assert!(contrast_ratio(rgb_tuple(l.muted), rgb_tuple(l.bg)) >= 7.30);
    assert!(contrast_ratio(rgb_tuple(l.focus), rgb_tuple(l.bg)) >= 3.45);
    assert!(contrast_ratio(rgb_tuple(l.obsidian_outline), rgb_tuple(l.bg)) >= 3.10);

    // Light #007AFF non-text rule: fails AA normal-text (4.5:1) on #ECEEF2, allowed only for indicator/focus/icon.
    let blue = [0x00u8, 0x7A, 0xFF, 255];
    assert!(
        contrast_ratio(rgb_tuple(blue), rgb_tuple(l.bg)) < 4.5,
        "expected Light #007AFF on #ECEEF2 < 4.5:1 text threshold"
    );
    assert_ne!(l.text, blue);
    assert_ne!(l.active_fg, blue);
    assert_ne!(l.muted, blue);
    assert!(!l.text_hex.eq_ignore_ascii_case("#007AFF"));
    assert!(!l.active_fg_hex.eq_ignore_ascii_case("#007AFF"));
    assert!(!l.muted_hex.eq_ignore_ascii_case("#007AFF"));
    assert!(!LIGHT_PALETTE.accent_link.eq_ignore_ascii_case("#007AFF"));
    assert_eq!(l.indicator, blue);
    assert_eq!(l.focus, blue);
}
