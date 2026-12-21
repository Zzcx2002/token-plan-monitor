"""Tests for core/openclaw_cli.py (three-file JSON merger & OAuth/models.json invariants)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from token_plan_monitor.core import openclaw_cli
from token_plan_monitor.core.openclaw_cli import (
    VALID_OPENCLAW_APIS,
    OpenClawApplyRequest,
    OpenClawConfigError,
    OpenClawPaths,
    apply_openclaw_config,
    plan_openclaw_patch,
    read_openclaw_config,
    resolve_openclaw_paths,
    restore_openclaw_default,
)


def _req(
    *,
    provider: str = "bailian",
    provider_id: str = "tpm-bailian",
    base_url: str = "https://coding.dashscope.aliyuncs.com/v1",
    model: str = "qwen3.8-max",
    api: str = "openai-completions",
    auth_style: str = "api_key",
    api_key: str = "test-oc-key-001",
    env_key: str = "DASHSCOPE_API_KEY",
) -> OpenClawApplyRequest:
    return OpenClawApplyRequest(
        provider=provider,
        provider_id=provider_id,
        provider_name="阿里云百炼",
        base_url=base_url,
        model=model,
        api=api,
        auth_style=auth_style,
        api_key=api_key,
        env_key=env_key,
    )


def _paths(tmp_path: Path) -> OpenClawPaths:
    return resolve_openclaw_paths({"OPENCLAW_STATE_DIR": str(tmp_path / ".openclaw")}, tmp_path)


def test_resolve_openclaw_paths_env_precedence_and_agent_id_guard(tmp_path: Path) -> None:
    home = tmp_path / "home"
    p_def = resolve_openclaw_paths({}, home)
    assert p_def.config_path == home / ".openclaw" / "openclaw.json"
    assert p_def.auth_profiles_path == home / ".openclaw" / "agents" / "main" / "agent" / "auth-profiles.json"
    assert p_def.models_path == home / ".openclaw" / "agents" / "main" / "agent" / "models.json"

    custom_cfg = tmp_path / "alt" / "custom.json"
    p_env = resolve_openclaw_paths(
        {"OPENCLAW_STATE_DIR": str(tmp_path / "state"), "OPENCLAW_CONFIG_PATH": str(custom_cfg)},
        home,
        agent_id="worker-1",
    )
    assert p_env.config_path == custom_cfg
    assert p_env.auth_profiles_path == tmp_path / "state" / "agents" / "worker-1" / "agent" / "auth-profiles.json"

    with pytest.raises(OpenClawConfigError):
        resolve_openclaw_paths({}, home, agent_id="../escape")


@pytest.mark.parametrize("api", VALID_OPENCLAW_APIS)
def test_openclaw_preserves_merge_mode_fallbacks_and_all_three_apis(tmp_path: Path, api: str) -> None:
    paths = _paths(tmp_path)
    paths.config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.config_path.write_text(
        json.dumps(
            {
                "models": {
                    "mode": "merge",
                    "providers": {
                        "user-openai": {"baseUrl": "https://api.openai.com/v1", "api": "openai-responses"}
                    },
                },
                "agents": {
                    "defaults": {
                        "model": {
                            "primary": "user-openai/gpt-5",
                            "fallbacks": ["user-openai/gpt-4.1", "anthropic/claude-sonnet-4"],
                        },
                        "models": {"user-openai/gpt-5": {"alias": "main"}},
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    url = (
        "https://coding.dashscope.aliyuncs.com/apps/anthropic"
        if api == "anthropic-messages"
        else "https://coding.dashscope.aliyuncs.com/v1"
    )
    res = apply_openclaw_config(paths, _req(api=api, base_url=url))
    assert res.api == api
    assert res.models_json_synced is False
    # models.json MUST NOT be created when absent
    assert not paths.models_path.exists()

    cfg = json.loads(paths.config_path.read_text(encoding="utf-8"))
    assert cfg["models"]["mode"] == "merge"
    assert "user-openai" in cfg["models"]["providers"]
    entry = cfg["models"]["providers"]["tpm-bailian"]
    assert entry["api"] == api
    assert entry["baseUrl"] == url
    assert entry["auth"] == "api-key"
    assert entry["apiKey"] == "test-oc-key-001"
    assert any(m["id"] == "qwen3.8-max" for m in entry["models"])
    assert cfg["agents"]["defaults"]["model"]["primary"] == "tpm-bailian/qwen3.8-max"
    assert cfg["agents"]["defaults"]["model"]["fallbacks"] == ["user-openai/gpt-4.1", "anthropic/claude-sonnet-4"]
    assert "user-openai/gpt-5" in cfg["agents"]["defaults"]["models"]
    assert "tpm-bailian/qwen3.8-max" in cfg["agents"]["defaults"]["models"]


def test_openclaw_auth_profiles_never_touches_oauth_profiles(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.auth_profiles_path.parent.mkdir(parents=True, exist_ok=True)
    oauth_profile = {
        "type": "oauth",
        "provider": "openai-codex",
        "access": "dummy-oauth-access",
        "refresh": "dummy-oauth-refresh",
        "expiresAt": 1999999999,
    }
    other_profile = {"type": "api_key", "provider": "anthropic", "key": "dummy-other-key"}
    paths.auth_profiles_path.write_text(
        json.dumps(
            {
                "version": 1,
                "profiles": {
                    "openai-codex:default": oauth_profile,
                    "anthropic:default": other_profile,
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    apply_openclaw_config(paths, _req(auth_style="api_key"))
    auth_after = json.loads(paths.auth_profiles_path.read_text(encoding="utf-8"))
    keys = list(auth_after["profiles"].keys())
    assert keys[:2] == ["openai-codex:default", "anthropic:default"]
    assert auth_after["profiles"]["openai-codex:default"] == oauth_profile
    assert auth_after["profiles"]["anthropic:default"] == other_profile
    assert auth_after["profiles"]["tpm-bailian:default"] == {
        "type": "api_key",
        "provider": "tpm-bailian",
        "key": "test-oc-key-001",
    }

    # Switching to env_key removes only tpm-bailian:default and leaves OAuth intact
    apply_openclaw_config(paths, _req(auth_style="env_key", env_key="DASHSCOPE_API_KEY"))
    auth_env = json.loads(paths.auth_profiles_path.read_text(encoding="utf-8"))
    assert list(auth_env["profiles"].keys()) == ["openai-codex:default", "anthropic:default"]
    assert auth_env["profiles"]["openai-codex:default"] == oauth_profile

    # Restore also leaves OAuth strictly untouched
    apply_openclaw_config(paths, _req(auth_style="api_key"))
    restore_openclaw_default(paths)
    auth_restored = json.loads(paths.auth_profiles_path.read_text(encoding="utf-8"))
    assert list(auth_restored["profiles"].keys()) == ["openai-codex:default", "anthropic:default"]
    assert auth_restored["profiles"]["openai-codex:default"] == oauth_profile


def test_openclaw_models_json_merge_shadow_sync_and_untouched_when_absent(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.models_path.parent.mkdir(parents=True, exist_ok=True)

    # Case 1: models.json exists WITHOUT managed provider -> untouched
    unrelated_models = {"providers": {"other-prov": {"baseUrl": "https://other.example/v1", "apiKey": "keep"}}}
    paths.models_path.write_text(json.dumps(unrelated_models), encoding="utf-8")
    before_bytes = paths.models_path.read_bytes()
    res_no_sync = apply_openclaw_config(paths, _req())
    assert res_no_sync.models_json_synced is False
    assert paths.models_path.read_bytes() == before_bytes

    # Case 2: models.json exists WITH managed provider holding stale baseUrl & apiKey -> synced to break merge shadow!
    stale_models = {
        "providers": {
            "other-prov": {"baseUrl": "https://other.example/v1", "apiKey": "keep"},
            "tpm-bailian": {
                "baseUrl": "https://stale.old.example/v1",
                "api": "openai-completions",
                "apiKey": "stale-literal-key",
                "models": [{"id": "old-model", "name": "old-model"}],
            },
        }
    }
    paths.models_path.write_text(json.dumps(stale_models), encoding="utf-8")

    # Apply with api_key updates baseUrl + apiKey in models.json
    res_sync = apply_openclaw_config(
        paths, _req(base_url="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", api_key="fresh-key-99")
    )
    assert res_sync.models_json_synced is True
    m_after = json.loads(paths.models_path.read_text(encoding="utf-8"))
    assert m_after["providers"]["other-prov"] == unrelated_models["providers"]["other-prov"]
    assert m_after["providers"]["tpm-bailian"]["baseUrl"] == "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    assert m_after["providers"]["tpm-bailian"]["apiKey"] == "fresh-key-99"
    assert any(m["id"] == "qwen3.8-max" for m in m_after["providers"]["tpm-bailian"]["models"])

    # Apply with env_key REMOVES stale literal apiKey from models.json so env SecretRef takes effect!
    res_env = apply_openclaw_config(paths, _req(auth_style="env_key", env_key="DASHSCOPE_API_KEY"))
    assert res_env.models_json_synced is True
    m_env = json.loads(paths.models_path.read_text(encoding="utf-8"))
    assert "apiKey" not in m_env["providers"]["tpm-bailian"]
    cfg_env = json.loads(paths.config_path.read_text(encoding="utf-8"))
    assert cfg_env["models"]["providers"]["tpm-bailian"]["apiKey"] == {
        "source": "env",
        "provider": "default",
        "id": "DASHSCOPE_API_KEY",
    }


def test_openclaw_corrupt_json_backups_0600_and_restore_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    paths.config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.config_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(OpenClawConfigError):
        read_openclaw_config(paths)
    with pytest.raises(OpenClawConfigError):
        apply_openclaw_config(paths, _req())
    # Corrupt original file must not be overwritten
    assert paths.config_path.read_text(encoding="utf-8") == "{corrupt json"

    # Valid config + 0o600 verification + restore fallback switch
    paths.config_path.write_text(
        json.dumps(
            {
                "models": {"mode": "merge", "providers": {}},
                "agents": {"defaults": {"model": {"primary": "openai/gpt-5", "fallbacks": ["openai/gpt-4.1"]}}},
            }
        ),
        encoding="utf-8",
    )
    modes: list[int] = []
    real_write = openclaw_cli.atomic_write_bytes

    def _spy_write(path: Path, data: bytes, *, mode: int = 0o600, fsync: bool = True) -> None:
        modes.append(mode)
        real_write(path, data, mode=mode, fsync=fsync)

    monkeypatch.setattr(openclaw_cli, "atomic_write_bytes", _spy_write)

    _, digest, _, _ = read_openclaw_config(paths)
    res = apply_openclaw_config(paths, _req(), expected_version=digest, now=1700000100.0)
    assert res.backup_paths and all(p.exists() for p in res.backup_paths)
    assert modes and all(m == 0o600 for m in modes)

    # Optimistic conflict rejected
    with pytest.raises(OpenClawConfigError):
        apply_openclaw_config(paths, _req(), expected_version=digest)

    # Restore switches primary back to non-managed fallback
    restored = restore_openclaw_default(paths, expected_version=res.written_digest, now=1700000200.0)
    assert restored.restored_default is True
    cfg_after = json.loads(paths.config_path.read_text(encoding="utf-8"))
    assert "tpm-bailian" not in cfg_after["models"]["providers"]
    assert cfg_after["agents"]["defaults"]["model"]["primary"] == "openai/gpt-4.1"

    # Secrets are masked in plan_openclaw_patch change summary
    _, _, _, summary = plan_openclaw_patch({}, None, None, _req(api_key="super-secret-oc-key"))
    assert all("super-secret-oc-key" not in line for line in summary)


def test_openclaw_symlink_guard_and_blank_env_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    fallback_home = tmp_path / "oc-home"
    p_blank_state = resolve_openclaw_paths(
        {"OPENCLAW_STATE_DIR": "   ", "OPENCLAW_HOME": str(fallback_home), "OPENCLAW_CONFIG_PATH": "  "},
        home,
    )
    assert p_blank_state.state_dir == fallback_home
    assert p_blank_state.config_path == fallback_home / "openclaw.json"

    p_all_blank = resolve_openclaw_paths({"OPENCLAW_STATE_DIR": "\t ", "OPENCLAW_HOME": "  "}, home)
    assert p_all_blank.state_dir == home / ".openclaw"

    paths = _paths(tmp_path)
    monkeypatch.setattr(
        openclaw_cli,
        "guard_safe_config_path",
        lambda _p: (_ for _ in ()).throw(PermissionError("symlink rejected")),
    )
    with pytest.raises(OpenClawConfigError):
        read_openclaw_config(paths)
    with pytest.raises(OpenClawConfigError):
        apply_openclaw_config(paths, _req())


def test_openclaw_three_file_partial_write_rolls_back_in_reverse_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    paths.config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.models_path.parent.mkdir(parents=True, exist_ok=True)

    orig_cfg = json.dumps({"models": {"mode": "merge", "providers": {}}, "custom": "keep"}, indent=2).encode("utf-8")
    orig_models = json.dumps(
        {"providers": {"tpm-bailian": {"baseUrl": "https://old.example/v1", "api": "openai-completions", "models": []}}}
    ).encode("utf-8")
    paths.config_path.write_bytes(orig_cfg)
    paths.models_path.write_bytes(orig_models)
    assert not paths.auth_profiles_path.exists()

    real_write = openclaw_cli.atomic_write_bytes
    calls: list[Path] = []

    def _fail_on_models(path: Path, data: bytes, *, mode: int = 0o600, fsync: bool = True) -> None:
        calls.append(path)
        if path == paths.models_path:
            raise OSError("simulated disk full")
        real_write(path, data, mode=mode, fsync=fsync)

    monkeypatch.setattr(openclaw_cli, "atomic_write_bytes", _fail_on_models)

    with pytest.raises(OpenClawConfigError) as exc_info:
        apply_openclaw_config(paths, _req(), now=1700000300.0)

    msg = exc_info.value.message
    assert "已逆序回滚" in msg
    assert "备份文件" in msg
    # File 1 (openclaw.json) rolled back to exact original bytes
    assert paths.config_path.read_bytes() == orig_cfg
    # File 2 (auth-profiles.json, newly created) deleted during rollback
    assert not paths.auth_profiles_path.exists()
    # File 3 (models.json) unchanged
    assert paths.models_path.read_bytes() == orig_models


def test_openclaw_restore_noop_without_managed_entries_skips_backup_and_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    paths.config_path.parent.mkdir(parents=True, exist_ok=True)
    orig = json.dumps({"models": {"mode": "merge", "providers": {"user-only": {"baseUrl": "https://u.example/v1"}}}}).encode("utf-8")
    paths.config_path.write_bytes(orig)

    written: list[Path] = []
    monkeypatch.setattr(openclaw_cli, "atomic_write_bytes", lambda p, *_a, **_kw: written.append(p))

    res = restore_openclaw_default(paths, now=1700000400.0)
    assert res.restored_default is True
    assert res.backup_paths == ()
    assert written == []
    assert paths.config_path.read_bytes() == orig
