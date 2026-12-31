use std::fs;
use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use crate::agent::install_scan::{
    extract_safe_pe_version, scan_installed_agents_with_ctx, CliVersionCache, InstallTrack,
    PeVersionMeta, ScanContext, ScanProcessInfo, UninstallEntry,
};
use crate::agent::install_scan_probes::is_excluded_ms_copilot_entry;
use crate::agent::version_cmp::{compare_versions, is_newer_version};

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Result<Self, io::Error> {
        let p = std::env::temp_dir().join(format!(
            "tpm-install-scan-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&p)?;
        Ok(Self(p))
    }
}
impl Drop for TmpDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn find_agent<'a>(
    snap: &'a crate::agent::install_scan::InstallScanSnapshot,
    id: &str,
) -> Option<&'a crate::agent::install_scan::InstalledAgentRecord> {
    snap.agents.iter().find(|a| a.agent_id == id)
}

fn os_cli_bin_name(stem: &str) -> String {
    if cfg!(windows) {
        format!("{stem}.exe")
    } else {
        stem.to_string()
    }
}

#[test]
fn routine_scan_covers_21_agents_with_zero_spawns() -> TestResult {
    let dir = TmpDir::new("zero-spawn")?;
    let ctx = ScanContext::empty(dir.0.clone());
    let snap = scan_installed_agents_with_ctx(&ctx);
    assert_eq!(snap.agents.len(), 21);
    assert_eq!(snap.spawn_count, 0);
    assert!(snap.detected_hookup_clis.is_empty());
    Ok(())
}

#[test]
fn trap1_mimo_bun_pe_rejected_and_uses_cached_cli_fallback() -> TestResult {
    for desc in ["Bun", "Node.js", "Python", "Deno"] {
        let meta = PeVersionMeta {
            file_version: Some("1.3.14".to_string()),
            product_version: Some("1.3.14".to_string()),
            file_description: Some(desc.to_string()),
            product_name: Some(desc.to_string()),
        };
        assert_eq!(
            extract_safe_pe_version(&meta, false),
            None,
            "runtime host {desc} must reject PE FileVersion"
        );
    }

    let dir = TmpDir::new("trap1")?;
    let mimo_dir = dir.0.join(".mimocode").join("bin");
    fs::create_dir_all(&mimo_dir)?;
    let mimo_name = os_cli_bin_name("mimo");
    let mimo_exe = mimo_dir.join(&mimo_name);
    fs::write(&mimo_exe, b"MZ-dummy")?;

    let pe_reads = AtomicUsize::new(0);
    let pe_reader = |p: &std::path::Path| {
        p.file_name()
            .and_then(|n| n.to_str())
            .filter(|n| n.eq_ignore_ascii_case(&mimo_name))
            .map(|_| {
                pe_reads.fetch_add(1, Ordering::Relaxed);
                PeVersionMeta {
                    file_version: Some("1.3.14".to_string()),
                    product_version: Some("1.3.14".to_string()),
                    file_description: Some("Bun".to_string()),
                    product_name: Some("Bun".to_string()),
                }
            })
    };
    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.pe_reader = Some(&pe_reader);
    ctx.running_processes = vec![ScanProcessInfo {
        pid: 42,
        image_name: mimo_name.clone(),
        args: mimo_name.clone(),
    }];
    let snap = scan_installed_agents_with_ctx(&ctx);
    let mimo = find_agent(&snap, "mimo_code").ok_or("missing mimo_code")?;
    assert!(mimo.installed && mimo.running);
    assert_eq!(mimo.binary_path.as_deref(), Some(mimo_exe.as_path()));
    assert_eq!(pe_reads.load(Ordering::Relaxed), 1);
    assert_eq!(mimo.version, None, "must not report Bun 1.3.14");
    assert_eq!(snap.spawn_count, 0);

    // Cached --version fallback probes once, caches on identical (path, size, mtime), re-probes on change.
    let spawns = AtomicUsize::new(0);
    let mut cache = CliVersionCache::new();
    let v1 = cache.probe_cached("mimo_code", &mimo_exe, Duration::from_secs(2), |_, _, _| {
        spawns.fetch_add(1, Ordering::Relaxed);
        Some("0.1.18\n".to_string())
    });
    let v2 = cache.probe_cached("mimo_code", &mimo_exe, Duration::from_secs(2), |_, _, _| {
        spawns.fetch_add(1, Ordering::Relaxed);
        Some("9.9.9\n".to_string())
    });
    assert_eq!(v1.as_deref(), Some("0.1.18"));
    assert_eq!(v2.as_deref(), Some("0.1.18"));
    assert_eq!(spawns.load(Ordering::Relaxed), 1);

    fs::write(&mimo_exe, b"MZ-dummy-updated-size")?;
    let v3 = cache.probe_cached("mimo_code", &mimo_exe, Duration::from_secs(2), |_, _, _| {
        spawns.fetch_add(1, Ordering::Relaxed);
        Some("0.1.19\n".to_string())
    });
    assert_eq!(v3.as_deref(), Some("0.1.19"));
    assert_eq!(spawns.load(Ordering::Relaxed), 2);
    Ok(())
}

