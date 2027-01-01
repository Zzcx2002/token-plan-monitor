#![forbid(unsafe_code)]

//! Pure in-process Tier A/B probe helpers for `install_scan.rs`.
//! Strictly zero subprocess spawns and zero recursive `cache\uv\` walks (Trap #2).

use std::cmp::Ordering;
use std::fs;
use std::path::{Path, PathBuf};

use crate::agent::install_scan::{extract_safe_pe_version, ScanContext, UninstallEntry};
use crate::agent::version_cmp::{
    compare_versions, normalize_version_display, parse_package_json_version,
    parse_pyproject_version, parse_version,
};
use crate::agent::version_endpoints::{OPENCODE_LEGACY_NPM_PACKAGE, OPENCODE_PRIMARY_NPM_PACKAGE};
use crate::atomic_io::{is_unsafe_path, read_file_bounded};

const MAX_META_FILE_BYTES: u64 = 256 * 1024;

fn read_text_safe(path: &Path) -> Option<String> {
    if !path.is_file() || is_unsafe_path(path) {
        return None;
    }
    let bytes = read_file_bounded(path, MAX_META_FILE_BYTES).ok()?;
    String::from_utf8(bytes).ok()
}

/// Trap #5: exclude Microsoft Windows Copilot from Uninstall Registry matching.
pub fn is_excluded_ms_copilot_entry(entry: &UninstallEntry) -> bool {
    let name_low = entry.display_name.trim().to_ascii_lowercase();
    let loc_low = entry
        .install_location
        .replace('/', "\\")
        .to_ascii_lowercase();
    let icon_low = entry.display_icon.replace('/', "\\").to_ascii_lowercase();
    let key_low = entry.key_name.to_ascii_lowercase();
    let pub_low = entry.publisher.to_ascii_lowercase();

    if loc_low.contains(r"microsoft\copilot\application")
        || icon_low.contains(r"microsoft\copilot\application")
        || key_low.contains("microsoft.copilot")
    {
        return true;
    }
    if name_low == "copilot"
        && (pub_low.contains("microsoft")
            || loc_low.contains(r"windowsapps")
            || icon_low.contains(r"windowsapps"))
    {
        return true;
    }
    false
}

pub(crate) fn collect_native_probe_dirs(ctx: &ScanContext<'_>) -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    for d in &ctx.path_dirs {
        if !d.as_os_str().is_empty() && d.is_dir() && !is_unsafe_path(d) {
            dirs.push(d.clone());
        }
    }
    let mut add = |p: PathBuf| {
        if p.is_dir() && !is_unsafe_path(&p) && !dirs.iter().any(|x| x == &p) {
            dirs.push(p);
        }
    };
    add(ctx.home.join(".mimocode").join("bin"));
    add(ctx.home.join(".qoder-cn").join("bin").join("qoderclicn"));
    add(ctx.home.join(".local").join("bin"));
    if let Some(ref la) = ctx.local_appdata {
        add(la.join("Programs").join("TraeCLI").join("bin"));
        add(la.join("Programs").join("antigravity"));
        add(la.join("agy").join("bin"));
        add(la.join("hermes").join("bin"));
    }
    if let Some(ref ad) = ctx.appdata {
        add(ad.join("npm"));
    }
    if !ctx.is_isolated {
        #[cfg(target_os = "macos")]
        {
            add(PathBuf::from("/opt/homebrew/bin"));
            add(PathBuf::from("/usr/local/bin"));
        }
    }
    dirs
}

fn find_binary_in_dirs(dirs: &[PathBuf], stems: &[&str]) -> Option<PathBuf> {
    let exts: &[&str] = if cfg!(windows) {
        &[".exe", ".cmd", ".bat", ".ps1", ""]
    } else {
        &["", ".sh"]
    };
    for dir in dirs {
        for stem in stems {
            for ext in exts {
                let cand = dir.join(format!("{stem}{ext}"));
                if cand.is_file() && !is_unsafe_path(&cand) {
                    return Some(cand);
                }
            }
        }
    }
    None
}

