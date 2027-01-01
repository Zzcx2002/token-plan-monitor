#![forbid(unsafe_code)]

//! Wave R11 `ui-snapshot` scene registry, palette-isolation, and Pass-2 opaque tooltip tests.

use std::collections::HashSet;

use crate::main_window::chrome::layout_hover_tooltip;
use crate::render::palette_presets::palette_id_for_state;
use crate::state_dashboard::PaletteId;
use crate::surfaces::snapshot_hooks::{render_island_snapshot, RawSurfaceFrame};
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::{build_snapshot_scenes, SnapshotScene};
use crate::ui_snapshot_scenes_r11::{
    crossfilter_tooltip_spec, heatmap_hover_tooltip, r11_island_isolation_state,
};

fn px_rgba(f: &RawSurfaceFrame, x: u32, y: u32) -> (u8, u8, u8, u8) {
    assert!(x < f.width && y < f.height);
    let i = ((y * f.width + x) * 4) as usize;
    (f.bgra[i + 2], f.bgra[i + 1], f.bgra[i], f.bgra[i + 3])
}

fn count_rgb_bgra(bgra: &[u8], rgb: (u8, u8, u8)) -> usize {
    bgra.as_chunks::<4>()
        .0
        .iter()
        .filter(|p| p[2] == rgb.0 && p[1] == rgb.1 && p[0] == rgb.2)
        .count()
}

fn assert_tooltip_opaque_bg(f: &RawSurfaceFrame, rect: [f32; 4], rgb: (u8, u8, u8)) {
    let (tx, ty, tw, th) = (rect[0], rect[1], rect[2], rect[3]);
    assert!(
        tx >= 0.0 && ty >= 0.0,
        "tooltip rect out of bounds: {rect:?}"
    );
    assert!(
        (tx + tw) <= f.width as f32 && (ty + th) <= f.height as f32,
        "tooltip rect exceeds frame: {rect:?} frame={}x{}",
        f.width,
        f.height
    );
    let x0 = (tx + tw * 0.45) as u32;
    let x1 = (tx + tw - 5.0).max(x0 as f32 + 1.0) as u32;
    let y0 = (ty + 3.0) as u32;
    let y1 = (ty + 5.0).max(y0 as f32 + 1.0) as u32;
    let mut total = 0usize;
    let mut exact = 0usize;
    for y in y0..=y1 {
        for x in x0..x1 {
            let (r, g, b, a) = px_rgba(f, x, y);
            assert_eq!(a, 255, "tooltip sample alpha must be 255 at ({x},{y})");
            total += 1;
            if (r, g, b) == rgb {
                exact += 1;
            }
        }
    }
    assert!(
        total > 0 && exact * 100 >= total * 85,
        "tooltip fill color mismatch in {rect:?}"
    );
    let mut bg_px = 0usize;
    for y in ty as u32..(ty + th) as u32 {
        for x in tx as u32..(tx + tw) as u32 {
            let (r, g, b, a) = px_rgba(f, x, y);
            if a == 255 && (r, g, b) == rgb {
                bg_px += 1;
            }
        }
    }
    assert!(
        bg_px >= 500,
        "expected solid tooltip panel, found {bg_px} bg pixels in {rect:?}"
    );
}

