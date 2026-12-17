"""Build a standalone arm64 app and a drag-to-Applications disk image."""
from __future__ import annotations

import hashlib
import importlib.metadata
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dist/TokenPlanMonitor.app"


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kwargs)


def thin_binaries(app):
    # py2app's --arch does not thin every copied framework executable.
    for path in app.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as handle:
            if handle.read(4) not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
                continue
        temporary = path.with_name(path.name + ".arm64")
        run("lipo", path, "-thin", "arm64", "-output", temporary)
        temporary.chmod(path.stat().st_mode)
        temporary.replace(path)


def verify_binaries(app):
    """Reject wrong architectures or dependencies requiring macOS newer than 14."""
    count = 0
    for path in app.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as handle:
            magic = handle.read(4)
        if magic not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            continue
        archs = subprocess.check_output(["lipo", "-archs", str(path)], text=True).strip().split()
        if archs != ["arm64"]:
            raise RuntimeError(f"Expected arm64 binary: {path}: {archs}")
        commands = subprocess.check_output(["otool", "-l", str(path)], text=True).splitlines()
        for index, line in enumerate(commands):
            if "LC_BUILD_VERSION" in line or "LC_VERSION_MIN_MACOSX" in line:
                for entry in commands[index + 1:index + 6]:
                    parts = entry.split()
                    if parts and parts[0] in ("minos", "version"):
                        version = tuple(int(part) for part in parts[1].split("."))
                        if version[:2] > (14, 0):
                            raise RuntimeError(f"Binary requires macOS {parts[1]}: {path}")
                        break
        dependencies = subprocess.check_output(["otool", "-L", str(path)], text=True).splitlines()[1:]
        for line in dependencies:
            dependency = line.strip().split(" (")[0]
            if not dependency.startswith(("@", "/usr/lib/", "/System/Library/")):
                raise RuntimeError(f"Nonportable dependency in {path}: {dependency}")
        count += 1
    if not count:
        raise RuntimeError("No Mach-O binaries found")
    print(f"Verified {count} arm64 binaries, deployment targets <= macOS 14")


