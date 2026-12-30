#![forbid(unsafe_code)]

//! Sole write-only credential vault implementation behind `tpm_runtime_vault_write_json`.
//!
//! Security invariants:
//! - Input plaintext bytes and parsed secret strings are wiped immediately after use.
//! - Response JSON strictly contains `{ ok, saved, masked_suffix, ak_masked_suffix, error_zh }`
//!   and NEVER returns plaintext credentials or unredacted errors.

use std::sync::atomic::{fence, Ordering};

use serde_json::{json, Value};
use tpm_core::hookup::diff_preview::{mask_secret_for_display, redact_secret_in_text};
use tpm_core::vault::slots::Credentials as VaultCredentials;
use tpm_core::vault::{default_plan_account_id, CredentialVault, SecretBackend};

/// Overwrite owned buffer with zeros and prevent dead-store elimination.
pub(crate) fn zeroize_bytes(buf: &mut Vec<u8>) {
    buf.fill(0);
    std::hint::black_box(buf.as_slice());
    fence(Ordering::SeqCst);
}

/// Move a `String`'s backing bytes out and wipe them with zeros.
pub(crate) fn zeroize_string(s: &mut String) {
    let mut bytes = std::mem::take(s).into_bytes();
    zeroize_bytes(&mut bytes);
}

fn take_secret_string(obj: &mut serde_json::Map<String, Value>, key: &str) -> String {
    match obj.remove(key) {
        Some(Value::String(s)) => s,
        _ => String::new(),
    }
}

fn ok_response(
    saved: bool,
    masked_suffix: Option<String>,
    ak_masked_suffix: Option<String>,
) -> String {
    json!({
        "ok": true,
        "saved": saved,
        "masked_suffix": masked_suffix,
        "ak_masked_suffix": ak_masked_suffix,
        "error_zh": Value::Null,
    })
    .to_string()
}

fn err_response(msg: &str, secrets: &[&str]) -> String {
    let safe = redact_secret_in_text(msg, secrets);
    json!({
        "ok": false,
        "saved": false,
        "masked_suffix": Value::Null,
        "ak_masked_suffix": Value::Null,
        "error_zh": safe,
    })
    .to_string()
}

fn req_str<'a>(
    obj: &'a serde_json::Map<String, Value>,
    key: &str,
) -> Result<&'a str, &'static str> {
    obj.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or("缺少必要字段")
}

fn opt_str<'a>(obj: &'a serde_json::Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
}

fn wipe_value_strings(v: &mut Value) {
    match v {
        Value::String(s) => zeroize_string(s),
        Value::Array(items) => {
            for item in items {
                wipe_value_strings(item);
            }
        }
        Value::Object(map) => {
            for (_, val) in map.iter_mut() {
                wipe_value_strings(val);
            }
        }
        _ => {}
    }
}

