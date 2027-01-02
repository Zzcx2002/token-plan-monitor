"""Native architecture and invariant guard tests (zero legacy Python dependency)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_design_tokens  # noqa: E402
import prefreeze_scan  # noqa: E402
import workflow_guards  # noqa: E402
from _w4t_helpers import (  # noqa: E402
    commit_all,
    extract_verify_tag_script,
    init_temp_git_repo,
    make_ledger,
    write_json_lf,
)

LEGACY_FALLBACK_KEYS = frozenset({"plan_scope", "is_bot_direct"})


def _strip_line_comment(line: str) -> str:
    idx = line.find("//")
    return line if idx < 0 else line[:idx]


def _find_git_bash() -> str:
    for candidate in (r"E:\Git\Git\bin\bash.exe", r"C:\Program Files\Git\bin\bash.exe"):
        if Path(candidate).is_file():
            return candidate
    found = shutil.which("bash")
    assert found, "bash executable not found"
    return found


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

    py_files = sorted(SCRIPTS_DIR.glob("*.py")) + sorted(TESTS_DIR.rglob("*.py"))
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

    shortcut_ps1 = SCRIPTS_DIR / "New-AppShortcuts.ps1"
    if shortcut_ps1.is_file():
        assert "token_plan_monitor" not in shortcut_ps1.read_text(encoding="utf-8")


def test_rust_crate_dependency_and_safety_boundaries() -> None:
    core_manifest = tomllib.loads((REPO_ROOT / "rust" / "crates" / "tpm-core" / "Cargo.toml").read_text(encoding="utf-8"))
    forbidden_deps = {"tpm-win", "tpm-ffi", "tpm-oracle", "tiny-skia", "png"}

    def _check_table(table: object, label: str) -> list[str]:
        if not isinstance(table, dict):
            return []
        return [f"{label}.{dep}" for dep in table if dep in forbidden_deps]

    violations: list[str] = []
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
        violations.extend(_check_table(core_manifest.get(section), section))
    uncond_deps = core_manifest.get("dependencies", {})
    if isinstance(uncond_deps, dict) and "windows-sys" in uncond_deps:
        violations.append("dependencies.windows-sys (must stay cfg(windows)-scoped)")
    for target_name, target_cfg in (core_manifest.get("target") or {}).items():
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
    assert oracle_src and oracle_tests
    missing_forbid = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in oracle_src + oracle_tests
        if "#![forbid(unsafe_code)]" not in p.read_text(encoding="utf-8")
    ]
    assert missing_forbid == [], f"tpm-oracle files missing #![forbid(unsafe_code)]: {missing_forbid}"

    runtime_dir = REPO_ROOT / "rust" / "crates" / "tpm-core" / "src" / "runtime"
    ser_re = re.compile(r"\b(?:serde::)?Serialize\b")
    ser_hits = [
        f"{p.relative_to(REPO_ROOT).as_posix()}:{idx}: {line.strip()}"
        for p in sorted(runtime_dir.rglob("*.rs"))
        for idx, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if ser_re.search(_strip_line_comment(line))
    ]
    assert ser_hits == [], f"Serialize found in tpm-core/src/runtime: {ser_hits}"


def test_ffi_abi_version_v2_parity() -> None:
    """5-anchor ABI v2 export parity across policy, C header, Rust lib, Swift bridge, and core/win."""
    policy = json.loads((SCRIPTS_DIR / "precheck_policy.json").read_text(encoding="utf-8"))
    abi_cfg = policy["ffi_abi"]
    assert int(abi_cfg["abi_version"]) == 2
    prod_syms = set(abi_cfg["prod_symbols"])
    probe_syms = set(abi_cfg["probe_symbols"])
    assert len(prod_syms) == 14 and len(probe_syms) == 3

    header = (REPO_ROOT / abi_cfg["header_path"]).read_text(encoding="utf-8")
    m_h = re.search(r"^\s*#define\s+TPM_FFI_ABI_VERSION\s+(\d+)u?\b", header, re.MULTILINE)
    assert m_h and int(m_h.group(1)) == 2
    hdr_code = "\n".join(_strip_line_comment(ln) for ln in header.splitlines())
    hdr_syms = set(re.findall(r"\b(tpm_(?:ffi|runtime|str)_[a-z0-9_]+)\s*\(", hdr_code))
    assert hdr_syms == (prod_syms | probe_syms)

    lib_rs = (REPO_ROOT / "rust/crates/tpm-ffi/src/lib.rs").read_text(encoding="utf-8")
    m_rs = re.search(r"^\s*pub\s+const\s+TPM_FFI_ABI_VERSION\s*:\s*u32\s*=\s*(\d+)\s*;", lib_rs, re.MULTILINE)
    assert m_rs and int(m_rs.group(1)) == 2
    assert "assert!(TPM_FFI_ABI_VERSION == tpm_core::runtime::TPM_CONTRACT_ABI_VERSION)" in lib_rs
    lib_syms = set(re.findall(r'pub\s+(?:unsafe\s+)?extern\s+"C"\s+fn\s+(tpm_(?:ffi|runtime|str)_[a-z0-9_]+)\s*\(', lib_rs))
    assert lib_syms == (prod_syms | probe_syms)

    bridge_swift = (REPO_ROOT / "macos-app/Sources/TokenPlanMonitorApp/FFIBridge.swift").read_text(encoding="utf-8")
    m_sw = re.search(r"expectedABIVersion\s*:\s*UInt32\s*=\s*(\d+)", bridge_swift)
    assert m_sw and int(m_sw.group(1)) == 2
    m_arr = re.search(r"productionSymbols\s*:\s*\[String\]\s*=\s*\[(.*?)\]", bridge_swift, re.DOTALL)
    assert m_arr, "Missing productionSymbols in FFIBridge.swift"
    sw_syms = set(re.findall(r'"(tpm_(?:ffi|runtime|str)_[a-z0-9_]+)"', m_arr.group(1)))
    assert sw_syms == prod_syms

    core_rt = (REPO_ROOT / "rust/crates/tpm-core/src/runtime/mod.rs").read_text(encoding="utf-8")
    m_core = re.search(r"^\s*pub\s+const\s+TPM_CONTRACT_ABI_VERSION\s*:\s*u32\s*=\s*(\d+)\s*;", core_rt, re.MULTILINE)
    assert m_core and int(m_core.group(1)) == 2
    cli_ops = (REPO_ROOT / "rust/crates/tpm-win/src/cli_ops.rs").read_text(encoding="utf-8")
    assert "pub const TPM_ABI_VERSION: u32 = tpm_core::runtime::TPM_CONTRACT_ABI_VERSION;" in cli_ops


def test_brand_icons_48_png_byte_parity() -> None:
    src_dir = REPO_ROOT / "assets" / "brand_icons"
    dst_dir = REPO_ROOT / "macos-app" / "Sources" / "TokenPlanMonitorApp" / "Resources" / "brand_icons"
    src_pngs = sorted(p.name for p in src_dir.glob("*.png"))
    dst_pngs = sorted(p.name for p in dst_dir.glob("*.png"))
    assert len(src_pngs) == 48 and src_pngs == dst_pngs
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
    assert ws_ver == "0.5.0"
    for member in ws_manifest["workspace"]["members"]:
        crate_toml = tomllib.loads((REPO_ROOT / "rust" / member / "Cargo.toml").read_text(encoding="utf-8"))
        pkg_ver = crate_toml["package"]["version"]
        assert pkg_ver == {"workspace": True} or pkg_ver == ws_ver

    build_rs = (REPO_ROOT / "rust" / "crates" / "tpm-win" / "build.rs").read_text(encoding="utf-8")
    assert "CARGO_PKG_VERSION" in build_rs and "VERSIONINFO" in build_rs and "0.4.0" not in build_rs
    assert 'OriginalFilename\\", \\"TokenPlanMonitor.exe\\"' in build_rs

    vrg_ps1 = (REPO_ROOT / "rust" / "scripts" / "verify_release_gates.ps1").read_text(encoding="utf-8")
    assert "workspace.package" in vrg_ps1 and "0.4.0.0" not in vrg_ps1 and "0.5.0.0" not in vrg_ps1

    build_dev = (REPO_ROOT / "macos-app" / "scripts" / "build_dev_app.sh").read_text(encoding="utf-8")
    assert "<string>com.zzcx2002.tokenplanmonitor</string>" in build_dev
    assert "rust/Cargo.toml" in build_dev and "0.4.0" not in build_dev
    for plist_key in ("CFBundleShortVersionString", "CFBundleVersion"):
        m = re.search(rf"<key>{plist_key}</key>\s*<string>([^<]+)</string>", build_dev)
        assert m is not None and m.group(1).startswith("$")

    build_dmg = (REPO_ROOT / "macos-app" / "scripts" / "build_dmg.sh").read_text(encoding="utf-8")
    assert "rust/Cargo.toml" in build_dmg and "0.4.0" not in build_dmg
    assert "TokenPlanMonitor-${APP_VERSION}-arm64.dmg" in build_dmg


def test_precheck_policy_and_static_oracle_manifest() -> None:
    policy = json.loads((SCRIPTS_DIR / "precheck_policy.json").read_text(encoding="utf-8"))
    assert int(policy["schema_version"]) == 2
    assert policy["default_wave_scope"] == "strict"
    assert isinstance(policy["core_behavior_blacklist"], list)
    assert isinstance(policy["version_and_release_linked_blacklist"], list)
    assert "dual-w4-tooling" in policy["wave_scopes"]
    assert policy["wave_scope_exemptions"]["dual-w4-tooling"] == [".github/workflows/release.yml"]
    assert policy["wave_scope_allowed_paths"]["dual-w4-tooling"] == [
        "docs/workflow-contract.md",
        "docs/carryover-ledger.json",
        "docs/development.md",
    ]
    assert workflow_guards.validate_allowed_paths(policy) == []

    # Allowed-path hard rejections: wildcards and core_behavior_blacklist overlaps.
    for bad in ("docs/**", "docs/*.md", "rust/crates/tpm-ffi/include/tpm_ffi.h", "rust/crates/tpm-core/src/vault/slots.rs"):
        bad_pol = json.loads(json.dumps(policy))
        bad_pol["wave_scope_allowed_paths"]["dual-w4-tooling"].append(bad)
        assert workflow_guards.validate_allowed_paths(bad_pol), f"Expected rejection for {bad}"

    # v1 permanent_blacklist read-compat check.
    v1_pol = {"schema_version": 1, "permanent_blacklist": ["site/**"], "wave_scopes": {"strict": []}}
    assert not workflow_guards.evaluate_blacklist(["site/index.html"], v1_pol, "strict", [])["passed"]

    fixtures_dir = REPO_ROOT / "rust" / "crates" / "tpm-oracle" / "fixtures"
    manifest_raw = (fixtures_dir / "manifest.sha256").read_bytes()
    assert b"\r" not in manifest_raw and manifest_raw.endswith(b"\n")
    entries = [tuple(ln.split("  ", 1)) for ln in manifest_raw.decode("utf-8").splitlines()]
    assert [r for _, r in entries] == sorted(p.relative_to(fixtures_dir).as_posix() for p in fixtures_dir.rglob("*.json"))
    assert len(entries) == 6
    total_cases = 0
    for expected_sha, rel in entries:
        raw = (fixtures_dir / rel).read_bytes()
        assert b"\r" not in raw and hashlib.sha256(raw).hexdigest() == expected_sha
        doc = json.loads(raw.decode("utf-8"))
        assert doc["schema_version"] == 1 and len(doc["cases"]) == doc["case_count"]
        total_cases += doc["case_count"]
    assert total_cases == 184


def test_workflow_ssot_and_carryover_cap() -> None:
    wf_doc = REPO_ROOT / "docs" / "workflow-contract.md"
    dev_md = REPO_ROOT / "docs" / "development.md"
    wf_raw = wf_doc.read_bytes()
    assert b"\r" not in wf_raw
    wf_text = wf_raw.decode("utf-8")
    assert chr(0x2192) not in wf_text and "pnpm" in wf_text and "--setup skip" in wf_text
    dev_text = dev_md.read_text(encoding="utf-8")
    assert "(workflow-contract.md)" in dev_text and "(carryover-ledger.json)" in dev_text

    real = workflow_guards.evaluate_carryover_ledger(REPO_ROOT)
    assert real["passed"], f"Real ledger failed: {real['errors']}"
    assert real["open_count"] == 5 and real["max_open_defects"] == 10

    with tempfile.TemporaryDirectory(prefix="tpm-ledger-test-") as td:
        root = Path(td)
        tracked = {"docs/a.md"}
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "a.md").write_text("ok\n", encoding="utf-8")

        # Positive boundary: 10 open + 2 closed passes.
        ok_p = root / "ok.json"
        write_json_lf(ok_p, make_ledger(10, 2))
        assert workflow_guards.evaluate_carryover_ledger(root, ok_p, tracked)["passed"]

        # Negative 1: 11 open overflow.
        ov_p = root / "ov.json"
        write_json_lf(ov_p, make_ledger(11))
        assert not workflow_guards.evaluate_carryover_ledger(root, ov_p, tracked)["passed"]

        # Negative 2: duplicate id.
        dup = make_ledger(2)
        dup["items"][1]["id"] = dup["items"][0]["id"]
        dup_p = root / "dup.json"
        write_json_lf(dup_p, dup)
        assert not workflow_guards.evaluate_carryover_ledger(root, dup_p, tracked)["passed"]

        # Negative 3: illegal status "deferred".
        def_doc = make_ledger(1)
        def_doc["items"][0]["status"] = "deferred"
        def_p = root / "def.json"
        write_json_lf(def_p, def_doc)
        assert not workflow_guards.evaluate_carryover_ledger(root, def_p, tracked)["passed"]

        # Negative 4: dead path in files[].
        dead = make_ledger(1)
        dead["items"][0]["files"] = ["docs/missing.md"]
        dead_p = root / "dead.json"
        write_json_lf(dead_p, dead)
        assert not workflow_guards.evaluate_carryover_ledger(root, dead_p, tracked)["passed"]


def test_workflow_contracts_and_release_dry_run() -> None:
    real = workflow_guards.evaluate_workflow_contracts(REPO_ROOT)
    assert real["passed"], f"Workflow contracts failed: {real['errors']}"
    for wf_name in ("ci.yml", "release.yml"):
        assert "TZ: UTC" in (REPO_ROOT / ".github" / "workflows" / wf_name).read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="tpm-wf-neg-") as td:
        root = Path(td)
        wf_dir = root / ".github" / "workflows"
        wf_dir.mkdir(parents=True)
        tracked = {"scripts/a.py"}

        (wf_dir / "no_env.yml").write_text(
            "name: X\njobs:\n  pub:\n    runs-on: ubuntu-latest\n    steps:\n      - run: gh release list --repo a/b\n",
            encoding="utf-8",
            newline="\n",
        )
        assert any("GH_REPO" in e for e in workflow_guards.evaluate_workflow_contracts(root, wf_dir, tracked, False)["errors"])
        (wf_dir / "no_env.yml").unlink()

        (wf_dir / "no_repo_flag.yml").write_text(
            "name: X\njobs:\n  pub:\n    env:\n      GH_REPO: a/b\n    steps:\n      - run: gh release list --limit 1\n",
            encoding="utf-8",
            newline="\n",
        )
        assert any("--repo" in e for e in workflow_guards.evaluate_workflow_contracts(root, wf_dir, tracked, False)["errors"])
        (wf_dir / "no_repo_flag.yml").unlink()

        (wf_dir / "bad_path.yml").write_text(
            "name: X\non:\n  push:\n    paths:\n      - 'nonexistent/**'\njobs:\n  j:\n    steps:\n      - run: echo ok\n",
            encoding="utf-8",
            newline="\n",
        )
        assert any("0 tracked files" in e for e in workflow_guards.evaluate_workflow_contracts(root, wf_dir, tracked, False)["errors"])
        (wf_dir / "bad_path.yml").unlink()

        (wf_dir / "crlf.yml").write_bytes(b"name: X\r\njobs:\r\n  j:\r\n    steps:\r\n      - run: echo ok\r\n")
        assert any("CR byte" in e for e in workflow_guards.evaluate_workflow_contracts(root, wf_dir, tracked, False)["errors"])

    # Simulate release.yml verify-tag script in isolated bash.
    bash = _find_git_bash()
    script_body = extract_verify_tag_script(REPO_ROOT / ".github" / "workflows" / "release.yml")
    with tempfile.TemporaryDirectory(prefix="tpm-rel-sim-") as td:
        tmp = Path(td)
        # Shim python3 -> current interpreter so Windows Microsoft Store python3 stub never exits 49.
        shim_dir = tmp / "bin"
        shim_dir.mkdir()
        (shim_dir / "python3").write_text(f'#!/usr/bin/env bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
        def _run_case(event: str, dry_in: str, ref_name: str, ref_type: str) -> tuple[int, str]:
            out_file = tmp / f"out_{event}_{dry_in}_{ref_name}.txt"
            env = {
                **os.environ,
                "PATH": f"{shim_dir.as_posix()}:{os.environ.get('PATH', '')}" if os.name != "nt" else f"{shim_dir};{os.environ.get('PATH', '')}",
                "EVENT_NAME": event,
                "INPUT_DRY_RUN": dry_in,
                "GITHUB_REF_NAME": ref_name,
                "REF_TYPE": ref_type,
                "GITHUB_OUTPUT": out_file.as_posix(),
            }
            r = subprocess.run([bash, "-c", script_body], cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False)
            return r.returncode, out_file.read_text(encoding="utf-8") if out_file.is_file() else ""

        rc, out = _run_case("workflow_dispatch", "true", "main", "branch")
        assert rc == 0 and "version=0.5.0" in out and "tag=v0.5.0" in out and "dry_run=true" in out
        assert _run_case("workflow_dispatch", "false", "main", "branch")[0] == 1
        assert _run_case("push", "", "v0.4.9", "tag")[0] == 1
        rc, out = _run_case("push", "", "v0.5.0", "tag")
        assert rc == 0 and "dry_run=false" in out


def test_swift_snapshot_v2_key_audit() -> None:
    contract = json.loads((REPO_ROOT / "rust/crates/tpm-ffi/contracts/snapshot_v2_contract.json").read_text(encoding="utf-8"))
    assert set(contract["legacy_fallback_keys"]) == LEGACY_FALLBACK_KEYS
    known_keys: set[str] = set()
    for obj in contract["objects"].values():
        known_keys.update(obj.get("required", {}).keys())
        known_keys.update(obj.get("optional", {}).keys())

    sw_dir = REPO_ROOT / "macos-app" / "Sources" / "TokenPlanMonitorApp"
    sources = [
        sw_dir / "FFIModelAdapter.swift",
        sw_dir / "FFIDashboardAdapter.swift",
    ]
    used_keys: set[str] = set()
    for p in sources:
        used_keys.update(re.findall(r'\["([a-zA-Z0-9_]+)"\]', p.read_text(encoding="utf-8")))
    agent_ops = (sw_dir / "FFIAgentOps.swift").read_text(encoding="utf-8").split("static func parseOnboardResult")[0]
    used_keys.update(re.findall(r'\["([a-zA-Z0-9_]+)"\]', agent_ops))

    unknown = used_keys - known_keys - LEGACY_FALLBACK_KEYS
    assert unknown == set(), f"Undocumented Swift snapshot keys: {sorted(unknown)}"
    assert (used_keys & LEGACY_FALLBACK_KEYS) <= LEGACY_FALLBACK_KEYS


def test_prefreeze_scan_and_design_tokens() -> None:
    pf = prefreeze_scan.run_prefreeze_scan(REPO_ROOT)
    assert pf["passed"], f"prefreeze_scan failed: {pf['errors']}"
    dt = check_design_tokens.run_design_token_checks(REPO_ROOT)
    assert dt["passed"], f"check_design_tokens failed: {dt['errors']}"

    with tempfile.TemporaryDirectory(prefix="tpm-scan-neg-") as td:
        tmp = Path(td)
        bad_script = tmp / "bad_ver.sh"
        bad_script.write_text("echo v0.4.0\n", encoding="utf-8", newline="\n")
        assert not prefreeze_scan.run_prefreeze_scan(REPO_ROOT, extra_scripts=[bad_script])["passed"]
        assert not prefreeze_scan.run_prefreeze_scan(REPO_ROOT, extra_paths=["scripts/does_not_exist.py"])["passed"]

        for hx in ("#C6CCD8", "#CFD6E3"):
            bad_tok = tmp / f"bad_{hx[1:]}.swift"
            bad_tok.write_text(f'let x = RGBA(hex: "{hx}")\n', encoding="utf-8", newline="\n")
            assert not check_design_tokens.run_design_token_checks(REPO_ROOT, extra_scan_files=[bad_tok])["passed"]
        assert not check_design_tokens.run_design_token_checks(REPO_ROOT, contrast_checks=["#C6CCD8:#FFFFFF:3.0"])["passed"]


def test_bundle_sync_roundtrip_and_tamper() -> None:
    bs_py = str(SCRIPTS_DIR / "bundle_sync.py")
    with tempfile.TemporaryDirectory(prefix="tpm-bundle-test-") as td:
        tmp = Path(td)
        src = tmp / "src"
        dst = tmp / "dst"
        init_temp_git_repo(src)
        (src / "a.txt").write_text("one\n", encoding="utf-8", newline="\n")
        c1 = commit_all(src, "c1")
        init_temp_git_repo(dst)
        subprocess.run(["git", "-C", str(dst), "fetch", str(src), "main:refs/heads/base"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(dst), "checkout", "base"], check=True, capture_output=True)

        (src / "a.txt").write_text("two\n", encoding="utf-8", newline="\n")
        c2 = commit_all(src, "c2")
        bundle = tmp / "sync.bundle"
        assert subprocess.run([sys.executable, bs_py, "create", "--repo", str(src), "--base", c1, "--head", "HEAD", "--out", str(bundle)], capture_output=True).returncode == 0
        assert subprocess.run([sys.executable, bs_py, "verify", "--repo", str(dst), "--bundle", str(bundle)], capture_output=True).returncode == 0
        assert subprocess.run([sys.executable, bs_py, "fetch", "--repo", str(dst), "--bundle", str(bundle), "--ref", "HEAD", "--branch", "synced"], capture_output=True).returncode == 0
        tip = subprocess.run(["git", "-C", str(dst), "rev-parse", "refs/heads/synced"], check=True, capture_output=True, text=True).stdout.strip()
        assert tip == c2

        data = bytearray(bundle.read_bytes())
        data[len(data) // 2] ^= 0x01
        bundle.write_bytes(bytes(data))
        assert subprocess.run([sys.executable, bs_py, "verify", "--repo", str(dst), "--bundle", str(bundle)], capture_output=True).returncode != 0
        assert subprocess.run([sys.executable, bs_py, "fetch", "--repo", str(dst), "--bundle", str(bundle), "--ref", "HEAD", "--branch", "bad"], capture_output=True).returncode != 0


def test_python_scripts_ruff_and_compileall() -> None:
    targets = sorted(SCRIPTS_DIR.glob("*.py")) + sorted(TESTS_DIR.glob("*.py"))
    assert targets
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
