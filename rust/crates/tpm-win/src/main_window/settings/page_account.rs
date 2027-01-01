#![forbid(unsafe_code)]

//! Settings Page 1 — **`套餐` (`account`)**:
//! L1: Multi-account list (`"应用到 CLI ▾"`, add/switch/delete) + provider, remark,
//!     Vault-only credentials (`WinVaultKeyring`, NEVER plaintext!), region & plan scope.
//! L2: `account:advanced` (custom Base URL, poll interval, alert threshold %, notify toggle, maintenance).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_card_well, draw_segmented_bar, estimate_text_width_dp, fit_dp,
    push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_edit_field, draw_vault_edit_field, vault_edit_extra_h,
    BadgeTone, VaultEditMeta,
};
use crate::main_window::settings::page_hookup_banners::{
    account_key_placeholder, account_key_pool_hint, draw_key_pool_hint_banner,
    inline_banner_height, is_current_palette_hc,
};
use crate::main_window::settings::surface_chrome::draw_settings_group_card;
use crate::main_window::settings::{SettingsState, EDIT_ACC_KEY, EDIT_ACC_REMARK, EDIT_ACC_SK};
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

fn keyless_info_copy(provider: &str) -> (&'static str, &'static str) {
    if provider == "codex" {
        (
            "免填密钥 · 自动监控 Codex 配额",
            "按刷新周期自动调用本地 codex app-server 获取实时配额（无弹窗、不读取登录凭证文件）；缺失或超时时自动回退本地及 Orca 会话日志。",
        )
    } else {
        (
            "免填密钥 · 自动监控 Antigravity 配额",
            "客户端运行时优先直连本地服务；未运行时自动调用官方 agy 无头命令查询最新 5h 与周配额（零 Token 消耗、不拉起界面）；均不可用时展示离线缓存并继续走表。",
        )
    }
}

