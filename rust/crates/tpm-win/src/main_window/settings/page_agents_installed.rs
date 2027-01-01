#![forbid(unsafe_code)]

//! Wave R12B 1-column Inset Grouped Installed Agents card (`row_h = 36dp`, `>= 10dp`)
//! with exact §2.3 `contrast.mjs` 13/13 badge colors, honest offline/error tooltips,
//! Step 1 confirmed L1 Hook install, and Step 2 `"一键带入 9-CLI 接入 (N)"` footer.

use tiny_skia::{PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::agent::catalog::AgentCatalogEntry;
use tpm_core::agent::version_check::endpoint_spec_for;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
pub use crate::main_window::settings::agents_r12b_state::{
    agents_badge_colors, AgentsBadgeColors, AgentsBadgeKind,
};
use crate::main_window::settings::agents_r12b_state::{format_version_label, resolve_status_badge};
use crate::main_window::settings::components::draw_checkbox;
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::active_frame_palette;
use crate::win32_sys::dwrite::TextRole;

pub const INSTALLED_ROW_H_DP: f32 = 36.0;
const CHANNEL_W_DP: f32 = 56.0;
const VERSION_W_DP: f32 = 68.0;
const UPDATE_BADGE_W_DP: f32 = 96.0;
const ACTION_ICON_W_DP: f32 = 24.0;

#[allow(clippy::too_many_arguments)]
fn draw_slot_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    label: &str,
    role: TextRole,
    colors: AgentsBadgeColors,
    scale: f32,
) {
    let r = (h * 0.5).min(9.0) * scale;
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r,
        hex_color(colors.bg_hex, 255),
    );
    if let Some(bd) = colors.border_hex {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            r,
            1.0,
            hex_color(bd, 255),
        );
    }
    let fitted = fit_dp(label, (w - 8.0).max(16.0), 10.0);
    push_text_centered(
        texts,
        fitted,
        x,
        y + (h - 14.0) * 0.5,
        w,
        14.0,
        role,
        10.0,
        colors.fg_hex,
    );
}

