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
use crate::main_window::settings::components::{draw_edit_field, draw_vault_edit_field};
use crate::main_window::settings::surface_chrome::draw_settings_group_card;
use crate::main_window::settings::{
    SettingsState, EDIT_MET_BASE_URL, EDIT_MET_KEY, EDIT_MET_LABEL,
};
use crate::win32_sys::confirm_dialog::{confirm_modal, ConfirmDialogSpec};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::dynload::Hwnd;
use crate::win32_sys::edit_host::EditFieldSpec;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_metered_editor_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    st: &SettingsState,
    is_dark: bool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    vp_top: f32,
    vp_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let err_extra = [EDIT_MET_LABEL, EDIT_MET_BASE_URL, EDIT_MET_KEY]
        .iter()
        .filter(|id| st.field_error(**id).is_some())
        .count() as f32
        * 20.0;
    let (met_extra_h, met_meta) = super::vault_status::metered_vault_meta(st);
    let card_h = 236.0 + err_extra + met_extra_h;
    draw_settings_group_card(
        pm, origin_x, y, content_w, card_h, false, scale, is_dark, palette,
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
        13.0,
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
    fy += draw_vault_edit_field(
        pm,
        texts,
        hits,
        edits,
        EDIT_MET_KEY,
        "API Key（仅存 Windows 凭据管理器）",
        &st.met_edit_key,
        crate::main_window::settings::page_hookup_banners::metered_key_placeholder(
            if st.met_edit_base_url.trim().is_empty() {
                &st.met_edit_label
            } else {
                &st.met_edit_base_url
            },
        ),
        met_meta,
        ix,
        fy,
        iw,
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

#[cfg(test)]
pub fn upsert_metered_account_with<FL, FS>(
    st: &mut SettingsState,
    prefs: &mut MeteredPreferences,
    load_cred: FL,
    save_cred: FS,
) -> Result<Option<(String, String, Option<String>)>, String>
where
    FL: FnOnce(&str) -> Result<Option<String>, String>,
    FS: FnOnce(&str, &str, &str) -> Result<(), String>,
{
    let mut l_opt = Some(load_cred);
    let mut s_opt = Some(save_cred);
    upsert_metered_account_dyn(
        st,
        prefs,
        &mut |id| match l_opt.take() {
            Some(f) => f(id),
            None => Err("duplicate load".to_string()),
        },
        &mut |id, prov, key| match s_opt.take() {
            Some(f) => f(id, prov, key),
            None => Err("duplicate save".to_string()),
        },
    )
}

#[inline(never)]
fn upsert_metered_account_dyn(
    st: &mut SettingsState,
    prefs: &mut MeteredPreferences,
    load_cred: &mut dyn FnMut(&str) -> Result<Option<String>, String>,
    save_cred: &mut dyn FnMut(&str, &str, &str) -> Result<(), String>,
) -> Result<Option<(String, String, Option<String>)>, String> {
    let label = st.met_edit_label.trim();
    if label.is_empty() {
        if !st.met_edit_base_url.trim().is_empty() || !st.met_edit_key.trim().is_empty() {
            st.raise_validation_error(
                EDIT_MET_LABEL,
                "已填写 Base URL 或 API Key，请先填写按量账号备注名称",
            );
            return Err("请先填写按量账号备注名称".to_string());
        }
        return Ok(None);
    }
    let existing = st.metered_accounts.get(st.selected_metered_idx).cloned();
    let is_new = existing.is_none();
    let acc_id = existing
        .as_ref()
        .map(|a| a.account_id.clone())
        .unwrap_or_else(|| {
            let s = uuid::Uuid::new_v4().simple().to_string();
            format!("metered_{}", &s[..8])
        });
    let base = st.met_edit_base_url.trim();
    let mut entry = existing.unwrap_or_else(|| MeteredAccountConfig {
        account_id: acc_id.clone(),
        provider: infer_metered_provider(label, base).to_string(),
        label: label.to_string(),
        enabled: true,
        region: String::new(),
        base_url: base.to_string(),
        reuse_plan_credentials: false,
        currency: st.met_edit_currency.clone(),
        daily_budget: None,
        monthly_budget: None,
        spike_10m_threshold: None,
        balance_alert_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 5,
        allow_unauthenticated_passthrough: false,
        extra: std::collections::BTreeMap::new(),
    });
    entry.account_id = acc_id.clone();
    if is_new || entry.provider.trim().is_empty() {
        entry.provider = infer_metered_provider(label, base).to_string();
    }
    entry.label = label.to_string();
    entry.base_url = base.to_string();
    entry.currency = st.met_edit_currency.clone();
    entry.daily_budget =
        (!st.met_daily_budget.trim().is_empty()).then(|| st.met_daily_budget.trim().to_string());
    entry.monthly_budget = (!st.met_monthly_budget.trim().is_empty())
        .then(|| st.met_monthly_budget.trim().to_string());
    entry.spike_10m_threshold =
        (!st.met_spike_10m.trim().is_empty()).then(|| st.met_spike_10m.trim().to_string());
    entry.allow_unauthenticated_passthrough = st.met_allow_unauth_passthrough;
    let ba = st.met_balance_alert_threshold.trim();
    entry.balance_alert_threshold = (!ba.is_empty()).then(|| ba.to_string());
    entry.extra.remove("base_url");
    let mut rollback = None;
    if !st.met_edit_key.trim().is_empty() {
        let prev = load_cred(&acc_id).unwrap_or(None);
        save_cred(&acc_id, &entry.provider, st.met_edit_key.trim())?;
        rollback = Some((acc_id.clone(), entry.provider.clone(), prev));
    }
    let saved_idx = if let Some(pos) = prefs.accounts.iter().position(|a| a.account_id == acc_id) {
        prefs.accounts[pos] = entry;
        pos
    } else {
        prefs.accounts.push(entry);
        prefs.accounts.len() - 1
    };
    st.metered_accounts = prefs.accounts.clone();
    st.selected_metered_idx = saved_idx;
    Ok(rollback)
}

pub fn rollback_metered_secret(rb: (String, String, Option<String>)) {
    let (acc_id, prov, prev) = rb;
    let vault = CredentialVault::new(WinVaultKeyring::production());
    if let Some(old_key) = prev {
        let _ = vault.save_metered_secret(&acc_id, "api_key", &old_key, Some(&prov));
    } else {
        let _ = vault.delete_metered_secrets(&acc_id);
    }
}

pub fn commit_metered_prefs_with<FL, FS, FR>(
    st: &mut SettingsState,
    prefs: &mut MeteredPreferences,
    data_dir: &Path,
    load_cred: FL,
    save_cred: FS,
    rollback_cred: FR,
) -> bool
where
    FL: FnOnce(&str) -> Result<Option<String>, String>,
    FS: FnOnce(&str, &str, &str) -> Result<(), String>,
    FR: FnOnce((String, String, Option<String>)),
{
    let mut l_opt = Some(load_cred);
    let mut s_opt = Some(save_cred);
    let mut r_opt = Some(rollback_cred);
    commit_metered_prefs_dyn(
        st,
        prefs,
        data_dir,
        &mut |id| match l_opt.take() {
            Some(f) => f(id),
            None => Err("duplicate load".to_string()),
        },
        &mut |id, prov, key| match s_opt.take() {
            Some(f) => f(id, prov, key),
            None => Err("duplicate save".to_string()),
        },
        &mut |rb| {
            if let Some(f) = r_opt.take() {
                f(rb);
            }
        },
    )
}

#[inline(never)]
fn commit_metered_prefs_dyn(
    st: &mut SettingsState,
    prefs: &mut MeteredPreferences,
    data_dir: &Path,
    load_cred: &mut dyn FnMut(&str) -> Result<Option<String>, String>,
    save_cred: &mut dyn FnMut(&str, &str, &str) -> Result<(), String>,
    rollback_cred: &mut dyn FnMut((String, String, Option<String>)),
) -> bool {
    let rb = match upsert_metered_account_dyn(st, prefs, load_cred, save_cred) {
        Ok(r) => r,
        Err(e) => {
            st.status_feedback = Some((
                crate::render::layout_kit::concat2("保存按量凭据失败：", &e),
                true,
            ));
            return false;
        }
    };
    // H-1: apply L2 advanced fields AFTER upsert so non-empty met_edit_label never overwrites them.
    crate::main_window::settings::page_metered_adv::apply_metered_adv_fields(st, prefs);
    if let Some(acc) = prefs.accounts.get(st.selected_metered_idx) {
        if let Some(dst) = st.metered_accounts.get_mut(st.selected_metered_idx) {
            dst.allow_unauthenticated_passthrough = acc.allow_unauthenticated_passthrough;
            dst.balance_alert_threshold = acc.balance_alert_threshold.clone();
        }
    }
    match write_schema_json(&data_dir.join("metered.json"), prefs, true) {
        Ok(()) => {
            st.met_edit_key.clear();
            st.status_feedback = Some(("按量配置已保存。".to_string(), false));
            true
        }
        Err(e) => {
            if let Some(r) = rb {
                rollback_cred(r);
            }
            st.status_feedback = Some((
                crate::render::layout_kit::concat2("保存按量配置失败：", &e.to_string()),
                true,
            ));
            false
        }
    }
}

pub fn commit_metered_prefs(
    st: &mut SettingsState,
    prefs: &mut MeteredPreferences,
    data_dir: &Path,
) -> bool {
    let vault = CredentialVault::new(WinVaultKeyring::production());
    commit_metered_prefs_with(
        st,
        prefs,
        data_dir,
        |id| {
            vault
                .load_metered_secret(id, "api_key")
                .map_err(|e| e.to_string())
        },
        |id, prov, key| {
            vault
                .save_metered_secret(id, "api_key", key, Some(prov))
                .map_err(|e| e.to_string())
        },
        rollback_metered_secret,
    )
}

pub fn delete_metered_account_action(st: &mut SettingsState, data_dir: &Path, owner: Hwnd) -> bool {
    let Some(target) = st.metered_accounts.get(st.selected_metered_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的按量账号。".to_string(), true));
        return false;
    };
    let spec = ConfirmDialogSpec {
        title: "删除按量账号？".to_string(),
        body: format!(
            "将移除按量账号「{}」（{}）。",
            target.label,
            tpm_core::presentation::labels::sanitize_display_label(&target.provider)
        ),
        warning: true,
    };
    if !confirm_modal(owner, &spec) {
        st.status_feedback = Some(("已取消删除".to_string(), false));
        return false;
    }
    delete_metered_account_with(st, data_dir, |id| {
        let vault = CredentialVault::new(WinVaultKeyring::production());
        vault.delete_metered_secrets(id).map_err(|e| e.to_string())
    })
}

pub fn delete_metered_account_with<F>(
    st: &mut SettingsState,
    data_dir: &Path,
    delete_cred: F,
) -> bool
where
    F: FnOnce(&str) -> Result<(), String>,
{
    let Some(target) = st.metered_accounts.get(st.selected_metered_idx).cloned() else {
        st.status_feedback = Some(("未选中可删除的按量账号。".to_string(), true));
        return false;
    };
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
    if st.metered_accounts.is_empty() {
        st.selected_metered_idx = 0;
        st.reset_metered_account_fields();
    } else {
        st.selected_metered_idx = st.selected_metered_idx.min(st.metered_accounts.len() - 1);
        if let Some(next) = st.metered_accounts.get(st.selected_metered_idx).cloned() {
            st.sync_metered_account_fields(&next);
        } else {
            st.reset_metered_account_fields();
        }
    }
    if let Err(e) = delete_cred(&target.account_id) {
        st.status_feedback = Some((format!("按量账号已移除，但清理凭据失败：{e}"), true));
    } else {
        st.status_feedback = Some(("已删除按量账号并清理凭据。".to_string(), false));
    }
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
        "openai_compatible"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn metered_upsert_propagates_vault_err_and_delete_cleans_secret() -> Result<(), String> {
        let mut st = SettingsState {
            met_edit_label: "DeepSeek".to_string(),
            met_edit_base_url: "https://api.deepseek.com".to_string(),
            met_edit_key: "sk-test-err".to_string(),
            ..SettingsState::default()
        };
        let mut prefs = MeteredPreferences::default();
        let err = upsert_metered_account_with(
            &mut st,
            &mut prefs,
            |_| Ok(None),
            |_, _, _| Err("vault locked".to_string()),
        );
        assert_eq!(err, Err("vault locked".to_string()));
        assert!(prefs.accounts.is_empty());

        let rb = upsert_metered_account_with(&mut st, &mut prefs, |_| Ok(None), |_, _, _| Ok(()))?;
        assert!(rb.is_some());
        assert_eq!(prefs.accounts[0].provider, "deepseek");

        // B-05: editing an existing metered account preserves its provider (only infers on add).
        st.selected_metered_idx = 0;
        st.met_edit_label = "百炼按量".to_string();
        st.met_edit_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1".to_string();
        st.met_edit_key.clear();
        let _ = upsert_metered_account_with(&mut st, &mut prefs, |_| Ok(None), |_, _, _| Ok(()))?;
        assert_eq!(prefs.accounts.len(), 1);
        assert_eq!(prefs.accounts[0].provider, "deepseek");
        let dir =
            std::env::temp_dir().join(format!("tpm-met-del-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        write_schema_json(&dir.join("metered.json"), &prefs, true).map_err(|e| e.to_string())?;
        let mut deleted_id = None;
        assert!(delete_metered_account_with(&mut st, &dir, |id| {
            deleted_id = Some(id.to_string());
            Ok(())
        }));
        assert!(deleted_id.is_some());
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
