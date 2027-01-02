"""Native architecture and invariant guard tests (zero legacy Python dependency)."""

from __future__ import annotations

import ast
import hashlib
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _strip_line_comment(line: str) -> str:
    idx = line.find("//")
    return line if idx < 0 else line[:idx]


def test_no_legacy_python_imports_or_retired_files() -> None:
    retired = [
        REPO_ROOT / "src" / "token_plan_monitor",
        REPO_ROOT / "setup_macos.py",
        REPO_ROOT / "scripts" / "build_windows.py",
        REPO_ROOT / "scripts" / "build_macos.py",
        REPO_ROOT / "scripts" / "_build_common.py",
        REPO_ROOT / "scripts" / "app_launcher.py",
        REPO_ROOT / "tests" / "manual_gui",
        REPO_ROOT / "tests" / "macos_preview",
    ]
    existing = [p.relative_to(REPO_ROOT).as_posix() for p in retired if p.exists()]
    assert existing == [], f"Retired legacy paths still exist: {existing}"

    py_files = sorted((REPO_ROOT / "scripts").glob("*.py")) + sorted((REPO_ROOT / "tests").rglob("*.py"))
    bad_imports: list[str] = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "token_plan_monitor" or node.module.startswith("token_plan_monitor."):
                    bad_imports.append(f"{rel}:{node.lineno}: from {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "token_plan_monitor" or alias.name.startswith("token_plan_monitor."):
                        bad_imports.append(f"{rel}:{node.lineno}: import {alias.name}")
    assert bad_imports == [], f"Forbidden token_plan_monitor imports: {bad_imports}"

    shortcut_ps1 = REPO_ROOT / "scripts" / "New-AppShortcuts.ps1"
    if shortcut_ps1.is_file():
        assert "token_plan_monitor" not in shortcut_ps1.read_text(encoding="utf-8"), (
            "scripts/New-AppShortcuts.ps1 still references token_plan_monitor"
        )


def test_rust_crate_dependency_and_safety_boundaries() -> None:
    core_manifest = tomllib.loads((REPO_ROOT / "rust" / "crates" / "tpm-core" / "Cargo.toml").read_text(encoding="utf-8"))
    forbidden_deps = {"tpm-win", "tpm-ffi", "tpm-oracle", "tiny-skia", "png"}

    def _check_table(table: object, label: str) -> list[str]:
        if not isinstance(table, dict):
            return []
        hits: list[str] = []
        for dep in table:
            if dep in forbidden_deps:
                hits.append(f"{label}.{dep}")
        return hits

    violations: list[str] = []
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
        violations.extend(_check_table(core_manifest.get(section), section))
    uncond_deps = core_manifest.get("dependencies", {})
    if isinstance(uncond_deps, dict) and "windows-sys" in uncond_deps:
        violations.append("dependencies.windows-sys (must stay cfg(windows)-scoped)")
    targets = core_manifest.get("target", {})
    if isinstance(targets, dict):
        for target_name, target_cfg in targets.items():
            if isinstance(target_cfg, dict):
                for section in ("dependencies", "dev-dependencies", "build-dependencies"):
                    violations.extend(_check_table(target_cfg.get(section), f"target.{target_name}.{section}"))
    assert violations == [], f"tpm-core dependency boundary violations: {violations}"

    ws_manifest = tomllib.loads((REPO_ROOT / "rust" / "Cargo.toml").read_text(encoding="utf-8"))
    ws_win_sys = ws_manifest.get("workspace", {}).get("dependencies", {}).get("windows-sys", {})
    ws_features = ws_win_sys.get("features", []) if isinstance(ws_win_sys, dict) else []
    ui_features = [f for f in ws_features if str(f).startswith(("Win32_UI_", "Win32_Graphics_"))]
    assert ui_features == [], f"windows-sys workspace features must stay headless, found: {ui_features}"

    oracle_src = sorted((REPO_ROOT / "rust" / "crates" / "tpm-oracle" / "src").rglob("*.rs"))
    oracle_tests = sorted((REPO_ROOT / "rust" / "crates" / "tpm-oracle" / "tests").rglob("*.rs"))
    assert oracle_src and oracle_tests, "Expected non-empty tpm-oracle src/ and tests/"
    missing_forbid = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in oracle_src + oracle_tests
        if "#![forbid(unsafe_code)]" not in p.read_text(encoding="utf-8")
    ]
    assert missing_forbid == [], f"tpm-oracle files missing #![forbid(unsafe_code)]: {missing_forbid}"

    runtime_dir = REPO_ROOT / "rust" / "crates" / "tpm-core" / "src" / "runtime"
    assert runtime_dir.is_dir(), "Missing tpm-core runtime directory"
    ser_re = re.compile(r"\b(?:serde::)?Serialize\b")
    ser_hits: list[str] = []
    for p in sorted(runtime_dir.rglob("*.rs")):
        rel = p.relative_to(REPO_ROOT).as_posix()
        for idx, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if ser_re.search(_strip_line_comment(line)):
                ser_hits.append(f"{rel}:{idx}: {line.strip()}")
    assert ser_hits == [], f"Serialize found in tpm-core/src/runtime: {ser_hits}"


