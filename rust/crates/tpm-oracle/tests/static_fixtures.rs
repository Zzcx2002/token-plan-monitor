#![forbid(unsafe_code)]

//! Integration test running all 184 frozen static Golden Oracle JSON fixtures
//! directly against the compiled `tpm-oracle` binary.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde_json::{json, Value};
use uuid::Uuid;

const EXPECTED_TOTAL_CASES: usize = 184;
const EXPECTED_SUITE_FILES: usize = 6;
const FLOAT_TOL: f64 = 1e-12;

struct TempDirGuard(PathBuf);

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn values_equal(expected: &Value, actual: &Value) -> bool {
    match (expected, actual) {
        (Value::Null, Value::Null) => true,
        (Value::Bool(a), Value::Bool(b)) => a == b,
        (Value::Number(a), Value::Number(b)) => match (a.as_f64(), b.as_f64()) {
            (Some(x), Some(y)) => x == y || (x - y).abs() <= FLOAT_TOL,
            _ => a == b,
        },
        (Value::String(a), Value::String(b)) => a == b,
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b.iter()).all(|(x, y)| values_equal(x, y))
        }
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(k, v)| b.get(k).is_some_and(|bv| values_equal(v, bv)))
        }
        _ => false,
    }
}

fn verify_manifest_listing(fixtures_dir: &Path) -> Result<Vec<String>, String> {
    let manifest_path = fixtures_dir.join("manifest.sha256");
    let raw = fs::read(&manifest_path)
        .map_err(|e| format!("failed to read {}: {e}", manifest_path.display()))?;
    if raw.contains(&b'\r') {
        return Err("manifest.sha256 contains CR bytes".to_string());
    }
    if !raw.ends_with(b"\n") {
        return Err("manifest.sha256 missing trailing LF".to_string());
    }
    let text = String::from_utf8(raw).map_err(|e| format!("manifest.sha256 invalid UTF-8: {e}"))?;

    let mut manifest_rels = Vec::new();
    for (idx, line) in text.lines().enumerate() {
        let (sha, rel) = line
            .split_once("  ")
            .ok_or_else(|| format!("malformed manifest line {}: {line}", idx + 1))?;
        if sha.len() != 64
            || !sha
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err(format!("invalid SHA-256 on manifest line {}", idx + 1));
        }
        if rel.contains('\\') || rel.starts_with('/') || rel.split('/').any(|s| s == "..") {
            return Err(format!(
                "invalid relative path on manifest line {}: {rel}",
                idx + 1
            ));
        }
        manifest_rels.push(rel.to_string());
    }

    let mut sorted_manifest = manifest_rels.clone();
    sorted_manifest.sort();
    if manifest_rels != sorted_manifest {
        return Err("manifest.sha256 paths are not sorted".to_string());
    }

    let mut actual_rels = Vec::new();
    let entries = fs::read_dir(fixtures_dir)
        .map_err(|e| format!("failed to read {}: {e}", fixtures_dir.display()))?;
    for entry in entries {
        let path = entry
            .map_err(|e| format!("dir entry error in {}: {e}", fixtures_dir.display()))?
            .path();
        if path.is_file() && path.extension().and_then(|e| e.to_str()) == Some("json") {
            let name = path
                .file_name()
                .and_then(|n| n.to_str())
                .ok_or_else(|| format!("non-UTF8 fixture filename: {}", path.display()))?;
            actual_rels.push(name.to_string());
        }
    }
    actual_rels.sort();

    if manifest_rels != actual_rels {
        return Err(format!(
            "manifest JSON set mismatch: manifest={manifest_rels:?} actual={actual_rels:?}"
        ));
    }
    if manifest_rels.len() != EXPECTED_SUITE_FILES {
        return Err(format!(
            "expected {EXPECTED_SUITE_FILES} suite files, got {}",
            manifest_rels.len()
        ));
    }
    Ok(manifest_rels)
}

