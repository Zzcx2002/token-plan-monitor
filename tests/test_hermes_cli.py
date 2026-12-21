"""Tests for core/hermes_cli.py (zero-PyYAML Rung-3 Hermes config writer)."""
from __future__ import annotations

from pathlib import Path

import pytest

from token_plan_monitor.core import hermes_cli
from token_plan_monitor.core.hermes_cli import (
    HERMES_MANAGED_PROVIDERS,
    VALID_HERMES_API_MODES,
    VALID_HERMES_AUTH_STYLES,
    HermesApplyRequest,
    HermesConfigError,
    apply_hermes_config,
    plan_hermes_patch,
    read_hermes_config,
    read_hermes_document,
    resolve_hermes_config_path,
    restore_hermes_default,
)


def _req(
    *,
    provider: str = "volcengine",
    slug: str = "tpm-volcengine",
    base_url: str = "https://ark.cn-beijing.volces.com/api/coding/v3",
    model: str = "doubao-seed-2.0-code",
    api_mode: str = "chat_completions",
    auth_style: str = "api_key",
    api_key: str = "test-hermes-key-001",
    env_key: str = "ARK_API_KEY",
    reasoning_effort: str = "",
) -> HermesApplyRequest:
    return HermesApplyRequest(
        provider=provider,
        slug=slug,
        provider_name="火山方舟",
        base_url=base_url,
        model=model,
        api_mode=api_mode,
        auth_style=auth_style,
        api_key=api_key,
        env_key=env_key,
        reasoning_effort=reasoning_effort,
    )


def test_resolve_hermes_config_path_platforms(tmp_path: Path) -> None:
    home = tmp_path / "home"
    custom = tmp_path / "custom-hermes"
    assert resolve_hermes_config_path({"HERMES_HOME": str(custom)}, home, platform="win32") == custom / "config.yaml"
    assert (
        resolve_hermes_config_path({"LOCALAPPDATA": str(tmp_path / "localapp")}, home, platform="win32")
        == tmp_path / "localapp" / "hermes" / "config.yaml"
    )
    assert (
        resolve_hermes_config_path({}, home, platform="win32")
        == home / "AppData" / "Local" / "hermes" / "config.yaml"
    )
    assert resolve_hermes_config_path({}, home, platform="darwin") == home / ".hermes" / "config.yaml"
    assert resolve_hermes_config_path({}, home, platform="linux") == home / ".hermes" / "config.yaml"


def test_hermes_rejects_unsafe_symlink_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "config.yaml"
    monkeypatch.setattr(
        hermes_cli,
        "guard_safe_config_path",
        lambda _p: (_ for _ in ()).throw(PermissionError("symlink rejected")),
    )
    with pytest.raises(HermesConfigError):
        read_hermes_document(cfg)
    with pytest.raises(HermesConfigError):
        apply_hermes_config(cfg, _req())


def test_hermes_preserves_comments_blank_lines_and_unrelated_sections(tmp_path: Path) -> None:
    original = (
        "# Top-level user header comment\n"
        "\n"
        "# Keep terminal settings\n"
        "terminal:\n"
        "  backend: local\n"
        "  timeout: 120\n"
        "\n"
        "# Keep existing user provider\n"
        "providers:\n"
        "  my-company:\n"
        "    name: \"Company LLM\"\n"
        "    base_url: \"https://llm.example.org/v1\"\n"
        "    api_mode: \"chat_completions\"\n"
        "    api_key: \"company-dummy-val\"\n"
        "\n"
        "# Model section comment\n"
        "model:\n"
        "  provider: \"custom\"\n"
        "  default: \"old-model\"\n"
        "  base_url: \"https://stale.example.org/v1\"\n"
        "  api_key: \"stale-key\"\n"
        "  api_mode: \"chat_completions\"\n"
        "  temperature: 0.2\n"
        "\n"
        "# Agent comment must remain untouched when reasoning_effort is empty\n"
        "agent:\n"
        "  max_turns: 40\n"
    )
    patched, changes = plan_hermes_patch(original, _req(reasoning_effort=""))
    assert "# Top-level user header comment" in patched
    assert "# Keep terminal settings\nterminal:\n  backend: local\n  timeout: 120" in patched
    assert "my-company:" in patched
    assert "company-dummy-val" in patched
    assert "temperature: 0.2" in patched
    # Conflicting bare keys stripped from model block
    parsed = read_hermes_config(patched)
    assert parsed["model"]["provider"] == "tpm-volcengine"
    assert parsed["model"]["default"] == "doubao-seed-2.0-code"
    assert "base_url" not in parsed["model"]
    assert "api_key" not in parsed["model"]
    assert "api_mode" not in parsed["model"]
    # agent section untouched when reasoning_effort == ""
    assert "# Agent comment must remain untouched when reasoning_effort is empty\nagent:\n  max_turns: 40\n" in patched
    # Secret never leaked into confirmation changes
    assert all("test-hermes-key-001" not in line for line in changes)


