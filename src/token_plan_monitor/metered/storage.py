"""Pay-as-you-go (metered) preferences, pricing overrides, ledgers & secrets mixin."""
from __future__ import annotations

import hashlib
import logging
import os
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.agent_log_common import is_unsafe_path
from ..core.atomic_io import atomic_write_text, backup_corrupt_json
from ..core.models import CacheError, ConfigurationError
from .models import (
    ACCOUNT_ID_PATTERN,
    METERED_MAX_EVENTS_PER_MONTH_FILE,
    METERED_RETENTION_DAYS,
    METERED_SCHEMA_VERSION,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    OfficialDailyBill,
)
from .pricing import ModelPriceRule

logger = logging.getLogger(__name__)

# Canonical definition lives in core (see core/secrets_keys.py); metered must
# not be the provider of core-facing constants (D6 dependency direction).
from ..core.secrets_keys import KEYRING_SERVICE  # noqa: E402


class MeteredStorageMixin:
    # The owning ``Storage`` class (core/storage.py) provides these paths,
    # secrets backend and shared IO helpers; declaring them here lets mypy
    # type-check this mixin without importing core.storage (which imports it).
    metered_path: Path
    metered_pricing_path: Path
    metered_dir: Path
    credential_store_name: str
    _keyring: Any
    _metered_append_counts: dict[Path, int]
    _metered_last_prune_size: dict[Path, int]

    if TYPE_CHECKING:
        def _lock_for(self, domain: str) -> Any: ...

        def _read_json(
            self, path: Path, *, strict: bool = False, recover_corrupt: bool = False
        ) -> dict[str, Any] | None: ...

        def _write_json(
            self,
            path: Path,
            value: dict[str, Any],
            *,
            fsync: bool = True,
            commit: Any = None,
        ) -> None: ...

    def load_metered_preferences(self) -> MeteredPreferences:
        with self._lock_for("metered"):
            try:
                value = self._read_json(self.metered_path)
            except CacheError as exc:
                logger.warning("Could not read metered preferences (%s); backing up", exc.message)
                backup_corrupt_json(self.metered_path)
                return MeteredPreferences()
            if value is None:
                if self.metered_path.is_file():
                    backup_corrupt_json(self.metered_path)
                return MeteredPreferences()
            try:
                if value.get("schema_version") != METERED_SCHEMA_VERSION:
                    raise ConfigurationError("按量配置版本不兼容")
                return MeteredPreferences.from_dict(value)
            except (ConfigurationError, KeyError, TypeError, ValueError) as exc:
                logger.warning("Could not load metered preferences (%s); backing up and using defaults", exc)
                backup_corrupt_json(self.metered_path)
                return MeteredPreferences()

    def save_metered_preferences(self, preferences: MeteredPreferences) -> None:
        with self._lock_for("metered"):
            self._write_json(self.metered_path, preferences.to_dict())

    def load_pricing_overrides(self) -> tuple[ModelPriceRule, ...]:
        with self._lock_for("metered"):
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
        with self._lock_for("metered"):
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
        self.append_metered_events_batch((event,))

    def append_metered_events_batch(self, events: Iterable[MeteredLedgerEvent]) -> None:
        by_path: dict[Path, list[str]] = {}
        events_dir = self._metered_events_dir()
        for event in events:
            account_id = self._safe_account_id(event.account_id)
            month_tag = event.timestamp.astimezone(UTC).strftime("%Y-%m")
            path = events_dir / f"{account_id}.{month_tag}.jsonl"
            by_path.setdefault(path, []).append(event.to_line())
        if not by_path:
            return
        with self._lock_for("metered"):
            for path, lines in by_path.items():
                try:
                    if is_unsafe_path(events_dir) or is_unsafe_path(path.parent) or is_unsafe_path(path):
                        raise CacheError(f"拒绝写入不安全路径：{path.name}")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if is_unsafe_path(path):
                        raise CacheError(f"拒绝写入不安全路径：{path.name}")
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                    with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
                        handle.write("\n".join(lines) + "\n")
                        handle.flush()
                except CacheError:
                    raise
                except OSError as exc:
                    raise CacheError(f"无法写入按量计量事件：{path.name}") from exc
                self._metered_append_counts[path] = (
                    self._metered_append_counts.get(path, 0) + len(lines)
                )

    def maintain_metered_events(self, now: datetime) -> None:
        events_dir = self._metered_events_dir()
        with self._lock_for("metered"):
            if not events_dir.is_dir():
                return
            self._prune_expired_event_files(events_dir, now)
            for path in list(self._metered_append_counts):
                count = self._metered_append_counts.get(path, 0)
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
                    self._prune_metered_events_if_needed(path, now)
                    try:
                        self._metered_last_prune_size[path] = path.stat().st_size
                    except OSError:
                        self._metered_last_prune_size[path] = current_size

    def prune_expired_metered_events(self, now: datetime) -> None:
        events_dir = self._metered_events_dir()
        with self._lock_for("metered"):
            if events_dir.is_dir():
                self._prune_expired_event_files(events_dir, now)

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
        valid: list[MeteredLedgerEvent] = []
        for line in lines:
            ev = MeteredLedgerEvent.from_line(line)
            if ev is not None and ev.timestamp >= cutoff:
                valid.append(ev)

        existing_rollups: list[MeteredLedgerEvent] = []
        deduped_raw: dict[str, MeteredLedgerEvent] = {}
        for ev in valid:
            if ev.event_id.startswith("rollup-"):
                existing_rollups.append(ev)
                continue
            prev = deduped_raw.get(ev.event_id)
            if prev is None or event_rank(ev) > event_rank(prev):
                deduped_raw[ev.event_id] = ev
        raw_events = sorted(deduped_raw.values(), key=lambda ev: ev.timestamp)
        removed_or_deduped = (len(valid) < len(lines)) or (
            len(existing_rollups) + len(raw_events) < len(valid)
        )

        if len(raw_events) <= METERED_MAX_EVENTS_PER_MONTH_FILE:
            if not removed_or_deduped:
                return
            kept = existing_rollups + raw_events
        else:
            # Roll up evicted non-expired events (and prior rollups) into daily summaries
            split_idx = len(raw_events) - METERED_MAX_EVENTS_PER_MONTH_FILE
            evicted = raw_events[:split_idx]
            tail = raw_events[split_idx:]
            kept = _rollup_metered_events(existing_rollups + evicted) + tail
        try:
            atomic_write_text(
                path,
                "".join(ev.to_line() + "\n" for ev in kept),
                fsync=True,
            )
        except OSError:
            logger.warning("Could not rotate metered event log %s", path.name)

    def load_metered_events(
        self,
        account_id: str | None = None,
        *,
        since: datetime | None = None,
    ) -> list[MeteredLedgerEvent]:
        events_dir = self._metered_events_dir()
        since_month = since.astimezone(UTC).strftime("%Y-%m") if since is not None else None
        with self._lock_for("metered"):
            if not events_dir.is_dir():
                return []
            if account_id is not None:
                safe_id = self._safe_account_id(account_id)
                paths = sorted(events_dir.glob(f"{safe_id}.*.jsonl"))
            else:
                paths = sorted(events_dir.glob("*.jsonl"))
            rows: list[MeteredLedgerEvent] = []
            for path in paths:
                if since_month is not None:
                    parts = path.stem.rsplit(".", 1)
                    if len(parts) == 2 and len(parts[1]) == 7 and parts[1][4] == "-" and parts[1] < since_month:
                        continue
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
        with self._lock_for("metered"):
            self._write_json(path, payload)

    def load_official_bills(
        self, account_id: str
    ) -> tuple[list[OfficialDailyBill], MeteredBalance | None]:
        safe_id = self._safe_account_id(account_id)
        path = self._metered_bills_dir() / f"{safe_id}.json"
        with self._lock_for("metered"):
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
        with self._lock_for("vault"):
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
        with self._lock_for("vault"):
            try:
                self._keyring.set_password(KEYRING_SERVICE, username, secret)
            except Exception as exc:
                raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc

    def delete_metered_secrets(self, account_id: str) -> None:
        safe_id = self._safe_account_id(account_id)
        with self._lock_for("vault"):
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
        with self._lock_for("metered"):
            bill_path = self._metered_bills_dir() / f"{safe_id}.json"
            try:
                bill_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not delete official bill cache %s", bill_path.name)
            events_dir = self._metered_events_dir()
            if events_dir.is_dir():
                for path in events_dir.glob(f"{safe_id}.*.jsonl"):
                    self._metered_append_counts.pop(path, None)
                    self._metered_last_prune_size.pop(path, None)
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not delete metered event log %s", path.name)

    def load_metered_proxy_token(self) -> str | None:
        username = "metered:__proxy__:token"
        with self._lock_for("vault"):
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
        with self._lock_for("vault"):
            try:
                self._keyring.set_password(KEYRING_SERVICE, username, secret)
            except Exception as exc:
                raise ConfigurationError(f"无法保存到{self.credential_store_name}") from exc


