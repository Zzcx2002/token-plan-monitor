"""Writable locations and bundled read-only resources.

Source runs keep the project-layout semantics (``PROJECT_ROOT/data`` etc.).
A PyInstaller build is portable instead: writable data and logs sit next to the
executable, while read-only resources are unpacked under ``sys._MEIPASS``.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _portable_root() -> Path:
    return Path(sys.executable).resolve().parent


def _user_data_directory(platform: str, home: Path) -> Path:
    if platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local) if local else (home / "AppData/Local")
        return base / "TokenPlanMonitor"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else (home / ".local/share")
    return base / "TokenPlanMonitor"


def _dir_is_writable(path: Path) -> bool:
    probe = path
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            return False
        probe = parent
    if not probe.is_dir():
        return False
    try:
        with tempfile.TemporaryFile(dir=probe):
            return True
    except OSError:
        return False


def data_directory(platform: str | None = None, home: Path | None = None) -> Path:
    env_dir = os.environ.get("TOKEN_PLAN_MONITOR_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    plat = platform or sys.platform
    resolved_home = home or Path.home()
    if plat == "darwin":
        return resolved_home / "Library/Application Support/TokenPlanMonitor"
    if is_frozen():
        candidate = _portable_root() / "data"
        return candidate if _dir_is_writable(candidate) else _user_data_directory(plat, resolved_home)
    if "site-packages" in PROJECT_ROOT.parts or "dist-packages" in PROJECT_ROOT.parts:
        return _user_data_directory(plat, resolved_home)
    candidate = PROJECT_ROOT / "data"
    return candidate if _dir_is_writable(candidate) else _user_data_directory(plat, resolved_home)


def log_directory(platform: str | None = None, home: Path | None = None) -> Path:
    if (platform or sys.platform) == "darwin":
        return (home or Path.home()) / "Library/Logs/TokenPlanMonitor"
    if is_frozen():
        return _portable_root() / "logs"
    return PROJECT_ROOT / "logs"


def resource_path(*parts: str) -> Path:
    """Resolve a read-only resource shipped inside the application bundle."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).joinpath(*parts)
        res_env = os.environ.get("RESOURCEPATH", "").strip()
        if res_env:
            return Path(res_env).joinpath(*parts)
        bundle_res = Path(sys.executable).resolve().parents[1] / "Resources"
        if bundle_res.parent.name == "Contents" and bundle_res.is_dir():
            return bundle_res.joinpath(*parts)
    return PROJECT_ROOT.joinpath(*parts)
