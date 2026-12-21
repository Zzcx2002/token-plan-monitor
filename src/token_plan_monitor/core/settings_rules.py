"""Provider-agnostic settings validation shared by both platform shells.

Everything here is pure: no AppKit, no Tk, no disk or network access, so the
same rules run inside the macOS native shell, the Windows Tk shell and the
offline test suite. The macOS package re-exports these names from
``macos.layout`` to keep its historical import paths working.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Any, Protocol

from ..providers import get_provider
from .claude_code import (
    ARK_PLAN_URLS,
    ClaudeApplyRequest,
    normalize_base_url,
    provider_for_base_url,
)
from .codex_cli import (
    ARK_CODEX_PLAN_URLS,
    BAILIAN_CODEX_PLAN_URLS,
    ENV_KEY_PATTERN,
    VALID_AUTH_STYLES,
    VALID_REASONING_EFFORTS,
    VALID_WIRE_APIS,
    CodexApplyRequest,
    codex_provider_for_base_url,
    normalize_codex_base_url,
)
from .hermes_cli import (
    VALID_HERMES_API_MODES,
    VALID_HERMES_AUTH_STYLES,
    VALID_HERMES_REASONING_EFFORTS,
    HermesApplyRequest,
    normalize_hermes_base_url,
)
from .hookup_targets import GENERIC_HOOKUP_TARGET_IDS, get_hookup_target
from .models import (
    HEAVY_ID_MARKS,
    MODEL_ID_PATTERN,
    PROVIDER_XIAOMI_MIMO,
    AlertSettings,
    ConfigurationError,
    Credentials,
    MonitorViewState,
    Settings,
    api_key_credentials,
    is_keyless_auth_mode,
    validate_region,
)
from .openclaw_cli import (
    VALID_OPENCLAW_APIS,
    VALID_OPENCLAW_AUTH_STYLES,
    OpenClawApplyRequest,
    normalize_openclaw_base_url,
)
from .plan_profiles import (
    PlanAccountConfig,
    make_unique_account_id,
    validate_plan_scope,
)


class FieldValidationError(ConfigurationError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


class SettingsDialogHost(Protocol):
    app: Any
    window: Any
    entries: dict[str, Any]
    errors: dict[str, Any]
    claude_provider: str

    def show_form_message(self, message: str, tone: str = "error") -> None: ...

    def _clear_errors(self, keys: tuple[str, ...] = ...) -> None: ...

    def _show_validation_error(self, message: str, field: str | None = None) -> None: ...


def _field_prompt(verb: str, field_label: str) -> str:
    """Join a Chinese verb and a field label with typographically correct spacing.

    Latin labels ("AccessKey ID") need a separating space; labels that already
    start with Chinese ("阿里云 AccessKey ID") read better without one.
    """
    return f"{verb}{' ' if field_label[:1].isascii() else ''}{field_label}"


def _is_visible_ascii_token(value: str) -> bool:
    return (
        bool(value)
        and value.isascii()
        and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
    )


def _validate_api_key_credentials(
    provider: str, spec: Any, sk: str, existing: Credentials | None
) -> Credentials:
    clean = sk.strip()
    if not clean and existing is None:
        raise FieldValidationError("sk", _field_prompt("首次连接请填写", spec.secret_key_label))
    if clean:
        if not _is_visible_ascii_token(clean):
            raise FieldValidationError("sk", f"{spec.secret_key_label}只能包含可见 ASCII 字符且不能有空格")
        if provider == PROVIDER_XIAOMI_MIMO and clean.lower().startswith("sk-"):
            raise FieldValidationError(
                "sk",
                "请填写小米 MiMo Token Plan 专属 Key（tp-… / ttp-…），而非 sk-… 按量 Key",
            )
        return api_key_credentials(clean)
    assert existing is not None
    return existing


def _validate_ak_sk_credentials(
    spec: Any, ak: str, sk: str, existing: Credentials | None
) -> Credentials:
    ak_clean = ak.strip()
    if not ak_clean:
        raise FieldValidationError("ak", _field_prompt("请填写", spec.access_key_label))
    if not _is_visible_ascii_token(ak_clean):
        raise FieldValidationError("ak", f"{spec.access_key_label}只能包含可见 ASCII 字符且不能有空格")
    sk_clean = sk.strip()
    if not sk_clean and existing is None:
        raise FieldValidationError(
            "sk", _field_prompt("首次连接请填写", spec.secret_key_label)
        )
    if (
        not sk_clean
        and existing is not None
        and ak_clean != existing.access_key_id
    ):
        raise FieldValidationError(
            "sk", _field_prompt("更换 AccessKey ID 后请填写", spec.secret_key_label)
        )
    if sk_clean and not _is_visible_ascii_token(sk_clean):
        raise FieldValidationError("sk", f"{spec.secret_key_label}只能包含可见 ASCII 字符且不能有空格")
    return Credentials(ak_clean, sk_clean or (existing.secret_access_key if existing else ""))


def validate_configuration(provider: str, ak: str, sk: str, region: str, interval: str,
                           existing: Credentials | None,
                           alert_enabled: bool = True, alert_threshold: str = "10",
                           alert_reset: bool = False) -> tuple[Settings, Credentials | None]:
    spec = get_provider(provider)
    minutes, alerts = validate_preferences(interval, alert_enabled, alert_threshold, alert_reset)
    if is_keyless_auth_mode(spec.auth_mode):
        settings = Settings(
            provider=provider,
            region=spec.default_region,
            refresh_minutes=minutes,
            alert=alerts,
        )
        return settings, None
    if spec.auth_mode == "api_key":
        try:
            settings = Settings(
                provider=provider,
                region=region.strip() or spec.default_region,
                refresh_minutes=minutes,
                alert=alerts,
            )
        except ConfigurationError as exc:
            raise FieldValidationError("region", exc.message) from exc
        credentials = _validate_api_key_credentials(provider, spec, sk, existing)
        return settings, credentials
    try:
        # An empty region falls back to the provider default rather than failing.
        settings = Settings(provider=provider, region=region.strip() or spec.default_region,
                            refresh_minutes=minutes, alert=alerts)
    except ConfigurationError as exc:
        raise FieldValidationError("region", exc.message) from exc
    credentials = _validate_ak_sk_credentials(spec, ak, sk, existing)
    return settings, credentials


def validate_plan_account_form(
    provider: str,
    ak: str,
    sk: str,
    region: str,
    label: str = "",
    plan_scope: str = "all",
    enabled: bool = True,
    *,
    account_id: str | None = None,
    existing_credentials: Credentials | None = None,
    existing_account_ids: Collection[str] = (),
) -> tuple[PlanAccountConfig, Credentials | None]:
    """Validate one plan-account form entry and return ``(PlanAccountConfig, Credentials | None)``."""
    spec = get_provider(provider)
    try:
        resolved_region = validate_region(provider, region.strip() or spec.default_region)
    except ConfigurationError as exc:
        raise FieldValidationError("region", exc.message) from exc
    try:
        resolved_scope = validate_plan_scope(provider, plan_scope)
    except ValueError as exc:
        raise FieldValidationError("plan_scope", str(exc)) from exc

    cleaned_label = (label or "").strip()
    if len(cleaned_label) > 32:
        raise FieldValidationError("label", "账号备注不能超过 32 个字符")

    credentials: Credentials | None = None
    if spec.auth_mode == "api_key":
        credentials = _validate_api_key_credentials(provider, spec, sk, existing_credentials)
    elif not is_keyless_auth_mode(spec.auth_mode):
        credentials = _validate_ak_sk_credentials(spec, ak, sk, existing_credentials)

    resolved_id = (
        account_id.strip()
        if isinstance(account_id, str) and account_id.strip()
        else make_unique_account_id(provider, cleaned_label, existing_account_ids)
    )
    try:
        config = PlanAccountConfig(
            account_id=resolved_id,
            provider=provider,
            region=resolved_region,
            label=cleaned_label,
            enabled=bool(enabled),
            plan_scope=resolved_scope,
        )
    except ValueError as exc:
        raise FieldValidationError("label", str(exc)) from exc
    return config, credentials


def validate_preferences(interval: str, alert_enabled: bool, alert_threshold: str,
                         alert_reset: bool) -> tuple[int, AlertSettings]:
    try:
        minutes = int(interval.strip())
    except ValueError as exc:
        raise FieldValidationError("interval", "刷新间隔必须是整数分钟") from exc
    if not 5 <= minutes <= 1440:
        raise FieldValidationError("interval", "刷新间隔必须在 5–1440 分钟之间")
    try:
        threshold = int(alert_threshold.strip())
    except ValueError as exc:
        raise FieldValidationError("alert_threshold", "阈值必须是 1–99 的整数") from exc
    if not 1 <= threshold <= 99:
        raise FieldValidationError("alert_threshold", "阈值必须在 1–99 之间")
    return minutes, AlertSettings(enabled=alert_enabled, threshold_percent=threshold,
                                  notify_on_reset=alert_reset)


def account_query_result(state: MonitorViewState, receipt: tuple[int, int]) -> str | None:
    revision, attempt = receipt
    if state.revision > revision:
        return "superseded"
    if state.revision < revision or state.attempt_id <= attempt:
        return None
    live = state.status == "ok" and state.snapshot is not None and not state.snapshot_from_cache
    return "success" if live else "failure"


def _looks_lightweight(model: str, spec) -> bool:
    options = {option.id: option for option in spec.claude_models}
    option = options.get(model)
    if option is not None:
        return option.lightweight
    return not any(mark in model.lower() for mark in HEAVY_ID_MARKS)


def validate_claude_configuration(provider: str, region: str, popup_model: str,
                                  custom_model: str, base_url_text: str,
                                  api_key_text: str,
                                  existing_key: str | None,
                                  popup_auto: str = "", custom_auto: str = "",
                                  popup_subagent: str = "",
                                  custom_subagent: str = "") -> ClaudeApplyRequest:
    """Turn the Claude section's raw text into an apply request, field-tagged.

    Mirrors `validate_configuration`: an empty key reuses what is already in the
    vault, and an empty base URL falls back to the provider default.
    """
    spec = get_provider(provider)
    if not spec.supports_claude_hookup:
        raise FieldValidationError("provider", f"{spec.label} 不支持接入 Claude Code")
    model = (custom_model.strip() or popup_model.strip())
    if not model:
        raise FieldValidationError("model", "请选择模型，或直接填写模型 ID")
    if MODEL_ID_PATTERN.fullmatch(model) is None:
        raise FieldValidationError("model", "模型 ID 只能包含字母、数字和 . _ : / + -")

    try:
        # The region lands inside the provider's URL template just below, so it
        # must pass the same rule the save path enforces. Empty falls back to the
        # provider default, exactly as validate_configuration does above, so a
        # blank field still yields the official address.
        region_value = validate_region(provider, region.strip() or spec.default_region)
    except ConfigurationError as exc:
        raise FieldValidationError("region", exc.message) from exc

    base_url = base_url_text.strip() or spec.default_claude_base_url(region_value)
    if not base_url:
        raise FieldValidationError(
            "base_url", f"请选择{spec.label}套餐对应的 Anthropic 地址，或填写兼容代理地址"
        )
    try:
        normalized, rewritten_from = normalize_base_url(base_url, provider)
    except ConfigurationError as exc:
        raise FieldValidationError("base_url", exc.message) from exc

    api_key = api_key_text.strip() or (existing_key.strip() if existing_key else "")
    if not api_key:
        raise FieldValidationError("api_key", f"请填写推理 API Key{spec.inference_key_hint}")
    if not _is_visible_ascii_token(api_key):
        raise FieldValidationError("api_key", "推理 API Key 只能包含可见 ASCII 字符且不能有空格")

    # Optional: nothing selected => the key is never touched. Custom beats popup,
    # exactly like the main model pair above.
    auto_model = (custom_auto.strip() or popup_auto.strip())
    if auto_model and MODEL_ID_PATTERN.fullmatch(auto_model) is None:
        raise FieldValidationError("auto_model", "模型 ID 只能包含字母、数字和 . _ : / + -")

    # Optional explicit subagent model; empty keeps the tier preserve/backfill
    # rule. Custom beats popup, exactly like the pairs above. No lightweight
    # warning here -- that concern is specific to the auto mode classifier.
    subagent_model = (custom_subagent.strip() or popup_subagent.strip())
    if subagent_model and MODEL_ID_PATTERN.fullmatch(subagent_model) is None:
        raise FieldValidationError("subagent_model", "模型 ID 只能包含字母、数字和 . _ : / + -")

    return ClaudeApplyRequest(
        provider=provider,
        base_url=normalized,
        model=model,
        api_key=api_key,
        rewritten_from=rewritten_from,
        base_url_verified=(normalized in ARK_PLAN_URLS.values() if provider == "volcengine"
                           else normalized == spec.default_claude_base_url(region_value)),
        auto_mode_model=auto_model,
        auto_mode_model_lightweight=(
            _looks_lightweight(auto_model, spec) if auto_model else True),
        subagent_model=subagent_model,
    )


def _normalize_model_pair(model_id: str, custom_id: str, known: list[str]) -> tuple[str, str]:
    if custom_id:
        return "", custom_id
    if model_id and model_id not in known:
        return "", model_id
    return model_id, ""


def resolve_claude_seed(spec, draft, prefs, live_base_url="", live_model="",
                        live_auto_model="", model_options=None,
                        live_subagent_model="", *, restore_optional_draft=False):
    """Initial values: draft → **live config** → saved prefs → provider default."""
    layers = []
    if draft is not None:
        layers.append((draft.model or "", draft.custom_model or "", draft.base_url or "",
                       draft.auto_mode_model or "", draft.auto_mode_custom_model or "",
                       draft.subagent_model or "", draft.subagent_custom_model or ""))
    layers.append((live_model or "", "", live_base_url or "", live_auto_model or "", "",
                   live_subagent_model or "", ""))
    if prefs is not None:
        layers.append((prefs.model or "", prefs.custom_model or "", prefs.base_url or "",
                       prefs.auto_mode_model or "", prefs.auto_mode_custom_model or "",
                       prefs.subagent_model or "", prefs.subagent_custom_model or ""))

    model = custom = base_url = ""
    auto_pair = (draft.auto_mode_model, draft.auto_mode_custom_model) if (restore_optional_draft and draft is not None) else None
    subagent_pair = (draft.subagent_model, draft.subagent_custom_model) if (restore_optional_draft and draft is not None) else None
    for lm, lc, lb, la, lac, ls, lsc in layers:
        if not model and not custom and (lm or lc):
            model, custom = lm, lc
        if auto_pair is None and (la or lac):
            auto_pair = (la, lac)
        if subagent_pair is None and (ls or lsc):
            subagent_pair = (ls, lsc)
        if not base_url and lb and provider_for_base_url(lb) in (None, spec.id):
            base_url = lb

    known = [option.id for option in (model_options if model_options is not None else spec.claude_models)]
    model, custom = _normalize_model_pair(model, custom, known)
    if not model and not custom:
        model = spec.claude_default_model
    auto_model, auto_custom_model = auto_pair or ("", "")
    auto, auto_custom = _normalize_model_pair(auto_model, auto_custom_model, known)
    subagent_model, subagent_custom_model = subagent_pair or ("", "")
    subagent, subagent_custom = _normalize_model_pair(subagent_model, subagent_custom_model, known)
    return {"claude_model": model, "claude_custom": custom, "claude_base_url": base_url,
            "claude_auto_model": auto, "claude_auto_custom": auto_custom,
            "claude_subagent_model": subagent, "claude_subagent_custom": subagent_custom}


def validate_codex_configuration(
    provider: str,
    region: str,
    popup_model: str,
    custom_model: str,
    base_url_text: str,
    wire_api: str,
    auth_style: str,
    api_key_text: str,
    existing_key: str | None,
    env_key_text: str = "",
    reasoning_effort: str = "",
) -> CodexApplyRequest:
    """Turn the Codex CLI section's raw inputs into a validated ``CodexApplyRequest``."""
    spec = get_provider(provider)
    if not spec.supports_codex_hookup:
        raise FieldValidationError("provider", f"{spec.label} 不支持接入 Codex CLI")
    model = custom_model.strip() or popup_model.strip()
    if not model:
        raise FieldValidationError("model", "请选择模型，或直接填写模型 ID")
    if MODEL_ID_PATTERN.fullmatch(model) is None:
        raise FieldValidationError("model", "模型 ID 只能包含字母、数字和 . _ : / + -")

    try:
        region_value = validate_region(provider, region.strip() or spec.default_region)
    except ConfigurationError as exc:
        raise FieldValidationError("region", exc.message) from exc

    base_url = base_url_text.strip() or spec.default_codex_base_url(region_value)
    if not base_url:
        raise FieldValidationError(
            "base_url", f"请选择{spec.label}套餐对应的接口地址，或填写兼容代理地址"
        )
    try:
        normalized, rewritten_from = normalize_codex_base_url(base_url, provider)
    except ConfigurationError as exc:
        raise FieldValidationError("base_url", exc.message) from exc

    clean_wire = (wire_api or spec.codex_wire_api or "responses").strip().lower()
    if clean_wire not in VALID_WIRE_APIS:
        raise FieldValidationError("wire_api", "wire_api 仅支持 responses 或 chat")

    clean_auth = (auth_style or "bearer").strip().lower()
    if clean_auth not in VALID_AUTH_STYLES:
        raise FieldValidationError("auth_style", "认证方式仅支持直写 Token 或环境变量 env_key")

    clean_effort = (reasoning_effort or "").strip().lower()
    if clean_effort not in VALID_REASONING_EFFORTS:
        raise FieldValidationError("reasoning_effort", "推理强度仅支持留空或 low / medium / high")

    api_key = ""
    env_key = ""
    if clean_auth == "bearer":
        api_key = api_key_text.strip() or (existing_key.strip() if existing_key else "")
        if not api_key:
            raise FieldValidationError("api_key", f"请填写推理 API Key{spec.inference_key_hint}")
        if not _is_visible_ascii_token(api_key):
            raise FieldValidationError("api_key", "推理 API Key 只能包含可见 ASCII 字符且不能有空格")
    else:
        env_key = (env_key_text or "").strip() or spec.codex_env_key
        if not env_key or ENV_KEY_PATTERN.fullmatch(env_key) is None:
            raise FieldValidationError("env_key", "环境变量名只能包含字母、数字和下划线，且不能以数字开头")

    if provider == "volcengine":
        verified = normalized in ARK_CODEX_PLAN_URLS.values()
    elif provider == "bailian":
        verified = normalized in (
            spec.default_codex_base_url(region_value),
            *BAILIAN_CODEX_PLAN_URLS.values(),
        )
    else:
        verified = normalized == spec.default_codex_base_url(region_value)
    return CodexApplyRequest(
        provider=provider,
        provider_id=spec.codex_provider_id or provider,
        provider_name=spec.label,
        base_url=normalized,
        model=model,
        wire_api=clean_wire,
        auth_style=clean_auth,
        api_key=api_key,
        env_key=env_key,
        reasoning_effort=clean_effort,
        rewritten_from=rewritten_from,
        base_url_verified=verified,
    )


