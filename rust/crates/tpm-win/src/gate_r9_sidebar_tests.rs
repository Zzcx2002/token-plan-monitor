#![forbid(unsafe_code)]

//! Wave R9 gates: scanners, `design-tokens.json` parity, sizes/timers,
//! live `WM_GETMINMAXINFO`/`WM_NCHITTEST` (4 DPIs), persistence & Motion `#10`.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

use serde_json::{json, Value};
use tpm_core::presentation::{resolve_palette, tokens as ct, DARK_PALETTE, LIGHT_PALETTE};

use crate::app_drag::sync_main_sidebar_to_persistence;
use crate::main_window::{
    anim::MainAnimState,
    controls::TextBufItem,
    sidebar_anim::SidebarState,
    sidebar_layout::{focus_slot_rect, ShellLayout, APP_VERSION_LABEL, SIDE_NAV_SPEC},
    tab_overview::{render_overview_tab_with_pulse, OverviewTabState},
    tab_tokens::{render_tokens_tab_with_pulse, TokensTabState},
    MainWindowSurface, MAIN_ANIM_TIMER_ID, MAIN_COPY_TIMER_ID, MAIN_SHAKE_TIMER_ID,
    MAIN_TOAST_TIMER_ID,
};
use crate::render::surface_tokens as st;
use crate::state::{fixture_m3_view_state, AppPersistence};
use crate::state_m3::{MainTab, MAIN_INITIAL_HEIGHT_DP, MAIN_INITIAL_WIDTH_DP};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::window_proc_nc::{hit_test_resize_border, HTCLIENT};
const HTLEFT: isize = 10;

fn collect_rs(dir: &Path, out: &mut Vec<PathBuf>) -> Result<(), String> {
    let mut ps = fs::read_dir(dir)
        .map_err(|e| e.to_string())?
        .map(|e| e.map(|x| x.path()).map_err(|er| er.to_string()))
        .collect::<Result<Vec<_>, _>>()?;
    ps.sort();
    for p in ps {
        if p.is_dir() && p.file_name() != Some("target".as_ref()) {
            collect_rs(&p, out)?;
        } else if p.extension() == Some("rs".as_ref()) {
            out.push(p);
        }
    }
    Ok(())
}

fn lit_end(b: &[u8], i: usize) -> Option<usize> {
    match b[i] {
        b'r' if matches!(b.get(i + 1), Some(b'"' | b'#')) => {
            let j = (i + 1..b.len()).find(|&k| b[k] != b'#').unwrap_or(b.len());
            if b.get(j) != Some(&b'"') {
                return None;
            }
            let h = j - i - 1;
            let e = (j + 1..b.len())
                .find(|&k| b[k] == b'"' && (0..h).all(|n| b.get(k + 1 + n) == Some(&b'#')));
            Some(e.map_or(b.len(), |k| k + 1 + h))
        }
        b'"' => {
            let mut j = i + 1;
            while j < b.len() {
                if b[j] == b'\\' {
                    j = (j + 2).min(b.len());
                } else if b[j] == b'"' {
                    return Some(j + 1);
                } else {
                    j += 1;
                }
            }
            Some(b.len())
        }
        b'\'' if b.get(i + 1) == Some(&b'\\') => (i + 3..b.len().min(i + 12))
            .find(|&j| b[j] == b'\'')
            .map(|j| j + 1),
        b'\'' => {
            let c = std::str::from_utf8(b.get(i + 1..)?).ok()?.chars().next()?;
            (b.get(i + 1 + c.len_utf8()) == Some(&b'\'')).then_some(i + 2 + c.len_utf8())
        }
        _ => None,
    }
}

