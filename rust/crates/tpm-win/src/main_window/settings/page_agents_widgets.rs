#![forbid(unsafe_code)]

//! Reusable widgets for Settings Page 4 (`Agent 监控`):
//! - 2-col uniform agent grid (`6dp` AA dot, brand icon + checkbox, channel badge)
//! - Responsive 1-row/2-row `well_inset` Hook blocks (Claude Code & Antigravity).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{draw_badge_pill, draw_checkbox, BadgeTone};
use crate::main_window::settings::surface_chrome::{
    draw_bot_badge_pill, draw_inset_hairline, draw_settings_group_card,
};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::state::{AgentPhase, AgentRowView};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_agent_grid_2col(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    entries: &[&tpm_core::agent::AgentCatalogEntry],
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    start_y: f32,
    w: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    if entries.is_empty() {
        return 0.0;
    }
    let pad_y = 6.0;
    let row_h = 34.0;
    let rows = entries.len().div_ceil(2);
    let card_h = pad_y * 2.0 + rows as f32 * row_h;
    if start_y >= viewport_bot {
        return card_h;
    }
    draw_settings_group_card(pm, x, start_y, w, card_h, false, scale, is_dark, palette);
    let col_gap = 16.0;
    let inner_x = x + 14.0;
    let col_w = ((w - 28.0 - col_gap) * 0.5).max(100.0);
    for r in 1..rows {
        let hy = start_y + pad_y + r as f32 * row_h;
        if hy + row_h <= viewport_bot + 1.0 {
            draw_inset_hairline(pm, x, hy, w, 14.0, scale, palette);
        }
    }
    for (i, entry) in entries.iter().enumerate() {
        let r = i / 2;
        let ry = start_y + pad_y + r as f32 * row_h;
        if ry + row_h > viewport_bot + 1.0 {
            continue;
        }
        let cx = if i % 2 == 0 {
            inner_x
        } else {
            inner_x + col_w + col_gap
        };
        let probe = st.agent_probe_cache.get(entry.agent_id);
        let detected = probe.is_some_and(|p| p.detected);
        let channel = probe.map(|p| p.channel.as_str()).unwrap_or("进程");
        let enabled = st.enabled_agents.contains(entry.agent_id);
        if let Some(pool) = icons {
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                pool,
                crate::render::layout_kit::IconRef::resolve(entry.brand_icon),
                cx,
                ry + 9.0,
                16.0,
                scale,
                is_dark,
            );
        }
        let badge_w = crate::main_window::settings::components::badge_pill_width(channel);
        let badge_x = cx + col_w - badge_w;
        let check_w = (badge_x - (cx + 24.0) - 6.0).max(40.0);
        draw_checkbox(
            pm,
            texts,
            hits,
            cx + 24.0,
            ry + 5.0,
            check_w,
            entry.label,
            enabled,
            HitAction::SettingsToggleAgentItem(entry.agent_id.to_string()),
            scale,
            palette,
        );
        draw_badge_pill(
            pm,
            texts,
            badge_x,
            ry + 6.0,
            channel,
            if detected {
                BadgeTone::Success
            } else {
                BadgeTone::Muted
            },
            scale,
            palette,
        );
    }
    card_h
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hook_well_block(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    brand_id: &str,
    title: &str,
    path_hint: &str,
    installed: bool,
    primary_label: &str,
    secondary_label: &str,
    primary_act: HitAction,
    secondary_act: HitAction,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let p_w = (primary_label.chars().count() as f32 * 11.0 + 24.0).max(96.0);
    let s_w = (secondary_label.chars().count() as f32 * 11.0 + 24.0).max(88.0);
    let avail = (w - 24.0).max(120.0);
    let wrapped = p_w + 8.0 + s_w > avail;
    let h = if wrapped { 112.0 } else { 82.0 };
    if y + h > viewport_bot + 1.0 {
        return h;
    }
    crate::main_window::controls::draw_card_well(pm, x, y, w, h, scale, palette);
    if let Some(pool) = icons {
        crate::render::layout_kit::draw_resolved_icon_dp(
            pm,
            pool,
            crate::render::layout_kit::IconRef::Brand(brand_id),
            x + 12.0,
            y + 12.0,
            18.0,
            scale,
            is_dark,
        );
    }
    push_text(
        texts,
        title,
        x + 36.0,
        y + 10.0,
        140.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    draw_badge_pill(
        pm,
        texts,
        x + w - 76.0,
        y + 10.0,
        if installed { "已安装" } else { "未安装" },
        if installed {
            BadgeTone::Success
        } else {
            BadgeTone::Muted
        },
        scale,
        palette,
    );
    push_text(
        texts,
        fit_dp(path_hint, w - 124.0, 11.0),
        x + 36.0,
        y + 28.0,
        (w - 124.0).max(80.0),
        14.0,
        TextRole::Mono,
        11.0,
        palette.muted,
    );
    let (py1, py2, sx2) = if wrapped {
        (y + 48.0, y + 78.0, x + 12.0)
    } else {
        (y + 48.0, y + 48.0, x + 12.0 + p_w + 8.0)
    };
    draw_action_button(
        pm,
        texts,
        hits,
        x + 12.0,
        py1,
        p_w,
        24.0,
        scale,
        primary_label,
        false,
        primary_act,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        sx2,
        py2,
        s_w,
        24.0,
        scale,
        secondary_label,
        false,
        secondary_act,
        palette,
    );
    h
}

/// Render active Orca Bot sessions with cyan `"Bot"` badge (`D-35`, hides dormant bots `D-27`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_active_orca_bots_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    bots: &[&AgentRowView],
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let header_h = 26.0;
    let row_h = 32.0;
    let card_h = header_h + bots.len() as f32 * row_h + 6.0;
    if y >= viewport_bot {
        return card_h;
    }
    draw_settings_group_card(pm, x, y, w, card_h, false, scale, is_dark, palette);
    if y + header_h <= viewport_bot + 1.0 {
        push_text(
            texts,
            "活跃 Orca 机器人",
            x + 14.0,
            y + 8.0,
            (w - 28.0).max(80.0),
            16.0,
            TextRole::BodyBold,
            12.0,
            palette.text,
        );
    }
    let mut ry = y + header_h;
    for (idx, bot) in bots.iter().enumerate() {
        if ry + row_h > viewport_bot + 1.0 {
            if idx + 1 < bots.len() {
                ry += row_h;
            }
            continue;
        }
        draw_inset_hairline(pm, x, ry, w, 14.0, scale, palette);
        if let Some(pool) = icons {
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                pool,
                crate::render::layout_kit::IconRef::resolve(&bot.brand_id),
                x + 14.0,
                ry + 8.0,
                16.0,
                scale,
                is_dark,
            );
        }
        let status_lbl = if bot.status_text.trim().is_empty() {
            bot.phase.status_label()
        } else {
            bot.status_text.as_str()
        };
        let status_w = crate::main_window::settings::components::badge_pill_width(status_lbl);
        let status_x = x + w - 14.0 - status_w;
        let bot_pill_w = 46.0;
        let bot_pill_x = status_x - 6.0 - bot_pill_w;
        let title_w = (bot_pill_x - (x + 36.0) - 6.0).max(40.0);
        push_text(
            texts,
            fit_dp(&bot.title, title_w, 12.0),
            x + 36.0,
            ry + 8.0,
            title_w,
            16.0,
            TextRole::Body,
            12.0,
            palette.text,
        );
        draw_bot_badge_pill(pm, texts, hits, bot_pill_x, ry + 6.0, scale, is_dark);
        let tone = match bot.phase {
            AgentPhase::WaitingApproval => BadgeTone::Warning,
            AgentPhase::Completed => BadgeTone::Success,
            AgentPhase::Running => BadgeTone::Info,
            _ => BadgeTone::Muted,
        };
        draw_badge_pill(
            pm,
            texts,
            status_x,
            ry + 6.0,
            status_lbl,
            tone,
            scale,
            palette,
        );
        if idx + 1 < bots.len() {
            ry += row_h;
        }
    }
    card_h
}

#[cfg(test)]
mod tests {
    #[test]
    fn all_agent_catalog_entries_resolve_brand_icon() {
        let pool = crate::render::brand_icons::BrandIconPool::global();
        for entry in tpm_core::agent::catalog::all_catalog_entries() {
            assert!(
                pool.get(entry.agent_id, false).is_some(),
                "missing light brand icon for AGENT_CATALOG entry '{}'",
                entry.agent_id
            );
            assert!(
                pool.get(entry.agent_id, true).is_some(),
                "missing dark brand icon for AGENT_CATALOG entry '{}'",
                entry.agent_id
            );
        }
    }
}