def resolve_codex_seed(
    spec: Any,
    draft: Any,
    prefs: Any,
    *,
    live_base_url: str = "",
    live_model: str = "",
    live_wire_api: str = "",
    live_auth_style: str = "",
    live_env_key: str = "",
    live_reasoning_effort: str = "",
    model_options: Any = None,
) -> dict[str, str]:
    """Initial Codex section values: draft -> live config.toml -> saved prefs -> provider default."""
    layers = []
    if draft is not None:
        layers.append((
            draft.model or "",
            draft.custom_model or "",
            draft.base_url or "",
            draft.wire_api or "",
            draft.auth_style or "",
            draft.env_key or "",
            draft.reasoning_effort or "",
        ))
    layers.append((
        live_model or "",
        "",
        live_base_url or "",
        live_wire_api or "",
        live_auth_style or "",
        live_env_key or "",
        live_reasoning_effort or "",
    ))
    if prefs is not None:
        layers.append((
            prefs.model or "",
            prefs.custom_model or "",
            prefs.base_url or "",
            prefs.wire_api or "",
            prefs.auth_style or "",
            prefs.env_key or "",
            prefs.reasoning_effort or "",
        ))

    model = custom = base_url = wire_api = auth_style = env_key = effort = ""
    has_draft_effort = draft is not None
    for idx, (lm, lc, lb, lw, la, le, lre) in enumerate(layers):
        if not model and not custom and (lm or lc):
            model, custom = lm, lc
        if not base_url and lb and codex_provider_for_base_url(lb) in (None, spec.id):
            base_url = lb
        if not wire_api and lw in VALID_WIRE_APIS:
            wire_api = lw
        if not auth_style and la in VALID_AUTH_STYLES:
            auth_style = la
        if not env_key and le:
            env_key = le
        if not effort and lre in VALID_REASONING_EFFORTS:
            if idx > 0 and has_draft_effort and (draft.reasoning_effort or "") == "":
                continue
            effort = lre

    known = [option.id for option in (model_options if model_options is not None else spec.codex_models)]
    model, custom = _normalize_model_pair(model, custom, known)
    if not model and not custom:
        model = spec.codex_default_model
    return {
        "codex_model": model,
        "codex_custom": custom,
        "codex_base_url": base_url,
        "codex_wire_api": wire_api or spec.codex_wire_api or "responses",
        "codex_auth_style": auth_style or "bearer",
        "codex_env_key": env_key or spec.codex_env_key,
        "codex_reasoning_effort": effort,
    }


