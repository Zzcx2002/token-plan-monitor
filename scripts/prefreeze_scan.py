#!/usr/bin/env python3
"""Stdlib-only pre-freeze scanner for semver drift, dead repo paths, LF blobs, and leaks."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

ALLOWLISTED_M4_SCRIPTS = frozenset(
    {
        "rust/scripts/cutover_to_rust.ps1",
        "rust/scripts/rollback_to_python.ps1",
        "rust/scripts/test_m4_cutover_rollback.ps1",
    }
)
SCAN_SCRIPT_DIRS = (
    "scripts",
    "rust/scripts",
    "macos-app/scripts",
    "site/scripts",
    ".github/workflows",
)
SCRIPT_EXTS = frozenset({".py", ".ps1", ".sh", ".mjs", ".js", ".yml", ".yaml"})
APP_SEMVER_RE = re.compile(r"(?<![\w.])(?:v)?(0\.\d+\.\d+)(?:\.\d+)?(?![\w.])")
MD_LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
CONCRETE_USER_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\|/Users/(?!\|)[A-Za-z0-9._-]+/)"
)
PERSONAL_TOKENS = ("zcx1219", "a12250")


def _strip_dot_slash(raw: str) -> str:
    norm = raw.strip().strip('"').replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _tracked_files(repo_root: Path) -> set[str]:
    if not (repo_root / ".git").exists():
        return {p.relative_to(repo_root).as_posix() for p in repo_root.rglob("*") if p.is_file()}
    cmd = [
        "git",
        "-C",
        str(repo_root),
        "-c",
        "core.quotepath=false",
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        raise RuntimeError(f"git ls-files failed (exit {res.returncode}): {res.stderr.strip()}")
    return {_strip_dot_slash(ln) for ln in res.stdout.splitlines() if ln.strip()}


def _git_unstaged(repo_root: Path) -> set[str]:
    if not (repo_root / ".git").exists():
        return set()
    cmd = ["git", "-C", str(repo_root), "-c", "core.quotepath=false", "diff", "--name-only"]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        return set()
    return {_strip_dot_slash(ln) for ln in res.stdout.splitlines() if ln.strip()}


def _git_index_blob(repo_root: Path, rel: str) -> bytes | None:
    cmd = ["git", "-C", str(repo_root), "cat-file", "-p", f":{rel}"]
    res = subprocess.run(cmd, capture_output=True, check=False)
    return res.stdout if res.returncode == 0 else None


def read_workspace_version(repo_root: Path) -> str:
    cargo_toml = repo_root / "rust" / "Cargo.toml"
    data = tomllib.loads(cargo_toml.read_text(encoding="utf-8"))
    ver = data["workspace"]["package"]["version"]
    if not isinstance(ver, str) or not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        raise ValueError(f"Invalid [workspace.package].version: {ver!r}")
    return ver


def _path_exists(rel: str, tracked: set[str]) -> bool:
    norm = _strip_dot_slash(rel)
    if norm in tracked:
        return True
    prefix = norm.rstrip("/") + "/"
    return any(tf.startswith(prefix) for tf in tracked)


def scan_semvers_in_file(path: Path, rel: str, current_version: str) -> list[str]:
    if rel in ALLOWLISTED_M4_SCRIPTS:
        return []
    hits: list[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for idx, line in enumerate(text.splitlines(), 1):
        for m in APP_SEMVER_RE.finditer(line):
            ver = m.group(1)
            if ver != current_version:
                hits.append(f"{rel}:{idx}: stale/mismatched semver '{m.group(0)}' != '{current_version}'")
    return hits


def _scan_leaks(path: Path, rel: str) -> list[str]:
    hits: list[str] = []
    if rel == "scripts/prefreeze_scan.py":
        return hits
    arrow = chr(0x2192)
    text = path.read_text(encoding="utf-8", errors="replace")
    for idx, line in enumerate(text.splitlines(), 1):
        if arrow in line and "chr(0x2192)" not in line:
            hits.append(f"{rel}:{idx}: contains U+2192 arrow")
        for tok in PERSONAL_TOKENS:
            if tok in line:
                hits.append(f"{rel}:{idx}: personal token leak '{tok}'")
        if CONCRETE_USER_PATH_RE.search(line):
            hits.append(f"{rel}:{idx}: concrete personal path leak")
    return hits


def _check_policy_and_ledger_paths(repo_root: Path, tracked: set[str]) -> list[str]:
    errors: list[str] = []
    pol_path = repo_root / "scripts" / "precheck_policy.json"
    if pol_path.is_file():
        pol = json.loads(pol_path.read_text(encoding="utf-8"))
        ffi = pol.get("ffi_abi", {})
        for key in ("header_path", "runtime_no_serialize_dir", "glass_effect_allowed_path"):
            val = ffi.get(key)
            if isinstance(val, str) and not _path_exists(val, tracked):
                errors.append(f"precheck_policy.json ffi_abi.{key}: missing {val}")
        for entry in pol.get("authorized_ignores", []):
            p = entry.get("path") if isinstance(entry, dict) else None
            if isinstance(p, str) and not _path_exists(p, tracked):
                errors.append(f"precheck_policy.json authorized_ignores: missing {p}")
        for scope, entries in pol.get("wave_scope_allowed_paths", {}).items():
            for p in entries:
                if isinstance(p, str) and not _path_exists(p, tracked):
                    errors.append(f"precheck_policy.json wave_scope_allowed_paths.{scope}: missing {p}")

    ledger_path = repo_root / "docs" / "carryover-ledger.json"
    if ledger_path.is_file():
        doc = json.loads(ledger_path.read_text(encoding="utf-8"))
        for item in doc.get("items", []):
            iid = item.get("id", "unknown")
            for fp in item.get("files", []):
                if not _path_exists(fp, tracked):
                    errors.append(f"carryover-ledger.json {iid}: missing {fp}")

    dev_md = repo_root / "docs" / "development.md"
    if dev_md.is_file():
        for idx, line in enumerate(dev_md.read_text(encoding="utf-8").splitlines(), 1):
            for m in MD_LINK_RE.finditer(line):
                href = m.group(1)
                if href.startswith(("http://", "https://", "mailto:")):
                    continue
                target = (dev_md.parent / href).resolve()
                if not target.is_relative_to(repo_root.resolve()):
                    errors.append(f"docs/development.md:{idx}: link escapes repo: {href}")
                    continue
                rel_target = target.relative_to(repo_root.resolve()).as_posix()
                if not _path_exists(rel_target, tracked):
                    errors.append(f"docs/development.md:{idx}: broken link: {href} -> {rel_target}")
    return errors


def _check_lf_blobs(repo_root: Path, tracked: set[str]) -> list[str]:
    errors: list[str] = []
    unstaged = _git_unstaged(repo_root)
    is_git = (repo_root / ".git").exists()
    pinned = sorted(
        rel
        for rel in tracked
        if rel.endswith(".sh") or (rel.startswith(".github/workflows/") and rel.endswith(".yml"))
    )
    for rel in pinned:
        full = repo_root / rel
        if not full.is_file():
            continue
        if is_git:
            blob = _git_index_blob(repo_root, rel)
            if blob is not None:
                if b"\r" in blob:
                    errors.append(f"LF violation in git index blob: {rel}")
                if rel in unstaged and b"\r" in full.read_bytes():
                    errors.append(f"LF violation in modified working-tree file: {rel}")
            elif b"\r" in full.read_bytes():
                errors.append(f"LF violation in untracked file: {rel}")
        elif b"\r" in full.read_bytes():
            errors.append(f"LF violation: {rel}")
    return errors


def run_prefreeze_scan(
    repo_root: Path,
    extra_scripts: list[Path] | None = None,
    extra_paths: list[str] | None = None,
) -> dict[str, Any]:
    root = repo_root.resolve()
    version = read_workspace_version(root)
    tracked = _tracked_files(root)
    errors: list[str] = []
    scanned_scripts = 0

    for rel_dir in SCAN_SCRIPT_DIRS:
        base = root / rel_dir
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in SCRIPT_EXTS:
                continue
            rel = p.relative_to(root).as_posix()
            scanned_scripts += 1
            errors.extend(scan_semvers_in_file(p, rel, version))
            if rel.startswith("scripts/") or rel.startswith(".github/workflows/"):
                errors.extend(_scan_leaks(p, rel))

    wf_doc = root / "docs" / "workflow-contract.md"
    if wf_doc.is_file():
        errors.extend(_scan_leaks(wf_doc, "docs/workflow-contract.md"))

    for ep in extra_scripts or []:
        if not ep.is_file():
            errors.append(f"Missing extra script: {ep}")
            continue
        rel = ep.resolve().relative_to(root).as_posix() if ep.resolve().is_relative_to(root) else ep.name
        scanned_scripts += 1
        errors.extend(scan_semvers_in_file(ep, rel, version))
        errors.extend(_scan_leaks(ep, rel))

    for raw_p in extra_paths or []:
        if not _path_exists(raw_p, tracked):
            errors.append(f"extra-path missing in repo: {raw_p}")

    errors.extend(_check_policy_and_ledger_paths(root, tracked))
    errors.extend(_check_lf_blobs(root, tracked))
    return {
        "passed": len(errors) == 0,
        "version": version,
        "scanned_scripts": scanned_scripts,
        "allowlisted_m4_scripts": sorted(ALLOWLISTED_M4_SCRIPTS),
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Pre-freeze version, path, LF, and leak scanner.")
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--extra-script", action="append", default=[])
    ap.add_argument("--extra-path", action="append", default=[])
    args = ap.parse_args()
    res = run_prefreeze_scan(
        Path(args.repo_root),
        extra_scripts=[Path(p) for p in args.extra_script],
        extra_paths=list(args.extra_path),
    )
    if res["passed"]:
        print(f"PREFREEZE_SCAN PASS version={res['version']} scanned_scripts={res['scanned_scripts']} allowlisted_m4=3")
        return 0
    print(f"PREFREEZE_SCAN FAIL ({len(res['errors'])} error(s)):")
    for err in res["errors"]:
        print(f"  - {err}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