def test_hermes_empty_file_scalar_model_and_empty_providers_expansion(tmp_path: Path) -> None:
    # 1. Empty / missing file
    cfg = tmp_path / "hermes" / "config.yaml"
    res = apply_hermes_config(cfg, _req())
    assert res.created is True
    assert res.backup_path is None
    doc, text, _ = read_hermes_document(cfg)
    assert doc["model"]["provider"] == "tpm-volcengine"
    assert doc["model"]["default"] == "doubao-seed-2.0-code"
    assert doc["providers"]["tpm-volcengine"]["base_url"] == "https://ark.cn-beijing.volces.com/api/coding/v3"
    assert text.endswith("\n")

    # 2. Legacy scalar model + providers: {} expansion
    legacy = 'model: "gpt-4o"\nproviders: {}\n'
    patched, _ = plan_hermes_patch(legacy, _req(model="qwen3.8-max", slug="tpm-bailian", provider="bailian"))
    parsed = read_hermes_config(patched)
    assert parsed["model"]["provider"] == "tpm-bailian"
    assert parsed["model"]["default"] == "qwen3.8-max"
    assert parsed["providers"]["tpm-bailian"]["default_model"] == "qwen3.8-max"

    # 3. providers: null expansion
    patched_null, _ = plan_hermes_patch("providers: null\n", _req())
    parsed_null = read_hermes_config(patched_null)
    assert parsed_null["providers"]["tpm-volcengine"]["api_mode"] == "chat_completions"


def test_hermes_special_chars_and_control_char_injection_rejected() -> None:
    # Special YAML chars in provider_name/api_key are safely JSON-escaped
    req = _req(api_key='tk:special#"quote\\slash', model="org/model:v1.2+fast")
    patched, _ = plan_hermes_patch("", req)
    parsed = read_hermes_config(patched)
    assert parsed["providers"]["tpm-volcengine"]["api_key"] == 'tk:special#"quote\\slash'
    assert parsed["model"]["default"] == "org/model:v1.2+fast"

    # Bare "custom" slug rejected
    with pytest.raises(HermesConfigError):
        plan_hermes_patch("", _req(slug="custom"))

    # Newline / CR / NUL injection rejected
    for bad in ("key\nevil: true", "key\revil", "key\x00null"):
        with pytest.raises(HermesConfigError):
            plan_hermes_patch("", _req(api_key=bad))
        with pytest.raises(HermesConfigError):
            plan_hermes_patch("", _req(model=bad))


@pytest.mark.parametrize("api_mode", VALID_HERMES_API_MODES)
@pytest.mark.parametrize("auth_style", VALID_HERMES_AUTH_STYLES)
def test_hermes_all_api_modes_and_auth_styles_never_touch_dotenv(
    tmp_path: Path, api_mode: str, auth_style: str
) -> None:
    cfg = tmp_path / "config.yaml"
    dotenv = tmp_path / ".env"
    dotenv.write_text("USER_KEEP_KEY=keep-me\n", encoding="utf-8")
    before_env = dotenv.read_bytes()

    url = (
        "https://ark.cn-beijing.volces.com/api/coding"
        if api_mode == "anthropic_messages"
        else "https://ark.cn-beijing.volces.com/api/coding/v3"
    )
    req = _req(api_mode=api_mode, auth_style=auth_style, base_url=url, env_key="ARK_API_KEY")
    res = apply_hermes_config(cfg, req)
    assert res.api_mode == api_mode
    assert res.auth_style == auth_style

    doc, _, _ = read_hermes_document(cfg)
    entry = doc["providers"]["tpm-volcengine"]
    assert entry["api_mode"] == api_mode
    if auth_style == "api_key":
        assert entry["api_key"] == "test-hermes-key-001"
        assert "key_env" not in entry
    else:
        assert entry["key_env"] == "ARK_API_KEY"
        assert "api_key" not in entry

    # .env must remain byte-for-byte unchanged
    assert dotenv.read_bytes() == before_env


