"""Build the standalone Windows onedir app, then zip it with a sha256 digest.

Onedir (not onefile) keeps the pystray/keyring backends as plain files, avoids
the per-launch temp-directory extraction that antivirus tools flag, and makes
the portable ``data/`` and ``logs/`` folders sit predictably next to the exe.
Artifact names are derived from the package version, so they cannot drift from
``token_plan_monitor.__version__`` the way a hardcoded label could.
"""
from __future__ import annotations

import ctypes
import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "TokenPlanMonitor"
# A package-external launcher: PyInstaller otherwise runs __main__.py as a
# top-level script and its relative imports fail with no known parent package.
ENTRY = ROOT / "scripts" / "windows_launcher.py"
# Replaces PyInstaller's default manifest, so it must carry the common-controls
# dependency and the PerMonitorV2 DPI declaration itself.
MANIFEST = ROOT / "assets" / "TokenPlanMonitor.manifest"
# Backends imported through backend-selection indirection: PyInstaller's static
# analysis cannot see them, so name them explicitly.
HIDDEN_IMPORTS = (
    "pystray._win32",
    "keyring.backends.Windows",
)
NOTICE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md", "licenses")


def build_environment() -> dict[str, str]:
    """Sanitized environment for the PyInstaller subprocess."""
    env = os.environ.copy()
    system_root = env.get("SystemRoot", r"C:\Windows")
    allowed = (
        Path(system_root) / "System32",
        Path(system_root),
        Path(system_root) / "System32" / "Wbem",
        Path(system_root) / "SysWOW64",
        Path(sys.executable).resolve().parent,
    )
    env["PATH"] = os.pathsep.join(
        dict.fromkeys(str(path) for path in allowed)
    )
    return env


def run(*args: str) -> None:
    subprocess.run(
        [str(arg) for arg in args],
        cwd=ROOT,
        check=True,
        env=build_environment(),
    )


def remove_tree(path: Path, attempts: int = 6) -> None:
    """rmtree with retries: Windows Defender briefly locks freshly built exes."""
    for index in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            if index == attempts - 1:
                raise
            time.sleep(1.5 * (index + 1))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    parts = [int(part) for part in re.findall(r"\d+", version)[:4]]
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def write_manifest_file(version: str, output_path: Path) -> Path:
    """Generate a build-directory Windows application manifest synced to ``version``."""
    if not MANIFEST.is_file():
        raise RuntimeError(f"Missing Windows manifest: {MANIFEST}")
    ver_str = ".".join(str(part) for part in _version_tuple(version))
    template = MANIFEST.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'(<assemblyIdentity\b[^>]*\bversion=")[^"]+(")',
        rf"\g<1>{ver_str}\2",
        template,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"Could not update assemblyIdentity version in {MANIFEST}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(updated, encoding="utf-8")
    return output_path


def write_version_file(version: str, output_path: Path) -> Path:
    """Write a PyInstaller Windows VSVersionInfo resource file for ``version``."""
    v = _version_tuple(version)
    ver_str = ".".join(str(part) for part in v)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={v},\n"
        f"    prodvers={v},\n"
        "    mask=0x3f,\n"
        "    flags=0x0,\n"
        "    OS=0x40004,\n"
        "    fileType=0x1,\n"
        "    subtype=0x0,\n"
        "    date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo(\n"
        "      [\n"
        "        StringTable(\n"
        "          '040904B0',\n"
        "          [\n"
        "            StringStruct('CompanyName', 'Zzcx2002'),\n"
        "            StringStruct('FileDescription', 'Token Plan Monitor'),\n"
        f"            StringStruct('FileVersion', '{ver_str}'),\n"
        "            StringStruct('InternalName', 'TokenPlanMonitor'),\n"
        "            StringStruct('LegalCopyright', 'Copyright (c) 2026 Zzcx2002'),\n"
        "            StringStruct('OriginalFilename', 'TokenPlanMonitor.exe'),\n"
        "            StringStruct('ProductName', 'Token Plan Monitor'),\n"
        f"            StringStruct('ProductVersion', '{version}'),\n"
        "          ]\n"
        "        )\n"
        "      ]\n"
        "    ),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n"
        "  ]\n"
        ")\n"
    )
    output_path.write_text(content, encoding="utf-8")
    return output_path


