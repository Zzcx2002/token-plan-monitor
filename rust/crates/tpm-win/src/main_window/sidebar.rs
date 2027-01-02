#![forbid(unsafe_code)]

//! Opaque grouped 5-item sidebar renderer and in-surface Rail tooltip overlay for Wave R9
//! (`+0` GDI / `+0` HWND). Geometry & `ShellLayout` live in `sidebar_layout.rs`.

use tiny_skia::{Color, LineCap, Paint, PixmapMut, Rect, Stroke, Transform};
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::anim;
use crate::main_window::controls::{
    estimate_text_width_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::sidebar_layout::{
    footer_divider_y, footer_expand_rect, footer_refresh_rect, footer_theme_rect,
    footer_version_rect, nav_divider_y, nav_icon, nav_item_rect, nav_item_y,
};
use crate::render::app_icon::{draw_app_icon_dp, AppIconStatus};
use crate::render::canvas::{
    arc_path, draw_status_diamond, draw_status_ring, fill_circle, fill_rounded_rect, hex_color,
    rgb_color, stroke_rounded_rect,
};
use crate::render::icons::{
    draw_refresh_icon, draw_sidebar_toggle_icon, draw_theme_icon, ThemeIconKind,
};
use crate::render::menu_icons::draw_menu_icon;
use crate::render::palette_presets::{
    active_frame_palette, resolve_sidebar_tokens, resolve_soft_main_tokens,
};
use crate::render::surface_tokens::{rgba_color, SidebarSurfaceTokens};
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::win32_sys::dwrite::TextRole;

pub(crate) use crate::main_window::sidebar_layout::{
    draw_rail_tooltip, focus_slot_rect, hit_rail_tooltip_item,
};
#[allow(unused_imports)]
pub use crate::main_window::sidebar_layout::{
    ShellLayout, SideNavSpec, APP_VERSION_LABEL, SIDE_NAV_SPEC,
};

fn push_hit(
    hits: &mut Vec<HitRegion>,
    r: [f32; 4],
    action: HitAction,
    tooltip: Option<Vec<String>>,
) {
    hits.push(HitRegion {
        x: r[0],
        y: r[1],
        w: r[2],
        h: r[3],
        action,
        tooltip,
    });
}

fn fill_px_rect(pm: &mut PixmapMut<'_>, x: f32, y: f32, w: f32, h: f32, col: Color) {
    if let Some(r) = Rect::from_xywh(x, y, w.max(0.0), h.max(0.0)) {
        let mut p = Paint {
            anti_alias: false,
            ..Paint::default()
        };
        p.set_color(col);
        pm.fill_rect(r, &p, Transform::identity(), None);
    }
}

fn draw_tool_btn_bg(
    pm: &mut PixmapMut<'_>,
    r: [f32; 4],
    radius: f32,
    action: &HitAction,
    scale: f32,
    tok: &SidebarSurfaceTokens,
) {
    let (ht, pt) = anim::frame_hover_press(action);
    if ht <= 0.01 && pt <= 0.01 {
        return;
    }
    let inset = anim::press_inset_px(pt, scale);
    let a = (ht.max(pt) * 255.0).round().clamp(0.0, 255.0) as u8;
    let bg = rgba_color([tok.hover_bg[0], tok.hover_bg[1], tok.hover_bg[2], a]);
    fill_rounded_rect(
        pm,
        r[0] * scale + inset,
        r[1] * scale + inset,
        (r[2] * scale - inset * 2.0).max(2.0),
        (r[3] * scale - inset * 2.0).max(2.0),
        (radius * scale - inset).max(2.0),
        bg,
    );
}

#[allow(clippy::too_many_arguments)]
fn draw_footer_controls(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    layout: &ShellLayout,
    state: &ViewState,
    sidebar: &SidebarState,
    is_dark: bool,
    scale: f32,
    tok: &SidebarSurfaceTokens,
    pal: &SemanticPalette,
) {
    let exp = layout.show_expanded_labels();
    let soft = resolve_soft_main_tokens(is_dark, active_frame_palette());
    let div_y = footer_divider_y(layout.win_h, exp);
    crate::render::layout_kit::draw_hairline(
        pm,
        10.0,
        layout.sidebar_w - 10.0,
        div_y,
        scale,
        rgba_color(soft.hairline_section),
    );
    if let Some(er) = footer_expand_rect(layout) {
        draw_tool_btn_bg(pm, er, 6.0, &HitAction::ToggleSidebar, scale, tok);
        let (cx, cy) = ((er[0] + er[2] * 0.5) * scale, (er[1] + er[3] * 0.5) * scale);
        draw_sidebar_toggle_icon(pm, cx, cy, 16.0 * scale, true, rgba_color(tok.text));
        push_hit(hits, er, HitAction::ToggleSidebar, None);
    }
    let rr = footer_refresh_rect(layout);
    draw_tool_btn_bg(pm, rr, 6.0, &HitAction::RefreshNow, scale, tok);
    let ok_rgb = parse_hex_rgb(pal.status_ok_dot).unwrap_or((48, 209, 88));
    if sidebar.refresh_pulse_t > 0.01 {
        let a = (sidebar.refresh_pulse_t.clamp(0.0, 1.0) * 230.0).round() as u8;
        stroke_rounded_rect(
            pm,
            rr[0] * scale,
            rr[1] * scale,
            rr[2] * scale.max(0.5),
            rr[3] * scale.max(0.5),
            6.0 * scale,
            1.5,
            rgb_color(ok_rgb, a),
        );
    }
    let has_err = state.m3.as_ref().is_some_and(|m| m.proxy_error.is_some())
        || state.accounts.iter().any(|a| a.last_error.is_some());
    let dot_hex = if state.is_refreshing {
        pal.accent
    } else if has_err {
        pal.error
    } else {
        pal.status_ok_dot
    };
    let rcy = rr[1] + rr[3] * 0.5;
    let rcx = if exp {
        rr[0] + 27.0
    } else {
        rr[0] + rr[2] * 0.5
    };
    let (dx, dy, dr) = if exp {
        (rr[0] + 9.0, rcy, 3.0)
    } else {
        (rr[0] + rr[2] - 6.0, rr[1] + 6.0, 2.5)
    };
    if state.is_refreshing {
        draw_status_ring(
            pm,
            dx * scale,
            dy * scale,
            dr * scale,
            1.4 * scale,
            hex_color(dot_hex, 255),
        );
    } else if has_err {
        draw_status_diamond(
            pm,
            dx * scale,
            dy * scale,
            (dr + 0.5) * scale,
            hex_color(dot_hex, 255),
        );
    } else {
        fill_circle(
            pm,
            dx * scale,
            dy * scale,
            dr * scale,
            hex_color(dot_hex, 255),
        );
    }
    if sidebar.show_spinner() {
        if let Some(p) = arc_path(
            rcx * scale,
            rcy * scale,
            5.2 * scale,
            sidebar.spinner_deg,
            210.0,
        ) {
            let mut paint = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            paint.set_color(rgba_color(tok.active_icon));
            let st = Stroke {
                width: (1.5 * scale).max(1.2),
                line_cap: LineCap::Round,
                ..Stroke::default()
            };
            pm.stroke_path(&p, &paint, &st, Transform::identity(), None);
        }
    } else {
        draw_refresh_icon(
            pm,
            rcx * scale,
            rcy * scale,
            13.0 * scale,
            rgba_color(tok.text),
        );
    }
    if exp {
        let lbl = if state.is_refreshing {
            "刷新中"
        } else {
            "立即刷新"
        };
        let tw = (rr[2] - 42.0).max(20.0);
        push_text(
            texts,
            lbl,
            rr[0] + 38.0,
            rr[1] + 7.0,
            tw,
            16.0,
            TextRole::Body,
            12.0,
            tok.text_hex,
        );
    }
    let ref_tip = Some(vec![
        format!("上次更新：{}", state.updated_label),
        if state.is_refreshing {
            "正在刷新配额数据"
        } else if has_err {
            "存在异常状态（点击立即重试）"
        } else {
            "运行正常（点击立即刷新）"
        }
        .to_string(),
    ]);
    push_hit(hits, rr, HitAction::RefreshNow, ref_tip);

    let tr = footer_theme_rect(layout);
    draw_tool_btn_bg(pm, tr, 6.0, &HitAction::ChromeTheme, scale, tok);
    let kind = if is_dark {
        ThemeIconKind::Dark
    } else {
        ThemeIconKind::Light
    };
    let t_sz = 15.0 * sidebar.theme_icon_scale() * scale;
    let (tcx, tcy) = ((tr[0] + tr[2] * 0.5) * scale, (tr[1] + tr[3] * 0.5) * scale);
    draw_theme_icon(pm, tcx, tcy, t_sz, kind, rgba_color(tok.text));
    push_hit(
        hits,
        tr,
        HitAction::ChromeTheme,
        exp.then(|| vec!["切换主题".to_string()]),
    );

    if let Some(vr) = footer_version_rect(layout) {
        draw_tool_btn_bg(pm, vr, 5.0, &HitAction::OpenAboutPrefs, scale, tok);
        let vw = (vr[2] - 12.0).max(20.0);
        push_text(
            texts,
            APP_VERSION_LABEL,
            vr[0] + 6.0,
            vr[1],
            vw,
            14.0,
            TextRole::Numeric,
            10.0,
            tok.muted_hex,
        );
        push_hit(hits, vr, HitAction::OpenAboutPrefs, None);
    }
}

/// Render the full-height opaque Wave R9 sidebar (`y = 0..h_dp`, `alpha == 255`).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_sidebar(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    layout: &ShellLayout,
    state: &ViewState,
    sidebar: &SidebarState,
    active_tab: MainTab,
    is_dark: bool,
    focus_slot: Option<u8>,
    scale: f32,
    pal: &SemanticPalette,
) {
    let pal_id = active_frame_palette();
    let tok = resolve_sidebar_tokens(is_dark, pal_id);
    let soft = resolve_soft_main_tokens(is_dark, pal_id);
    let exp = layout.show_expanded_labels();
    let (sw_px, sh_px) = (layout.sidebar_w * scale, layout.win_h * scale);
    fill_px_rect(pm, 0.0, 0.0, sw_px, sh_px, rgba_color(tok.bg));
    fill_px_rect(
        pm,
        (sw_px - 1.0).max(0.0),
        0.0,
        1.0,
        sh_px,
        rgba_color(soft.hairline_section),
    );

    let icon_x = if exp {
        12.0
    } else {
        (layout.sidebar_w - SIDE_NAV_SPEC.lockup_icon) * 0.5
    };
    draw_app_icon_dp(
        pm,
        icon_x,
        12.0,
        SIDE_NAV_SPEC.lockup_icon,
        scale,
        AppIconStatus::Ok,
    );
    if exp {
        let tx = 12.0 + SIDE_NAV_SPEC.lockup_icon + 8.0;
        let tw = (layout.sidebar_w - tx - 36.0).max(40.0);
        push_text(
            texts,
            "Token Plan",
            tx,
            9.0,
            tw,
            15.0,
            TextRole::SubheadLatin,
            12.0,
            tok.active_fg_hex,
        );
        push_text(
            texts,
            "Monitor",
            tx,
            24.0,
            tw,
            13.0,
            TextRole::Body,
            10.0,
            tok.muted_hex,
        );
        if let Some(cb) = layout.collapse_btn {
            draw_tool_btn_bg(pm, cb, 6.0, &HitAction::ToggleSidebar, scale, tok);
            let (cx, cy) = ((cb[0] + cb[2] * 0.5) * scale, (cb[1] + cb[3] * 0.5) * scale);
            draw_sidebar_toggle_icon(pm, cx, cy, 16.0 * scale, false, rgba_color(tok.muted));
            push_hit(
                hits,
                cb,
                HitAction::ToggleSidebar,
                Some(vec!["收起侧边栏".to_string()]),
            );
        }
        let gw = (layout.sidebar_w - 28.0).max(20.0);
        push_text(
            texts,
            "监控与分析",
            14.0,
            46.0,
            gw,
            14.0,
            TextRole::Body,
            10.0,
            tok.muted_hex,
        );
        push_text(
            texts,
            "配置与管理",
            14.0,
            183.0,
            gw,
            14.0,
            TextRole::Body,
            10.0,
            tok.muted_hex,
        );
    }
    crate::render::layout_kit::draw_hairline(
        pm,
        10.0,
        layout.sidebar_w - 10.0,
        nav_divider_y(exp),
        scale,
        rgba_color(soft.hairline_section),
    );

    let active_idx = MainTab::ALL
        .iter()
        .position(|t| *t == active_tab)
        .unwrap_or(0);
    let thumb = anim::frame_nav_thumb(active_idx).clamp(0.0, 4.0);
    let (i0, i1) = (thumb.floor() as usize, thumb.ceil() as usize);
    let pill_y =
        nav_item_y(i0, exp) + (nav_item_y(i1, exp) - nav_item_y(i0, exp)) * (thumb - i0 as f32);
    let (px, pw) = (
        SIDE_NAV_SPEC.pad_x,
        (layout.sidebar_w - SIDE_NAV_SPEC.pad_x * 2.0).max(24.0),
    );

    let bg_t = (tok.bg[0], tok.bg[1], tok.bg[2]);
    let hov_t = (tok.hover_bg[0], tok.hover_bg[1], tok.hover_bg[2]);
    for (idx, &tab) in MainTab::ALL.iter().enumerate() {
        if idx == active_idx {
            continue;
        }
        let (ht, pt) = anim::frame_hover_press(&HitAction::SwitchTab(tab));
        if ht > 0.01 || pt > 0.01 {
            let inset = anim::press_inset_px(pt, scale);
            let iy = nav_item_y(idx, exp);
            let col = rgb_color(mix_rgb(bg_t, hov_t, ht.max(pt)), 255);
            fill_rounded_rect(
                pm,
                px * scale + inset,
                iy * scale + inset,
                (pw * scale - inset * 2.0).max(2.0),
                (SIDE_NAV_SPEC.item_h * scale - inset * 2.0).max(2.0),
                (SIDE_NAV_SPEC.item_r * scale - inset).max(3.0),
                col,
            );
        }
    }

    let (_, active_pt) = anim::frame_hover_press(&HitAction::SwitchTab(active_tab));
    let a_in = anim::press_inset_px(active_pt, scale);
    let (ax, ay) = (px * scale + a_in, pill_y * scale + a_in);
    let (aw, ah) = (
        (pw * scale - a_in * 2.0).max(4.0),
        (SIDE_NAV_SPEC.item_h * scale - a_in * 2.0).max(4.0),
    );
    let ar = (SIDE_NAV_SPEC.item_r * scale - a_in).max(3.0);
    fill_rounded_rect(pm, ax, ay, aw, ah, ar, rgba_color(tok.active_bg));
    if let Some(bd) = tok.active_border {
        stroke_rounded_rect(pm, ax, ay, aw, ah, ar, 1.0, rgba_color(bd));
    }
    let ind_y = ay + (ah - SIDE_NAV_SPEC.indicator_h * scale) * 0.5;
    fill_rounded_rect(
        pm,
        ax + scale,
        ind_y,
        SIDE_NAV_SPEC.indicator_w * scale,
        SIDE_NAV_SPEC.indicator_h * scale,
        1.5 * scale,
        rgba_color(tok.indicator),
    );

    let agent_count = state.agents.len() + state.agent_overflow;
    let proxy_err = state.m3.as_ref().is_some_and(|m| m.proxy_error.is_some());
    let ok_rgb = parse_hex_rgb(pal.status_ok_dot).unwrap_or((48, 209, 88));
    for (idx, &tab) in MainTab::ALL.iter().enumerate() {
        let ir = nav_item_rect(layout, idx);
        let is_act = tab == active_tab;
        let icon_col = rgba_color(if is_act { tok.active_icon } else { tok.text });
        let ic_dp = if exp {
            SIDE_NAV_SPEC.icon_exp
        } else {
            SIDE_NAV_SPEC.icon_rail
        };
        let (icx, icy) = (
            if exp {
                ir[0] + 18.0
            } else {
                ir[0] + ir[2] * 0.5
            },
            ir[1] + ir[3] * 0.5,
        );
        draw_menu_icon(
            pm,
            icx * scale,
            icy * scale,
            ic_dp * scale,
            nav_icon(tab),
            icon_col,
        );
        if exp {
            let fg_hex = if is_act {
                tok.active_fg_hex
            } else {
                tok.text_hex
            };
            let role = if is_act {
                TextRole::BodyBold
            } else {
                TextRole::Body
            };
            let br = if (tab == MainTab::Overview && agent_count > 0)
                || (tab == MainTab::Settings && proxy_err)
            {
                26.0
            } else {
                0.0
            };
            push_text(
                texts,
                tab.label(),
                ir[0] + 32.0,
                ir[1] + 9.0,
                (ir[2] - 38.0 - br).max(20.0),
                16.0,
                role,
                12.0,
                fg_hex,
            );
            if tab == MainTab::Overview && agent_count > 0 {
                let b_txt = agent_count.min(99).to_string();
                let bw = estimate_text_width_dp(&b_txt, 10.0).max(8.0) + 10.0;
                let (bx, by) = (ir[0] + ir[2] - bw - 8.0, ir[1] + 9.0);
                fill_rounded_rect(
                    pm,
                    bx * scale,
                    by * scale,
                    bw * scale,
                    16.0 * scale,
                    8.0 * scale,
                    rgb_color(ok_rgb, if is_dark { 56 } else { 38 }),
                );
                push_text_centered(
                    texts,
                    b_txt,
                    bx,
                    by + 1.0,
                    bw,
                    14.0,
                    TextRole::NumericBold,
                    10.0,
                    pal.status_ok_text,
                );
            }
            if tab == MainTab::Settings && proxy_err {
                draw_status_diamond(
                    pm,
                    (ir[0] + ir[2] - 12.0) * scale,
                    icy * scale,
                    4.0 * scale,
                    hex_color(pal.error, 255),
                );
            }
        } else if tab == MainTab::Settings && proxy_err {
            draw_status_diamond(
                pm,
                (ir[0] + ir[2] - 6.0) * scale,
                (ir[1] + 6.0) * scale,
                3.5 * scale,
                hex_color(pal.error, 255),
            );
        }
        let nav_tip = if tab == MainTab::Settings && proxy_err {
            Some(vec!["设置 · 本地代理存在异常，点击查看详情".to_string()])
        } else {
            None
        };
        push_hit(hits, ir, HitAction::SwitchTab(tab), nav_tip);
    }

    draw_footer_controls(
        pm, texts, hits, layout, state, sidebar, is_dark, scale, tok, pal,
    );
    if let Some(fr) = focus_slot.and_then(|s| focus_slot_rect(layout, s)) {
        let rad = if focus_slot.unwrap_or(0) <= 4 {
            SIDE_NAV_SPEC.item_r
        } else {
            6.0
        };
        stroke_rounded_rect(
            pm,
            fr[0] * scale - 1.0,
            fr[1] * scale - 1.0,
            fr[2] * scale + 2.0,
            fr[3] * scale + 2.0,
            (rad + 1.0) * scale,
            SIDE_NAV_SPEC.focus_w * scale,
            rgba_color(soft.focus_ring),
        );
    }
}
