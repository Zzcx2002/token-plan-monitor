#!/usr/bin/env python3
"""Shared stdlib-only guards for policy blacklists, carryover ledger, and workflow contracts."""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
from pathlib import Path
from typing import Any

MAX_CARRYOVER_OPEN_CAP = 10
BINARY_LEDGER_STATUSES = frozenset({"open", "closed"})
ALLOWED_PATH_WILDCARDS = ("*", "?", "[", "]")
GH_CMD_RE = re.compile(r"(?:^|[;&|]\s*|\$\(\s*|!\s*|(?:if|elif|while|then|else|do)\s+)gh(?:\s+|$)")


def strip_dot_slash(raw: str) -> str:
    norm = raw.strip().strip('"').replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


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


def get_tracked_files(repo_root: Path) -> set[str]:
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
    return {strip_dot_slash(ln) for ln in res.stdout.splitlines() if ln.strip()}


def _git_modified_unstaged(repo_root: Path) -> set[str]:
    cmd = ["git", "-C", str(repo_root), "-c", "core.quotepath=false", "diff", "--name-only"]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        return set()
    return {strip_dot_slash(ln) for ln in res.stdout.splitlines() if ln.strip()}


def _git_index_blob(repo_root: Path, rel_path: str) -> bytes | None:
    cmd = ["git", "-C", str(repo_root), "cat-file", "-p", f":{rel_path}"]
    res = subprocess.run(cmd, capture_output=True, check=False)
    if res.returncode != 0:
        return None
    return res.stdout


def extract_policy_blacklists(policy: dict[str, Any]) -> tuple[list[str], list[str], int]:
    """Return (core_rules, version_rules, schema_version) with v1 permanent_blacklist compat."""
    ver = int(policy.get("schema_version", 1))
    if "core_behavior_blacklist" in policy or "version_and_release_linked_blacklist" in policy:
        core_raw = policy.get("core_behavior_blacklist")
        version_raw = policy.get("version_and_release_linked_blacklist")
        if not isinstance(core_raw, list) or not isinstance(version_raw, list):
            raise ValueError("v2 policy requires list core_behavior_blacklist and version_and_release_linked_blacklist")
        return [str(x) for x in core_raw], [str(x) for x in version_raw], ver
    perm = policy.get("permanent_blacklist")
    if isinstance(perm, list):
        return [str(x) for x in perm], [], ver
    raise ValueError("Policy missing v2 split blacklists or v1 permanent_blacklist")


def validate_allowed_paths(policy: dict[str, Any]) -> list[str]:
    """Reject wildcards, traversal, trailing slashes, or core_behavior_blacklist overlap."""
    core_rules, _, _ = extract_policy_blacklists(policy)
    allowed_map = policy.get("wave_scope_allowed_paths", {})
    if not isinstance(allowed_map, dict):
        return ["wave_scope_allowed_paths must be an object"]
    errors: list[str] = []
    for scope, entries in allowed_map.items():
        if not isinstance(entries, list):
            errors.append(f"wave_scope_allowed_paths.{scope} must be a list")
            continue
        for raw in entries:
            if not isinstance(raw, str) or not raw.strip():
                errors.append(f"wave_scope_allowed_paths.{scope}: empty entry {raw!r}")
                continue
            if raw.startswith("/") or raw.endswith("/") or "\\" in raw:
                errors.append(f"wave_scope_allowed_paths.{scope}: invalid path format {raw!r}")
                continue
            if any(ch in raw for ch in ALLOWED_PATH_WILDCARDS) or "**" in raw:
                errors.append(f"wave_scope_allowed_paths.{scope}: wildcard forbidden in {raw!r}")
                continue
            norm = strip_dot_slash(raw)
            if ".." in norm.split("/"):
                errors.append(f"wave_scope_allowed_paths.{scope}: path traversal forbidden in {raw!r}")
                continue
            if matches_rule_list(norm, core_rules):
                errors.append(f"wave_scope_allowed_paths.{scope}: overlaps core_behavior_blacklist: {norm}")
    return errors


