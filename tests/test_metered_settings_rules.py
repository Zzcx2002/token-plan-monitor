"""Unit tests for shared metered settings validation and persistence rules."""
from __future__ import annotations

from decimal import Decimal

import pytest

from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.core.settings_rules import FieldValidationError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredPreferences
from token_plan_monitor.metered.settings_rules import (
    MeteredAccountFormInput,
    MeteredSettingsFormInput,
    build_custom_price_rule,
    save_custom_price_rule,
    save_metered_settings_form,
    validate_metered_account_form,
)


def _acct_form(**overrides) -> MeteredAccountFormInput:
    defaults = dict(
        provider="deepseek",
        account_id="ds-main",
        label="DeepSeek Main",
        base_url="",
        currency="CNY",
        daily_budget="10",
        monthly_budget="200",
        balance_threshold="5",
        spike_threshold="3",
        enabled=True,
        reuse_plan_credentials=False,
        proxy_inject_key=True,
        api_key="sk-secret",
        ak="",
        sk="",
    )
    defaults.update(overrides)
    return MeteredAccountFormInput(**defaults)


def test_validate_metered_account_rejects_id_rename_on_edit():
    existing = (
        MeteredAccountConfig(account_id="ds-main", provider="deepseek", label="DS"),
    )
    with pytest.raises(FieldValidationError) as exc_info:
        validate_metered_account_form(
            _acct_form(account_id="ds-renamed"),
            existing_accounts=existing,
            creating_new=False,
            selected_id="ds-main",
            load_secret=lambda _aid, _k: None,
        )
    assert exc_info.value.field == "m_id"


def test_save_metered_settings_preserves_fx_and_rolls_back_on_keyring_failure(tmp_path):
    class _FailingKeyring:
        def get_password(self, _svc, _user):
            return None

        def set_password(self, _svc, _user, _val):
            raise RuntimeError("keyring locked")

    storage = Storage(tmp_path, _FailingKeyring())
    form = MeteredSettingsFormInput(
        proxy_enabled=True,
        proxy_port="18888",
        inject_stream_usage=True,
        log_enabled=False,
        log_claude=True,
        log_codex=True,
        log_antigravity=True,
        fx_enabled=True,
        fx_usd="7.30",
        alert_enabled=True,
        account_form=_acct_form(),
        creating_new=True,
        selected_id=None,
        has_entered_secret=True,
        reuse_checked=False,
    )
    with pytest.raises(ConfigurationError):
        save_metered_settings_form(form, storage=storage)
    assert storage.load_metered_preferences() == MeteredPreferences()


def test_custom_price_rule_upsert(tmp_path):
    storage = Storage(tmp_path)
    r1 = build_custom_price_rule("deepseek", "deepseek-chat", "1.5", "3.0", "CNY")
    updated = save_custom_price_rule(storage, r1)
    assert len(updated) == 1
    assert updated[0].input_per_m == Decimal("1.5")

    r2 = build_custom_price_rule("deepseek", "deepseek-chat", "2.0", "4.0", "CNY")
    updated2 = save_custom_price_rule(storage, r2)
    assert len(updated2) == 1
    assert updated2[0].output_per_m == Decimal("4.0")
