#![forbid(unsafe_code)]

//! Metered account Add / Edit / Delete inline card & persistence helpers.

use std::path::Path;

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::{read_json_value, write_schema_json};
use tpm_core::vault::{CredentialVault, WinVaultKeyring};

use crate::main_window::controls::{
    draw_action_button, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::draw_edit_field;
use crate::main_window::settings::{
    SettingsState, EDIT_MET_BASE_URL, EDIT_MET_KEY, EDIT_MET_LABEL,
};
use crate::render::canvas::{draw_card, hex_color};
use crate::win32_sys::confirm_dialog::{confirm_modal, ConfirmDialogSpec};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::edit_host::EditFieldSpec;

#[allow(clippy::too_many_arguments)]
pub fn render_metered_editor_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    vp_top: f32,
    vp_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let card_h = 204.0;
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        card_h * scale,
        12.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    let ix = origin_x + 14.0;
    let iw = content_w - 28.0;
    let mut fy = y + 10.0;
    let title = if st.selected_metered_idx < st.metered_accounts.len() {
        "编辑按量账号"
    } else {
        "新增按量账号"
    };
    push_text(
        texts,
        title,
        ix,
        fy,
        140.0,
        18.0,
        TextRole::BodyBold,
        12.5,
        palette.text,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        ix + iw - 120.0,
        fy - 2.0,
        58.0,
        22.0,
        scale,
        &st.met_edit_currency,
        true,
        HitAction::SettingsToggleMeteredCurrency,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        ix + iw - 56.0,
        fy - 2.0,
        56.0,
        22.0,
        scale,
        "+ 新增",
        false,
        HitAction::SettingsAddMeteredAccount,
        palette,
    );
    fy += 26.0;
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_MET_LABEL,
        "备注 / 服务商名称",
        &st.met_edit_label,
        "例如：DeepSeek 按量",
        ix,
        fy,
        iw,
        false,
        false,
        st.field_error(EDIT_MET_LABEL),
        st.shake_for(EDIT_MET_LABEL),
        vp_top,
        vp_bot,
        scale,
        palette,
    );
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_MET_BASE_URL,
        "Base URL（可选，如 https://api.deepseek.com）",
        &st.met_edit_base_url,
        "https://...",
        ix,
        fy,
        iw,
        false,
        false,
        st.field_error(EDIT_MET_BASE_URL),
        st.shake_for(EDIT_MET_BASE_URL),
        vp_top,
        vp_bot,
        scale,
        palette,
    );
    fy += draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_MET_KEY,
        "API Key（仅存 Windows 凭据管理器）",
        &st.met_edit_key,
        "sk-...",
        ix,
        fy,
        iw,
        true,
        st.is_revealed(EDIT_MET_KEY),
        st.field_error(EDIT_MET_KEY),
        st.shake_for(EDIT_MET_KEY),
        vp_top,
        vp_bot,
        scale,
        palette,
    );
    draw_action_button(
        pm,
        texts,
        hits,
        ix,
        fy + 2.0,
        96.0,
        26.0,
        scale,
        "保存按量账号",
        true,
        HitAction::SettingsSaveMetered,
        palette,
    );
    if st.selected_metered_idx < st.metered_accounts.len() {
        draw_action_button(
            pm,
            texts,
            hits,
            ix + 104.0,
            fy + 2.0,
            74.0,
            26.0,
            scale,
            "删除账号",
            false,
            HitAction::SettingsDeleteMeteredAccount,
            palette,
        );
    }
    card_h + 10.0
}