def evaluate_blacklist(
    changed: list[str],
    policy: dict[str, Any],
    wave_scope: str,
    extra_rules: list[str],
) -> dict[str, Any]:
    """Evaluate changed paths against v2/v1 blacklist rules and exact-path allowed carve-outs."""
    policy_errors = validate_allowed_paths(policy)
    core_rules, version_rules, _ = extract_policy_blacklists(policy)
    exemptions = {
        strip_dot_slash(r).lower()
        for r in policy.get("wave_scope_exemptions", {}).get(wave_scope, [])
    }
    allowed_exact = {
        strip_dot_slash(r).lower()
        for r in policy.get("wave_scope_allowed_paths", {}).get(wave_scope, [])
        if isinstance(r, str)
    }

    eff_core = [r for r in core_rules if strip_dot_slash(r).lower() not in exemptions]
    eff_version = [r for r in version_rules if strip_dot_slash(r).lower() not in exemptions]
    scope_rules = list(policy["wave_scopes"][wave_scope]) + list(extra_rules)

    hits: list[str] = []
    for cf in changed:
        norm_l = strip_dot_slash(cf).lower()
        if matches_rule_list(cf, eff_core) or matches_rule_list(cf, scope_rules):
            hits.append(cf)
        elif matches_rule_list(cf, eff_version) and norm_l not in allowed_exact:
            hits.append(cf)

    passed = (len(policy_errors) == 0) and (len(hits) == 0)
    parts: list[str] = []
    if policy_errors:
        parts.append(f"policy_errors={'; '.join(policy_errors)}")
    if hits:
        parts.append(f"Blacklist touched: {', '.join(hits)}")
    detail = f"0 blacklist hits (wave_scope={wave_scope})" if passed else "; ".join(parts)
    return {
        "passed": passed,
        "wave_scope": wave_scope,
        "changed_count": len(changed),
        "hits": hits,
        "policy_errors": policy_errors,
        "exempted_brand_icons": [],
        "detail": detail,
    }


def _path_exists_in_set(rel: str, tracked_files: set[str]) -> bool:
    norm = strip_dot_slash(rel)
    if norm in tracked_files:
        return True
    prefix = norm.rstrip("/") + "/"
    return any(tf.startswith(prefix) for tf in tracked_files)


def evaluate_carryover_ledger(
    repo_root: Path,
    ledger_path: Path | None = None,
    tracked_files: set[str] | None = None,
) -> dict[str, Any]:
    """Validate docs/carryover-ledger.json schema, binary status, paths, and open defect cap."""
    target = ledger_path or (repo_root / "docs" / "carryover-ledger.json")
    errors: list[str] = []
    if not target.is_file():
        return {"passed": False, "open_count": -1, "closed_count": 0, "errors": [f"Missing ledger: {target}"], "detail": "missing ledger"}
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"passed": False, "open_count": -1, "closed_count": 0, "errors": [str(exc)], "detail": f"invalid JSON: {exc}"}

    if not isinstance(doc, dict):
        return {"passed": False, "open_count": -1, "closed_count": 0, "errors": ["ledger root must be an object"], "detail": "invalid root"}
    if doc.get("schema_version") != 1:
        errors.append(f"schema_version must be 1, got {doc.get('schema_version')!r}")
    max_open = doc.get("max_open_defects")
    if not isinstance(max_open, int) or isinstance(max_open, bool) or not (1 <= max_open <= MAX_CARRYOVER_OPEN_CAP):
        errors.append(f"max_open_defects must be int in 1..{MAX_CARRYOVER_OPEN_CAP}, got {max_open!r}")
        max_open = MAX_CARRYOVER_OPEN_CAP
    if not isinstance(doc.get("baseline_sha"), str) or not doc["baseline_sha"].strip():
        errors.append("baseline_sha must be a non-empty string")
    items = doc.get("items")
    if not isinstance(items, list):
        return {"passed": False, "open_count": -1, "closed_count": 0, "errors": [*errors, "items must be a list"], "detail": "invalid items"}

    if tracked_files is None:
        if (repo_root / ".git").exists():
            tracked_files = get_tracked_files(repo_root)
        else:
            tracked_files = {p.relative_to(repo_root).as_posix() for p in repo_root.rglob("*") if p.is_file()}

    seen_ids: set[str] = set()
    open_count = 0
    closed_count = 0
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"items[{idx}] must be an object")
            continue
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id.strip():
            errors.append(f"items[{idx}] missing non-empty id")
            item_id = f"idx-{idx}"
        elif item_id in seen_ids:
            errors.append(f"duplicate ledger id: {item_id}")
        else:
            seen_ids.add(item_id)

        status = item.get("status")
        if status not in BINARY_LEDGER_STATUSES:
            errors.append(f"{item_id}: status must be 'open' or 'closed' (got {status!r})")
        elif status == "open":
            open_count += 1
        else:
            closed_count += 1

        for field in ("severity", "owner", "evidence"):
            val = item.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{item_id}: missing non-empty {field}")

        files = item.get("files")
        if not isinstance(files, list) or not all(isinstance(f, str) and f.strip() for f in files):
            errors.append(f"{item_id}: files must be a list of non-empty strings")
            files = []

        if status == "open":
            tw = item.get("target_wave")
            if not isinstance(tw, str) or not tw.strip():
                errors.append(f"{item_id}: open item requires non-empty target_wave")
            if not files:
                errors.append(f"{item_id}: open item requires non-empty files[]")
        elif status == "closed":
            ci = item.get("closed_in")
            if not isinstance(ci, str) or not ci.strip():
                errors.append(f"{item_id}: closed item requires non-empty closed_in")

        for fp in files:
            if not _path_exists_in_set(fp, tracked_files):
                errors.append(f"{item_id}: referenced path does not exist: {fp}")

    if open_count > max_open:
        errors.append(f"open defect count {open_count} exceeds max_open_defects={max_open}")

    passed = len(errors) == 0
    detail = (
        f"open={open_count}/{max_open}, closed={closed_count}"
        if passed
        else f"ledger failed ({len(errors)} error(s)): {'; '.join(errors[:4])}"
    )
    return {
        "passed": passed,
        "open_count": open_count,
        "closed_count": closed_count,
        "max_open_defects": max_open,
        "errors": errors,
        "detail": detail,
    }


