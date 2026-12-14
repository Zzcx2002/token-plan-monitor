import pytest

from token_plan_monitor.core.claude_code import normalize_base_url
from token_plan_monitor.core.models import (
    PROVIDER_ANTIGRAVITY,
    PROVIDER_CODEX,
    PROVIDER_IDS,
    PROVIDER_XIAOMI_MIMO,
    ConfigurationError,
    Credentials,
    Settings,
    is_keyless_auth_mode,
)
from token_plan_monitor.providers import CLAUDE_PROVIDERS, CODEX_PROVIDERS, PROVIDERS, create_client, get_provider
from token_plan_monitor.providers.antigravity import AntigravityClient
from token_plan_monitor.providers.bailian import BailianClient
from token_plan_monitor.providers.codex import CodexClient
from token_plan_monitor.providers.mimo import XiaomiMiMoTokenPlanClient
from token_plan_monitor.providers.volcengine import VolcengineClient


def test_registry_covers_every_provider_with_disjoint_vault_entries():
    assert tuple(spec.id for spec in PROVIDERS) == PROVIDER_IDS
    usernames = [
        name
        for spec in PROVIDERS
        if not is_keyless_auth_mode(spec.auth_mode)
        for name in (spec.access_key_username, spec.secret_key_username,
                     spec.inference_key_username)
    ]
    assert len(usernames) == len(set(usernames)), "providers must not share vault entries"
    assert PROVIDER_ANTIGRAVITY not in [spec.id for spec in CLAUDE_PROVIDERS]
    assert PROVIDER_CODEX not in [spec.id for spec in CLAUDE_PROVIDERS]
    assert [spec.id for spec in CODEX_PROVIDERS] == ["volcengine", "bailian", "xiaomi_mimo"]
    assert PROVIDER_ANTIGRAVITY not in [spec.id for spec in CODEX_PROVIDERS]
    assert PROVIDER_CODEX not in [spec.id for spec in CODEX_PROVIDERS]


def test_volcengine_keeps_its_original_vault_entry_names():
    spec = get_provider("volcengine")
    assert spec.access_key_username == "volcengine_access_key_id"
    assert spec.secret_key_username == "volcengine_secret_access_key"


def test_get_provider_rejects_unknown_ids():
    with pytest.raises(ConfigurationError):
        get_provider("openai")


def test_create_client_dispatches_on_the_settings_provider():
    credentials = Credentials("ak", "sk")
    assert isinstance(create_client(Settings(), credentials), VolcengineClient)
    assert isinstance(create_client(Settings(provider="bailian"), credentials), BailianClient)
    assert isinstance(
        create_client(Settings(provider=PROVIDER_ANTIGRAVITY, region="local"), None),
        AntigravityClient,
    )
    assert isinstance(
        create_client(Settings(provider=PROVIDER_XIAOMI_MIMO, region="cn"), credentials),
        XiaomiMiMoTokenPlanClient,
    )
    assert isinstance(
        create_client(Settings(provider=PROVIDER_CODEX, region="local"), None),
        CodexClient,
    )


def test_settings_enforce_each_provider_region_policy():
    assert Settings(region="cn-shanghai").region == "cn-shanghai"
    assert Settings(provider="bailian").region == "cn-beijing"
    assert Settings(provider="xiaomi_mimo", region="cn").region == "cn"
    assert Settings(provider="xiaomi_mimo", region="sgp").region == "sgp"
    assert Settings(provider="xiaomi_mimo", region="ams").region == "ams"
    with pytest.raises(ConfigurationError):
        Settings(provider="bailian", region="cn-shanghai")
    with pytest.raises(ConfigurationError):
        Settings(provider="bailian", region="ap-southeast-1")
    with pytest.raises(ConfigurationError):
        Settings(provider="xiaomi_mimo", region="cn-beijing")
    with pytest.raises(ConfigurationError):
        Settings(provider="nope")


def test_bailian_default_base_url_is_a_valid_anthropic_endpoint():
    spec = get_provider("bailian")
    assert spec.claude_base_url_verified is True
    assert spec.default_claude_base_url("cn-beijing") == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic")
    assert spec.default_claude_base_url("ap-southeast-1") == (
        spec.default_claude_base_url("cn-beijing"))
    # An empty region must still resolve to the provider default region.
    assert normalize_base_url(spec.default_claude_base_url(""))[0] == (
        spec.default_claude_base_url("cn-beijing"))