def validate_generic_hookup_form(
    target_id: str,
    provider: str,
    region: str,
    popup_model: str,
    custom_model: str,
    base_url_text: str,
    api_mode: str,
    auth_style: str,
    api_key_text: str,
    existing_key: str | None,
    env_key_text: str = "",
    reasoning_effort: str = "",
) -> HermesApplyRequest | OpenClawApplyRequest:
    """Validate declarative hookup form inputs for Hermes or OpenClaw."""
    target = get_hookup_target(target_id)
    if target_id not in GENERIC_HOOKUP_TARGET_IDS:
        raise FieldValidationError("provider", f"不支持通用校验的目标：{target_id}")
    spec = get_provider(provider)
    if provider not in target.supported_providers:
        raise FieldValidationError("provider", f"{spec.label} 不支持接入 {target.display_name}")
    model = custom_model.strip() or popup_model.strip()
    if not model:
        raise FieldValidationError("model", "请选择模型，或直接填写模型 ID")
    if MODEL_ID_PATTERN.fullmatch(model) is None:
        raise FieldValidationError("model", "模型 ID 只能包含字母、数字和 . _ : / + -")
    try:
        region_value = validate_region(provider, region.strip() or spec.default_region)
    except ConfigurationError as exc:
        raise FieldValidationError("region", exc.message) from exc
    clean_mode = (api_mode or target.default_api_mode).strip()
    valid_modes = VALID_HERMES_API_MODES if target_id == "hermes" else VALID_OPENCLAW_APIS
    if clean_mode not in valid_modes:
        raise FieldValidationError("api_mode", f"不支持的协议模式：{clean_mode}")
    clean_auth = (auth_style or target.default_auth_style).strip().lower()
    if clean_auth not in (VALID_HERMES_AUTH_STYLES if target_id == "hermes" else VALID_OPENCLAW_AUTH_STYLES):
        raise FieldValidationError("auth_style", "认证方式仅支持 API Key 或环境变量")
    clean_effort = (reasoning_effort or "").strip().lower() if target.supports_reasoning_effort else ""
    if clean_effort not in VALID_HERMES_REASONING_EFFORTS:
        raise FieldValidationError("reasoning_effort", "推理强度仅支持留空或 low / medium / high")
    base_url = base_url_text.strip() or spec.default_hookup_base_url(region_value, api_mode=clean_mode)
    if not base_url:
        raise FieldValidationError("base_url", f"请填写{spec.label}的接口 Base URL")
    try:
        norm_fn = normalize_hermes_base_url if target_id == "hermes" else normalize_openclaw_base_url
        normalized, rewritten_from = norm_fn(base_url, provider, clean_mode)
    except ConfigurationError as exc:
        raise FieldValidationError("base_url", exc.message) from exc
    api_key = env_key = ""
    if clean_auth == "api_key":
        api_key = api_key_text.strip() or (existing_key.strip() if existing_key else "")
        if not api_key:
            raise FieldValidationError("api_key", f"请填写推理 API Key{spec.inference_key_hint}")
        if not _is_visible_ascii_token(api_key):
            raise FieldValidationError("api_key", "推理 API Key 只能包含可见 ASCII 字符且不能有空格")
    else:
        env_key = (env_key_text or "").strip() or spec.codex_env_key
        if not env_key or ENV_KEY_PATTERN.fullmatch(env_key) is None:
            raise FieldValidationError("env_key", "环境变量名只能包含字母、数字和下划线，且不能以数字开头")
    if target.is_anthropic_mode(clean_mode):
        if provider == "volcengine":
            verified = normalized in ARK_PLAN_URLS.values()
        elif provider == "bailian":
            verified = normalized in (
                spec.default_claude_base_url(region_value),
                spec.default_claude_base_url(region_value, "coding_plan"),
            )
        else:
            verified = normalized == spec.default_claude_base_url(region_value)
    elif provider == "volcengine":
        verified = normalized in ARK_CODEX_PLAN_URLS.values()
    elif provider == "bailian":
        verified = normalized in (spec.default_openai_base_url(region_value), *BAILIAN_CODEX_PLAN_URLS.values())
    else:
        verified = normalized == spec.default_openai_base_url(region_value)
    slug = target.managed_provider_id(provider)
    if target_id == "hermes":
        return HermesApplyRequest(
            provider=provider, slug=slug, provider_name=spec.label, base_url=normalized, model=model,
            api_mode=clean_mode, auth_style=clean_auth, api_key=api_key, env_key=env_key,
            reasoning_effort=clean_effort, rewritten_from=rewritten_from, base_url_verified=verified,
        )
    return OpenClawApplyRequest(
        provider=provider, provider_id=slug, provider_name=spec.label, base_url=normalized, model=model,
        api=clean_mode, auth_style=clean_auth, api_key=api_key, env_key=env_key,
        rewritten_from=rewritten_from, base_url_verified=verified,
    )
