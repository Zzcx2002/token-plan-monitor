"""Shared validation, account merging, pricing-rule, and save orchestration for metered settings."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..core.models import Credentials, QueryError
from ..core.settings_rules import FieldValidationError
from .models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLogReaderConfig,
    MeteredPreferences,
    MeteredProxyConfig,
    optional_decimal,
    parse_decimal,
)
from .pricing import ModelPriceRule
from .providers import get_metered_provider, validate_upstream_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MeteredAccountFormInput:
    provider: str
    account_id: str
    label: str
    base_url: str
    currency: str
    daily_budget: str
    monthly_budget: str
    balance_threshold: str
    spike_threshold: str
    enabled: bool
    reuse_plan_credentials: bool
    proxy_inject_key: bool
    api_key: str
    ak: str
    sk: str
    allow_unauthenticated_passthrough: bool | None = None


@dataclass(frozen=True)
class MeteredSettingsFormInput:
    proxy_enabled: bool
    proxy_port: str
    inject_stream_usage: bool
    log_enabled: bool
    log_claude: bool
    log_codex: bool
    log_antigravity: bool
    fx_enabled: bool
    fx_usd: str
    alert_enabled: bool
    account_form: MeteredAccountFormInput | None
    creating_new: bool
    selected_id: str | None
    has_entered_secret: bool
    reuse_checked: bool
    proxy_respect_env_proxy: bool | None = None
    log_mimocode: bool = True
    log_opencode: bool = True
    log_hermes: bool = True
    log_openclaw: bool = True
    log_orca: bool = True


def validate_metered_account_form(
    form: MeteredAccountFormInput,
    *,
    existing_accounts: tuple[MeteredAccountConfig, ...],
    creating_new: bool,
    selected_id: str | None,
    load_secret: Callable[[str, str], str | None],
) -> tuple[MeteredAccountConfig, str | None, Credentials | None]:
    """Validate and assemble a ``MeteredAccountConfig`` plus optional new/kept credentials."""
    spec = get_metered_provider(form.provider)
    acct_id = form.account_id.strip()
    label_txt = form.label.strip()
    base_url = form.base_url.strip()

    if base_url:
        try:
            base_url = validate_upstream_url(base_url)
        except QueryError as exc:
            raise FieldValidationError("m_base_url", exc.message) from exc
    elif form.provider == "openai_compatible":
        raise FieldValidationError("m_base_url", "通用兼容模式必须填写 https:// 上游 Base URL")

    if not creating_new and selected_id and acct_id != selected_id:
        raise FieldValidationError(
            "m_id",
            "已有账号标识不可修改，如需新账号请点击「新建账号」",
        )

    currency = form.currency.strip().upper() or spec.default_currency

    def _opt_money(key: str, raw_val: str):
        raw = raw_val.strip()
        if not raw:
            return None
        try:
            val = optional_decimal(raw, field_name=key)
            if val is not None and val < 0:
                raise ValueError("negative amount")
            return val
        except ValueError as exc:
            raise FieldValidationError(key, "请输入合法的非负金额数字") from exc

    daily_b = _opt_money("m_daily_budget", form.daily_budget)
    monthly_b = _opt_money("m_monthly_budget", form.monthly_budget)
    bal_t = _opt_money("m_balance_thresh", form.balance_threshold)
    spike_t = _opt_money("m_spike_thresh", form.spike_threshold)

    reuse = bool(form.reuse_plan_credentials)
    existing_acct = next((a for a in existing_accounts if a.account_id == acct_id), None)
    preserve_region = existing_acct.region if existing_acct is not None else spec.default_region
    preserve_refresh = existing_acct.refresh_minutes if existing_acct is not None else 15
    inject_key = False if spec.auth_kind == "ak_sk" else bool(form.proxy_inject_key)
    if form.allow_unauthenticated_passthrough is not None:
        allow_passthrough = bool(form.allow_unauthenticated_passthrough)
    elif existing_acct is not None:
        allow_passthrough = existing_acct.allow_unauthenticated_passthrough
    else:
        allow_passthrough = False

    try:
        acct = MeteredAccountConfig(
            account_id=acct_id,
            provider=form.provider,
            label=label_txt,
            enabled=bool(form.enabled),
            base_url=base_url,
            region=preserve_region,
            reuse_plan_credentials=reuse,
            currency=currency,
            refresh_minutes=preserve_refresh,
            daily_budget=daily_b,
            monthly_budget=monthly_b,
            balance_alert_threshold=bal_t,
            spike_10m_threshold=spike_t,
            proxy_inject_key=inject_key,
            allow_unauthenticated_passthrough=allow_passthrough,
        )
    except QueryError as exc:
        target = "m_id" if "ID" in exc.message else "m_label"
        raise FieldValidationError(target, exc.message) from exc

    api_key: str | None = None
    creds: Credentials | None = None
    if spec.auth_kind == "ak_sk" and not reuse:
        ak = form.ak.strip()
        sk = form.sk.strip()
        if not sk and not creating_new:
            sk = load_secret(acct.account_id, "secret_access_key") or ""
        if ak or sk:
            try:
                creds = Credentials(ak, sk)
            except QueryError as exc:
                raise FieldValidationError("m_ak" if not ak else "m_sk", exc.message) from exc
    elif spec.auth_kind != "ak_sk":
        raw_key = form.api_key.strip()
        if raw_key:
            api_key = raw_key
        elif not creating_new:
            api_key = load_secret(acct.account_id, "api_key")
    return acct, api_key, creds


def build_custom_price_rule(
    provider: str,
    prefix_raw: str,
    in_raw: str,
    out_raw: str,
    currency_raw: str,
) -> ModelPriceRule:
    """Validate and construct a custom per-million-token pricing override rule."""
    prefix = prefix_raw.strip().lower()
    if not prefix:
        raise FieldValidationError("m_price_prefix", "请填写模型前缀")
    try:
        in_p = parse_decimal(in_raw.strip(), field_name="input")
        out_p = parse_decimal(out_raw.strip(), field_name="output")
        if in_p < 0 or out_p < 0:
            raise ValueError("negative price")
    except ValueError as exc:
        raise FieldValidationError("m_price_in", "请输入非负的输入/输出单价") from exc
    curr = currency_raw.strip().upper() or "CNY"
    return ModelPriceRule(
        rule_id=f"custom.{provider}.{prefix}",
        provider=provider,
        model_prefix=prefix,
        currency=curr,
        input_per_m=in_p,
        output_per_m=out_p,
    )


def save_custom_price_rule(storage: Any, rule: ModelPriceRule) -> tuple[ModelPriceRule, ...]:
    """Upsert a custom price rule into storage and return the updated tuple."""
    existing = [r for r in storage.load_pricing_overrides() if r.rule_id != rule.rule_id]
    existing.append(rule)
    updated = tuple(existing)
    storage.save_pricing_overrides(updated)
    return updated


def save_metered_settings_form(
    form: MeteredSettingsFormInput,
    *,
    storage: Any,
) -> tuple[MeteredPreferences, str | None]:
    """Validate all metered settings, then persist preferences and secrets safely."""
    port_raw = form.proxy_port.strip()
    if not port_raw.isdigit():
        raise FieldValidationError("m_proxy_port", "代理端口必须是 1024–65535 整数")
    try:
        proxy_cfg = MeteredProxyConfig(
            enabled=bool(form.proxy_enabled),
            port=int(port_raw),
            inject_stream_usage=bool(form.inject_stream_usage),
        )
    except QueryError as exc:
        raise FieldValidationError("m_proxy_port", exc.message) from exc

    log_cfg = MeteredLogReaderConfig(
        enabled=bool(form.log_enabled),
        claude_enabled=bool(form.log_claude),
        codex_enabled=bool(form.log_codex),
        antigravity_enabled=bool(form.log_antigravity),
        mimocode_enabled=bool(form.log_mimocode),
        opencode_enabled=bool(form.log_opencode),
        hermes_enabled=bool(form.log_hermes),
        openclaw_enabled=bool(form.log_openclaw),
        orca_enabled=bool(form.log_orca),
    )
    prefs = storage.load_metered_preferences()
    usd_raw = form.fx_usd.strip() or "7.25"
    try:
        usd_rate = parse_decimal(usd_raw, field_name="fx_usd")
        preserved_rates = [(c, r) for c, r in prefs.fx.rates if c != "USD"]
        fx_cfg = FxConversionConfig(
            enabled=bool(form.fx_enabled),
            target_currency=prefs.fx.target_currency,
            rates=tuple([("USD", usd_rate), *preserved_rates]),
        )
    except (ValueError, QueryError) as exc:
        raise FieldValidationError("m_fx_usd", "参考汇率必须是大于 0 的数字") from exc

    accounts = list(prefs.accounts)
    should_save_acct = (
        bool(accounts)
        or form.creating_new
        or form.has_entered_secret
        or form.reuse_checked
    )
    saved_id = form.selected_id
    pending_acct: MeteredAccountConfig | None = None
    pending_api_key: str | None = None
    pending_creds: Credentials | None = None

    if should_save_acct and form.account_form is not None:
        pending_acct, pending_api_key, pending_creds = validate_metered_account_form(
            form.account_form,
            existing_accounts=prefs.accounts,
            creating_new=form.creating_new,
            selected_id=form.selected_id,
            load_secret=storage.load_metered_secret,
        )
        if form.creating_new:
            if any(a.account_id == pending_acct.account_id for a in accounts):
                raise FieldValidationError("m_id", f"账号标识 {pending_acct.account_id} 已存在")
            accounts.append(pending_acct)
        else:
            accounts = [
                pending_acct if a.account_id == pending_acct.account_id else a
                for a in accounts
            ]
            if not any(a.account_id == pending_acct.account_id for a in accounts):
                accounts.append(pending_acct)
        saved_id = pending_acct.account_id

    respect_env_proxy = (
        bool(form.proxy_respect_env_proxy)
        if form.proxy_respect_env_proxy is not None
        else prefs.proxy_respect_env_proxy
    )
    next_prefs = MeteredPreferences(
        accounts=tuple(accounts),
        proxy=proxy_cfg,
        log_reader=log_cfg,
        fx=fx_cfg,
        alert_enabled=bool(form.alert_enabled),
        proxy_respect_env_proxy=respect_env_proxy,
    )

    # Persist preferences first; if keyring write fails, roll back preferences
    # so no orphan secret or half-saved account remains.
    storage.save_metered_preferences(next_prefs)
    if pending_acct is not None:
        try:
            if pending_api_key:
                storage.save_metered_secret(pending_acct.account_id, "api_key", pending_api_key)
            if pending_creds is not None:
                storage.save_metered_secret(pending_acct.account_id, "access_key_id", pending_creds.access_key_id)
                try:
                    storage.save_metered_secret(
                        pending_acct.account_id, "secret_access_key", pending_creds.secret_access_key
                    )
                except Exception:
                    if form.creating_new:
                        del_secrets = getattr(storage, "delete_metered_secrets", None)
                        if callable(del_secrets):
                            try:
                                del_secrets(pending_acct.account_id)
                            except Exception:
                                logger.warning(
                                    "Failed to roll back metered secrets for %s",
                                    pending_acct.account_id,
                                    exc_info=True,
                                )
                    raise
        except Exception:
            try:
                storage.save_metered_preferences(prefs)
            except Exception:
                logger.warning("Failed to roll back metered preferences after secret save error", exc_info=True)
            raise
    return next_prefs, saved_id