def build_application(version: str | None = None) -> Path:
    if version is None:
        from token_plan_monitor import __version__ as version
    work_app = ROOT / "dist" / APP_NAME
    for path in (ROOT / "build", work_app):
        if path.exists():
            remove_tree(path)
    manifest_file = write_manifest_file(version, ROOT / "build" / f"{APP_NAME}.manifest")
    version_file = write_version_file(version, ROOT / "build" / "file_version_info.txt")
    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--windowed",
        "--name", APP_NAME,
        "--icon", str(ROOT / "assets" / "app.ico"),
        "--manifest", str(manifest_file),
        "--version-file", str(version_file),
        "--add-data", f"{ROOT / 'assets'}{os.pathsep}assets",
        # Keep the generated spec inside the gitignored build directory.
        "--specpath", str(ROOT / "build"),
        "--exclude-module", "token_plan_monitor.macos",
        "--exclude-module", "tests",
        "--exclude-module", "tests.macos_preview",
        "--exclude-module", "pygments",
        "--exclude-module", "pluggy",
        "--exclude-module", "iniconfig",
        "--exclude-module", "colorama",
        "--exclude-module", "pytest",
        "--exclude-module", "setuptools",
        "--exclude-module", "pkg_resources",
        "--exclude-module", "_distutils_hack",
    ]
    for module in HIDDEN_IMPORTS:
        command += ["--hidden-import", module]
    command.append(str(ENTRY))
    run(*command)
    exe = work_app / f"{APP_NAME}.exe"
    bundled_icon = work_app / "_internal" / "assets" / "app.ico"
    if not exe.is_file():
        raise RuntimeError(f"PyInstaller did not produce {exe}")
    if not bundled_icon.is_file():
        raise RuntimeError(f"Missing bundled icon at {bundled_icon}")
    brand_dir = work_app / "_internal" / "assets" / "brand_icons"
    from token_plan_monitor.core.brand_icons import ADAPTIVE_BRAND_ICONS, BRAND_ICON_IDS
    missing_brands = [
        name
        for icon_id in sorted(BRAND_ICON_IDS)
        for name in (
            (f"{icon_id}.png", f"{icon_id}_dark.png")
            if icon_id in ADAPTIVE_BRAND_ICONS
            else (f"{icon_id}.png",)
        )
        if not (brand_dir / name).is_file()
    ]
    if missing_brands:
        raise RuntimeError(f"Missing bundled brand icons: {', '.join(missing_brands)}")
    if (work_app / "_internal" / "setuptools").exists():
        raise RuntimeError("Excluded package setuptools was bundled into _internal/setuptools")
    print(f"Built {exe}")
    return work_app


def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Build/test-time or excluded optional pins that do not ship in the bundle.
_NON_SHIPPING_PINS = {
    "altgraph",
    "colorama",
    "iniconfig",
    "pefile",
    "pluggy",
    "pygments",
    "pyinstaller-hooks-contrib",
    "pytest",
    "setuptools",
}
_EXCLUDED_LICENSE_PREFIXES = (
    "PyObjC-",
    "Py2app-",
    "Setuptools-",
    "Pygments-",
    "Pluggy-",
)
_EXCLUDED_LICENSE_NAMES = frozenset({
    "Python-3.13.9.txt",
    "OpenSSL-3.0.18.txt",
    "ZlibNG-2.3.3.md",
})


def _is_windows_license(rel_path: Path) -> bool:
    if "setuptools-vendored" in rel_path.parts:
        return False
    if rel_path.name in _EXCLUDED_LICENSE_NAMES:
        return False
    return not rel_path.name.startswith(_EXCLUDED_LICENSE_PREFIXES)


