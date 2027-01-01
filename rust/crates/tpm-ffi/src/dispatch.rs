#![forbid(unsafe_code)]

//! Unified flat JSON command router for `tpm_runtime_dispatch_json`.
//! Handles `save_config`, `delete_plan_account`, `set_metered_account`,
//! `query_history`, `export_metered_csv`, `refresh_offline_provider`,
//! and delegates `hookup_*` to [`crate::dispatch_hookup`].

use std::sync::Arc;

use serde_json::{json, Value};
use tpm_core::__serde::Serialize;
use tpm_core::metered::proxy::is_forbidden_host;
use tpm_core::runtime::export_helper::{
    export_metered_csv_from_data_dir, query_history_snapshot_with_days, refresh_local_provider_now,
};
use tpm_core::runtime::state_load::{
    load_live_view_state_with_default_idle, update_agents_file_locked,
};
use tpm_core::schema::config::{AppearancePreferences, ConfigFile, WidgetFile};
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::{read_json_value, write_schema_json};
use tpm_core::vault::{default_plan_account_id, validate_metered_account_id, CredentialVault};

use crate::dispatch_agents::handle_agent_cmd;
use crate::dispatch_hookup::handle_hookup_cmd;
use crate::{TpmRuntime, TPM_EVENT_CONFIG_CHANGED, TPM_EVENT_SNAPSHOT_UPDATED};

fn ok_json(extra: Value) -> String {
    let mut obj = match extra {
        Value::Object(m) => m,
        _ => serde_json::Map::new(),
    };
    obj.insert("ok".to_string(), Value::Bool(true));
    Value::Object(obj).to_string()
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ErrorDto<'a> {
    ok: bool,
    error_zh: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    error_kind: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    prefs_warning_zh: Option<&'a str>,
}

fn err_json(msg: &str) -> String {
    json!({"ok": false, "error_zh": msg}).to_string()
}

pub(crate) fn err_json_kind(
    kind: &str,
    msg: &str,
    vault_error_zh: Option<&str>,
    prefs_warning_zh: Option<&str>,
) -> String {
    let dto = ErrorDto {
        ok: false,
        error_zh: msg,
        error_kind: Some(kind),
        vault_error_zh,
        prefs_warning_zh,
    };
    serde_json::to_string(&dto).unwrap_or_else(|_| err_json(msg))
}

/// Reload `rt.current_state` without holding any mutex across disk I/O or collector wake.
pub(crate) fn refresh_state_after_config_change(rt: &TpmRuntime) {
    let prev_is_dark = rt
        .current_state
        .lock()
        .ok()
        .and_then(|g| g.as_ref().map(|s| s.system_is_dark))
        .unwrap_or(false);
    let next_state = load_live_view_state_with_default_idle(&rt.data_dir, prev_is_dark, false);
    if let Ok(mut g) = rt.current_state.lock() {
        *g = Some(next_state);
    }
    if let Ok(g) = rt.collector.lock() {
        if let Some(ref c) = *g {
            c.trigger_refresh();
        }
    }
}

fn merge_appearance_rmw(
    rt: &TpmRuntime,
    incoming: &serde_json::Map<String, Value>,
) -> Result<AppearancePreferences, String> {
    let path = rt.data_dir.join("appearance.json");
    let mut current_val = read_json_value(&path)
        .map_err(|e| format!("读取外观配置失败：{e}"))?
        .unwrap_or_else(|| json!({}));
    if !current_val.is_object() {
        current_val = json!({});
    }
    if let Some(cur_obj) = current_val.as_object_mut() {
        for (k, v) in incoming {
            if k == "extra" {
                if let Some(extra_map) = v.as_object() {
                    for (ek, ev) in extra_map {
                        cur_obj.insert(ek.clone(), ev.clone());
                    }
                }
            } else {
                cur_obj.insert(k.clone(), v.clone());
            }
        }
    }
    let parsed = AppearancePreferences::from_json_tolerant(&current_val);
    write_schema_json(&path, &parsed, true).map_err(|e| format!("保存外观配置失败：{e}"))?;
    Ok(parsed)
}