#[test]
fn trap2_hermes_reads_pyproject_never_spawns_or_walks_uv_cache() -> TestResult {
    let dir = TmpDir::new("trap2")?;
    let la = dir.0.join("local");
    let hermes_repo = la.join("hermes").join("hermes-agent");
    let uv_decoy = la
        .join("hermes")
        .join("cache")
        .join("uv")
        .join("winrt_windows_services_store-3.2.1");
    fs::create_dir_all(&hermes_repo)?;
    fs::create_dir_all(&uv_decoy)?;
    fs::write(
        hermes_repo.join("pyproject.toml"),
        "[project]\nname = \"hermes-agent\"\nversion = \"1.0.6\"\n",
    )?;
    fs::write(uv_decoy.join("METADATA"), "Version: 3.2.1\n")?;

    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.local_appdata = Some(la);
    let snap = scan_installed_agents_with_ctx(&ctx);
    let hermes = find_agent(&snap, "hermes").ok_or("missing hermes")?;
    assert!(hermes.installed);
    assert_eq!(hermes.version.as_deref(), Some("1.0.6"));
    assert_eq!(hermes.version_source.as_deref(), Some("pyproject.toml"));
    assert_eq!(snap.spawn_count, 0);

    // Hard-refuse spawning hermes --version even in fallback cache.
    let mut cache = CliVersionCache::new();
    let called = AtomicUsize::new(0);
    let res = cache.probe_cached(
        "hermes",
        &hermes_repo.join("pyproject.toml"),
        Duration::from_secs(2),
        |_, _, _| {
            called.fetch_add(1, Ordering::Relaxed);
            Some("9.9.9".to_string())
        },
    );
    assert_eq!(res, None);
    assert_eq!(called.load(Ordering::Relaxed), 0);
    Ok(())
}

#[test]
fn trap3_trae_cn_prefers_display_package_product_over_file_version() -> TestResult {
    let dir = TmpDir::new("trap3")?;
    let pdata = dir.0.join("pdata");
    let app_dir = pdata.join("Trae CN");
    fs::create_dir_all(app_dir.join("resources").join("app"))?;
    let exe = app_dir.join("Trae CN.exe");
    fs::write(&exe, b"MZ-trae")?;
    let pe_reader = |_: &std::path::Path| {
        Some(PeVersionMeta {
            file_version: Some("2.3.27641".to_string()),
            product_version: Some("3.3.58".to_string()),
            file_description: Some("Trae CN".to_string()),
            product_name: Some("Trae CN".to_string()),
        })
    };

    // Priority 1: PE ProductVersion beats FileVersion when DisplayVersion & package.json absent.
    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.program_data = Some(pdata.clone());
    ctx.pe_reader = Some(&pe_reader);
    let snap = scan_installed_agents_with_ctx(&ctx);
    let trae = find_agent(&snap, "trae").ok_or("missing trae")?;
    assert_eq!(trae.desktop_version.as_deref(), Some("3.3.58"));
    assert_eq!(trae.version_source.as_deref(), Some("pe_product_version"));

    // Priority 2: resources/app/package.json overrides PE.
    fs::write(
        app_dir.join("resources").join("app").join("package.json"),
        r#"{"version":"3.3.59"}"#,
    )?;
    let snap2 = scan_installed_agents_with_ctx(&ctx);
    let trae2 = find_agent(&snap2, "trae").ok_or("missing trae")?;
    assert_eq!(trae2.desktop_version.as_deref(), Some("3.3.59"));
    assert_eq!(trae2.version_source.as_deref(), Some("app_package_json"));

    // Priority 3: Uninstall DisplayVersion overrides package.json and PE.
    ctx.uninstall_entries.push(UninstallEntry {
        key_name: "Trae CN".to_string(),
        display_name: "Trae CN".to_string(),
        display_version: "3.3.60".to_string(),
        install_location: app_dir.display().to_string(),
        display_icon: exe.display().to_string(),
        publisher: "ByteDance".to_string(),
    });
    let snap3 = scan_installed_agents_with_ctx(&ctx);
    let trae3 = find_agent(&snap3, "trae").ok_or("missing trae")?;
    assert_eq!(trae3.desktop_version.as_deref(), Some("3.3.60"));
    assert_eq!(trae3.version_source.as_deref(), Some("uninstall_reg"));
    Ok(())
}