def _strip_yaml_comment(line: str) -> str:
    in_s = False
    in_d = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d:
            return line[:idx]
    return line


def _unquote(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def _parse_workflow_blocks(text: str) -> tuple[dict[str, str], dict[str, dict[str, Any]], list[str]]:
    """Minimal stdlib parser returning (top_env, jobs, static_paths_and_filters)."""
    lines = text.splitlines()
    top_env: dict[str, str] = {}
    jobs: dict[str, dict[str, Any]] = {}
    static_paths: list[str] = []

    i = 0
    section = ""
    current_job: str | None = None
    in_on_paths_indent: int | None = None
    in_job_env_indent: int | None = None
    in_filters_indent: int | None = None
    in_top_env = False

    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0:
            section = stripped.split(":", 1)[0]
            in_top_env = section == "env"
            in_on_paths_indent = None
            in_job_env_indent = None
            in_filters_indent = None
            current_job = None
            i += 1
            continue

        if in_top_env and indent == 2 and ":" in stripped:
            k, v = stripped.split(":", 1)
            top_env[k.strip()] = _unquote(v)
            i += 1
            continue

        if section == "on":
            if in_on_paths_indent is not None:
                if indent <= in_on_paths_indent and not stripped.startswith("-"):
                    in_on_paths_indent = None
                elif stripped.startswith("-"):
                    static_paths.append(_unquote(stripped[1:]))
                    i += 1
                    continue
            if re.match(r"^paths\s*:\s*$", stripped):
                in_on_paths_indent = indent
            i += 1
            continue

        if section == "jobs":
            if indent == 2 and stripped.endswith(":"):
                current_job = stripped[:-1].strip()
                jobs[current_job] = {"env": {}, "has_checkout": False, "run_lines": []}
                in_job_env_indent = None
                in_filters_indent = None
                i += 1
                continue
            if current_job is None:
                i += 1
                continue
            job = jobs[current_job]
            if in_filters_indent is not None:
                if indent <= in_filters_indent:
                    in_filters_indent = None
                else:
                    if stripped.startswith("-"):
                        static_paths.append(_unquote(stripped[1:]))
                    i += 1
                    continue
            if in_job_env_indent is not None:
                if indent <= in_job_env_indent:
                    in_job_env_indent = None
                elif ":" in stripped:
                    k, v = stripped.split(":", 1)
                    job["env"][k.strip()] = _unquote(v)
                    i += 1
                    continue
            if indent == 4 and re.match(r"^env\s*:\s*$", stripped):
                in_job_env_indent = indent
                i += 1
                continue
            if re.search(r"\buses\s*:\s*actions/checkout@", stripped):
                job["has_checkout"] = True
            if re.match(r"^filters\s*:\s*\|", stripped):
                in_filters_indent = indent
                i += 1
                continue
            m_run = re.match(r"^(?:-\s+)?run\s*:\s*(.*)$", stripped)
            if m_run:
                rhs = m_run.group(1).strip()
                if rhs in ("|", "|-", "|+", ">", ">-"):
                    run_indent = indent
                    j = i + 1
                    while j < len(lines):
                        nxt = lines[j]
                        if not nxt.strip():
                            j += 1
                            continue
                        n_ind = len(nxt) - len(nxt.lstrip(" "))
                        if n_ind <= run_indent:
                            break
                        job["run_lines"].append(nxt.strip())
                        j += 1
                    i = j
                    continue
                if rhs:
                    job["run_lines"].append(_unquote(rhs))
        i += 1
    return top_env, jobs, static_paths


def _iter_gh_invocations(run_lines: list[str]) -> list[str]:
    joined_cmds: list[str] = []
    idx = 0
    while idx < len(run_lines):
        line = _strip_yaml_comment(run_lines[idx]).strip()
        if not line:
            idx += 1
            continue
        buf = line
        while buf.endswith("\\") and idx + 1 < len(run_lines):
            idx += 1
            buf = buf[:-1].rstrip() + " " + _strip_yaml_comment(run_lines[idx]).strip()
        if not re.match(r"^(?:echo|printf)\b", buf) and GH_CMD_RE.search(buf):
            joined_cmds.append(buf)
        idx += 1
    return joined_cmds


def _pattern_matches_tracked(pattern: str, tracked_files: set[str]) -> bool:
    pat = strip_dot_slash(pattern)
    if not pat:
        return False
    return any(matches_rule_list(tf, [pat]) for tf in tracked_files)


def evaluate_workflow_contracts(
    repo_root: Path,
    workflows_dir: Path | None = None,
    tracked_files: set[str] | None = None,
    check_git_index: bool = True,
    precheck_sh_path: Path | None = None,
) -> dict[str, Any]:
    """Check LF blobs, checkout-less gh GH_REPO+--repo, static paths/filters, and upgrade_app_atomic isolation."""
    wf_dir = workflows_dir or (repo_root / ".github" / "workflows")
    errors: list[str] = []
    if not wf_dir.is_dir():
        return {"passed": False, "errors": [f"Missing workflows dir: {wf_dir}"], "detail": "missing workflows dir"}

    if tracked_files is None:
        if (repo_root / ".git").exists():
            tracked_files = get_tracked_files(repo_root)
        else:
            tracked_files = {p.relative_to(repo_root).as_posix() for p in repo_root.rglob("*") if p.is_file()}

    unstaged = _git_modified_unstaged(repo_root) if (check_git_index and (repo_root / ".git").exists()) else set()
    wf_files = sorted(wf_dir.glob("*.yml"))
    if not wf_files:
        errors.append("No workflow .yml files found")

    for wf in wf_files:
        rel = wf.relative_to(repo_root).as_posix() if wf.is_relative_to(repo_root) else wf.name
        disk_bytes = wf.read_bytes()
        if check_git_index and (repo_root / ".git").exists() and wf.is_relative_to(repo_root):
            blob = _git_index_blob(repo_root, rel)
            if blob is not None:
                if b"\r" in blob:
                    errors.append(f"{rel}: CR byte found in git index blob")
                if rel in unstaged and b"\r" in disk_bytes:
                    errors.append(f"{rel}: CR byte found in modified working-tree file")
            elif b"\r" in disk_bytes:
                errors.append(f"{rel}: CR byte found in untracked workflow file")
        elif b"\r" in disk_bytes:
            errors.append(f"{rel}: CR byte found")

        text = disk_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
        top_env, jobs, static_paths = _parse_workflow_blocks(text)
        for job_name, job in jobs.items():
            gh_cmds = _iter_gh_invocations(job["run_lines"])
            if gh_cmds and not job["has_checkout"]:
                has_gh_repo = "GH_REPO" in top_env or "GH_REPO" in job["env"]
                if not has_gh_repo:
                    errors.append(f"{rel}:{job_name}: checkout-less gh job missing GH_REPO in env")
                for cmd in gh_cmds:
                    if "--repo" not in cmd:
                        errors.append(f"{rel}:{job_name}: checkout-less gh command missing --repo: {cmd[:80]}")
            for rline in job["run_lines"]:
                clean = _strip_yaml_comment(rline).strip()
                if "upgrade_app_atomic.sh" in clean and not re.match(r"^(?:echo|printf)\b", clean):
                    errors.append(f"{rel}:{job_name}: forbidden invocation of upgrade_app_atomic.sh")

        for sp in static_paths:
            if not _pattern_matches_tracked(sp, tracked_files):
                errors.append(f"{rel}: static path/filter matches 0 tracked files: {sp}")

    ps_sh = precheck_sh_path if precheck_sh_path is not None else (repo_root / "scripts" / "precheck.sh")
    if ps_sh.is_file():
        for idx, line in enumerate(ps_sh.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "upgrade_app_atomic.sh" in stripped:
                errors.append(f"scripts/precheck.sh:{idx}: forbidden reference to upgrade_app_atomic.sh")

    passed = len(errors) == 0
    detail = (
        f"{len(wf_files)} workflow(s) clean"
        if passed
        else f"workflow contracts failed ({len(errors)} error(s)): {'; '.join(errors[:4])}"
    )
    return {"passed": passed, "workflow_count": len(wf_files), "errors": errors, "detail": detail}
