#![forbid(unsafe_code)]

//! Pure in-process zero-spawn agent installation & version scanner (`Tier A/B/C`)
//! enforcing all 6 empirical version traps plus opt-in `(path, size, mtime)`-cached
//! bounded `--version` fallback.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, UNIX_EPOCH};

use crate::agent::catalog::{all_catalog_entries, AgentCatalogEntry};
use crate::agent::detector::{match_process, normalize_exe_name, ProcessSample};
use crate::agent::install_scan_probes::{
    collect_native_probe_dirs, detect_desktop_info, detect_static_cli_info,
    detect_vscode_extension_info, is_excluded_ms_copilot_entry,
};
use crate::agent::version_cmp::{
    extract_version_from_cli_output, is_runtime_wrapper_description, normalize_version_display,
    BundlePlistVersion,
};
use crate::hook::install::{has_tpm_antigravity_hook, has_tpm_hook_for_target, HookInstallTarget};
use crate::hookup::batch::BATCH_CLI_ORDER;
use crate::hookup::probe::{resolve_home, HookupEnv};
use crate::hookup::zcode_probe::is_zcode_process;

pub const MAX_CLI_VERSION_CACHE_ENTRIES: usize = 128;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InstallTrack {
    Cli,
    Desktop,
    IdeExtension,
    Unknown,
}

