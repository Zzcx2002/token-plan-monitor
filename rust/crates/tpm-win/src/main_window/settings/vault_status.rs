#![forbid(unsafe_code)]

//! Zero-plaintext secret presence cache, dynamic Gate #9 pure-Chinese cue banner,
//! and pure-software inline 2-step clear state helpers (`D-51`).
//!
//! Strictly holds ONLY `bool` presence + masked tail hints (`mask_secret_for_display`)
//! and `pending_clear_slot`. ZERO raw secrets retained; ZERO render-thread Vault I/O.

use tpm_core::error::CoreResult;
use tpm_core::hookup::diff_preview::mask_secret_for_display;
use tpm_core::vault::{default_plan_account_id, CredentialVault, SecretBackend, WinVaultKeyring};

use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::SettingsState;

pub const SAVED_BADGE_LABEL: &str = "已保存";
pub const CLEAR_SECRET_BUTTON_LABEL: &str = "清除密钥";
pub const CLEAR_CONFIRM_PROMPT: &str = "确认清除凭据库中已保存的密钥？（仅删密钥，保留账号与配置）";
pub const CLEAR_CONFIRM_YES_LABEL: &str = "确认清除";
pub const CLEAR_CONFIRM_CANCEL_LABEL: &str = "取消";
pub const HOOKUP_SAVE_KEY_CHECKBOX_LABEL: &str = "安全保存密钥至凭据库（下次免填）";
pub const HOOKUP_MIMO_ISOLATION_HINT: &str = "独立存至推理槽位，不与监控密钥混用";

/// Dynamic cue banner text for an already-saved secret field with empty draft input.
pub fn saved_secret_cue_banner(width_dp: f32) -> &'static str {
    if width_dp >= 320.0 {
        "已安全保存（留空保持不变，输入新密钥将覆盖）"
    } else {
        "已安全保存 · 留空保持不变"
    }
}

/// Return the masked tail hint only when saved and remaining label-row width is `>= 180dp`.
pub fn masked_hint_if_wide(presence: &SlotPresence, remaining_w_dp: f32) -> Option<&str> {
    if presence.saved && remaining_w_dp >= 180.0 {
        presence.masked_hint.as_deref()
    } else {
        None
    }
}

/// Target Vault slot selected for inline 2-step clear confirmation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClearSecretTarget {
    PlanAccount {
        provider: String,
        account_id: String,
    },
    MeteredAccount {
        account_id: String,
    },
    HookupPlanInference {
        provider: String,
        account_id: Option<String>,
        scope_slug: String,
        account_plan_scope: String,
    },
    HookupManual {
        provider: String,
        custom_url: Option<String>,
    },
}

/// Presence metadata for a single secret slot (ZERO raw secrets stored).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SlotPresence {
    pub saved: bool,
    pub masked_hint: Option<String>,
    pub error_zh: Option<String>,
}

impl SlotPresence {
    fn from_secret(secret: Option<String>) -> Self {
        match secret
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
        {
            Some(val) => {
                let masked = mask_secret_for_display(&val);
                let hint = (!masked.is_empty()).then_some(masked);
                Self {
                    saved: true,
                    masked_hint: hint,
                    error_zh: None,
                }
            }
            None => Self::default(),
        }
    }

    fn from_error(err: &impl std::fmt::Display) -> Self {
        Self {
            saved: false,
            masked_hint: None,
            error_zh: Some(format!("凭据读取失败：{err}")),
        }
    }
}

/// Colors `(bg_rgba, fg_hex, optional_hc_border_rgba)` for `"已保存"` / `"凭据读取失败"` badge.
pub(super) fn vault_badge_style(
    is_dark: bool,
    is_err: bool,
) -> ([u8; 4], &'static str, Option<[u8; 4]>) {
    let hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    if is_err {
        return match (is_dark, hc) {
            (true, true) => (
                [0x2A, 0x12, 0x14, 255],
                "#FECACA",
                Some([0xFE, 0xCA, 0xCA, 255]),
            ),
            (false, true) => (
                [0xFE, 0xF2, 0xF2, 255],
                "#7F1D1D",
                Some([0x7F, 0x1D, 0x1D, 255]),
            ),
            (true, false) => ([0x2D, 0x17, 0x19, 255], "#FCA5A5", None),
            (false, false) => ([0xFE, 0xF2, 0xF2, 255], "#B91C1C", None),
        };
    }
    match (is_dark, hc) {
        (true, true) => (
            [0x16, 0x2E, 0x20, 255],
            "#86EFAC",
            Some([0x86, 0xEF, 0xAC, 255]),
        ),
        (false, true) => (
            [0xE3, 0xF4, 0xE9, 255],
            "#0D4F26",
            Some([0x0D, 0x4F, 0x26, 255]),
        ),
        (true, false) => ([48, 209, 88, 41], "#6EE79C", None),
        (false, false) => ([22, 163, 74, 31], "#166534", None),
    }
}