def event_rank(ev: MeteredLedgerEvent) -> tuple[int, int, int]:
    return (1 if ev.source == "local_proxy" else 0, ev.usage.output_tokens, ev.usage.total_tokens)


def _rollup_metered_events(events: list[MeteredLedgerEvent]) -> list[MeteredLedgerEvent]:
    """Aggregate evicted events into daily summary records preserving spend and tokens."""
    from .models import TokenUsageBreakdown
    from .reconciler import billing_tz_for_provider

    groups: dict[tuple[str, str, str, str, str, str, str, str], list[MeteredLedgerEvent]] = defaultdict(list)
    for ev in events:
        utc_month = ev.timestamp.astimezone(UTC).strftime("%Y-%m")
        local_date = ev.timestamp.astimezone(billing_tz_for_provider(ev.provider)).strftime("%Y-%m-%d")
        key = (utc_month, local_date, ev.account_id, ev.provider, ev.model, ev.currency, ev.source, ev.host or "")
        groups[key].append(ev)

    rolled: list[MeteredLedgerEvent] = []
    for (utc_month, local_date, account_id, provider, model, currency, source, host), group in sorted(groups.items()):
        usage = TokenUsageBreakdown()
        est_cost = Decimal("0")
        has_cost = False
        saved_cost = Decimal("0")
        has_saved = False
        latest_ts = group[0].timestamp
        for ev in group:
            usage = usage + ev.usage
            if ev.estimated_cost is not None:
                est_cost += ev.estimated_cost
                has_cost = True
            if ev.cache_saved_cost is not None:
                saved_cost += ev.cache_saved_cost
                has_saved = True
            if ev.timestamp > latest_ts:
                latest_ts = ev.timestamp
        digest = hashlib.sha256(
            f"{utc_month}|{local_date}|{account_id}|{provider}|{model}|{currency}|{source}|{host}".encode()
        ).hexdigest()[:12]
        rolled.append(
            MeteredLedgerEvent(
                event_id=f"rollup-{local_date}-{digest}",
                timestamp=latest_ts,
                account_id=account_id,
                provider=provider,
                model=model,
                usage=usage,
                estimated_cost=est_cost if has_cost else None,
                cache_saved_cost=saved_cost if has_saved else None,
                currency=currency,
                pricing_rule_id=group[-1].pricing_rule_id,
                status_code=200,
                latency_ms=0,
                source=source,
                host=host or None,
            )
        )
    return rolled