def _normalize(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Build/test-time pins that never ship inside the app bundle.
_NON_SHIPPING_PINS = {
    "altgraph",
    "iniconfig",
    "macholib",
    "modulegraph",
    "pluggy",
    "pygments",
    "pytest",
    "setuptools",
}
_EXCLUDED_LICENSE_PREFIXES = (
    "Pystray-",
    "PyInstaller-",
    "PyWin32-",
    "Six-",
    "Tcl-",
    "Tk-",
    "Setuptools-",
    "Pygments-",
    "Pluggy-",
)
_EXCLUDED_LICENSE_NAMES = frozenset({
    "Python-3.13.13.txt",
    "OpenSSL-3.0.19.txt",
    "Zlib-1.3.1.txt",
    "LibFFI-3.4.6.txt",
})


def _is_macos_license(rel_path: Path) -> bool:
    if "setuptools-vendored" in rel_path.parts:
        return False
    if rel_path.name in _EXCLUDED_LICENSE_NAMES:
        return False
    return not rel_path.name.startswith(_EXCLUDED_LICENSE_PREFIXES)


def prune_excluded_code(app: Path) -> None:
    """Remove any leaked Windows Tk shell or test modules from the macOS bundle."""
    lib_root = app / "Contents/Resources/lib"
    if lib_root.is_dir():
        for leaked in list(lib_root.rglob("token_plan_monitor/ui_tk")) + list(lib_root.rglob("tests")):
            if leaked.is_dir():
                shutil.rmtree(leaked)
        for zip_path in lib_root.rglob("*.zip"):
            if not zip_path.is_file():
                continue
            with zipfile.ZipFile(zip_path) as archive:
                bad_entries = [
                    name
                    for name in archive.namelist()
                    if name.startswith(("token_plan_monitor/ui_tk/", "tests/"))
                    or "/token_plan_monitor/ui_tk/" in name
                    or "/tests/" in name
                ]
            if bad_entries:
                raise RuntimeError(
                    f"Excluded modules leaked into {zip_path.name}: {', '.join(bad_entries[:5])}"
                )
        remaining = [
            str(p)
            for p in list(lib_root.rglob("token_plan_monitor/ui_tk")) + list(lib_root.rglob("tests"))
            if p.exists()
        ]
        if remaining:
            raise RuntimeError(f"Excluded directories remain in bundle: {', '.join(remaining)}")
        dotted_dirs = sorted(
            str(p)
            for py_dir in lib_root.glob("python*")
            if py_dir.is_dir()
            for p in py_dir.rglob("token_plan_monitor.*")
            if p.is_dir() and not p.name.endswith((".dist-info", ".egg-info"))
        )
        if dotted_dirs:
            raise RuntimeError(
                f"Unexpected dotted token_plan_monitor directories in bundle: {', '.join(dotted_dirs)}"
            )


def verify_brand_icons(app: Path) -> None:
    """Verify all offline brand icon PNGs were bundled into Contents/Resources."""
    from token_plan_monitor.core.brand_icons import ADAPTIVE_BRAND_ICONS, BRAND_ICON_IDS

    icon_dir = app / "Contents/Resources/assets/brand_icons"
    missing: list[str] = []
    for icon_id in sorted(BRAND_ICON_IDS):
        if not (icon_dir / f"{icon_id}.png").is_file():
            missing.append(f"{icon_id}.png")
        if icon_id in ADAPTIVE_BRAND_ICONS and not (icon_dir / f"{icon_id}_dark.png").is_file():
            missing.append(f"{icon_id}_dark.png")
    if missing:
        raise RuntimeError(f"Missing bundled macOS brand icons: {', '.join(missing)}")


def probe_bundle(app: Path) -> None:
    """Verify frozen bundle hook CLI execution and core imports in an isolated HOME."""
    bundle_exe = app / "Contents/MacOS/TokenPlanMonitor"
    with tempfile.TemporaryDirectory(prefix="tpm-mac-probe-") as tmp:
        probe_env = dict(os.environ, HOME=tmp, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        probe_env.pop("TOKEN_PLAN_MONITOR_DATA_DIR", None)
        proc = subprocess.run(
            [
                str(bundle_exe),
                "agent-hook",
                "--agent",
                "antigravity",
                "--event",
                "PreToolUse",
                "--data-dir",
                tmp,
            ],
            input='{"session_id":"probe-s1","tool_name":"Bash"}\n',
            text=True,
            capture_output=True,
            env=probe_env,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Frozen agent-hook probe failed (exit {proc.returncode}): {proc.stderr.strip()}"
            )
        if proc.stdout.strip() != "{}":
            raise RuntimeError(f"Frozen agent-hook stdout must be '{{}}', got: {proc.stdout!r}")
        state_files = list((Path(tmp) / "agent-state").glob("*.json"))
        if not state_files:
            raise RuntimeError("Frozen agent-hook probe persisted no state file under agent-state/")

        bundle_python = app / "Contents/MacOS/python"
        if not bundle_python.is_file():
            raise RuntimeError(f"Missing frozen Python interpreter: {bundle_python}")
        res_dir = app / "Contents/Resources"
        ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        py_zip = res_dir / "lib" / f"python{sys.version_info.major}{sys.version_info.minor}.zip"
        py_lib = res_dir / "lib" / f"python{ver}"
        py_dyn = py_lib / "lib-dynload"
        import_code = (
            "import sys, importlib.util; "
            "sys.frozen = 'macosx_app'; "
            f"sys.path[:] = [{str(py_zip)!r}, {str(py_lib)!r}, {str(py_dyn)!r}]; "
            "import sqlite3, certifi, keyring.backends.macOS, PIL.Image, "
            "AppKit, Foundation, Quartz, UserNotifications, "
            "token_plan_monitor, token_plan_monitor.__main__, token_plan_monitor.runtime, "
            "token_plan_monitor.core.orca_discovery, token_plan_monitor.metered.sqlite_log_reader, "
            "token_plan_monitor.agent.hook_cli, token_plan_monitor.macos.ui; "
            "assert sqlite3.connect(':memory:').execute('SELECT 1').fetchone() == (1,); "
            "from token_plan_monitor.core.brand_icons import load_brand_icon_png_bytes; "
            "assert load_brand_icon_png_bytes('volcengine') and load_brand_icon_png_bytes('openai', dark=True); "
            "assert load_brand_icon_png_bytes('orca') and load_brand_icon_png_bytes('orca', dark=True); "
            "assert importlib.util.find_spec('token_plan_monitor.ui_tk') is None; "
            "assert importlib.util.find_spec('tests') is None"
        )
        import_check = subprocess.run(
            [str(bundle_python), "-I", "-B", "-c", import_code],
            text=True,
            capture_output=True,
            env=dict(probe_env, RESOURCEPATH=str(res_dir)),
            timeout=30,
            check=False,
        )
        if import_check.returncode != 0:
            raise RuntimeError(
                f"Frozen bundle import probe failed: {import_check.stderr.strip()}"
            )
    print("Frozen macOS bundle smoke probe passed")


def prune_platform_licenses(app: Path) -> None:
    """Remove non-macOS license files copied by py2app's wholesale licenses resource."""
    bundled = app / "Contents/Resources/licenses"
    if not bundled.is_dir():
        return
    for path in list(bundled.rglob("*")):
        if path.is_file() and not _is_macos_license(path.relative_to(bundled)):
            path.unlink()
    for path in sorted((p for p in bundled.rglob("*") if p.is_dir()), reverse=True):
        try:
            path.rmdir()
        except OSError:
            pass


def verify_resources(app):
    """License completeness without hardcoded version-named filenames.

    1) Platform-relevant licenses/ entries must match what is bundled.
    2) Every shipping pinned dependency must have a version-named license
       file, so a bump without a license rename fails the build.
    3) The interpreter license must match the running Python major.minor.
    """
    resources = app / "Contents/Resources"
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        if not (resources / name).is_file():
            raise RuntimeError(f"Missing bundled resource: {name}")
    source_licenses = ROOT / "licenses"
    bundled = resources / "licenses"
    expected = {
        path.relative_to(source_licenses)
        for path in source_licenses.rglob("*")
        if path.is_file() and _is_macos_license(path.relative_to(source_licenses))
    }
    actual = {
        path.relative_to(bundled)
        for path in bundled.rglob("*") if path.is_file()
    } if bundled.is_dir() else set()
    excluded_bundled = sorted(str(path) for path in actual if not _is_macos_license(path))
    if excluded_bundled:
        raise RuntimeError(f"Non-macOS license resources bundled: {', '.join(excluded_bundled)}")
    missing = sorted(str(path) for path in expected - actual)
    if missing:
        raise RuntimeError(f"Missing bundled license resources: {', '.join(missing)}")

    license_names = {_normalize(path.name) for path in expected}
    uncovered = []
    for line in (ROOT / "requirements-macos-build.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        package, version = (part.strip() for part in line.split("==", 1))
        if package.lower() in _NON_SHIPPING_PINS:
            continue
        # One PyObjC license covers the whole framework family.
        prefix = _normalize(package)
        if prefix.startswith("pyobjc"):
            prefix = "pyobjc"
        expected_prefix = f"{prefix}{_normalize(version)}"
        if not any(
            name == expected_prefix
            or (name.startswith(expected_prefix) and not name[len(expected_prefix)].isdigit())
            for name in license_names
        ):
            uncovered.append(f"{package}=={version}")
    if uncovered:
        raise RuntimeError(
            f"Pinned dependencies without an exact-version license file: {', '.join(uncovered)}")

    major_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    py_licenses = [path for path in expected if path.name.startswith("Python-")]
    matching_py = [
        path
        for path in py_licenses
        if (path.name.startswith((f"Python-{major_minor}.", f"Python-{major_minor}-")) or path.stem == f"Python-{major_minor}")
        and (bundled / path).is_file()
        and (bundled / path).stat().st_size > 0
    ]
    unexpected_py = [path for path in py_licenses if path not in matching_py]
    if not matching_py:
        raise RuntimeError(f"No valid license file for the running Python {major_minor}")
    if unexpected_py:
        raise RuntimeError(
            f"Unexpected Python license files for Python {major_minor}: {', '.join(str(p) for p in unexpected_py)}"
        )
    print("Verified project and third-party license resources")


def build_disk_image(stage: Path, image: Path) -> None:
    checksum = image.with_suffix(".dmg.sha256")
    with tempfile.TemporaryDirectory(dir=image.parent, prefix=".dmg-") as directory:
        work = Path(directory)
        new_image = work / image.name
        run("hdiutil", "create", "-volname", "TokenPlanMonitor", "-srcfolder", stage,
            "-format", "UDZO", new_image)
        with new_image.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        new_sum = work / checksum.name
        new_sum.write_bytes(f"{digest}  {image.name}\n".encode("ascii"))
        subprocess.run(["shasum", "-a", "256", "-c", new_sum.name], cwd=work, check=True)

        # Withdraw the old checksum before changing the DMG. Preserve both old
        # files until both verified replacements have reached their final names.
        old_image, old_sum = work / "previous.dmg", work / "previous.sha256"
        if image.exists():
            os.link(image, old_image)
        if checksum.exists():
            checksum.replace(old_sum)
        try:
            new_image.replace(image)
            new_sum.replace(checksum)
        except OSError:
            if old_image.exists():
                old_image.replace(image)
            else:
                image.unlink(missing_ok=True)
            if old_sum.exists():
                old_sum.replace(checksum)
            raise
    print(f"Built {checksum}")


def verify_installed_pins(requirements_path: Path | None = None) -> None:
    """Verify installed package versions match requirements-macos-build.txt."""
    lockfile = requirements_path or (ROOT / "requirements-macos-build.txt")
    mismatches: list[str] = []
    for line in lockfile.read_text(encoding="utf-8").splitlines():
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
            "Installed packages do not match requirements-macos-build.txt: "
            + ", ".join(mismatches)
        )
    print(f"Verified installed pins against {lockfile.name}")


def strip_bundle_plist_paths(app: Path) -> None:
    """Remove build-host filesystem paths from Contents/Info.plist before signing."""
    info_plist = app / "Contents/Info.plist"
    if not info_plist.is_file():
        raise RuntimeError(f"Missing Info.plist: {info_plist}")
    with info_plist.open("rb") as handle:
        plist_data = plistlib.load(handle)
    python_info = plist_data.get("PythonInfoDict")
    if isinstance(python_info, dict) and "PythonExecutable" in python_info:
        python_info.pop("PythonExecutable", None)
        with info_plist.open("wb") as handle:
            plistlib.dump(plist_data, handle)


def main():
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 13):
        raise SystemExit("Use Python 3.13 on an Apple Silicon Mac")
    if not sysconfig.get_config_var("PYTHONFRAMEWORK"):
        raise SystemExit("py2app requires a framework Python: use the official python.org Python 3.13 installer, not uv's standalone Python")
    verify_installed_pins()
    # Only generated directories owned by this script are replaced.
    for path in (ROOT / "build", APP, ROOT / "dist/dmg-stage"):
        if path.exists():
            shutil.rmtree(path)
    icon = ROOT / "build/assets/app.icns"
    icon.parent.mkdir(parents=True, exist_ok=True)
    from token_plan_monitor import __version__
    from token_plan_monitor.core.assets import make_brand_icon
    make_brand_icon(1024).save(icon, format="ICNS")
    env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET="14.0", PYTHONNOUSERSITE="1")
    run(sys.executable, "setup_macos.py", "py2app", env=env)
    generated = ROOT / "dist/macos_launcher.app"
    if generated.exists():
        generated.rename(APP)
    bundle_executable = APP / "Contents/MacOS/TokenPlanMonitor"
    if not bundle_executable.is_file():
        raise RuntimeError(f"Missing macOS bundle executable: {bundle_executable}")
    prune_excluded_code(APP)
    thin_binaries(APP)
    verify_binaries(APP)
    prune_platform_licenses(APP)
    verify_resources(APP)
    verify_brand_icons(APP)
    strip_bundle_plist_paths(APP)
    run("codesign", "--force", "--deep", "--sign", "-", APP)
    probe_bundle(APP)
    run("codesign", "--verify", "--deep", "--strict", APP)
    stage = ROOT / "dist/dmg-stage"
    stage.mkdir()
    shutil.copytree(APP, stage / APP.name, symlinks=True)
    (stage / "Applications").symlink_to("/Applications")
    # Named from the package version, so the artifact can never disagree with
    # CFBundleShortVersionString the way a hardcoded name did.
    image = ROOT / f"dist/TokenPlanMonitor-{__version__}-arm64.dmg"
    build_disk_image(stage, image)
    print(f"Built {APP}")
    print(f"Built {image}")


if __name__ == "__main__":
    main()
