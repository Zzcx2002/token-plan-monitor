"""Wave 6A tests: explicit UiController._ui, dead-code removal, and deleted-account snapshot cleanup."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from token_plan_monitor.core import plan_poll_runner
from token_plan_monitor.core.controller_base import UiController
from token_plan_monitor.core.history import QuotaSource
from token_plan_monitor.core.models import Credentials, QuotaWindow, Settings, UsageSnapshot
from token_plan_monitor.core.plan_account_sync import prepare_saved_accounts
from token_plan_monitor.core.plan_profiles import PlanAccountConfig
from token_plan_monitor.core.storage import Storage


def test_ui_controller_uses_explicit_ui_without_dynamic_proxy() -> None:
    assert UiController.__getattribute__ is object.__getattribute__
    assert UiController.__setattr__ is object.__setattr__
    assert UiController.__delattr__ is object.__delattr__
    assert "__getattr__" not in UiController.__dict__

    class AlphaController(UiController):
        def greet(self) -> str:
            return f"hi:{self._ui.name}"

        def set_flag(self, value: bool) -> None:
            self._ui.flag = value

    class Host:
        def __init__(self) -> None:
            self.name = "world"
            self.flag = False
            self.alpha = AlphaController(self)
            self._controllers = (self.alpha,)

        def __getattr__(self, name: str):
            for ctrl in object.__getattribute__(self, "_controllers"):
                if hasattr(type(ctrl), name):
                    return getattr(ctrl, name)
            raise AttributeError(name)

    host = Host()
    assert host.alpha._ui is host
    assert host.alpha.ui is host
    assert host.greet() == "hi:world"
    host.set_flag(True)
    assert host.flag is True

    with pytest.raises(AttributeError):
        _ = host.alpha.name

    host.alpha.local_only = 123
    assert host.alpha.local_only == 123
    assert not hasattr(host, "local_only")


def _sample_snapshot(plan: str = "Coding Plan") -> UsageSnapshot:
    now = datetime.now(UTC)
    return UsageSnapshot(
        queried_at=now,
        plan_type="coding_plan",
        plan_name=plan,
        windows=(QuotaWindow(kind="five_hour", used_percent=12.0, reset_at=now),),
    )


def test_prepare_saved_accounts_clears_deleted_account_snapshot(tmp_path: Path) -> None:
    storage = Storage(tmp_path)
    acct = PlanAccountConfig(
        account_id="acct-1",
        provider="volcengine",
        label="Work",
        region="cn-beijing",
        enabled=True,
    )
    creds = Credentials(access_key_id="AKLT-test-1", secret_access_key="SK-test-1")
    settings = Settings(provider="volcengine", region="cn-beijing", accounts=(acct,))
    storage.save_credentials(creds, acct.provider, account_id=acct.account_id)
    storage.save_settings(settings)

    source = QuotaSource.for_credentials(settings, creds)
    storage.save_plan_snapshots([_sample_snapshot()], source)
    assert storage.snapshot_path(source).exists()

    new_settings, prepared, _ = prepare_saved_accounts(
        storage,
        settings,
        {},
        (),
        credentials_updates=None,
        deleted_account_ids=[acct.account_id],
        active_target_id="",
        next_rev=1,
        trends_fn=lambda _h, _s: (),
    )

    assert new_settings.accounts == ()
    assert len(prepared) == 1
    assert not prepared[0][1].configured
    assert not storage.snapshot_path(source).exists()


def test_prepare_saved_accounts_preserves_shared_snapshot_on_delete(tmp_path: Path) -> None:
    storage = Storage(tmp_path)
    acct1 = PlanAccountConfig(
        account_id="acct-1",
        provider="volcengine",
        label="One",
        region="cn-beijing",
        enabled=True,
    )
    acct2 = PlanAccountConfig(
        account_id="acct-2",
        provider="volcengine",
        label="Two",
        region="cn-beijing",
        enabled=True,
    )
    creds = Credentials(access_key_id="AKLT-shared", secret_access_key="SK-shared")
    settings = Settings(provider="volcengine", region="cn-beijing", accounts=(acct1, acct2))
    storage.save_credentials(creds, acct1.provider, account_id=acct1.account_id)
    storage.save_credentials(creds, acct2.provider, account_id=acct2.account_id)
    storage.save_settings(settings)

    source = QuotaSource.for_credentials(settings, creds)
    storage.save_plan_snapshots([_sample_snapshot()], source)
    assert storage.snapshot_path(source).exists()

    prepare_saved_accounts(
        storage,
        settings,
        {},
        (acct2,),
        credentials_updates=None,
        deleted_account_ids=[acct1.account_id],
        active_target_id="",
        next_rev=1,
        trends_fn=lambda _h, _s: (),
    )

    assert storage.snapshot_path(source).exists()


def test_run_due_poll_jobs_removed() -> None:
    assert not hasattr(plan_poll_runner, "run_due_poll_jobs")