#[test]
fn trap4_cli_and_desktop_tracks_strictly_isolated() -> TestResult {
    let dir = TmpDir::new("trap4")?;
    let ad = dir.0.join("appdata");
    fs::create_dir_all(
        ad.join("npm")
            .join("node_modules")
            .join("@minimax-ai")
            .join("code"),
    )?;
    fs::create_dir_all(
        ad.join("npm")
            .join("node_modules")
            .join("@deepseek-ai")
            .join("dsh"),
    )?;
    fs::write(
        ad.join("npm")
            .join("node_modules")
            .join("@minimax-ai")
            .join("code")
            .join("package.json"),
        r#"{"version":"0.2.0"}"#,
    )?;
    fs::write(
        ad.join("npm")
            .join("node_modules")
            .join("@deepseek-ai")
            .join("dsh")
            .join("package.json"),
        r#"{"version":"0.4.0"}"#,
    )?;

    let agy_name = os_cli_bin_name("agy");
    let traex_name = os_cli_bin_name("traex");
    let pe_reader = |p: &std::path::Path| {
        let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if name == agy_name {
            Some(PeVersionMeta {
                file_version: Some("1.6.6".to_string()),
                ..Default::default()
            })
        } else if name == traex_name {
            Some(PeVersionMeta {
                file_version: Some("0.223.0".to_string()),
                ..Default::default()
            })
        } else {
            match name {
                "Antigravity.exe" => Some(PeVersionMeta {
                    product_version: Some("2.43.1".to_string()),
                    file_version: Some("2.43.1".to_string()),
                    ..Default::default()
                }),
                "Trae CN.exe" => Some(PeVersionMeta {
                    product_version: Some("3.3.58".to_string()),
                    file_version: Some("2.3.27641".to_string()),
                    ..Default::default()
                }),
                "MiniMax Code.exe" => Some(PeVersionMeta {
                    product_version: Some("3.1.29".to_string()),
                    ..Default::default()
                }),
                "DeepSeek Harness.exe" => Some(PeVersionMeta {
                    product_version: Some("0.3.0-rc.1".to_string()),
                    ..Default::default()
                }),
                _ => None,
            }
        }
    };

    #[cfg(target_os = "macos")]
    let plist_reader = |p: &std::path::Path| {
        let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
        let short = match name {
            "Antigravity.app" => "2.43.1",
            "Trae CN.app" => "3.3.58",
            "MiniMax Code.app" => "3.1.29",
            "DeepSeek Harness.app" => "0.3.0-rc.1",
            _ => return None,
        };
        Some(crate::agent::version_cmp::BundlePlistVersion {
            short_version: Some(short.to_string()),
            ..Default::default()
        })
    };

    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.appdata = Some(ad);
    ctx.pe_reader = Some(&pe_reader);

    #[cfg(target_os = "macos")]
    {
        let apps = dir.0.join("Applications");
        for bundle in [
            "Antigravity.app",
            "Trae CN.app",
            "MiniMax Code.app",
            "DeepSeek Harness.app",
        ] {
            fs::create_dir_all(apps.join(bundle))?;
        }
        let local_bin = dir.0.join(".local").join("bin");
        fs::create_dir_all(&local_bin)?;
        fs::write(local_bin.join(&agy_name), b"macho")?;
        fs::write(local_bin.join(&traex_name), b"macho")?;
        ctx.plist_reader = Some(&plist_reader);
    }

    #[cfg(not(target_os = "macos"))]
    {
        let la = dir.0.join("local");
        let pdata = dir.0.join("pdata");
        let pf = dir.0.join("pf");
        fs::create_dir_all(la.join("Programs").join("antigravity"))?;
        fs::create_dir_all(la.join("agy").join("bin"))?;
        fs::create_dir_all(pdata.join("Trae CN"))?;
        fs::create_dir_all(la.join("Programs").join("TraeCLI").join("bin"))?;
        fs::create_dir_all(pf.join("MiniMax Code"))?;
        fs::create_dir_all(pf.join("deepseekHarness"))?;

        fs::write(
            la.join("Programs")
                .join("antigravity")
                .join("Antigravity.exe"),
            b"MZ",
        )?;
        fs::write(la.join("agy").join("bin").join(&agy_name), b"MZ")?;
        fs::write(pdata.join("Trae CN").join("Trae CN.exe"), b"MZ")?;
        fs::write(
            la.join("Programs")
                .join("TraeCLI")
                .join("bin")
                .join(&traex_name),
            b"MZ",
        )?;
        fs::write(pf.join("MiniMax Code").join("MiniMax Code.exe"), b"MZ")?;
        fs::write(
            pf.join("deepseekHarness").join("DeepSeek Harness.exe"),
            b"MZ",
        )?;

        ctx.local_appdata = Some(la);
        ctx.program_data = Some(pdata);
        ctx.program_files = Some(pf);
    }

    let snap = scan_installed_agents_with_ctx(&ctx);
    let ag = find_agent(&snap, "antigravity").ok_or("missing antigravity")?;
    assert_eq!(ag.desktop_version.as_deref(), Some("2.43.1"));
    assert_eq!(ag.cli_version.as_deref(), Some("1.6.6"));
    assert_eq!(ag.primary_track, InstallTrack::Desktop);

    let tr = find_agent(&snap, "trae").ok_or("missing trae")?;
    assert_eq!(tr.desktop_version.as_deref(), Some("3.3.58"));
    assert_eq!(tr.cli_version.as_deref(), Some("0.223.0"));

    let mm = find_agent(&snap, "minimax_code").ok_or("missing minimax_code")?;
    assert_eq!(mm.desktop_version.as_deref(), Some("3.1.29"));
    assert_eq!(mm.cli_version.as_deref(), Some("0.2.0"));

    let dsh = find_agent(&snap, "dsh").ok_or("missing dsh")?;
    assert_eq!(dsh.desktop_version.as_deref(), Some("0.3.0-rc.1"));
    assert_eq!(dsh.cli_version.as_deref(), Some("0.4.0"));
    Ok(())
}