/// Execute a write-only vault operation from owned UTF-8 JSON bytes and wipe all input bytes.
pub(crate) fn handle_vault_write(
    vault_backend: &dyn SecretBackend,
    raw_bytes: &mut Vec<u8>,
) -> String {
    let parsed: Result<Value, _> = serde_json::from_slice(raw_bytes);
    // Wipe raw caller payload immediately after deserialization.
    zeroize_bytes(raw_bytes);
    let mut val = match parsed {
        Ok(v) => v,
        Err(_) => return err_response("凭据请求 JSON 格式无效", &[]),
    };
    let result = {
        let Some(obj) = val.as_object_mut() else {
            wipe_value_strings(&mut val);
            return err_response("凭据请求顶层必须是 JSON 对象", &[]);
        };
        let op = match obj.get("op").and_then(Value::as_str).map(str::trim) {
            Some(s) if !s.is_empty() => s.to_string(),
            _ => {
                wipe_value_strings(&mut val);
                return err_response("缺少凭据操作类型", &[]);
            }
        };
        let cv = CredentialVault::new(vault_backend);
        match op.as_str() {
            "save_plan_credentials" => {
                let mut ak = take_secret_string(obj, "access_key_id");
                let mut sk = take_secret_string(obj, "secret_access_key");
                let provider = req_str(obj, "provider").map(str::to_string);
                let account_id = opt_str(obj, "account_id").map(str::to_string);
                let res = match provider {
                    Err(m) => err_response(m, &[&ak, &sk]),
                    Ok(prov) => {
                        let effective_ak =
                            if ak.trim().is_empty() && prov != "volcengine" && prov != "bailian" {
                                "token_plan".to_string()
                            } else {
                                ak.trim().to_string()
                            };
                        let mut eff_ak_wipe = effective_ak;
                        let out = match VaultCredentials::new(&eff_ak_wipe, sk.trim()) {
                            Err(e) => err_response(
                                &format!("凭据格式无效：{e}"),
                                &[&ak, &sk, &eff_ak_wipe],
                            ),
                            Ok(creds) => {
                                match cv.save_plan_credentials(&prov, &creds, account_id.as_deref())
                                {
                                    Ok(()) => {
                                        let sk_mask = mask_secret_for_display(sk.trim());
                                        let ak_mask = if prov == "xiaomi_mimo" {
                                            None
                                        } else {
                                            let m = mask_secret_for_display(ak.trim());
                                            (!m.is_empty()).then_some(m)
                                        };
                                        ok_response(
                                            true,
                                            (!sk_mask.is_empty()).then_some(sk_mask),
                                            ak_mask,
                                        )
                                    }
                                    Err(e) => err_response(
                                        &format!("保存凭据失败：{e}"),
                                        &[&ak, &sk, &eff_ak_wipe],
                                    ),
                                }
                            }
                        };
                        zeroize_string(&mut eff_ak_wipe);
                        out
                    }
                };
                zeroize_string(&mut ak);
                zeroize_string(&mut sk);
                res
            }
            "delete_plan_credentials" => {
                let provider = req_str(obj, "provider").map(str::to_string);
                let account_id = req_str(obj, "account_id").map(str::to_string);
                let include_legacy = obj
                    .get("include_legacy")
                    .and_then(Value::as_bool)
                    .unwrap_or_else(|| match (&provider, &account_id) {
                        (Ok(p), Ok(id)) => {
                            default_plan_account_id(p).ok().as_deref() == Some(id.as_str())
                        }
                        _ => false,
                    });
                let cascade_inference = obj
                    .get("cascade_inference")
                    .and_then(Value::as_bool)
                    .unwrap_or(true);
                match (provider, account_id) {
                    (Ok(prov), Ok(id)) => {
                        match cv.delete_plan_credentials(&prov, &id, include_legacy) {
                            Ok(()) => {
                                if cascade_inference {
                                    if let Err(e) = cv.delete_plan_inference_keys(&prov, &id) {
                                        return err_response(
                                            &format!("清理推理密钥失败：{e}"),
                                            &[],
                                        );
                                    }
                                }
                                ok_response(false, None, None)
                            }
                            Err(e) => err_response(&format!("删除凭据失败：{e}"), &[]),
                        }
                    }
                    _ => err_response("缺少服务商或账号标识", &[]),
                }
            }
            "save_inference_key_scoped" => {
                let mut key = take_secret_string(obj, "api_key");
                let provider = req_str(obj, "provider").map(str::to_string);
                let scope_slug = req_str(obj, "scope_slug").map(str::to_string);
                let account_id = opt_str(obj, "account_id").map(str::to_string);
                let res = match (provider, scope_slug) {
                    (Ok(prov), Ok(slug)) => match cv.save_inference_key_scoped(
                        &prov,
                        key.trim(),
                        account_id.as_deref(),
                        &slug,
                    ) {
                        Ok(()) => {
                            let mask = mask_secret_for_display(key.trim());
                            ok_response(true, (!mask.is_empty()).then_some(mask), None)
                        }
                        Err(e) => err_response(&format!("保存推理密钥失败：{e}"), &[&key]),
                    },
                    _ => err_response("缺少服务商或套餐作用域", &[&key]),
                };
                zeroize_string(&mut key);
                res
            }
            "delete_inference_key" => {
                let provider = req_str(obj, "provider").map(str::to_string);
                let scope_slug = req_str(obj, "scope_slug").map(str::to_string);
                let account_id = opt_str(obj, "account_id").map(str::to_string);
                let account_plan_scope = obj
                    .get("account_plan_scope")
                    .and_then(Value::as_str)
                    .unwrap_or("all")
                    .to_string();
                match (provider, scope_slug) {
                    (Ok(prov), Ok(slug)) => match cv.delete_inference_key(
                        &prov,
                        account_id.as_deref(),
                        &slug,
                        &account_plan_scope,
                    ) {
                        Ok(()) => ok_response(false, None, None),
                        Err(e) => err_response(&format!("删除推理密钥失败：{e}"), &[]),
                    },
                    _ => err_response("缺少服务商或套餐作用域", &[]),
                }
            }
            "save_manual_hookup_key" => {
                let mut key = take_secret_string(obj, "api_key");
                let provider = req_str(obj, "provider").map(str::to_string);
                let custom_url = opt_str(obj, "custom_url").map(str::to_string);
                let res = match provider {
                    Ok(prov) => {
                        match cv.save_manual_hookup_key(&prov, custom_url.as_deref(), key.trim()) {
                            Ok(()) => {
                                let mask = mask_secret_for_display(key.trim());
                                ok_response(true, (!mask.is_empty()).then_some(mask), None)
                            }
                            Err(e) => err_response(&format!("保存接入密钥失败：{e}"), &[&key]),
                        }
                    }
                    Err(m) => err_response(m, &[&key]),
                };
                zeroize_string(&mut key);
                res
            }
            "delete_manual_hookup_key" => {
                let provider = req_str(obj, "provider").map(str::to_string);
                let custom_url = opt_str(obj, "custom_url").map(str::to_string);
                match provider {
                    Ok(prov) => match cv.delete_manual_hookup_key(&prov, custom_url.as_deref()) {
                        Ok(()) => ok_response(false, None, None),
                        Err(e) => err_response(&format!("删除接入密钥失败：{e}"), &[]),
                    },
                    Err(m) => err_response(m, &[]),
                }
            }
            "save_metered_secret" => {
                let mut secret = take_secret_string(obj, "secret");
                let account_id = req_str(obj, "account_id").map(str::to_string);
                let provider = opt_str(obj, "provider").map(str::to_string);
                let kind = obj
                    .get("kind")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .unwrap_or("api_key")
                    .to_string();
                let res = match account_id {
                    Ok(id) => {
                        match cv.save_metered_secret(&id, &kind, secret.trim(), provider.as_deref())
                        {
                            Ok(()) => {
                                let mask = mask_secret_for_display(secret.trim());
                                ok_response(true, (!mask.is_empty()).then_some(mask), None)
                            }
                            Err(e) => err_response(&format!("保存按量密钥失败：{e}"), &[&secret]),
                        }
                    }
                    Err(m) => err_response(m, &[&secret]),
                };
                zeroize_string(&mut secret);
                res
            }
            "delete_metered_secrets" => match req_str(obj, "account_id").map(str::to_string) {
                Ok(id) => match cv.delete_metered_secrets(&id) {
                    Ok(()) => ok_response(false, None, None),
                    Err(e) => err_response(&format!("删除按量密钥失败：{e}"), &[]),
                },
                Err(m) => err_response(m, &[]),
            },
            "save_metered_proxy_token" => {
                let mut token = take_secret_string(obj, "token");
                let res = match cv.save_metered_proxy_token(token.trim()) {
                    Ok(()) => {
                        let mask = mask_secret_for_display(token.trim());
                        ok_response(true, (!mask.is_empty()).then_some(mask), None)
                    }
                    Err(e) => err_response(&format!("保存代理令牌失败：{e}"), &[&token]),
                };
                zeroize_string(&mut token);
                res
            }
            "delete_metered_proxy_token" => {
                match vault_backend.delete_password("metered_proxy_token") {
                    Ok(_) => ok_response(false, None, None),
                    Err(e) => err_response(&format!("删除代理令牌失败：{e}"), &[]),
                }
            }
            _ => err_response("不支持的凭据操作", &[]),
        }
    };
    wipe_value_strings(&mut val);
    result
}
