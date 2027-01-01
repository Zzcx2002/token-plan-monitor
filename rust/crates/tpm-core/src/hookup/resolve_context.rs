#![forbid(unsafe_code)]

//! Single source of truth for Hookup context resolution (`hookup_resolve_context`):
//! canonical scope slug, `key_pool_hint`, dynamic scope-aware placeholders, Vault status
//! (honest `vault_read_error`), allowlist, and all 9 CLI env-overridden target paths.

use std::path::Path;

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::BATCH_CLI_ORDER;
use crate::hookup::catalog_cache::load_models_cache;
use crate::hookup::catalog_parse::static_fallback_models;
use crate::hookup::diff_preview::mask_secret_for_display;
use crate::hookup::matrix::{
    lookup_plan_cli_route, normalize_bailian_coding_endpoint, resolve_route_base_url,
    PlanScopeKind, BAILIAN_CODING_ENDPOINT_CN, BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT,
};
use crate::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID;
use crate::hookup::prefs::{load_hookup_prefs_file, read_bailian_coding_endpoint_pref};
use crate::hookup::probe::{resolve_home, HookupEnv};
use crate::hookup::probe_auth::zeroize_string;
use crate::hookup::targets::get_hookup_target;
use crate::vault::{CredentialVault, SecretBackend};

/// Scope-aware key placeholder (ZERO generic `"sk-..."` on non-MiMo or Plan scopes).
pub const fn key_placeholder_for_scope(scope: PlanScopeKind) -> &'static str {
    match scope {
        PlanScopeKind::BailianCoding => "sk-sp-...",
        PlanScopeKind::BailianToken => "阿里云百炼 Token Plan 专属密钥",
        PlanScopeKind::MimoToken => "tp- / ttp- / tpp-...",
        PlanScopeKind::VolcCodingPersonal => "UUID / ARK Key（方舟 API Key）",
        PlanScopeKind::VolcCodingTeam => "UUID / ARK Key（企业席位专属密钥）",
        PlanScopeKind::VolcAgentPersonal => "UUID / ARK Key（Agent Plan 专属密钥）",
        PlanScopeKind::VolcAgentTeam => "UUID / ARK Key（Agent Plan 企业席位专属密钥）",
    }
}

/// Resolve canonical `PlanScopeKind` from provider + scope string + optional `is_team` flag.
pub fn resolve_plan_scope_kind(
    provider: &str,
    plan_scope: &str,
    is_team: Option<bool>,
) -> CoreResult<PlanScopeKind> {
    let prov = provider.trim();
    let raw = plan_scope.trim().to_ascii_lowercase();
    let explicit_team = matches!(raw.as_str(), "coding_plan_team" | "agent_plan_team");
    let team = is_team.unwrap_or(false) || explicit_team;
    let norm = match raw.as_str() {
        "coding" | "coding_plan" | "coding_plan_team" => "coding_plan",
        "agent" | "agent_plan" | "agent_plan_team" => "agent_plan",
        "token" | "token_plan" => "token_plan",
        other => other,
    };
    PlanScopeKind::from_provider_and_scope(prov, norm, team).ok_or_else(|| {
        CoreError::Validation(format!("不支持的服务商与套餐组合：{prov}/{plan_scope}"))
    })
}

