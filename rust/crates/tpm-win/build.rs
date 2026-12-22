#![forbid(unsafe_code)]

//! Build script embedding `assets/TokenPlanMonitor.manifest` (PerMonitorV2) and `assets/app.ico`
//! into `tpm-win.exe` via Windows SDK `rc.exe`.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn main() {
    let target_os = env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os != "windows" {
        return;
    }

    let manifest_dir = match env::var_os("CARGO_MANIFEST_DIR") {
        Some(dir) => PathBuf::from(dir),
        None => return,
    };
    let repo_root = match manifest_dir
        .parent()
        .and_then(Path::parent)
        .and_then(Path::parent)
    {
        Some(root) => root.to_path_buf(),
        None => return,
    };
    let assets_dir = repo_root.join("assets");
    let manifest_path = assets_dir.join("TokenPlanMonitor.manifest");
    let icon_path = assets_dir.join("app.ico");

    println!("cargo:rerun-if-changed={}", manifest_path.display());
    println!("cargo:rerun-if-changed={}", icon_path.display());

    if !manifest_path.is_file() || !icon_path.is_file() {
        println!("cargo:warning=assets manifest or icon missing; skipping resource embedding");
        return;
    }

    let Some(rc_exe) = find_rc_exe() else {
        println!("cargo:warning=rc.exe not found; skipping manifest/icon embedding");
        return;
    };

    let out_dir = match env::var_os("OUT_DIR") {
        Some(dir) => PathBuf::from(dir),
        None => return,
    };
    let rc_file = out_dir.join("tpm_win.rc");
    let res_file = out_dir.join("tpm_win.res");

    let rc_manifest = escape_rc_path(&manifest_path);
    let rc_icon = escape_rc_path(&icon_path);
    let rc_contents = format!("1 24 \"{rc_manifest}\"\r\n1 ICON \"{rc_icon}\"\r\n");
    if fs::write(&rc_file, rc_contents).is_err() {
        println!("cargo:warning=failed to write generated tpm_win.rc");
        return;
    }

    let status = Command::new(&rc_exe)
        .arg("/nologo")
        .arg("/fo")
        .arg(&res_file)
        .arg(&rc_file)
        .status();
    match status {
        Ok(s) if s.success() && res_file.is_file() => {
            println!("cargo:rustc-link-arg-bins={}", res_file.display());
        }
        Ok(s) => {
            println!(
                "cargo:warning=rc.exe exited with status {s} while compiling {}",
                rc_file.display()
            );
        }
        Err(err) => {
            println!("cargo:warning=failed to invoke {}: {err}", rc_exe.display());
        }
    }
}

fn escape_rc_path(path: &Path) -> String {
    path.to_string_lossy().replace('\\', "\\\\")
}

fn find_rc_exe() -> Option<PathBuf> {
    if let Some(paths) = env::var_os("PATH") {
        for dir in env::split_paths(&paths) {
            let candidate = dir.join("rc.exe");
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }

    let kits_root = PathBuf::from(r"C:\Program Files (x86)\Windows Kits\10\bin");
    if !kits_root.is_dir() {
        return None;
    }
    let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("aarch64") => "arm64",
        Ok("x86") => "x86",
        _ => "x64",
    };

    let mut versions: Vec<PathBuf> = fs::read_dir(&kits_root)
        .ok()?
        .filter_map(Result::ok)
        .map(|entry| entry.path().join(arch).join("rc.exe"))
        .filter(|p| p.is_file())
        .collect();
    versions.sort();
    versions.pop()
}