#[test]
fn static_fixtures_184_match_tpm_oracle_zero_diff() -> Result<(), String> {
    let fixtures_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("fixtures");
    let oracle_bin = PathBuf::from(env!("CARGO_BIN_EXE_tpm-oracle"));
    let manifest_rels = verify_manifest_listing(&fixtures_dir)?;

    let tmp_dir = std::env::temp_dir().join(format!("tpm-oracle-rs-test-{}", Uuid::new_v4()));
    fs::create_dir_all(&tmp_dir)
        .map_err(|e| format!("failed to create temp dir {}: {e}", tmp_dir.display()))?;
    let _guard = TempDirGuard(tmp_dir.clone());

    let mut total_cases = 0usize;
    let mut diffs = Vec::new();

    for rel in manifest_rels {
        let path = fixtures_dir.join(&rel);
        let raw = fs::read(&path)
            .map_err(|e| format!("failed to read fixture {}: {e}", path.display()))?;
        if raw.contains(&b'\r') {
            return Err(format!("CR byte detected in fixture {rel}"));
        }
        let doc: Value = serde_json::from_slice(&raw)
            .map_err(|e| format!("invalid JSON in fixture {rel}: {e}"))?;
        if doc.get("schema_version").and_then(Value::as_u64) != Some(1) {
            return Err(format!("unexpected schema_version in {rel}"));
        }
        let suite = doc
            .get("suite")
            .and_then(Value::as_str)
            .ok_or_else(|| format!("missing suite in {rel}"))?;
        let subcommand = doc
            .get("subcommand")
            .and_then(Value::as_str)
            .ok_or_else(|| format!("missing subcommand in {rel}"))?;
        let case_count =
            doc.get("case_count")
                .and_then(Value::as_u64)
                .ok_or_else(|| format!("missing case_count in {rel}"))? as usize;
        let cases = doc
            .get("cases")
            .and_then(Value::as_array)
            .ok_or_else(|| format!("missing cases array in {rel}"))?;
        if cases.len() != case_count {
            return Err(format!(
                "case_count mismatch in {rel}: declared={case_count} actual={}",
                cases.len()
            ));
        }

        for case in cases {
            total_cases += 1;
            let id = case
                .get("id")
                .and_then(Value::as_str)
                .ok_or_else(|| format!("missing case id in {rel}"))?;
            let op = case
                .get("op")
                .ok_or_else(|| format!("missing case op in {suite}/{id}"))?;
            let input = case
                .get("input")
                .ok_or_else(|| format!("missing case input in {suite}/{id}"))?;
            let expected = case
                .get("expected")
                .ok_or_else(|| format!("missing case expected in {suite}/{id}"))?;

            let payload = serde_json::to_vec_pretty(&json!({
                "id": id,
                "op": op,
                "input": input,
            }))
            .map_err(|e| format!("failed to serialize case {suite}/{id}: {e}"))?;

            let case_path = tmp_dir.join(format!("{suite}__{id}.json"));
            fs::write(&case_path, payload)
                .map_err(|e| format!("failed to write {}: {e}", case_path.display()))?;

            let output = Command::new(&oracle_bin)
                .arg(subcommand)
                .arg("--file")
                .arg(&case_path)
                .output()
                .map_err(|e| format!("failed to spawn tpm-oracle on {suite}/{id}: {e}"))?;
            if !output.status.success() {
                let stderr = String::from_utf8_lossy(&output.stderr);
                return Err(format!(
                    "tpm-oracle {subcommand} failed on {suite}/{id} ({}): {stderr}",
                    output.status
                ));
            }
            let actual: Value = serde_json::from_slice(&output.stdout)
                .map_err(|e| format!("invalid stdout JSON on {suite}/{id}: {e}"))?;
            if !values_equal(expected, &actual) {
                diffs.push(format!("{suite}/{id}"));
            }
        }
    }

    if total_cases != EXPECTED_TOTAL_CASES {
        return Err(format!(
            "expected {EXPECTED_TOTAL_CASES} static fixture cases, got {total_cases}"
        ));
    }
    if !diffs.is_empty() {
        return Err(format!(
            "static fixture diffs ({}): {}",
            diffs.len(),
            diffs.join(", ")
        ));
    }
    Ok(())
}