def bundle_notices(work_app: Path) -> None:
    for name in NOTICE_FILES:
        source = ROOT / name
        target = work_app / name
        if source.is_dir():
            for src_file in source.rglob("*"):
                if not src_file.is_file():
                    continue
                rel_path = src_file.relative_to(source)
                if name == "licenses" and not _is_windows_license(rel_path):
                    continue
                dest = target / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dest)
        else:
            shutil.copy2(source, target)
    missing = [name for name in NOTICE_FILES if not (work_app / name).exists()]
    if missing:
        raise RuntimeError(f"Missing legal resources: {', '.join(missing)}")

    source_licenses = ROOT / "licenses"
    bundled = work_app / "licenses"
    expected = {
        path.relative_to(source_licenses)
        for path in source_licenses.rglob("*")
        if path.is_file() and _is_windows_license(path.relative_to(source_licenses))
    }
    actual = {
        path.relative_to(bundled)
        for path in bundled.rglob("*") if path.is_file()
    } if bundled.is_dir() else set()
    excluded_bundled = sorted(str(path) for path in actual if not _is_windows_license(path))
    if excluded_bundled:
        raise RuntimeError(f"Non-Windows license resources bundled: {', '.join(excluded_bundled)}")
    missing_licenses = sorted(str(path) for path in expected - actual)
    if missing_licenses:
        raise RuntimeError(f"Missing bundled license resources: {', '.join(missing_licenses)}")

    license_names = {_normalize(path.name) for path in expected}
    uncovered = []
    for line in (ROOT / "requirements-windows-build.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        package, version = (part.strip() for part in line.split("==", 1))
        if package.lower() in _NON_SHIPPING_PINS:
            continue
        expected_prefix = f"{_normalize(package)}{_normalize(version)}"
        if not any(
            name == expected_prefix
            or (name.startswith(expected_prefix) and not name[len(expected_prefix)].isdigit())
            for name in license_names
        ):
            uncovered.append(f"{package}=={version}")
    if uncovered:
        raise RuntimeError(
            f"Pinned dependencies without an exact-version license file: {', '.join(uncovered)}"
        )

    major_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    if not any(
        path.name.startswith((f"Python-{major_minor}.", f"Python-{major_minor}-"))
        or path.stem == f"Python-{major_minor}"
        for path in expected
    ):
        raise RuntimeError(f"No license file for the running Python {major_minor}")
    print("Bundled and verified third-party notices and license texts")


def assert_clean_crt(work_app: Path) -> None:
    """Fail the build if OS CRT binaries were collected into the bundle."""
    internal = work_app / "_internal"
    offenders = sorted(
        path.name
        for path in internal.rglob("*.dll")
        if path.name.lower() == "ucrtbase.dll"
        or path.name.lower().startswith("api-ms-win-")
    )
    if offenders:
        raise RuntimeError(
            "OS CRT binaries would ship inside the app (sanitize PATH): "
            + ", ".join(offenders)
        )
    print("CRT guard: no bundled ucrtbase/api-ms-win binaries")


def _isolated_probe_env(work_app: Path) -> tuple[dict[str, str], Path]:
    """Build an isolated subprocess environment so probes never touch host profiles."""
    probe_env = build_environment()
    probe_env.pop("TOKEN_PLAN_MONITOR_DATA_DIR", None)
    probe_env["PYTHONNOUSERSITE"] = "1"
    probe_home = work_app / ".probe-env"
    probe_home.mkdir(exist_ok=True)
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "USERPROFILE", "HOME"):
        sub = probe_home / key.lower()
        sub.mkdir(exist_ok=True)
        probe_env[key] = str(sub)
    return probe_env, probe_home


def run_self_check(work_app: Path) -> None:
    """Deterministic in-exe probe: backends, resources, storage, keyring."""
    exe = work_app / f"{APP_NAME}.exe"
    probe_env, probe_home = _isolated_probe_env(work_app)
    try:
        result = subprocess.run(
            [str(exe), "--self-check"],
            cwd=work_app,
            env=probe_env,
            timeout=90,
        )
        report = work_app / "self-check-result.txt"
        if report.is_file():
            print(report.read_text(encoding="utf-8").rstrip())
        if result.returncode != 0:
            raise RuntimeError(f"Frozen self-check failed (exit {result.returncode})")
        report.unlink(missing_ok=True)
    finally:
        if probe_home.exists():
            remove_tree(probe_home)


def _scoped_mutex_name(data_dir: Path | None = None) -> str:
    target = data_dir if data_dir is not None else (ROOT / "dist" / APP_NAME / "data")
    resolved = os.path.normcase(os.path.abspath(str(target.resolve())))
    scope_hash = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    return rf"Local\TokenPlanMonitor.SingleInstance.{scope_hash}"


def _check_instance_mutex_free(data_dir: Path | None = None) -> None:
    """Fail fast if another TokenPlanMonitor process holds the scoped single-instance mutex."""
    mutex_name = _scoped_mutex_name(data_dir)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    synchronize = 0x00100000
    handle = kernel32.OpenMutexW(synchronize, False, mutex_name)
    if handle:
        kernel32.CloseHandle(handle)
        raise RuntimeError(
            f"Another TokenPlanMonitor instance is running and holds {mutex_name}"
        )