/// In-memory cache refreshed only on discrete state transitions (NEVER in render loops).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SecretPresenceCache {
    pub plan_account: SlotPresence,
    pub plan_ak_hint: Option<String>,
    pub metered_account: SlotPresence,
    pub hookup_key: SlotPresence,
    pub pending_clear_slot: Option<ClearSecretTarget>,
}

impl SecretPresenceCache {
    /// Refresh presence for the selected subscription plan account.
    pub fn refresh_plan_account(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        account_id: Option<&str>,
    ) {
        if matches!(provider.trim(), "antigravity" | "codex") {
            self.plan_account = SlotPresence::default();
            self.plan_ak_hint = None;
            return;
        }
        let Some(id) = account_id.map(str::trim).filter(|s| !s.is_empty()) else {
            self.plan_account = SlotPresence::default();
            self.plan_ak_hint = None;
            return;
        };
        let cv = CredentialVault::new(vault);
        match cv.load_plan_credentials(provider, Some(id)) {
            Ok(Some(creds)) => {
                let is_mimo = provider.trim() == "xiaomi_mimo";
                self.plan_ak_hint = if is_mimo {
                    None
                } else {
                    let m = mask_secret_for_display(&creds.access_key_id);
                    (!m.is_empty()).then_some(m)
                };
                self.plan_account = SlotPresence::from_secret(Some(creds.secret_access_key));
            }
            Ok(None) => {
                self.plan_account = SlotPresence::default();
                self.plan_ak_hint = None;
            }
            Err(e) => {
                self.plan_account = SlotPresence::from_error(&e);
                self.plan_ak_hint = None;
            }
        }
    }

    /// Refresh presence for the selected metered account API key slot.
    pub fn refresh_metered_account(&mut self, vault: &dyn SecretBackend, account_id: Option<&str>) {
        let Some(id) = account_id.map(str::trim).filter(|s| !s.is_empty()) else {
            self.metered_account = SlotPresence::default();
            return;
        };
        let cv = CredentialVault::new(vault);
        self.metered_account = match cv.load_metered_secret(id, "api_key") {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(e) => SlotPresence::from_error(&e),
        };
    }

    /// Refresh presence for a scoped plan inference key (obeys `D-38` and `D-HM-3`).
    pub fn refresh_hookup_plan(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        account_id: Option<&str>,
        scope_slug: &str,
        account_plan_scope: &str,
    ) {
        let cv = CredentialVault::new(vault);
        self.hookup_key = match cv.load_inference_key_scoped(
            provider,
            account_id,
            scope_slug,
            account_plan_scope,
        ) {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(e) => SlotPresence::from_error(&e),
        };
    }

    /// Refresh presence for a manual or custom-origin hookup key.
    pub fn refresh_hookup_manual(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        custom_url: Option<&str>,
    ) {
        let cv = CredentialVault::new(vault);
        self.hookup_key = match cv.load_manual_hookup_key(provider, custom_url) {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(e) => SlotPresence::from_error(&e),
        };
    }

    /// Clear cached hookup presence (e.g. local proxy mode or unparseable custom URL).
    pub fn clear_hookup_presence(&mut self) {
        self.hookup_key = SlotPresence::default();
    }

    /// Step 1 of inline 2-step clear: arm confirmation banner for `target`.
    pub fn arm_clear(&mut self, target: ClearSecretTarget) {
        self.pending_clear_slot = Some(target);
    }

    /// Cancel any armed inline 2-step clear confirmation.
    pub fn cancel_clear(&mut self) {
        self.pending_clear_slot = None;
    }

    /// Check whether inline clear confirmation is currently armed for `target`.
    #[cfg_attr(not(test), allow(dead_code))]
    pub fn is_clear_armed_for(&self, target: &ClearSecretTarget) -> bool {
        self.pending_clear_slot.as_ref() == Some(target)
    }