impl InstallTrack {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Cli => "cli",
            Self::Desktop => "desktop",
            Self::IdeExtension => "ide_extension",
            Self::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PeVersionMeta {
    pub file_version: Option<String>,
    pub product_version: Option<String>,
    pub file_description: Option<String>,
    pub product_name: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UninstallEntry {
    pub key_name: String,
    pub display_name: String,
    pub display_version: String,
    pub install_location: String,
    pub display_icon: String,
    pub publisher: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ScanProcessInfo {
    pub pid: u32,
    pub image_name: String,
    pub args: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InstalledAgentRecord {
    pub agent_id: String,
    pub display_name: String,
    pub installed: bool,
    pub running: bool,
    pub detected_channel: String,
    pub primary_track: InstallTrack,
    pub version: Option<String>,
    pub version_source: Option<String>,
    pub cli_version: Option<String>,
    pub desktop_version: Option<String>,
    pub binary_path: Option<PathBuf>,
    pub hook_installed: bool,
    pub hook_supported: bool,
    pub hookup_cli_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InstallScanSnapshot {
    pub agents: Vec<InstalledAgentRecord>,
    pub detected_hookup_clis: Vec<String>,
    pub spawn_count: usize,
    pub tier_a_us: u64,
    pub tier_b_us: u64,
    pub tier_c_us: u64,
}

pub type PeReaderFn<'a> = &'a dyn Fn(&Path) -> Option<PeVersionMeta>;
pub type PlistReaderFn<'a> = &'a dyn Fn(&Path) -> Option<BundlePlistVersion>;

/// Self-contained input context so unit tests run hermetically with zero host leakage.
pub struct ScanContext<'a> {
    pub home: PathBuf,
    pub hookup_env: HookupEnv,
    pub appdata: Option<PathBuf>,
    pub local_appdata: Option<PathBuf>,
    pub program_data: Option<PathBuf>,
    pub program_files: Option<PathBuf>,
    pub path_dirs: Vec<PathBuf>,
    pub uninstall_entries: Vec<UninstallEntry>,
    pub running_processes: Vec<ScanProcessInfo>,
    pub pe_reader: Option<PeReaderFn<'a>>,
    pub plist_reader: Option<PlistReaderFn<'a>>,
    pub is_isolated: bool,
}

impl<'a> ScanContext<'a> {
    pub fn empty(home: PathBuf) -> Self {
        Self {
            home,
            hookup_env: HookupEnv::empty(),
            appdata: None,
            local_appdata: None,
            program_data: None,
            program_files: None,
            path_dirs: Vec::new(),
            uninstall_entries: Vec::new(),
            running_processes: Vec::new(),
            pe_reader: None,
            plist_reader: None,
            is_isolated: true,
        }
    }

    pub fn from_host(
        home_override: Option<&Path>,
        running_processes: Vec<ScanProcessInfo>,
    ) -> Self {
        let isolated = home_override.is_some();
        let home = resolve_home(home_override);
        let hookup_env = HookupEnv::for_home(home_override);
        if isolated {
            return Self {
                home,
                hookup_env,
                appdata: None,
                local_appdata: None,
                program_data: None,
                program_files: None,
                path_dirs: Vec::new(),
                uninstall_entries: Vec::new(),
                running_processes,
                pe_reader: None,
                plist_reader: None,
                is_isolated: true,
            };
        }
        let env_path = |k: &str| {
            std::env::var_os(k)
                .filter(|v| !v.is_empty())
                .map(PathBuf::from)
        };
        let path_dirs = std::env::var_os("PATH")
            .map(|p| std::env::split_paths(&p).collect::<Vec<_>>())
            .unwrap_or_default();
        #[cfg(windows)]
        let uninstall_entries = crate::sys_win::app_version::list_uninstall_entries()
            .into_iter()
            .map(|e| UninstallEntry {
                key_name: e.key_name,
                display_name: e.display_name,
                display_version: e.display_version,
                install_location: e.install_location,
                display_icon: e.display_icon,
                publisher: e.publisher,
            })
            .collect();
        #[cfg(not(windows))]
        let uninstall_entries = Vec::new();
        Self {
            home,
            hookup_env,
            appdata: env_path("APPDATA"),
            local_appdata: env_path("LOCALAPPDATA"),
            program_data: env_path("ProgramData"),
            program_files: env_path("ProgramFiles"),
            path_dirs,
            uninstall_entries,
            running_processes,
            pe_reader: None,
            plist_reader: None,
            is_isolated: false,
        }
    }

    pub(crate) fn read_pe(&self, path: &Path) -> Option<PeVersionMeta> {
        if let Some(reader) = self.pe_reader {
            return reader(path);
        }
        if self.is_isolated {
            return None;
        }
        #[cfg(windows)]
        {
            crate::sys_win::app_version::read_pe_version_info(path).map(|i| PeVersionMeta {
                file_version: i.file_version,
                product_version: i.product_version,
                file_description: i.file_description,
                product_name: i.product_name,
            })
        }
        #[cfg(not(windows))]
        {
            let _ = path;
            None
        }
    }

    pub(crate) fn read_plist(&self, app_bundle: &Path) -> Option<BundlePlistVersion> {
        if let Some(reader) = self.plist_reader {
            return reader(app_bundle);
        }
        if self.is_isolated {
            return None;
        }
        #[cfg(target_os = "macos")]
        {
            crate::sys_mac::app_version::read_app_bundle_version(app_bundle)
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = app_bundle;
            None
        }
    }
}

/// Safe PE version extractor enforcing Trap #1 (rejects Bun/Node/Python/Deno runtime wrappers)
/// and Trap #3 (prefers `ProductVersion` over `FileVersion` when `prefer_product` is true).
pub fn extract_safe_pe_version(meta: &PeVersionMeta, prefer_product: bool) -> Option<String> {
    if meta
        .file_description
        .as_deref()
        .is_some_and(is_runtime_wrapper_description)
    {
        return None;
    }
    let (first, second) = if prefer_product {
        (&meta.product_version, &meta.file_version)
    } else {
        (&meta.file_version, &meta.product_version)
    };
    first
        .as_deref()
        .or(second.as_deref())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(normalize_version_display)
}

fn hookup_cli_id_for_agent(agent_id: &str) -> Option<&'static str> {
    match agent_id {
        "claude_code" => Some("claude"),
        "codex" => Some("codex"),
        "hermes" => Some("hermes"),
        "openclaw" => Some("openclaw"),
        "opencode" => Some("opencode"),
        "kimi_code" => Some("kimi_code"),
        "zcode" => Some("zcode"),
        "minimax_code" => Some("minimax_code"),
        "qwen_code" => Some("qwen_code"),
        _ => None,
    }
}

fn default_channel_for(agent_id: &str, hook_installed: bool) -> &'static str {
    if hook_installed {
        return "Hook";
    }
    match agent_id {
        "codex" | "openclaw" | "kimi_code" | "qwen_code" | "gemini_cli" | "dsh" | "cline"
        | "roo_code" => "JSONL",
        "opencode" | "hermes" | "zcode" | "minimax_code" => "SQLite",
        _ => "进程",
    }
}

fn detect_hook_status(agent_id: &str, home: &Path, env: &HookupEnv) -> (bool, bool) {
    if agent_id == "antigravity" {
        let hooked =
            has_tpm_antigravity_hook(&home.join(".gemini").join("config").join("hooks.json"));
        return (true, hooked);
    }
    match HookInstallTarget::from_agent_id(agent_id) {
        Some(target) => (
            true,
            has_tpm_hook_for_target(target, &target.resolve_path(home, env)),
        ),
        None => (false, false),
    }
}

fn match_running_agents(procs: &[ScanProcessInfo]) -> HashSet<String> {
    let mut active = HashSet::new();
    if procs.is_empty() {
        return active;
    }
    let entries: Vec<&AgentCatalogEntry> = all_catalog_entries().collect();
    for p in procs {
        if is_zcode_process(&p.image_name, &p.args) {
            active.insert("zcode".to_string());
        }
        let stem = normalize_exe_name(&p.image_name);
        if stem == "mimo" {
            active.insert("mimo_code".to_string());
        }
        let sample = ProcessSample {
            pid: p.pid,
            ppid: 0,
            comm: p.image_name.clone(),
            args: p.args.clone(),
            cpu_percent: 0.0,
        };
        if let Some(hit) = match_process(&sample, &entries, &[]) {
            if !matches!(hit.agent_id.as_str(), "cline" | "roo_code") {
                active.insert(hit.agent_id);
            }
        }
    }
    active
}

fn pick_primary_version(
    agent_id: &str,
    cli_ver: Option<&(String, String)>,
    desk_ver: Option<&(String, String)>,
) -> (InstallTrack, Option<String>, Option<String>) {
    match agent_id {
        "antigravity" | "trae" | "qoder" | "cursor" | "windsurf" | "kiro" | "zcode"
        | "minimax_code" | "dsh" => {
            if let Some((v, src)) = desk_ver {
                (InstallTrack::Desktop, Some(v.clone()), Some(src.clone()))
            } else if let Some((v, src)) = cli_ver {
                (InstallTrack::Cli, Some(v.clone()), Some(src.clone()))
            } else {
                (InstallTrack::Unknown, None, None)
            }
        }
        "cline" | "roo_code" => match desk_ver.or(cli_ver) {
            Some((v, src)) => (
                InstallTrack::IdeExtension,
                Some(v.clone()),
                Some(src.clone()),
            ),
            None => (InstallTrack::Unknown, None, None),
        },
        _ => match cli_ver.or(desk_ver) {
            Some((v, src)) => (InstallTrack::Cli, Some(v.clone()), Some(src.clone())),
            None => (InstallTrack::Unknown, None, None),
        },
    }
}

/// Execute the pure in-process zero-spawn scan across Tier A, Tier B, and Tier C.
pub fn scan_installed_agents_with_ctx(ctx: &ScanContext<'_>) -> InstallScanSnapshot {
    let entries: Vec<&AgentCatalogEntry> = all_catalog_entries().collect();

    // Tier A: static config markers, Uninstall Registry (Trap #5 filtered), L1 Hook status.
    let ta = Instant::now();
    let filtered_uninstall: Vec<&UninstallEntry> = ctx
        .uninstall_entries
        .iter()
        .filter(|e| !is_excluded_ms_copilot_entry(e))
        .collect();
    let mut tier_a_installed: HashMap<&str, bool> = HashMap::with_capacity(entries.len());
    let mut hook_map: HashMap<&str, (bool, bool)> = HashMap::with_capacity(entries.len());
    for entry in &entries {
        let hookup_id = hookup_cli_id_for_agent(entry.agent_id);
        let cfg_installed =
            hookup_id.is_some_and(|cid| ctx.hookup_env.is_cli_installed(cid, &ctx.home));
        let (hook_supported, hook_installed) =
            detect_hook_status(entry.agent_id, &ctx.home, &ctx.hookup_env);
        hook_map.insert(entry.agent_id, (hook_supported, hook_installed));
        tier_a_installed.insert(entry.agent_id, cfg_installed || hook_installed);
    }
    let tier_a_us = ta.elapsed().as_micros() as u64;

    // Tier B: in-process PATH/native dirs, package.json, pyproject.toml, PE/plist (Traps #1-#4, #6).
    let tb = Instant::now();
    let search_dirs = collect_native_probe_dirs(ctx);
    type CliProbeInfo = (Option<PathBuf>, Option<(String, String)>);
    type DesktopProbeInfo = (bool, Option<PathBuf>, Option<(String, String)>);
    let mut cli_info_map: HashMap<&str, CliProbeInfo> = HashMap::with_capacity(entries.len());
    let mut desk_info_map: HashMap<&str, DesktopProbeInfo> = HashMap::with_capacity(entries.len());
    for entry in &entries {
        if matches!(entry.agent_id, "cline" | "roo_code") {
            let (found, ver) = detect_vscode_extension_info(entry.agent_id, &ctx.home);
            desk_info_map.insert(entry.agent_id, (found, None, ver));
            continue;
        }
        let (cli_bin, cli_ver) = detect_static_cli_info(entry.agent_id, ctx, &search_dirs);
        let (desk_found, desk_bin, desk_ver) =
            detect_desktop_info(entry.agent_id, ctx, &filtered_uninstall);
        cli_info_map.insert(entry.agent_id, (cli_bin, cli_ver));
        desk_info_map.insert(entry.agent_id, (desk_found, desk_bin, desk_ver));
    }
    let tier_b_us = tb.elapsed().as_micros() as u64;

    // Tier C: running process cross-check (0 spawn).
    let tc = Instant::now();
    let running_set = match_running_agents(&ctx.running_processes);
    let tier_c_us = tc.elapsed().as_micros() as u64;

    let mut agents = Vec::with_capacity(entries.len());
    let mut detected_hookup_clis = Vec::new();
    for entry in &entries {
        let (cli_bin, cli_ver) = cli_info_map
            .get(entry.agent_id)
            .cloned()
            .unwrap_or((None, None));
        let (desk_found, desk_bin, desk_ver) = desk_info_map
            .get(entry.agent_id)
            .cloned()
            .unwrap_or((false, None, None));
        let base_installed = tier_a_installed
            .get(entry.agent_id)
            .copied()
            .unwrap_or(false);
        let installed = base_installed || cli_bin.is_some() || cli_ver.is_some() || desk_found;
        let running = running_set.contains(entry.agent_id);
        let (hook_supported, hook_installed) = hook_map
            .get(entry.agent_id)
            .copied()
            .unwrap_or((false, false));
        let (primary_track, version, version_source) =
            pick_primary_version(entry.agent_id, cli_ver.as_ref(), desk_ver.as_ref());
        let binary_path = match primary_track {
            InstallTrack::Desktop => desk_bin.or(cli_bin),
            _ => cli_bin.or(desk_bin),
        };
        let hookup_cli_id = hookup_cli_id_for_agent(entry.agent_id).map(ToString::to_string);
        if (installed || running) && hookup_cli_id.is_some() {
            if let Some(ref cid) = hookup_cli_id {
                if BATCH_CLI_ORDER.contains(&cid.as_str()) && !detected_hookup_clis.contains(cid) {
                    detected_hookup_clis.push(cid.clone());
                }
            }
        }
        agents.push(InstalledAgentRecord {
            agent_id: entry.agent_id.to_string(),
            display_name: entry.label.to_string(),
            installed,
            running,
            detected_channel: default_channel_for(entry.agent_id, hook_installed).to_string(),
            primary_track,
            version,
            version_source,
            cli_version: cli_ver.map(|(v, _)| v),
            desktop_version: desk_ver.map(|(v, _)| v),
            binary_path,
            hook_installed,
            hook_supported,
            hookup_cli_id,
        });
    }

    InstallScanSnapshot {
        agents,
        detected_hookup_clis,
        spawn_count: 0,
        tier_a_us,
        tier_b_us,
        tier_c_us,
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
struct CliCacheKey {
    path: PathBuf,
    size: u64,
    mtime_secs: u64,
    mtime_nanos: u32,
}

/// Bounded `(path, size, mtime)` cache for opt-in bounded `--version` fallback probes.
#[derive(Debug, Default)]
pub struct CliVersionCache {
    entries: HashMap<CliCacheKey, Option<String>>,
}

impl CliVersionCache {
    pub fn new() -> Self {
        Self::default()
    }

    fn key_for(path: &Path) -> Option<CliCacheKey> {
        let meta = fs::metadata(path).ok()?;
        let mtime = meta.modified().ok()?.duration_since(UNIX_EPOCH).ok()?;
        Some(CliCacheKey {
            path: path.to_path_buf(),
            size: meta.len(),
            mtime_secs: mtime.as_secs(),
            mtime_nanos: mtime.subsec_nanos(),
        })
    }

    pub fn probe_cached<F>(
        &mut self,
        agent_id: &str,
        exe: &Path,
        timeout: Duration,
        runner: F,
    ) -> Option<String>
    where
        F: FnOnce(&Path, &[&str], Duration) -> Option<String>,
    {
        // Trap #2: never spawn `hermes --version` (cold-start > 2000ms).
        if agent_id.eq_ignore_ascii_case("hermes") {
            return None;
        }
        let key = Self::key_for(exe)?;
        if let Some(hit) = self.entries.get(&key) {
            return hit.clone();
        }
        let bounded = timeout.min(Duration::from_millis(2000));
        let parsed = runner(exe, &["--version"], bounded)
            .and_then(|out| extract_version_from_cli_output(&out));
        if self.entries.len() >= MAX_CLI_VERSION_CACHE_ENTRIES {
            if let Some(evict) = self.entries.keys().next().cloned() {
                self.entries.remove(&evict);
            }
        }
        self.entries.insert(key, parsed.clone());
        parsed
    }

    /// Run a bounded OS-native `--version` probe through the `(path, size, mtime)` cache.
    pub fn probe_cached_platform(
        &mut self,
        agent_id: &str,
        exe: &Path,
        timeout: Duration,
    ) -> Option<String> {
        self.probe_cached(agent_id, exe, timeout, |p, args, t| {
            #[cfg(windows)]
            {
                let out = crate::sys_win::cli_exec::run_bounded_cli(p, args, t).ok()?;
                (!out.timed_out).then_some(out.stdout)
            }
            #[cfg(target_os = "macos")]
            {
                let out = crate::sys_mac::cli_exec::run_bounded_cli(p, args, t).ok()?;
                (!out.timed_out).then_some(out.stdout)
            }
            #[cfg(not(any(windows, target_os = "macos")))]
            {
                let _ = (p, args, t);
                None
            }
        })
    }
}
