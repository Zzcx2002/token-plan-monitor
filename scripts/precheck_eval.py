#!/usr/bin/env python3
"""Shared stdlib-only precheck evaluator driven by scripts/precheck_policy.json."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

SKIPPED_STATUSES = frozenset({"skipped", "skipped_non_win_host"})


def strip_dot_slash(raw: str) -> str:
    norm = raw.strip().strip('"').replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def run_git(repo_root: Path, args: list[str]) -> str:
    cmd = ["git", "-C", str(repo_root), "-c", "core.quotepath=false", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed (exit {res.returncode}): {res.stderr.strip()}")
    return res.stdout


def load_policy(policy_path: Path) -> dict[str, Any]:
    return json.loads(policy_path.read_text(encoding="utf-8"))


def normalize_wave_scope(raw_scope: str, policy: dict[str, Any]) -> str:
    candidate = (raw_scope or policy["default_wave_scope"]).strip().lower()
    aliases: dict[str, str] = policy.get("scope_aliases", {})
    candidate = aliases.get(candidate, candidate)
    if candidate not in policy["wave_scopes"]:
        valid = ", ".join(sorted(policy["wave_scopes"]))
        raise ValueError(f"Invalid wave_scope '{raw_scope}' (expected one of: {valid})")
    return candidate


def load_extra_rules(extra_arg: str) -> list[str]:
    if not extra_arg.strip():
        return []
    p = Path(extra_arg)
    if p.is_file():
        return [
            ln.strip()
            for ln in p.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
    return [part.strip() for part in extra_arg.split(",") if part.strip()]


def matches_rule_list(rel_path: str, rules: list[str]) -> bool:
    norm = strip_dot_slash(rel_path)
    norm_l = norm.lower()
    for raw_rule in rules:
        rule = strip_dot_slash(raw_rule)
        if not rule or rule.startswith("#"):
            continue
        rule_l = rule.lower()
        if rule.endswith("/**"):
            if norm_l.startswith(rule_l[:-2]):
                return True
        elif rule.endswith("/"):
            if norm_l.startswith(rule_l):
                return True
        elif "*" in rule or "?" in rule:
            if "/" not in rule:
                if "/" not in norm and fnmatch.fnmatch(norm_l, rule_l):
                    return True
            elif fnmatch.fnmatch(norm_l, rule_l):
                return True
        elif norm_l == rule_l:
            return True
    return False


def collect_changed_files(repo_root: Path, base_sha: str) -> tuple[list[str], list[str]]:
    changed: set[str] = set()
    for diff_args in (
        ["diff", "-M", "-C", "-C", "--name-status", f"{base_sha}...HEAD"],
        ["diff", "-M", "-C", "-C", "--name-status"],
        ["diff", "-M", "-C", "-C", "--cached", "--name-status"],
    ):
        for ln in run_git(repo_root, diff_args).splitlines():
            if not ln.strip():
                continue
            cols = ln.split("\t")
            if len(cols) < 2:
                continue
            status = cols[0].strip()
            if status.startswith("R") and len(cols) >= 3:
                changed.add(strip_dot_slash(cols[1]))
                changed.add(strip_dot_slash(cols[2]))
            elif status.startswith("C") and len(cols) >= 3:
                changed.add(strip_dot_slash(cols[2]))
            else:
                changed.add(strip_dot_slash(cols[1]))

    for ln in run_git(repo_root, ["status", "--porcelain", "-uall"]).splitlines():
        if len(ln) < 4:
            continue
        xy = ln[:2]
        rest = ln[3:].strip()
        if xy == "??":
            changed.add(strip_dot_slash(rest))
        elif " -> " in rest:
            for side in rest.split(" -> "):
                changed.add(strip_dot_slash(side))
        else:
            changed.add(strip_dot_slash(rest))

    untracked = [
        strip_dot_slash(ln)
        for ln in run_git(repo_root, ["ls-files", "--others", "--exclude-standard"]).splitlines()
        if ln.strip()
    ]
    changed.update(untracked)
    return sorted(p for p in changed if p), sorted(set(untracked))


def evaluate_loc(repo_root: Path, policy: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    loc_cfg = policy["loc"]
    soft = int(loc_cfg["soft_limit"])
    max_over = int(loc_cfg["max_over_600"])
    hard = int(loc_cfg["hard_limit"])
    over_600: list[dict[str, Any]] = []
    over_2000: list[dict[str, Any]] = []
    counts = {"rust": 0, "swift": 0}
    over_counts = {"rust": 0, "swift": 0}

    for entry in loc_cfg["scan_roots"]:
        root = repo_root / entry["dir"]
        if not root.is_dir():
            continue
        label = str(entry["label"])
        for path in sorted(root.rglob(entry["glob"])):
            if not path.is_file():
                continue
            counts[label] = counts.get(label, 0) + 1
            n_lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
            rel = path.relative_to(repo_root).as_posix()
            if n_lines > hard:
                over_counts[label] = over_counts.get(label, 0) + 1
                over_2000.append({"path": rel, "lines": n_lines})
            elif n_lines > soft:
                over_counts[label] = over_counts.get(label, 0) + 1
                over_600.append({"path": rel, "lines": n_lines})

    total_over = over_counts.get("rust", 0) + over_counts.get("swift", 0)
    passed = total_over <= max_over and len(over_2000) == 0
    summary = {
        "scanned_rust": counts.get("rust", 0),
        "scanned_swift": counts.get("swift", 0),
        "rust_over_600": over_counts.get("rust", 0),
        "swift_over_600": over_counts.get("swift", 0),
        "total_over_600": total_over,
        "over_2000_count": len(over_2000),
        "over_600": over_600,
        "over_2000": over_2000,
    }
    detail = (
        f"total_over_600={total_over} (<={max_over}), over_2000={len(over_2000)}"
        if passed
        else f"LOC gate failed: total_over_600={total_over}, over_2000={len(over_2000)}"
    )
    gate = {
        "passed": passed,
        "total_over_600": total_over,
        "over_2000_count": len(over_2000),
        "detail": detail,
    }
    return gate, summary


def is_banned_scan_target(rel: str) -> bool:
    norm = strip_dot_slash(rel)
    if norm.startswith("scripts/precheck") or norm.startswith("tests/") or "/tests/" in norm:
        return False
    if norm.startswith("rust/crates/tpm-win/src/") and norm.endswith(".rs"):
        leaf = os.path.basename(norm)
        return not (leaf == "tests.rs" or leaf.endswith("_tests.rs") or leaf.endswith("_test.rs"))
    if norm.startswith("macos-app/Sources/") and norm.endswith(".swift"):
        return True
    if norm.startswith("site/src/"):
        return True
    return fnmatch.fnmatch(os.path.basename(norm), "README*.md") and "/" not in norm


def evaluate_banned_terms(repo_root: Path, base_sha: str, untracked: list[str]) -> dict[str, Any]:
    pat_arrow = re.escape(chr(0x2192))
    pat_fourth = re.escape(chr(0x7F13) + chr(0x5B58) + chr(0x5199))
    pat_oc = r"\b" + chr(0x4F) + chr(0x43) + r"\b"
    banned_re = re.compile(f"({pat_arrow}|{pat_fourth}|{pat_oc})")

    hits: list[str] = []
    for diff_args in (["diff", "-U0", f"{base_sha}...HEAD"], ["diff", "-U0"], ["diff", "--cached", "-U0"]):
        cur_file = ""
        for ln in run_git(repo_root, diff_args).splitlines():
            if ln.startswith("+++ b/"):
                cur_file = strip_dot_slash(ln[6:])
            elif ln.startswith("+++ /dev/null"):
                cur_file = ""
            elif ln.startswith("+") and not ln.startswith("+++") and cur_file and is_banned_scan_target(cur_file):
                text = ln[1:]
                if not text.lstrip().startswith("//") and banned_re.search(text):
                    hits.append(f"{cur_file}: {text[:80]}")

    for rel in untracked:
        if not is_banned_scan_target(rel):
            continue
        p = repo_root / rel
        if p.is_file():
            for text in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if not text.lstrip().startswith("//") and banned_re.search(text):
                    hits.append(f"{rel}: {text[:80]}")

    passed = len(hits) == 0
    return {
        "passed": passed,
        "hits": hits[:20],
        "detail": "0 banned-term hits" if passed else f"Found {len(hits)} banned-term hit(s)",
    }


def _strip_line_comment(line: str) -> str:
    idx = line.find("//")
    return line if idx < 0 else line[:idx]


def evaluate_hygiene(repo_root: Path, base_sha: str, changed: list[str], policy: dict[str, Any]) -> dict[str, Any]:
    authorized = {
        (strip_dot_slash(item["path"]), item["attribute"].strip())
        for item in policy.get("authorized_ignores", [])
    }
    unauth_ignores: list[str] = []
    ignore_re = re.compile(r"^\s*#\[(?:ignore\b|cfg_attr\([^]]*\bignore\b)")
    crates_dir = repo_root / "rust" / "crates"
    if crates_dir.is_dir():
        for p in sorted(crates_dir.rglob("*.rs")):
            rel = p.relative_to(repo_root).as_posix()
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("//"):
                    continue
                if ignore_re.match(line) and (rel, stripped) not in authorized:
                    unauth_ignores.append(f"{rel}:{idx}: {stripped}")

    swift_disabled: list[str] = []
    disabled_re = re.compile(r"@Test\([^)]*\.disabled\b|\bXCTSkip\s*\(")
    sw_tests = repo_root / "macos-app" / "Tests"
    if sw_tests.is_dir():
        for p in sorted(sw_tests.rglob("*.swift")):
            rel = p.relative_to(repo_root).as_posix()
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                code = _strip_line_comment(line)
                if disabled_re.search(code):
                    swift_disabled.append(f"{rel}:{idx}: {line.strip()[:80]}")

    abi_cfg = policy["ffi_abi"]
    allowed_glass = strip_dot_slash(abi_cfg["glass_effect_allowed_path"])
    glass_hits: list[str] = []
    glass_re = re.compile(r"\.glassEffect\s*\(")
    sw_src = repo_root / "macos-app" / "Sources"
    if sw_src.is_dir():
        for p in sorted(sw_src.rglob("*.swift")):
            rel = p.relative_to(repo_root).as_posix()
            if rel == allowed_glass:
                continue
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                code = _strip_line_comment(line)
                if glass_re.search(code):
                    glass_hits.append(f"{rel}:{idx}: {line.strip()[:80]}")

    header_rel = strip_dot_slash(abi_cfg["header_path"])
    header_changed = header_rel in changed
    header_path = repo_root / header_rel
    abi_ok = False
    abi_issues: list[str] = []
    if header_changed:
        abi_issues.append(f"{header_rel} modified relative to {base_sha[:8]}")
    if header_path.is_file():
        hdr_text = header_path.read_text(encoding="utf-8", errors="replace")
        ver_m = re.search(r"^\s*#define\s+TPM_FFI_ABI_VERSION\s+(\d+)u?\b", hdr_text, re.MULTILINE)
        got_ver = int(ver_m.group(1)) if ver_m else -1
        if got_ver != int(abi_cfg["abi_version"]):
            abi_issues.append(f"TPM_FFI_ABI_VERSION={got_ver} != {abi_cfg['abi_version']}")
        expected_syms = set(abi_cfg["prod_symbols"]) | set(abi_cfg["probe_symbols"])
        code_lines = "\n".join(_strip_line_comment(ln) for ln in hdr_text.splitlines())
        found_syms = set(re.findall(r"\b(tpm_(?:ffi|runtime|str)_[a-z0-9_]+)\s*\(", code_lines))
        if found_syms != expected_syms:
            missing = sorted(expected_syms - found_syms)
            extra = sorted(found_syms - expected_syms)
            abi_issues.append(f"ABI symbols drift missing={missing} extra={extra}")
        abi_ok = len(abi_issues) == 0
    else:
        abi_issues.append(f"Missing header {header_rel}")

    rt_dir = repo_root / abi_cfg["runtime_no_serialize_dir"]
    rt_ser_hits: list[str] = []
    ser_re = re.compile(r"\b(?:serde::)?Serialize\b")
    if rt_dir.is_dir():
        for p in sorted(rt_dir.rglob("*.rs")):
            rel = p.relative_to(repo_root).as_posix()
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                code = _strip_line_comment(line)
                if ser_re.search(code):
                    rt_ser_hits.append(f"{rel}:{idx}: {line.strip()[:80]}")

    passed = (
        not unauth_ignores
        and not swift_disabled
        and not glass_hits
        and abi_ok
        and not rt_ser_hits
    )
    parts = [
        f"unauth_ignores={len(unauth_ignores)}",
        f"swift_disabled={len(swift_disabled)}",
        f"glass_outside={len(glass_hits)}",
        f"abi_v{abi_cfg['abi_version']}_ok={abi_ok}",
        f"runtime_serialize={len(rt_ser_hits)}",
    ]
    return {
        "passed": passed,
        "unauthorized_ignores": unauth_ignores,
        "swift_disabled_tests": swift_disabled,
        "glass_effect_outside": glass_hits,
        "abi_issues": abi_issues,
        "runtime_serialize_hits": rt_ser_hits,
        "detail": ", ".join(parts),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate TokenPlanMonitor precheck policy and emit JSON receipt.")
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--base-ref", required=True)
    ap.add_argument("--base-sha", required=True)
    ap.add_argument("--head-sha", required=True)
    ap.add_argument("--mode", choices=("fast", "full"), required=True)
    ap.add_argument("--wave-scope", default="")
    ap.add_argument("--extra-blacklist", default="")
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--gates-in", required=True)
    ap.add_argument("--binary-sha256", default="")
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    policy = load_policy(Path(args.policy))
    wave_scope = normalize_wave_scope(args.wave_scope, policy)
    extra_rules = load_extra_rules(args.extra_blacklist)
    exemptions = {
        strip_dot_slash(r).lower()
        for r in policy.get("wave_scope_exemptions", {}).get(wave_scope, [])
    }
    rules = (
        [
            r
            for r in policy["permanent_blacklist"]
            if strip_dot_slash(r).lower() not in exemptions
        ]
        + list(policy["wave_scopes"][wave_scope])
        + extra_rules
    )

    gates_in: dict[str, Any] = json.loads(Path(args.gates_in).read_text(encoding="utf-8-sig"))
    changed, untracked = collect_changed_files(repo_root, args.base_sha)
    loc_gate, loc_summary = evaluate_loc(repo_root, policy)

    blacklist_hits = [cf for cf in changed if matches_rule_list(cf, rules)]
    bl_passed = len(blacklist_hits) == 0
    bl_gate = {
        "passed": bl_passed,
        "wave_scope": wave_scope,
        "changed_count": len(changed),
        "hits": blacklist_hits,
        "exempted_brand_icons": [],
        "detail": (
            f"0 blacklist hits (wave_scope={wave_scope})"
            if bl_passed
            else f"Blacklist touched: {', '.join(blacklist_hits)}"
        ),
    }

    banned_gate = evaluate_banned_terms(repo_root, args.base_sha, untracked)
    hygiene_gate = evaluate_hygiene(repo_root, args.base_sha, changed, policy)
    changed_pngs = [cf for cf in changed if cf.lower().endswith(".png")]

    rel_in = gates_in["release_win"]
    if rel_in.get("status") in SKIPPED_STATUSES:
        rel_gate = {
            "passed": None,
            "status": rel_in["status"],
            "bytes": int(rel_in.get("bytes", 0)),
            "detail": str(rel_in.get("detail", "")),
        }
    else:
        rel_gate = {
            "passed": bool(rel_in.get("passed", False)),
            "status": str(rel_in.get("status", "failed")),
            "bytes": int(rel_in.get("bytes", 0)),
            "detail": str(rel_in.get("detail", "")),
        }

    gates = {
        "fmt_clippy": gates_in["fmt_clippy"],
        "loc": loc_gate,
        "blacklist": bl_gate,
        "banned_terms": banned_gate,
        "hygiene": hygiene_gate,
        "oracle": gates_in["oracle"],
        "release_win": rel_gate,
    }
    skipped_gates = [name for name, g in gates.items() if g.get("status") in SKIPPED_STATUSES]
    active_results = [g["passed"] is True for name, g in gates.items() if name not in skipped_gates]
    overall_passed = bool(active_results) and all(active_results)

    receipt: dict[str, Any] = {
        "policy_version": policy.get("schema_version", 1),
        "base_ref": args.base_ref,
        "base_sha": args.base_sha,
        "head_sha": args.head_sha,
        "mode": args.mode,
        "wave_scope": wave_scope,
        "overall_passed": overall_passed,
        "skipped_gates": skipped_gates,
        "gates": gates,
        "loc": loc_summary,
        "changed_pngs": changed_pngs,
        "exempted_brand_icons": [],
        "binary_sha256": args.binary_sha256 or None,
    }
    canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    receipt_sha = hashlib.sha256(canonical).hexdigest()
    receipt["receipt_sha256"] = receipt_sha

    out_path = Path(args.receipt)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(
        f"PRECHECK overall_passed={str(overall_passed).lower()} mode={args.mode} "
        f"wave_scope={wave_scope} skipped={','.join(skipped_gates) or 'none'} "
        f"receipt={out_path} receipt_sha256={receipt_sha}"
    )
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
