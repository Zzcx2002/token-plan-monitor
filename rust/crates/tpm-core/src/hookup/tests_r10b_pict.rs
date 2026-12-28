#![forbid(unsafe_code)]

//! Wave R10B-1 9-CLI batch transaction, `D-49` 0-byte batch abort, `D-38`/`D-HM-3`
//! guards, and PICT 48/48 pairwise matrix tests (isolated temp dirs only).

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

use crate::error::{CoreError, CoreResult};
use crate::hookup::batch::{
    execute_multi_cli_apply_with_zcode_probe, plan_multi_cli_apply_with_zcode_probe,
    rollback_batch_journal, MultiCliApplyRequest, MultiCliTargetInput, BATCH_CLI_ORDER,
    BATCH_CLI_ORDER_9,
};
use crate::hookup::diff_preview::inspect_existing_cli_state;
use crate::hookup::matrix::{
    evaluate_quota_guard, PlanScopeKind, QuotaGuardInput, QuotaGuardVerdict,
};
use crate::hookup::openclaw_cli::resolve_openclaw_paths;
use crate::hookup::tests_r10b_pict_cases::{
    assert_order2_pairwise_coverage, assert_snapshot_match, make_target_input, nine_cli_paths,
    parse_row, plan_defaults, seed_content, select_subset, snapshot_files, ENV_KEY_CLIS,
    QA_PICT_48,
};
use crate::hookup::zcode_probe::{ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG};
use crate::providers::signing::sha256_hex;

const S: &str = "ark-PICT-SENTINEL-7741";
const VC: PlanScopeKind = PlanScopeKind::VolcCodingPersonal;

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

fn probe(running: bool) -> CoreResult<ZCodeProbeResult> {
    Ok(ZCodeProbeResult {
        running,
        matched_pids: if running { vec![9001] } else { Vec::new() },
        matched_labels: if running {
            vec!["ZCode.exe".into()]
        } else {
            Vec::new()
        },
        lock_dir_present: false,
    })
}
fn idle(_: &Path) -> CoreResult<ZCodeProbeResult> {
    probe(false)
}
fn busy(_: &Path) -> CoreResult<ZCodeProbeResult> {
    probe(true)
}

fn scope_of(tag: &str) -> CoreResult<PlanScopeKind> {
    match tag {
        "VC" => Ok(PlanScopeKind::VolcCodingPersonal),
        "VT" => Ok(PlanScopeKind::VolcCodingTeam),
        "AP" => Ok(PlanScopeKind::VolcAgentPersonal),
        "AT" => Ok(PlanScopeKind::VolcAgentTeam),
        "BC" => Ok(PlanScopeKind::BailianCoding),
        "BT" => Ok(PlanScopeKind::BailianToken),
        "MT" => Ok(PlanScopeKind::MimoToken),
        _ => Err(CoreError::Validation(format!("bad scope {tag}"))),
    }
}

fn build_nine(root: &Path) -> CoreResult<(MultiCliApplyRequest, Vec<(&'static str, PathBuf)>)> {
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
    for i in [0, 8] {
        if let Some(p) = paths[i].1.parent() {
            fs::create_dir_all(p)?;
        }
    }
    fs::write(&paths[0].1, "{\"env\":{\"USER_KEEP\":\"1\"}}\n")?;
    fs::write(
        &paths[8].1,
        "{\"$version\":4,\"env\":{\"OPENAI_API_KEY\":\"u\"}}\n",
    )?;
    let mut targets = Vec::with_capacity(9);
    for i in (0..9).rev() {
        targets.push(MultiCliTargetInput {
            cli_target: paths[i].0,
            config_path: paths[i].1.clone(),
            openclaw_paths: (i == 3).then(|| oc.clone()),
            model: "ark-code-latest".into(),
            base_url: None,
            api_mode: None,
            auth_style: None,
            api_key: S.into(),
            env_key: String::new(),
            reasoning_effort: String::new(),
            subagent_model: String::new(),
            auto_mode_model: String::new(),
            known_allowlist: None,
            custom_headers: Vec::new(),
        });
    }
    let req = MultiCliApplyRequest {
        plan_scope: VC,
        region: "cn-beijing".into(),
        targets,
        confirm_out_of_allowlist: false,
        plan_agreement_required: false,
    };
    Ok((req, paths))
}

#[test]
fn nine_cli_batch_apply_undo_and_9th_failure_rollback() -> CoreResult<()> {
    assert_eq!((BATCH_CLI_ORDER.len(), BATCH_CLI_ORDER_9.len()), (5, 9));
    assert!(BATCH_CLI_ORDER_9.starts_with(BATCH_CLI_ORDER));
    let tmp = TempGuard::new("tpm-r10b-b9")?;
    let (data, home) = (tmp.path().join("data"), tmp.path().join("home"));
    let (req, paths) = build_nine(&home)?;
    let (orig_c, orig_q) = (fs::read(&paths[0].1)?, fs::read(&paths[8].1)?);

    let plan = plan_multi_cli_apply_with_zcode_probe(&req, idle)?;
    assert!(!format!("{plan:?}").contains(S));
    let got: Vec<&str> = plan.preview.entries.iter().map(|e| e.cli_target).collect();
    assert_eq!(got, BATCH_CLI_ORDER_9);

    let rep = execute_multi_cli_apply_with_zcode_probe(&data, &plan, 1000.0, idle);
    assert!(rep.succeeded && rep.applied_clis == BATCH_CLI_ORDER_9);
    assert!(!format!("{rep:?}").contains(S));
    let j = rep
        .journal
        .ok_or_else(|| CoreError::Validation("journal".into()))?;
    assert!(!format!("{j:?}").contains(S));
    assert!(rollback_batch_journal(&data, &j).succeeded);
    assert_eq!(fs::read(&paths[0].1)?, orig_c);
    assert_eq!(fs::read(&paths[8].1)?, orig_q);
    for (id, p) in &paths[1..8] {
        assert!(!p.exists(), "{id}");
    }

    let plan2 = plan_multi_cli_apply_with_zcode_probe(&req, idle)?;
    let ext = "{\"$version\":4,\"env\":{\"EXT\":\"1\"}}\n";
    fs::write(&paths[8].1, ext)?;
    let fail = execute_multi_cli_apply_with_zcode_probe(&data, &plan2, 2000.0, idle);
    assert!(!fail.succeeded && fail.rolled_back);
    assert_eq!(fail.failed_cli.as_deref(), Some("qwen_code"));
    assert_eq!(fail.applied_clis, &BATCH_CLI_ORDER_9[..8]);
    assert_eq!(fs::read(&paths[0].1)?, orig_c);
    assert_eq!(fs::read_to_string(&paths[8].1)?, ext);
    for (id, p) in &paths[1..8] {
        assert!(!p.exists(), "{id}");
    }
    Ok(())
}

#[test]
fn d49_zcode_running_blocks_preflight_and_inside_lock_zero_bytes_written() -> CoreResult<()> {
    let tmp = TempGuard::new("tpm-r10b-d49")?;
    let (data, home) = (tmp.path().join("data"), tmp.path().join("home"));
    let (req, paths) = build_nine(&home)?;
    let hc = sha256_hex(&fs::read(&paths[0].1)?);
    let hq = sha256_hex(&fs::read(&paths[8].1)?);
    let pre = match plan_multi_cli_apply_with_zcode_probe(&req, busy) {
        Err(CoreError::Validation(m)) => m,
        other => format!("{other:?}"),
    };
    assert_eq!(pre, ZCODE_RUNNING_BLOCK_MSG);
    let plan = plan_multi_cli_apply_with_zcode_probe(&req, idle)?;
    let rep = execute_multi_cli_apply_with_zcode_probe(&data, &plan, 3000.0, busy);
    assert!(!rep.succeeded && rep.applied_clis.is_empty());
    assert_eq!(rep.failed_cli.as_deref(), Some("zcode"));
    assert_eq!(rep.error_message.as_deref(), Some(ZCODE_RUNNING_BLOCK_MSG));
    assert_eq!(sha256_hex(&fs::read(&paths[0].1)?), hc);
    assert_eq!(sha256_hex(&fs::read(&paths[8].1)?), hq);
    for (id, p) in &paths[1..8] {
        assert!(!p.exists(), "{id}");
    }
    Ok(())
}

const GUARD_ROWS: &[&str] = &[
    "BC|kimi_code|https://coding.dashscope.aliyuncs.com/v1|openai_responses|api_key|sk-sp-1|auto",
    "BC|zcode|https://coding.dashscope.aliyuncs.com/v1|openai-responses|api_key|sk-sp-1|auto",
    "BC|minimax_code|https://coding.dashscope.aliyuncs.com/v1|openai-responses|api_key|sk-sp-1|auto",
    "BC|qwen_code|https://coding.dashscope.aliyuncs.com/v1|openai-responses|api_key|sk-sp-1|auto",
    "VC|kimi_code|https://ark.cn-beijing.volces.com/api/v3|openai|api_key|ark-1|ark-code-latest",
    "VC|zcode|https://ark.cn-beijing.volces.com/api/coding/v3|openai-chat-completions|api_key|ark-1|ep-123",
    "VC|minimax_code|https://ark.cn-beijing.volces.com/api/coding/v3|openai-completions|api_key|ark-1|auto",
    "MT|qwen_code|https://token-plan-cn.xiaomimimo.com/v1|openai-completions|api_key|sk-payg|mimo-v2.6-pro",
    "MT|kimi_code|https://token-plan-cn.xiaomimimo.com/v1|openai|api_key|sk-payg|mimo-v2.6-pro",
    "VC|zcode|https://ark.cn-beijing.volces.com/api/coding/v3|openai-chat-completions|env_key||ark-code-latest",
    "VC|minimax_code|https://ark.cn-beijing.volces.com/api/coding/v3|openai-completions|env_key||ark-code-latest",
];

#[test]
fn d38_and_mimo_guards_block_invalid_modes_hosts_and_prefixes() -> CoreResult<()> {
    for line in GUARD_ROWS {
        let p: Vec<&str> = line.split('|').collect();
        let g = QuotaGuardInput {
            plan_scope: scope_of(p[0])?,
            cli_target: p[1],
            base_url: p[2],
            api_mode: p[3],
            auth_style: p[4],
            api_key: p[5],
            env_key: if p[4] == "env_key" { "MY_KEY" } else { "" },
            model: p[6],
            known_allowlist: None,
            custom_headers: &[],
            plan_agreement_required: false,
        };
        assert!(
            matches!(evaluate_quota_guard(&g), QuotaGuardVerdict::Block(_)),
            "{line}"
        );
    }
    Ok(())
}

#[test]
fn pict_48_pairwise_matrix_across_all_9_clis() -> CoreResult<()> {
    assert_order2_pairwise_coverage()?;
    let tmp = TempGuard::new("tpm-r10b-pict48")?;
    let (mut applied_clis, mut env_key_applied) = (HashSet::new(), HashSet::new());
    for (idx, line) in QA_PICT_48.iter().enumerate() {
        let r = parse_row(line)?;
        let (scope, official_model, key, payg_url) = plan_defaults(r.plan, S)?;
        let d = tmp.path().join(format!("r{idx}"));
        let (data, home) = (d.join("data"), d.join("home"));
        let (paths, oc) = nine_cli_paths(&home)?;
        let selected = select_subset(idx, r.subset, r.cred);
        let sel_set: HashSet<&str> = selected.iter().copied().collect();
        let last_sel = selected.last().copied();
        for (cli, p) in &paths {
            let is_sel = sel_set.contains(cli);
            let skip_create = is_sel
                && (r.state == "FreshPreCreate"
                    || (r.subset == "MixedInstalledAndUninstalled" && Some(*cli) == last_sel));
            if skip_create {
                continue;
            }
            if let Some(par) = p.parent() {
                fs::create_dir_all(par)?;
            }
            let st = if !is_sel
                || (r.state == "MalformedSyntax"
                    && (r.rollback == "MidBatchFailureAutoRollback" || Some(*cli) != last_sel))
            {
                "NativeDefault"
            } else {
                r.state
            };
            fs::write(p, seed_content(cli, st))?;
        }
        let before = snapshot_files(&paths)?;
        let targets: Vec<MultiCliTargetInput> = paths
            .iter()
            .filter(|(c, _)| sel_set.contains(c))
            .map(|(c, p)| make_target_input(c, p.clone(), &oc, r, (official_model, key, payg_url)))
            .collect();
        let req = MultiCliApplyRequest {
            plan_scope: scope,
            region: String::new(),
            targets,
            confirm_out_of_allowlist: r.model_val == "CustomConfirmed",
            plan_agreement_required: false,
        };
        let plan_res = plan_multi_cli_apply_with_zcode_probe(&req, idle);
        if r.rollback == "NoOpBlockedBeforeWrite" {
            let pre_blocked = r.subset == "ZeroSelected"
                || matches!(
                    r.model_val,
                    "CustomUnconfirmed" | "PaygEndpointOrKeyBlocked"
                )
                || r.state == "MalformedSyntax";
            if pre_blocked {
                assert!(
                    plan_res.is_err(),
                    "row {idx} expected pre-flight block: {line}"
                );
            } else {
                let plan = plan_res?;
                let first_sel = plan.targets[0].config_path.clone();
                let ext = format!(
                    "{}\n",
                    seed_content(plan.targets[0].cli_target, "CustomUserBaseUrl")
                );
                fs::write(&first_sel, &ext)?;
                let rep = execute_multi_cli_apply_with_zcode_probe(
                    &data,
                    &plan,
                    5000.0 + idx as f64,
                    idle,
                );
                assert!(
                    !rep.succeeded && rep.applied_clis.is_empty(),
                    "row {idx}: {rep:?}"
                );
                assert_eq!(fs::read_to_string(&first_sel)?, ext);
                for (cli, p) in &paths {
                    if *cli != plan.targets[0].cli_target {
                        assert_eq!(
                            snapshot_files(&[(*cli, p.clone())])?[cli],
                            before[cli],
                            "row {idx} {cli}"
                        );
                    }
                }
                continue;
            }
            assert_eq!(
                snapshot_files(&paths)?,
                before,
                "row {idx} mutated on block"
            );
            continue;
        }
        let plan =
            plan_res.map_err(|e| CoreError::Validation(format!("row {idx} ({line}): {e}")))?;
        assert!(
            !format!("{plan:?}").contains(S),
            "row {idx} leaked secret in plan"
        );
        if r.rollback == "MidBatchFailureAutoRollback" {
            let last = plan
                .targets
                .last()
                .ok_or_else(|| CoreError::Validation("empty".into()))?;
            let ext = if r.state == "MalformedSyntax" {
                seed_content(last.cli_target, "MalformedSyntax").to_string()
            } else {
                format!("{}\n", seed_content(last.cli_target, "CustomUserBaseUrl"))
            };
            if let Some(par) = last.config_path.parent() {
                fs::create_dir_all(par)?;
            }
            fs::write(&last.config_path, &ext)?;
            let rep =
                execute_multi_cli_apply_with_zcode_probe(&data, &plan, 6000.0 + idx as f64, idle);
            assert!(!rep.succeeded && rep.rolled_back, "row {idx}: {rep:?}");
            assert_eq!(fs::read_to_string(&last.config_path)?, ext);
            assert_snapshot_match(idx, &paths, &sel_set, Some(last.cli_target), &before)?;
            continue;
        }
        let rep = execute_multi_cli_apply_with_zcode_probe(&data, &plan, 7000.0 + idx as f64, idle);
        assert!(
            rep.succeeded && !format!("{rep:?}").contains(S),
            "row {idx} ({line}): {rep:?}"
        );
        for t in &plan.targets {
            applied_clis.insert(t.cli_target);
            if r.cred == "EnvKeyRef" {
                env_key_applied.insert(t.cli_target);
            }
            let snap = inspect_existing_cli_state(t.cli_target, &t.config_path)?;
            assert!(
                snap.exists && snap.old_model.is_some(),
                "row {idx} inspect {}",
                t.cli_target
            );
        }
        let after = snapshot_files(&paths)?;
        for (cli, _) in &paths {
            if !sel_set.contains(cli) {
                assert_eq!(
                    after[cli], before[cli],
                    "row {idx} unselected {cli} mutated"
                );
            }
        }
        let j = rep
            .journal
            .ok_or_else(|| CoreError::Validation("missing journal".into()))?;
        assert!(
            !format!("{j:?}").contains(S),
            "row {idx} leaked secret in journal"
        );
        if r.rollback == "PostApplyUserUndo" {
            assert!(
                rollback_batch_journal(&data, &j).succeeded,
                "row {idx} undo"
            );
            assert_snapshot_match(idx, &paths, &sel_set, None, &before)?;
        } else if r.rollback == "UndoBlockedByExternalEdit" {
            let first = &plan.targets[0];
            let ext = format!("{}\n", seed_content(first.cli_target, "CustomUserBaseUrl"));
            fs::write(&first.config_path, &ext)?;
            let ur = rollback_batch_journal(&data, &j);
            assert!(!ur.succeeded, "row {idx} undo should be blocked");
            assert_eq!(fs::read_to_string(&first.config_path)?, ext);
        }
    }
    assert_eq!(applied_clis.len(), 9, "applied: {applied_clis:?}");
    assert_eq!(
        env_key_applied.len(),
        ENV_KEY_CLIS.len(),
        "env: {env_key_applied:?}"
    );
    Ok(())
}

#[test]
fn cas_mismatch_dhm3_allowlist_and_windows_junction_guards() -> CoreResult<()> {
    use crate::hookup::kimi_cli::restore_kimi_default;
    use crate::hookup::minimax_cli::restore_minimax_default;
    use crate::hookup::presets::{is_mimo_official_token_plan_url, is_reusable_mimo_monitor_key};
    use crate::hookup::qwen_cli::restore_qwen_default;
    use crate::hookup::zcode_cli::restore_zcode_default_with_probe;

    assert!(!is_reusable_mimo_monitor_key(Some("sk-payg")));
    assert!(is_reusable_mimo_monitor_key(Some("tp-valid-1")));
    assert!(is_mimo_official_token_plan_url(
        "https://token-plan-cn.xiaomimimo.com/v1"
    ));
    assert!(!is_mimo_official_token_plan_url(
        "https://ark.cn-beijing.volces.com/api/v3"
    ));

    let allowlist = vec!["allowed-m".to_string()];
    let g = QuotaGuardInput {
        plan_scope: VC,
        cli_target: "qwen_code",
        base_url: "https://ark.cn-beijing.volces.com/api/coding/v3",
        api_mode: "openai-completions",
        auth_style: "api_key",
        api_key: S,
        env_key: "",
        model: "other-model",
        known_allowlist: Some(&allowlist),
        custom_headers: &[],
        plan_agreement_required: false,
    };
    assert!(matches!(
        evaluate_quota_guard(&g),
        QuotaGuardVerdict::AllowWithWarning {
            out_of_allowlist: true,
            ..
        }
    ));

    let tmp = TempGuard::new("tpm-r10b-edge")?;
    let data = tmp.path().join("data");
    let zc = tmp.path().join("z.json");
    let mm = tmp.path().join("m.yaml");
    let qw = tmp.path().join("q.json");
    fs::write(&zc, r#"{"schemaVersion":1,"config":{}}"#)?;
    fs::write(&mm, "defaultModel: \"custom_provider:tpm-volcengine/m\"\n")?;
    fs::write(&qw, r#"{"$version":4}"#)?;
    let ok_p = || probe(false);
    assert!(restore_zcode_default_with_probe(&data, &zc, 1.0, Some("deadbeef"), ok_p).is_err());
    assert!(restore_minimax_default(&data, &mm, 1.0, Some("deadbeef")).is_err());
    assert!(restore_qwen_default(&data, &qw, 1.0, Some("deadbeef")).is_err());

    #[cfg(windows)]
    {
        use crate::hookup::kimi_cli::{apply_kimi_config, KimiApplyRequest};
        use crate::hookup::minimax_cli::{apply_minimax_config, MiniMaxApplyRequest};
        use crate::hookup::qwen_cli::{apply_qwen_config, QwenApplyRequest};
        use crate::hookup::zcode_cli::{apply_zcode_config_with_probe, ZCodeApplyRequest};

        let real = tmp.path().join("real");
        let link = tmp.path().join("link");
        fs::create_dir_all(&real)?;
        for cli in ["kimi_code", "zcode", "minimax_code", "qwen_code"] {
            assert!(matches!(
                inspect_existing_cli_state(cli, &real),
                Err(CoreError::Validation(_))
            ));
            for tail in ["cfg/", "cfg\\"] {
                assert!(matches!(
                    inspect_existing_cli_state(cli, &real.join(tail)),
                    Err(CoreError::Validation(_))
                ));
            }
        }
        let st = std::process::Command::new("cmd")
            .args([
                "/c",
                "mklink",
                "/J",
                &link.to_string_lossy(),
                &real.to_string_lossy(),
            ])
            .status()?;
        assert!(st.success(), "mklink /J failed: {st:?}");
        let p = link.join("cfg");
        let url = "https://ark.cn-beijing.volces.com/api/coding/v3".to_string();
        let kr = KimiApplyRequest {
            provider: "volcengine".into(),
            provider_id: "tpm-volcengine".into(),
            provider_name: "火山方舟".into(),
            base_url: url.clone(),
            model: "ark-code-latest".into(),
            api_mode: "openai".into(),
            auth_style: "api_key".into(),
            api_key: S.into(),
            env_key: String::new(),
            max_context_size: None,
            base_url_verified: true,
        };
        let zr = ZCodeApplyRequest {
            provider: "volcengine".into(),
            provider_id: "tpm-volcengine".into(),
            provider_name: "火山方舟".into(),
            base_url: url.clone(),
            model: "ark-code-latest".into(),
            api_mode: "openai-chat-completions".into(),
            auth_style: "api_key".into(),
            api_key: S.into(),
            base_url_verified: true,
        };
        let mr = MiniMaxApplyRequest {
            provider: "volcengine".into(),
            provider_id: "tpm-volcengine".into(),
            provider_name: "火山方舟".into(),
            base_url: url.clone(),
            model: "ark-code-latest".into(),
            api_mode: "openai-completions".into(),
            auth_style: "api_key".into(),
            api_key: S.into(),
            base_url_verified: true,
        };
        let qr = QwenApplyRequest {
            provider: "volcengine".into(),
            provider_id: "tpm-volcengine".into(),
            provider_name: "火山方舟".into(),
            base_url: url,
            model: "ark-code-latest".into(),
            api_mode: "openai-completions".into(),
            auth_style: "api_key".into(),
            api_key: S.into(),
            env_key: String::new(),
            base_url_verified: true,
        };
        assert!(apply_kimi_config(&data, &p, &kr, 1.0, None).is_err());
        assert!(restore_kimi_default(&data, &p, 1.0, None).is_err());
        assert!(apply_zcode_config_with_probe(&data, &p, &zr, 1.0, None, ok_p).is_err());
        assert!(restore_zcode_default_with_probe(&data, &p, 1.0, None, ok_p).is_err());
        assert!(apply_minimax_config(&data, &p, &mr, 1.0, None).is_err());
        assert!(restore_minimax_default(&data, &p, 1.0, None).is_err());
        assert!(apply_qwen_config(&data, &p, &qr, 1.0, None).is_err());
        assert!(restore_qwen_default(&data, &p, 1.0, None).is_err());
    }
    Ok(())
}
