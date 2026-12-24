#![forbid(unsafe_code)]

//! Settings Page 1 — **`套餐` (`account`)**:
//! L1: Multi-account list (`"应用到 CLI ▾"`, add/switch/delete) + provider, remark,
//!     Vault-only credentials (`WinVaultKeyring`, NEVER plaintext!), region & plan scope.
//! L2: `account:advanced` (custom Base URL, poll interval, alert threshold %, notify toggle, maintenance).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_segmented_bar, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{draw_badge_pill, draw_edit_field, BadgeTone};
use crate::main_window::settings::{SettingsState, EDIT_ACC_KEY, EDIT_ACC_REMARK, EDIT_ACC_SK};
use crate::render::canvas::{draw_card, hex_color};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

pub const PLAN_PROVIDERS: [(&str, &str); 5] = [
    ("volcengine", "火山方舟"),
    ("bailian", "阿里云百炼"),
    ("xiaomi_mimo", "小米 MiMo"),
    ("antigravity", "Antigravity"),
    ("codex", "Codex"),
];

pub fn is_keyless_provider(provider: &str) -> bool {
    matches!(provider, "antigravity" | "codex")
}

pub fn region_options_for_provider(provider: &str) -> &'static [(&'static str, &'static str)] {
    match provider {
        "xiaomi_mimo" => &[("cn", "中国"), ("sgp", "新加坡"), ("ams", "阿姆斯特丹")],
        "bailian" => &[("cn-beijing", "北京")],
        "antigravity" | "codex" => &[("local", "本机")],
        _ => &[
            ("cn-beijing", "北京"),
            ("cn-shanghai", "上海"),
            ("ap-southeast-1", "新加坡"),
        ],
    }
}

