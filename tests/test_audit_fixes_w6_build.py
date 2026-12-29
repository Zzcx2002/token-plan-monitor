"""Regression tests for Wave 6 build, workflow, site, fixture, and docs audit fixes."""
from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import json
import os
import plistlib
import socket
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_workflow_hardening() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "\npermissions:\n  contents: read\n" in text
    assert "if: startsWith(github.ref, 'refs/tags/v')" in text
    assert "permissions:\n      contents: write" in text
    assert 'python-version: "3.13"' in text
    assert 'python-version: "3.12"' in text  # gate job only
    assert "cache-dependency-path: requirements-windows-build.txt" in text
    assert "cache-dependency-path: requirements-macos-build.txt" in text
    assert "pip install -r requirements-windows-build.txt && pip install --no-build-isolation --no-deps -e ." in text
    assert "pip install -r requirements-macos-build.txt && pip install --no-build-isolation --no-deps -e ." in text
    assert "run: mypy" in text
    assert "pytest -q tests/test_architecture.py tests/test_build_invariants.py tests/test_wave6_build.py" in text
    assert "hdiutil detach /tmp/tpm-dmg || true" in text
    assert "/usr/bin/codesign --verify --deep --strict /tmp/tpm-dmg/TokenPlanMonitor.app" in text
    assert "/tmp/tpm-dmg/TokenPlanMonitor.app/Contents/MacOS/TokenPlanMonitor agent-hook" in text


def test_ci_and_pages_workflows_hardening() -> None:
    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "\npermissions:\n  contents: read\n" in ci_text
    assert "concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n" in ci_text
    assert "cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}" in ci_text

    pages_text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    install_idx = pages_text.index("npx playwright install --with-deps chromium")
    test_idx = pages_text.index("run: npm test")
    upload_idx = pages_text.index("uses: actions/upload-pages-artifact@v3")
    assert install_idx < test_idx < upload_idx


def test_setup_macos_uses_root_package_and_preserves_invariants() -> None:
    tree = ast.parse((ROOT / "setup_macos.py").read_text(encoding="utf-8"))
    packages: list[str] = []
    plist_values: dict[str, object] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "packages" and isinstance(v, ast.List):
                    packages = [elt.value for elt in v.elts if isinstance(elt, ast.Constant)]
                if isinstance(k, ast.Constant) and k.value == "plist" and isinstance(v, ast.Dict):
                    for pk, pv in zip(v.keys, v.values):
                        if isinstance(pk, ast.Constant) and isinstance(pv, ast.Constant):
                            plist_values[str(pk.value)] = pv.value
    assert "token_plan_monitor" in packages
    assert "PIL" in packages
    assert not any(pkg.startswith("token_plan_monitor.") for pkg in packages)
    assert plist_values.get("CFBundleVersion") == "8"


def test_build_macos_prunes_dotted_dirs_strips_plist_and_verifies_pins(tmp_path, monkeypatch) -> None:
    build_macos = _load_script_module("build_macos_w6_audit", "scripts/build_macos.py")

    app = tmp_path / "TokenPlanMonitor.app"
    dotted = app / "Contents" / "Resources" / "lib" / "python3.13" / "token_plan_monitor.core"
    dotted.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="dotted token_plan_monitor"):
        build_macos.prune_excluded_code(app)

    dotted.rmdir()
    build_macos.prune_excluded_code(app)

    info_plist = app / "Contents" / "Info.plist"
    info_plist.parent.mkdir(parents=True, exist_ok=True)
    with info_plist.open("wb") as handle:
        plistlib.dump(
            {
                "CFBundleExecutable": "TokenPlanMonitor",
                "PythonInfoDict": {
                    "PythonExecutable": "/Users/dev/.venv-build/bin/python",
                    "PythonLongVersion": "3.13.9",
                },
            },
            handle,
        )
    build_macos.strip_bundle_plist_paths(app)
    with info_plist.open("rb") as handle:
        cleaned = plistlib.load(handle)
    assert "PythonExecutable" not in cleaned["PythonInfoDict"]
    assert cleaned["PythonInfoDict"]["PythonLongVersion"] == "3.13.9"

    req = tmp_path / "reqs.txt"
    req.write_text("demo-pkg==1.2.3\n", encoding="utf-8")
    monkeypatch.setattr(importlib.metadata, "version", lambda _pkg: "1.2.3")
    build_macos.verify_installed_pins(req)

    monkeypatch.setattr(importlib.metadata, "version", lambda _pkg: "9.9.9")
    with pytest.raises(RuntimeError, match="demo-pkg==1.2.3"):
        build_macos.verify_installed_pins(req)