fn validate_metered_base_url(raw: &str) -> Result<(), String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    if tpm_core::hookup::matrix::is_plan_endpoint_for_proxy_blacklist(trimmed) {
        return Err("按量接口地址禁止使用套餐专属 Plan 端点，请填写按量计费官方地址".to_string());
    }
    let parsed = tpm_core::http::parse_and_validate_http_url(trimmed, false)
        .map_err(|_| "按量接口地址格式无效".to_string())?;
    if !parsed.is_https {
        return Err("按量接口地址仅支持 HTTPS".to_string());
    }
    if is_forbidden_host(&parsed.host) {
        return Err("按量接口地址禁止指向本机或内网地址".to_string());
    }
    Ok(())
}

fn handle_save_config(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let mut touched = Vec::new();
    if let Some(cfg_val) = payload.get("config") {
        let cfg = ConfigFile::from_json_tolerant(cfg_val);
        for acc in &cfg.settings.accounts {
            if let Some(url) = acc
                .extra
                .get("base_url")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                if let Err(e) =
                    tpm_core::runtime::collector_live::validate_plan_base_url(&acc.provider, url)
                {
                    return err_json(&e);
                }
            }
        }
        if let Err(e) = write_schema_json(&rt.data_dir.join("config.json"), &cfg, true) {
            return err_json(&format!("保存套餐配置失败：{e}"));
        }
        touched.push("config");
    }
    if let Some(app_obj) = payload.get("appearance").and_then(Value::as_object) {
        if let Err(e) = merge_appearance_rmw(rt, app_obj) {
            return err_json(&e);
        }
        touched.push("appearance");
    }
    if let Some(widget_val) = payload.get("widget") {
        let widget = WidgetFile::from_json_tolerant(widget_val);
        if let Err(e) = write_schema_json(&rt.data_dir.join("widget.json"), &widget, true) {
            return err_json(&format!("保存窗口配置失败：{e}"));
        }
        touched.push("widget");
    }
    if let Some(agents_obj) = payload.get("agents").and_then(Value::as_object) {
        let touches_custom = agents_obj.contains_key("custom_agents")
            || agents_obj
                .get("agents")
                .and_then(Value::as_object)
                .is_some_and(|m| m.contains_key("custom_agents"));
        let res = update_agents_file_locked(&rt.data_dir, |af| {
            let prev_custom = af.agents.custom_agents.clone();
            let mut merged = serde_json::to_value(&*af).unwrap_or_else(|_| json!({}));
            if let Some(root) = merged.as_object_mut() {
                for (k, v) in agents_obj {
                    if k == "agents" {
                        if let (Some(dst), Some(src)) = (
                            root.get_mut("agents").and_then(Value::as_object_mut),
                            v.as_object(),
                        ) {
                            for (ak, av) in src {
                                dst.insert(ak.clone(), av.clone());
                            }
                            continue;
                        }
                    }
                    root.insert(k.clone(), v.clone());
                }
            }
            *af = tpm_core::schema::agents::AgentsFile::from_json_with_migration(&merged).0;
            if touches_custom {
                af.agents.custom_agents = tpm_core::agent::reconcile_incoming_custom_agents(
                    &prev_custom,
                    std::mem::take(&mut af.agents.custom_agents),
                );
            }
        });
        if let Err(e) = res {
            return err_json(&format!("保存 Agent 配置失败：{e}"));
        }
        touched.push("agents");
    }
    if let Some(metered_val) = payload.get("metered") {
        let prefs = MeteredPreferences::from_json_tolerant(metered_val);
        for acc in &prefs.accounts {
            if let Err(e) = validate_metered_base_url(&acc.base_url) {
                return err_json(&e);
            }
        }
        if let Err(e) = write_schema_json(&rt.data_dir.join("metered.json"), &prefs, true) {
            return err_json(&format!("保存按量配置失败：{e}"));
        }
        touched.push("metered");
    }
    if touched.is_empty() {
        return err_json("save_config 未提供有效配置段");
    }
    rt.invalidate_meta_cache();
    refresh_state_after_config_change(rt);
    let rev = rt.bump_and_notify(TPM_EVENT_CONFIG_CHANGED);
    ok_json(json!({"saved": touched, "revision": rev}))
}