pub fn upsert_metered_account_in_prefs(st: &mut SettingsState, prefs: &mut MeteredPreferences) {
    let label = st.met_edit_label.trim();
    if label.is_empty() {
        return;
    }
    let existing_id = st
        .metered_accounts
        .get(st.selected_metered_idx)
        .map(|a| a.account_id.clone());
    let acc_id = existing_id.unwrap_or_else(|| {
        let s = uuid::Uuid::new_v4().simple().to_string();
        format!("metered_{}", &s[..8])
    });
    let mut extra = st
        .metered_accounts
        .get(st.selected_metered_idx)
        .map(|a| a.extra.clone())
        .unwrap_or_default();
    let base = st.met_edit_base_url.trim();
    if base.is_empty() {
        extra.remove("base_url");
    } else {
        extra.insert("base_url".to_string(), serde_json::json!(base));
    }
    let entry = MeteredAccountConfig {
        account_id: acc_id.clone(),
        provider: infer_metered_provider(label, base).to_string(),
        label: label.to_string(),
        enabled: st
            .metered_accounts
            .get(st.selected_metered_idx)
            .map(|a| a.enabled)
            .unwrap_or(true),
        region: String::new(),
        base_url: base.to_string(),
        reuse_plan_credentials: false,
        currency: st.met_edit_currency.clone(),
        daily_budget: (!st.met_daily_budget.trim().is_empty())
            .then(|| st.met_daily_budget.trim().to_string()),
        monthly_budget: (!st.met_monthly_budget.trim().is_empty())
            .then(|| st.met_monthly_budget.trim().to_string()),
        spike_10m_threshold: (!st.met_spike_10m.trim().is_empty())
            .then(|| st.met_spike_10m.trim().to_string()),
        balance_alert_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 5,
        allow_unauthenticated_passthrough: false,
        extra,
    };
    if !st.met_edit_key.trim().is_empty() {
        let vault = CredentialVault::new(WinVaultKeyring::production());
        let _ = vault.save_metered_secret(
            &acc_id,
            "api_key",
            st.met_edit_key.trim(),
            Some(&entry.provider),
        );
    }
    if let Some(pos) = prefs.accounts.iter().position(|a| a.account_id == acc_id) {
        prefs.accounts[pos] = entry;
    } else {
        prefs.accounts.push(entry);
    }
    st.metered_accounts = prefs.accounts.clone();
}

pub fn delete_metered_account_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) -> bool {
    let Some(target) = st.metered_accounts.get(st.selected_metered_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的按量账号。".to_string(), true));
        return false;
    };
    let spec = ConfirmDialogSpec {
        title: "删除按量账号？".to_string(),
        body: format!(
            "将移除按量账号「{}」（{} / {}）。",
            target.label, target.provider, target.account_id
        ),
        warning: true,
    };
    if !confirm_modal(owner, &spec) {
        st.status_feedback = Some(("已取消删除".to_string(), false));
        return false;
    }
    let mut prefs = read_json_value(&data_dir.join("metered.json"))
        .ok()
        .flatten()
        .map(|v| MeteredPreferences::from_json_tolerant(&v))
        .unwrap_or_default();
    prefs.accounts.retain(|a| a.account_id != target.account_id);
    if let Err(e) = write_schema_json(&data_dir.join("metered.json"), &prefs, true) {
        st.status_feedback = Some((format!("删除按量账号失败：{e}"), true));
        return false;
    }
    st.metered_accounts = prefs.accounts;
    st.selected_metered_idx = st.selected_metered_idx.saturating_sub(1);
    st.met_edit_label.clear();
    st.met_edit_base_url.clear();
    st.met_edit_key.clear();
    st.status_feedback = Some(("已删除按量账号。".to_string(), false));
    true
}

fn infer_metered_provider(label: &str, base_url: &str) -> &'static str {
    let s = format!("{label} {base_url}").to_ascii_lowercase();
    if s.contains("deepseek") {
        "deepseek"
    } else if s.contains("bailian") || s.contains("dashscope") || s.contains("qwen") {
        "bailian"
    } else if s.contains("volc") || s.contains("ark") {
        "volcengine"
    } else if s.contains("mimo") {
        "xiaomi_mimo"
    } else {
        "openai_compat"
    }
}
