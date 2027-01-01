#![forbid(unsafe_code)]

//! Settings Page 4 — **`Agent 监控` (`agents`)**:
//! L1: Master toggles + 2-col uniform agent grid (`6dp` AA dot, brand icon+checkbox, channel badge)
//!     + Claude/Antigravity `well_inset` Hook blocks with responsive 1-row/2-row wrap
//!     + 60s cached async probe with monotonic generation guard (`probe_gen`).
//! L2: `agents:notif` (`5–600s` cooldown) & `agents:extended` (unprobed agents, Orca toggle,
//!     custom keywords, `"复制 Codex / 通用 Hook 命令"`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_collapsible_guide, draw_collapsible_header_with_vp, draw_edit_field,
    draw_edit_field_with_label_w, draw_toggle_switch,
};
use crate::main_window::settings::page_agents_installed::draw_installed_agents_header_and_card;
use crate::main_window::settings::page_agents_widgets::{
    draw_active_orca_bots_card, draw_agent_grid_2col, draw_hook_well_block,
};
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::main_window::settings::{SettingsState, EDIT_AGENT_COOLDOWN, EDIT_AGENT_KEYWORDS};
use crate::state::{AgentPhase, AgentRowView};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

#[allow(dead_code)]
pub const PROBE_CACHE_TTL_SECS: u64 = 60;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_agents_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    active_agents: &[AgentRowView],
    icons: Option<&crate::render::brand_icons::BrandIconPool>,
    is_dark: bool,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let mut y = start_y;

    // L1 Master toggles (`island_show_idle` promoted from L2 to L1 per D-27, default `true` per D-34).
    let master_h = 124.0;
    if y < viewport_bot {
        draw_settings_group_card(
            pm, origin_x, y, content_w, master_h, false, scale, is_dark, palette,
        );
        let ix = origin_x + 14.0;
        let iw = content_w - 28.0;
        let mut fy = y + 8.0;
        for (idx, (lbl, on, act)) in [
            (
                "启用 Agent 监控",
                st.agent_enabled,
                HitAction::SettingsToggleAgentMaster,
            ),
            (
                "显示桌面悬浮胶囊",
                st.agent_show_island,
                HitAction::SettingsToggleAgentIsland,
            ),
            (
                "在悬浮卡底部显示 Agent 条",
                st.agent_show_on_card,
                HitAction::SettingsToggleAgentOnCard,
            ),
            (
                "待机时保持显示悬浮胶囊",
                st.agent_island_show_idle,
                HitAction::SettingsToggleAgentIdleIsland,
            ),
        ]
        .into_iter()
        .enumerate()
        {
            if fy + 28.0 <= viewport_bot + 1.0 {
                if idx > 0 {
                    draw_inset_hairline(pm, origin_x, fy, content_w, 14.0, scale, palette);
                }
                draw_toggle_switch(pm, texts, hits, ix, fy, iw, lbl, on, act, scale, palette);
            }
            fy += 28.0;
        }
    }
    y += master_h + 12.0;

    // D-35: Show active Orca Bots with cyan `"Bot"` badge; strictly hide dormant/idle bots (`D-27`).
    let active_bots: Vec<&AgentRowView> = active_agents
        .iter()
        .filter(|a| a.is_bot && a.phase != AgentPhase::Idle)
        .collect();
    if !active_bots.is_empty() {
        y += draw_active_orca_bots_card(
            pm,
            texts,
            hits,
            &active_bots,
            icons,
            is_dark,
            origin_x,
            y,
            content_w,
            viewport_bot,
            scale,
            palette,
        ) + 12.0;
    }

    // R12B: Installed/Detected agents promoted to 1-col Inset Grouped card (`row_h = 36dp`);
    // Uninstalled / extended agents remain collapsed inside L2 `agents:extended` 2-col grid.
    let (l1_agents, l2_agents) = st.agents_r12b.partition_catalog(&st.agent_probe_cache);
    y += draw_installed_agents_header_and_card(
        pm,
        texts,
        hits,
        &l1_agents,
        st,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        viewport_bot,
        scale,
        palette,
    ) + 12.0;

    // L1 Hook blocks (Claude Code & Antigravity `well_inset` with responsive 1-row/2-row wrap)
    if y + 18.0 <= viewport_bot + 1.0 {
        push_text(
            texts,
            "Hook 精确状态接入",
            origin_x,
            y,
            content_w,
            18.0,
            TextRole::BodyBold,
            13.0,
            palette.text,
        );
    }
    y += 22.0;
    let claude_path = if crate::win32_sys::window::no_activate_test_mode() {
        "%USERPROFILE%\\.claude\\settings.json".to_string()
    } else {
        std::env::var("USERPROFILE")
            .ok()
            .filter(|p| !p.trim().is_empty())
            .map(|p| format!("{p}\\.claude\\settings.json"))
            .unwrap_or_else(|| "%USERPROFILE%\\.claude\\settings.json".to_string())
    };
    y += draw_hook_well_block(
        pm,
        texts,
        hits,
        "claude_code",
        "Claude Code",
        &claude_path,
        st.claude_hook_installed,
        "安装 Hook",
        "移除 Hook",
        HitAction::SettingsInstallClaudeHook,
        HitAction::SettingsRemoveClaudeHook,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        viewport_bot,
        scale,
        palette,
    ) + 8.0;
    y += draw_hook_well_block(
        pm,
        texts,
        hits,
        "antigravity",
        "Antigravity",
        "agent-hook --agent antigravity",
        st.antigravity_hook_installed,
        "复制 Hook 命令",
        "检查状态",
        HitAction::SettingsCopyAntigravityHook,
        HitAction::SettingsProbeAgentsNow,
        icons,
        is_dark,
        origin_x,
        y,
        content_w,
        viewport_bot,
        scale,
        palette,
    ) + 12.0;

    // L2 `agents:notif`
    let notif_exp = st.is_expanded("agents:notif");
    let body_y = draw_collapsible_header_with_vp(
        pm,
        texts,
        hits,
        "agents:notif",
        origin_x,
        y,
        content_w,
        "任务通知与载体进阶",
        Some("冷却 5–600s"),
        None,
        notif_exp,
        viewport_bot,
        scale,
        palette,
    );
    y = body_y;
    if notif_exp {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("agents:notif");
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        for (lbl, on, act) in [
            (
                "任务完成通知",
                st.agent_notify_complete,
                HitAction::SettingsToggleAgentNotifyComplete,
            ),
            (
                "子代理完成通知",
                st.agent_notify_subagent,
                HitAction::SettingsToggleAgentNotifySubagent,
            ),
            (
                "审批提醒通知",
                st.agent_notify_approval,
                HitAction::SettingsToggleAgentNotifyApproval,
            ),
        ] {
            if y + 28.0 <= viewport_bot + 1.0 {
                draw_toggle_switch(pm, texts, hits, gx, y, gw, lbl, on, act, scale, palette);
            }
            y += 28.0;
        }
        y += 4.0;
        y += draw_edit_field_with_label_w(
            pm,
            texts,
            hits,
            edits,
            EDIT_AGENT_COOLDOWN,
            "同类通知冷却时间（秒，5–600）",
            &st.agent_cooldown_secs,
            "60",
            gx,
            y,
            180.0,
            gw.max(180.0),
            false,
            false,
            st.field_error(EDIT_AGENT_COOLDOWN),
            st.shake_for(EDIT_AGENT_COOLDOWN),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        draw_collapsible_guide(pm, origin_x, guide_top, y.min(viewport_bot), scale, palette);
    }

    // L2 `agents:extended`
    let ext_exp = st.is_expanded("agents:extended");
    let body_y = draw_collapsible_header_with_vp(
        pm,
        texts,
        hits,
        "agents:extended",
        origin_x,
        y + 4.0,
        content_w,
        "扩展 Agent、自定义进程与通用 Hook",
        Some(&format!("其余 {} 项", l2_agents.len())),
        None,
        ext_exp,
        viewport_bot,
        scale,
        palette,
    );
    y = body_y;
    if ext_exp {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("agents:extended");
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        if !l2_agents.is_empty() {
            y += draw_agent_grid_2col(
                pm,
                texts,
                hits,
                &l2_agents,
                st,
                icons,
                is_dark,
                gx,
                y,
                gw,
                viewport_bot,
                scale,
                palette,
            ) + 8.0;
        }
        if y + 28.0 <= viewport_bot + 1.0 {
            draw_toggle_switch(
                pm,
                texts,
                hits,
                gx,
                y,
                gw,
                "监控 Orca 托管会话（只读 SQLite）",
                st.agent_monitor_orca,
                HitAction::SettingsToggleAgentOrca,
                scale,
                palette,
            );
        }
        y += 32.0;
        y += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_AGENT_KEYWORDS,
            "自定义进程关键字（逗号分隔）",
            &st.agent_custom_keywords,
            "aider, my-agent",
            gx,
            y,
            gw,
            false,
            false,
            st.field_error(EDIT_AGENT_KEYWORDS),
            st.shake_for(EDIT_AGENT_KEYWORDS),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        if y + 28.0 <= viewport_bot + 1.0 {
            draw_action_button(
                pm,
                texts,
                hits,
                gx,
                y + 2.0,
                188.0,
                26.0,
                scale,
                "复制 Codex / 通用 Hook 命令",
                false,
                HitAction::SettingsCopyGenericHook,
                palette,
            );
        }
        y += 36.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y.min(viewport_bot), scale, palette);
    }

    y - start_y + 12.0
}
