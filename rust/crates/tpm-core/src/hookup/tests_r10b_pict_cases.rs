#![forbid(unsafe_code)]

//! Frozen QA `hookup_subset.pict` (§4.3) 48-row Order-2 pairwise model,
//! constraint checker, fixture seeders, and snapshot assertions for R10B-1.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{MultiCliTargetInput, BATCH_CLI_ORDER};
use crate::hookup::matrix::PlanScopeKind;
use crate::hookup::openclaw_cli::{resolve_openclaw_paths, OpenClawPaths};
use crate::providers::signing::sha256_hex;

pub(crate) const ENV_KEY_CLIS: &[&str] = &[
    "codex",
    "hermes",
    "openclaw",
    "opencode",
    "kimi_code",
    "qwen_code",
];

// Frozen QA §4.3 `hookup_subset.pict` output (pict.exe /r:42, 6 factors, 48 rows).
// Format: PlanProvider|AgentSubset|ExistingConfigState|ModelValidation|CredentialSource|RollbackPath
pub(crate) const QA_PICT_48: &[&str] = &[
    "AP|CustomPartialSubset|ConcurrentExternalEdit|CustomUnconfirmed|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "MT|AllVerifiedInstalled|ConcurrentExternalEdit|LiveCatalogAllowlist|EnvKeyRef|MidBatchFailureAutoRollback",
    "VC|SingleInstalled|MalformedSyntax|CustomConfirmed|ManualInputKey|NoOpBlockedBeforeWrite",
    "AT|MixedInstalledAndUninstalled|NativeDefault|CustomConfirmed|VaultEphemeralKey|UndoBlockedByExternalEdit",
    "VC|CustomPartialSubset|TpmManaged|LiveCatalogAllowlist|EnvKeyRef|HappyPathCommit",
    "BC|MixedInstalledAndUninstalled|CustomUserBaseUrl|LiveCatalogAllowlist|ManualInputKey|PostApplyUserUndo",
    "MT|CustomPartialSubset|TpmManaged|CustomConfirmed|ManualInputKey|UndoBlockedByExternalEdit",
    "AT|SingleInstalled|TpmManaged|CustomConfirmed|EnvKeyRef|PostApplyUserUndo",
    "AP|MixedInstalledAndUninstalled|FreshPreCreate|CustomConfirmed|ManualInputKey|HappyPathCommit",
    "BC|ZeroSelected|NativeDefault|PaygEndpointOrKeyBlocked|EnvKeyRef|NoOpBlockedBeforeWrite",
    "AP|AllVerifiedInstalled|MalformedSyntax|LiveCatalogAllowlist|VaultEphemeralKey|MidBatchFailureAutoRollback",
    "BC|AllVerifiedInstalled|MalformedSyntax|CustomConfirmed|ManualInputKey|MidBatchFailureAutoRollback",
    "BT|CustomPartialSubset|FreshPreCreate|LiveCatalogAllowlist|EnvKeyRef|UndoBlockedByExternalEdit",
    "VC|CustomPartialSubset|FreshPreCreate|LiveCatalogAllowlist|VaultEphemeralKey|PostApplyUserUndo",
    "BT|SingleInstalled|CustomUserBaseUrl|CustomConfirmed|VaultEphemeralKey|HappyPathCommit",
    "MT|SingleInstalled|NativeDefault|LiveCatalogAllowlist|ManualInputKey|PostApplyUserUndo",
    "AP|SingleInstalled|CustomUserBaseUrl|LiveCatalogAllowlist|EnvKeyRef|UndoBlockedByExternalEdit",
    "MT|MixedInstalledAndUninstalled|MalformedSyntax|CustomUnconfirmed|EnvKeyRef|NoOpBlockedBeforeWrite",
    "MT|ZeroSelected|CustomUserBaseUrl|PaygEndpointOrKeyBlocked|ManualInputKey|NoOpBlockedBeforeWrite",
    "AP|MixedInstalledAndUninstalled|TpmManaged|LiveCatalogAllowlist|VaultEphemeralKey|MidBatchFailureAutoRollback",
    "AT|CustomPartialSubset|CustomUserBaseUrl|LiveCatalogAllowlist|ManualInputKey|MidBatchFailureAutoRollback",
    "BT|AllVerifiedInstalled|TpmManaged|CustomUnconfirmed|ManualInputKey|NoOpBlockedBeforeWrite",
    "MT|CustomPartialSubset|FreshPreCreate|LiveCatalogAllowlist|ManualInputKey|HappyPathCommit",
    "AP|AllVerifiedInstalled|NativeDefault|LiveCatalogAllowlist|VaultEphemeralKey|PostApplyUserUndo",
    "BC|SingleInstalled|TpmManaged|CustomConfirmed|VaultEphemeralKey|UndoBlockedByExternalEdit",
    "VC|AllVerifiedInstalled|CustomUserBaseUrl|CustomConfirmed|VaultEphemeralKey|UndoBlockedByExternalEdit",
    "BC|CustomPartialSubset|ConcurrentExternalEdit|PaygEndpointOrKeyBlocked|ManualInputKey|NoOpBlockedBeforeWrite",
    "BT|MixedInstalledAndUninstalled|NativeDefault|LiveCatalogAllowlist|VaultEphemeralKey|MidBatchFailureAutoRollback",
    "BC|CustomPartialSubset|FreshPreCreate|LiveCatalogAllowlist|VaultEphemeralKey|HappyPathCommit",
    "AP|MixedInstalledAndUninstalled|FreshPreCreate|PaygEndpointOrKeyBlocked|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "AT|MixedInstalledAndUninstalled|ConcurrentExternalEdit|LiveCatalogAllowlist|ManualInputKey|NoOpBlockedBeforeWrite",
    "AT|ZeroSelected|MalformedSyntax|LiveCatalogAllowlist|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "AT|AllVerifiedInstalled|MalformedSyntax|PaygEndpointOrKeyBlocked|ManualInputKey|NoOpBlockedBeforeWrite",
    "VC|MixedInstalledAndUninstalled|ConcurrentExternalEdit|CustomConfirmed|ManualInputKey|MidBatchFailureAutoRollback",
    "VC|ZeroSelected|NativeDefault|CustomUnconfirmed|ManualInputKey|NoOpBlockedBeforeWrite",
    "BT|ZeroSelected|TpmManaged|PaygEndpointOrKeyBlocked|EnvKeyRef|NoOpBlockedBeforeWrite",
    "BC|SingleInstalled|ConcurrentExternalEdit|CustomUnconfirmed|ManualInputKey|NoOpBlockedBeforeWrite",
    "BT|MixedInstalledAndUninstalled|ConcurrentExternalEdit|CustomConfirmed|EnvKeyRef|MidBatchFailureAutoRollback",
    "BT|CustomPartialSubset|MalformedSyntax|CustomUnconfirmed|EnvKeyRef|NoOpBlockedBeforeWrite",
    "AT|CustomPartialSubset|NativeDefault|CustomConfirmed|EnvKeyRef|HappyPathCommit",
    "VC|ZeroSelected|ConcurrentExternalEdit|PaygEndpointOrKeyBlocked|EnvKeyRef|NoOpBlockedBeforeWrite",
    "VC|SingleInstalled|CustomUserBaseUrl|PaygEndpointOrKeyBlocked|EnvKeyRef|NoOpBlockedBeforeWrite",
    "AT|ZeroSelected|CustomUserBaseUrl|CustomUnconfirmed|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "AT|MixedInstalledAndUninstalled|FreshPreCreate|CustomConfirmed|ManualInputKey|MidBatchFailureAutoRollback",
    "BC|CustomPartialSubset|FreshPreCreate|CustomUnconfirmed|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "MT|AllVerifiedInstalled|TpmManaged|CustomConfirmed|EnvKeyRef|HappyPathCommit",
    "AP|ZeroSelected|CustomUserBaseUrl|CustomConfirmed|VaultEphemeralKey|NoOpBlockedBeforeWrite",
    "BT|SingleInstalled|NativeDefault|LiveCatalogAllowlist|EnvKeyRef|PostApplyUserUndo",
];

