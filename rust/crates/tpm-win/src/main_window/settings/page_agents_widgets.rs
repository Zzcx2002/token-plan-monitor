#![forbid(unsafe_code)]

//! Reusable widgets for Settings Page 4 (`Agent 监控`):
//! - 2-col uniform agent grid (`6dp` AA dot, brand icon + checkbox, channel badge)
//! - Responsive 1-row/2-row `well_inset` Hook blocks (Claude Code & Antigravity).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_badge_pill, draw_checkbox, draw_well_block, BadgeTone,
};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color};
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
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    if entries.is_empty() {
        return 0.0;
    }
    let gap = 8.0;
    let col_w = (w - gap) * 0.5;
    let row_h = 30.0;
    let mut y = start_y;
    for (i, entry) in entries.iter().enumerate() {
        let cx = if i % 2 == 0 { x } else { x + col_w + gap };
        draw_card(
            pm,
            cx * scale,
            y * scale,
            col_w * scale,
            row_h * scale,
            7.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border_subtle, 255),
        );
        let probe = st.agent_probe_cache.get(entry.agent_id);
        let detected = probe.is_some_and(|p| p.detected);
        let channel = probe.map(|p| p.channel.as_str()).unwrap_or("进程");
        let dot_hex = if detected {
            palette.success
        } else {
            palette.muted
        };
        // 6dp AA status dot
        fill_rounded_rect(
            pm,
            (cx + 8.0) * scale,
            (y + 12.0) * scale,
            6.0 * scale,
            6.0 * scale,
            3.0 * scale,
            hex_color(dot_hex, 255),
        );
        let enabled = st.enabled_agents.contains(entry.agent_id);
        if let Some(pool) = icons {
            let _ = pool.draw_into(
                pm,
                entry.brand_icon,
                is_dark,
                (cx + 18.0) * scale,
                (y + 7.0) * scale,
                16.0 * scale,
            );
        }
        let badge_w = crate::main_window::settings::components::badge_pill_width(channel);
        let badge_x = cx + col_w - badge_w - 4.0;
        let check_w = (badge_x - (cx + 38.0) - 6.0).max(40.0);
        draw_checkbox(
            pm,
            texts,
            hits,
            cx + 38.0,
            y + 3.0,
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
            y + 5.0,
            channel,
            if detected {
                BadgeTone::Success
            } else {
                BadgeTone::Muted
            },
            scale,
            palette,
        );
        if i % 2 == 1 || i + 1 == entries.len() {
            y += row_h + 6.0;
        }
    }
    let _ = Color::WHITE;
    y - start_y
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
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let p_w = (primary_label.chars().count() as f32 * 11.0 + 24.0).max(96.0);
    let s_w = (secondary_label.chars().count() as f32 * 11.0 + 24.0).max(88.0);
    let avail = (w - 24.0).max(120.0);
    let wrapped = p_w + 8.0 + s_w > avail;
    let h = if wrapped { 104.0 } else { 74.0 };
    draw_well_block(pm, x, y, w, h, scale, palette);
    if let Some(pool) = icons {
        let _ = pool.draw_into(
            pm,
            brand_id,
            is_dark,
            (x + 12.0) * scale,
            (y + 12.0) * scale,
            18.0 * scale,
        );
    }
    push_text(
        texts,
        title,
        x + 36.0,
        y + 11.0,
        140.0,
        16.0,
        TextRole::BodyBold,
        12.5,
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
        fit_dp(path_hint, w - 124.0, 10.5),
        x + 36.0,
        y + 28.0,
        (w - 124.0).max(80.0),
        14.0,
        TextRole::Mono,
        10.5,
        palette.muted,
    );
    let (py1, py2, sx2) = if wrapped {
        (y + 46.0, y + 76.0, x + 12.0)
    } else {
        (y + 44.0, y + 44.0, x + 12.0 + p_w + 8.0)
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
        true,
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

#[cfg(test)]
mod tests {
    #[test]
    fn all_agent_catalog_entries_resolve_brand_icon() {
        let pool = crate::render::brand_icons::BrandIconPool::global();
        for entry in tpm_core::agent::catalog::AGENT_CATALOG {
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
