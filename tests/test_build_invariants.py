"""Build, launcher, and packaging invariant tests."""
from __future__ import annotations

import ast
import importlib.util
import io
import plistlib
import sys
from pathlib import Path
from types import SimpleNamespace

from token_plan_monitor.agent import hook_cli

ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extract_setup_macos_plist() -> dict[str, object]:
    source = (ROOT / "setup_macos.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="setup_macos.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setup":
            for kw in node.keywords:
                if kw.arg == "options" and isinstance(kw.value, ast.Dict):
                    for k_node, v_node in zip(kw.value.keys, kw.value.values):
                        if isinstance(k_node, ast.Constant) and k_node.value == "py2app" and isinstance(v_node, ast.Dict):
                            for pk, pv in zip(v_node.keys, v_node.values):
                                if isinstance(pk, ast.Constant) and pk.value == "plist" and isinstance(pv, ast.Dict):
                                    result: dict[str, object] = {}
                                    for item_k, item_v in zip(pv.keys, pv.values):
                                        if isinstance(item_k, ast.Constant) and isinstance(item_v, ast.Constant):
                                            result[str(item_k.value)] = item_v.value
                                    return result
    raise AssertionError("Could not locate py2app plist dict in setup_macos.py")


def test_setup_macos_cf_bundle_executable_matches_default_hook_argv(tmp_path, monkeypatch) -> None:
    plist = _extract_setup_macos_plist()
    bundle_exec = plist.get("CFBundleExecutable")
    assert isinstance(bundle_exec, str) and bundle_exec == "TokenPlanMonitor"

    app_contents = tmp_path / "TokenPlanMonitor.app" / "Contents"
    macos_dir = app_contents / "MacOS"
    macos_dir.mkdir(parents=True)
    python_bin = macos_dir / "python"
    python_bin.write_bytes(b"")
    bundle_bin = macos_dir / bundle_exec
    bundle_bin.write_bytes(b"")
    with (app_contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleExecutable": bundle_exec}, handle)

    monkeypatch.setattr(hook_cli, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(python_bin))

    argv = hook_cli.default_hook_argv("claude_code")
    assert Path(argv[0]).resolve() == bundle_bin.resolve()
    assert argv[1:4] == ["agent-hook", "--agent", "claude_code"]


def test_windows_and_macos_license_allowlists() -> None:
    build_windows = _load_script_module("build_windows_script", "scripts/build_windows.py")
    build_macos = _load_script_module("build_macos_script", "scripts/build_macos.py")

    # Windows must exclude PyObjC / Py2app and keep Pystray.
    assert build_windows._is_windows_license(Path("Pystray-0.19.5-GPL.txt"))
    assert build_windows._is_windows_license(Path("Pystray-0.19.5-LGPL.txt"))
    assert not build_windows._is_windows_license(Path("PyObjC-12.2.2.txt"))
    assert not build_windows._is_windows_license(Path("Py2app-0.28.10-runtime.txt"))

    # macOS must exclude Pystray (GPL/LGPL), PyInstaller, PyWin32, and keep PyObjC / Py2app.
    assert not build_macos._is_macos_license(Path("Pystray-0.19.5-GPL.txt"))
    assert not build_macos._is_macos_license(Path("Pystray-0.19.5-LGPL.txt"))
    assert not build_macos._is_macos_license(Path("PyInstaller-6.22.3.txt"))
    assert not build_macos._is_macos_license(Path("PyWin32-CTypes-0.2.3.txt"))
    assert build_macos._is_macos_license(Path("PyObjC-12.2.2.txt"))
    assert build_macos._is_macos_license(Path("Py2app-0.28.10-runtime.txt"))


def test_bundle_notices_and_verify_resources_match_python_major_minor(tmp_path, monkeypatch) -> None:
    build_windows = _load_script_module("build_windows_script", "scripts/build_windows.py")
    build_macos = _load_script_module("build_macos_script", "scripts/build_macos.py")

    # Simulate a future 3.13.99 patch release while licenses/ holds Python-3.13.13.txt.
    fake_ver = SimpleNamespace(major=3, minor=13, micro=99)
    monkeypatch.setattr(build_windows.sys, "version_info", fake_ver)
    monkeypatch.setattr(build_macos.sys, "version_info", fake_ver)

    win_app = tmp_path / "win_app"
    win_app.mkdir()
    build_windows.bundle_notices(win_app)
    win_licenses = {p.name for p in (win_app / "licenses").rglob("*") if p.is_file()}
    assert "PyObjC-12.2.2.txt" not in win_licenses
    assert "Py2app-0.28.10-runtime.txt" not in win_licenses
    assert "Pystray-0.19.5-GPL.txt" in win_licenses

    mac_app = tmp_path / "TokenPlanMonitor.app"
    mac_res = mac_app / "Contents" / "Resources"
    mac_res.mkdir(parents=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        (mac_res / name).write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    for src_file in (ROOT / "licenses").rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(ROOT / "licenses")
            dest = mac_res / "licenses" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(src_file.read_bytes())

    build_macos.prune_platform_licenses(mac_app)
    build_macos.verify_resources(mac_app)
    mac_licenses = {p.name for p in (mac_res / "licenses").rglob("*") if p.is_file()}
    assert "Pystray-0.19.5-GPL.txt" not in mac_licenses
    assert "Pystray-0.19.5-LGPL.txt" not in mac_licenses
    assert "PyObjC-12.2.2.txt" in mac_licenses


def test_launchers_use_shared_try_dispatch_cli_hook_without_duplication() -> None:
    assert not (ROOT / "scripts/windows_launcher.py").exists()
    assert not (ROOT / "scripts/macos_launcher.py").exists()
    for rel in ("scripts/app_launcher.py",):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "try_dispatch_cli_hook" in text
        assert "_is_antigravity" not in text
        assert "_dispatch_agent_hook" not in text
        assert "antigravity" not in text.lower()
        assert "{}" not in text


def test_try_dispatch_cli_hook_behavior(tmp_path, monkeypatch) -> None:
    assert hook_cli.try_dispatch_cli_hook([]) is None
    assert hook_cli.try_dispatch_cli_hook(["--self-check"]) is None

    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    code = hook_cli.try_dispatch_cli_hook(
        [
            "agent-hook",
            "--agent",
            "antigravity",
            "--event",
            "PreToolUse",
            "--session",
            "conv-1",
            "--data-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert buf.getvalue().strip() == "{}"

    # Fail-safe: even if handle_hook_cli raises, antigravity still gets {} and exit 0.
    buf2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf2)
    monkeypatch.setattr(hook_cli, "handle_hook_cli", lambda _argv: (_ for _ in ()).throw(RuntimeError("boom")))
    code2 = hook_cli.try_dispatch_cli_hook(["agent-hook", "--agent=antigravity"])
    assert code2 == 0
    assert buf2.getvalue().strip() == "{}"