fn handle_delete_plan_account(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let Some(account_id) = payload
        .get("account_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
    else {
        return err_json("缺少 account_id");
    };
    let path = rt.data_dir.join("config.json");
    let mut cfg = match read_json_value(&path) {
        Ok(Some(v)) => ConfigFile::from_json_tolerant(&v),
        Ok(None) => ConfigFile::default(),
        Err(e) => {
            let warn = format!("读取 config.json 失败：{}", e.to_user_zh());
            return err_json_kind(
                "prefs_error",
                &format!("读取套餐配置失败：{}", e.to_user_zh()),
                None,
                Some(&warn),
            );
        }
    };
    let Some(target) = cfg
        .settings
        .accounts
        .iter()
        .find(|a| a.account_id == account_id)
        .cloned()
    else {
        return err_json("未找到待删除的套餐账号");
    };
    cfg.settings.accounts.retain(|a| a.account_id != account_id);
    if let Err(e) = write_schema_json(&path, &cfg, true) {
        return err_json_kind(
            "io_error",
            &format!("删除账号更新配置失败：{}", e.to_user_zh()),
            None,
            None,
        );
    }
    rt.invalidate_meta_cache();
    let cv = CredentialVault::new(rt.vault.as_ref());
    let include_legacy = default_plan_account_id(&target.provider).ok().as_deref()
        == Some(target.account_id.as_str());
    if let Err(e) = cv.delete_plan_credentials(&target.provider, &target.account_id, include_legacy)
    {
        let msg = format!("账号已移除，但清理凭据失败：{}", e.to_user_zh());
        return err_json_kind("vault_error", &msg, Some(&msg), None);
    }
    if let Err(e) = cv.delete_plan_inference_keys(&target.provider, &target.account_id) {
        let msg = format!("账号已移除，但清理推理密钥失败：{}", e.to_user_zh());
        return err_json_kind("vault_error", &msg, Some(&msg), None);
    }
    refresh_state_after_config_change(rt);
    let rev = rt.bump_and_notify(TPM_EVENT_CONFIG_CHANGED);
    ok_json(json!({"deleted_account_id": account_id, "revision": rev}))
}

fn handle_set_metered_account(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let delete = payload
        .get("delete")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let path = rt.data_dir.join("metered.json");
    let mut prefs = match read_json_value(&path) {
        Ok(Some(v)) => MeteredPreferences::from_json_tolerant(&v),
        Ok(None) => MeteredPreferences::default(),
        Err(e) => {
            let warn = format!("读取 metered.json 失败：{}", e.to_user_zh());
            return err_json_kind(
                "prefs_error",
                &format!("读取按量配置失败：{}", e.to_user_zh()),
                None,
                Some(&warn),
            );
        }
    };
    if delete {
        let Some(id) = payload
            .get("account_id")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
        else {
            return err_json("缺少 account_id");
        };
        prefs.accounts.retain(|a| a.account_id != id);
        if let Err(e) = write_schema_json(&path, &prefs, true) {
            return err_json_kind(
                "io_error",
                &format!("保存按量配置失败：{}", e.to_user_zh()),
                None,
                None,
            );
        }
        let cv = CredentialVault::new(rt.vault.as_ref());
        let vault_err = cv.delete_metered_secrets(id).err();
        rt.invalidate_meta_cache();
        refresh_state_after_config_change(rt);
        let rev = rt.bump_and_notify(TPM_EVENT_CONFIG_CHANGED);
        if let Some(err) = vault_err {
            let msg = format!("账号已移除，但清理按量凭据失败：{}", err.to_user_zh());
            return json!({
                "ok": false,
                "error_zh": msg,
                "error_kind": "vault_error",
                "vault_error_zh": msg,
                "deleted_account_id": id,
                "revision": rev,
            })
            .to_string();
        }
        return ok_json(json!({"deleted_account_id": id, "revision": rev}));
    }
    let acc_val = payload
        .get("account")
        .cloned()
        .unwrap_or_else(|| Value::Object(payload.clone()));
    let acc = match MeteredAccountConfig::from_json_tolerant(&acc_val) {
        Ok(a) => a,
        Err(e) => return err_json(&format!("按量账号参数无效：{e}")),
    };
    if let Err(e) = validate_metered_account_id(&acc.account_id) {
        return err_json(&format!("按量账号标识无效：{e}"));
    }
    if let Err(e) = validate_metered_base_url(&acc.base_url) {
        return err_json(&e);
    }
    if let Some(pos) = prefs
        .accounts
        .iter()
        .position(|a| a.account_id == acc.account_id)
    {
        prefs.accounts[pos] = acc.clone();
    } else {
        prefs.accounts.push(acc.clone());
    }
    if let Err(e) = write_schema_json(&path, &prefs, true) {
        return err_json(&format!("保存按量配置失败：{e}"));
    }
    rt.invalidate_meta_cache();
    refresh_state_after_config_change(rt);
    let rev = rt.bump_and_notify(TPM_EVENT_CONFIG_CHANGED);
    ok_json(json!({"account_id": acc.account_id, "revision": rev}))
}

fn handle_query_history(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let selected = payload
        .get("account_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let mut warnings = Vec::new();
    let cfg = read_json_or_warn(
        &rt.data_dir.join("config.json"),
        "config.json",
        &mut warnings,
        ConfigFile::from_json_tolerant,
    );
    let metered_prefs = read_json_or_warn(
        &rt.data_dir.join("metered.json"),
        "metered.json",
        &mut warnings,
        MeteredPreferences::from_json_tolerant,
    );
    let days = payload.get("days").and_then(Value::as_i64).or_else(|| {
        match payload
            .get("range")
            .and_then(Value::as_str)
            .map(|s| s.trim().to_ascii_lowercase())
            .as_deref()
        {
            Some("24h" | "1d") => Some(1),
            Some("7d") => Some(7),
            Some("30d") => Some(30),
            Some("90d") => Some(90),
            _ => None,
        }
    });
    let (plan_hist, m_points, metered_opts) =
        query_history_snapshot_with_days(&rt.data_dir, &cfg, &metered_prefs, selected, days);
    let metered_points: Vec<Value> = m_points.into_iter().map(|p| json!({
        "bucket": p.bucket, "is_official": p.is_official,
        "cost": p.cost_dec.to_string(), "tokens": p.dims.total(),
        "cache_rate_pct": p.cache_rate_pct,
        "dims": { "input": p.dims.input.saturating_add(p.dims.cache_write), "output": p.dims.total_output(), "cache_read": p.dims.cache_read },
    })).collect();
    let cycles: Vec<Value> = plan_hist
        .cycles
        .into_iter()
        .map(|c| {
            json!({
                "account_id": c.account_id,
                "samples": c.samples.into_iter().map(|s| json!({
                    "timestamp_label": s.timestamp_label, "x_norm": s.x_norm,
                    "remaining_pct": s.remaining_pct, "used_pct": s.used_pct,
                    "absolute_label": s.absolute_label,
                })).collect::<Vec<_>>(),
            })
        })
        .collect();
    let mut extra = json!({
        "currency_symbol": plan_hist.currency_symbol, "cycles": cycles,
        "metered_points": metered_points, "reset_marks_x": plan_hist.reset_marks_x,
        "threshold_pct": plan_hist.threshold_pct, "daily_budget": plan_hist.daily_budget,
        "metered_account_options": metered_opts, "days": days,
    });
    if !warnings.is_empty() {
        if let Some(obj) = extra.as_object_mut() {
            obj.insert(
                "prefs_warning_zh".to_string(),
                Value::String(warnings.join("；")),
            );
        }
    }
    ok_json(extra)
}

fn handle_export_metered_csv(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let with_bom = payload
        .get("with_bom")
        .and_then(Value::as_bool)
        .unwrap_or(true);
    let account_filter = payload
        .get("account_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let days = payload.get("days").and_then(Value::as_i64);
    match export_metered_csv_from_data_dir(&rt.data_dir, account_filter, days, with_bom) {
        Ok((row_count, csv)) => ok_json(json!({"row_count": row_count, "csv": csv})),
        Err(e) => err_json(&format!("导出按量明细失败：{e}")),
    }
}

fn handle_refresh_offline_provider(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
) -> String {
    let target_provider = payload
        .get("provider")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let mut warnings = Vec::new();
    let cfg = read_json_or_warn(
        &rt.data_dir.join("config.json"),
        "config.json",
        &mut warnings,
        ConfigFile::from_json_tolerant,
    );
    let threshold = f64::from(cfg.settings.alert.threshold_percent);
    let mut refreshed = Vec::new();
    for acc in cfg.settings.accounts.iter().filter(|a| {
        a.enabled
            && matches!(a.provider.as_str(), "codex" | "antigravity")
            && target_provider.is_none_or(|p| p == a.provider)
    }) {
        let view = refresh_local_provider_now(&rt.data_dir, acc, threshold);
        refreshed.push(json!({
            "id": view.id,
            "name": view.name,
            "is_stale": view.is_stale,
            "stale_hint": view.stale_hint,
            "updated_hint": view.updated_hint,
            "last_error": view.last_error,
        }));
    }
    let next_state = load_live_view_state_with_default_idle(&rt.data_dir, false, false);
    rt.invalidate_meta_cache();
    if let Ok(mut g) = rt.current_state.lock() {
        *g = Some(Arc::clone(&next_state));
    }
    let rev = rt.bump_and_notify(TPM_EVENT_SNAPSHOT_UPDATED);
    let mut out = json!({"refreshed": refreshed, "revision": rev});
    if !warnings.is_empty() {
        if let Some(obj) = out.as_object_mut() {
            obj.insert(
                "prefs_warning_zh".to_string(),
                Value::String(warnings.join("；")),
            );
        }
    }
    ok_json(out)
}

fn read_json_or_warn<T: Default>(
    path: &std::path::Path,
    label: &str,
    warnings: &mut Vec<String>,
    parse: impl FnOnce(&Value) -> T,
) -> T {
    match read_json_value(path) {
        Ok(Some(v)) => parse(&v),
        Ok(None) => T::default(),
        Err(e) => {
            warnings.push(format!("读取 {label} 失败：{}", e.to_user_zh()));
            T::default()
        }
    }
}

pub(crate) fn handle_dispatch_json(rt: &TpmRuntime, raw_json: &str) -> String {
    let val: Value = match serde_json::from_str(raw_json) {
        Ok(v) => v,
        Err(_) => return err_json("命令 JSON 格式无效"),
    };
    let Some(obj) = val.as_object() else {
        return err_json("命令顶层必须是 JSON 对象");
    };
    let Some(cmd) = obj.get("cmd").and_then(Value::as_str).map(str::trim) else {
        return err_json("缺少 cmd 字段");
    };
    let payload_owned = obj
        .get("payload")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_else(|| obj.clone());
    if let Some(res) = handle_hookup_cmd(rt, cmd, &payload_owned) {
        return res;
    }
    if let Some(res) = handle_agent_cmd(rt, cmd, &payload_owned) {
        return res;
    }
    match cmd {
        "save_config" => handle_save_config(rt, &payload_owned),
        "delete_plan_account" => handle_delete_plan_account(rt, &payload_owned),
        "set_metered_account" => handle_set_metered_account(rt, &payload_owned),
        "query_history" => handle_query_history(rt, &payload_owned),
        "export_metered_csv" => handle_export_metered_csv(rt, &payload_owned),
        "refresh_offline_provider" => handle_refresh_offline_provider(rt, &payload_owned),
        "acquire_instance_lock" => handle_acquire_instance_lock(rt),
        _ => err_json("未知的运行时命令"),
    }
}

fn handle_acquire_instance_lock(rt: &TpmRuntime) -> String {
    #[cfg(target_os = "macos")]
    {
        let Ok(mut guard) = rt.instance_lock.lock() else {
            return json!({"ok": false, "acquired": false, "error_zh": "实例锁状态异常"})
                .to_string();
        };
        if guard.is_some() {
            return ok_json(json!({"acquired": true}));
        }
        match tpm_core::sys_mac::instance_posix::PosixInstanceLock::try_acquire(&rt.data_dir) {
            Ok(Some(lock)) => {
                *guard = Some(lock);
                ok_json(json!({"acquired": true}))
            }
            Ok(None) => ok_json(json!({"acquired": false})),
            Err(e) => {
                json!({"ok": false, "acquired": false, "error_zh": e.to_user_zh()}).to_string()
            }
        }
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = rt;
        ok_json(json!({"acquired": true}))
    }
}
