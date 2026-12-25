#![forbid(unsafe_code)]

//! Redacted state structs and eligibility gate for `page_hookup_confirm.rs`.

use std::fmt;
use std::path::PathBuf;

use tpm_core::hookup::diff_preview::CliDiffPreviewEntry;

pub struct HookupApplyConfirmState {
    pub cli_target: &'static str,
    pub cli_label: &'static str,
    pub resolved_path: PathBuf,
    pub will_create: bool,
    pub expected_digest: String,
    pub expected_auth_digest: Option<String>,
    pub expected_models_digest: Option<String>,
    pub protocol_label: &'static str,
    pub canonical_base_url: String,
    pub billing_attribution: &'static str,
    pub old_model: Option<String>,
    pub new_model: String,
    pub masked_key: String,
    pub key_source_note: &'static str,
    pub backup_policy: &'static str,
    pub is_personal_data_auth: bool,
    pub out_of_allowlist: bool,
    pub base_url_verified: bool,
    pub hard_blocked_reason: Option<String>,
    pub interactive_checked: bool,
    pub out_of_allowlist_checked: bool,
    pub unofficial_domain_checked: bool,
    pub in_progress: bool,
    /// Cached normalized fields for execution (never logged via `Debug`).
    pub eff_provider: String,
    pub eff_api_mode: String,
    pub eff_auth_style: String,
    pub eff_env_key: String,
    pub eff_reasoning_effort: String,
    pub eff_subagent_model: String,
    pub eff_auto_mode_model: String,
    pub eff_openclaw_agent_id: String,
    pub save_inference_key: bool,
}

impl fmt::Debug for HookupApplyConfirmState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("HookupApplyConfirmState")
            .field("cli_target", &self.cli_target)
            .field("resolved_path", &self.resolved_path)
            .field("will_create", &self.will_create)
            .field("protocol_label", &self.protocol_label)
            .field("canonical_base_url", &self.canonical_base_url)
            .field("billing_attribution", &self.billing_attribution)
            .field("new_model", &self.new_model)
            .field("masked_key", &self.masked_key)
            .field("out_of_allowlist", &self.out_of_allowlist)
            .field("base_url_verified", &self.base_url_verified)
            .field("hard_blocked", &self.hard_blocked_reason.is_some())
            .finish()
    }
}

#[derive(Debug)]
pub struct HookupRestoreConfirmState {
    pub cli_target: &'static str,
    pub cli_label: &'static str,
    pub resolved_path: PathBuf,
    pub expected_digest: String,
    pub expected_auth_digest: Option<String>,
    pub expected_models_digest: Option<String>,
    pub openclaw_agent_id: String,
    pub summary: &'static str,
    pub backup_policy: &'static str,
    pub hard_blocked_reason: Option<String>,
    pub in_progress: bool,
}

#[derive(Debug)]
pub enum HookupConfirmState {
    Apply(Box<HookupApplyConfirmState>),
    Restore(Box<HookupRestoreConfirmState>),
}

/// Unbypassable gate: returns `true` iff every compliance & block condition passes (`D-38`).
pub fn can_confirm_hookup_apply(c: &HookupApplyConfirmState) -> bool {
    c.hard_blocked_reason.is_none()
        && !c.in_progress
        && c.interactive_checked
        && (!c.out_of_allowlist || c.out_of_allowlist_checked)
        && (c.base_url_verified || c.unofficial_domain_checked)
}

/// Build an inline apply confirm state from a `CliDiffPreviewEntry` (never retains raw keys).
#[allow(clippy::too_many_arguments)]
pub fn from_preview_entry(
    entry: &CliDiffPreviewEntry,
    cli_label: &'static str,
    expected_digest: String,
    expected_auth_digest: Option<String>,
    expected_models_digest: Option<String>,
    key_source_note: &'static str,
    is_personal_data_auth: bool,
    base_url_verified: bool,
    st: &crate::main_window::settings::SettingsState,
    eff_openclaw_agent_id: String,
) -> HookupApplyConfirmState {
    HookupApplyConfirmState {
        cli_target: entry.cli_target,
        cli_label,
        resolved_path: entry.resolved_path.clone(),
        will_create: entry.will_create,
        expected_digest,
        expected_auth_digest,
        expected_models_digest,
        protocol_label: entry.protocol_label,
        canonical_base_url: entry.normalized_base_url.clone(),
        billing_attribution: entry.billing_attribution,
        old_model: entry.old_model.clone(),
        new_model: entry.new_model.clone(),
        masked_key: entry.masked_key.clone(),
        key_source_note,
        backup_policy: entry.backup_policy,
        is_personal_data_auth,
        out_of_allowlist: entry.out_of_allowlist,
        base_url_verified,
        hard_blocked_reason: None,
        interactive_checked: false,
        out_of_allowlist_checked: false,
        unofficial_domain_checked: false,
        in_progress: false,
        eff_provider: st.hookup_provider.clone(),
        eff_api_mode: st.hookup_api_mode.clone(),
        eff_auth_style: st.hookup_auth_style.clone(),
        eff_env_key: st.hookup_env_key.clone(),
        eff_reasoning_effort: st.hookup_reasoning_effort.clone(),
        eff_subagent_model: st.hookup_subagent_model.clone(),
        eff_auto_mode_model: st.hookup_auto_mode_model.clone(),
        eff_openclaw_agent_id,
        save_inference_key: st.hookup_save_inference_key,
    }
}