#[derive(Debug, Clone, Default)]
pub struct HookupResolveContextRequest {
    pub provider: String,
    pub plan_scope: String,
    pub account_id: Option<String>,
    pub account_plan_scope: Option<String>,
    pub region: Option<String>,
    pub is_team: Option<bool>,
    pub cli_targets: Vec<String>,
    pub openclaw_agent_id: Option<String>,
    pub home_override: Option<String>,
    pub bailian_coding_endpoint: Option<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ResolvedHookupTarget {
    pub cli_target: String,
    pub config_path: String,
    pub auth_profiles_path: Option<String>,
    pub models_path: Option<String>,
    pub api_mode: String,
    pub base_url: String,
    pub env_override_used: Option<String>,
    pub supports_restore_default: bool,
    pub saved_pref: Option<crate::schema::hookup::GenericHookupPrefs>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct HookupResolveContext {
    pub canonical_scope_slug: String,
    pub key_pool_hint: String,
    pub key_placeholder: String,
    pub vault_saved: bool,
    pub vault_masked_suffix: Option<String>,
    pub vault_read_error: Option<String>,
    pub default_model: String,
    pub known_allowlist: Vec<String>,
    pub resolved_targets: Vec<ResolvedHookupTarget>,
    pub bailian_coding_endpoint: Option<String>,
    pub quota_region_hint_zh: Option<String>,
    pub prefs_warning_zh: Option<String>,
    pub saved_prefs_present: bool,
}

fn env_override_used_for(cli: &str, env: &HookupEnv) -> Option<String> {
    let pick = |pairs: &[(&str, &Option<String>)]| -> Option<String> {
        pairs
            .iter()
            .find(|(_, val)| val.is_some())
            .map(|(name, _)| (*name).to_string())
    };
    match cli {
        "claude" => pick(&[("CLAUDE_CONFIG_DIR", &env.claude_config_dir)]),
        "codex" => pick(&[("CODEX_HOME", &env.codex_home)]),
        "hermes" => pick(&[
            ("HERMES_HOME", &env.hermes_home),
            ("LOCALAPPDATA", &env.local_appdata),
        ]),
        "openclaw" => pick(&[
            ("OPENCLAW_CONFIG_PATH", &env.openclaw_config_path),
            ("OPENCLAW_STATE_DIR", &env.openclaw_state_dir),
            ("OPENCLAW_HOME", &env.openclaw_home),
        ]),
        "opencode" => pick(&[
            ("OPENCODE_CONFIG", &env.opencode_config),
            ("XDG_CONFIG_HOME", &env.xdg_config_home),
        ]),
        "kimi_code" => pick(&[("KIMI_CODE_HOME", &env.kimi_code_home)]),
        "zcode" => pick(&[
            (
                "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
                &env.zcode_personal_provider_config_file,
            ),
            ("ZCODE_DATA_BASE_DIR", &env.zcode_data_base_dir),
            ("HOME", &env.home_env),
        ]),
        "minimax_code" => pick(&[
            ("MINIMAX_DATA_DIR", &env.minimax_data_dir),
            ("MAVIS_DATA_DIR", &env.mavis_data_dir),
            ("MINIMAX_PROFILE", &env.minimax_profile),
        ]),
        "qwen_code" => pick(&[("QWEN_HOME", &env.qwen_home)]),
        _ => None,
    }
}

fn load_allowlist(
    provider: &str,
    default_model: &str,
    url_key: &str,
    data_dir: Option<&Path>,
) -> Vec<String> {
    let mut ids: Vec<String> = Vec::new();
    if let Some(dir) = data_dir {
        for scope in ["openai", "anthropic", "claude", "codex"] {
            if let Ok(snap) = load_models_cache(dir, provider, scope, url_key, 0.0) {
                for id in snap.ids {
                    if !ids.contains(&id) {
                        ids.push(id);
                    }
                }
            }
        }
    }
    if ids.is_empty() {
        for item in static_fallback_models(provider) {
            if !ids.contains(&item.id) {
                ids.push(item.id);
            }
        }
    }
    if !default_model.is_empty()
        && default_model != "auto"
        && !ids.iter().any(|m| m == default_model)
    {
        ids.insert(0, default_model.to_string());
    }
    ids
}

/// Resolve full Hookup context using explicit `home` and `env` (for deterministic tests).
pub fn resolve_hookup_context_with_env<B: SecretBackend + ?Sized>(
    req: &HookupResolveContextRequest,
    vault: &B,
    data_dir: Option<&Path>,
    home: &Path,
    env: &HookupEnv,
) -> CoreResult<HookupResolveContext> {
    let kind = resolve_plan_scope_kind(&req.provider, &req.plan_scope, req.is_team)?;
    let slug = kind.canonical_scope_slug();
    let mut prefs_warning_zh: Option<String> = None;
    let (eff_region, bailian_coding_endpoint, quota_region_hint_zh) =
        if kind == PlanScopeKind::BailianCoding {
            let ep = if let Some(raw) = req
                .bailian_coding_endpoint
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                normalize_bailian_coding_endpoint(raw)?.to_string()
            } else if let Some(raw) = req
                .region
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                normalize_bailian_coding_endpoint(raw)?.to_string()
            } else if let Some(dir) = data_dir {
                match load_hookup_prefs_file(dir) {
                    Ok(pf) => read_bailian_coding_endpoint_pref(&pf).to_string(),
                    Err(err) => {
                        prefs_warning_zh = Some(format!(
                            "读取 hookup_prefs.json 失败（已回退国内默认节点）：{}",
                            err.to_user_zh()
                        ));
                        BAILIAN_CODING_ENDPOINT_CN.to_string()
                    }
                }
            } else {
                BAILIAN_CODING_ENDPOINT_CN.to_string()
            };
            (
                ep.clone(),
                Some(ep),
                Some(BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT.to_string()),
            )
        } else {
            let r = req
                .region
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| kind.default_region())
                .to_string();
            (r, None, None)
        };
    let oc_agent = req
        .openclaw_agent_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(DEFAULT_OPENCLAW_AGENT_ID);

    let cv = CredentialVault::new(vault);
    let acct_scope = req.account_plan_scope.as_deref().unwrap_or("all");
    let (vault_saved, vault_masked_suffix, vault_read_error) = match cv.load_inference_key_scoped(
        kind.provider(),
        req.account_id.as_deref(),
        slug,
        acct_scope,
    ) {
        Ok(Some(mut secret)) => {
            let masked = mask_secret_for_display(&secret);
            zeroize_string(&mut secret);
            (true, (!masked.is_empty()).then_some(masked), None)
        }
        Ok(None) => (false, None, None),
        Err(err) => (false, None, Some(err.to_user_zh())),
    };

    let targets_list: Vec<&str> = if req.cli_targets.is_empty() {
        BATCH_CLI_ORDER.to_vec()
    } else {
        req.cli_targets
            .iter()
            .map(|s| s.trim())
            .filter(|s| !s.is_empty())
            .collect()
    };

    let claude_spec = lookup_plan_cli_route(kind, "claude")
        .ok_or_else(|| CoreError::Validation("未找到对应的套餐路由规则".to_string()))?;
    let default_model = claude_spec.default_model.to_string();
    let key_pool_hint = claude_spec.key_pool_hint.to_string();
    let cache_url_key = resolve_route_base_url(claude_spec, &eff_region).unwrap_or_default();
    let known_allowlist = load_allowlist(kind.provider(), &default_model, &cache_url_key, data_dir);

    let loaded_prefs = data_dir.and_then(|dir| match load_hookup_prefs_file(dir) {
        Ok(pf) => Some(pf),
        Err(err) => {
            if prefs_warning_zh.is_none() {
                prefs_warning_zh =
                    Some(format!("读取 hookup_prefs.json 失败：{}", err.to_user_zh()));
            }
            None
        }
    });
    let mut saved_prefs_present = false;
    let mut resolved_targets = Vec::with_capacity(targets_list.len());
    for cli_id in targets_list {
        let target_spec = get_hookup_target(cli_id)?;
        let route_spec = lookup_plan_cli_route(kind, cli_id)
            .ok_or_else(|| CoreError::Validation(format!("未找到 {cli_id} 的套餐路由规则")))?;
        let base_url = resolve_route_base_url(route_spec, &eff_region)?;
        let (cfg_path, oc_paths) = env
            .resolve_target_path(cli_id, home, oc_agent)
            .map_err(CoreError::Validation)?;
        let api_mode = if cli_id == "claude" {
            "anthropic_messages".to_string()
        } else {
            route_spec.api_mode.to_string()
        };
        let saved_pref = loaded_prefs.as_ref().and_then(|pf| {
            crate::hookup::prefs::read_scoped_hookup_pref(
                pf,
                cli_id,
                kind.provider(),
                kind,
                &eff_region,
            )
        });
        if saved_pref.is_some() {
            saved_prefs_present = true;
        }
        let (eff_api_mode, eff_base_url) = match saved_pref {
            Some(ref sp) => (
                if sp.api_mode.trim().is_empty() {
                    api_mode
                } else {
                    sp.api_mode.clone()
                },
                if sp.base_url.trim().is_empty() {
                    base_url
                } else {
                    sp.base_url.clone()
                },
            ),
            None => (api_mode, base_url),
        };
        let (auth_profiles_path, models_path) = match oc_paths {
            Some(oc) => (
                Some(oc.auth_profiles_path.display().to_string()),
                Some(oc.models_path.display().to_string()),
            ),
            None => (None, None),
        };
        resolved_targets.push(ResolvedHookupTarget {
            cli_target: cli_id.to_string(),
            config_path: cfg_path.display().to_string(),
            auth_profiles_path,
            models_path,
            api_mode: eff_api_mode,
            base_url: eff_base_url,
            env_override_used: env_override_used_for(cli_id, env),
            supports_restore_default: target_spec.supports_restore_default,
            saved_pref,
        });
    }

    Ok(HookupResolveContext {
        canonical_scope_slug: slug.to_string(),
        key_pool_hint,
        key_placeholder: key_placeholder_for_scope(kind).to_string(),
        vault_saved,
        vault_masked_suffix,
        vault_read_error,
        default_model,
        known_allowlist,
        resolved_targets,
        bailian_coding_endpoint,
        quota_region_hint_zh,
        prefs_warning_zh,
        saved_prefs_present,
    })
}

/// Resolve full Hookup context using process env (or isolated empty env when `home_override` is set).
pub fn resolve_hookup_context<B: SecretBackend + ?Sized>(
    req: &HookupResolveContextRequest,
    vault: &B,
    data_dir: Option<&Path>,
) -> CoreResult<HookupResolveContext> {
    let home_ovr = req
        .home_override
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(Path::new);
    let home = resolve_home(home_ovr);
    let env = HookupEnv::for_home(home_ovr);
    resolve_hookup_context_with_env(req, vault, data_dir, &home, &env)
}