#[derive(Clone, Copy)]
pub(crate) struct PictRow<'a> {
    pub plan: &'a str,
    pub subset: &'a str,
    pub state: &'a str,
    pub model_val: &'a str,
    pub cred: &'a str,
    pub rollback: &'a str,
}

pub(crate) fn parse_row(line: &str) -> CoreResult<PictRow<'_>> {
    let p: Vec<&str> = line.split('|').collect();
    if p.len() != 6 {
        return Err(CoreError::Validation(format!("bad pict row: {line}")));
    }
    Ok(PictRow {
        plan: p[0],
        subset: p[1],
        state: p[2],
        model_val: p[3],
        cred: p[4],
        rollback: p[5],
    })
}

fn satisfies_constraints(r: &[&str; 6]) -> bool {
    let [plan, subset, state, mv, cred, rb] = *r;
    if plan == "MT" && cred == "VaultEphemeralKey" {
        return false;
    }
    if subset == "ZeroSelected" && rb != "NoOpBlockedBeforeWrite" {
        return false;
    }
    if matches!(mv, "CustomUnconfirmed" | "PaygEndpointOrKeyBlocked")
        && rb != "NoOpBlockedBeforeWrite"
    {
        return false;
    }
    if state == "FreshPreCreate"
        && !matches!(
            subset,
            "CustomPartialSubset" | "MixedInstalledAndUninstalled"
        )
    {
        return false;
    }
    if matches!(state, "MalformedSyntax" | "ConcurrentExternalEdit")
        && !matches!(rb, "NoOpBlockedBeforeWrite" | "MidBatchFailureAutoRollback")
    {
        return false;
    }
    if rb == "MidBatchFailureAutoRollback"
        && !matches!(
            subset,
            "CustomPartialSubset" | "AllVerifiedInstalled" | "MixedInstalledAndUninstalled"
        )
    {
        return false;
    }
    if rb == "NoOpBlockedBeforeWrite"
        && !(subset == "ZeroSelected"
            || matches!(mv, "CustomUnconfirmed" | "PaygEndpointOrKeyBlocked")
            || matches!(state, "MalformedSyntax" | "ConcurrentExternalEdit"))
    {
        return false;
    }
    true
}