    /// Step 2 of inline 2-step clear: delete the armed Vault slot and update cache.
    /// Returns `Ok(false)` when no clear confirmation was armed.
    pub fn confirm_clear(&mut self, vault: &dyn SecretBackend) -> CoreResult<bool> {
        let Some(target) = self.pending_clear_slot.take() else {
            return Ok(false);
        };
        let cv = CredentialVault::new(vault);
        match target {
            ClearSecretTarget::PlanAccount {
                provider,
                account_id,
            } => {
                let include_legacy =
                    default_plan_account_id(&provider).ok().as_deref() == Some(account_id.trim());
                cv.delete_plan_credentials(&provider, &account_id, include_legacy)?;
                self.plan_account = SlotPresence::default();
                self.plan_ak_hint = None;
            }
            ClearSecretTarget::MeteredAccount { account_id } => {
                cv.delete_metered_secrets(&account_id)?;
                self.metered_account = SlotPresence::default();
            }
            ClearSecretTarget::HookupPlanInference {
                provider,
                account_id,
                scope_slug,
                account_plan_scope,
            } => {
                cv.delete_inference_key(
                    &provider,
                    account_id.as_deref(),
                    &scope_slug,
                    &account_plan_scope,
                )?;
                self.refresh_hookup_plan(
                    vault,
                    &provider,
                    account_id.as_deref(),
                    &scope_slug,
                    &account_plan_scope,
                );
            }
            ClearSecretTarget::HookupManual {
                provider,
                custom_url,
            } => {
                cv.delete_manual_hookup_key(&provider, custom_url.as_deref())?;
                self.hookup_key = SlotPresence::default();
            }
        }
        Ok(true)
    }
}

/// Guard ensuring tests and snapshot exports NEVER touch real Windows Credential Manager.
pub(crate) fn can_touch_real_vault() -> bool {
    !cfg!(test)
        && !cfg!(feature = "ui-snapshot")
        && !crate::win32_sys::window::no_activate_test_mode()
}

/// Canonical 5-scope Vault slot slug distinguishing Personal vs Team (`D-51` / `H-2`).
pub(crate) fn vault_scope_slug(scope: tpm_core::hookup::matrix::PlanScopeKind) -> &'static str {
    use tpm_core::hookup::matrix::PlanScopeKind;
    match scope {
        PlanScopeKind::VolcCodingPersonal => "coding_plan",
        PlanScopeKind::VolcCodingTeam => "coding_plan_team",
        PlanScopeKind::VolcAgentPersonal => "agent_plan",
        PlanScopeKind::VolcAgentTeam => "agent_plan_team",
        PlanScopeKind::BailianCoding => "coding_plan",
        PlanScopeKind::BailianToken | PlanScopeKind::MimoToken => "token_plan",
    }
}

pub(crate) fn current_hookup_clear_target(st: &SettingsState) -> Option<ClearSecretTarget> {
    match st.hookup_source_kind.as_str() {
        "plan" => {
            let scope = resolve_plan_scope_kind(st)?;
            let acct_plan_scope = st
                .hookup_plan_account_id
                .as_deref()
                .and_then(|id| st.plan_accounts.iter().find(|a| a.account_id == id))
                .map(|a| a.plan_scope.clone())
                .unwrap_or_else(|| "all".to_string());
            Some(ClearSecretTarget::HookupPlanInference {
                provider: st.hookup_provider.clone(),
                account_id: st.hookup_plan_account_id.clone(),
                scope_slug: vault_scope_slug(scope).to_string(),
                account_plan_scope: acct_plan_scope,
            })
        }
        "manual" => {
            let custom_url = (st.hookup_provider == "custom")
                .then(|| st.hookup_base_url.trim().to_string())
                .filter(|s| !s.is_empty());
            if st.hookup_provider == "custom" && custom_url.is_none() {
                return None;
            }
            Some(ClearSecretTarget::HookupManual {
                provider: st.hookup_provider.clone(),
                custom_url,
            })
        }
        _ => None,
    }
}

/// Build `D-51` Vault metadata + extra row height for `page_metered_crud.rs` (`<= +12 LOC`).
pub(crate) fn metered_vault_meta(
    st: &SettingsState,
) -> (
    f32,
    crate::main_window::settings::components::VaultEditMeta<'_>,
) {
    let saved = st.vault_status.metered_account.saved
        && st.selected_metered_idx < st.metered_accounts.len();
    let clear_armed = matches!(
        st.vault_status.pending_clear_slot,
        Some(ClearSecretTarget::MeteredAccount { .. })
    );
    let extra_h = crate::main_window::settings::components::vault_edit_extra_h(
        saved && st.met_edit_key.is_empty(),
        clear_armed,
    );
    let meta = crate::main_window::settings::components::VaultEditMeta {
        saved,
        masked_hint: st.vault_status.metered_account.masked_hint.as_deref(),
        clear_slot_kind: saved.then_some(1),
        clear_armed,
        vault_error_zh: st.vault_status.metered_account.error_zh.as_deref(),
    };
    (extra_h, meta)
}