#[allow(clippy::too_many_arguments)]
pub fn render_account_page(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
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

    // L1 Account cards list header + Add button
    push_text(
        texts,
        "套餐账号",
        origin_x,
        y + 4.0,
        140.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        origin_x + content_w - 86.0,
        y,
        86.0,
        26.0,
        scale,
        "+ 新增账号",
        false,
        HitAction::SettingsAddPlanAccount,
        palette,
    );
    y += 32.0;

    for (i, acc) in st.plan_accounts.iter().enumerate() {
        let selected = i == st.selected_plan_idx;
        let ch = 46.0;
        draw_card(
            pm,
            origin_x * scale,
            y * scale,
            content_w * scale,
            ch * scale,
            10.0 * scale,
            hex_color(palette.card, 255),
            hex_color(
                if selected {
                    palette.accent
                } else {
                    palette.border
                },
                255,
            ),
        );
        if let Some(pool) = icons {
            crate::main_window::tab_overview::draw_brand_icon(
                pm,
                pool,
                &acc.provider,
                origin_x + 12.0,
                y + 13.0,
                20.0,
                scale,
                is_dark,
            );
        }
        let bn = tpm_core::presentation::brand::brand_display_name(&acc.provider);
        let prov_label = if !bn.is_empty() {
            bn
        } else {
            acc.provider.as_str()
        };
        let title = if acc.label.trim().is_empty() {
            prov_label
        } else {
            acc.label.as_str()
        };
        push_text(
            texts,
            fit_dp(title, (content_w - 230.0).max(60.0), 12.5),
            origin_x + 40.0,
            y + 8.0,
            (content_w - 230.0).max(60.0),
            17.0,
            TextRole::BodyBold,
            12.5,
            palette.text,
        );
        let region_label = tpm_core::presentation::labels::region_display_name(&acc.region);
        let sub = format!("{prov_label} · {region_label}");
        push_text(
            texts,
            sub,
            origin_x + 40.0,
            y + 25.0,
            180.0,
            14.0,
            TextRole::Body,
            10.5,
            palette.muted,
        );
        hits.push(HitRegion {
            x: origin_x,
            y,
            w: (content_w - 170.0).max(80.0),
            h: ch,
            action: HitAction::SettingsSelectPlanAccount(i),
            tooltip: None,
        });
        let badge_lbl = if acc.enabled {
            "已启用"
        } else {
            "已停用"
        };
        let keyless = is_keyless_provider(&acc.provider);
        let badge_right_off = if keyless { 10.0 } else { 104.0 };
        let bw = draw_badge_pill(
            pm,
            texts,
            origin_x + content_w
                - badge_right_off
                - (badge_lbl.chars().count() as f32 * 9.5 + 24.0).clamp(52.0, 100.0),
            y + 13.0,
            badge_lbl,
            if acc.enabled {
                BadgeTone::Success
            } else {
                BadgeTone::Muted
            },
            scale,
            palette,
        );
        let _ = bw;
        if !keyless {
            draw_action_button(
                pm,
                texts,
                hits,
                origin_x + content_w - 104.0,
                y + 10.0,
                94.0,
                26.0,
                scale,
                "应用到 CLI  ",
                false,
                HitAction::SettingsPushPlanToHookup(i),
                palette,
            );
            crate::render::icons::draw_chevron_vertical(
                pm,
                (origin_x + content_w - 20.0) * scale,
                (y + 23.0) * scale,
                8.0 * scale,
                false,
                hex_color(palette.text_secondary, 255),
            );
        }
        y += ch + 8.0;
    }

    // L1 Current account editor card
    let card_y = y;
    let needs_ak_sk = matches!(st.acc_provider.as_str(), "volcengine" | "bailian");
    let fields_h = 34.0 + 32.0 + 38.0 + 54.0 * if needs_ak_sk { 3.0 } else { 2.0 } + 42.0;
    draw_card(
        pm,
        origin_x * scale,
        card_y * scale,
        content_w * scale,
        fields_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let inner_x = origin_x + 14.0;
    let inner_w = content_w - 28.0;
    let mut fy = card_y + 12.0;

    let prov_items: Vec<(&str, HitAction)> = PLAN_PROVIDERS
        .iter()
        .map(|(id, lbl)| {
            (
                *lbl,
                HitAction::SettingsSelectAccountProvider((*id).to_string()),
            )
        })
        .collect();
    let prov_idx = PLAN_PROVIDERS
        .iter()
        .position(|(id, _)| *id == st.acc_provider)
        .unwrap_or(0);
    let prov_icon_ids: Vec<&str> = PLAN_PROVIDERS.iter().map(|(id, _)| *id).collect();
    let prov_icon_ctx = icons.map(|pool| (pool, is_dark, prov_icon_ids.as_slice()));
    crate::main_window::controls::draw_segmented_bar_with_icons(
        pm,
        texts,
        hits,
        inner_x,
        fy,
        inner_w,
        26.0,
        7.0,
        scale,
        &prov_items,
        prov_idx,
        None,
        prov_icon_ctx,
        palette,
    );
    fy += 34.0;
    // L1 region selector (includes sgp / ams / local depending on provider, M-14).
    push_text(
        texts,
        "区域",
        inner_x,
        fy + 4.0,
        36.0,
        16.0,
        TextRole::Body,
        11.5,
        palette.muted,
    );
    let reg_opts = region_options_for_provider(&st.acc_provider);
    let reg_items: Vec<(&str, HitAction)> = reg_opts
        .iter()
        .map(|(v, l)| (*l, HitAction::SettingsSelectAccountRegion((*v).to_string())))
        .collect();
    let reg_idx = reg_opts
        .iter()
        .position(|(v, _)| *v == st.acc_region)
        .unwrap_or(0);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        inner_x + 40.0,
        fy,
        (inner_w - 40.0).max(120.0),
        24.0,
        6.0,
        scale,
        &reg_items,
        reg_idx,
        None,
        palette,
    );
    fy += 32.0;

    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_ACC_REMARK,
        "账号备注",
        &st.acc_remark,
        "例如：工作主力账号",
        inner_x,
        fy,
        inner_w,
        false,
        false,
        st.field_error(EDIT_ACC_REMARK),
        st.shake_for(EDIT_ACC_REMARK),
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    let is_local_rpc = matches!(st.acc_provider.as_str(), "antigravity" | "codex");
    if is_local_rpc {
        push_text(
            texts,
            "本地 RPC 自动发现（无需填写 API Key / 密码）",
            inner_x,
            fy + 4.0,
            inner_w,
            18.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        fy += 28.0;
    } else {
        let key_label = if needs_ak_sk {
            "Access Key ID（仅存 Windows 凭据管理器，不落盘明文）"
        } else {
            "MiMo Token Plan API Key（tp- / ttp- 前缀，仅存凭据库）"
        };
        fy += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_KEY,
            key_label,
            &st.acc_key,
            if st.acc_provider == "xiaomi_mimo" {
                "tp-..."
            } else {
                "AK..."
            },
            inner_x,
            fy,
            inner_w,
            true,
            st.is_revealed(EDIT_ACC_KEY),
            st.field_error(EDIT_ACC_KEY),
            st.shake_for(EDIT_ACC_KEY),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }
    if needs_ak_sk {
        fy += draw_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_SK,
            "Secret Access Key（仅存凭据库）",
            &st.acc_sk,
            "SK...",
            inner_x,
            fy,
            inner_w,
            true,
            st.is_revealed(EDIT_ACC_SK),
            st.field_error(EDIT_ACC_SK),
            st.shake_for(EDIT_ACC_SK),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }

    draw_action_button(
        pm,
        texts,
        hits,
        inner_x,
        fy + 4.0,
        118.0,
        28.0,
        scale,
        "保存账号与凭据",
        true,
        HitAction::SettingsSaveAccount,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        inner_x + 126.0,
        fy + 4.0,
        88.0,
        28.0,
        scale,
        "删除账号",
        false,
        HitAction::SettingsDeletePlanAccount,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        inner_x + 222.0,
        fy + 4.0,
        84.0,
        28.0,
        scale,
        "测试连通性",
        false,
        HitAction::SettingsTestAccountConnectivity,
        palette,
    );
    y = card_y + fields_h + 12.0;

    // L2 `account:advanced` CollapsibleSection
    y += super::page_account_adv::render_account_advanced_section(
        pm,
        texts,
        hits,
        edits,
        st,
        origin_x,
        y,
        content_w,
        viewport_top,
        viewport_bot,
        scale,
        palette,
    );

    y - start_y + 12.0
}
