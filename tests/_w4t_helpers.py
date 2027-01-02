"""Shared fixtures and helpers for Wave W4-Tooling architecture guard tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def make_ledger(open_n: int, closed_n: int = 0) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for i in range(open_n):
        items.append(
            {
                "id": f"OPEN-{i}",
                "severity": "P3",
                "status": "open",
                "owner": "UI",
                "target_wave": "Wave Site-Polish",
                "files": ["docs/a.md"],
                "evidence": f"open item {i}",
            }
        )
    for j in range(closed_n):
        items.append(
            {
                "id": f"CLOSED-{j}",
                "severity": "P3",
                "status": "closed",
                "owner": "PM",
                "target_wave": "Wave W4-Tooling",
                "closed_in": "Wave W4-Tooling",
                "files": ["docs/a.md"],
                "evidence": f"closed item {j}",
            }
        )
    return {
        "schema_version": 1,
        "max_open_defects": 10,
        "baseline_sha": "a1ed5101",
        "items": items,
    }


def write_json_lf(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def init_temp_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for args in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True)


def commit_all(repo_dir: Path, message: str) -> str:
    subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", message], check=True, capture_output=True)
    res = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def extract_verify_tag_script(release_yml: Path) -> str:
    lines = release_yml.read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(lines):
        if "id: check" in ln:
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == "run: |":
                    base_indent = len(lines[j]) - len(lines[j].lstrip(" "))
                    body: list[str] = []
                    for k in range(j + 1, len(lines)):
                        raw = lines[k]
                        if not raw.strip():
                            body.append("")
                            continue
                        ind = len(raw) - len(raw.lstrip(" "))
                        if ind <= base_indent:
                            break
                        body.append(raw[base_indent + 2 :])
                    return "\n".join(body) + "\n"
    raise AssertionError("Could not locate verify-tag check run block in release.yml")
