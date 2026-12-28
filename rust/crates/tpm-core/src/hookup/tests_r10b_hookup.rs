#![forbid(unsafe_code)]

//! Wave R10B-1 unit & lifecycle tests for 9-CLI registry, `zcode_probe`,
//! `kimi_cli`, `zcode_cli`, `minimax_cli`, and `qwen_cli` (isolated temp dirs only).

use std::fs;
use std::path::{Path, PathBuf};

use crate::error::{CoreError, CoreResult};
use crate::hookup::kimi_cli::{
    apply_kimi_config, inspect_kimi_document, kimi_provider_id, resolve_kimi_config_path,
    restore_kimi_default, KimiApplyRequest, KIMI_DEFAULT_MAX_CONTEXT_SIZE,
};
use crate::hookup::matrix::{
    is_official_plan_host_for_provider, lookup_plan_cli_route, resolve_route_base_url,
    resolve_route_base_url_for_mode, PlanScopeKind, PLAN_CLI_MATRIX,
};
use crate::hookup::minimax_cli::{
    apply_minimax_config, inspect_minimax_document, minimax_provider_id,
    resolve_minimax_config_path, restore_minimax_default, MiniMaxApplyRequest,
};
use crate::hookup::presets::{derive_hookup_preset, HookupSourceOption};
use crate::hookup::qwen_cli::{
    apply_qwen_config, inspect_qwen_document, qwen_managed_env_key, qwen_provider_id,
    resolve_qwen_config_path, restore_qwen_default, QwenApplyRequest, QWEN_SETTINGS_VERSION,
};
use crate::hookup::targets::{
    get_hookup_target, CliTarget, GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGETS, HOOKUP_TARGET_ORDER,
};
use crate::hookup::url_util::split_url;
use crate::hookup::zcode_cli::{
    apply_zcode_config_with_probe, inspect_zcode_document, resolve_zcode_config_path,
    restore_zcode_default_with_probe, zcode_provider_id, ZCodeApplyRequest,
};
use crate::hookup::zcode_probe::{
    classify_zcode_processes, is_zcode_process, ZCodeProbeResult, ZCodeProcessEntry,
    ZCODE_RUNNING_BLOCK_MSG,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

const KEY: &str = "ark-R10B-SENTINEL-KEY-8842";
const VOLC_CHAT: &str = "https://ark.cn-beijing.volces.com/api/coding/v3";
const VOLC_ANTH: &str = "https://ark.cn-beijing.volces.com/api/coding";

struct TempGuard(PathBuf);
impl TempGuard {
    fn new(p: &str) -> CoreResult<Self> {
        let d = std::env::temp_dir().join(format!("{p}-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&d)?;
        Ok(Self(d))
    }
    fn path(&self) -> &Path {
        &self.0
    }
}
impl Drop for TempGuard {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn mk_probe(running: bool) -> CoreResult<ZCodeProbeResult> {
    let pids = if running { vec![4242] } else { Vec::new() };
    let labels = if running {
        vec!["ZCode.exe".into()]
    } else {
        vec![]
    };
    Ok(ZCodeProbeResult {
        running,
        matched_pids: pids,
        matched_labels: labels,
        lock_dir_present: false,
    })
}
fn idle_probe() -> CoreResult<ZCodeProbeResult> {
    mk_probe(false)
}
fn busy_probe() -> CoreResult<ZCodeProbeResult> {
    mk_probe(true)
}
fn mk_parent(p: &Path) -> CoreResult<()> {
    fs::create_dir_all(
        p.parent()
            .ok_or_else(|| CoreError::Validation("parent".into()))?,
    )?;
    Ok(())
}
fn err_raw(r: CoreResult<impl std::fmt::Debug>) -> String {
    match r {
        Err(CoreError::Validation(m)) => m,
        other => format!("{other:?}"),
    }
}
fn kimi_req(mode: &str, auth: &str, url: &str, model: &str) -> KimiApplyRequest {
    let is_env = auth == "env_key";
    KimiApplyRequest {
        provider: PROVIDER_VOLCENGINE.into(),
        provider_id: kimi_provider_id(PROVIDER_VOLCENGINE).into(),
        provider_name: "火山方舟".into(),
        base_url: url.into(),
        model: model.into(),
        api_mode: mode.into(),
        auth_style: auth.into(),
        api_key: if is_env { String::new() } else { KEY.into() },
        env_key: if is_env {
            "ARK_API_KEY".into()
        } else {
            String::new()
        },
        max_context_size: None,
        base_url_verified: true,
    }
}

#[test]
fn registry_9cli_matrix_63_urls_and_presets_parity() -> CoreResult<()> {
    assert_eq!(CliTarget::ALL.len(), 9);
    assert_eq!(HOOKUP_TARGETS.len(), 9);
    assert_eq!(GENERIC_HOOKUP_TARGET_IDS.len(), 7);
    assert_eq!(PLAN_CLI_MATRIX.len(), 63);
    assert!(HOOKUP_TARGET_ORDER.starts_with(&["claude", "codex", "hermes", "openclaw", "opencode"]));
    assert!(get_hookup_target("zcode")?.requires_process_stopped);
    assert!(!get_hookup_target("kimi_code")?.requires_process_stopped);
    assert!(get_hookup_target("kimi_code")?.is_anthropic_mode("anthropic"));
    assert!(get_hookup_target("zcode")?.is_anthropic_mode("anthropic-messages"));
    for &t in CliTarget::ALL {
        assert_eq!(CliTarget::from_id(t.as_str()), Some(t));
        assert_eq!(t.spec().target, t);
        assert!(t.spec().supports_auth_style(t.spec().default_auth_style));
        if !t.spec().default_api_mode.is_empty() {
            assert!(t.spec().supports_api_mode(t.spec().default_api_mode));
        }
        if !matches!(t, CliTarget::Claude | CliTarget::Codex) {
            assert_eq!(
                t.spec().managed_provider_id(PROVIDER_VOLCENGINE),
                "tpm-volcengine"
            );
            assert_eq!(
                t.spec().managed_provider_id(PROVIDER_BAILIAN),
                "tpm-bailian"
            );
            assert_eq!(
                t.spec().managed_provider_id(PROVIDER_XIAOMI_MIMO),
                "tpm-mimo"
            );
        }
        for &scope in PlanScopeKind::ALL {
            let route = lookup_plan_cli_route(scope, t.as_str())
                .ok_or_else(|| CoreError::Validation("missing route".into()))?;
            let url = resolve_route_base_url(route, "")?;
            let parsed = split_url(&url).map_err(CoreError::Validation)?;
            let host = parsed.hostname.as_deref().unwrap_or("");
            assert!(is_official_plan_host_for_provider(scope.provider(), host));
            if t.spec().supports_anthropic_mode() && t != CliTarget::Claude {
                let am = match t {
                    CliTarget::Hermes => "anthropic_messages",
                    CliTarget::KimiCode => "anthropic",
                    _ => "anthropic-messages",
                };
                let c_r = lookup_plan_cli_route(scope, "claude")
                    .ok_or_else(|| CoreError::Validation("claude".into()))?;
                assert_eq!(
                    resolve_route_base_url_for_mode(route, "", am)?,
                    resolve_route_base_url(c_r, "")?
                );
            }
        }
    }
    let opt = HookupSourceOption {
        source_id: "p1".into(),
        kind: "plan".into(),
        label: "火山方舟".into(),
        provider: PROVIDER_VOLCENGINE.into(),
        account_id: "a1".into(),
        account_label: "火山方舟".into(),
        region: "cn-beijing".into(),
        plan_type: "coding_plan".into(),
        icon_id: None,
        metered_info: None,
    };
    let u = |id: &str, m: &str| {
        derive_hookup_preset(id, &opt, m, false, None, "", false).map(|p| p.base_url)
    };
    assert_eq!(u("kimi_code", "anthropic")?, VOLC_ANTH);
    assert_eq!(u("zcode", "openai-chat-completions")?, VOLC_CHAT);
    assert_eq!(u("minimax_code", "anthropic-messages")?, VOLC_ANTH);
    assert_eq!(u("qwen_code", "openai-responses")?, VOLC_CHAT);
    Ok(())
}

#[test]
fn zcode_probe_classifier_and_lock_dir_behavior() -> CoreResult<()> {
    for (exe, args) in [
        ("ZCode.exe", ""),
        ("ZCode Preview.exe", ""),
        ("zcode.exe", "--headless"),
        ("node.exe", "node \"C:\\apps\\zcode\\dist\\zcode.cjs\""),
        ("bun.exe", "bun run @zcode/cli"),
        ("node", "/work/apps/zcode-cli/index.js"),
    ] {
        assert!(is_zcode_process(exe, args), "{exe} {args}");
    }
    for (exe, args) in [
        ("zcode-browser-import-helper.exe", ""),
        ("zcode-preinstalled-entry-shim.exe", ""),
        ("node.exe", "node server.js"),
        ("rg.exe", "rg zcode.cjs"),
        ("TokenPlanMonitor.exe", "zcode.cjs"),
    ] {
        assert!(!is_zcode_process(exe, args), "{exe} {args}");
    }
    let tmp = TempGuard::new("tpm-r10b-zprobe")?;
    let cfg = tmp.path().join("provider_config.json");
    let e = [ZCodeProcessEntry {
        pid: 101,
        image_name: "ZCode.exe".into(),
        args: String::new(),
    }];
    let r = classify_zcode_processes(&e, Some(&cfg));
    assert!(r.running && r.matched_pids == vec![101] && !r.lock_dir_present);
    fs::create_dir_all(tmp.path().join("provider_config.json.lock"))?;
    let l = classify_zcode_processes(&[], Some(&cfg));
    assert!(l.running && l.lock_dir_present && l.matched_pids.is_empty());
    Ok(())
}

#[test]
fn kimi_cli_lifecycle_context_size_oauth_and_restore() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-kimi")?;
    let (home, data) = (tmp.path().join("home"), tmp.path().join("data"));
    assert_eq!(
        resolve_kimi_config_path(None, &home),
        home.join(".kimi-code/config.toml")
    );
    assert_eq!(
        resolve_kimi_config_path(Some("~/ck"), &home),
        home.join("ck/config.toml")
    );
    let cfg = resolve_kimi_config_path(None, &home);
    mk_parent(&cfg)?;
    let seed = concat!(
        "# user comment\n[thinking]\nenabled = true\n\n",
        "[providers.\"managed:kimi-code\"]\ntype = \"kimi\"\n\n",
        "[providers.\"tpm-volcengine\"]\napi_key_env = \"OLD_ENV\"\n\n",
        "[providers.\"tpm-volcengine\".oauth]\ntoken = \"x\"\n\n",
        "[providers.\"tpm-volcengine\".oauth.nested]\nrefresh = \"y\"\n\n",
        "[models.\"tpm-volcengine/ark-code-latest\"]\n",
        "provider = \"tpm-volcengine\"\nmodel = \"ark-code-latest\"\nmax_context_size = 131072\n",
    );
    fs::write(&cfg, seed)?;
    let req = kimi_req("openai", "api_key", VOLC_CHAT, "ark-code-latest");
    assert!(!format!("{req:?}").contains(KEY));
    let mut bad = req.clone();
    bad.max_context_size = Some(0);
    assert!(apply_kimi_config(&data, &cfg, &bad, 1.0, None).is_err());

    let r1 = apply_kimi_config(&data, &cfg, &req, 100.0, None)?;
    let t1 = fs::read_to_string(&cfg)?;
    assert!(t1.contains("# user comment") && t1.contains("managed:kimi-code"));
    assert!(t1.contains("max_context_size = 131072") && t1.contains("api_key = "));
    assert!(!t1.contains("api_key_env") && !t1.contains("oauth"));
    assert_eq!(
        inspect_kimi_document(&t1)?,
        (Some("ark-code-latest".into()), Some(VOLC_CHAT.into()))
    );
    assert!(
        apply_kimi_config(&data, &cfg, &req, 101.0, Some(&r1.written_digest))?
            .backup_path
            .is_none()
    );
    assert!(apply_kimi_config(&data, &cfg, &req, 102.0, Some("deadbeef")).is_err());

    let env_req = kimi_req("anthropic", "env_key", VOLC_ANTH, "kimi-k2");
    let r3 = apply_kimi_config(&data, &cfg, &env_req, 103.0, Some(&r1.written_digest))?;
    let t3 = fs::read_to_string(&cfg)?;
    assert!(t3.contains("type = \"anthropic\"") && t3.contains("api_key_env = \"ARK_API_KEY\""));
    assert!(!t3.contains(KEY) && r3.backup_path.is_some());
    assert!(t3.contains(&format!(
        "max_context_size = {KIMI_DEFAULT_MAX_CONTEXT_SIZE}"
    )));
    for i in 0..6 {
        let mut ir = env_req.clone();
        ir.env_key = format!("ARK_KEY_{i}");
        let cur = sha256_hex(&fs::read(&cfg)?);
        let _ = apply_kimi_config(&data, &cfg, &ir, 200.0 + f64::from(i), Some(&cur))?;
    }
    let dir = cfg
        .parent()
        .ok_or_else(|| CoreError::Validation("p".into()))?;
    let baks = fs::read_dir(dir)?
        .filter_map(Result::ok)
        .filter(|e| {
            e.file_name()
                .to_string_lossy()
                .starts_with("config.toml.bak.")
        })
        .count();
    assert_eq!(baks, 5);
    let _ = restore_kimi_default(&data, &cfg, 300.0, Some(&sha256_hex(&fs::read(&cfg)?)))?;
    let rest = fs::read_to_string(&cfg)?;
    assert!(rest.contains("managed:kimi-code") && !rest.contains("tpm-volcengine"));
    assert!(!rest.contains("default_model"));
    Ok(())
}

#[test]
fn zcode_cli_schema_env_precedence_d49_and_restore() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-zcode")?;
    let (home, data, custom) = (
        tmp.path().join("u"),
        tmp.path().join("d"),
        tmp.path().join("c.json"),
    );
    assert_eq!(
        resolve_zcode_config_path(custom.to_str(), Some("/d"), Some("/h"), &home),
        custom
    );
    assert_eq!(
        resolve_zcode_config_path(None, Some("/d"), Some("/h"), &home),
        PathBuf::from("/d/.zcode/v2/provider_config.json")
    );
    assert_eq!(
        resolve_zcode_config_path(None, None, Some("/h"), &home),
        PathBuf::from("/h/.zcode/v2/provider_config.json")
    );
    let cfg = resolve_zcode_config_path(None, None, None, &home);
    mk_parent(&cfg)?;
    let req = ZCodeApplyRequest {
        provider: PROVIDER_VOLCENGINE.into(),
        provider_id: zcode_provider_id(PROVIDER_VOLCENGINE).into(),
        provider_name: "火山方舟".into(),
        base_url: VOLC_CHAT.into(),
        model: "ark-code-latest".into(),
        api_mode: "openai-chat-completions".into(),
        auth_style: "api_key".into(),
        api_key: KEY.into(),
        base_url_verified: true,
    };
    assert!(!format!("{req:?}").contains(KEY));
    fs::write(&cfg, r#"{"schemaVersion":2,"config":{}}"#)?;
    assert!(apply_zcode_config_with_probe(&data, &cfg, &req, 1.0, None, idle_probe).is_err());
    fs::write(&cfg, "// comment\n{\"schemaVersion\":1,\"config\":{}}\n")?;
    assert!(apply_zcode_config_with_probe(&data, &cfg, &req, 1.0, None, idle_probe).is_err());
    let mut bad_a = req.clone();
    bad_a.auth_style = "env_key".into();
    assert!(apply_zcode_config_with_probe(&data, &cfg, &bad_a, 1.0, None, idle_probe).is_err());
    let mut bad_p = req.clone();
    bad_p.provider_id = "account:123".into();
    assert!(apply_zcode_config_with_probe(&data, &cfg, &bad_p, 1.0, None, idle_probe).is_err());

    let seed = r#"{"schemaVersion":1,"config":{"providerConfigRules":{"providerRules":[{"providerId":"user-p","providerName":"User","enabled":true,"config":{"group":"standard-personal"}}]},"modelConfigRules":{"providerModelRules":[{"providerId":"user-p","modelId":"u1"},{"providerId":"tpm-old","modelId":"o1"}],"manualProviderModelRules":[]}}}"#;
    fs::write(&cfg, seed)?;
    assert_eq!(
        err_raw(apply_zcode_config_with_probe(
            &data, &cfg, &req, 10.0, None, busy_probe
        )),
        ZCODE_RUNNING_BLOCK_MSG
    );
    assert_eq!(fs::read_to_string(&cfg)?, seed);
    let r1 = apply_zcode_config_with_probe(&data, &cfg, &req, 20.0, None, idle_probe)?;
    let txt = fs::read_to_string(&cfg)?;
    let doc: serde_json::Value = serde_json::from_str(&txt)?;
    assert!(doc["schemaVersion"] == 1 && doc["config"].get("providerOrder").is_none());
    assert_eq!(
        inspect_zcode_document(&txt)?,
        (Some("ark-code-latest".into()), Some(VOLC_CHAT.into()))
    );
    assert!(apply_zcode_config_with_probe(
        &data,
        &cfg,
        &req,
        21.0,
        Some(&r1.written_digest),
        idle_probe
    )?
    .backup_path
    .is_none());
    let _ =
        restore_zcode_default_with_probe(&data, &cfg, 30.0, Some(&r1.written_digest), idle_probe)?;
    let rest: serde_json::Value = serde_json::from_str(&fs::read_to_string(&cfg)?)?;
    assert_eq!(
        rest["config"]["providerConfigRules"]["providerRules"]
            .as_array()
            .map(Vec::len),
        Some(1)
    );
    assert_eq!(
        rest["config"]["modelConfigRules"]["providerModelRules"]
            .as_array()
            .map(Vec::len),
        Some(1)
    );
    assert!(rest["config"].get("defaultModelSelection").is_none());
    Ok(())
}

#[test]
fn minimax_cli_custom_provider_isolation_and_restore() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-minimax")?;
    let (home, data) = (tmp.path().join("home"), tmp.path().join("data"));
    assert_eq!(
        resolve_minimax_config_path(Some("/m"), Some("/v"), Some("p"), &home),
        PathBuf::from("/m/config.yaml")
    );
    assert_eq!(
        resolve_minimax_config_path(None, Some("/v"), Some("p"), &home),
        PathBuf::from("/v/config.yaml")
    );
    assert_eq!(
        resolve_minimax_config_path(None, None, Some("work"), &home),
        home.join(".minimax-work/config.yaml")
    );
    let cfg = resolve_minimax_config_path(None, None, None, &home);
    mk_parent(&cfg)?;
    let seed = concat!(
        "# keep comment\nprovider:\n  minimax:\n    apiKey: \"managed-keep\"\n",
        "defaultModel: \"provider:minimax/m1\"\ndefaultModelVariant: \"fast\"\n",
        "defaultModelThinking: \"high\"\ndefaultModelContextWindow: 65536\n",
    );
    fs::write(&cfg, seed)?;
    let req = MiniMaxApplyRequest {
        provider: PROVIDER_VOLCENGINE.into(),
        provider_id: minimax_provider_id(PROVIDER_VOLCENGINE).into(),
        provider_name: "火山方舟".into(),
        base_url: VOLC_CHAT.into(),
        model: "ark-code-latest".into(),
        api_mode: "openai-completions".into(),
        auth_style: "api_key".into(),
        api_key: KEY.into(),
        base_url_verified: true,
    };
    assert!(!format!("{req:?}").contains(KEY));
    let mut bad = req.clone();
    bad.auth_style = "env_key".into();
    assert!(apply_minimax_config(&data, &cfg, &bad, 1.0, None).is_err());
    let r1 = apply_minimax_config(&data, &cfg, &req, 10.0, None)?;
    let txt = fs::read_to_string(&cfg)?;
    assert!(
        txt.contains("# keep comment")
            && txt.contains("managed-keep")
            && txt.contains("custom_provider:")
    );
    assert!(txt.contains("defaultModel: \"custom_provider:tpm-volcengine/ark-code-latest\""));
    assert!(!txt.contains("defaultModelVariant") && !txt.contains("defaultModelThinking"));
    assert!(!txt.contains("defaultModelContextWindow") && txt.contains("authMode: \"api-key\""));
    assert_eq!(
        inspect_minimax_document(&txt)?,
        (Some("ark-code-latest".into()), Some(VOLC_CHAT.into()))
    );
    assert!(
        apply_minimax_config(&data, &cfg, &req, 11.0, Some(&r1.written_digest))?
            .backup_path
            .is_none()
    );
    let _ = restore_minimax_default(&data, &cfg, 20.0, Some(&r1.written_digest))?;
    let rest = fs::read_to_string(&cfg)?;
    assert!(
        rest.contains("managed-keep")
            && !rest.contains("custom_provider:")
            && !rest.contains("defaultModel:")
    );
    Ok(())
}

#[test]
fn qwen_cli_jsonc_version4_anthropic_wireapi_omission_and_restore() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-qwen")?;
    let (home, data) = (tmp.path().join("home"), tmp.path().join("data"));
    assert_eq!(
        resolve_qwen_config_path(Some("~/qw"), &home),
        home.join("qw/settings.json")
    );
    assert_eq!(
        qwen_managed_env_key("tpm-volcengine"),
        "TPM_VOLCENGINE_API_KEY"
    );
    let cfg = resolve_qwen_config_path(None, &home);
    mk_parent(&cfg)?;
    fs::write(&cfg, "// jsonc\n{\"env\":{\"OPENAI_API_KEY\":\"keep\"},\"modelProviders\":{\"openai\":[{\"id\":\"u\",\"baseUrl\":\"https://example.com/v1\",\"envKey\":\"OPENAI_API_KEY\"}]}}\n")?;
    let req = QwenApplyRequest {
        provider: PROVIDER_VOLCENGINE.into(),
        provider_id: qwen_provider_id(PROVIDER_VOLCENGINE).into(),
        provider_name: "火山方舟".into(),
        base_url: VOLC_CHAT.into(),
        model: "ark-code-latest".into(),
        api_mode: "openai-completions".into(),
        auth_style: "api_key".into(),
        api_key: KEY.into(),
        env_key: String::new(),
        base_url_verified: true,
    };
    assert!(!format!("{req:?}").contains(KEY));
    let r1 = apply_qwen_config(&data, &cfg, &req, 10.0, None)?;
    let s1 = fs::read_to_string(&cfg)?;
    let d1: serde_json::Value = serde_json::from_str(&s1)?;
    assert_eq!(d1["$version"].as_u64(), Some(QWEN_SETTINGS_VERSION));
    assert_eq!(
        (
            d1["env"]["OPENAI_API_KEY"].as_str(),
            d1["env"]["TPM_VOLCENGINE_API_KEY"].as_str()
        ),
        (Some("keep"), Some(KEY))
    );
    assert_eq!(
        d1["modelProviders"]["openai"][1]["wireApi"],
        "chat-completions"
    );
    assert_eq!(
        inspect_qwen_document(&s1)?,
        (Some("ark-code-latest".into()), Some(VOLC_CHAT.into()))
    );
    let _ = apply_qwen_config(&data, &cfg, &req, 11.0, Some(&r1.written_digest))?;
    let dd: serde_json::Value = serde_json::from_str(&fs::read_to_string(&cfg)?)?;
    assert_eq!(
        dd["modelProviders"]["openai"].as_array().map(Vec::len),
        Some(2)
    );
    let anth = QwenApplyRequest {
        api_mode: "anthropic-messages".into(),
        auth_style: "env_key".into(),
        env_key: "MY_ANTH".into(),
        api_key: String::new(),
        base_url: VOLC_ANTH.into(),
        model: "qwen-anth".into(),
        ..req.clone()
    };
    let r2 = apply_qwen_config(&data, &cfg, &anth, 12.0, Some(&r1.written_digest))?;
    let d2: serde_json::Value = serde_json::from_str(&fs::read_to_string(&cfg)?)?;
    assert!(d2["modelProviders"]["anthropic"][0]
        .get("wireApi")
        .is_none());
    assert!(d2["env"].get("MY_ANTH").is_none());
    let _ = restore_qwen_default(&data, &cfg, 20.0, Some(&r2.written_digest))?;
    let rest: serde_json::Value = serde_json::from_str(&fs::read_to_string(&cfg)?)?;
    assert!(
        rest["env"]["OPENAI_API_KEY"] == "keep"
            && rest["env"].get("TPM_VOLCENGINE_API_KEY").is_none()
    );
    assert!(rest["modelProviders"]["openai"].as_array().map(Vec::len) == Some(1));
    assert!(rest["security"]["auth"].get("selectedType").is_none());
    Ok(())
}

#[cfg(windows)]
#[test]
fn writers_reject_empty_and_dir_paths() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-paths")?;
    let (data, dir) = (tmp.path().join("data"), tmp.path().join("adir"));
    fs::create_dir_all(&dir)?;
    let k = kimi_req("openai", "api_key", VOLC_CHAT, "ark-code-latest");
    assert!(apply_kimi_config(&data, Path::new(""), &k, 1.0, None).is_err());
    assert!(apply_kimi_config(&data, &dir, &k, 1.0, None).is_err());
    assert!(restore_zcode_default_with_probe(&data, &dir, 1.0, None, idle_probe).is_err());
    assert!(restore_minimax_default(&data, &dir, 1.0, None).is_err());
    assert!(restore_qwen_default(&data, &dir, 1.0, None).is_err());
    Ok(())
}