def test_hermes_reasoning_effort_backup_version_conflict_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "providers:\n"
        "  user-own:\n"
        "    name: \"User\"\n"
        "    base_url: \"https://user.example.com/v1\"\n"
        "    api_mode: \"chat_completions\"\n"
        "    api_key: \"user-dummy\"\n"
        "agent:\n"
        "  max_turns: 25\n",
        encoding="utf-8",
    )
    modes: list[int] = []
    real_write = hermes_cli.atomic_write_bytes

    def _spy_write(path: Path, data: bytes, *, mode: int = 0o600, fsync: bool = True) -> None:
        modes.append(mode)
        real_write(path, data, mode=mode, fsync=fsync)

    monkeypatch.setattr(hermes_cli, "atomic_write_bytes", _spy_write)

    _, _, digest = read_hermes_document(cfg)
    res1 = apply_hermes_config(cfg, _req(reasoning_effort="high"), expected_version=digest, now=1700000001.0)
    assert res1.backup_path is not None and res1.backup_path.exists()
    assert modes[-1] == 0o600
    doc1, _, digest1 = read_hermes_document(cfg)
    assert doc1["agent"]["reasoning_effort"] == "high"
    assert doc1["agent"]["max_turns"] == "25"
    assert "user-own" in doc1["providers"]

    # Optimistic lock rejects stale digest
    with pytest.raises(HermesConfigError):
        apply_hermes_config(cfg, _req(), expected_version=digest)

    # Restore removes tpm-* providers & managed model.provider, keeps user-own
    res_restore = restore_hermes_default(cfg, expected_version=digest1, now=1700000002.0)
    assert res_restore.restored_default is True
    assert res_restore.backup_path is not None and res_restore.backup_path.exists()
    doc2, _, _ = read_hermes_document(cfg)
    assert "tpm-volcengine" not in doc2["providers"]
    assert "user-own" in doc2["providers"]
    assert "provider" not in doc2["model"]

    # When only managed provider exists, restore collapses providers to {}
    cfg_only = tmp_path / "only.yaml"
    apply_hermes_config(cfg_only, _req())
    restore_hermes_default(cfg_only)
    assert "providers: {}" in cfg_only.read_text(encoding="utf-8")
    assert set(HERMES_MANAGED_PROVIDERS.values()) == {"tpm-volcengine", "tpm-bailian", "tpm-mimo"}


def test_hermes_nested_mapping_list_dict_indent_and_comments_preserved() -> None:
    original = (
        "model:\n"
        "  fallback_models:\n"
        "    - provider: \"keep-nested-provider\"\n"
        "      base_url: \"https://nested.example/v1\"\n"
        "      api_key: \"nested-secret\"\n"
        "      api_mode: \"chat_completions\"\n"
        "  nested_opts:\n"
        "    base_url: \"https://nested-map.example/v1\"\n"
        "    api_key: \"nested-map-secret\"\n"
        "  base_url: \"https://top-stale.example/v1\"\n"
        "  default: \"old-model\"\n"
        "agent:\n"
        "  tools:\n"
        "    - name: \"search\"\n"
        "      reasoning_effort: \"low\"\n"
        "  max_turns: 30\n"
    )
    patched, _ = plan_hermes_patch(original, _req(reasoning_effort="high"))
    # Nested keys in list-of-dicts and nested mappings are strictly preserved
    assert '    - provider: "keep-nested-provider"' in patched
    assert '      base_url: "https://nested.example/v1"' in patched
    assert '      api_key: "nested-secret"' in patched
    assert '      api_mode: "chat_completions"' in patched
    assert '    base_url: "https://nested-map.example/v1"' in patched
    assert '    api_key: "nested-map-secret"' in patched
    assert '      reasoning_effort: "low"' in patched
    # Top-level stale model.base_url stripped, new direct keys use 2-space child_indent
    assert '  base_url: "https://top-stale.example/v1"' not in patched
    assert '\n  provider: "tpm-volcengine"\n' in patched
    assert '\n  reasoning_effort: "high"\n' in patched
    parsed = read_hermes_config(patched)
    assert parsed["model"]["provider"] == "tpm-volcengine"
    assert parsed["model"]["default"] == "doubao-seed-2.0-code"
    assert "base_url" not in parsed["model"]
    assert parsed["agent"]["reasoning_effort"] == "high"
    assert parsed["agent"]["max_turns"] == "30"