#[test]
fn r11_30_new_scenes_153_total_all_16_groups_and_gate7_alpha() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 182);
    let mut ids = HashSet::new();
    for s in &scenes {
        assert!(ids.insert(s.id.as_str()), "duplicate scene id {}", s.id);
    }

    let group_exact = [
        ("overview_r11_bento", 2usize),
        ("overview_r11_bento_narrow_640", 1),
        ("overview_r11_classic", 1),
        ("tokens_r11_bento_crossfilter", 2),
        ("tokens_r11_heatmap_expanded", 1),
        ("settings_r11_account_wide_1280", 2),
        ("settings_r11_prefs_ultrawide_1440", 1),
        ("settings_r11_account_rail_920", 1),
        ("hookup_r11_9cli_3col_1280", 2),
        ("hookup_r11_wide_1440_drawer", 1),
        ("history_r11_metered_wide_1280", 1),
        ("history_r11_plans_wide_1440", 1),
        ("overview_tokens_r11_ultrawide_1440", 1),
        ("collapse_seam_840_to_799", 1),
    ];
    for (variant, expected) in group_exact {
        assert_eq!(
            scenes.iter().filter(|s| s.variant == variant).count(),
            expected,
            "variant {variant} count mismatch"
        );
    }
    for slug in ["graphite", "indigo", "teal", "warm", "hc"] {
        let prefix = format!("palette_r11_{slug}");
        let matching: Vec<&SnapshotScene> = scenes
            .iter()
            .filter(|s| s.variant.starts_with(&prefix))
            .collect();
        assert_eq!(matching.len(), 2, "{prefix} must have L and D");
        assert!(
            matching.iter().any(|s| s.theme == "light")
                && matching.iter().any(|s| s.theme == "dark")
        );
    }
    assert_eq!(
        scenes
            .iter()
            .filter(|s| s.variant.starts_with("island_r11_palette_isolation"))
            .count(),
        2
    );

    let all_variants: Vec<&'static str> = group_exact
        .iter()
        .map(|(v, _)| *v)
        .chain([
            "palette_r11_graphite",
            "palette_r11_indigo",
            "palette_r11_teal",
            "palette_r11_warm",
            "palette_r11_hc",
        ])
        .collect();
    let r11_scenes: Vec<SnapshotScene> = scenes
        .into_iter()
        .filter(|s| {
            all_variants.contains(&s.variant)
                || s.variant.starts_with("island_r11_palette_isolation")
        })
        .collect();
    assert_eq!(r11_scenes.len(), 30);

    let renderer = SharedRenderer::new();
    for scene in r11_scenes {
        let surface = scene.surface;
        let (wd, hd, f) = (scene.render)(&renderer)?;
        match surface {
            "main" => {
                assert_eq!((wd, hd), (f.width as f64, f.height as f64));
                assert!(f.opaque, "main frame must be opaque: {}", scene.variant);
                assert!(
                    f.bgra.as_chunks::<4>().0.iter().all(|px| px[3] == 255),
                    "Gate #7 alpha == 255 violated in {}",
                    scene.variant
                );
            }
            "island" => {
                assert_eq!(scene.theme, "dark");
                assert_eq!(
                    (f.width, f.height),
                    (416, 364),
                    "island physical size must be 416x364"
                );
                let n = count_rgb_bgra(&f.bgra, (20, 22, 27));
                assert!(
                    n > 1000,
                    "{} island missing #14161B pixels ({n})",
                    scene.variant
                );
            }
            other => return Err(format!("unexpected R11 surface {other}")),
        }
    }
    Ok(())
}

#[test]
fn island_strictly_14161b_and_byte_identical_across_palettes() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let base = (*crate::state_fixtures::fixture_view_state(true, false)).clone();
    let st_blue = r11_island_isolation_state(&base, PaletteId::Blue);
    let st_warm = r11_island_isolation_state(&base, PaletteId::Warm);
    let st_hc = r11_island_isolation_state(&base, PaletteId::Hc);
    assert_eq!(palette_id_for_state(&st_blue), PaletteId::Blue);
    assert_eq!(palette_id_for_state(&st_warm), PaletteId::Warm);
    assert_eq!(palette_id_for_state(&st_hc), PaletteId::Hc);

    let renderer = SharedRenderer::new();
    let (w0, h0, f0) = render_island_snapshot(&st_blue, &renderer, true, true, false, 100)?;
    let (_, _, f_warm) = render_island_snapshot(&st_warm, &renderer, true, true, false, 100)?;
    let (_, _, f_hc) = render_island_snapshot(&st_hc, &renderer, true, true, false, 100)?;
    assert_eq!(
        (f0.width, f0.height),
        (416, 364),
        "island physical size 416x364"
    );
    assert!(w0 < f0.width as f64 && h0 < f0.height as f64);
    assert_eq!(
        f0.bgra, f_warm.bgra,
        "island pixels changed under Warm palette"
    );
    assert_ne!(
        f0.bgra, f_hc.bgra,
        "HIG-21 requires solid #9AA0B0 border on dark island under Hc palette"
    );
    assert!(count_rgb_bgra(&f_hc.bgra, (0x9A, 0xA0, 0xB0)) > 100);
    assert!(count_rgb_bgra(&f_hc.bgra, (20, 22, 27)) > 1000);
    Ok(())
}

#[test]
fn pass2_crossfilter_and_heatmap_tooltips_opaque_255() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut picked = Vec::new();
    for s in build_snapshot_scenes() {
        if s.variant == "tokens_r11_bento_crossfilter" || s.variant == "tokens_r11_heatmap_expanded"
        {
            picked.push(s);
        }
    }
    assert_eq!(picked.len(), 3);
    for scene in picked {
        let theme = scene.theme;
        let is_hm = scene.variant == "tokens_r11_heatmap_expanded";
        let (_, _, f) = (scene.render)(&renderer)?;
        if is_hm {
            assert_eq!(theme, "dark");
            let (_, lines, ax, ay) = heatmap_hover_tooltip(0, 73);
            let spec = layout_hover_tooltip(&lines, ax, ay, 920.0, 760.0)
                .ok_or_else(|| "heatmap tooltip layout none".to_string())?;
            assert_tooltip_opaque_bg(&f, spec.rect, (39, 52, 52));
        } else {
            let cf_dark = theme == "dark";
            let cf_base = crate::state_fixtures::fixture_view_state(cf_dark, false);
            let (lines, hx, hy) = crossfilter_tooltip_spec(&cf_base, cf_dark);
            let spec = layout_hover_tooltip(&lines, hx, hy, 920.0, 640.0)
                .ok_or_else(|| "crossfilter tooltip layout none".to_string())?;
            let rgb = if theme == "dark" {
                (42, 46, 56)
            } else {
                (255, 255, 255)
            };
            assert_tooltip_opaque_bg(&f, spec.rect, rgb);
        }
    }
    Ok(())
}