def test_build_macos_probe_bundle_requires_python_state_and_native_imports(tmp_path, monkeypatch) -> None:
    build_macos = _load_script_module("build_macos_w6_audit", "scripts/build_macos.py")

    app = tmp_path / "TokenPlanMonitor.app"
    macos_dir = app / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True)
    bundle_exe = macos_dir / "TokenPlanMonitor"
    bundle_exe.write_bytes(b"")

    def _run_without_python(cmd, **_kwargs):
        if Path(cmd[0]) == bundle_exe:
            data_dir = Path(cmd[cmd.index("--data-dir") + 1])
            (data_dir / "agent-state").mkdir(parents=True, exist_ok=True)
            (data_dir / "agent-state" / "antigravity__probe-s1.json").write_text("{}", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="{}\n", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(build_macos.subprocess, "run", _run_without_python)
    with pytest.raises(RuntimeError, match="Missing frozen Python interpreter"):
        build_macos.probe_bundle(app)

    (macos_dir / "python").write_bytes(b"")
    seen_cmds: list[list[str]] = []

    def _run_complete(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        if Path(cmd[0]) == bundle_exe:
            payload = json.loads(kwargs["input"])
            assert payload == {"session_id": "probe-s1", "tool_name": "Bash"}
            data_dir = Path(cmd[cmd.index("--data-dir") + 1])
            (data_dir / "agent-state").mkdir(parents=True, exist_ok=True)
            (data_dir / "agent-state" / "antigravity__probe-s1.json").write_text("{}", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="{}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(build_macos.subprocess, "run", _run_complete)
    build_macos.probe_bundle(app)
    assert len(seen_cmds) == 2
    import_code = seen_cmds[1][-1]
    for mod_name in ("AppKit", "Foundation", "Quartz", "UserNotifications", "token_plan_monitor.macos.ui"):
        assert mod_name in import_code


def test_build_windows_pins_excludes_and_probe_cleanup(tmp_path, monkeypatch) -> None:
    build_windows = _load_script_module("build_windows_w6_audit", "scripts/build_windows.py")

    req = tmp_path / "reqs-win.txt"
    req.write_text("demo-win==2.0.0\n", encoding="utf-8")
    monkeypatch.setattr(importlib.metadata, "version", lambda _pkg: "2.0.0")
    build_windows.verify_installed_pins(req)

    def _missing(_pkg: str) -> str:
        raise importlib.metadata.PackageNotFoundError(_pkg)

    monkeypatch.setattr(importlib.metadata, "version", _missing)
    with pytest.raises(RuntimeError, match="not installed"):
        build_windows.verify_installed_pins(req)

    win_src = (ROOT / "scripts" / "build_windows.py").read_text(encoding="utf-8")
    assert '"--exclude-module", "iniconfig"' in win_src
    assert '"--exclude-module", "colorama"' in win_src

    work_app = tmp_path / "TokenPlanMonitor"
    work_app.mkdir()
    (work_app / "TokenPlanMonitor.exe").write_bytes(b"")
    monkeypatch.setattr(build_windows, "_check_instance_mutex_free", lambda _d: None)
    monkeypatch.setattr(
        build_windows.subprocess,
        "Popen",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("spawn failed")),
    )
    with pytest.raises(OSError, match="spawn failed"):
        build_windows.probe_tray_launch(work_app)
    assert not (work_app / ".probe-env").exists()


def test_new_app_shortcuts_target_exe_icon_and_pyproject_mypy() -> None:
    ps1_text = (ROOT / "scripts" / "New-AppShortcuts.ps1").read_bytes().decode("utf-8-sig")
    assert '$iconLocation = "$targetPath,0"' in ps1_text
    assert "$requiredPaths = @($targetPath)" in ps1_text

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "src/token_plan_monitor/__main__.py" in pyproject["tool"]["mypy"]["files"]


def test_site_meta_order_codex_caveat_and_tabpanel_a11y() -> None:
    layout = (ROOT / "site" / "src" / "layouts" / "BaseLayout.astro").read_text(encoding="utf-8")
    assert layout.index('id="theme-color-light"') < layout.index("<script is:inline>")
    assert layout.index('id="theme-color-dark"') < layout.index("<script is:inline>")

    hero_card = (ROOT / "site" / "src" / "components" / "HeroQuotaCard.astro").read_text(encoding="utf-8")
    assert "panelLabel" not in hero_card

    types_ts = (ROOT / "site" / "src" / "content" / "types.ts").read_text(encoding="utf-8")
    assert "panelLabel" not in types_ts

    zh_ts = (ROOT / "site" / "src" / "content" / "zh.ts").read_text(encoding="utf-8")
    en_ts = (ROOT / "site" / "src" / "content" / "en.ts").read_text(encoding="utf-8")
    assert "panelLabel" not in zh_ts
    assert "panelLabel" not in en_ts
    assert "~/.codex/config.toml（可选环境变量引用，绝不触碰 auth.json）" in zh_ts
    assert "~/.codex/config.toml (optional env-var mode omits the token; auth.json is never touched)" in en_ts

    pkg = json.loads((ROOT / "site" / "package.json").read_text(encoding="utf-8"))
    assert pkg["scripts"]["test:install"] == "playwright install chromium"


def test_conftest_isolation_socket_timeout_and_rfc5737_dns() -> None:
    # _isolate_data_dir must keep TOKEN_PLAN_MONITOR_DATA_DIR isolated even if pre-set in env.
    assert "TOKEN_PLAN_MONITOR_DATA_DIR" in os.environ
    assert "appdata" in os.environ["TOKEN_PLAN_MONITOR_DATA_DIR"]

    infos = socket.getaddrinfo("example.com", 443)
    assert infos[0][4][0] == "192.0.2.1"

    import tests.conftest as conftest_mod

    s_a, s_b = conftest_mod._memory_socketpair()
    try:
        s_a.settimeout(0.05)
        reader = s_a.makefile("rb")
        with pytest.raises(TimeoutError):
            reader.read(1)
    finally:
        s_a.close()
        s_b.close()


def test_gitignore_architecture_and_docs_fixes() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for entry in (".DS_Store", "Thumbs.db", "self-check-result.txt"):
        assert entry in gitignore

    arch_src = (ROOT / "tests" / "test_architecture.py").read_text(encoding="utf-8")
    assert 'p.is_file() and p.suffix == ".py"' in arch_src

    dev_doc = (ROOT / "docs" / "development.md").read_text(encoding="utf-8")
    assert "- [CI 发布（打 tag 触发）](#ci-发布打-tag-触发)" in dev_doc
    assert "metered/clients/`：`__init__.py`" in dev_doc
    assert ".venv\\Scripts\\python.exe -m pip install --no-build-isolation --no-deps -e ." in dev_doc
    assert "theme-light-popup.png" in dev_doc
    assert "popup-collapsed" not in dev_doc

    readme_zh = (ROOT / "README.md").read_text(encoding="utf-8")
    readme_en = (ROOT / "README.en.md").read_text(encoding="utf-8")
    assert "snapshot.json" not in readme_zh
    assert "snapshot.json" not in readme_en
    assert "powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\New-AppShortcuts.ps1" in dev_doc
    assert "](docs/development.md" in readme_zh
    assert "](docs/development.md" in readme_en
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "packages/commands/src/commands/usage/" in notices
    assert "](THIRD_PARTY_NOTICES.md" in readme_zh
    assert "](THIRD_PARTY_NOTICES.md" in readme_en


def test_site_r10_readme_offload_honesty_and_notices() -> None:
    import re

    readme_zh_bytes = (ROOT / "README.md").read_bytes()
    readme_en_bytes = (ROOT / "README.en.md").read_bytes()
    readme_zh = readme_zh_bytes.decode("utf-8")
    readme_en = readme_en_bytes.decode("utf-8")

    assert len(readme_zh_bytes.decode("utf-8").splitlines()) <= 190
    assert len(readme_zh_bytes) <= 16384
    assert len(readme_en_bytes.decode("utf-8").splitlines()) <= 195
    assert len(readme_en_bytes) <= 16384

    zh_h2 = [line for line in readme_zh.splitlines() if line.startswith("## ")]
    en_h2 = [line for line in readme_en.splitlines() if line.startswith("## ")]
    assert len(zh_h2) == 9
    assert len(en_h2) == 9
    assert zh_h2[6] == "## 隐私与安全边界"
    assert en_h2[6] == "## Privacy and Security Boundaries"
    assert "docs/glossary-zh-en.md" in readme_en

    offloaded = (
        "user-guide.md",
        "cli-hookup.md",
        "data-and-uninstall.md",
        "providers-and-pricing.md",
        "glossary-zh-en.md",
    )
    for name in offloaded:
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert len(text.strip()) > 500, name
        assert f"](docs/{name}" in readme_zh
        assert f"](docs/{name}" in readme_en

    cli_doc = (ROOT / "docs" / "cli-hookup.md").read_text(encoding="utf-8")
    assert "~/.codex/config.toml" in cli_doc
    assert "auth.json" in cli_doc
    assert "%LOCALAPPDATA%\\hermes\\config.yaml" in cli_doc
    assert "~/.hermes/config.yaml" in cli_doc
    assert "](docs/cli-hookup.md" in readme_zh and "](docs/cli-hookup.md" in readme_en

    uninstall_doc = (ROOT / "docs" / "data-and-uninstall.md").read_text(encoding="utf-8")
    for slot in (
        "plan:{safe_id}:credentials",
        "plan_inference:{safe_id}:{scope_slug}",
        "hookup_manual:{provider}",
        "hookup_manual:custom:{origin_sha256_16}",
    ):
        assert slot in uninstall_doc
        assert slot in readme_zh
        assert slot in readme_en

    dev_doc = (ROOT / "docs" / "development.md").read_text(encoding="utf-8")
    for section in (
        "## Windows：从源码运行与快捷方式",
        "## Windows：打包便携版",
        "## README 截图的再生成",
        "## CI 发布（打 tag 触发）",
    ):
        assert section in dev_doc
    assert "settings-claude-code" not in dev_doc

    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "ef7b77dee255e2c3b9a594de454eae21476ca687" in notices
    assert "fa8330c27862635f7d769c5488c33a06a47063d5" in notices
    assert "src-tauri/src/services/coding_plan.rs" in notices

    zh_ts = (ROOT / "site" / "src" / "content" / "zh.ts").read_text(encoding="utf-8")
    en_ts = (ROOT / "site" / "src" / "content" / "en.ts").read_text(encoding="utf-8")
    og_script = (ROOT / "site" / "scripts" / "make-icons-and-og.mjs").read_text(encoding="utf-8")
    for banned in (
        "b3206df",
        "f4568bc",
        "PrivWS",
        "GDI 16",
        "Golden Oracle",
        "5-L1",
        "pystray",
        "PLANNER_RESPONSE",
        "Windows 灵动岛",
        "双端灵动岛",
        "cache_write",
        "缓存写",
        "\u2192",
        "#7E8799",
    ):
        for label, text in (
            ("README.md", readme_zh),
            ("README.en.md", readme_en),
            ("zh.ts", zh_ts),
            ("en.ts", en_ts),
            ("make-icons-and-og.mjs", og_script),
        ):
            assert banned not in text, f"{banned} found in {label}"
            assert not re.search(r"\bOC\b", text), f"OC found in {label}"
            assert not re.search(r"不是[^。\n]{1,40}，而是", text), f"AI contrast found in {label}"
            assert not re.search(r"无[^。\n、]{1,20}、无[^。\n、]{1,20}、无", text), f"AI triple found in {label}"