fn npm_package_version(ctx: &ScanContext<'_>, pkg_rel: &str) -> Option<(String, String)> {
    let mut roots = Vec::new();
    if let Some(ref ad) = ctx.appdata {
        roots.push(ad.join("npm").join("node_modules"));
    }
    if !ctx.is_isolated {
        #[cfg(target_os = "macos")]
        {
            roots.push(PathBuf::from("/opt/homebrew/lib/node_modules"));
            roots.push(PathBuf::from("/usr/local/lib/node_modules"));
        }
    }
    for root in roots {
        let pkg = root.join(pkg_rel).join("package.json");
        if let Some(text) = read_text_safe(&pkg) {
            if let Some(ver) = parse_package_json_version(&text) {
                return Some((ver, "package.json".to_string()));
            }
        }
    }
    None
}

fn highest_semver_subdir(parent: &Path) -> Option<(String, PathBuf)> {
    if !parent.is_dir() || is_unsafe_path(parent) {
        return None;
    }
    let mut best: Option<(String, PathBuf)> = None;
    for ent in fs::read_dir(parent).ok()?.flatten() {
        let name = ent.file_name().to_string_lossy().to_string();
        if parse_version(&name).is_none() {
            continue;
        }
        let norm = normalize_version_display(&name);
        let replace = match &best {
            None => true,
            Some((cur, _)) => compare_versions(cur, &norm) == Some(Ordering::Less),
        };
        if replace {
            best = Some((norm, ent.path()));
        }
    }
    best
}

fn has_gh_copilot_extension(ctx: &ScanContext<'_>) -> bool {
    let Some(ref ad) = ctx.appdata else {
        return false;
    };
    let ext_dir = ad.join("GitHub CLI").join("extensions");
    if !ext_dir.is_dir() || is_unsafe_path(&ext_dir) {
        return false;
    }
    fs::read_dir(ext_dir).ok().is_some_and(|it| {
        it.flatten().any(|e| {
            e.file_name()
                .to_string_lossy()
                .to_ascii_lowercase()
                .contains("copilot")
        })
    })
}

fn pe_cli_version(ctx: &ScanContext<'_>, bin: &Path) -> Option<(String, String)> {
    let ext = bin.extension().and_then(|e| e.to_str());
    let is_exe = ext.is_some_and(|e| e.eq_ignore_ascii_case("exe"));
    let allow_injected = ctx.pe_reader.is_some() && ext.is_none();
    if !is_exe && !allow_injected {
        return None;
    }
    let meta = ctx.read_pe(bin)?;
    let ver = extract_safe_pe_version(&meta, false)?;
    Some((ver, "pe_file_version".to_string()))
}