def test_ffi_abi_version_v2_parity() -> None:
    lib_rs = (REPO_ROOT / "rust" / "crates" / "tpm-ffi" / "src" / "lib.rs").read_text(encoding="utf-8")
    header = (REPO_ROOT / "rust" / "crates" / "tpm-ffi" / "include" / "tpm_ffi.h").read_text(encoding="utf-8")
    m_rs = re.search(r"^\s*pub\s+const\s+TPM_FFI_ABI_VERSION\s*:\s*u32\s*=\s*(\d+)\s*;", lib_rs, re.MULTILINE)
    m_h = re.search(r"^\s*#define\s+TPM_FFI_ABI_VERSION\s+(\d+)u?\b", header, re.MULTILINE)
    assert m_rs is not None, "Missing TPM_FFI_ABI_VERSION constant in tpm-ffi/src/lib.rs"
    assert m_h is not None, "Missing TPM_FFI_ABI_VERSION macro in tpm_ffi.h"
    assert int(m_rs.group(1)) == 2
    assert int(m_h.group(1)) == 2


def test_brand_icons_48_png_byte_parity() -> None:
    src_dir = REPO_ROOT / "assets" / "brand_icons"
    dst_dir = REPO_ROOT / "macos-app" / "Sources" / "TokenPlanMonitorApp" / "Resources" / "brand_icons"
    src_pngs = sorted(p.name for p in src_dir.glob("*.png"))
    dst_pngs = sorted(p.name for p in dst_dir.glob("*.png"))
    assert len(src_pngs) == 48, f"Expected 48 source brand PNGs, found {len(src_pngs)}"
    assert src_pngs == dst_pngs, f"Brand icon set mismatch: src={len(src_pngs)} dst={len(dst_pngs)}"
    mismatches = [
        name
        for name in src_pngs
        if hashlib.sha256((src_dir / name).read_bytes()).hexdigest()
        != hashlib.sha256((dst_dir / name).read_bytes()).hexdigest()
    ]
    assert mismatches == [], f"Brand icon SHA-256 mismatches: {mismatches}"


def test_version_ssot_consistency() -> None:
    ws_manifest = tomllib.loads((REPO_ROOT / "rust" / "Cargo.toml").read_text(encoding="utf-8"))
    ws_ver = ws_manifest["workspace"]["package"]["version"]
    assert ws_ver == "0.5.0", f"Expected workspace version '0.5.0', got {ws_ver!r}"

    for member in ws_manifest["workspace"]["members"]:
        crate_toml = tomllib.loads((REPO_ROOT / "rust" / member / "Cargo.toml").read_text(encoding="utf-8"))
        pkg_ver = crate_toml["package"]["version"]
        assert pkg_ver == {"workspace": True} or pkg_ver == ws_ver, (
            f"{member} version drift: {pkg_ver!r} != {ws_ver!r}"
        )

    build_rs = (REPO_ROOT / "rust" / "crates" / "tpm-win" / "build.rs").read_text(encoding="utf-8")
    assert "CARGO_PKG_VERSION" in build_rs
    assert "VERSIONINFO" in build_rs
    assert 'OriginalFilename\\", \\"TokenPlanMonitor.exe\\"' in build_rs
    assert "0.4.0" not in build_rs, "Stale 0.4.0 version found in tpm-win/build.rs"

    vrg_ps1 = (REPO_ROOT / "rust" / "scripts" / "verify_release_gates.ps1").read_text(encoding="utf-8")
    assert "workspace.package" in vrg_ps1
    assert "0.4.0.0" not in vrg_ps1 and "0.5.0.0" not in vrg_ps1, (
        "verify_release_gates.ps1 must derive FileVersion dynamically from rust/Cargo.toml"
    )

    build_dev = (REPO_ROOT / "macos-app" / "scripts" / "build_dev_app.sh").read_text(encoding="utf-8")
    assert "<string>com.zzcx2002.tokenplanmonitor</string>" in build_dev
    assert "rust/Cargo.toml" in build_dev and "0.4.0" not in build_dev
    for plist_key in ("CFBundleShortVersionString", "CFBundleVersion"):
        m = re.search(rf"<key>{plist_key}</key>\s*<string>([^<]+)</string>", build_dev)
        assert m is not None, f"Missing {plist_key} in build_dev_app.sh"
        assert m.group(1).startswith("$"), (
            f"build_dev_app.sh {plist_key}={m.group(1)!r} must derive version dynamically"
        )

    build_dmg = (REPO_ROOT / "macos-app" / "scripts" / "build_dmg.sh").read_text(encoding="utf-8")
    assert "rust/Cargo.toml" in build_dmg and "0.4.0" not in build_dmg
    assert "TokenPlanMonitor-${APP_VERSION}-arm64.dmg" in build_dmg