#[test]
fn trap5_excludes_ms_windows_copilot_and_bare_gh() -> TestResult {
    let ms_copilot = UninstallEntry {
        key_name: "Microsoft.Copilot".to_string(),
        display_name: "Copilot".to_string(),
        display_version: "159.0.4402.78".to_string(),
        install_location: r"C:\Program Files (x86)\Microsoft\Copilot\Application".to_string(),
        display_icon: r"C:\Program Files (x86)\Microsoft\Copilot\Application\copilot.exe"
            .to_string(),
        publisher: "Microsoft Corporation".to_string(),
    };
    assert!(is_excluded_ms_copilot_entry(&ms_copilot));

    let dir = TmpDir::new("trap5")?;
    let gh_dir = dir.0.join("ghbin");
    fs::create_dir_all(&gh_dir)?;
    fs::write(gh_dir.join(os_cli_bin_name("gh")), b"MZ")?;

    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.path_dirs = vec![gh_dir];
    ctx.uninstall_entries = vec![ms_copilot];
    let snap = scan_installed_agents_with_ctx(&ctx);
    let copilot = find_agent(&snap, "copilot_cli").ok_or("missing copilot_cli")?;
    assert!(!copilot.installed);
    assert_eq!(copilot.version, None);
    Ok(())
}

