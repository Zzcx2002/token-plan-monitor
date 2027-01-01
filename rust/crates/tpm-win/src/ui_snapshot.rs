#![forbid(unsafe_code)]

//! Headless offscreen `--features ui-snapshot` PNG exporter + `manifest.json` writer.
//! Zero new dependencies (reuses existing `png` crate + `serde_json`).

use std::env;
use std::fs;
use std::io::BufWriter;
use std::path::{Component, Path, PathBuf};
use std::process::Command;
use std::time::Instant;

use serde_json::json;

use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::{build_snapshot_scenes, SnapshotScene};

/// Export every configured UI snapshot scene as PNG + `manifest.json`.
pub(crate) fn run_export_ui_snapshots(out_dir_arg: Option<PathBuf>) -> Result<(), String> {
    let short_sha = resolve_short_sha();
    let out_dir = match out_dir_arg {
        Some(p) => p,
        None => env::temp_dir().join("tpm-ui-snapshots").join(&short_sha),
    };
    let resolved_out = resolve_abs_path(&out_dir)?;
    ensure_outside_git_repo(&resolved_out)?;
    fs::create_dir_all(&resolved_out).map_err(|e| {
        format!(
            "failed to create output dir {}: {e}",
            resolved_out.display()
        )
    })?;

    let renderer = SharedRenderer::new();
    let scenes = build_snapshot_scenes();
    let mut manifest_entries = Vec::with_capacity(scenes.len());

    for scene in scenes {
        let file_name = scene_filename(&scene);
        let t0 = Instant::now();
        let (logical_w_dp, logical_h_dp, frame) = (scene.render)(&renderer)?;
        let render_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let rgba = bgra_to_rgba(&frame);
        let file_path = resolved_out.join(&file_name);
        let bytes = write_png(&file_path, frame.width, frame.height, &rgba)?;
        manifest_entries.push(json!({
            "id": scene.id,
            "file": file_name,
            "surface": scene.surface,
            "variant": scene.variant,
            "theme": scene.theme,
            "dpi": scene.dpi_pct,
            "logical_w_dp": logical_w_dp,
            "logical_h_dp": logical_h_dp,
            "physical_w_px": frame.width,
            "physical_h_px": frame.height,
            "bytes": bytes,
            "render_ms": (render_ms * 100.0).round() / 100.0,
        }));
    }

    let manifest = json!({
        "short_sha": short_sha,
        "out_dir": resolved_out.to_string_lossy(),
        "scene_count": manifest_entries.len(),
        "scenes": manifest_entries,
    });
    let manifest_bytes = serde_json::to_vec_pretty(&manifest)
        .map_err(|e| format!("failed to serialize manifest.json: {e}"))?;
    let manifest_path = resolved_out.join("manifest.json");
    fs::write(&manifest_path, manifest_bytes)
        .map_err(|e| format!("failed to write {}: {e}", manifest_path.display()))?;

    println!(
        "ui-snapshots exported {} scene(s) to {}",
        manifest_entries.len(),
        resolved_out.display()
    );
    Ok(())
}

fn scene_filename(scene: &SnapshotScene) -> String {
    format!(
        "{}__{}__{}__{}pct.png",
        scene.surface, scene.variant, scene.theme, scene.dpi_pct
    )
}

/// Convert premultiplied BGRA DIB pixels into RGBA PNG pixels.
/// Opaque surfaces force `alpha = 255` (ClearType leaves DIB alpha indeterminate);
/// layered surfaces cleanly unpremultiply straight alpha for faithful rounded-corner AA.
pub(crate) fn bgra_to_rgba(frame: &RawSurfaceFrame) -> Vec<u8> {
    let mut out = Vec::with_capacity(frame.bgra.len());
    for chunk in frame.bgra.as_chunks::<4>().0 {
        let (b, g, r, a) = (chunk[0], chunk[1], chunk[2], chunk[3]);
        if frame.opaque {
            out.extend_from_slice(&[r, g, b, 255]);
        } else if a == 0 {
            out.extend_from_slice(&[0, 0, 0, 0]);
        } else if a == 255 {
            out.extend_from_slice(&[r, g, b, 255]);
        } else {
            let aa = u16::from(a);
            let unpremul = |c: u8| -> u8 { ((u16::from(c) * 255 + aa / 2) / aa).min(255) as u8 };
            out.extend_from_slice(&[unpremul(r), unpremul(g), unpremul(b), a]);
        }
    }
    out
}

