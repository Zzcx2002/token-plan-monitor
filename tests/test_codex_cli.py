from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from token_plan_monitor.core import codex_cli
from token_plan_monitor.core.codex_cli import CodexApplyRequest, CodexConfigError
from token_plan_monitor.core.codex_controller import CodexProviderPrefs
from token_plan_monitor.core.model_catalog import (
    fetch_openai_model_ids,
    openai_catalog_origin,
    openai_models_url_for,
)
from token_plan_monitor.core.models import (
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
    ConfigurationError,
)
from token_plan_monitor.core.settings_rules import (
    FieldValidationError,
    resolve_codex_seed,
    validate_codex_configuration,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.providers import get_provider


def test_normalize_codex_base_url_and_provider_detection():
    assert codex_cli.codex_provider_for_base_url("https://ark.cn-beijing.volces.com/api/coding/v3") == PROVIDER_VOLCENGINE
    assert codex_cli.codex_provider_for_base_url("https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1") == PROVIDER_BAILIAN
    assert codex_cli.codex_provider_for_base_url("https://token-plan-cn.xiaomimimo.com/v1") == PROVIDER_XIAOMI_MIMO

    assert codex_cli.normalize_codex_base_url("https://token-plan-sgp.xiaomimimo.com", PROVIDER_XIAOMI_MIMO) == (
        "https://token-plan-sgp.xiaomimimo.com/v1",
        "https://token-plan-sgp.xiaomimimo.com",
    )
    assert codex_cli.normalize_codex_base_url("https://ark.cn-beijing.volces.com/api/plan/v3/responses", PROVIDER_VOLCENGINE) == (
        "https://ark.cn-beijing.volces.com/api/plan/v3",
        "https://ark.cn-beijing.volces.com/api/plan/v3/responses",
    )
    assert codex_cli.normalize_codex_base_url("http://127.0.0.1:8880/p/acct1/v1", PROVIDER_BAILIAN) == (
        "http://127.0.0.1:8880/p/acct1/v1",
        None,
    )

    with pytest.raises(ConfigurationError):
        codex_cli.normalize_codex_base_url("https://token-plan-cn.xiaomimimo.com/v1", PROVIDER_BAILIAN)
    with pytest.raises(ConfigurationError):
        codex_cli.normalize_codex_base_url("http://example.com/v1", PROVIDER_BAILIAN)
    with pytest.raises(ConfigurationError):
        codex_cli.normalize_codex_base_url("https://user:pass@token-plan-cn.xiaomimimo.com/v1", PROVIDER_XIAOMI_MIMO)


def test_patch_codex_toml_preserves_comments_notify_mcp_and_auth_json(tmp_path: Path):
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir()
    config_path = codex_dir / "config.toml"
    auth_path = codex_dir / "auth.json"
    auth_payload = '{"auth_mode": "chatgpt", "tokens": {"access_token": "oauth-untouched"}}\n'
    auth_path.write_text(auth_payload, encoding="utf-8")

    initial = (
        "# User top comment\n"
        'notify = ["token-plan-monitor", "hook", "codex"]\n'
        "\n"
        "[mcp_servers.demo]\n"
        'command = "npx"\n'
        "\n"
        "[model_providers.other]\n"
        'name = "Other"\n'
        'base_url = "https://other.example.com/v1"\n'
    )
    config_path.write_text(initial, encoding="utf-8")

    _doc, _raw, digest = codex_cli.read_codex_document_version(config_path)
    req = CodexApplyRequest(
        provider=PROVIDER_XIAOMI_MIMO,
        provider_id="mimo",
        provider_name="小米 MiMo",
        base_url="https://token-plan-cn.xiaomimimo.com/v1",
        model="mimo-v2.6-pro",
        wire_api="responses",
        auth_style="bearer",
        api_key='tp-secret-"quoted"',
        reasoning_effort="high",
    )
    result = codex_cli.apply_codex_request(config_path, req, expected_version=digest, now=1700000001.0)
    assert result.backup_path is not None and result.backup_path.exists()
    assert auth_path.read_text(encoding="utf-8") == auth_payload

    written = config_path.read_text(encoding="utf-8")
    assert "# User top comment" in written
    assert 'notify = ["token-plan-monitor", "hook", "codex"]' in written
    parsed = tomllib.loads(written)
    assert parsed["model_provider"] == "mimo"
    assert parsed["model"] == "mimo-v2.6-pro"
    assert parsed["model_reasoning_effort"] == "high"
    assert parsed["mcp_servers"]["demo"]["command"] == "npx"
    assert parsed["model_providers"]["other"]["base_url"] == "https://other.example.com/v1"
    mp = parsed["model_providers"]["mimo"]
    assert mp["requires_openai_auth"] is False
    assert mp["experimental_bearer_token"] == 'tp-secret-"quoted"'
    assert "env_key" not in mp

    # Switch to env_key cleans up experimental_bearer_token
    req_env = CodexApplyRequest(
        provider=PROVIDER_XIAOMI_MIMO,
        provider_id="mimo",
        provider_name="小米 MiMo",
        base_url="https://token-plan-cn.xiaomimimo.com/v1",
        model="mimo-v2-flash",
        wire_api="responses",
        auth_style="env_key",
        env_key="MIMO_API_KEY",
    )
    res2 = codex_cli.apply_codex_request(config_path, req_env, expected_version=result.written_digest, now=1700000002.0)
    parsed2 = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert "experimental_bearer_token" not in parsed2["model_providers"]["mimo"]
    assert parsed2["model_providers"]["mimo"]["env_key"] == "MIMO_API_KEY"

    # TOCTOU guard rejects stale digest
    with pytest.raises(CodexConfigError):
        codex_cli.apply_codex_request(config_path, req, expected_version="stale-digest")

    # Restore OpenAI default preserves sections and removes model_provider
    res_restore = codex_cli.restore_codex_openai_default(config_path, expected_version=res2.written_digest, now=1700000003.0)
    assert res_restore.restored_default is True
    parsed3 = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert "model_provider" not in parsed3
    assert parsed3["mcp_servers"]["demo"]["command"] == "npx"
    assert parsed3["model_providers"]["mimo"]["env_key"] == "MIMO_API_KEY"
    assert auth_path.read_text(encoding="utf-8") == auth_payload


def test_malformed_toml_fails_closed(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("model_provider = [unclosed", encoding="utf-8")
    with pytest.raises(CodexConfigError):
        codex_cli.read_codex_document_version(cfg)


def test_validate_codex_configuration_seed_prefs_and_openai_catalog(tmp_path: Path):
    with pytest.raises(FieldValidationError) as exc_bearer:
        validate_codex_configuration(PROVIDER_XIAOMI_MIMO, "cn", "mimo-v2.6-pro", "", "", "responses", "bearer", "", None)
    assert exc_bearer.value.field == "api_key"

    req_env = validate_codex_configuration(
        PROVIDER_BAILIAN, "cn-beijing", "qwen3.8-max", "", "https://coding.dashscope.aliyuncs.com/v1", "chat", "env_key", "", None, "",
    )
    assert req_env.env_key == "DASHSCOPE_API_KEY"
    assert req_env.wire_api == "chat"

    seed = resolve_codex_seed(
        get_provider(PROVIDER_XIAOMI_MIMO),
        None,
        CodexProviderPrefs(model="mimo-v2-pro", base_url="https://token-plan-sgp.xiaomimimo.com/v1", auth_style="env_key"),
    )
    assert seed["codex_model"] == "mimo-v2-pro"
    assert seed["codex_auth_style"] == "env_key"

    # Retired popup model never overwrites an existing custom model ID
    seed_custom = resolve_codex_seed(
        get_provider(PROVIDER_XIAOMI_MIMO),
        None,
        CodexProviderPrefs(model="retired-model-id", custom_model="my-custom-model"),
        model_options=(),
    )
    assert seed_custom["codex_model"] == ""
    assert seed_custom["codex_custom"] == "my-custom-model"

    storage = Storage(data_dir=tmp_path)
    prefs = CodexProviderPrefs(model="auto", base_url="https://coding.dashscope.aliyuncs.com/v1", wire_api="chat", auth_style="env_key", env_key="DASHSCOPE_API_KEY", reasoning_effort="medium")
    storage.save_codex_prefs(prefs, PROVIDER_BAILIAN)
    assert storage.load_codex_prefs(PROVIDER_BAILIAN) == prefs

    assert openai_models_url_for("https://token-plan-cn.xiaomimimo.com/v1") == "https://token-plan-cn.xiaomimimo.com/v1/models"
    assert openai_catalog_origin("https://token-plan-cn.xiaomimimo.com/v1") == "https://token-plan-cn.xiaomimimo.com"

    class _Resp:
        status_code = 200
        def json(self):
            return {"data": [{"id": "mimo-v2.6-pro"}, {"id": "mimo-v2-flash"}]}
        def close(self):
            pass

    class _Sess:
        def get(self, url, **kw):
            return _Resp()
        def close(self):
            pass

    assert fetch_openai_model_ids("https://token-plan-cn.xiaomimimo.com/v1", "tp-k", session=_Sess()) == (
        "mimo-v2.6-pro",
        "mimo-v2-flash",
    )


def test_codex_toml_bom_array_of_tables_quoted_headers_and_effort_clear(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    bom_content = (
        "\ufeff"
        'model_reasoning_effort = "high"\n'
        "\n"
        '[projects."C:\\\\work\\\\[v2]\\\\app"]\n'
        'trust_level = "trusted"\n'
        "\n"
        "[[mcp_servers]]\n"
        'name = "demo"\n'
        "\n"
        '[model_providers."mimo"]\n'
        'name = "Old"\n'
        'base_url = "https://old.example/v1"\n'
    )
    cfg.write_bytes(bom_content.encode("utf-8"))
    doc, _raw, digest = codex_cli.read_codex_document_version(cfg)
    assert digest != ""
    assert doc["model_reasoning_effort"] == "high"

    req = CodexApplyRequest(
        provider=PROVIDER_XIAOMI_MIMO,
        provider_id="mimo",
        provider_name="小米 MiMo",
        base_url="https://token-plan-cn.xiaomimimo.com/v1",
        model="mimo-v2.6-pro",
        wire_api="responses",
        auth_style="bearer",
        api_key="tp-123",
        reasoning_effort="",
    )
    # Also verify expected_version=None direct call works cleanly
    res = codex_cli.apply_codex_request(cfg, req, now=1700000010.0)
    parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert "model_reasoning_effort" not in parsed
    assert parsed["projects"]["C:\\work\\[v2]\\app"]["trust_level"] == "trusted"
    assert parsed["mcp_servers"][0]["name"] == "demo"
    assert parsed["model_providers"]["mimo"]["base_url"] == "https://token-plan-cn.xiaomimimo.com/v1"

    # Restore clears custom model too
    codex_cli.restore_codex_openai_default(cfg, expected_version=res.written_digest, now=1700000011.0)
    restored = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert "model_provider" not in restored
    assert "model" not in restored
    assert restored["projects"]["C:\\work\\[v2]\\app"]["trust_level"] == "trusted"
