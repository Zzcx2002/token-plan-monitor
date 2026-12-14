"""Wave 6B tests for build scripts, launchers, manifest, and packaging hardening."""
from __future__ import annotations

import ast
import ctypes
import importlib.util
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import token_plan_monitor.__main__ as main_mod
from token_plan_monitor import __version__
from token_plan_monitor.core.instance import SingleInstance

ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_windows_scoped_mutex_matches_single_instance(tmp_path, monkeypatch) -> None:
    build_windows = _load_script_module("build_windows_w6", "scripts/build_windows.py")
    data_dir = tmp_path / "TokenPlanMonitor" / "data"
    data_dir.mkdir(parents=True)

    inst = SingleInstance(lock_dir=data_dir)
    if sys.platform == "win32":
        assert build_windows._scoped_mutex_name(data_dir) == inst.name
    else:
        assert build_windows._scoped_mutex_name(data_dir).startswith(
            r"Local\TokenPlanMonitor.SingleInstance."
        )

    opened: list[str] = []

    class _FakeKernel32:
        class _Fn:
            argtypes: list[object] = []
            restype: object = None

            def __init__(self, cb):
                self._cb = cb

            def __call__(self, *args):
                return self._cb(*args)

        def __init__(self):
            self.OpenMutexW = self._Fn(self._open)
            self.CloseHandle = self._Fn(lambda _h: True)

        def _open(self, _access, _inherit, name):
            opened.append(name)
            return 1234

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_kw: _FakeKernel32(), raising=False)
    try:
        build_windows._check_instance_mutex_free(data_dir)
    except RuntimeError as exc:
        assert build_windows._scoped_mutex_name(data_dir) in str(exc)
    else:
        raise AssertionError("Expected RuntimeError when mutex handle is non-null")
    assert opened == [build_windows._scoped_mutex_name(data_dir)]


def test_windows_run_self_check_uses_isolated_env(tmp_path, monkeypatch) -> None:
    build_windows = _load_script_module("build_windows_w6", "scripts/build_windows.py")
    work_app = tmp_path / "TokenPlanMonitor"
    work_app.mkdir()
    (work_app / "TokenPlanMonitor.exe").write_bytes(b"")

    captured: dict[str, object] = {}

    def _fake_run(cmd, *, cwd=None, env=None, timeout=None):
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        captured["env"] = env
        captured["timeout"] = timeout
        (work_app / "self-check-result.txt").write_text("SELF-CHECK OK\n", encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(build_windows.subprocess, "run", _fake_run)
    build_windows.run_self_check(work_app)

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["PYTHONNOUSERSITE"] == "1"
    assert "TOKEN_PLAN_MONITOR_DATA_DIR" not in env
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "USERPROFILE", "HOME"):
        assert str(work_app / ".probe-env") in env[key]
    assert not (work_app / ".probe-env").exists()
    assert not (work_app / "self-check-result.txt").exists()


def test_windows_and_macos_exclude_non_shipping_licenses() -> None:
    build_windows = _load_script_module("build_windows_w6", "scripts/build_windows.py")
    build_macos = _load_script_module("build_macos_w6", "scripts/build_macos.py")

    common_excluded = [
        Path("Setuptools-80.10.2.txt"),
        Path("Setuptools-config-NOTICE.txt"),
        Path("setuptools-vendored/wheel-0.46.3.dist-info/licenses/LICENSE.txt"),
        Path("Pygments-2.21.0.txt"),
        Path("Pluggy-1.7.0.txt"),
    ]
    for rel in common_excluded:
        assert not build_windows._is_windows_license(rel)
        assert not build_macos._is_macos_license(rel)

    assert not build_windows._is_windows_license(Path("Python-3.13.9.txt"))
    assert not build_windows._is_windows_license(Path("OpenSSL-3.0.18.txt"))
    assert not build_windows._is_windows_license(Path("ZlibNG-2.3.3.md"))
    assert build_windows._is_windows_license(Path("Python-3.13.13.txt"))
    assert build_windows._is_windows_license(Path("OpenSSL-3.0.19.txt"))
    assert build_windows._is_windows_license(Path("Zlib-1.3.1.txt"))
    assert build_windows._is_windows_license(Path("LibFFI-3.4.6.txt"))

    assert not build_macos._is_macos_license(Path("Python-3.13.13.txt"))
    assert not build_macos._is_macos_license(Path("OpenSSL-3.0.19.txt"))
    assert not build_macos._is_macos_license(Path("Zlib-1.3.1.txt"))
    assert not build_macos._is_macos_license(Path("LibFFI-3.4.6.txt"))
    assert build_macos._is_macos_license(Path("Python-3.13.9.txt"))
    assert build_macos._is_macos_license(Path("OpenSSL-3.0.18.txt"))
    assert build_macos._is_macos_license(Path("ZlibNG-2.3.3.md"))


