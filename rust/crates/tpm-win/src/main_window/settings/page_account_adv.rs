#![forbid(unsafe_code)]

//! Settings Page 1 — L2 `account:advanced` collapsible section
//! (extracted from `page_account.rs` to keep both files well under 520 LOC).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_segmented_bar, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_collapsible_guide, draw_collapsible_header, draw_edit_field, draw_toggle_switch,
};
use crate::main_window::settings::{
    SettingsState, EDIT_ACC_BASE_URL, EDIT_ACC_INTERVAL, EDIT_ACC_THRESH, EDIT_ACC_TIER_OVERRIDE,
};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_account_advanced_section(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    viewport_top: f32,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;
    let expanded = st.is_expanded("account:advanced");
    let body_y = draw_collapsible_header(
        pm,
        texts,
        hits,
        "account:advanced",
        origin_x,
        y,
        content_w,
        "高级项",
        Some("自定义端点 · 轮询 · 告警"),
        None,
        expanded,
        scale,
        palette,
    );
    y = body_y;
    if expanded {
        let _defer_edits =
            crate::main_window::tokens_share::SectionEditDeferGuard::enter("account:advanced");
        let guide_top = y;
        let gx = origin_x + 22.0;
        let gw = content_w - 26.0;
        y += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_BASE_URL,
            "自定义接口 Base URL（留空使用官方）",
            &st.acc_base_url,
            "https://...",
            gx,
            y,
            gw,
            false,
            false,
            st.field_error(EDIT_ACC_BASE_URL),
            st.shake_for(EDIT_ACC_BASE_URL),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let num_w = ((gw - 12.0) * 0.5).clamp(96.0, 128.0);
        let lbl_w = ((gw - 16.0) * 0.5).max(num_w);
        let h1 = crate::main_window::settings::components::draw_edit_field_with_label_w(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_INTERVAL,
            "轮询间隔（秒，>= 15）",
            &st.acc_poll_interval,
            "60",
            gx,
            y,
            num_w,
            lbl_w,
            false,
            false,
            st.field_error(EDIT_ACC_INTERVAL),
            st.shake_for(EDIT_ACC_INTERVAL),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        let h2 = crate::main_window::settings::components::draw_edit_field_with_label_w(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_THRESH,
            "低余量告警阈值（%）",
            &st.acc_alert_threshold,
            "10",
            gx + num_w + 16.0,
            y,
            num_w,
            lbl_w,
            false,
            false,
            st.field_error(EDIT_ACC_THRESH),
            st.shake_for(EDIT_ACC_THRESH),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += h1.max(h2);
        let sc_defs: &[(&str, &str)] = match st.acc_provider.as_str() {
            "volcengine" => &[
                ("全部", "all"),
                ("Agent Plan", "agent_plan"),
                ("Coding Plan", "coding_plan"),
            ],
            "bailian" => &[
                ("全部", "all"),
                ("Coding Plan", "coding_plan"),
                ("Token Plan", "token_plan"),
            ],
            "xiaomi_mimo" => &[("全部", "all"), ("Token Plan", "token_plan")],
            _ => &[],
        };
        if !sc_defs.is_empty() {
            push_text(
                texts,
                "套餐",
                gx,
                y + 5.0,
                36.0,
                16.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
            let sc_items: Vec<(&str, HitAction)> = sc_defs
                .iter()
                .map(|(lbl, val)| {
                    (
                        *lbl,
                        HitAction::SettingsSelectAccountScope((*val).to_string()),
                    )
                })
                .collect();
            let norm = match st.acc_plan_scope.as_str() {
                "agent" => "agent_plan",
                "coding" => "coding_plan",
                "token" => "token_plan",
                other => other,
            };
            let sc_idx = sc_defs
                .iter()
                .position(|(_, val)| *val == norm)
                .unwrap_or(0);
            draw_segmented_bar(
                pm,
                texts,
                hits,
                gx + 40.0,
                y,
                (gw - 44.0).max(140.0),
                24.0,
                12.0,
                scale,
                &sc_items,
                sc_idx,
                None,
                None,
                palette,
            );
            y += 32.0;
        }
        y += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_TIER_OVERRIDE,
            "手动标注套餐等级（可选，留空自动识别）",
            &st.acc_tier_override,
            "例如 Pro / Max / Ultra",
            gx,
            y,
            gw,
            false,
            false,
            st.field_error(EDIT_ACC_TIER_OVERRIDE),
            st.shake_for(EDIT_ACC_TIER_OVERRIDE),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
        y += draw_toggle_switch(
            pm,
            texts,
            hits,
            gx,
            y,
            gw,
            "启用低余量与重置通知",
            st.acc_notify_enabled,
            HitAction::SettingsToggleAccountNotify,
            scale,
            palette,
        ) + 6.0;
        draw_collapsible_guide(pm, origin_x, guide_top, y, scale, palette);
    }
    y - start_y
}