pub(crate) fn assert_order2_pairwise_coverage() -> CoreResult<()> {
    let domains: [&[&str]; 6] = [
        &["VC", "AP", "AT", "BC", "BT", "MT"],
        &[
            "ZeroSelected",
            "SingleInstalled",
            "CustomPartialSubset",
            "AllVerifiedInstalled",
            "MixedInstalledAndUninstalled",
        ],
        &[
            "FreshPreCreate",
            "NativeDefault",
            "TpmManaged",
            "CustomUserBaseUrl",
            "MalformedSyntax",
            "ConcurrentExternalEdit",
        ],
        &[
            "LiveCatalogAllowlist",
            "CustomConfirmed",
            "CustomUnconfirmed",
            "PaygEndpointOrKeyBlocked",
        ],
        &["ManualInputKey", "VaultEphemeralKey", "EnvKeyRef"],
        &[
            "HappyPathCommit",
            "MidBatchFailureAutoRollback",
            "PostApplyUserUndo",
            "UndoBlockedByExternalEdit",
            "NoOpBlockedBeforeWrite",
        ],
    ];
    let mut rows = Vec::with_capacity(QA_PICT_48.len());
    for (i, line) in QA_PICT_48.iter().enumerate() {
        let p: Vec<&str> = line.split('|').collect();
        let arr = [p[0], p[1], p[2], p[3], p[4], p[5]];
        assert!(satisfies_constraints(&arr), "row {i} violates constraint");
        rows.push(arr);
    }
    let mut seen: HashSet<(usize, usize, &str, &str)> = HashSet::new();
    for arr in &rows {
        for f1 in 0..6 {
            for f2 in (f1 + 1)..6 {
                seen.insert((f1, f2, arr[f1], arr[f2]));
            }
        }
    }
    let mut total_feasible = 0usize;
    let mut buf = [""; 6];
    fn exists_valid<'a>(
        depth: usize,
        f1: usize,
        v1: &'a str,
        f2: usize,
        v2: &'a str,
        domains: &[&[&'a str]; 6],
        buf: &mut [&'a str; 6],
    ) -> bool {
        if depth == 6 {
            return satisfies_constraints(buf);
        }
        if depth == f1 {
            buf[depth] = v1;
            return exists_valid(depth + 1, f1, v1, f2, v2, domains, buf);
        }
        if depth == f2 {
            buf[depth] = v2;
            return exists_valid(depth + 1, f1, v1, f2, v2, domains, buf);
        }
        for &val in domains[depth] {
            buf[depth] = val;
            if exists_valid(depth + 1, f1, v1, f2, v2, domains, buf) {
                return true;
            }
        }
        false
    }
    for f1 in 0..6 {
        for f2 in (f1 + 1)..6 {
            for &v1 in domains[f1] {
                for &v2 in domains[f2] {
                    if exists_valid(0, f1, v1, f2, v2, &domains, &mut buf) {
                        total_feasible += 1;
                        assert!(
                            seen.contains(&(f1, f2, v1, v2)),
                            "missing pair ({f1}:{v1}, {f2}:{v2})"
                        );
                    }
                }
            }
        }
    }
    assert_eq!(rows.len(), 48);
    assert!(total_feasible > 150, "unexpected feasible pair count");
    Ok(())
}

pub(crate) fn plan_defaults<'a>(
    tag: &str,
    sentinel: &'a str,
) -> CoreResult<(PlanScopeKind, &'static str, &'a str, &'static str)> {
    match tag {
        "VC" => Ok((
            PlanScopeKind::VolcCodingPersonal,
            "ark-code-latest",
            sentinel,
            "https://ark.cn-beijing.volces.com/api/v3",
        )),
        "AP" => Ok((
            PlanScopeKind::VolcAgentPersonal,
            "ark-code-latest",
            sentinel,
            "https://ark.cn-beijing.volces.com/api/v3",
        )),
        "AT" => Ok((
            PlanScopeKind::VolcAgentTeam,
            "ark-code-latest",
            sentinel,
            "https://ark.cn-beijing.volces.com/api/v3",
        )),
        "BC" => Ok((
            PlanScopeKind::BailianCoding,
            "qwen-coder-plus",
            "sk-sp-123456",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        )),
        "BT" => Ok((
            PlanScopeKind::BailianToken,
            "qwen-coder-plus",
            "sk-tp-123456",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        )),
        "MT" => Ok((
            PlanScopeKind::MimoToken,
            "mimo-v2.6-pro",
            "tp-123456",
            "https://api.xiaomimimo.com/v1",
        )),
        _ => Err(CoreError::Validation(format!("bad plan {tag}"))),
    }
}

pub(crate) fn seed_content(cli: &str, state: &str) -> &'static str {
    if state == "MalformedSyntax" {
        return match cli {
            "codex" | "kimi_code" => "[broken",
            "hermes" => "!!!broken_no_colon",
            "minimax_code" => "{broken: [unclosed",
            _ => "{broken",
        };
    }
    let custom = state == "CustomUserBaseUrl";
    match (cli, state == "TpmManaged") {
        ("claude", true) => "{\"env\":{\"ANTHROPIC_BASE_URL\":\"https://ark.cn-beijing.volces.com/api/coding\",\"ANTHROPIC_MODEL\":\"tpm-old\"}}\n",
        ("claude", false) if custom => "{\"env\":{\"ANTHROPIC_BASE_URL\":\"https://custom.example/anthropic\"}}\n",
        ("claude", false) => "{\"env\":{\"USER_KEEP\":\"1\"}}\n",
        ("codex", true) => "model = \"old-tpm\"\nmodel_provider = \"tpm-volcengine\"\n[model_providers.tpm-volcengine]\nbase_url = \"https://ark.cn-beijing.volces.com/api/coding/v3\"\n",
        ("codex", false) if custom => "model = \"u\"\nmodel_provider = \"my\"\n[model_providers.my]\nbase_url = \"https://custom.example/v1\"\n",
        ("codex", false) => "model = \"gpt-5\"\n",
        ("hermes", true) => "model:\n  provider: \"tpm-volcengine\"\n  default: \"old\"\nproviders:\n  tpm-volcengine:\n    base_url: \"https://ark.cn-beijing.volces.com/api/coding/v3\"\n",
        ("hermes", false) if custom => "model:\n  provider: \"my\"\n  default: \"u\"\nproviders:\n  my:\n    base_url: \"https://custom.example/v1\"\n",
        ("hermes", false) => "# hermes user\nmodel:\n  default: \"native\"\n",
        ("openclaw", _) if custom => "{\"agents\":{\"defaults\":{\"model\":{\"primary\":\"my/u\"}}},\"models\":{\"providers\":{\"my\":{\"baseUrl\":\"https://custom.example/v1\"}}}}\n",
        ("openclaw", _) => "{\"agents\":{\"defaults\":{\"model\":{\"primary\":\"native/m\"}}}}\n",
        ("opencode", _) if custom => "{\"provider\":{\"my\":{\"options\":{\"baseURL\":\"https://custom.example/v1\"}}}}\n",
        ("opencode", _) => "{\"model\":\"native/m\"}\n",
        ("kimi_code", true) => "default_model = \"tpm-volcengine/old\"\n[providers.\"tpm-volcengine\"]\ntype = \"openai\"\nbase_url = \"https://ark.cn-beijing.volces.com/api/coding/v3\"\n",
        ("kimi_code", false) if custom => "default_model = \"my/u\"\n[providers.my]\ntype = \"openai\"\nbase_url = \"https://custom.example/v1\"\n",
        ("kimi_code", false) => "[thinking]\nenabled = true\n",
        ("zcode", true) => "{\"schemaVersion\":1,\"config\":{\"providerConfigRules\":{\"providerRules\":[{\"providerId\":\"tpm-volcengine\",\"group\":\"standard-personal\",\"access\":{\"type\":\"api-key\",\"apiKey\":\"old\"},\"api\":{\"type\":\"openai-chat-completions\",\"baseUrl\":\"https://ark.cn-beijing.volces.com/api/coding/v3\"}}]}}}\n",
        ("zcode", false) if custom => "{\"schemaVersion\":1,\"config\":{\"providerConfigRules\":{\"providerRules\":[{\"providerId\":\"my\",\"group\":\"standard-personal\",\"api\":{\"baseUrl\":\"https://custom.example/v1\"}}]}}}\n",
        ("zcode", false) => "{\"schemaVersion\":1,\"config\":{}}\n",
        ("minimax_code", true) => "defaultModel: \"custom_provider:tpm-volcengine/old\"\ncustom_provider:\n  tpm-volcengine:\n    options:\n      baseURL: \"https://ark.cn-beijing.volces.com/api/coding/v3\"\n",
        ("minimax_code", false) if custom => "defaultModel: \"custom_provider:my/u\"\ncustom_provider:\n  my:\n    options:\n      baseURL: \"https://custom.example/v1\"\n",
        ("minimax_code", false) => "provider:\n  minimax:\n    apiKey: \"keep\"\n",
        ("qwen_code", _) if custom => "{\"$version\":4,\"env\":{\"OPENAI_API_KEY\":\"u\"},\"modelProviders\":{\"openai\":[{\"id\":\"my\",\"baseUrl\":\"https://custom.example/v1\"}]}}\n",
        _ => "{\"$version\":4,\"env\":{\"OPENAI_API_KEY\":\"u\"}}\n",
    }
}