def test_precheck_policy_and_static_oracle_manifest() -> None:
    policy = json.loads((REPO_ROOT / "scripts" / "precheck_policy.json").read_text(encoding="utf-8"))
    assert int(policy["schema_version"]) >= 1
    assert policy["default_wave_scope"] in policy["wave_scopes"]
    assert "dual-h4a" in policy["wave_scopes"]
    assert int(policy["max_release_win_bytes"]) > 0
    assert isinstance(policy["loc"], dict) and isinstance(policy["permanent_blacklist"], list)
    assert int(policy["ffi_abi"]["abi_version"]) == 2

    fixtures_dir = REPO_ROOT / "rust" / "crates" / "tpm-oracle" / "fixtures"
    manifest_raw = (fixtures_dir / "manifest.sha256").read_bytes()
    assert b"\r" not in manifest_raw and manifest_raw.endswith(b"\n")
    entries = [tuple(ln.split("  ", 1)) for ln in manifest_raw.decode("utf-8").splitlines()]
    manifest_rels = [rel for _, rel in entries]
    actual_rels = sorted(p.relative_to(fixtures_dir).as_posix() for p in fixtures_dir.rglob("*.json"))
    assert manifest_rels == sorted(manifest_rels)
    assert manifest_rels == actual_rels
    assert len(entries) == 6

    total_cases = 0
    for expected_sha, rel in entries:
        raw = (fixtures_dir / rel).read_bytes()
        assert b"\r" not in raw, f"CR byte found in {rel}"
        assert hashlib.sha256(raw).hexdigest() == expected_sha, f"SHA-256 mismatch for {rel}"
        doc = json.loads(raw.decode("utf-8"))
        assert doc["schema_version"] == 1
        assert len(doc["cases"]) == doc["case_count"]
        total_cases += doc["case_count"]
    assert total_cases == 184, f"Expected 184 total static oracle cases, got {total_cases}"


def test_python_scripts_ruff_and_compileall() -> None:
    targets = sorted((REPO_ROOT / "scripts").glob("*.py")) + [REPO_ROOT / "tests" / "test_architecture.py"]
    assert targets, "No Python scripts found to check"

    with tempfile.TemporaryDirectory(prefix="tpm-py-compile-") as tmp_str:
        tmp_dir = Path(tmp_str)
        for idx, path in enumerate(targets):
            py_compile.compile(str(path), cfile=str(tmp_dir / f"{idx}_{path.stem}.pyc"), doraise=True)

    ruff_sibling = Path(sys.executable).with_name("ruff.exe" if sys.platform == "win32" else "ruff")
    if ruff_sibling.is_file():
        cmd = [str(ruff_sibling), "check", *(str(p) for p in targets)]
    elif ruff_path := shutil.which("ruff"):
        cmd = [ruff_path, "check", *(str(p) for p in targets)]
    else:
        cmd = [sys.executable, "-m", "ruff", "check", *(str(p) for p in targets)]

    res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"ruff check failed:\n{res.stdout}\n{res.stderr}"