pub(crate) fn detect_static_cli_info(
    agent_id: &str,
    ctx: &ScanContext<'_>,
    dirs: &[PathBuf],
) -> (Option<PathBuf>, Option<(String, String)>) {
    match agent_id {
        "claude_code" => {
            let bin = find_binary_in_dirs(dirs, &["claude", "claude-code"]);
            let ver = bin
                .as_deref()
                .and_then(|p| pe_cli_version(ctx, p))
                .or_else(|| npm_package_version(ctx, "@anthropic-ai/claude-code"));
            (bin, ver)
        }
        "codex" => {
            let bin = find_binary_in_dirs(dirs, &["codex"]);
            let ver = npm_package_version(ctx, "@openai/codex")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "openclaw" => {
            let bin = find_binary_in_dirs(dirs, &["openclaw"]);
            let ver = npm_package_version(ctx, "openclaw")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "opencode" => {
            let bin = find_binary_in_dirs(dirs, &["opencode"]);
            let ver = npm_package_version(ctx, OPENCODE_PRIMARY_NPM_PACKAGE)
                .or_else(|| npm_package_version(ctx, OPENCODE_LEGACY_NPM_PACKAGE))
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "hermes" => {
            // Trap #2: read pyproject.toml directly; NEVER walk cache\uv\ or spawn --version.
            let bin = find_binary_in_dirs(dirs, &["hermes", "hermes-agent"]);
            let mut cands = vec![ctx
                .home
                .join(".hermes")
                .join("hermes-agent")
                .join("pyproject.toml")];
            if let Some(ref la) = ctx.local_appdata {
                cands.insert(
                    0,
                    la.join("hermes")
                        .join("hermes-agent")
                        .join("pyproject.toml"),
                );
            }
            let ver = cands.iter().find_map(|p| {
                let text = read_text_safe(p)?;
                parse_pyproject_version(&text).map(|v| (v, "pyproject.toml".to_string()))
            });
            (bin, ver)
        }
        "antigravity" => {
            let mut agy_dirs: Vec<PathBuf> = ctx
                .local_appdata
                .iter()
                .map(|la| la.join("agy").join("bin"))
                .chain(ctx.path_dirs.iter().cloned())
                .collect();
            agy_dirs.push(ctx.home.join(".local").join("bin"));
            #[cfg(target_os = "macos")]
            if !ctx.is_isolated {
                agy_dirs.push(PathBuf::from("/opt/homebrew/bin"));
                agy_dirs.push(PathBuf::from("/usr/local/bin"));
            }
            let bin = find_binary_in_dirs(&agy_dirs, &["agy"]);
            // Trap #1 / #4: agy PE version is often empty; keep separate from Desktop track.
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        "mimo_code" => {
            let bin = find_binary_in_dirs(dirs, &["mimo", "mimocode"]);
            // Trap #1: mimo.exe embeds Bun; extract_safe_pe_version rejects runtime descriptions.
            let ver = bin
                .as_deref()
                .and_then(|p| pe_cli_version(ctx, p))
                .or_else(|| npm_package_version(ctx, "@mimo-ai/cli"));
            (bin, ver)
        }
        "qoder" => {
            let bin = find_binary_in_dirs(dirs, &["qoderclicn", "qodercli"]);
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        "trae" => {
            // Prefer native traex.exe PE over trae-cli.cmd wrapper.
            let bin = find_binary_in_dirs(dirs, &["traex", "trae-cli"]);
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        "qwen_code" => {
            let bin = find_binary_in_dirs(dirs, &["qwen", "qwen-code"]);
            let ver = npm_package_version(ctx, "@qwen-code/qwen-code")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "gemini_cli" => {
            let bin = find_binary_in_dirs(dirs, &["gemini"]);
            let ver = npm_package_version(ctx, "@google/gemini-cli")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "kimi_code" => {
            let native_root = ctx
                .local_appdata
                .as_ref()
                .map(|la| la.join("kimi-code").join("native"));
            let native_best = native_root.as_deref().and_then(highest_semver_subdir);
            let bin = find_binary_in_dirs(dirs, &["kimi", "kimi-code"])
                .or_else(|| native_best.as_ref().map(|(_, p)| p.clone()));
            let ver = native_best
                .map(|(v, _)| (v, "native_dir".to_string()))
                .or_else(|| npm_package_version(ctx, "@moonshot-ai/kimi-code"));
            (bin, ver)
        }
        "minimax_code" => {
            let bin = find_binary_in_dirs(dirs, &["mcode"]);
            let ver = npm_package_version(ctx, "@minimax-ai/code")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "dsh" => {
            let bin = find_binary_in_dirs(dirs, &["dsh"]);
            let ver = npm_package_version(ctx, "@deepseek-ai/dsh")
                .or_else(|| bin.as_deref().and_then(|p| pe_cli_version(ctx, p)));
            (bin, ver)
        }
        "copilot_cli" => {
            // Trap #5: bare `gh.exe` does NOT count as GitHub Copilot CLI without extension dir.
            let standalone = find_binary_in_dirs(dirs, &["copilot"]);
            let npm_ver = npm_package_version(ctx, "@github/copilot");
            let ext_hit = has_gh_copilot_extension(ctx);
            let bin = standalone.or_else(|| {
                if ext_hit {
                    find_binary_in_dirs(dirs, &["gh"])
                } else {
                    None
                }
            });
            let ver = npm_ver.or_else(|| {
                if ext_hit {
                    None
                } else {
                    bin.as_deref().and_then(|p| pe_cli_version(ctx, p))
                }
            });
            (bin, ver)
        }
        "zcode" => {
            let bin = find_binary_in_dirs(dirs, &["zcode"]);
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        "cursor" => {
            let bin = find_binary_in_dirs(dirs, &["cursor-agent"]);
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        "kiro" => {
            let bin = find_binary_in_dirs(dirs, &["kiro-cli"]);
            let ver = bin.as_deref().and_then(|p| pe_cli_version(ctx, p));
            (bin, ver)
        }
        _ => (None, None),
    }
}

struct DesktopSpec {
    reg_keywords: &'static [&'static str],
    win_candidates: &'static [(&'static str, &'static str)],
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    mac_bundles: &'static [&'static str],
}

fn desktop_spec(agent_id: &str) -> Option<DesktopSpec> {
    match agent_id {
        "antigravity" => Some(DesktopSpec {
            reg_keywords: &["antigravity"],
            win_candidates: &[("local", r"Programs\antigravity\Antigravity.exe")],
            mac_bundles: &["Antigravity.app"],
        }),
        "trae" => Some(DesktopSpec {
            reg_keywords: &["trae cn", "trae"],
            win_candidates: &[
                ("pdata", r"Trae CN\Trae CN.exe"),
                ("local", r"Programs\Trae\Trae.exe"),
            ],
            mac_bundles: &["Trae.app", "Trae CN.app"],
        }),
        "qoder" => Some(DesktopSpec {
            reg_keywords: &["qoder"],
            win_candidates: &[("local", r"Programs\Qoder\Qoder.exe")],
            mac_bundles: &["Qoder.app"],
        }),
        "cursor" => Some(DesktopSpec {
            reg_keywords: &["cursor"],
            win_candidates: &[("local", r"Programs\cursor\Cursor.exe")],
            mac_bundles: &["Cursor.app"],
        }),
        "windsurf" => Some(DesktopSpec {
            reg_keywords: &["windsurf"],
            win_candidates: &[("local", r"Programs\Windsurf\Windsurf.exe")],
            mac_bundles: &["Windsurf.app"],
        }),
        "kiro" => Some(DesktopSpec {
            reg_keywords: &["kiro"],
            win_candidates: &[("local", r"Programs\Kiro\Kiro.exe")],
            mac_bundles: &["Kiro.app"],
        }),
        "zcode" => Some(DesktopSpec {
            reg_keywords: &["zcode"],
            win_candidates: &[
                ("pf", r"ZCode\ZCode.exe"),
                ("local", r"Programs\ZCode\ZCode.exe"),
            ],
            mac_bundles: &["ZCode.app"],
        }),
        "minimax_code" => Some(DesktopSpec {
            reg_keywords: &["minimax code", "minimax agent"],
            win_candidates: &[
                ("pf", r"MiniMax Code\MiniMax Code.exe"),
                ("local", r"Programs\MiniMax Code\MiniMax Code.exe"),
            ],
            mac_bundles: &["MiniMax Code.app"],
        }),
        "dsh" => Some(DesktopSpec {
            reg_keywords: &["deepseek harness"],
            win_candidates: &[
                ("pf", r"deepseekHarness\DeepSeek Harness.exe"),
                ("local", r"Programs\deepseekHarness\DeepSeek Harness.exe"),
            ],
            mac_bundles: &["DeepSeek Harness.app"],
        }),
        _ => None,
    }
}

fn find_uninstall_match<'a>(
    entries: &[&'a UninstallEntry],
    keywords: &[&str],
) -> Option<&'a UninstallEntry> {
    entries.iter().copied().find(|e| {
        let name = e.display_name.trim().to_ascii_lowercase();
        keywords
            .iter()
            .any(|kw| name == *kw || name.starts_with(kw))
    })
}

/// Trap #3 priority: DisplayVersion -> resources/app/package.json -> Info.plist -> PE ProductVersion -> PE FileVersion.
pub(crate) fn detect_desktop_info(
    agent_id: &str,
    ctx: &ScanContext<'_>,
    uninstall: &[&UninstallEntry],
) -> (bool, Option<PathBuf>, Option<(String, String)>) {
    let Some(spec) = desktop_spec(agent_id) else {
        return (false, None, None);
    };
    let reg_hit = find_uninstall_match(uninstall, spec.reg_keywords);
    let mut bin_path: Option<PathBuf> = None;
    for &(root_kind, rel) in spec.win_candidates {
        let base = match root_kind {
            "local" => ctx.local_appdata.as_ref(),
            "pdata" => ctx.program_data.as_ref(),
            "pf" => ctx.program_files.as_ref(),
            _ => None,
        };
        if let Some(b) = base {
            let cand = b.join(rel.replace('\\', std::path::MAIN_SEPARATOR_STR));
            if cand.is_file() && !is_unsafe_path(&cand) {
                bin_path = Some(cand);
                break;
            }
        }
    }
    #[cfg(target_os = "macos")]
    if bin_path.is_none() {
        let mut bases = vec![ctx.home.join("Applications")];
        if !ctx.is_isolated {
            bases.insert(0, PathBuf::from("/Applications"));
        }
        for bundle in spec.mac_bundles {
            for base in &bases {
                let app = base.join(bundle);
                if app.is_dir() && !is_unsafe_path(&app) {
                    bin_path = Some(app);
                    break;
                }
            }
            if bin_path.is_some() {
                break;
            }
        }
    }

    let reg_ver = reg_hit
        .map(|e| e.display_version.trim())
        .filter(|s| !s.is_empty() && parse_version(s).is_some())
        .map(|s| (normalize_version_display(s), "uninstall_reg".to_string()));
    let pkg_ver = bin_path
        .as_deref()
        .and_then(|p| p.parent())
        .map(|d| d.join("resources").join("app").join("package.json"))
        .and_then(|p| read_text_safe(&p))
        .and_then(|t| parse_package_json_version(&t))
        .map(|v| (v, "app_package_json".to_string()));
    let plist_ver = bin_path
        .as_deref()
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("app"))
        .and_then(|p| ctx.read_plist(p))
        .and_then(|pl| pl.short_version.or(pl.bundle_version))
        .map(|v| (v, "info_plist".to_string()));
    let pe_ver = bin_path
        .as_deref()
        .and_then(|p| ctx.read_pe(p))
        .and_then(|meta| extract_safe_pe_version(&meta, true))
        .map(|v| (v, "pe_product_version".to_string()));

    let version = reg_ver.or(pkg_ver).or(plist_ver).or(pe_ver);
    let found = reg_hit.is_some() || bin_path.is_some() || version.is_some();
    (found, bin_path, version)
}

pub(crate) fn detect_vscode_extension_info(
    agent_id: &str,
    ctx: &ScanContext<'_>,
) -> (bool, Option<(String, String)>) {
    let prefix = match agent_id {
        "cline" => "saoudrizwan.claude-dev-",
        "roo_code" => "rooveterinaryinc.roo-cline-",
        _ => return (false, None),
    };
    let ext_root = ctx.home.join(".vscode").join("extensions");
    let mut best: Option<String> = None;
    if ext_root.is_dir() && !is_unsafe_path(&ext_root) {
        if let Ok(iter) = fs::read_dir(&ext_root) {
            for ent in iter.flatten() {
                let name = ent.file_name().to_string_lossy().to_ascii_lowercase();
                if let Some(rest) = name.strip_prefix(prefix) {
                    let ver_str = rest.split('-').next().unwrap_or(rest);
                    if parse_version(ver_str).is_some() {
                        let norm = normalize_version_display(ver_str);
                        let replace = best
                            .as_deref()
                            .is_none_or(|cur| compare_versions(cur, &norm) == Some(Ordering::Less));
                        if replace {
                            best = Some(norm);
                        }
                    }
                }
            }
        }
    }
    let storage_id = match agent_id {
        "cline" => "saoudrizwan.claude-dev",
        "roo_code" => "rooveterinaryinc.roo-cline",
        _ => "",
    };
    #[cfg(windows)]
    let global_storage_root = ctx
        .appdata
        .as_deref()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| ctx.home.join("AppData").join("Roaming"))
        .join("Code")
        .join("User")
        .join("globalStorage");
    #[cfg(target_os = "macos")]
    let global_storage_root = ctx
        .home
        .join("Library")
        .join("Application Support")
        .join("Code")
        .join("User")
        .join("globalStorage");
    #[cfg(not(any(windows, target_os = "macos")))]
    let global_storage_root = std::env::var_os("XDG_CONFIG_HOME")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| ctx.home.join(".config"))
        .join("Code")
        .join("User")
        .join("globalStorage");
    let storage_path = global_storage_root.join(storage_id);
    let storage_hit = !is_unsafe_path(&storage_path) && storage_path.exists();
    let found = best.is_some() || storage_hit;
    (found, best.map(|v| (v, "vscode_extension".to_string())))
}