pub(crate) fn nine_cli_paths(
    root: &Path,
) -> CoreResult<(Vec<(&'static str, PathBuf)>, OpenClawPaths)> {
    let oc = resolve_openclaw_paths(None, None, None, root, "main")?;
    let paths = vec![
        ("claude", root.join(".claude/settings.json")),
        ("codex", root.join(".codex/config.toml")),
        ("hermes", root.join(".hermes/config.yaml")),
        ("openclaw", oc.config_path.clone()),
        ("opencode", root.join(".config/opencode/opencode.json")),
        ("kimi_code", root.join(".kimi-code/config.toml")),
        ("zcode", root.join(".zcode/v2/provider_config.json")),
        ("minimax_code", root.join(".minimax/config.yaml")),
        ("qwen_code", root.join(".qwen/settings.json")),
    ];
    Ok((paths, oc))
}

pub(crate) type FileSnap = BTreeMap<&'static str, Option<(String, Option<SystemTime>)>>;

pub(crate) fn snapshot_files(paths: &[(&'static str, PathBuf)]) -> CoreResult<FileSnap> {
    let mut m = BTreeMap::new();
    for (cli, p) in paths {
        if p.exists() {
            let h = sha256_hex(&fs::read(p)?);
            let mt = fs::metadata(p)?.modified().ok();
            m.insert(*cli, Some((h, mt)));
        } else {
            m.insert(*cli, None);
        }
    }
    Ok(m)
}

pub(crate) fn assert_snapshot_match(
    idx: usize,
    paths: &[(&'static str, PathBuf)],
    sel: &HashSet<&str>,
    skip: Option<&str>,
    before: &FileSnap,
) -> CoreResult<()> {
    let cur = snapshot_files(paths)?;
    for (cli, _) in paths {
        if Some(*cli) == skip {
            continue;
        }
        if sel.contains(cli) {
            assert_eq!(
                cur[cli].as_ref().map(|x| &x.0),
                before[cli].as_ref().map(|x| &x.0),
                "row {idx} {cli}"
            );
        } else {
            assert_eq!(cur[cli], before[cli], "row {idx} unselected {cli}");
        }
    }
    Ok(())
}

pub(crate) fn select_subset(idx: usize, subset: &str, cred: &str) -> Vec<&'static str> {
    let pool: &[&str] = if cred == "EnvKeyRef" {
        ENV_KEY_CLIS
    } else {
        BATCH_CLI_ORDER
    };
    match subset {
        "ZeroSelected" => Vec::new(),
        "SingleInstalled" => vec![pool[idx % pool.len()]],
        "CustomPartialSubset" | "MixedInstalledAndUninstalled" => {
            (0..3).map(|k| pool[(idx + k) % pool.len()]).collect()
        }
        "AllVerifiedInstalled" => pool.to_vec(),
        _ => Vec::new(),
    }
}

pub(crate) fn make_target_input(
    cli: &'static str,
    path: PathBuf,
    oc: &OpenClawPaths,
    row: PictRow<'_>,
    defaults: (&'static str, &str, &'static str),
) -> MultiCliTargetInput {
    let (official_model, key, payg_url) = defaults;
    let model = if matches!(row.model_val, "CustomConfirmed" | "CustomUnconfirmed") {
        "custom-model-r10b"
    } else {
        official_model
    };
    let auth_style = if row.cred == "EnvKeyRef" {
        "env_key"
    } else if cli == "codex" {
        "bearer"
    } else {
        "api_key"
    };
    MultiCliTargetInput {
        cli_target: cli,
        config_path: path,
        openclaw_paths: (cli == "openclaw").then(|| oc.clone()),
        model: model.into(),
        base_url: (row.model_val == "PaygEndpointOrKeyBlocked").then(|| payg_url.into()),
        api_mode: None,
        auth_style: Some(auth_style.into()),
        api_key: if row.cred == "EnvKeyRef" {
            String::new()
        } else {
            key.into()
        },
        env_key: if row.cred == "EnvKeyRef" {
            "TPM_PICT_API_KEY".into()
        } else {
            String::new()
        },
        reasoning_effort: String::new(),
        subagent_model: String::new(),
        auto_mode_model: String::new(),
        known_allowlist: Some(vec![official_model.into()]),
        custom_headers: Vec::new(),
    }
}

#[test]
fn round1_review_regressions_minimax_and_qwen() -> CoreResult<()> {
    use crate::hookup::minimax_cli::{
        plan_minimax_patch, plan_minimax_restore, MiniMaxApplyRequest,
    };
    use crate::hookup::qwen_cli::plan_qwen_restore;

    let mm_req = MiniMaxApplyRequest {
        provider: "volcengine".into(),
        provider_id: "tpm-volcengine".into(),
        provider_name: "火山方舟".into(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".into(),
        model: "2026".into(),
        api_mode: "openai-completions".into(),
        auth_style: "api_key".into(),
        api_key: "ark-PICT-SENTINEL-7741".into(),
        base_url_verified: true,
    };
    let seed = concat!(
        "defaultModel: \"custom_provider:old/m\"\n",
        "# keep after dm\n",
        "defaultModelVariant: \"fast\"\n",
        "# keep after stale\n",
        "custom_provider:\n",
        "  \"my-provider\":\n",
        "    name: \"Mine\"\n",
        "  'tpm-volcengine':\n",
        "    name: \"Old\"\n",
    );
    let patched = plan_minimax_patch(seed, &mm_req)?;
    assert!(patched.contains("\"my-provider\":") && !patched.contains("'tpm-volcengine':"));
    assert!(patched.contains("\n  tpm-volcengine:\n") && patched.contains("\"2026\":"));
    assert!(patched.contains("# keep after dm") && patched.contains("# keep after stale"));
    assert!(!patched.contains("defaultModelVariant"));
    let mut b_req = mm_req.clone();
    b_req.provider = "bailian".into();
    b_req.provider_id = "tpm-bailian".into();
    b_req.base_url = "https://coding.dashscope.aliyuncs.com/v1".into();
    b_req.model = "true".into();
    let patched2 = plan_minimax_patch(&patched, &b_req)?;
    assert!(patched2.contains("\n  tpm-bailian:\n") && patched2.contains("\"true\":"));
    let (restored, changed) = plan_minimax_restore(&patched2)?;
    assert!(changed && restored.contains("\"my-provider\":") && !restored.contains("tpm-"));
    assert!(restored.contains("# keep after dm") && restored.contains("# keep after stale"));
    let empty_cp_seed = concat!(
        "provider:\n  minimax:\n    apiKey: \"k\"\n",
        "# after provider\n",
        "defaultModel: \"custom_provider:tpm-volcengine/m\"\n",
        "# after dm\n",
        "custom_provider:\n  \"tpm-volcengine\":\n    name: \"T\"\n",
        "# after cp\n",
    );
    let (r_empty, c_empty) = plan_minimax_restore(empty_cp_seed)?;
    assert!(c_empty && !r_empty.contains("custom_provider:") && r_empty.contains("# after cp"));
    assert!(r_empty.contains("# after dm") && r_empty.contains("# after provider"));
    for bad in [
        "{broken: [unclosed",
        "  orphan_indent: 1",
        "defaultModel: \"a\"\n!!!broken line",
        "custom_provider:\n\ttpm-volcengine:\n    name: \"x\"\n",
    ] {
        assert!(plan_minimax_patch(bad, &mm_req).is_err(), "accepted: {bad}");
        assert!(
            plan_minimax_restore(bad).is_err(),
            "restore accepted: {bad}"
        );
    }

    let q_native: serde_json::Map<String, serde_json::Value> = serde_json::from_value(
        serde_json::json!({"$version": 4, "security": {"auth": {"selectedType": "openai"}}}),
    )?;
    let (qn_out, qn_chg) = plan_qwen_restore(&q_native)?;
    assert!(!qn_chg && qn_out["security"]["auth"]["selectedType"] == "openai");
    let q_cross: serde_json::Map<String, serde_json::Value> =
        serde_json::from_value(serde_json::json!({
            "$version": 4,
            "security": {"auth": {"selectedType": "openai"}},
            "modelProviders": {
                "anthropic": [{"id": "tpm-m", "envKey": "TPM_VOLCENGINE_API_KEY"}]
            }
        }))?;
    let (qc_out, qc_chg) = plan_qwen_restore(&q_cross)?;
    assert!(qc_chg && qc_out["security"]["auth"]["selectedType"] == "openai");
    Ok(())
}
