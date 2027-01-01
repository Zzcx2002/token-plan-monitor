#![forbid(unsafe_code)]

//! Wave R10A automated gates (`G-R10-DROP`, `G-R10-SOFT`).

use std::fs;
use std::path::{Path, PathBuf};

use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::{parse_hex_rgb, resolve_palette, DARK_PALETTE, LIGHT_PALETTE};

use crate::main_window::body_clip;
use crate::main_window::chrome::{self, ExportToastSpec};
use crate::main_window::controls::{push_text, HitAction, HitRegion};
use crate::main_window::overlay::{
    layout_overlays, render_overlays_pass2, OverlayQueue, SelectPopupSpec,
};
use crate::main_window::sidebar_layout::{ShellLayout, SIDE_NAV_SPEC};
use crate::main_window::widgets::RailTooltipSpec;
use crate::main_window::MainWindowSurface;
use crate::render::brand_icons::BrandIconPool;
use crate::render::surface_tokens::{
    rgb_tuple, SIDEBAR_DARK, SIDEBAR_LIGHT, SOFT_MAIN_DARK, SOFT_MAIN_LIGHT,
};
use crate::state_m3::MainTab;
use crate::surfaces::dib_pixmap_mut;
use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::dwrite::{DWriteEngine, TextRole};
use crate::win32_sys::edit_host::EditFieldSpec;

pub(crate) fn srgb_lin(c: u8) -> f64 {
    let v = f64::from(c) / 255.0;
    if v <= 0.03928 {
        v / 12.92
    } else {
        ((v + 0.055) / 1.055).powf(2.4)
    }
}

pub(crate) fn cr(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
    let lum = |rgb: (u8, u8, u8)| {
        0.2126 * srgb_lin(rgb.0) + 0.7152 * srgb_lin(rgb.1) + 0.0722 * srgb_lin(rgb.2)
    };
    let (la, lb) = (lum(a), lum(b));
    (la.max(lb) + 0.05) / (la.min(lb) + 0.05)
}

pub(crate) fn hex_rgb(s: &str) -> Result<(u8, u8, u8), String> {
    parse_hex_rgb(s).ok_or_else(|| format!("bad hex: {s}"))
}

pub(crate) fn blend_over(fg: [u8; 4], bg: (u8, u8, u8)) -> (u8, u8, u8) {
    let a = f64::from(fg[3]) / 255.0;
    let ch = |f: u8, b: u8| (f64::from(f) * a + f64::from(b) * (1.0 - a)).round() as u8;
    (ch(fg[0], bg.0), ch(fg[1], bg.1), ch(fg[2], bg.2))
}

fn pixel_bgra(dib: &DibSurface, x: u32, y: u32) -> [u8; 4] {
    let off = y as usize * dib.stride_bytes() + x as usize * 4;
    let p = dib.pixels();
    [p[off], p[off + 1], p[off + 2], p[off + 3]]
}

fn collect_rs_non_test(dir: &Path, out: &mut Vec<PathBuf>) -> Result<(), String> {
    let mut entries = fs::read_dir(dir)
        .map_err(|e| e.to_string())?
        .map(|e| e.map(|x| x.path()).map_err(|er| er.to_string()))
        .collect::<Result<Vec<_>, _>>()?;
    entries.sort();
    for p in entries {
        if p.is_dir() {
            collect_rs_non_test(&p, out)?;
        } else if p.extension() == Some("rs".as_ref()) {
            let n = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
            if !n.ends_with("_tests.rs") && n != "canvas.rs" {
                out.push(p);
            }
        }
    }
    Ok(())
}

fn skip_raw_str(b: &[u8], i: usize) -> Option<usize> {
    let start = if b[i] == b'r' {
        i + 1
    } else if b[i] == b'b' && b.get(i + 1) == Some(&b'r') {
        i + 2
    } else {
        return None;
    };
    if i > 0 && (b[i - 1].is_ascii_alphanumeric() || b[i - 1] == b'_') {
        return None;
    }
    let mut j = start;
    while b.get(j) == Some(&b'#') {
        j += 1;
    }
    if b.get(j) != Some(&b'"') {
        return None;
    }
    let hashes = j - start;
    j += 1;
    while j < b.len() {
        if b[j] == b'"'
            && b[j + 1..].len() >= hashes
            && b[j + 1..j + 1 + hashes].iter().all(|&x| x == b'#')
        {
            return Some(j + 1 + hashes);
        }
        j += 1;
    }
    Some(b.len())
}

