"""Build a standalone arm64 app and a drag-to-Applications disk image."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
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
    if not any(
        path.name.startswith((f"Python-{major_minor}.", f"Python-{major_minor}-"))
        or path.stem == f"Python-{major_minor}"
        for path in expected
    ):
        raise RuntimeError(f"No license file for the running Python {major_minor}")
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


def main():
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 13):
        raise SystemExit("Use Python 3.13 on an Apple Silicon Mac")
    if not sysconfig.get_config_var("PYTHONFRAMEWORK"):
        raise SystemExit("py2app requires a framework Python: use the official python.org Python 3.13 installer, not uv's standalone Python")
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
    thin_binaries(APP)
    verify_binaries(APP)
    prune_platform_licenses(APP)
    verify_resources(APP)
    run("codesign", "--force", "--deep", "--sign", "-", APP)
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
