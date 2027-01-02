#!/usr/bin/env python3
"""Stdlib-only offline bundle sync helper: create, verify, and isolated fetch."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")


def _run_git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(repo), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def _default_sidecar(bundle_path: Path) -> Path:
    return bundle_path.with_name(f"{bundle_path.name}.sha256")


def _read_expected_sha256(sidecar_path: Path) -> tuple[str, str]:
    if not sidecar_path.is_file():
        raise FileNotFoundError(f"Missing SHA-256 sidecar: {sidecar_path}")
    lines = [ln.strip() for ln in sidecar_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(lines) != 1:
        raise ValueError(f"Sidecar must contain exactly 1 hash line, got {len(lines)}: {sidecar_path}")
    m = SHA256_LINE_RE.match(lines[0])
    if not m:
        raise ValueError(f"Invalid SHA-256 sidecar format: {lines[0]!r}")
    return m.group(1).lower(), m.group(2).strip()


def cmd_create(repo: Path, base_ref: str, head_ref: str, out_path: Path) -> int:
    bundle_path = out_path.resolve()
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    if bundle_path.exists():
        bundle_path.unlink()
    rev_range = f"{base_ref}..{head_ref}"
    res = _run_git(repo, ["bundle", "create", str(bundle_path), rev_range])
    if res.returncode != 0:
        print(f"ERROR: git bundle create failed: {res.stderr.strip()}", file=sys.stderr)
        return 1
    vres = _run_git(repo, ["bundle", "verify", str(bundle_path)])
    if vres.returncode != 0:
        print(f"ERROR: git bundle verify failed: {vres.stderr.strip() or vres.stdout.strip()}", file=sys.stderr)
        return 1
    digest = _sha256_file(bundle_path)
    sidecar = _default_sidecar(bundle_path)
    sidecar.write_bytes(f"{digest}  {bundle_path.name}\n".encode())
    size = bundle_path.stat().st_size
    print(f"BUNDLE_CREATED path={bundle_path} bytes={size} sha256={digest} sidecar={sidecar}")
    return 0


def cmd_verify(repo: Path, bundle_path: Path, sidecar_path: Path | None) -> int:
    bundle = bundle_path.resolve()
    if not bundle.is_file():
        print(f"ERROR: missing bundle file: {bundle}", file=sys.stderr)
        return 1
    sidecar = sidecar_path.resolve() if sidecar_path else _default_sidecar(bundle)
    try:
        expected_sha, recorded_name = _read_expected_sha256(sidecar)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    actual_sha = _sha256_file(bundle)
    if actual_sha != expected_sha:
        print(
            f"ERROR: SHA-256 mismatch for {bundle.name}: actual={actual_sha} expected={expected_sha}",
            file=sys.stderr,
        )
        return 1
    if recorded_name and Path(recorded_name).name != bundle.name:
        print(f"WARNING: sidecar filename '{recorded_name}' != '{bundle.name}'", file=sys.stderr)
    vres = _run_git(repo, ["bundle", "verify", str(bundle)])
    if vres.returncode != 0:
        print(f"ERROR: git bundle verify failed: {vres.stderr.strip() or vres.stdout.strip()}", file=sys.stderr)
        return 1
    print(f"BUNDLE_VERIFIED path={bundle} bytes={bundle.stat().st_size} sha256={actual_sha}")
    return 0


def cmd_fetch(repo: Path, bundle_path: Path, ref: str, branch: str, sidecar_path: Path | None) -> int:
    if not branch or ".." in branch or branch.startswith("-") or "/" in branch:
        print(f"ERROR: invalid target branch name: {branch!r}", file=sys.stderr)
        return 1
    if cmd_verify(repo, bundle_path, sidecar_path) != 0:
        return 1
    fres = _run_git(repo, ["fetch", str(bundle_path.resolve()), f"{ref}:refs/heads/{branch}"])
    if fres.returncode != 0:
        print(f"ERROR: git fetch failed: {fres.stderr.strip()}", file=sys.stderr)
        return 1
    tip = _run_git(repo, ["rev-parse", f"refs/heads/{branch}"])
    if tip.returncode != 0:
        print(f"ERROR: failed to resolve fetched branch refs/heads/{branch}", file=sys.stderr)
        return 1
    print(f"BUNDLE_FETCHED branch={branch} tip={tip.stdout.strip()}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline git bundle create/verify/fetch helper.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create a bundle and .sha256 sidecar.")
    p_create.add_argument("--base", required=True)
    p_create.add_argument("--head", default="HEAD")
    p_create.add_argument("--out", required=True)
    p_create.add_argument("--repo", default=".")

    p_verify = sub.add_parser("verify", help="Verify .sha256 sidecar and git bundle integrity.")
    p_verify.add_argument("--bundle", required=True)
    p_verify.add_argument("--sha256", default="")
    p_verify.add_argument("--repo", default=".")

    p_fetch = sub.add_parser("fetch", help="Verify then fetch ref into an isolated local branch.")
    p_fetch.add_argument("--bundle", required=True)
    p_fetch.add_argument("--ref", default="HEAD")
    p_fetch.add_argument("--branch", required=True)
    p_fetch.add_argument("--sha256", default="")
    p_fetch.add_argument("--repo", default=".")

    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    if args.command == "create":
        return cmd_create(repo, args.base, args.head, Path(args.out))
    if args.command == "verify":
        sc = Path(args.sha256) if args.sha256 else None
        return cmd_verify(repo, Path(args.bundle), sc)
    if args.command == "fetch":
        sc = Path(args.sha256) if args.sha256 else None
        return cmd_fetch(repo, Path(args.bundle), args.ref, args.branch, sc)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