#[test]
fn trap6_four_part_calver_prerelease_and_highest_semver_selection() -> TestResult {
    assert_eq!(
        compare_versions("2.1.356.0", "2.1.356"),
        Some(std::cmp::Ordering::Equal)
    );
    assert!(is_newer_version("2026.4.22", "2026.10.1"));
    assert!(is_newer_version("0.3.0-rc.1", "0.3.0-rc.2"));
    assert!(is_newer_version("0.3.0-rc.2", "0.3.0"));

    let dir = TmpDir::new("trap6")?;
    let la = dir.0.join("local");
    fs::create_dir_all(la.join("kimi-code").join("native").join("2.11.0"))?;
    fs::create_dir_all(la.join("kimi-code").join("native").join("2.11.1"))?;
    fs::create_dir_all(
        dir.0
            .join(".vscode")
            .join("extensions")
            .join("saoudrizwan.claude-dev-3.1.0"),
    )?;
    fs::create_dir_all(
        dir.0
            .join(".vscode")
            .join("extensions")
            .join("saoudrizwan.claude-dev-3.2.5"),
    )?;
    fs::create_dir_all(
        dir.0
            .join(".vscode")
            .join("extensions")
            .join("rooveterinaryinc.roo-cline-3.9.1"),
    )?;

    let mut ctx = ScanContext::empty(dir.0.clone());
    ctx.local_appdata = Some(la);
    ctx.running_processes = vec![ScanProcessInfo {
        pid: 999,
        image_name: "Code.exe".to_string(),
        args: "Code.exe".to_string(),
    }];
    let snap = scan_installed_agents_with_ctx(&ctx);
    let kimi = find_agent(&snap, "kimi_code").ok_or("missing kimi_code")?;
    assert_eq!(kimi.version.as_deref(), Some("2.11.1"));

    let cline = find_agent(&snap, "cline").ok_or("missing cline")?;
    assert!(cline.installed && !cline.running);
    assert_eq!(cline.version.as_deref(), Some("3.2.5"));
    assert_eq!(cline.primary_track, InstallTrack::IdeExtension);

    let roo = find_agent(&snap, "roo_code").ok_or("missing roo_code")?;
    assert!(roo.installed && !roo.running);
    assert_eq!(roo.version.as_deref(), Some("3.9.1"));
    Ok(())
}

#[test]
fn antigravity_detected_never_marks_hook_supported_while_preserving_readonly_hook_status(
) -> TestResult {
    let dir = TmpDir::new("agy-hook")?;
    let home = dir.0.join("home");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(home.join(".gemini").join("config"))?;
    let mut ctx = ScanContext::empty(home.clone());
    let snap1 = scan_installed_agents_with_ctx(&ctx);
    let ag1 = find_agent(&snap1, "antigravity").ok_or("missing antigravity")?;
    let cc1 = find_agent(&snap1, "claude_code").ok_or("missing claude_code")?;
    assert!(!ag1.hook_supported);
    assert!(!ag1.hook_installed);
    assert!(cc1.hook_supported);

    fs::write(
        home.join(".gemini").join("config").join("hooks.json"),
        r#"{"hooks":{"UserPromptSubmit":[{"hooks":[{"command":"TokenPlanMonitor.exe agent-hook --agent antigravity"}]}]}}"#,
    )?;
    ctx.home = home;
    let snap2 = scan_installed_agents_with_ctx(&ctx);
    let ag2 = find_agent(&snap2, "antigravity").ok_or("missing antigravity")?;
    assert!(!ag2.hook_supported);
    assert!(ag2.hook_installed);
    assert_eq!(ag2.detected_channel, "Hook");
    Ok(())
}

#[test]
fn vscode_extension_detects_os_global_storage_fallback() -> TestResult {
    let dir = TmpDir::new("vscode-gs")?;
    let home = dir.0.join("home");
    #[cfg(windows)]
    let (ctx, gs_root) = {
        let mut ctx = ScanContext::empty(home);
        let appdata = dir.0.join("appdata");
        ctx.appdata = Some(appdata.clone());
        (ctx, appdata.join("Code").join("User").join("globalStorage"))
    };
    #[cfg(target_os = "macos")]
    let (ctx, gs_root) = (
        ScanContext::empty(home.clone()),
        home.join("Library")
            .join("Application Support")
            .join("Code")
            .join("User")
            .join("globalStorage"),
    );
    #[cfg(not(any(windows, target_os = "macos")))]
    let (ctx, gs_root) = (
        ScanContext::empty(home.clone()),
        home.join(".config")
            .join("Code")
            .join("User")
            .join("globalStorage"),
    );
    fs::create_dir_all(gs_root.join("saoudrizwan.claude-dev"))?;

    let snap = scan_installed_agents_with_ctx(&ctx);
    let cline = find_agent(&snap, "cline").ok_or("missing cline")?;
    assert!(cline.installed);
    Ok(())
}