def test_hermes_dedup_managed_blocks_and_keep_next_provider_comments(tmp_path: Path) -> None:
    original = (
        "providers:\n"
        "  tpm-volcengine:\n"
        "    name: \"Old 1\"\n"
        "    base_url: \"https://old1.example/v1\"\n"
        "  tpm-volcengine:\n"
        "    name: \"Old 2\"\n"
        "    base_url: \"https://old2.example/v1\"\n"
        "  # Comment belonging to next user provider\n"
        "  user-own:\n"
        "    name: \"User\"\n"
        "    base_url: \"https://user.example/v1\"\n"
    )
    patched, _ = plan_hermes_patch(original, _req())
    assert patched.count("  tpm-volcengine:") == 1
    assert "Old 1" not in patched and "Old 2" not in patched
    assert "  # Comment belonging to next user provider\n  user-own:" in patched

    cfg = tmp_path / "dedup.yaml"
    cfg.write_text(patched, encoding="utf-8")
    restore_hermes_default(cfg)
    restored = cfg.read_text(encoding="utf-8")
    assert "tpm-volcengine" not in restored
    assert "  # Comment belonging to next user provider\n  user-own:" in restored


def test_hermes_crlf_no_trailing_newline_unicode_sep_and_flow_providers(tmp_path: Path) -> None:
    # CRLF preserved & file without trailing newline handled cleanly
    crlf_no_nl = "terminal:\r\n  backend: local\r\nmodel:\r\n  default: \"old\""
    patched, _ = plan_hermes_patch(crlf_no_nl, _req())
    assert "\r\n" in patched
    assert "\n" not in patched.replace("\r\n", "")
    assert patched.endswith("\r\n")
    assert read_hermes_config(patched)["model"]["provider"] == "tpm-volcengine"

    # Unicode line separators rejected
    for sep in ("\u0085", "\u2028", "\u2029"):
        with pytest.raises(HermesConfigError):
            plan_hermes_patch("", _req(api_key=f"bad{sep}key"))
        with pytest.raises(HermesConfigError):
            plan_hermes_patch("", _req(model=f"bad{sep}model"))

    # Non-empty inline flow mapping providers rejected (never silently overwritten)
    flow_yaml = 'providers: {user-a: {base_url: "https://a.example/v1"}}\n'
    with pytest.raises(HermesConfigError):
        plan_hermes_patch(flow_yaml, _req())
    cfg = tmp_path / "flow.yaml"
    cfg.write_text(flow_yaml, encoding="utf-8")
    with pytest.raises(HermesConfigError):
        apply_hermes_config(cfg, _req())
    with pytest.raises(HermesConfigError):
        restore_hermes_default(cfg)
    assert cfg.read_text(encoding="utf-8") == flow_yaml


def test_hermes_volcengine_anthropic_rewrite_and_bailian_coding_plan_preset() -> None:
    from token_plan_monitor.core.hermes_cli import normalize_hermes_base_url
    from token_plan_monitor.core.settings_rules import validate_generic_hookup_form
    from token_plan_monitor.providers import get_provider

    u_coding, rw_coding = normalize_hermes_base_url(
        "https://ark.cn-beijing.volces.com/api/coding/v3", "volcengine", "anthropic_messages"
    )
    assert u_coding == "https://ark.cn-beijing.volces.com/api/coding"
    assert rw_coding == "https://ark.cn-beijing.volces.com/api/coding/v3"

    u_plan, rw_plan = normalize_hermes_base_url(
        "https://ark.cn-beijing.volces.com/api/plan/v3", "volcengine", "anthropic_messages"
    )
    assert u_plan == "https://ark.cn-beijing.volces.com/api/plan"
    assert rw_plan == "https://ark.cn-beijing.volces.com/api/plan/v3"

    bailian = get_provider("bailian")
    expected_bl = "https://coding.dashscope.aliyuncs.com/apps/anthropic"
    assert bailian.default_claude_base_url("cn-beijing", "coding_plan") == expected_bl
    assert bailian.default_hookup_base_url("cn-beijing", api_mode="anthropic_messages", plan_type="coding_plan") == expected_bl

    req = validate_generic_hookup_form(
        "hermes", "bailian", "cn-beijing", "qwen3.8-max", "", expected_bl,
        "anthropic_messages", "api_key", "dummy-key", None,
    )
    assert req.base_url == expected_bl
    assert req.base_url_verified is True
