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

    let pkg_version = env::var("CARGO_PKG_VERSION").unwrap_or_else(|_| "0.4.0".to_string());
    let (v_maj, v_min, v_pat) = parse_semver_triplet(&pkg_version);
    let file_ver_comma = format!("{v_maj},{v_min},{v_pat},0");
    let file_ver_dot = format!("{v_maj}.{v_min}.{v_pat}.0");

    println!("cargo:rerun-if-changed={}", manifest_path.display());
    println!("cargo:rerun-if-changed={}", icon_path.display());
    println!("cargo:rerun-if-env-changed=CARGO_PKG_VERSION");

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
    let rc_contents = format!(
        "1 24 \"{rc_manifest}\"\r\n\
         1 ICON \"{rc_icon}\"\r\n\
         1 VERSIONINFO\r\n\
         FILEVERSION {file_ver_comma}\r\n\
         PRODUCTVERSION {file_ver_comma}\r\n\
         FILEFLAGSMASK 0x3fL\r\n\
         FILEFLAGS 0x0L\r\n\
         FILEOS 0x40004L\r\n\
         FILETYPE 0x1L\r\n\
         FILESUBTYPE 0x0L\r\n\
         BEGIN\r\n\
           BLOCK \"StringFileInfo\"\r\n\
           BEGIN\r\n\
             BLOCK \"040904B0\"\r\n\
             BEGIN\r\n\
               VALUE \"FileDescription\", \"Token Plan Monitor\"\r\n\
               VALUE \"FileVersion\", \"{file_ver_dot}\"\r\n\
               VALUE \"InternalName\", \"TokenPlanMonitor\"\r\n\
               VALUE \"OriginalFilename\", \"TokenPlanMonitor.exe\"\r\n\
               VALUE \"ProductName\", \"Token Plan Monitor\"\r\n\
               VALUE \"ProductVersion\", \"{file_ver_dot}\"\r\n\
             END\r\n\
           END\r\n\
           BLOCK \"VarFileInfo\"\r\n\
           BEGIN\r\n\
             VALUE \"Translation\", 0x0409, 1200\r\n\
           END\r\n\
         END\r\n"
    );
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

fn parse_semver_triplet(ver: &str) -> (u32, u32, u32) {
    let mut parts = ver
        .split(['.', '-', '+'])
        .filter_map(|p| p.parse::<u32>().ok());
    (
        parts.next().unwrap_or(0),
        parts.next().unwrap_or(4),
        parts.next().unwrap_or(0),
    )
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

    if let Ok(entries) = fs::read_dir(&kits_root) {
        let mut versions: Vec<PathBuf> = entries
            .filter_map(Result::ok)
            .map(|entry| entry.path().join(arch).join("rc.exe"))
            .filter(|p| p.is_file())
            .collect();
        versions.sort();
        if let Some(found) = versions.pop() {
            return Some(found);
        }
    }

    let fallback = kits_root.join("10.0.26100.0").join(arch).join("rc.exe");
    fallback.is_file().then_some(fallback)
}