pub(crate) fn write_png(path: &Path, width: u32, height: u32, rgba: &[u8]) -> Result<u64, String> {
    let file = fs::File::create(path)
        .map_err(|e| format!("failed to create PNG {}: {e}", path.display()))?;
    let writer = BufWriter::new(file);
    let mut encoder = png::Encoder::new(writer, width, height);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    encoder.set_compression(png::Compression::Fast);
    let mut png_writer = encoder
        .write_header()
        .map_err(|e| format!("failed to write PNG header {}: {e}", path.display()))?;
    png_writer
        .write_image_data(rgba)
        .map_err(|e| format!("failed to write PNG data {}: {e}", path.display()))?;
    png_writer
        .finish()
        .map_err(|e| format!("failed to finalize PNG {}: {e}", path.display()))?;
    let len = fs::metadata(path)
        .map_err(|e| format!("failed to stat PNG {}: {e}", path.display()))?
        .len();
    Ok(len)
}

fn resolve_short_sha() -> String {
    Command::new("git")
        .args(["rev-parse", "--short", "HEAD"])
        .output()
        .ok()
        .filter(|o| o.status.success())
        .and_then(|o| String::from_utf8(o.stdout).ok())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty() && s.chars().all(|c| c.is_ascii_hexdigit()))
        .unwrap_or_else(|| "local".to_string())
}

/// Resolve `path` to an absolute normalized path without requiring the leaf to exist yet.
pub(crate) fn resolve_abs_path(path: &Path) -> Result<PathBuf, String> {
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else {
        env::current_dir()
            .map_err(|e| format!("failed to read current_dir: {e}"))?
            .join(path)
    };
    let mut existing = abs.clone();
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    while !existing.exists() {
        if let Some(name) = existing.file_name() {
            tail.push(name.to_os_string());
        } else {
            break;
        }
        if !existing.pop() {
            break;
        }
    }
    let mut base = if existing.exists() {
        fs::canonicalize(&existing).unwrap_or_else(|_| normalize_lexical(&existing))
    } else {
        normalize_lexical(&abs)
    };
    for part in tail.into_iter().rev() {
        base.push(part);
    }
    Ok(normalize_lexical(&base))
}

fn normalize_lexical(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Refuse writing snapshots inside ANY git repository directory (checks ancestors of `out_dir`
/// plus current repo root prefix for non-existent nested subdirectories).
pub(crate) fn ensure_outside_git_repo(resolved_out: &Path) -> Result<(), String> {
    for anc in resolved_out.ancestors() {
        if anc.join(".git").exists() {
            return Err(format!(
                "refusing to write ui snapshots inside git repository {} (target: {})",
                anc.display(),
                resolved_out.display()
            ));
        }
    }
    if let Ok(cwd) = env::current_dir() {
        if let Some(root) = cwd
            .ancestors()
            .find(|a| a.join(".git").exists())
            .and_then(|a| fs::canonicalize(a).ok())
        {
            if starts_with_case_insensitive(resolved_out, &root) {
                return Err(format!(
                    "refusing to write ui snapshots inside git repository {} (target: {})",
                    root.display(),
                    resolved_out.display()
                ));
            }
        }
    }
    Ok(())
}

fn starts_with_case_insensitive(child: &Path, parent: &Path) -> bool {
    let c = child.to_string_lossy().replace('/', "\\").to_lowercase();
    let p = parent.to_string_lossy().replace('/', "\\").to_lowercase();
    let p = p.trim_end_matches('\\');
    c == p || c.starts_with(&format!("{p}\\"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bgra_unpremultiply_and_opaque_alpha_work() {
        let opaque = RawSurfaceFrame {
            width: 1,
            height: 1,
            bgra: vec![10, 20, 30, 0],
            opaque: true,
        };
        assert_eq!(bgra_to_rgba(&opaque), vec![30, 20, 10, 255]);

        let premul = RawSurfaceFrame {
            width: 1,
            height: 1,
            bgra: vec![64, 0, 128, 128],
            opaque: false,
        };
        let rgba = bgra_to_rgba(&premul);
        assert_eq!(rgba[3], 128);
        assert!(rgba[0] >= 254);
        assert_eq!(rgba[1], 0);
        assert!((rgba[2] as i32 - 128).abs() <= 1);
    }

    #[test]
    fn refuses_output_dir_inside_git_repo() {
        let inside = Path::new(env!("CARGO_MANIFEST_DIR")).join("snapshot-forbidden-test");
        let resolved = resolve_abs_path(&inside).ok();
        assert!(resolved.is_some());
        if let Some(p) = resolved {
            assert!(ensure_outside_git_repo(&p).is_err());
        }
    }
}
