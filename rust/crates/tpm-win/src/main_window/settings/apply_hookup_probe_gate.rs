#![forbid(unsafe_code)]

//! Async `hookup_probe_auth` preflight gate before single/batch CLI writes (`AC-H1-02`).
//! Blocks `401`/`403`/`wrong_key_pool`/`blocked_url`/`network_error` with `0 B` written on disk.

use std::path::Path;

#[cfg(test)]
use tpm_core::hookup::probe_auth::probe_hookup_auth_with_transport;
use tpm_core::hookup::probe_auth::{
    HookupProbeAuthRequest, HookupProbeAuthResponse, HookupProbeAuthStatus,
};
#[cfg(test)]
use tpm_core::http::HttpTransport;
#[cfg(test)]
use tpm_core::vault::SecretBackend;

use crate::main_window::settings::apply_hookup::execute_hookup_confirm_action;
#[cfg(test)]
use crate::main_window::settings::apply_hookup::execute_hookup_confirm_with;
use crate::main_window::settings::hookup_drafts::resolve_plan_scope_kind;
use crate::main_window::settings::page_hookup_confirm::HookupConfirmState;
use crate::main_window::settings::SettingsState;

/// True when a probe result must block writing CLI configs on disk.
pub const fn is_probe_auth_blocking(status: HookupProbeAuthStatus) -> bool {
    matches!(
        status,
        HookupProbeAuthStatus::AuthFailed
            | HookupProbeAuthStatus::WrongKeyPool
            | HookupProbeAuthStatus::BlockedUrl
            | HookupProbeAuthStatus::NetworkError
    )
}

fn canonical_scope_for(st: &SettingsState) -> String {
    resolve_plan_scope_kind(st)
        .map(|s| s.canonical_scope_slug().to_string())
        .unwrap_or_else(|| match st.hookup_provider.as_str() {
            "xiaomi_mimo" => "token_plan".to_string(),
            _ => "coding_plan".to_string(),
        })
}

fn account_plan_scope_opt(st: &SettingsState) -> Option<String> {
    st.hookup_plan_account_id.as_deref().and_then(|id| {
        st.plan_accounts
            .iter()
            .find(|a| a.account_id == id)
            .map(|a| a.plan_scope.clone())
    })
}

/// Build a preflight [`HookupProbeAuthRequest`] for the active confirm card, or `None` when
/// preflight should be bypassed (`Restore`, explicit user skip, `proxy`, or `env_key` mode).
pub fn build_probe_auth_request_for_confirm(st: &SettingsState) -> Option<HookupProbeAuthRequest> {
    if st.hookup_skip_probe_auth || st.hookup_source_kind == "proxy" {
        return None;
    }
    let confirm = st.hookup_confirm.as_ref()?;
    let manual_key = st.hookup_api_key.trim();
    let api_key = (!manual_key.is_empty()).then(|| manual_key.to_string());
    let is_manual_mode = st.hookup_source_kind != "plan";
    match confirm {
        HookupConfirmState::Restore(_) => None,
        HookupConfirmState::Apply(c) => {
            if c.hard_blocked_reason.is_some() || c.eff_auth_style == "env_key" {
                return None;
            }
            let env_key = (!c.eff_env_key.trim().is_empty()).then(|| c.eff_env_key.clone());
            let model = (!c.new_model.trim().is_empty()).then(|| c.new_model.clone());
            Some(HookupProbeAuthRequest {
                provider: c.eff_provider.clone(),
                plan_scope: canonical_scope_for(st),
                account_id: st.hookup_plan_account_id.clone(),
                account_plan_scope: account_plan_scope_opt(st),
                api_mode: c.eff_api_mode.clone(),
                base_url: c.canonical_base_url.clone(),
                api_key,
                env_key,
                model,
                allow_unofficial_manual: c.unofficial_domain_checked,
                is_manual_mode,
            })
        }
        HookupConfirmState::Batch(b) => {
            if b.hard_blocked_reason.is_some() {
                return None;
            }
            let first = b.rows.iter().find(|r| r.eff_auth_style != "env_key")?;
            let env_key = (!first.eff_env_key.trim().is_empty()).then(|| first.eff_env_key.clone());
            let model = (!first.new_model.trim().is_empty()).then(|| first.new_model.clone());
            Some(HookupProbeAuthRequest {
                provider: b.eff_provider.clone(),
                plan_scope: b.plan_scope.canonical_scope_slug().to_string(),
                account_id: st.hookup_plan_account_id.clone(),
                account_plan_scope: account_plan_scope_opt(st),
                api_mode: first.eff_api_mode.clone(),
                base_url: first.canonical_base_url.clone(),
                api_key,
                env_key,
                model,
                allow_unofficial_manual: b.unofficial_domain_checked,
                is_manual_mode,
            })
        }
    }
}

