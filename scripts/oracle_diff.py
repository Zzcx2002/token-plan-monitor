#!/usr/bin/env python3
"""Standalone offline Golden Oracle diff runner verifying Rust `tpm-oracle` against frozen fixtures.

Pure Python 3.11+ standard-library CLI with zero `src/token_plan_monitor` imports.
Validates `manifest.sha256` fail-closed before executing all 184 deterministic cases.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FIXTURES_DIR = REPO_ROOT / "rust" / "crates" / "tpm-oracle" / "fixtures"
EXPECTED_TOTAL_CASES = 184
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

SUITES: dict[str, str] = {
    "suite1_providers": "suite1-provider",
    "suite2_metered_readers": "suite2-metered-readers",
    "suite3_reconciler_stats": "suite3-reconciler-stats",
    "suite4_agents_orca": "suite4-agents-orca",
    "suite5_hookup": "suite5-hookup",
    "suite6_proxy": "suite6-proxy",
}


def _default_oracle_bin() -> Path:
    exe = "tpm-oracle.exe" if sys.platform == "win32" else "tpm-oracle"
    cargo_target = os.environ.get("CARGO_TARGET_DIR", "").strip()
    if cargo_target:
        return Path(cargo_target) / "release" / exe
    return REPO_ROOT / "rust" / "target" / "release" / exe


def _values_equal(expected_val: Any, actual_val: Any) -> bool:
    if type(expected_val) is bool or type(actual_val) is bool:
        return type(expected_val) is type(actual_val) and expected_val == actual_val
    if isinstance(expected_val, (int, float)) and isinstance(actual_val, (int, float)):
        return expected_val == actual_val or abs(float(expected_val) - float(actual_val)) <= 1e-12
    if type(expected_val) is not type(actual_val):
        return False
    if isinstance(expected_val, dict):
        if set(expected_val.keys()) != set(actual_val.keys()):
            return False
        return all(_values_equal(expected_val[k], actual_val[k]) for k in expected_val)
    if isinstance(expected_val, list):
        if len(expected_val) != len(actual_val):
            return False
        return all(_values_equal(a, b) for a, b in zip(expected_val, actual_val))
    return expected_val == actual_val


def _format_diff(expected_out: Any, rs_out: Any, label: str) -> str:
    exp_lines = json.dumps(expected_out, ensure_ascii=False, indent=2, sort_keys=True).splitlines(keepends=True)
    rs_lines = json.dumps(rs_out, ensure_ascii=False, indent=2, sort_keys=True).splitlines(keepends=True)
    return "".join(difflib.unified_diff(exp_lines, rs_lines, fromfile=f"expected/{label}", tofile=f"rust/{label}"))


def _run_rust_oracle(oracle_bin: Path, subcmd: str, case_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [str(oracle_bin), subcmd, "--file", str(case_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"tpm-oracle {subcmd} failed (exit {proc.returncode}) on {case_path.name}: {proc.stderr.strip()}"
        )
    return json.loads(proc.stdout)


def _verify_and_load_fixtures(fixtures_dir: Path) -> dict[str, dict[str, Any]]:
    manifest_path = fixtures_dir / "manifest.sha256"
    if not manifest_path.is_file():
        raise ValueError(f"missing manifest file: {manifest_path}")
    manifest_raw = manifest_path.read_bytes()
    if b"\r" in manifest_raw:
        raise ValueError(f"CR byte detected in {manifest_path}")
    if not manifest_raw.endswith(b"\n"):
        raise ValueError(f"missing trailing LF in {manifest_path}")

    entries: list[tuple[str, str]] = []
    for lineno, line in enumerate(manifest_raw.decode("utf-8").splitlines(), 1):
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise ValueError(f"malformed manifest line {lineno}: {line!r}")
        sha, rel = parts
        if not _HEX64_RE.match(sha):
            raise ValueError(f"invalid SHA-256 on line {lineno}: {sha!r}")
        if "\\" in rel or rel.startswith("/") or ".." in rel.split("/"):
            raise ValueError(f"invalid relative path on line {lineno}: {rel!r}")
        entries.append((rel, sha))

    manifest_rels = [rel for rel, _ in entries]
    if manifest_rels != sorted(manifest_rels):
        raise ValueError("manifest.sha256 entries are not sorted")
    if len(manifest_rels) != len(set(manifest_rels)):
        raise ValueError("manifest.sha256 contains duplicate paths")

    actual_rels = sorted(p.relative_to(fixtures_dir).as_posix() for p in fixtures_dir.rglob("*.json"))
    if manifest_rels != actual_rels:
        raise ValueError(f"manifest JSON set mismatch: manifest={manifest_rels} actual={actual_rels}")

    loaded: dict[str, dict[str, Any]] = {}
    total_cases = 0
    for rel, expected_sha in entries:
        fpath = fixtures_dir / rel
        raw = fpath.read_bytes()
        if b"\r" in raw:
            raise ValueError(f"CR byte detected in fixture {rel}")
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch for {rel}: expected {expected_sha}, got {actual_sha}")

        doc = json.loads(raw.decode("utf-8"))
        if doc.get("schema_version") != 1:
            raise ValueError(f"unsupported schema_version in {rel}: {doc.get('schema_version')!r}")
        suite = doc.get("suite")
        if not isinstance(suite, str) or suite not in SUITES:
            raise ValueError(f"unknown suite in {rel}: {suite!r}")
        if suite in loaded:
            raise ValueError(f"duplicate suite entry: {suite}")
        subcmd = doc.get("subcommand")
        if subcmd != SUITES[suite]:
            raise ValueError(f"subcommand mismatch for {suite}: {subcmd!r} != {SUITES[suite]!r}")
        cases = doc.get("cases")
        if not isinstance(cases, list) or len(cases) != doc.get("case_count"):
            raise ValueError(f"case_count mismatch in {rel}")
        loaded[suite] = doc
        total_cases += len(cases)

    if set(loaded.keys()) != set(SUITES.keys()):
        raise ValueError(f"suite set mismatch: got {sorted(loaded.keys())}, expected {sorted(SUITES.keys())}")
    if total_cases != EXPECTED_TOTAL_CASES:
        raise ValueError(f"expected {EXPECTED_TOTAL_CASES} total cases, got {total_cases}")
    return loaded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Golden Oracle diff runner against frozen static fixtures")
    parser.add_argument("--suite", action="append", choices=sorted(SUITES), help="Suite(s) to execute")
    parser.add_argument("--all", action="store_true", help="Run all registered suites")
    parser.add_argument("--oracle-bin", type=Path, default=_default_oracle_bin(), help="Path to tpm-oracle binary")
    parser.add_argument(
        "--fixtures-dir",
        type=Path,
        default=DEFAULT_FIXTURES_DIR,
        help="Frozen static fixtures directory",
    )
    args = parser.parse_args(argv)

    if not args.oracle_bin.is_file():
        print(f"ERROR: tpm-oracle binary not found at {args.oracle_bin}", file=sys.stderr)
        print("Build it with: cargo build --manifest-path rust/Cargo.toml --release -p tpm-oracle", file=sys.stderr)
        return 1

    try:
        suites_data = _verify_and_load_fixtures(args.fixtures_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: fixture verification failed: {exc}", file=sys.stderr)
        return 1

    selected = list(SUITES) if (args.all or not args.suite) else list(dict.fromkeys(args.suite))
    total_fixtures = 0
    total_diffs = 0

    with tempfile.TemporaryDirectory(prefix="tpm-oracle-offline-") as tmp_str:
        tmp_dir = Path(tmp_str)
        for suite_name in selected:
            doc = suites_data[suite_name]
            subcmd = SUITES[suite_name]
            cases = doc["cases"]
            suite_diffs = 0
            for case in cases:
                total_fixtures += 1
                cid = case["id"]
                case_in = {"id": cid, "op": case["op"], "input": case["input"]}
                case_path = tmp_dir / f"{suite_name}__{cid}.json"
                case_path.write_bytes(
                    (json.dumps(case_in, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
                )
                rs_out = _run_rust_oracle(args.oracle_bin, subcmd, case_path)
                if not _values_equal(case["expected"], rs_out):
                    suite_diffs += 1
                    total_diffs += 1
                    print(f"DIFF [{suite_name}/{cid}] ({case.get('op')}):")
                    print(_format_diff(case["expected"], rs_out, f"{suite_name}/{cid}"))
            print(f"[{suite_name}] {len(cases)} fixtures, {suite_diffs} diff")

    print(f"TOTAL: {total_fixtures} fixtures, {total_diffs} diff")
    if set(selected) == set(SUITES) and total_fixtures != EXPECTED_TOTAL_CASES:
        print(f"ERROR: expected {EXPECTED_TOTAL_CASES} fixtures, executed {total_fixtures}", file=sys.stderr)
        return 1
    return 0 if total_diffs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