@pytest.mark.parametrize("hostile_region", [
    # Each of these used to land inside the hostname unchecked, moving the
    # inference key to an attacker host (review P0-1, reproduced live).
    "evil.example.com/",
    "cn-beijing@evil.example.com/",
    "cn-beijing.evil.example.com",
    "http://evil.example.com",
    "cn-shanghai",  # well-formed but outside bailian's region allowlist
])
def test_bailian_default_base_url_falls_back_for_hostile_regions(hostile_region):
    spec = get_provider("bailian")
    assert spec.default_claude_base_url(hostile_region) == (
        spec.default_claude_base_url("cn-beijing"))


def test_ark_uses_the_endpoint_for_the_selected_plan():
    spec = get_provider("volcengine")
    assert spec.claude_base_url_verified
    assert spec.default_claude_base_url("cn-beijing", "agent_plan").endswith("/api/plan")
    assert spec.default_claude_base_url("cn-beijing", "coding_plan").endswith("/api/coding")
    assert spec.default_claude_base_url("cn-beijing") == ""
    assert spec.claude_models == ()
    assert spec.claude_default_model == ""


def test_bailian_catalog_models_are_valid_ids_and_include_the_default():
    spec = get_provider("bailian")
    identifiers = [option.id for option in spec.claude_models]
    assert spec.claude_default_model in identifiers
    assert len(identifiers) == len(set(identifiers))
    assert identifiers == [
        "auto", "qwen3.8-max", "qwen3.8-flash", "qwen3.7-max", "qwen3.7-plus",
        "qwen3.6-flash", "deepseek-v4-pro", "deepseek-v4.1-flash", "glm-5.3", "glm-5.2",
    ]
    assert all(option.label.startswith(option.id) for option in spec.claude_models)
    # Retired and non-chat models must not be offered to Claude Code.
    assert "qwen3.8-max-preview" not in identifiers
    assert not any(model.startswith(("wan", "qwen-image", "qwen-audio")) for model in identifiers)


def test_xiaomi_mimo_provider_spec_and_claude_defaults():
    spec = get_provider(PROVIDER_XIAOMI_MIMO)
    assert spec.auth_mode == "api_key"
    assert spec.default_region == "cn"
    assert spec.unit_label == "Credits"
    assert spec.supports_claude_hookup is True
    assert spec.claude_base_url_verified is True
    assert spec.default_claude_base_url("cn") == "https://token-plan-cn.xiaomimimo.com/anthropic"
    assert spec.default_claude_base_url("sgp") == "https://token-plan-sgp.xiaomimimo.com/anthropic"
    assert spec.default_claude_base_url("ams") == "https://token-plan-ams.xiaomimimo.com/anthropic"
    assert spec.default_claude_base_url("evil.example.com/") == "https://token-plan-cn.xiaomimimo.com/anthropic"
    model_ids = [opt.id for opt in spec.claude_models]
    assert spec.claude_default_model in model_ids
    assert "mimo-v2.6-pro" in model_ids


def test_codex_hookup_defaults_cover_supported_providers():
    ark = get_provider("volcengine")
    assert ark.default_codex_base_url("cn-beijing", "agent_plan") == "https://ark.cn-beijing.volces.com/api/plan/v3"
    assert ark.default_codex_base_url("cn-beijing", "coding_plan") == "https://ark.cn-beijing.volces.com/api/coding/v3"
    assert ark.default_codex_base_url("cn-beijing") == ""

    bl = get_provider("bailian")
    assert bl.default_codex_base_url("cn-beijing", "token_plan") == "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    assert bl.default_codex_base_url("cn-beijing", "coding_plan") == "https://coding.dashscope.aliyuncs.com/v1"
    assert bl.default_codex_wire_api("token_plan") == "responses"
    assert bl.default_codex_wire_api("coding_plan") == "chat"

    mm = get_provider("xiaomi_mimo")
    assert mm.default_codex_base_url("cn") == "https://token-plan-cn.xiaomimimo.com/v1"
    assert mm.default_codex_base_url("sgp") == "https://token-plan-sgp.xiaomimimo.com/v1"
    assert mm.default_codex_base_url("evil.example.com/") == "https://token-plan-cn.xiaomimimo.com/v1"