fn strip_rust(src: &str, drop_str: bool, drop_test: bool) -> String {
    let (b, mut i, mut bd) = (src.as_bytes(), 0usize, 0usize);
    let mut out = String::with_capacity(src.len());
    let (mut pend, mut td): (bool, Option<usize>) = (false, None);
    while i < b.len() {
        let pair = (b[i], b.get(i + 1).copied());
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
        if drop_test && pair == (b'#', Some(b'[')) && td.is_none() {
            let (mut j, mut ad) = (i + 2, 1usize);
            while j < b.len() && ad > 0 {
                if let Some(end) = lit_end(b, j) {
                    j = end;
                } else {
                    ad += usize::from(b[j] == b'[');
                    ad -= usize::from(b[j] == b']');
                    j += 1;
                }
            }
            let at: String = src[i..j].split_ascii_whitespace().collect();
            pend |= at.starts_with("#[cfg(test") || at.starts_with("#[cfg(all(test");
            i = j;
            continue;
        }
        if let Some(end) = lit_end(b, i) {
            if td.is_none() && !drop_str {
                out.push_str(&src[i..end]);
            }
            i = end;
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

fn find_half_dp(code: &str) -> Option<String> {
    let c: String = code.chars().filter(|x| !x.is_ascii_whitespace()).collect();
    let has_h = |s: &str| {
        let b = s.as_bytes();
        let ok = |i| b.get(i + 2).is_none_or(|c| b",);]}_".contains(c));
        (1..b.len()).any(|i| {
            b[i] == b'.' && b.get(i + 1) == Some(&b'5') && ok(i) && b[i - 1].is_ascii_digit()
        })
    };
    let bal = |a: &str, op: u8, cl: u8| {
        let mut d = 1i32;
        a.bytes()
            .position(|ch| {
                d += i32::from(ch == op) - i32::from(ch == cl);
                d == 0
            })
            .unwrap_or(a.len())
    };
    let mut r = c.as_str();
    while let Some(p) = r.find("TextRole::") {
        let a = &r[p + 10..];
        let Some(cm) = a.find(',') else { break };
        let v = &a[cm + 1..];
        let seg = &v[..v.find([',', ')', ';']).unwrap_or(v.len())];
        if has_h(seg) {
            return Some(seg.to_string());
        }
        r = a;
    }
    let fns = "fit_dp(,estimate_text_width_dp(,select_non_overlapping_x_ticks(,forfdpin[";
    for call in fns.split(',') {
        let [op, cl] = if call.ends_with('[') { *b"[]" } else { *b"()" };
        let mut s = c.as_str();
        while let Some(p) = s.find(call) {
            let a = &s[p + call.len()..];
            let seg = &a[..bal(a, op, cl)];
            if has_h(seg) {
                return Some(format!("{call}{seg}"));
            }
            s = a;
        }
    }
    None
}

fn mw_prod() -> Result<Vec<(String, String)>, String> {
    let mut list = Vec::new();
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/main_window");
    collect_rs(&dir, &mut list)?;
    let mut out = Vec::new();
    for p in list {
        let name = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
        if !name.ends_with("_tests.rs") {
            let raw = fs::read_to_string(&p).map_err(|e| e.to_string())?;
            out.push((name.into(), strip_rust(&raw, false, true)));
        }
    }
    Ok(out)
}

fn rhex(r: [u8; 4]) -> String {
    assert_eq!(r[3], 255);
    format!("#{:02X}{:02X}{:02X}", r[0], r[1], r[2])
}

fn assert_json_subset(actual: &Value, expected: &Value, path: &str) {
    if let (Some(ao), Some(eo)) = (actual.as_object(), expected.as_object()) {
        for (k, ev) in eo {
            let sub = format!("{path}/{k}");
            assert!(ao.contains_key(k), "missing {sub}");
            assert_json_subset(&ao[k], ev, &sub);
        }
        return;
    }
    if actual.is_f64() || expected.is_f64() {
        let a = actual.as_f64().unwrap_or(f64::NAN);
        let e = expected.as_f64().unwrap_or(f64::NAN);
        assert!((a - e).abs() < 1e-6, "{path}: {a} != {e}");
        return;
    }
    assert_eq!(actual, expected, "{path}");
}

fn sb_json(c: &ct::SidebarColorTokens) -> Value {
    json!({"bg": c.bg, "hover": c.hover, "activeBg": c.active_bg, "activeBorder": c.active_border, "activeText": c.active_text, "activeIcon": c.active_icon, "activeBar": c.active_bar, "inactiveText": c.inactive_text, "mutedText": c.muted_text, "focusRing": c.focus_ring})
}

#[test]
fn gate_r9_1_zero_radial_gradient_and_prof_across_rust_crates() -> Result<(), String> {
    let (rad, prof) = (concat!("Radial", "Gradient"), concat!("PR", "OF_"));
    let s = format!("// {rad}\n/// {prof}A\n/* /* {rad} */ {prof}B */\n\"https://x\"");
    let clean = strip_rust(&s, false, false);
    assert!(!clean.contains(rad) && !clean.contains(prof) && clean.contains("https://x"));
    assert!(strip_rust(&format!("tiny_skia::{rad}::new()"), false, false).contains(rad));
    assert!(strip_rust(&format!("let _ = \"{prof}X\";"), false, false).contains(prof));
    assert!(strip_rust(&format!("['\\'','\"'] {rad}"), true, false).contains(rad));
    let mut files = Vec::new();
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    collect_rs(&dir, &mut files)?;
    assert!(files.len() > 200);
    let mut hits = Vec::new();
    for p in files {
        let src = fs::read_to_string(&p).map_err(|e| e.to_string())?;
        let all = strip_rust(&src, false, false);
        if all.contains(prof) {
            hits.push(format!("{prof}: {}", p.display()));
        }
        let t = p.to_string_lossy().ends_with("_tests.rs");
        let rs = if t {
            strip_rust(&src, true, false)
        } else {
            all
        };
        if rs.contains(rad) {
            hits.push(format!("{rad}: {}", p.display()));
        }
    }
    assert!(hits.is_empty(), "{}", hits.join("\n"));
    Ok(())
}
#[test]
fn gate_r9_2_zero_half_dp_fonts_and_prod_from_rgba8_in_main_window() -> Result<(), String> {
    let fr8 = concat!("Color::", "from_rgba8");
    let ok = strip_rust(
        "// TextRole::Body, 11.5,\n#[doc = \"a[0]b\"]\n#[cfg(test)]\n#[allow(dead_code)]\nfn h() { Color::from_rgba8(1,2,3,4); }\n#[cfg(all(test, windows))]\nmod t { fn f() { Color::from_rgba8(1,2,3,4); } }",
        false,
        true,
    );
    assert!(!ok.contains(fr8) && find_half_dp(&ok).is_none());
    let d = "#[doc = \"a[0]b\"] fn p() { Color::from_rgba8(1,2,3,4); }";
    assert!(strip_rust(d, true, true).contains(fr8));
    for bad in "TextRole::Body, 11.5,|TextRole::Body, if c { 10.5 } else { 11.0 },|fit_dp(s, w, 10.5)|fit_dp(lbl, (w - 24.0).max(10.0), 11.5)|estimate_text_width_dp(s, 9.5)|for fdp in [16.0_f32, 14.5, 13.0] {}".split('|') {
        assert!(find_half_dp(bad).is_some(), "{bad}");
    }
    let mut hits = Vec::new();
    for (name, prod) in mw_prod()? {
        if prod.contains(fr8) {
            hits.push(format!("{fr8}: {name}"));
        }
        if let Some(m) = find_half_dp(&prod) {
            hits.push(format!("{m}: {name}"));
        }
    }
    assert!(hits.is_empty(), "{}", hits.join("\n"));
    Ok(())
}

#[test]
fn gate_r9_3_design_tokens_json_static_parity() -> Result<(), String> {
    use ct as c;
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let raw =
        fs::read_to_string(root.join("assets/design-tokens.json")).map_err(|e| e.to_string())?;
    let v: Value = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
    assert!(
        !raw.contains("#CFD6E3")
            && !raw.contains("#D2D8E2")
            && !raw.contains("#7E8799")
            && !raw.contains("#393B44")
    );
    let mut rs = Vec::new();
    collect_rs(&root.join("rust/crates"), &mut rs)?;
    for p in rs
        .into_iter()
        .filter(|p| !p.ends_with("gate_r9_sidebar_tests.rs"))
    {
        let s = fs::read_to_string(&p).map_err(|e| e.to_string())?;
        assert!(!s.contains("design-tokens.json") && !s.contains("brand-guidelines.md"));
    }
    let dj = sb_json(&c::DARK_SIDEBAR_TOKENS);
    let lj = sb_json(&c::LIGHT_SIDEBAR_TOKENS);
    let (smd, sml) = (&st::SOFT_MAIN_DARK, &st::SOFT_MAIN_LIGHT);
    let (sd, sl) = (&st::SIDEBAR_DARK, &st::SIDEBAR_LIGHT);
    let sp = &SIDE_NAV_SPEC;
    let mk = |t| ShellLayout::compute(920.0, 640.0, sp.expanded_w, sp.expanded_w, t);
    let (hk, ss) = (mk(MainTab::Hookup), mk(MainTab::Settings));
    let sz =
        |t: MainTab| json!({"width": t.min_size_dp().0 as u16, "height": t.min_size_dp().1 as u16});
    let expected = json!({
        "primitive": {
            "color": {
                "sidebar": {"dark": dj, "light": lj},
                "canvasBottom": {"dark": {"hex": c::L0_CANVAS_BOTTOM_DARK, "rgba": st::L0_BOTTOM_DARK}, "light": {"hex": c::L0_CANVAS_BOTTOM_LIGHT, "rgba": st::L0_BOTTOM_LIGHT}},
                "botBadge": {"dark": {"bg": c::BOT_BADGE_DARK_BG, "fg": c::BOT_BADGE_DARK_FG, "border": null, "borderRgba": null}, "light": {"bg": c::BOT_BADGE_LIGHT_BG, "fg": c::BOT_BADGE_LIGHT_FG, "border": null, "borderRgba": null}},
                "obsidianGauge": {"bodyTop": c::OBSIDIAN_GAUGE_BODY_TOP, "bodyBottom": c::OBSIDIAN_GAUGE_BODY_BOTTOM, "opticalBodyTop": c::OBSIDIAN_GAUGE_OPTICAL_BODY_TOP, "opticalBodyBottom": c::OBSIDIAN_GAUGE_OPTICAL_BODY_BOTTOM, "track": c::OBSIDIAN_GAUGE_TRACK, "arcStart": c::OBSIDIAN_GAUGE_ARC_START, "arcEnd": c::OBSIDIAN_GAUGE_ARC_END, "bevelTopRgba": c::OBSIDIAN_GAUGE_BEVEL_TOP_RGBA, "bevelBottomRgba": c::OBSIDIAN_GAUGE_BEVEL_BOTTOM_RGBA},
            },
            "spacingDp": {"scale": c::SPACING_SCALE_DP}, "radiusDp": {"scale": c::RADIUS_SCALE_DP},
            "typography": {"scale": c::TYPE_SCALE_DP, "fontSizeDp": {"display": c::FONT_DISPLAY_DP, "hero": c::FONT_HERO_DP, "title": c::FONT_TITLE_DP, "subhead": c::FONT_SUBHEAD_DP, "body": c::FONT_BODY_DP, "caption": c::FONT_CAPTION_DP, "micro": c::FONT_MICRO_DP}},
            "motionMs": {"navThumbSpring": c::NAV_THUMB_SPRING_MS, "sidebarToggle": c::SIDEBAR_TOGGLE_MS, "tabEnter": c::TAB_ENTER_MS, "hoverIn": c::HOVER_IN_MS, "hoverOut": c::HOVER_OUT_MS, "pressRebound": c::PRESS_REBOUND_MS, "refreshSpinRev": c::REFRESH_SPIN_REV_MS, "refreshPulse": c::REFRESH_PULSE_MS, "themeIconPop": c::THEME_ICON_POP_MS, "tooltipDelay": c::TOOLTIP_DELAY_MS, "tooltipWarmup": c::TOOLTIP_WARMUP_MS, "tooltipIn": c::TOOLTIP_IN_MS, "tooltipOut": c::TOOLTIP_OUT_MS, "switchSlide": c::SWITCH_SLIDE_MS, "accordionExpand": c::ACCORDION_EXPAND_MS, "accordionCollapse": c::ACCORDION_COLLAPSE_MS},
        },
        "semantic": {
            "surface": {"dark": {"sidebarBg": c::SIDEBAR_DARK_BG, "l0Bottom": c::L0_CANVAS_BOTTOM_DARK}, "light": {"sidebarBg": c::SIDEBAR_LIGHT_BG, "l0Bottom": c::L0_CANVAS_BOTTOM_LIGHT}},
            "insetCard": {"dark": {"borderTopRgba": smd.card_border_top, "borderBottomRgba": smd.card_border_bottom, "topRimRgba": smd.card_top_rim}, "light": {"borderTopRgba": sml.card_border_top, "borderBottomRgba": sml.card_border_bottom, "topRimRgba": sml.card_top_rim}},
            "segTrack": {"dark": {"fillRgba": smd.seg_track_bg, "borderRgba": null}, "light": {"fillRgba": sml.seg_track_bg, "borderRgba": null}},
            "segThumb": {"dark": {"bg": rhex(smd.seg_thumb_bg), "borderRgba": smd.seg_thumb_border, "shadowRgba": smd.seg_thumb_shadow}, "light": {"bg": rhex(sml.seg_thumb_bg), "borderRgba": sml.seg_thumb_border, "shadowRgba": sml.seg_thumb_shadow}},
            "botBadge": {"dark": {"bg": c::BOT_BADGE_DARK_BG, "fg": c::BOT_BADGE_DARK_FG, "border": null, "borderRgba": null}, "light": {"bg": c::BOT_BADGE_LIGHT_BG, "fg": c::BOT_BADGE_LIGHT_FG, "border": null, "borderRgba": null}},
            "r10Soft": {"dark": {"fieldOutline": rhex(smd.field_outline), "cardElevated": DARK_PALETTE.card_elevated, "toggleOffTrack": rhex(smd.toggle_off_track), "warningBorderRgba": smd.warning_border, "headroomTickRgba": smd.headroom_tick}, "light": {"fieldOutline": rhex(sml.field_outline), "cardElevated": LIGHT_PALETTE.card_elevated, "warningBorderRgba": sml.warning_border, "headroomTickRgba": sml.headroom_tick}},
            "obsidianBevel": {"topRgba": c::OBSIDIAN_GAUGE_BEVEL_TOP_RGBA, "bottomRgba": c::OBSIDIAN_GAUGE_BEVEL_BOTTOM_RGBA},
            "contrastRules": {"lightAccentHexBannedAsText": "#007AFF"},
        },
        "component": {"sideNavSpec": {
            "mainDefaultWidthDp": MAIN_INITIAL_WIDTH_DP as u16, "mainDefaultHeightDp": MAIN_INITIAL_HEIGHT_DP as u16,
            "expandedWidthDp": sp.expanded_w as u16, "railWidthDp": sp.rail_w as u16, "autoCollapseWidthDp": sp.auto_collapse_w as u16, "autoRestoreWidthDp": sp.auto_restore_w as u16, "hysteresisDp": 40,
            "itemHeightDp": sp.item_h as u16, "itemRadiusDp": sp.item_r as u16, "padXDp": sp.pad_x as u16, "iconExpandedDp": sp.icon_exp as u16, "iconRailDp": sp.icon_rail as u16,
            "indicatorWidthDp": sp.indicator_w as u16, "indicatorHeightDp": sp.indicator_h as u16, "focusRingWidthDp": sp.focus_w as u16, "lockupIconDp": sp.lockup_icon as u16, "footerButtonHeightDp": sp.footer_btn_h as u16,
            "titlebarHeightDp": hk.caption_h as u16, "clipTopHookupDp": hk.clip_top as u16, "clipTopSettingsDp": ss.clip_top as u16, "settingsSubtabBarHeightDp": (ss.clip_top - hk.clip_top) as u16,
            "colors": {"dark": dj, "light": lj},
            "tabMinSizesDp": {"overview": sz(MainTab::Overview), "tokens": sz(MainTab::Tokens), "history": sz(MainTab::History), "hookup": sz(MainTab::Hookup), "settings": sz(MainTab::Settings)},
        }},
    });
    assert_json_subset(&v, &expected, "");
    let bd_css = |b: Option<[u8; 4]>| {
        b.map(|x| {
            if x == [15, 23, 42, 20] {
                "rgba(15, 23, 42, 0.08)".to_string()
            } else {
                rhex(x)
            }
        })
    };
    let sj = |s: &st::SidebarSurfaceTokens| json!({"bg": rhex(s.bg), "hover": rhex(s.hover_bg), "activeBg": rhex(s.active_bg), "activeBorder": bd_css(s.active_border), "activeText": rhex(s.active_fg), "activeIcon": rhex(s.active_icon), "activeBar": rhex(s.indicator), "inactiveText": rhex(s.text), "mutedText": rhex(s.muted), "focusRing": rhex(s.focus)});
    assert!(dj == sj(sd) && lj == sj(sl));
    assert_eq!(st::L0_BOTTOM_DARK, c::L0_CANVAS_BOTTOM_DARK_RGBA);
    assert_eq!(st::L0_BOTTOM_LIGHT, c::L0_CANVAS_BOTTOM_LIGHT_RGBA);
    assert_eq!(st::SidebarSurfaceTokens::resolve(true), sd);
    assert_eq!(st::SidebarSurfaceTokens::resolve(false), sl);
    assert_eq!(st::SoftMainTokens::resolve(true), smd);
    assert_eq!(st::SoftMainTokens::resolve(false), sml);
    assert_eq!(sml.toggle_off_track, [0x8A, 0x92, 0xA3, 255]);
    for (a, b) in [
        (sp.expanded_w, c::SIDEBAR_EXPANDED_W_DP),
        (sp.rail_w, c::SIDEBAR_RAIL_W_DP),
        (sp.auto_collapse_w, c::SIDEBAR_AUTO_COLLAPSE_W_DP),
        (sp.auto_restore_w, c::SIDEBAR_AUTO_RESTORE_W_DP),
        (sp.item_h, c::SIDEBAR_ITEM_H_DP),
        (sp.item_r, c::SIDEBAR_ITEM_R_DP),
        (sp.pad_x, c::SIDEBAR_PAD_X_DP),
        (sp.icon_exp, c::SIDEBAR_ICON_EXP_DP),
        (sp.icon_rail, c::SIDEBAR_ICON_RAIL_DP),
        (sp.indicator_w, c::SIDEBAR_INDICATOR_W_DP),
        (sp.indicator_h, c::SIDEBAR_INDICATOR_H_DP),
        (sp.focus_w, c::SIDEBAR_FOCUS_W_DP),
        (sp.lockup_icon, c::SIDEBAR_LOCKUP_ICON_DP),
        (sp.footer_btn_h, c::SIDEBAR_FOOTER_BTN_H_DP),
    ] {
        assert_eq!(a, b as f32);
    }
    Ok(())
}

#[test]
fn gate_r9_4_sizes_light_accent_rule_version_and_timer_ids() -> Result<(), String> {
    assert!(std::mem::size_of::<MainAnimState>() <= 120);
    assert!(std::mem::size_of::<SidebarState>() <= 48 && std::mem::align_of::<SidebarState>() == 4);
    let l = &ct::LIGHT_SIDEBAR_TOKENS;
    assert!(![l.active_text, l.inactive_text, l.muted_text, l.active_icon].contains(&"#007AFF"));
    assert_eq!((l.active_bar, l.focus_ring), ("#007AFF", "#007AFF"));
    let sl = &st::SIDEBAR_LIGHT;
    assert!(![sl.text, sl.active_fg, sl.muted, sl.active_icon].contains(&[0x00, 0x7A, 0xFF, 255]));
    assert_eq!(APP_VERSION_LABEL, concat!("v", env!("CARGO_PKG_VERSION")));
    const {
        assert!(MAIN_COPY_TIMER_ID == 0x3041 && MAIN_SHAKE_TIMER_ID == 0x3042);
        assert!(MAIN_TOAST_TIMER_ID == 0x3043 && MAIN_ANIM_TIMER_ID == 0x3044);
    }
    for (name, prod) in mw_prod()? {
        let mut r = prod.as_str();
        while let Some(pos) = r.find("0x304") {
            let dig = r.as_bytes().get(pos + 5).copied().unwrap_or(0);
            assert!(matches!(dig, b'1'..=b'6'), "{name}");
            r = &r[pos + 6..];
        }
        if prod.contains("const MAIN_") && prod.contains("TIMER_ID") {
            assert_eq!(name, "mod.rs");
        }
    }
    Ok(())
}

#[test]
fn gate_r9_5_wm_getminmaxinfo_and_wm_nchittest_across_dpi() -> Result<(), String> {
    let lock = &crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK;
    let _g = lock.lock().unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    let tabs = [
        (MainTab::Overview, 420.0, 340.0),
        (MainTab::Tokens, 540.0, 440.0),
        (MainTab::History, 540.0, 420.0),
        (MainTab::Hookup, 640.0, 340.0),
        (MainTab::Settings, 640.0, 340.0),
    ];
    for (tab, ew, eh) in tabs {
        assert_eq!(tab.min_size_dp(), (ew, eh));
        mw.switch_tab(tab, &state, &renderer)?;
        for (dpi, sc) in [(96u32, 1.0f64), (120, 1.25), (144, 1.5), (192, 2.0)] {
            mw.on_dpi_changed(dpi, &state, &renderer);
            mw.window().resize(100, 100);
            let (l, t, r, b) = mw.rect();
            let (aw, ah) = (r - l, b - t);
            let (ww, wh) = ((ew * sc).round() as i32, (eh * sc).round() as i32);
            assert!(
                (aw - ww).abs() <= 1 && (ah - wh).abs() <= 1,
                "{tab:?}@{dpi}: {aw}x{ah}"
            );
        }
    }
    for sc in [1.0f64, 1.25, 1.5, 2.0] {
        let (w, h) = ((640.0 * sc).round() as i32, (620.0 * sc).round() as i32);
        let rc = (100, 100, 100 + w, 100 + h);
        let x8 = (8.0 * sc).floor() as i32;
        for y in [60.0f64, 150.0, 300.0, 560.0] {
            let py = rc.1 + (y * sc).round() as i32;
            assert_eq!(hit_test_resize_border(rc.0 + x8, py, rc, sc), HTCLIENT);
        }
        let lay = ShellLayout::compute(640.0, 620.0, 56.0, 56.0, MainTab::Hookup);
        for sr in (0..8u8).filter_map(|i| focus_slot_rect(&lay, i)) {
            assert!(sr[0] >= 8.0);
            let px = rc.0 + (f64::from(sr[0]) * sc).floor() as i32;
            let py = rc.1 + (f64::from(sr[1] + sr[3] * 0.5) * sc).round() as i32;
            assert_eq!(hit_test_resize_border(px, py, rc, sc), HTCLIENT);
        }
        let ey = rc.1 + (200.0 * sc).round() as i32;
        assert_eq!(hit_test_resize_border(rc.0 + 1, ey, rc, sc), HTLEFT);
    }
    Ok(())
}

struct TempDirGuard(PathBuf);
impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn gate_r9_6_sidebar_persistence_roundtrip_and_motion10_wiring() -> Result<(), String> {
    let dir = TempDirGuard(std::env::temp_dir().join(uuid::Uuid::new_v4().simple().to_string()));
    fs::create_dir_all(&dir.0).map_err(|e| e.to_string())?;
    let gc = |a: &AppPersistence| a.appearance.extra.get("main_sidebar_collapsed")?.as_bool();
    let mut p = AppPersistence::load(&dir.0);
    assert_eq!(gc(&p), None);
    sync_main_sidebar_to_persistence(&mut p, true, Instant::now());
    p.save_all().map_err(|e| e.to_string())?;
    let mut p2 = AppPersistence::load(&dir.0);
    assert_eq!(gc(&p2), Some(true));
    let mut sc = SidebarState::new(true, 920.0);
    let _ = (
        sc.sync_window_width(760.0, false, true),
        sc.sync_window_width(920.0, false, true),
    );
    assert!(sc.user_collapsed() && sc.effective_collapsed() && sc.width_dp() == 56.0);
    sync_main_sidebar_to_persistence(&mut p2, false, Instant::now());
    p2.save_all().map_err(|e| e.to_string())?;
    assert_eq!(gc(&AppPersistence::load(&dir.0)), Some(false));
    let mut sb = SidebarState::new(false, 920.0);
    let _ = (
        sb.sync_window_width(799.0, false, true),
        sb.sync_window_width(820.0, false, true),
    );
    assert!(!sb.user_collapsed() && sb.effective_collapsed());
    let _ = sb.sync_window_width(840.0, false, true);
    assert!(!sb.effective_collapsed());

    let mw = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/main_window");
    let rd = |f| fs::read_to_string(mw.join(f)).map_err(|e| e.to_string());
    let rs = strip_rust(&rd("render_sync.rs")?, false, true);
    let rc: String = rs.split_whitespace().collect();
    assert!(rc.contains("FrameRefreshPulseGuard::enter(self.sidebar.refresh_pulse_t"));
    let ok = rs.contains("render_overview_tab_with_pulse(");
    assert!(ok && rs.contains("render_tokens_tab_with_pulse("));
    assert!(rs.matches("frame_refresh_pulse()").count() >= 2);
    assert!(!rs.contains("render_overview_tab(") && !rs.contains("render_tokens_tab("));
    assert!(!rd("tab_overview.rs")?.contains("Wired post-1B merge"));
    assert!(!rd("tab_tokens.rs")?.contains("Wired post-1B merge"));
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let (renderer, state) = (SharedRenderer::new(), fixture_m3_view_state(true));
    let pal = resolve_palette(true);
    let (ov, ts) = (OverviewTabState::default(), TokensTabState::default());
    let now = Instant::now();
    sb.sync_refreshing(true, false, false);
    sb.sync_refreshing(false, false, false);
    assert!(sb.refresh_pulse_t > 0.99);
    let mut pm = tiny_skia::Pixmap::new(720, 640).ok_or("Pixmap::new")?;
    let (mut of, mut tf, mut h) = (Vec::new(), Vec::new(), Vec::new());
    for pl in [0.0, sb.refresh_pulse_t] {
        let (mut ot, mut tt) = (Vec::new(), Vec::new());
        render_overview_tab_with_pulse(
            &mut pm.as_mut(),
            &mut ot,
            &mut h,
            &state,
            &ov,
            renderer.icons,
            16.0,
            32.0,
            680.0,
            620.0,
            0.0,
            1.0,
            pal,
            pl,
        );
        render_tokens_tab_with_pulse(
            &mut pm.as_mut(),
            &mut tt,
            &mut h,
            &state,
            &ts,
            renderer.icons,
            16.0,
            32.0,
            680.0,
            620.0,
            0.0,
            1.0,
            pal,
            now,
            pl,
        );
        of.push(ot);
        tf.push(tt);
    }
    let tinted =
        |x: &[TextBufItem], y: &[TextBufItem]| x.iter().zip(y).any(|(a, b)| a.rgb != b.rgb);
    let geom = |x: &TextBufItem| (x.x, x.y, x.max_w, x.max_h, x.font_dp, x.role);
    assert!(tinted(&of[0], &of[1]) && tinted(&tf[0], &tf[1]));
    for (a, b) in of[0].iter().zip(&of[1]).chain(tf[0].iter().zip(&tf[1])) {
        assert_eq!(geom(a), geom(b));
    }
    (0..5).for_each(|_| {
        let _ = sb.step(0.05, 50);
    });
    assert_eq!(sb.refresh_pulse_t, 0.0);
    Ok(())
}
