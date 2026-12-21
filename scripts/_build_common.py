"""Shared build-script helpers for Windows and macOS packaging scripts."""
from __future__ import annotations

import importlib.metadata
import re
from collections.abc import Collection
from pathlib import Path


def normalize_pkg_name(name: str) -> str:
    """Normalize a package or license filename to lowercase alphanumerics."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def is_platform_license(
    rel_path: Path,
    *,
    excluded_prefixes: tuple[str, ...],
    excluded_names: Collection[str],
) -> bool:
    """Return True if ``rel_path`` under ``licenses/`` belongs in this platform bundle."""
    if "setuptools-vendored" in rel_path.parts:
        return False
    if rel_path.name in excluded_names:
        return False
    return not rel_path.name.startswith(excluded_prefixes)


def verify_installed_pins(requirements_path: Path) -> None:
    """Verify installed package versions match the pinned requirements lockfile."""
    mismatches: list[str] = []
    for line in requirements_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        package, expected = (part.strip() for part in line.split("==", 1))
        try:
            actual = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            mismatches.append(f"{package}=={expected} (not installed)")
            continue
        if actual != expected:
            mismatches.append(f"{package}=={expected} (installed {actual})")
    if mismatches:
        raise RuntimeError(
            f"Installed packages do not match {requirements_path.name}: "
            + ", ".join(mismatches)
        )
    print(f"Verified installed pins against {requirements_path.name}")
