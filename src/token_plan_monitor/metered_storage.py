"""Pay-as-you-go (metered) preferences, pricing overrides, ledgers & secrets mixin."""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .metered_models import (
    ACCOUNT_ID_PATTERN,
    METERED_MAX_EVENTS_PER_MONTH_FILE,
    METERED_RETENTION_DAYS,
    METERED_SCHEMA_VERSION,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    OfficialDailyBill,
)
from .metered_pricing import ModelPriceRule
from .models import CacheError, ConfigurationError

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "TokenPlanMonitor"


class MeteredStorageMixin:
    def load_metered_preferences(self) -> MeteredPreferences:
        with self._io_lock:
            value = self._read_json(self.metered_path)
        if value is None:
            return MeteredPreferences()
        try:
            if value.get("schema_version") != METERED_SCHEMA_VERSION:
                raise ConfigurationError("按量配置版本不兼容")
            return MeteredPreferences.from_dict(value)
        except (ConfigurationError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Could not load metered preferences (%s); using defaults", exc)
            return MeteredPreferences()

    def save_metered_preferences(self, preferences: MeteredPreferences) -> None:
        with self._io_lock:
            self._write_json(self.metered_path, preferences.to_dict())

    def load_pricing_overrides(self) -> tuple[ModelPriceRule, ...]:
        with self._io_lock:
            value = self._read_json(self.metered_pricing_path)
        if value is None or value.get("schema_version") != METERED_SCHEMA_VERSION:
            return ()
        raw_rules = value.get("rules")
        if not isinstance(raw_rules, list):
            return ()
        rules: list[ModelPriceRule] = []
        for item in raw_rules:
            try:
                rules.append(ModelPriceRule.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
        return tuple(rules)

    def save_pricing_overrides(self, rules: tuple[ModelPriceRule, ...] | list[ModelPriceRule]) -> None:
        with self._io_lock:
            self._write_json(
                self.metered_pricing_path,
                {
                    "schema_version": METERED_SCHEMA_VERSION,
                    "rules": [rule.to_dict() for rule in rules],
                },
            )

    def _safe_account_id(self, account_id: str) -> str:
        clean = (account_id or "").strip()
        if ACCOUNT_ID_PATTERN.fullmatch(clean) is None:
            raise ConfigurationError("按量账号 ID 格式无效")
        return clean

    def _metered_events_dir(self) -> Path:
        return self.metered_dir / "events"

    def _metered_bills_dir(self) -> Path:
        return self.metered_dir / "bills"

    def append_metered_event(self, event: MeteredLedgerEvent) -> None:
        account_id = self._safe_account_id(event.account_id)
        month_tag = event.timestamp.astimezone(UTC).strftime("%Y-%m")
        path = self._metered_events_dir() / f"{account_id}.{month_tag}.jsonl"
        with self._io_lock:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(event.to_line() + "\n")
                    handle.flush()
            except OSError as exc:
                raise CacheError(f"无法写入按量计量事件：{path.name}") from exc
            count = self._metered_append_counts.get(path, 0) + 1
            self._metered_append_counts[path] = count
            need_prune = count >= 200
            current_size = 0
            if not need_prune:
                try:
                    current_size = path.stat().st_size
                    last_size = self._metered_last_prune_size.get(path, 0)
                    need_prune = (
                        current_size >= 4 * 1024 * 1024
                        and (current_size - last_size) >= 2 * 1024 * 1024
                    )
                except OSError:
                    need_prune = False
            if need_prune:
                self._metered_append_counts[path] = 0
                self._prune_metered_events_if_needed(path, event.timestamp)
                try:
                    self._metered_last_prune_size[path] = path.stat().st_size
                except OSError:
                    self._metered_last_prune_size[path] = current_size

    def _prune_expired_event_files(self, events_dir: Path, now: datetime) -> None:
        cutoff_month = (now.astimezone(UTC) - timedelta(days=METERED_RETENTION_DAYS)).strftime("%Y-%m")
        for candidate in events_dir.glob("*.*.jsonl"):
            parts = candidate.stem.rsplit(".", 1)
            if len(parts) != 2:
                continue
            month_tag = parts[1]
            if len(month_tag) == 7 and month_tag[4] == "-" and month_tag < cutoff_month:
                try:
                    candidate.unlink(missing_ok=True)
                    self._metered_append_counts.pop(candidate, None)
                    self._metered_last_prune_size.pop(candidate, None)
                except OSError:
                    pass

    def _prune_metered_events_if_needed(self, path: Path, now: datetime) -> None:
        self._prune_expired_event_files(path.parent, now)
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            return
        if len(lines) <= METERED_MAX_EVENTS_PER_MONTH_FILE:
            return
        cutoff = now - timedelta(days=METERED_RETENTION_DAYS)
        kept: list[MeteredLedgerEvent] = []
        for line in lines:
            ev = MeteredLedgerEvent.from_line(line)
            if ev is not None and ev.timestamp >= cutoff:
                kept.append(ev)
        kept = kept[-METERED_MAX_EVENTS_PER_MONTH_FILE:]
        try:
            descriptor, tmp_name = tempfile.mkstemp(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp"
            )
            tmp = Path(tmp_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    for ev in kept:
                        handle.write(ev.to_line() + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        except OSError:
            logger.warning("Could not rotate metered event log %s", path.name)

    def load_metered_events(
        self,
        account_id: str | None = None,
        *,
        since: datetime | None = None,
    ) -> list[MeteredLedgerEvent]:
        events_dir = self._metered_events_dir()
        with self._io_lock:
            if not events_dir.is_dir():
                return []
            if account_id is not None:
                safe_id = self._safe_account_id(account_id)
                paths = sorted(events_dir.glob(f"{safe_id}.*.jsonl"))
            else:
                paths = sorted(events_dir.glob("*.jsonl"))
            rows: list[MeteredLedgerEvent] = []
            for path in paths:
                try:
                    with path.open("r", encoding="utf-8", errors="replace") as handle:
                        for line in handle:
                            ev = MeteredLedgerEvent.from_line(line)
                            if ev is None:
                                continue
                            if since is not None and ev.timestamp < since:
                                continue
                            rows.append(ev)
                except OSError:
                    continue
        rows.sort(key=lambda e: e.timestamp)
        return rows

    def save_official_bills(
        self,
        account_id: str,
        bills: tuple[OfficialDailyBill, ...] | list[OfficialDailyBill],
        *,
        balance: MeteredBalance | None = None,
    ) -> None:
        safe_id = self._safe_account_id(account_id)
        path = self._metered_bills_dir() / f"{safe_id}.json"
        payload: dict[str, Any] = {
            "schema_version": METERED_SCHEMA_VERSION,
            "account_id": safe_id,
            "bills": [b.to_dict() for b in bills],
            "balance": balance.to_dict() if balance is not None else None,
        }
        with self._io_lock:
            self._write_json(path, payload)

    def load_official_bills(
        self, account_id: str
    ) -> tuple[list[OfficialDailyBill], MeteredBalance | None]:
        safe_id = self._safe_account_id(account_id)
        path = self._metered_bills_dir() / f"{safe_id}.json"
        with self._io_lock:
            value = self._read_json(path)
        if value is None or value.get("schema_version") != METERED_SCHEMA_VERSION:
            return [], None
        bills: list[OfficialDailyBill] = []
        for item in value.get("bills") or []:
            try:
                bills.append(OfficialDailyBill.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
        balance: MeteredBalance | None = None
        raw_balance = value.get("balance")
        if isinstance(raw_balance, dict):
            try:
                balance = MeteredBalance.from_dict(raw_balance)
            except (KeyError, TypeError, ValueError):
                balance = None
        return bills, balance

    def load_metered_secret(self, account_id: str, kind: str) -> str | None:
        safe_id = self._safe_account_id(account_id)
        if kind not in ("api_key", "access_key_id", "secret_access_key"):
            raise ConfigurationError("未知的按量凭据类型")
        username = f"metered:{safe_id}:{kind}"
        try:
            value = self._keyring.get_password(KEYRING_SERVICE, username)
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_metered_secret(self, account_id: str, kind: str, value: str) -> None:
        safe_id = self._safe_account_id(account_id)
        if kind not in ("api_key", "access_key_id", "secret_access_key"):
            raise ConfigurationError("未知的按量凭据类型")
        secret = (value or "").strip()
        if not secret:
            raise ConfigurationError("按量凭据不能为空")
        username = f"metered:{safe_id}:{kind}"
        try:
            self._keyring.set_password(KEYRING_SERVICE, username, secret)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def delete_metered_secrets(self, account_id: str) -> None:
        safe_id = self._safe_account_id(account_id)
        deleter = getattr(self._keyring, "delete_password", None)
        if not callable(deleter):
            return
        for kind in ("api_key", "access_key_id", "secret_access_key"):
            username = f"metered:{safe_id}:{kind}"
            try:
                deleter(KEYRING_SERVICE, username)
            except Exception:
                # Missing entry is normal during cleanup.
                continue

    def delete_metered_account_data(self, account_id: str) -> None:
        safe_id = self._safe_account_id(account_id)
        with self._io_lock:
            bill_path = self._metered_bills_dir() / f"{safe_id}.json"
            try:
                bill_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not delete official bill cache %s", bill_path.name)
            events_dir = self._metered_events_dir()
            if events_dir.is_dir():
                for path in events_dir.glob(f"{safe_id}.*.jsonl"):
                    self._metered_append_counts.pop(path, None)
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not delete metered event log %s", path.name)

    def load_metered_proxy_token(self) -> str | None:
        username = "metered:__proxy__:token"
        try:
            value = self._keyring.get_password(KEYRING_SERVICE, username)
        except Exception as exc:
            raise ConfigurationError(f"无法读取{self.credential_store_name}") from exc
        return value.strip() if isinstance(value, str) and value.strip() else None

    def save_metered_proxy_token(self, token: str) -> None:
        secret = (token or "").strip()
        if not secret:
            raise ConfigurationError("本地代理令牌不能为空")
        username = "metered:__proxy__:token"
        try:
            self._keyring.set_password(KEYRING_SERVICE, username, secret)
        except Exception as exc:
            raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc
