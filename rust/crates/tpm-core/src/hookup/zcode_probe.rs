#![forbid(unsafe_code)]

//! Read-only ZCode running-process & directory-lock probe (`D-49`).
//!
//! Reuses `sys_win::process_spi::SpiProcessSampler` and `agent::detector_tokens`
//! with an injectable sampler seam for deterministic unit and PICT tests.

use std::fs;
use std::path::Path;

use crate::agent::{normalize_exe_name, split_cmdline_tokens};
use crate::error::{CoreError, CoreResult};

/// Exact UI v1.3-frozen pure-Chinese `D-49` block message naming `provider_config.json`.
pub const ZCODE_RUNNING_BLOCK_MSG: &str =
    "检测到 ZCode 正在运行（退出或轮询锁可能覆写 provider_config.json），已阻止写入";

#[cfg(any(windows, target_os = "macos"))]
const ZCODE_CANDIDATE_EXES: &[&str] = &["zcode", "zcode preview", "node", "nodejs", "bun"];
const ZCODE_INTERPRETERS: &[&str] = &["node", "nodejs", "bun"];
const ZCODE_SCRIPT_MARKERS: &[&str] = &["zcode.cjs", "@zcode/cli", "apps/zcode-cli"];

/// Minimal process observation consumed by the pure ZCode classifier.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ZCodeProcessEntry {
    pub pid: u32,
    pub image_name: String,
    pub args: String,
}

/// Result of inspecting OS processes and optional sibling `provider_config.json.lock`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ZCodeProbeResult {
    pub running: bool,
    pub matched_pids: Vec<u32>,
    pub matched_labels: Vec<String>,
    pub lock_dir_present: bool,
}

fn is_zcode_helper_exe(exe: &str) -> bool {
    exe.starts_with("zcode-") || exe.starts_with("zcode_")
}

fn is_zcode_script_token(token: &str) -> bool {
    let norm = token
        .trim()
        .trim_matches(|c| c == '"' || c == '\'')
        .replace('\\', "/")
        .to_ascii_lowercase();
    if norm.is_empty() || norm.starts_with('-') {
        return false;
    }
    ZCODE_SCRIPT_MARKERS.iter().any(|m| norm.contains(m))
}

/// Pure classifier matching `ZCode.exe`, `ZCode Preview.exe`, `zcode.exe`, or
/// `node`/`bun` hosting ZCode CLI scripts while excluding helper binaries.
pub fn is_zcode_process(image_name: &str, args: &str) -> bool {
    let exe = normalize_exe_name(image_name);
    if exe.is_empty() || is_zcode_helper_exe(&exe) {
        return false;
    }
    if matches!(exe.as_str(), "zcode" | "zcode preview") {
        return true;
    }
    if ZCODE_INTERPRETERS.contains(&exe.as_str()) {
        let tokens = split_cmdline_tokens(args);
        let skip = tokens
            .first()
            .is_some_and(|first| normalize_exe_name(first) == exe);
        return tokens
            .iter()
            .skip(usize::from(skip))
            .any(|tok| is_zcode_script_token(tok));
    }
    false
}

/// Returns `true` when sibling `<filename>.lock` exists (e.g. `provider_config.json.lock`).
pub fn is_zcode_lock_dir_present(config_path: &Path) -> bool {
    let Some(name) = config_path.file_name().and_then(|s| s.to_str()) else {
        return false;
    };
    let lock_path = config_path.with_file_name(format!("{name}.lock"));
    fs::symlink_metadata(lock_path).is_ok()
}

/// Classify a slice of OS processes plus optional sibling `.lock` directory presence.
pub fn classify_zcode_processes(
    entries: &[ZCodeProcessEntry],
    config_path: Option<&Path>,
) -> ZCodeProbeResult {
    let mut matched_pids = Vec::new();
    let mut matched_labels = Vec::new();
    for entry in entries {
        if is_zcode_process(&entry.image_name, &entry.args) {
            matched_pids.push(entry.pid);
            let label = entry.image_name.trim();
            if !label.is_empty() && !matched_labels.iter().any(|l| l == label) {
                matched_labels.push(label.to_string());
            }
        }
    }
    let lock_dir_present = config_path.is_some_and(is_zcode_lock_dir_present);
    let running = !matched_pids.is_empty() || lock_dir_present;
    ZCodeProbeResult {
        running,
        matched_pids,
        matched_labels,
        lock_dir_present,
    }
}

/// Probe ZCode processes through an injectable sampler seam (zero OS calls in tests).
pub fn probe_zcode_running_with<F>(
    config_path: Option<&Path>,
    sampler: F,
) -> CoreResult<ZCodeProbeResult>
where
    F: FnOnce() -> CoreResult<Vec<ZCodeProcessEntry>>,
{
    let entries = sampler()?;
    Ok(classify_zcode_processes(&entries, config_path))
}

#[cfg(windows)]
fn sample_platform_zcode_candidates() -> CoreResult<Vec<ZCodeProcessEntry>> {
    use std::collections::HashSet;

    let candidates: HashSet<String> = ZCODE_CANDIDATE_EXES
        .iter()
        .map(|s| (*s).to_string())
        .collect();
    let mut sampler = crate::sys_win::process_spi::SpiProcessSampler::new();
    let rows = sampler.poll(&candidates, Some(std::process::id()))?;
    Ok(rows
        .into_iter()
        .map(|r| ZCodeProcessEntry {
            pid: r.pid,
            image_name: r.image_name,
            args: r.args,
        })
        .collect())
}

#[cfg(target_os = "macos")]
fn sample_platform_zcode_candidates() -> CoreResult<Vec<ZCodeProcessEntry>> {
    use std::collections::HashSet;

    let candidates: HashSet<String> = ZCODE_CANDIDATE_EXES
        .iter()
        .map(|s| (*s).to_string())
        .collect();
    let mut sampler = crate::sys_mac::process_mac::MacProcessSampler::new();
    let rows = sampler.poll(&candidates, Some(std::process::id()))?;
    Ok(rows
        .into_iter()
        .map(|r| ZCodeProcessEntry {
            pid: r.pid,
            image_name: r.image_name,
            args: r.args,
        })
        .collect())
}

#[cfg(not(any(windows, target_os = "macos")))]
fn sample_platform_zcode_candidates() -> CoreResult<Vec<ZCodeProcessEntry>> {
    Ok(Vec::new())
}

/// Live probe checking Windows processes and optional `provider_config.json.lock`.
#[inline(never)]
pub fn probe_zcode_running(config_path: Option<&Path>) -> CoreResult<ZCodeProbeResult> {
    probe_zcode_running_with(config_path, sample_platform_zcode_candidates)
}

/// Fail closed unless the injectable probe confirms neither ZCode nor its `.lock` dir is active.
pub fn ensure_zcode_not_running_with<F>(config_path: Option<&Path>, sampler: F) -> CoreResult<()>
where
    F: FnOnce() -> CoreResult<Vec<ZCodeProcessEntry>>,
{
    let res = probe_zcode_running_with(config_path, sampler)
        .map_err(|_| CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()))?;
    if res.running || res.lock_dir_present {
        return Err(CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()));
    }
    Ok(())
}

/// Fail closed unless the live probe confirms neither ZCode nor its `.lock` dir is active.
#[inline(never)]
pub fn ensure_zcode_not_running(config_path: Option<&Path>) -> CoreResult<()> {
    let res = probe_zcode_running(config_path)
        .map_err(|_| CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()))?;
    if res.running || res.lock_dir_present {
        return Err(CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()));
    }
    Ok(())
}