fn strip_comments_and_tests(src: &str) -> String {
    let b = src.as_bytes();
    let (mut i, mut bd, mut out) = (0usize, 0usize, String::with_capacity(src.len()));
    let (mut pend, mut td): (bool, Option<usize>) = (false, None);
    while i < b.len() {
        let pair = (b[i], b.get(i + 1).copied());
        if let Some(end) = skip_raw_str(b, i) {
            i = end;
            continue;
        }
        if b[i] == b'"' || pair == (b'b', Some(b'"')) {
            i += usize::from(b[i] == b'b') + 1;
            while i < b.len() {
                if b[i] == b'\\' {
                    i = (i + 2).min(b.len());
                } else if b[i] == b'"' {
                    i += 1;
                    break;
                } else {
                    i += 1;
                }
            }
            continue;
        }
        if b[i] == b'\'' {
            if b.get(i + 1) == Some(&b'\\') {
                if let Some(rel) = b[i + 2..].iter().take(10).position(|&c| c == b'\'') {
                    i += 2 + rel + 1;
                    continue;
                }
            } else if let Some(c) = src[i + 1..].chars().next() {
                if b.get(i + 1 + c.len_utf8()) == Some(&b'\'') {
                    i += 1 + c.len_utf8() + 1;
                    continue;
                }
            }
        }
        if pair == (b'/', Some(b'/')) {
            while i < b.len() && b[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if pair == (b'/', Some(b'*')) {
            let (mut d, mut j) = (1usize, i + 2);
            while j < b.len() && d > 0 {
                let p2 = (b[j], b.get(j + 1));
                if p2 == (b'/', Some(&b'*')) {
                    d += 1;
                    j += 2;
                } else if p2 == (b'*', Some(&b'/')) {
                    d -= 1;
                    j += 2;
                } else {
                    j += 1;
                }
            }
            i = j;
            continue;
        }
        if pair == (b'#', Some(b'[')) && td.is_none() {
            let (mut j, mut ad) = (i + 2, 1usize);
            while j < b.len() && ad > 0 {
                ad += usize::from(b[j] == b'[');
                ad -= usize::from(b[j] == b']');
                j += 1;
            }
            let at: String = src[i..j].split_ascii_whitespace().collect();
            pend |= at.starts_with("#[cfg(test") || at.starts_with("#[cfg(all(test");
            i = j;
            continue;
        }
        match b[i] {
            b'{' => {
                bd += 1;
                if pend && td.is_none() {
                    td = Some(bd);
                    pend = false;
                }
            }
            b'}' if td == Some(bd) => {
                td = None;
                bd -= 1;
                i += 1;
                continue;
            }
            b'}' => bd = bd.saturating_sub(1),
            b';' if pend => pend = false,
            _ => {}
        }
        let ch = src[i..].chars().next().unwrap_or('\0');
        if td.is_none() {
            out.push(ch);
        }
        i += ch.len_utf8();
    }
    out
}

fn find_double_inset_stroke(src: &str) -> bool {
    let code = strip_comments_and_tests(src);
    let compact: String = code.chars().filter(|c| !c.is_ascii_whitespace()).collect();
    let (mut rest, needle) = (compact.as_str(), "stroke_rounded_rect(");
    while let Some(pos) = rest.find(needle) {
        let after = &rest[pos + needle.len()..];
        let mut depth = 1i32;
        let end = after
            .bytes()
            .position(|ch| {
                depth += i32::from(ch == b'(') - i32::from(ch == b')');
                depth == 0
            })
            .unwrap_or(after.len());
        let args = &after[..end];
        if args.contains("+0.5") && args.contains("-1.0") {
            return true;
        }
        rest = &after[end..];
    }
    false
}

fn render_base_dib(
    w: u32,
    h: u32,
    dense_red: bool,
    dw: Option<&DWriteEngine>,
) -> Result<DibSurface, String> {
    let mut dib = DibSurface::new(w, h)?;
    {
        let mut pmut = dib_pixmap_mut(&mut dib)?;
        let mut paint = tiny_skia::Paint {
            anti_alias: false,
            ..Default::default()
        };
        paint.set_color(Color::from_rgba8(20, 60, 220, 255));
        if let Some(r) = tiny_skia::Rect::from_xywh(0.0, 0.0, w as f32, h as f32) {
            pmut.fill_rect(r, &paint, tiny_skia::Transform::identity(), None);
        }
    }
    dib.swizzle_rgba_to_bgra_in_place();
    if dense_red {
        let mut texts = Vec::new();
        for row in 0..8 {
            let y = 40.0 + row as f32 * 18.0;
            push_text(
                &mut texts,
                "MMMMMMMMMMMMMMMMMM",
                16.0,
                y,
                280.0,
                16.0,
                TextRole::BodyBold,
                12.0,
                "#FF0000",
            );
        }
        chrome::set_body_clip_bottom(h as f32);
        chrome::draw_main_texts(&mut dib, &texts, dw, 1.0);
    }
    Ok(dib)
}

#[test]
fn gate_r10_1_drop_zero_bleed_and_occlusion() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let (w, h, scale) = (320u32, 240u32, 1.0_f32);
    let (dwrite, icons) = (DWriteEngine::try_new().ok(), BrandIconPool::global());
    let shell = ShellLayout::compute(w as f32, h as f32, 56.0, 56.0, MainTab::Overview);

    for is_dark in [false, true] {
        let pal = resolve_palette(is_dark);
        for kind in 0..4u8 {
            let mut q = OverlayQueue {
                vp_top: 32.0,
                vp_bot: h as f32 - 8.0,
                win_w: w as f32,
                ..OverlayQueue::default()
            };
            match kind {
                0 => q.select_popups.push(SelectPopupSpec {
                    x: 60.0,
                    anchor_top: 24.0,
                    anchor_bottom: 48.0,
                    w: 160.0,
                    items: vec![
                        ("选项一".into(), false, HitAction::SelectPlan(Some(0))),
                        ("选项二".into(), true, HitAction::SelectPlan(Some(1))),
                    ],
                    brand_ids: Vec::new(),
                    is_dark,
                }),
                1 => {
                    q.rail_tooltip = Some(RailTooltipSpec {
                        rect: [62.0, 60.0, 96.0, 24.0],
                        label: "用量历史",
                    })
                }
                3 => {
                    q.export_toast = Some(ExportToastSpec {
                        rect: [40.0, 120.0, 220.0, 28.0],
                        msg: "已导出 CSV · 共 128 条".into(),
                        is_err: false,
                    })
                }
                _ => {}
            }
            let mut lay = layout_overlays(&q, &shell, scale, 0.0);
            let rect = match kind {
                0 => lay.select_popups[0].rect,
                1 => lay.rail_tooltip.as_ref().map_or([0.0; 4], |r| r.rect),
                2 => {
                    let lines = ["火山方舟".into(), "剩余 82%".into()];
                    lay.push_hover_tooltip(&lines, 50.0, 48.0, w as f32, h as f32, scale);
                    lay.hover_tooltip.as_ref().map_or([0.0; 4], |r| r.rect)
                }
                _ => lay.export_toast.as_ref().map_or([0.0; 4], |r| r.rect),
            };
            let mut dib_a = render_base_dib(w, h, false, dwrite.as_ref())?;
            let mut dib_b = render_base_dib(w, h, true, dwrite.as_ref())?;
            let mut hits_b = vec![HitRegion {
                x: rect[0] - 4.0,
                y: rect[1] - 4.0,
                w: rect[2] + 8.0,
                h: rect[3] + 8.0,
                action: HitAction::ToggleOverviewSort,
                tooltip: Some(vec!["底层提示".into()]),
            }];
            let (mut ta, mut tb, mut ha) = (Vec::new(), Vec::new(), Vec::new());
            let (dw, hf) = (dwrite.as_ref(), h as f32);
            render_overlays_pass2(
                &mut dib_a, &lay, &mut ta, &mut ha, icons, dw, None, hf, scale, pal,
            )?;
            render_overlays_pass2(
                &mut dib_b,
                &lay,
                &mut tb,
                &mut hits_b,
                icons,
                dw,
                None,
                hf,
                scale,
                pal,
            )?;
            let red_out = (40..180u32)
                .flat_map(|py| (16..50u32).map(move |px| (px, py)))
                .filter(|&(px, py)| pixel_bgra(&dib_b, px, py)[2] > 180)
                .count();
            assert!(red_out > 0, "dark={is_dark} kind={kind}: base red missing");
            let (x0, y0) = (rect[0].ceil() as u32 + 4, rect[1].ceil() as u32 + 4);
            let (x1, y1) = (
                (rect[0] + rect[2]).floor() as u32 - 4,
                (rect[1] + rect[3]).floor() as u32 - 4,
            );
            let diffs = (y0..y1)
                .flat_map(|py| (x0..x1).map(move |px| (px, py)))
                .filter(|&(px, py)| pixel_bgra(&dib_a, px, py) != pixel_bgra(&dib_b, px, py))
                .count();
            assert_eq!(diffs, 0, "dark={is_dark} kind={kind}: bleed diffs={diffs}");
            if kind == 0 {
                let pts = [
                    (rect[0] + rect[2] * 0.5, rect[1] + 2.0),
                    (rect[0] + rect[2] * 0.5, rect[1] + rect[3] - 2.0),
                    (rect[0] + 2.0, rect[1] + rect[3] * 0.5),
                    (rect[0] + rect[2] - 2.0, rect[1] + rect[3] * 0.5),
                ];
                for (px, py) in pts {
                    let top = hits_b.iter().rev().find(|r| r.contains(px, py));
                    assert_eq!(top.map(|r| &r.action), Some(&HitAction::None));
                    assert_eq!(top.and_then(|r| r.tooltip.as_deref()), None);
                }
            }
        }
    }

    let make_edits = || {
        let mk = |id, y_px, value: &str| EditFieldSpec {
            id,
            x_px: 100,
            y_px,
            w_px: 120,
            h_px: 26,
            value: value.into(),
            placeholder: String::new(),
            password: false,
            revealed: false,
            frame_w_px: 120,
            visible: true,
        };
        vec![mk(5001, 100, "model-a"), mk(5002, 220, "keep-me")]
    };
    let (mut edits, mut texts) = (make_edits(), Vec::new());
    let occl = chrome::apply_overlay_edit_occlusion(
        &mut texts,
        &mut edits,
        &[[90, 90, 140, 60]],
        Some(5001),
        56.0,
        320.0,
        32.0,
        300.0,
        1.0,
        &DARK_PALETTE,
    );
    assert_eq!(occl, Some(5001));
    assert!(!edits[0].visible && edits[1].visible);
    assert!(texts.iter().any(|t| t.text.contains("model-a")));
    let (mut restored, mut rt) = (make_edits(), Vec::new());
    let clear = chrome::apply_overlay_edit_occlusion(
        &mut rt,
        &mut restored,
        &[],
        Some(5001),
        56.0,
        320.0,
        32.0,
        300.0,
        1.0,
        &DARK_PALETTE,
    );
    assert_eq!(clear, None);
    assert!(restored[0].visible && restored[1].visible && restored[0].value == "model-a");

    let (mut pm, mut ct, mut ch) = (
        Pixmap::new(320, 240).ok_or("Pixmap::new")?,
        Vec::new(),
        Vec::new(),
    );
    push_text(
        &mut ct,
        "完整行",
        80.0,
        180.0,
        100.0,
        14.0,
        TextRole::Body,
        12.0,
        "#FFFFFF",
    );
    push_text(
        &mut ct,
        "半截行",
        80.0,
        193.0,
        100.0,
        14.0,
        TextRole::Body,
        12.0,
        "#FFFFFF",
    );
    body_clip::finalize_body_clip(
        &mut pm.as_mut(),
        &mut ct,
        &mut ch,
        false,
        0,
        56.0,
        72.0,
        320.0,
        240.0,
        32.0,
        232.0,
        200.0,
        1.0,
        &DARK_PALETTE,
    );
    assert!(ct.iter().any(|t| t.text == "完整行") && !ct.iter().any(|t| t.text == "半截行"));

    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.settings.set_hookup_model_dropdown(true);
    assert!(mw.settings.hookup_model_dropdown_open && mw.on_key_down(0x1B));
    assert!(!mw.settings.hookup_model_dropdown_open);
    Ok(())
}

#[test]
fn gate_r10_2_soft_tokens_and_wcag() -> Result<(), String> {
    assert_eq!(LIGHT_PALETTE.field_outline, "#757D8F");
    assert_eq!(DARK_PALETTE.field_outline, "#6F7788");
    assert_eq!(DARK_PALETTE.card_elevated, "#2C2E36");
    assert_eq!(DARK_PALETTE.seg_thumb, "#353842");
    assert_eq!(SIDEBAR_LIGHT.bg, [0xEC, 0xEE, 0xF2, 255]);
    assert_eq!(SIDEBAR_DARK.bg, [0x18, 0x19, 0x1D, 255]);
    assert_ne!(
        rgb_tuple(SOFT_MAIN_LIGHT.seg_thumb_border),
        (0xCF, 0xD6, 0xE3)
    );
    assert_ne!(LIGHT_PALETTE.sec_btn_border, "#CFD6E3");
    assert_ne!(LIGHT_PALETTE.seg_thumb_border, "#CFD6E3");
    assert_eq!(SIDE_NAV_SPEC.focus_w, 2.0);
    for (name, pal, sb, soft) in [
        ("light", &LIGHT_PALETTE, &SIDEBAR_LIGHT, &SOFT_MAIN_LIGHT),
        ("dark", &DARK_PALETTE, &SIDEBAR_DARK, &SOFT_MAIN_DARK),
    ] {
        let (surf, card, well, field) = (
            hex_rgb(pal.surface)?,
            hex_rgb(pal.card)?,
            hex_rgb(pal.well_inset)?,
            hex_rgb(pal.field)?,
        );
        for fg in [pal.text, pal.text_secondary, pal.muted] {
            let fg_rgb = hex_rgb(fg)?;
            for bg in [surf, card, well] {
                assert!(cr(fg_rgb, bg) >= 4.5, "{name} text {fg} CR < 4.5");
            }
        }
        let fo = hex_rgb(pal.field_outline)?;
        assert!(
            cr(fo, field) >= 3.0 && cr(fo, card) >= 3.0,
            "{name} field_outline < 3.0"
        );
        assert!(cr(blend_over(soft.warning_border, card), card) <= 2.2);
        assert!(cr(hex_rgb(pal.warning_border)?, card) <= 2.2);
        assert_eq!(sb.bg[3], 255);
        let d = sb.bg[0]
            .abs_diff(surf.0)
            .max(sb.bg[1].abs_diff(surf.1))
            .max(sb.bg[2].abs_diff(surf.2));
        assert!(d <= 6, "{name} Gate #7 delta={d}");
    }
    assert!(
        cr(
            rgb_tuple(SOFT_MAIN_LIGHT.focus_ring),
            hex_rgb(LIGHT_PALETTE.surface)?
        ) >= 3.45
    );
    assert!(
        cr(
            rgb_tuple(SOFT_MAIN_DARK.focus_ring),
            hex_rgb(DARK_PALETTE.card)?
        ) >= 6.45
    );
    let dto = rgb_tuple(SOFT_MAIN_DARK.toggle_off_track);
    assert_eq!(dto, (0x6D, 0x72, 0x80));
    assert_eq!(SOFT_MAIN_LIGHT.toggle_off_track, [0x8A, 0x92, 0xA3, 255]);
    for bg in ["#26272C", "#25262B", "#171719", "#FFFFFF"] {
        assert!(
            cr(dto, hex_rgb(bg)?) >= 3.0,
            "dark toggle OFF CR vs {bg} < 3.0"
        );
    }
    let light_text = [
        LIGHT_PALETTE.accent_link,
        LIGHT_PALETTE.text,
        LIGHT_PALETTE.status_info_text,
        SIDEBAR_LIGHT.text_hex,
        SIDEBAR_LIGHT.active_fg_hex,
        SIDEBAR_LIGHT.muted_hex,
    ];
    assert!(light_text
        .iter()
        .all(|h| !h.eq_ignore_ascii_case("#007AFF")));
    assert!(find_double_inset_stroke(
        "stroke_rounded_rect(pm, x + 0.5, y + 0.5, w - 1.0, h - 1.0, 4.0, 1.0, c);"
    ));
    assert!(!find_double_inset_stroke(
        "// stroke_rounded_rect(pm, x + 0.5, y + 0.5, w - 1.0, h - 1.0, 4.0, 1.0, c);"
    ));
    assert!(find_double_inset_stroke(
        "let u = \"https://a.test/{\"; stroke_rounded_rect(pm, x+0.5, y+0.5, w-1.0, h-1.0, r, 1.0, c);"
    ));
    assert!(!find_double_inset_stroke(
        "let s = \"stroke_rounded_rect(pm, x+0.5, y+0.5, w-1.0, h-1.0, r, 1.0, c)\";"
    ));
    let mut files = Vec::new();
    collect_rs_non_test(
        &Path::new(env!("CARGO_MANIFEST_DIR")).join("src"),
        &mut files,
    )?;
    let mut hits = Vec::new();
    for p in files {
        if find_double_inset_stroke(&fs::read_to_string(&p).map_err(|e| e.to_string())?) {
            hits.push(p.display().to_string());
        }
    }
    assert!(
        hits.is_empty(),
        "double +0.5/-1.0 stroke_rounded_rect: {}",
        hits.join(", ")
    );
    Ok(())
}