impl SettingsState {
    pub fn refresh_plan_vault_status_with(&mut self, vault: &dyn SecretBackend) {
        if let Some(acc) = self
            .plan_accounts
            .get(self.selected_plan_idx)
            .filter(|a| a.provider == self.acc_provider)
        {
            let prov = acc.provider.clone();
            let id = acc.account_id.clone();
            self.vault_status
                .refresh_plan_account(vault, &prov, Some(&id));
        } else {
            self.vault_status.plan_account = SlotPresence::default();
            self.vault_status.plan_ak_hint = None;
        }
    }

    pub fn refresh_metered_vault_status_with(&mut self, vault: &dyn SecretBackend) {
        let id = self
            .metered_accounts
            .get(self.selected_metered_idx)
            .map(|a| a.account_id.clone());
        self.vault_status
            .refresh_metered_account(vault, id.as_deref());
    }

    pub fn refresh_hookup_vault_status_with(&mut self, vault: &dyn SecretBackend) {
        match current_hookup_clear_target(self) {
            Some(ClearSecretTarget::HookupPlanInference {
                provider,
                account_id,
                scope_slug,
                account_plan_scope,
            }) => self.vault_status.refresh_hookup_plan(
                vault,
                &provider,
                account_id.as_deref(),
                &scope_slug,
                &account_plan_scope,
            ),
            Some(ClearSecretTarget::HookupManual {
                provider,
                custom_url,
            }) => self
                .vault_status
                .refresh_hookup_manual(vault, &provider, custom_url.as_deref()),
            _ => self.vault_status.clear_hookup_presence(),
        }
    }

    pub fn refresh_all_vault_status_with(&mut self, vault: &dyn SecretBackend) {
        self.refresh_plan_vault_status_with(vault);
        self.refresh_metered_vault_status_with(vault);
        self.refresh_hookup_vault_status_with(vault);
    }

    pub fn refresh_plan_vault_status_prod(&mut self) {
        if can_touch_real_vault() {
            let kr = WinVaultKeyring::production();
            self.refresh_plan_vault_status_with(&kr);
        }
    }

    pub fn refresh_metered_vault_status_prod(&mut self) {
        if can_touch_real_vault() {
            let kr = WinVaultKeyring::production();
            self.refresh_metered_vault_status_with(&kr);
        }
    }

    pub fn refresh_hookup_vault_status_prod(&mut self) {
        if can_touch_real_vault() {
            let kr = WinVaultKeyring::production();
            self.refresh_hookup_vault_status_with(&kr);
        }
    }

    pub fn refresh_all_vault_status_prod(&mut self) {
        if can_touch_real_vault() {
            let kr = WinVaultKeyring::production();
            self.refresh_all_vault_status_with(&kr);
        }
    }

    pub fn confirm_clear_secret_with(&mut self, vault: &dyn SecretBackend) -> CoreResult<bool> {
        let is_hookup = matches!(
            self.vault_status.pending_clear_slot,
            Some(
                ClearSecretTarget::HookupPlanInference { .. }
                    | ClearSecretTarget::HookupManual { .. }
            )
        );
        let cleared = self.vault_status.confirm_clear(vault)?;
        if cleared {
            self.revealed_fields.clear();
            let msg = "已清除凭据库中保存的密钥（账号与配置已保留）".to_string();
            if is_hookup {
                self.hookup_feedback = Some((msg, false));
            } else {
                self.status_feedback = Some((msg, false));
            }
        }
        Ok(cleared)
    }

    pub fn confirm_clear_secret_prod(&mut self) -> bool {
        if !can_touch_real_vault() {
            self.vault_status.cancel_clear();
            return false;
        }
        let kr = WinVaultKeyring::production();
        match self.confirm_clear_secret_with(&kr) {
            Ok(cleared) => cleared,
            Err(e) => {
                let msg = format!("清除密钥失败：{}", e.to_user_zh());
                self.status_feedback = Some((msg.clone(), true));
                self.hookup_feedback = Some((msg, true));
                false
            }
        }
    }
}

#[cfg(test)]
#[path = "vault_status_tests.rs"]
mod tests;