def test_windows_version_file_and_manifest_sync(tmp_path) -> None:
    build_windows = _load_script_module("build_windows_w6", "scripts/build_windows.py")
    vf = build_windows.write_version_file(__version__, tmp_path / "ver.txt")
    text = vf.read_text(encoding="utf-8")
    expected_tuple = build_windows._version_tuple(__version__)
    expected_quad = ".".join(str(x) for x in expected_tuple)
    assert f"filevers={expected_tuple}" in text
    assert f"StringStruct('FileVersion', '{expected_quad}')" in text
    assert f"StringStruct('ProductVersion', '{__version__}')" in text

    manifest_root = ET.fromstring((ROOT / "assets" / "TokenPlanMonitor.manifest").read_text(encoding="utf-8"))
    identity = manifest_root.find("{urn:schemas-microsoft-com:asm.v1}assemblyIdentity")
    assert identity is not None
    assert identity.attrib["version"] == expected_quad


def test_setup_macos_includes_pil_package() -> None:
    tree = ast.parse((ROOT / "setup_macos.py").read_text(encoding="utf-8"))
    packages: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "packages" and isinstance(v, ast.List):
                    packages = [elt.value for elt in v.elts if isinstance(elt, ast.Constant)]
    assert "PIL" in packages


def test_verify_macos_notifications_guards_platform_and_malformed_exit(tmp_path, monkeypatch) -> None:
    mod = _load_script_module("verify_macos_notifications_w6", "scripts/verify_macos_notifications.py")

    monkeypatch.setattr(mod.sys, "platform", "win32")
    assert mod.main() == 1

    fake_app = tmp_path / "TokenPlanMonitor.app"
    fake_app.mkdir()
    monkeypatch.setattr(mod, "APP", fake_app)
    monkeypatch.setattr(mod.sys, "platform", "darwin")

    import token_plan_monitor.core.paths as paths_mod

    monkeypatch.setattr(paths_mod, "log_directory", lambda: tmp_path)

    captured_cmds: list[list[str]] = []

    def _fake_run(cmd, check=False):
        captured_cmds.append(list(cmd))
        (tmp_path / "notify-probe.txt").write_text("step=1\nexit=not-an-int\n", encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", _fake_run)
    rc = mod.main()
    assert rc == 2
    assert captured_cmds == [["open", "-n", "-W", str(fake_app), "--args", "--notify-probe"]]


def test_main_delegates_hook_fast_path_without_is_antigravity_argv(monkeypatch) -> None:
    assert not hasattr(main_mod, "_is_antigravity_argv")
    import token_plan_monitor.agent.hook_cli as hook_cli

    seen: list[list[str]] = []
    monkeypatch.setattr(
        hook_cli,
        "try_dispatch_cli_hook",
        lambda argv: (seen.append(list(argv)), 0)[1],
    )
    rc = main_mod._dispatch_agent_hook_fast(["--agent", "claude_code"])
    assert rc == 0
    assert seen == [["agent-hook", "--agent", "claude_code"]]


def test_new_app_shortcuts_preserves_utf8_bom_and_params() -> None:
    raw = (ROOT / "scripts" / "New-AppShortcuts.ps1").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "[string]$TargetExe" in text
    assert "[string]$VenvPath" in text
    assert r'.venv' in text and r'Scripts\pythonw.exe' in text