#[test]
fn crossfilter_tooltip_spec_matches_hovered_bucket_and_print_rects() -> Result<(), String> {
    use crate::main_window::bento_tokens::split_62_38;
    use crate::main_window::bento_tokens_trend::{
        build_trend_buckets, trend_hover_bucket_index, trend_plot_geom,
    };
    use crate::main_window::controls::format_tokens_compact;
    use crate::state_dashboard::{DashboardDensity, DashboardViewData};
    use crate::state_m3::TokenStatsViewData;
    use crate::ui_snapshot_scenes_r11::{crossfilter_tab_state, r11_rich_state};

    for is_dark in [false, true] {
        let base = crate::state_fixtures::fixture_view_state(is_dark, false);
        let (lines, hx, hy) = crossfilter_tooltip_spec(&base, is_dark);
        assert_eq!(lines.len(), 3);
        assert!(lines[0].ends_with(" 用量明细"));
        assert!(!lines[1].contains("NaN"));
        assert_eq!(hy, 416.0);
        let st = r11_rich_state(&base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
        let (lw, _) = split_62_38(832.0);
        let (plot_x, plot_w) = trend_plot_geom(72.0, lw);
        assert!((hx - (plot_x + plot_w * 0.45)).abs() < 0.01);
        let default_dash = DashboardViewData::default();
        let dash = st
            .m3
            .as_ref()
            .map(|m| &m.dashboard)
            .unwrap_or(&default_dash);
        let default_stats = TokenStatsViewData::default();
        let stats = st
            .m3
            .as_ref()
            .map(|m| &m.token_stats)
            .unwrap_or(&default_stats);
        let ts = crossfilter_tab_state(hx);
        assert_eq!(ts.range, crate::state_m3::TokenRange::Today);
        let buckets = build_trend_buckets(dash, &ts, stats);
        let bi = trend_hover_bucket_index(hx, plot_x, plot_w, buckets.len())
            .ok_or_else(|| "hover bucket index none".to_string())?;
        let b = &buckets[bi];
        assert!(b.total() > 0, "hovered bucket must be non-empty");
        assert_eq!(lines[0], format!("{} 用量明细", b.label));
        assert_eq!(
            lines[1],
            format!("Token 合计 {}", format_tokens_compact(b.total()))
        );
        assert_eq!(
            lines[2],
            format!(
                "输入 {} · 输出 {} · 缓存读 {}",
                format_tokens_compact(b.input),
                format_tokens_compact(b.output),
                format_tokens_compact(b.cache_read)
            )
        );
        assert!(!lines[1].contains("186.4K") || format_tokens_compact(b.total()) == "186.4K");
    }

    let base_d = crate::state_fixtures::fixture_view_state(true, false);
    let (lines, hx, hy) = crossfilter_tooltip_spec(&base_d, true);
    let spec_cf = layout_hover_tooltip(&lines, hx, hy, 920.0, 640.0)
        .ok_or_else(|| "cf spec none".to_string())?;
    assert!(
        spec_cf.rect[1] + spec_cf.rect[3] <= 430.0,
        "crossfilter tooltip must stay clear of X-axis ticks: {:?}",
        spec_cf.rect
    );
    let (_, hm_lines, hmx, hmy) = heatmap_hover_tooltip(0, 73);
    let spec_hm = layout_hover_tooltip(&hm_lines, hmx, hmy, 920.0, 760.0)
        .ok_or_else(|| "hm spec none".to_string())?;
    println!(
        "R11_C5_TOOLTIP_RECTS_JSON={{\"crossfilter\":[{}, {}, {}, {}],\"heatmap\":[{}, {}, {}, {}]}}",
        spec_cf.rect[0], spec_cf.rect[1], spec_cf.rect[2], spec_cf.rect[3],
        spec_hm.rect[0], spec_hm.rect[1], spec_hm.rect[2], spec_hm.rect[3]
    );
    Ok(())
}