fn draw_copy_or_link_icon(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    is_link: bool,
    fg_hex: &str,
    scale: f32,
) {
    let col = hex_color(fg_hex, 255);
    let mut paint = tiny_skia::Paint {
        anti_alias: true,
        ..tiny_skia::Paint::default()
    };
    paint.set_color(col);
    let stroke = Stroke {
        width: (1.25 * scale).max(1.0),
        ..Stroke::default()
    };
    let mut pb = PathBuilder::new();
    if is_link {
        let (x0, y0) = ((x + 7.0) * scale, (y + 5.0) * scale);
        pb.move_to(x0, y0 + 2.0 * scale);
        pb.line_to(x0, y0 + 9.0 * scale);
        pb.line_to(x0 + 8.0 * scale, y0 + 9.0 * scale);
        pb.line_to(x0 + 8.0 * scale, y0 + 5.0 * scale);
        pb.move_to(x0 + 4.0 * scale, y0 + 5.0 * scale);
        pb.line_to(x0 + 10.0 * scale, y0 - 1.0 * scale);
        pb.move_to(x0 + 6.5 * scale, y0 - 1.0 * scale);
        pb.line_to(x0 + 10.0 * scale, y0 - 1.0 * scale);
        pb.line_to(x0 + 10.0 * scale, y0 + 2.5 * scale);
    } else {
        let (x0, y0) = ((x + 7.5) * scale, (y + 4.5) * scale);
        // Back sheet
        pb.move_to(x0 + 2.5 * scale, y0 + 2.0 * scale);
        pb.line_to(x0 + 2.5 * scale, y0);
        pb.line_to(x0 + 9.0 * scale, y0);
        pb.line_to(x0 + 9.0 * scale, y0 + 7.5 * scale);
        pb.line_to(x0 + 7.0 * scale, y0 + 7.5 * scale);
        // Front sheet
        pb.move_to(x0, y0 + 2.5 * scale);
        pb.line_to(x0 + 6.5 * scale, y0 + 2.5 * scale);
        pb.line_to(x0 + 6.5 * scale, y0 + 10.0 * scale);
        pb.line_to(x0, y0 + 10.0 * scale);
        pb.close();
    }
    if let Some(path) = pb.finish() {
        pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

/// Draw `监控的 Agent (N 已装)` top bar + 1-col Inset Grouped Installed card (`row_h = 36dp`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_installed_agents_header_and_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    installed_entries: &[&AgentCatalogEntry],
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;
    let count = installed_entries.len();
    let pal_id = active_frame_palette();
    if y + 26.0 <= viewport_bot + 1.0 {
        let title = format!("监控的 Agent ({count} 已装)");
        let title_max_w = (content_w - 266.0).max(80.0);
        push_text(
            texts,
            fit_dp(&title, title_max_w, 13.0),
            origin_x,
            y + 4.0,
            title_max_w,
            18.0,
            TextRole::BodyBold,
            13.0,
            palette.text,
        );
        let save_w = 98.0;
        let upd_w = 72.0;
        let scan_w = 72.0;
        let save_x = origin_x + content_w - save_w;
        let upd_x = save_x - 6.0 - upd_w;
        let scan_x = upd_x - 6.0 - scan_w;
        let scan_lbl = if st.probe_in_flight {
            "扫描中…"
        } else {
            "扫描已装"
        };
        let upd_lbl = if st.agents_r12b.update_check_in_flight {
            "检查中…"
        } else {
            "检查更新"
        };
        draw_action_button(
            pm,
            texts,
            hits,
            scan_x,
            y,
            scan_w,
            26.0,
            scale,
            scan_lbl,
            false,
            HitAction::SettingsProbeAgentsNow,
            palette,
        );
        draw_action_button(
            pm,
            texts,
            hits,
            upd_x,
            y,
            upd_w,
            26.0,
            scale,
            upd_lbl,
            false,
            HitAction::SettingsCheckAgentUpdates,
            palette,
        );
        draw_action_button(
            pm,
            texts,
            hits,
            save_x,
            y,
            save_w,
            26.0,
            scale,
            "保存监控设置",
            true,
            HitAction::SettingsSaveAgents,
            palette,
        );
    }
    y += 32.0;

    let body_rows = count.max(1);
    let footer_h = 40.0;
    let card_h = 6.0 + body_rows as f32 * INSTALLED_ROW_H_DP + footer_h;
    if y >= viewport_bot {
        return (y + card_h) - start_y;
    }
    draw_settings_group_card(
        pm, origin_x, y, content_w, card_h, false, scale, is_dark, palette,
    );

    let neutral = agents_badge_colors(AgentsBadgeKind::Neutral, is_dark, pal_id);
    let inner_left = origin_x + 14.0;
    let inner_right = origin_x + content_w - 14.0;

    if installed_entries.is_empty() {
        if y + 6.0 + INSTALLED_ROW_H_DP <= viewport_bot + 1.0 {
            push_text(
                texts,
                "暂未检测到已装 Agent，点击「扫描已装」刷新",
                inner_left,
                y + 16.0,
                (content_w - 28.0).max(80.0),
                16.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
        }
    } else {
        for (idx, entry) in installed_entries.iter().enumerate() {
            let ry = y + 6.0 + idx as f32 * INSTALLED_ROW_H_DP;
            if ry + INSTALLED_ROW_H_DP > viewport_bot + 1.0 {
                continue;
            }
            if idx > 0 {
                draw_inset_hairline(pm, origin_x, ry, content_w, 14.0, scale, palette);
            }
            if let Some(pool) = icons {
                crate::render::layout_kit::draw_resolved_icon_dp(
                    pm,
                    pool,
                    crate::render::layout_kit::IconRef::resolve(entry.brand_icon),
                    inner_left,
                    ry + 10.0,
                    16.0,
                    scale,
                    is_dark,
                );
            }
            let scan_rec = st.agents_r12b.scan_record_for(entry.agent_id);
            let probe = st.agent_probe_cache.get(entry.agent_id);
            let channel = scan_rec
                .map(|r| r.detected_channel.as_str())
                .or_else(|| probe.map(|p| p.channel.as_str()))
                .unwrap_or("进程");
            let ver_lbl = format_version_label(scan_rec.and_then(|r| r.version.as_deref()));
            let upd = st.agents_r12b.update_result_for(entry.agent_id);
            let spec = endpoint_spec_for(entry.agent_id);
            let has_cmd = upd.and_then(|u| u.update_command.as_deref()).is_some()
                || spec.and_then(|s| s.update_command).is_some();
            let has_url = upd.and_then(|u| u.release_url.as_deref()).is_some()
                || spec.and_then(|s| s.release_url).is_some();

            let act_x = inner_right - ACTION_ICON_W_DP;
            let upd_bx = act_x - 6.0 - UPDATE_BADGE_W_DP;
            let ver_x = upd_bx - 6.0 - VERSION_W_DP;
            let ch_x = ver_x - 6.0 - CHANNEL_W_DP;
            let check_x = inner_left + 24.0;
            let check_w = (ch_x - check_x - 8.0).max(48.0);
            let enabled = st.enabled_agents.contains(entry.agent_id);

            draw_checkbox(
                pm,
                texts,
                hits,
                check_x,
                ry + 6.0,
                check_w,
                entry.label,
                enabled,
                HitAction::SettingsToggleAgentItem(entry.agent_id.to_string()),
                scale,
                palette,
            );
            draw_slot_pill(
                pm,
                texts,
                ch_x,
                ry + 9.0,
                CHANNEL_W_DP,
                18.0,
                channel,
                TextRole::Body,
                neutral,
                scale,
            );
            draw_slot_pill(
                pm,
                texts,
                ver_x,
                ry + 9.0,
                VERSION_W_DP,
                18.0,
                &ver_lbl,
                TextRole::Mono,
                neutral,
                scale,
            );
            if let Some((lbl, kind, tip, clickable)) = resolve_status_badge(entry.agent_id, upd) {
                let colors = agents_badge_colors(kind, is_dark, pal_id);
                draw_slot_pill(
                    pm,
                    texts,
                    upd_bx,
                    ry + 9.0,
                    UPDATE_BADGE_W_DP,
                    18.0,
                    &lbl,
                    if kind == AgentsBadgeKind::AmberUpdate {
                        TextRole::BodyBold
                    } else {
                        TextRole::Body
                    },
                    colors,
                    scale,
                );
                hits.push(HitRegion {
                    x: upd_bx,
                    y: ry + 6.0,
                    w: UPDATE_BADGE_W_DP.max(24.0),
                    h: 24.0,
                    action: if clickable {
                        HitAction::SettingsAgentUpdateAction(entry.agent_id.to_string())
                    } else {
                        HitAction::None
                    },
                    tooltip: tip,
                });
            }
            if has_cmd || has_url {
                let act = HitAction::SettingsAgentUpdateAction(entry.agent_id.to_string());
                let (ht, pt) = crate::main_window::anim::frame_hover_press(&act);
                let bg_a = if pt > 0.01 {
                    72
                } else if ht > 0.01 {
                    40
                } else {
                    0
                };
                if bg_a > 0 {
                    fill_rounded_rect(
                        pm,
                        act_x * scale,
                        (ry + 8.0) * scale,
                        ACTION_ICON_W_DP * scale,
                        20.0 * scale,
                        5.0 * scale,
                        hex_color(palette.well_inset, bg_a),
                    );
                }
                draw_copy_or_link_icon(
                    pm,
                    act_x,
                    ry + 8.0,
                    !has_cmd && has_url,
                    palette.muted,
                    scale,
                );
                let tip_line = if has_cmd {
                    "点击复制官方更新命令（不静默升级）".to_string()
                } else {
                    "点击打开并复制 Release 链接".to_string()
                };
                hits.push(HitRegion {
                    x: act_x,
                    y: ry + 8.0,
                    w: ACTION_ICON_W_DP,
                    h: 20.0,
                    action: act,
                    tooltip: Some(vec![tip_line]),
                });
            }
        }
    }

    // Footer: Step 1 optional L1 Hook install + Step 2 `"一键带入 9-CLI 接入 (N)"` bridge.
    let fy = y + 6.0 + body_rows as f32 * INSTALLED_ROW_H_DP;
    if fy + footer_h <= viewport_bot + 1.0 {
        draw_inset_hairline(pm, origin_x, fy, content_w, 14.0, scale, palette);
        let pending_hooks = st.agents_r12b.pending_hook_install_targets();
        if !pending_hooks.is_empty() {
            let h_lbl = format!("安装 L1 Hook ({})", pending_hooks.len());
            draw_action_button(
                pm,
                texts,
                hits,
                inner_left,
                fy + 7.0,
                124.0,
                26.0,
                scale,
                &h_lbl,
                false,
                HitAction::SettingsOnboardInstallHooks,
                palette,
            );
        }
        let cli_n = st.agents_r12b.detected_hookup_clis.len();
        let step2_lbl = format!("一键带入 9-CLI 接入 ({cli_n})");
        let step2_w = 172.0;
        let step2_x = inner_right - step2_w;
        if cli_n > 0 {
            draw_action_button(
                pm,
                texts,
                hits,
                step2_x,
                fy + 7.0,
                step2_w,
                26.0,
                scale,
                &step2_lbl,
                false,
                HitAction::SettingsBringDetectedToHookup,
                palette,
            );
        } else {
            draw_slot_pill(
                pm,
                texts,
                step2_x,
                fy + 9.0,
                step2_w,
                22.0,
                &step2_lbl,
                TextRole::Body,
                neutral,
                scale,
            );
        }
    }

    (y + card_h) - start_y
}
