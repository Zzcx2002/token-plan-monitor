"""Provider registry: the single source of truth for supported quota sources.

Everything provider-specific that is not protocol details lives here — display
labels, credential vault entry names, region defaults and the settings-dialog
copy — so the UI and storage layers never hardcode a provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.agent_log_common import MtimeDirCache
from ..core.claude_code import ARK_PLAN_URLS
from ..core.codex_cli import ARK_CODEX_PLAN_URLS, BAILIAN_CODEX_PLAN_URLS, BAILIAN_CODEX_WIRE_APIS
from ..core.models import (
    PROVIDER_ANTIGRAVITY,
    PROVIDER_BAILIAN,
    PROVIDER_CODEX,
    PROVIDER_LABELS,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
    ConfigurationError,
    Credentials,
    Settings,
    UsageSnapshot,
    validate_region,
)
from ..core.orca_discovery import OrcaDiscoveryCache
from .antigravity import AntigravityClient
from .bailian import BailianClient
from .codex import CodexClient
from .mimo import XiaomiMiMoTokenPlanClient
from .volcengine import VolcengineClient


@dataclass(frozen=True)
class ClaudeModelOption:
    #: Exact model id written into ANTHROPIC_MODEL. Never invented — see catalogs.
    id: str
    label: str
    #: True for the light/fast members of the catalog. Only the auto mode
    #: classifier consumes this today: a heavy classifier can time out its
    #: safety judgement and block tool calls, so the UI recommends these first.
    lightweight: bool = False


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    client: Any
    access_key_username: str
    secret_key_username: str
    default_region: str
    access_key_label: str
    secret_key_label: str
    #: Prefix for the "used / total" absolute-quota line, e.g. "AFP".
    unit_label: str
    #: Settings-dialog copy; `{store}` is replaced with the OS credential store.
    credential_note: str
    help_text: str
    # --- Claude Code hookup -------------------------------------------------
    #: Inference key lives beside, but never mixed with, the control-plane AK/SK.
    inference_key_username: str
    #: Anthropic-compatible endpoint template with `{region}`; "" = user must supply.
    claude_base_url_template: str
    #: False when the endpoint could not be verified from an authoritative source.
    claude_base_url_verified: bool
    claude_models: tuple[ClaudeModelOption, ...]
    claude_default_model: str
    #: Shape hint shown next to the inference key field; "" when unverified.
    inference_key_hint: str
    #: "ak_sk" (cloud control-plane keys) or "local_ls" (keyless loopback RPC).
    auth_mode: str = "ak_sk"
    #: True when this provider can be written into Claude Code settings.
    supports_claude_hookup: bool = True
    # --- Codex CLI hookup ---------------------------------------------------
    supports_codex_hookup: bool = False
    codex_provider_id: str = ""
    codex_base_url_template: str = ""
    codex_base_url_verified: bool = False
    codex_wire_api: str = "responses"
    codex_env_key: str = ""
    codex_models: tuple[ClaudeModelOption, ...] = ()
    codex_default_model: str = ""
    brand_icon: str = ""

    def default_claude_base_url(self, region: str, plan_type: str = "") -> str:
        if self.id == PROVIDER_VOLCENGINE:
            return ARK_PLAN_URLS.get(plan_type, "")
        if self.id == PROVIDER_BAILIAN and plan_type == "coding_plan":
            return "https://coding.dashscope.aliyuncs.com/apps/anthropic"
        if not self.claude_base_url_template:
            return ""
        # The region lands inside the URL's hostname, so it must pass the same
        # validation as the apply path. This is a default-URL generator, not an
        # input validator: an invalid region falls back to the provider default
        # instead of raising, so a hostile form value can never move the host.
        candidate = (region or "").strip() or self.default_region
        try:
            candidate = validate_region(self.id, candidate)
        except ConfigurationError:
            candidate = self.default_region
        return self.claude_base_url_template.format(region=candidate)

    def default_codex_base_url(self, region: str, plan_type: str = "") -> str:
        if self.id == PROVIDER_VOLCENGINE:
            return ARK_CODEX_PLAN_URLS.get(plan_type, "")
        if self.id == PROVIDER_BAILIAN and plan_type in BAILIAN_CODEX_PLAN_URLS:
            if plan_type == "coding_plan":
                return BAILIAN_CODEX_PLAN_URLS["coding_plan"]
            candidate = (region or "").strip() or self.default_region
            try:
                candidate = validate_region(self.id, candidate)
            except ConfigurationError:
                candidate = self.default_region
            return f"https://token-plan.{candidate}.maas.aliyuncs.com/compatible-mode/v1"
        if not self.codex_base_url_template:
            return ""
        candidate = (region or "").strip() or self.default_region
        try:
            candidate = validate_region(self.id, candidate)
        except ConfigurationError:
            candidate = self.default_region
        return self.codex_base_url_template.format(region=candidate)

    def default_codex_wire_api(self, plan_type: str = "") -> str:
        if self.id == PROVIDER_BAILIAN and plan_type in BAILIAN_CODEX_WIRE_APIS:
            return BAILIAN_CODEX_WIRE_APIS[plan_type]
        return self.codex_wire_api or "responses"

    def default_openai_base_url(self, region: str, plan_type: str = "") -> str:
        """Return the official OpenAI-compatible base URL for generic CLI hookups."""
        return self.default_codex_base_url(region, plan_type)

    def default_hookup_base_url(
        self, region: str, *, api_mode: str = "chat_completions", plan_type: str = ""
    ) -> str:
        """Return protocol-matched base URL for Anthropic vs OpenAI-compatible modes."""
        if api_mode in ("anthropic_messages", "anthropic-messages"):
            return self.default_claude_base_url(region, plan_type)
        return self.default_openai_base_url(region, plan_type)


#: Token Plan supported text/multimodal chat models, transcribed from the
#: official 百炼 Token Plan 个人版 overview table. Image, video, speech and
#: decision-only models are excluded because Claude Code cannot route to them,
#: and the retired `qwen3.8-max-preview` is left out deliberately.
BAILIAN_CLAUDE_MODELS = (
    ClaudeModelOption("auto", "auto · 按请求自动匹配"),
    ClaudeModelOption("qwen3.8-max", "qwen3.8-max · 推理/视觉理解"),
    ClaudeModelOption("qwen3.8-flash", "qwen3.8-flash · 推理/视觉理解", lightweight=True),
    ClaudeModelOption("qwen3.7-max", "qwen3.7-max · 推理/文本"),
    ClaudeModelOption("qwen3.7-plus", "qwen3.7-plus · 推理/视觉理解"),
    ClaudeModelOption("qwen3.6-flash", "qwen3.6-flash · 推理/视觉理解", lightweight=True),
    ClaudeModelOption("deepseek-v4-pro", "deepseek-v4-pro · 推理/文本"),
    ClaudeModelOption("deepseek-v4.1-flash", "deepseek-v4.1-flash · 推理/视觉理解", lightweight=True),
    ClaudeModelOption("glm-5.3", "glm-5.3 · 推理/文本"),
    ClaudeModelOption("glm-5.2", "glm-5.2 · 推理/文本"),
)

MIMO_CLAUDE_MODELS = (
    ClaudeModelOption("mimo-v2.6-pro", "mimo-v2.6-pro · 旗舰推理/代码"),
    ClaudeModelOption("mimo-v2-pro", "mimo-v2-pro · 推理/代码"),
    ClaudeModelOption("mimo-v2-flash", "mimo-v2-flash · 轻量高速", lightweight=True),
)

PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id=PROVIDER_VOLCENGINE,
        label=PROVIDER_LABELS[PROVIDER_VOLCENGINE],
        client=VolcengineClient,
        access_key_username="volcengine_access_key_id",
        secret_key_username="volcengine_secret_access_key",
        default_region="cn-beijing",
        access_key_label="AccessKey ID",
        secret_key_label="Secret AccessKey",
        unit_label="AFP",
        credential_note="使用控制面账号 AK/SK，不是 sk-… 推理 Key。凭据仅存储在{store}。",
        help_text=(
            "在火山引擎账号的访问密钥管理中获取 AK/SK，并确保有套餐用量查询权限。"
            "它们不是 sk-… 推理 Key。\n"
            "Region 默认 cn-beijing，请按使用区域填写。刷新间隔支持 5–1440 分钟。"
        ),
        inference_key_username="volcengine_inference_api_key",
        # Ark uses different verified endpoints for Agent Plan and Coding Plan.
        claude_base_url_template="",
        claude_base_url_verified=True,
        claude_models=(),
        claude_default_model="",
        # No authoritative description of an Ark inference key's shape, so the
        # field is shown without a format hint rather than with a guessed one.
        inference_key_hint="",
        supports_codex_hookup=True,
        codex_provider_id="volcengine",
        codex_base_url_verified=True,
        codex_wire_api="responses",
        codex_env_key="ARK_API_KEY",
        brand_icon="volcengine",
    ),
    ProviderSpec(
        id=PROVIDER_BAILIAN,
        label=PROVIDER_LABELS[PROVIDER_BAILIAN],
        client=BailianClient,
        access_key_username="bailian_access_key_id",
        secret_key_username="bailian_secret_access_key",
        default_region="cn-beijing",
        access_key_label="阿里云 AccessKey ID",
        secret_key_label="阿里云 Secret AccessKey",
        unit_label="额度",
        credential_note=(
            "使用阿里云账号 AK/SK，不是 sk-… 或 sk-sp-… 推理 Key。凭据仅存储在{store}。"
        ),
        help_text=(
            "在阿里云账号的 AccessKey 管理中获取 AK/SK。RAM 子账号还需授予 "
            "AliyunTokenPlanReadOnlyAccess 与 AliyunBSSReadOnlyAccess 只读策略。\n"
            "Token Plan 目前仅支持华北2（北京），Region 请填 cn-beijing。"
            "刷新间隔支持 5–1440 分钟。"
        ),
        inference_key_username="bailian_inference_api_key",
        # Verified from the Token Plan quickstart: the Anthropic-compatible
        # base URL is https://token-plan.<region>.maas.aliyuncs.com/apps/anthropic
        claude_base_url_template=(
            "https://token-plan.{region}.maas.aliyuncs.com/apps/anthropic"
        ),
        claude_base_url_verified=True,
        claude_models=BAILIAN_CLAUDE_MODELS,
        claude_default_model="auto",
        inference_key_hint="，百炼形如 sk-sp-…",
        supports_codex_hookup=True,
        codex_provider_id="bailian",
        codex_base_url_template="https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        codex_base_url_verified=True,
        codex_wire_api="responses",
        codex_env_key="DASHSCOPE_API_KEY",
        codex_models=BAILIAN_CLAUDE_MODELS,
        codex_default_model="auto",
        brand_icon="bailian",
    ),
    ProviderSpec(
        id=PROVIDER_ANTIGRAVITY,
        label=PROVIDER_LABELS[PROVIDER_ANTIGRAVITY],
        client=AntigravityClient,
        access_key_username="",
        secret_key_username="",
        default_region="local",
        access_key_label="",
        secret_key_label="",
        unit_label="Credits",
        credential_note=(
            "实验性本机探测：无需填写任何密钥，仅通过 127.0.0.1 回环端口向运行中的 "
            "Antigravity 本地服务查询配额。绝不读取 OAuth 凭据，也不访问云端私有接口。"
        ),
        help_text=(
            "工作原理：自动发现本机运行中的 Antigravity / agy 进程及其回环端口，"
            "按 RetrieveUserQuotaSummary → GetUserStatus → GetCommandModelConfigs 顺序查询。\n"
            "注意：Antigravity 未运行时无法刷新，界面将保留上次成功快照并标为过期。"
        ),
        inference_key_username="",
        claude_base_url_template="",
        claude_base_url_verified=False,
        claude_models=(),
        claude_default_model="",
        inference_key_hint="",
        auth_mode="local_ls",
        supports_claude_hookup=False,
        brand_icon="antigravity",
    ),
    ProviderSpec(
        id=PROVIDER_XIAOMI_MIMO,
        label=PROVIDER_LABELS[PROVIDER_XIAOMI_MIMO],
        client=XiaomiMiMoTokenPlanClient,
        access_key_username="xiaomi_mimo_access_key_id",
        secret_key_username="xiaomi_mimo_token_plan_api_key",
        default_region="cn",
        access_key_label="",
        secret_key_label="Token Plan API Key",
        unit_label="Credits",
        credential_note=(
            "使用小米 MiMo Token Plan 专属 Key（tp-… / ttp-…），不是 sk-… 按量 Key。凭据仅存储在{store}。"
        ),
        help_text=(
            "在小米 MiMo 开放平台 Token Plan 控制台获取专属 Key（个人版 tp-… / 团队版 ttp-…），"
            "它与按量 sk-… Key 不可混用。\n"
            "地域请与套餐购买集群一致：cn（中国）、sgp（新加坡）或 ams（欧洲）。"
            "刷新间隔支持 5–1440 分钟。"
        ),
        inference_key_username="xiaomi_mimo_inference_api_key",
        claude_base_url_template="https://token-plan-{region}.xiaomimimo.com/anthropic",
        claude_base_url_verified=True,
        claude_models=MIMO_CLAUDE_MODELS,
        claude_default_model="mimo-v2.6-pro",
        inference_key_hint="，小米 MiMo 形如 tp-…",
        auth_mode="api_key",
        supports_claude_hookup=True,
        supports_codex_hookup=True,
        codex_provider_id="mimo",
        codex_base_url_template="https://token-plan-{region}.xiaomimimo.com/v1",
        codex_base_url_verified=True,
        codex_wire_api="responses",
        codex_env_key="MIMO_API_KEY",
        codex_models=MIMO_CLAUDE_MODELS,
        codex_default_model="mimo-v2.6-pro",
        brand_icon="xiaomi_mimo",
    ),
    ProviderSpec(
        id=PROVIDER_CODEX,
        label=PROVIDER_LABELS[PROVIDER_CODEX],
        client=CodexClient,
        access_key_username="",
        secret_key_username="",
        default_region="local",
        access_key_label="",
        secret_key_label="",
        unit_label="",
        credential_note=(
            "本机探测：无需填写任何密钥，优先通过 codex app-server 实时查询，"
            "离线时自动回退只读解析 ~/.codex/sessions/ 中的限流记录。绝不读取 auth.json OAuth 凭据。"
        ),
        help_text=(
            "工作原理：优先调用本机 `codex app-server`（JSON-RPC account/rateLimits/read）"
            "获取 5 小时与每周订阅剩余百分比；若未安装或超时，则只读扫描 ~/.codex/sessions/ 最新日志。\n"
            "隐私边界：仅展示官方上报的百分比与重置时间，不伪造绝对额度，也不访问非公开云端接口。"
        ),
        inference_key_username="",
        claude_base_url_template="",
        claude_base_url_verified=False,
        claude_models=(),
        claude_default_model="",
        inference_key_hint="",
        auth_mode="local_cli",
        supports_claude_hookup=False,
        supports_codex_hookup=False,
        brand_icon="codex",
    ),
)

CLAUDE_PROVIDERS: tuple[ProviderSpec, ...] = tuple(
    spec for spec in PROVIDERS if spec.supports_claude_hookup
)
CODEX_PROVIDERS: tuple[ProviderSpec, ...] = tuple(
    spec for spec in PROVIDERS if spec.supports_codex_hookup
)
HOOKUP_PROVIDERS: tuple[ProviderSpec, ...] = CODEX_PROVIDERS

_BY_ID = {spec.id: spec for spec in PROVIDERS}


def get_provider(provider: str) -> ProviderSpec:
    spec = _BY_ID.get(provider)
    if spec is None:
        raise ConfigurationError(f"未知的服务商：{provider}")
    return spec


def create_client(
    settings: Settings,
    credentials: Credentials | None,
    *,
    orca_discovery: OrcaDiscoveryCache | None = None,
    dir_cache: MtimeDirCache | None = None,
) -> Any:
    """Build the quota client for `settings.provider`.

    Keeps the historical `(settings, credentials)` call signature so the monitor
    and its tests can inject a stub without knowing about providers.
    """
    client_cls = get_provider(settings.provider).client
    if client_cls is CodexClient:
        return client_cls(
            settings,
            credentials,
            orca_discovery=orca_discovery,
            dir_cache=dir_cache,
        )
    return client_cls(settings, credentials)


def query_client_plans(
    client: Any, *, plan_scope: str = "all", force_refresh: bool = False
) -> list[UsageSnapshot]:
    """Query all active plans supported by ``client`` within ``plan_scope``.

    Falls back to legacy single-plan ``client.query()`` when the client (or test
    stub) does not define ``query_all()``.
    """
    if force_refresh:
        clear_cache = getattr(client, "clear_absent_plan_cache", None)
        if callable(clear_cache):
            clear_cache()
    query_all = getattr(client, "query_all", None)
    if callable(query_all):
        result = query_all(plan_scope=plan_scope)
        return result if isinstance(result, list) else list(result)
    snapshot = client.query()
    return [snapshot] if snapshot is not None else []