def probe_tray_launch(work_app: Path) -> None:
    """Launch the real app headless-style: it must stay alive and log cleanly."""
    _check_instance_mutex_free(work_app / "data")
    for name in ("logs", "data"):
        if (work_app / name).exists():
            remove_tree(work_app / name)
    exe = work_app / f"{APP_NAME}.exe"
    probe_env, probe_home = _isolated_probe_env(work_app)
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen([str(exe)], cwd=work_app, env=probe_env)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            time.sleep(1)
            if process.poll() is not None:
                raise RuntimeError(
                    f"Tray process exited early with code {process.returncode}")
        fatal_path = work_app / "logs" / "fatal.log"
        if fatal_path.is_file() and fatal_path.stat().st_size > 0:
            fatal_text = fatal_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"Non-empty fatal.log in tray probe:\n{fatal_text}")
        log_path = work_app / "logs" / "app.log"
        if not log_path.is_file():
            raise RuntimeError("The tray launch created no log file")
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        if "Traceback" in log_text:
            raise RuntimeError(f"Traceback in tray log:\n{log_text}")
        print("Tray launch probe: process alive for 12s, log clean")
    finally:
        if process is not None:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False, capture_output=True,
            )
            deadline = time.monotonic() + 5
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.2)
        if probe_home.exists():
            remove_tree(probe_home)


def package(work_app: Path, version: str) -> tuple[Path, Path]:
    # The distributed folder starts clean: probes only needed writable paths to
    # prove they work; the app recreates them on first real launch.
    for name in ("data", "logs"):
        if (work_app / name).exists():
            remove_tree(work_app / name)
    dist_dir = ROOT / "dist"
    staged = dist_dir / f"{APP_NAME}-{version}-win64"
    zip_path = dist_dir / f"{APP_NAME}-{version}-win64.zip"
    checksum_path = zip_path.with_suffix(".zip.sha256")
    if staged.exists():
        remove_tree(staged)
    shutil.copytree(work_app, staged)
    try:
        with tempfile.TemporaryDirectory(dir=dist_dir, prefix=".zip-") as directory:
            work = Path(directory)
            archive_base = work / staged.name
            new_zip = Path(shutil.make_archive(str(archive_base), "zip", dist_dir, staged.name))
            with zipfile.ZipFile(new_zip) as archive:
                names = archive.namelist()
                if f"{staged.name}/{APP_NAME}.exe" not in names:
                    raise RuntimeError("The zip is missing the application executable")
            digest = sha256_file(new_zip)
            new_sum = work / checksum_path.name
            # Bytes, not text mode: Windows newline translation would make the LF line
            # ending CRLF and break `sha256sum -c` on the published artifact.
            new_sum.write_bytes(f"{digest}  {zip_path.name}\n".encode("ascii"))
            if sha256_file(new_zip) != digest:
                raise RuntimeError("Checksum read-back verification failed")
            if new_sum.read_bytes().decode("ascii").split()[0] != digest:
                raise RuntimeError("Checksum file read-back verification failed")

            old_zip, old_sum = work / "previous.zip", work / "previous.sha256"
            swapped_zip = False
            swapped_sum = False
            try:
                if zip_path.exists():
                    zip_path.replace(old_zip)
                if checksum_path.exists():
                    checksum_path.replace(old_sum)
                new_zip.replace(zip_path)
                swapped_zip = True
                new_sum.replace(checksum_path)
                swapped_sum = True
            except OSError:
                if old_zip.exists():
                    old_zip.replace(zip_path)
                elif swapped_zip:
                    zip_path.unlink(missing_ok=True)
                if old_sum.exists():
                    old_sum.replace(checksum_path)
                elif swapped_sum:
                    checksum_path.unlink(missing_ok=True)
                raise
    finally:
        if staged.exists():
            remove_tree(staged)
    if sha256_file(zip_path) != digest:
        raise RuntimeError("Post-swap checksum verification failed")
    print(f"Packaged {zip_path}")
    print(f"Wrote {checksum_path} ({digest})")
    return zip_path, checksum_path


def verify_installed_pins(requirements_path: Path | None = None) -> None:
    """Verify installed package versions match requirements-windows-build.txt."""
    lockfile = requirements_path or (ROOT / "requirements-windows-build.txt")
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
            "Installed packages do not match requirements-windows-build.txt: "
            + ", ".join(mismatches)
        )
    print(f"Verified installed pins against {lockfile.name}")


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("Build the Windows package on Windows")
    if sys.version_info[:2] != (3, 13):
        raise SystemExit("Python 3.13 is required for the pinned runtime")
    verify_installed_pins()
    _check_instance_mutex_free(ROOT / "dist" / APP_NAME / "data")
    from token_plan_monitor import __version__

    work_app = build_application(__version__)
    assert_clean_crt(work_app)
    bundle_notices(work_app)
    run_self_check(work_app)
    probe_tray_launch(work_app)
    package(work_app, __version__)


if __name__ == "__main__":
    main()