fn wrap_keyless_body(text: &str, max_w_dp: f32, font_dp: f32) -> Vec<String> {
    let mut tokens: Vec<String> = Vec::new();
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch.is_ascii_alphanumeric() || ch == '-' {
            let mut word = String::from(ch);
            while chars
                .peek()
                .is_some_and(|c| c.is_ascii_alphanumeric() || *c == '-')
            {
                if let Some(nc) = chars.next() {
                    word.push(nc);
                }
            }
            tokens.push(word);
        } else {
            tokens.push(String::from(ch));
        }
    }
    let is_kinsoku_start = |tok: &str| matches!(tok, "；" | "）" | "。" | "，" | "、" | "：");
    let mut lines: Vec<String> = Vec::new();
    let mut cur = String::new();
    for tok in tokens {
        let mut next = cur.clone();
        next.push_str(&tok);
        if !cur.is_empty()
            && !is_kinsoku_start(&tok)
            && estimate_text_width_dp(&next, font_dp) > max_w_dp
        {
            lines.push(cur.trim_end().to_string());
            cur = if tok == " " { String::new() } else { tok };
        } else {
            cur = next;
        }
    }
    if !cur.trim().is_empty() {
        lines.push(cur.trim_end().to_string());
    }
    lines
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
#[inline(never)]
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
        draw_settings_group_card(
            pm, origin_x, y, content_w, ch, selected, scale, is_dark, palette,
        );
        if let Some(pool) = icons {
            crate::render::layout_kit::draw_resolved_icon_dp(
                pm,
                pool,
                crate::render::layout_kit::IconRef::resolve(&acc.provider),
                origin_x + 12.0,
                y + 13.0,
                20.0,
                scale,
                is_dark,
            );
        }
        let prov_label = crate::main_window::settings::friendly_provider_label(&acc.provider);
        let title = if acc.label.trim().is_empty() {
            prov_label.as_str()
        } else {
            acc.label.as_str()
        };
        push_text(
            texts,
            fit_dp(title, (content_w - 230.0).max(60.0), 13.0),
            origin_x + 40.0,
            y + 7.0,
            (content_w - 230.0).max(60.0),
            18.0,
            TextRole::BodyBold,
            13.0,
            palette.text,
        );
        let region_label = tpm_core::presentation::labels::region_display_name(&acc.region);
        let sub = format!("{prov_label} · {region_label}");
        push_text(
            texts,
            sub,
            origin_x + 40.0,
            y + 25.0,
            (content_w - 230.0).max(60.0),
            14.0,
            TextRole::Body,
            11.0,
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
            origin_x + content_w - badge_right_off - badge_pill_width(badge_lbl),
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
                origin_x + content_w - 94.0,
                y + 10.0,
                84.0,
                26.0,
                scale,
                "应用到 CLI",
                false,
                HitAction::SettingsPushPlanToHookup(i),
                palette,
            );
        }
        y += ch + 8.0;
    }

    // L1 Current account editor card (exact content fit eliminating 39dp dead whitespace, P0 #5)
    let card_y = y;
    let needs_ak_sk = matches!(st.acc_provider.as_str(), "volcengine" | "bailian");
    let is_local_rpc = matches!(st.acc_provider.as_str(), "antigravity" | "codex");
    let err_extra = [EDIT_ACC_REMARK, EDIT_ACC_KEY, EDIT_ACC_SK]
        .iter()
        .filter(|id| st.field_error(**id).is_some())
        .count() as f32
        * 20.0;
    let plan_saved_empty =
        st.vault_status.plan_account.saved && st.selected_plan_idx < st.plan_accounts.len();
    let plan_clear_armed = matches!(
        st.vault_status.pending_clear_slot,
        Some(crate::main_window::settings::vault_status::ClearSecretTarget::PlanAccount { .. })
    );
    let ak_extra = vault_edit_extra_h(
        plan_saved_empty && st.acc_key.is_empty(),
        !needs_ak_sk && plan_clear_armed,
    );
    let sk_extra = vault_edit_extra_h(plan_saved_empty && st.acc_sk.is_empty(), plan_clear_armed);
    let inner_w = content_w - 28.0;
    let key_hint = if is_local_rpc {
        String::new()
    } else {
        account_key_pool_hint(st)
    };
    let key_hint_extra = if key_hint.is_empty() {
        0.0
    } else {
        inline_banner_height(inner_w, &key_hint) + 6.0
    };
    let (keyless_title, keyless_lines) = if is_local_rpc {
        let (t, body) = keyless_info_copy(&st.acc_provider);
        (
            t,
            wrap_keyless_body(body, (inner_w - 24.0).max(120.0), 11.0),
        )
    } else {
        ("", Vec::new())
    };
    let keyless_well_h = 12.0 + 18.0 + 4.0 + keyless_lines.len().max(1) as f32 * 16.0 + 12.0;
    let rows_h = if is_local_rpc {
        53.0 + keyless_well_h + 10.0
    } else if needs_ak_sk {
        53.0 * 3.0 + ak_extra + sk_extra + key_hint_extra
    } else {
        53.0 * 2.0 + ak_extra + key_hint_extra
    };
    let fields_h = 12.0 + 32.0 + 30.0 + rows_h + 28.0 + 8.0 + err_extra;
    draw_settings_group_card(
        pm, origin_x, card_y, content_w, fields_h, false, scale, is_dark, palette,
    );
    let inner_x = origin_x + 14.0;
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
    crate::main_window::controls::draw_segmented_bar(
        pm,
        texts,
        hits,
        inner_x,
        fy,
        inner_w,
        26.0,
        13.0,
        scale,
        &prov_items,
        prov_idx,
        None,
        prov_icon_ctx,
        palette,
    );
    fy += 32.0;
    // L1 region selector (includes sgp / ams / local depending on provider, M-14).
    push_text(
        texts,
        "区域",
        inner_x,
        fy + 4.0,
        36.0,
        16.0,
        TextRole::Body,
        11.0,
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
        12.0,
        scale,
        &reg_items,
        reg_idx,
        None,
        None,
        palette,
    );
    fy += 30.0;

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

    let is_local_rpc_check = is_local_rpc;
    if is_local_rpc_check {
        draw_card_well(pm, inner_x, fy, inner_w, keyless_well_h, scale, palette);
        push_text(
            texts,
            keyless_title,
            inner_x + 12.0,
            fy + 12.0,
            (inner_w - 24.0).max(80.0),
            18.0,
            TextRole::BodyBold,
            12.0,
            palette.text,
        );
        for (li, line) in keyless_lines.iter().enumerate() {
            push_text(
                texts,
                line,
                inner_x + 12.0,
                fy + 34.0 + li as f32 * 16.0,
                (inner_w - 24.0).max(80.0),
                16.0,
                TextRole::Body,
                11.0,
                palette.text_secondary,
            );
        }
        fy += keyless_well_h + 10.0;
    } else {
        let key_label = if needs_ak_sk {
            "Access Key ID（仅存 Windows 凭据库）"
        } else {
            "MiMo Token Plan API Key（tp- / ttp- 前缀，仅存凭据库）"
        };
        let plan_saved =
            st.vault_status.plan_account.saved && st.selected_plan_idx < st.plan_accounts.len();
        let ak_meta = VaultEditMeta {
            saved: plan_saved,
            masked_hint: if needs_ak_sk {
                st.vault_status.plan_ak_hint.as_deref()
            } else {
                st.vault_status.plan_account.masked_hint.as_deref()
            },
            clear_slot_kind: (!needs_ak_sk && plan_saved).then_some(0),
            clear_armed: !needs_ak_sk && plan_clear_armed,
            vault_error_zh: st.vault_status.plan_account.error_zh.as_deref(),
        };
        fy += draw_vault_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_KEY,
            key_label,
            &st.acc_key,
            account_key_placeholder(&st.acc_provider, false),
            ak_meta,
            inner_x,
            fy,
            inner_w,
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
        let plan_saved =
            st.vault_status.plan_account.saved && st.selected_plan_idx < st.plan_accounts.len();
        let sk_meta = VaultEditMeta {
            saved: plan_saved,
            masked_hint: st.vault_status.plan_account.masked_hint.as_deref(),
            clear_slot_kind: plan_saved.then_some(0),
            clear_armed: plan_clear_armed,
            vault_error_zh: st.vault_status.plan_account.error_zh.as_deref(),
        };
        fy += draw_vault_edit_field(
            pm,
            texts,
            hits,
            edits,
            EDIT_ACC_SK,
            "Secret Access Key（仅存凭据库）",
            &st.acc_sk,
            account_key_placeholder(&st.acc_provider, true),
            sk_meta,
            inner_x,
            fy,
            inner_w,
            st.is_revealed(EDIT_ACC_SK),
            st.field_error(EDIT_ACC_SK),
            st.shake_for(EDIT_ACC_SK),
            viewport_top,
            viewport_bot,
            scale,
            palette,
        );
    }
    if !key_hint.is_empty() {
        fy += draw_key_pool_hint_banner(
            pm,
            texts,
            inner_x,
            fy,
            inner_w,
            &key_hint,
            is_dark,
            is_current_palette_hc(),
            scale,
        ) + 6.0;
    }

    draw_action_button(
        pm,
        texts,
        hits,
        inner_x,
        fy,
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
        fy,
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
        fy,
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