pub(crate) fn dispatch_confirm_hookup(
    st: &mut SettingsState,
    data_dir: Option<&Path>,
) -> crate::main_window::settings::dispatch::SettingsEffect {
    use crate::main_window::settings::dispatch::SettingsEffect;
    if let Some(req) = build_probe_auth_request_for_confirm(st) {
        st.hookup_probe_auth_gen = st.hookup_probe_auth_gen.saturating_add(1);
        st.hookup_probe_auth_in_flight = true;
        st.hookup_probe_auth_result = None;
        set_confirm_in_progress(st, true);
        SettingsEffect::ProbeHookupAuthAsync {
            gen: st.hookup_probe_auth_gen,
            req: Box::new(req),
        }
    } else {
        if let Some(dir) = data_dir {
            let _ = execute_hookup_confirm_action(st, dir);
        }
        SettingsEffect::None
    }
}

pub(crate) fn set_confirm_in_progress(st: &mut SettingsState, in_progress: bool) {
    match st.hookup_confirm.as_mut() {
        Some(HookupConfirmState::Apply(c)) => c.in_progress = in_progress,
        Some(HookupConfirmState::Restore(r)) => r.in_progress = in_progress,
        Some(HookupConfirmState::Batch(b)) => b.in_progress = in_progress,
        None => {}
    }
}

/// Apply async probe result on UI thread (ignores stale generations).
/// On blocking failure: clears `in_progress`, stores redacted result, touches `0 B` on disk.
pub fn apply_probe_auth_result(
    st: &mut SettingsState,
    gen: u64,
    resp: HookupProbeAuthResponse,
    data_dir: Option<&Path>,
) -> bool {
    if gen != st.hookup_probe_auth_gen {
        return false;
    }
    st.hookup_probe_auth_in_flight = false;
    if is_probe_auth_blocking(resp.status) {
        set_confirm_in_progress(st, false);
        st.hookup_feedback = Some((resp.message_zh.clone(), true));
        st.hookup_probe_auth_result = Some(resp);
        return true;
    }
    st.hookup_probe_auth_result = None;
    if let Some(dir) = data_dir {
        let _ = execute_hookup_confirm_action(st, dir);
    } else {
        set_confirm_in_progress(st, false);
    }
    true
}

/// Deterministic testable entry point: runs `hookup_probe_auth` against `transport` and `vault`
/// before writing. On `auth_failed` (`401`/`403`), `wrong_key_pool`, `blocked_url`, or
/// `network_error`, returns `false` with `0 B` created/modified on disk.
#[cfg(test)]
#[allow(clippy::too_many_arguments)]
pub fn execute_hookup_confirm_with_probe_transport<T, B, FL, FS>(
    st: &mut SettingsState,
    data_dir: &Path,
    home_override: Option<&Path>,
    vault: &B,
    transport: &T,
    load_inf_key: FL,
    save_inf_key: FS,
) -> bool
where
    T: HttpTransport,
    B: SecretBackend + ?Sized,
    FL: FnOnce(&str, Option<&str>) -> Result<Option<String>, String>,
    FS: FnOnce(&str, Option<&str>, &str) -> Result<(), String>,
{
    if let Some(req) = build_probe_auth_request_for_confirm(st) {
        let resp = probe_hookup_auth_with_transport(&req, vault, transport);
        if is_probe_auth_blocking(resp.status) {
            set_confirm_in_progress(st, false);
            st.hookup_feedback = Some((resp.message_zh.clone(), true));
            st.hookup_probe_auth_result = Some(resp);
            return false;
        }
        st.hookup_probe_auth_result = None;
    }
    execute_hookup_confirm_with(st, data_dir, home_override, load_inf_key, save_inf_key)
}
