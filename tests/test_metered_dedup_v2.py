"""Regression tests for request-id event association, ±1 signature dedup, suppression scope."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from token_plan_monitor.metered.log_reader import (
    _parse_antigravity_line,
    _parse_claude_line,
    _parse_codex_line_with_state,
)
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.reconciler import (
    CN_BILLING_TZ,
    build_view_state,
    deduplicate_events,
    reconcile_account,
)

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)


def _ev(
    event_id: str,
    ts: datetime,
    *,
    source: str = "local_log",
    model: str = "claude-sonnet-4",
    usage: tuple[int, int, int, int] = (100, 50, 0, 0),
    request_id: str | None = None,
    account_id: str = "acct-1",
    provider: str = "openai_compatible",
    currency: str = "USD",
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=ts,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(*usage, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency=currency,
        source=source,
        request_id=request_id,
    )


# ---------------------------------------------------------------------------
# A3: request-id pass
# ---------------------------------------------------------------------------


def test_equal_request_id_dedupes_despite_wildly_different_token_counts():
    proxy = _ev(
        "px-rid",
        T0,
        source="local_proxy",
        usage=(5000, 900, 200, 10),
        request_id="req-shared-1",
    )
    log = _ev(
        "cl-rid",
        T0 + timedelta(seconds=45),
        usage=(1, 2, 0, 0),
        request_id="req-shared-1",
    )
    deduped = deduplicate_events([log, proxy])
    assert len(deduped) == 1
    assert deduped[0].event_id == "px-rid"
    assert deduped[0].source == "local_proxy"


def test_equal_request_id_outside_window_keeps_both():
    proxy = _ev("px-rid", T0, source="local_proxy", request_id="req-shared-2")
    log = _ev(
        "cl-rid",
        T0 + timedelta(seconds=601),
        request_id="req-shared-2",
    )
    deduped = deduplicate_events([proxy, log])
    assert [e.event_id for e in deduped] == ["px-rid", "cl-rid"]


# ---------------------------------------------------------------------------
# A3: tolerant signature fallback
# ---------------------------------------------------------------------------


def test_different_request_id_matches_on_tolerance_plus_minus_one_per_field():
    proxy = _ev(
        "px-near",
        T0,
        source="local_proxy",
        usage=(100, 50, 200, 10),
        request_id="rid-proxy",
    )
    log = _ev(
        "cl-near",
        T0 + timedelta(seconds=5),
        # +1 input, -1 output, +1 cache_read, -1 cache_write
        usage=(101, 49, 201, 9),
        request_id="rid-log",
    )
    deduped = deduplicate_events([proxy, log])
    assert [e.event_id for e in deduped] == ["px-near"]


@pytest.mark.parametrize("field_index", [0, 1, 2, 3])
def test_signature_off_by_two_anywhere_including_cache_keeps_both(field_index: int):
    proxy_usage = [100, 50, 200, 10]
    log_usage = list(proxy_usage)
    log_usage[field_index] += 2
    proxy = _ev("px-off", T0, source="local_proxy", usage=tuple(proxy_usage))
    log = _ev("cl-off", T0 + timedelta(seconds=5), usage=tuple(log_usage))
    deduped = deduplicate_events([proxy, log])
    assert [e.event_id for e in deduped] == ["px-off", "cl-off"]


def test_tolerant_signature_consumes_proxy_one_to_one():
    proxies = [
        _ev("px-a", T0, source="local_proxy"),
        _ev("px-b", T0 + timedelta(seconds=4), source="local_proxy"),
    ]
    logs = [
        _ev("cl-1", T0 + timedelta(seconds=1)),
        _ev("cl-2", T0 + timedelta(seconds=2)),
        _ev("cl-3", T0 + timedelta(seconds=3)),
    ]
    deduped = deduplicate_events([logs[2], proxies[1], logs[0], proxies[0], logs[1]])
    # Final ordering is timestamp-based: surviving log at 3s sorts before px-b at 4s.
    assert [e.event_id for e in deduped] == ["px-a", "cl-3", "px-b"]


def test_same_event_id_higher_token_log_wins_existing_semantics():
    partial = _ev("cl-dup", T0, usage=(100, 12, 0, 0))
    final = _ev("cl-dup", T0 + timedelta(seconds=1), usage=(100, 350, 0, 0))
    deduped = deduplicate_events([partial, final])
    assert len(deduped) == 1
    assert deduped[0].usage.output_tokens == 350


def test_legacy_events_without_request_id_still_dedupe_by_tolerance():
    proxy = _ev("px-legacy", T0, source="local_proxy", usage=(100, 50, 0, 0))
    log = _ev("cl-legacy", T0 + timedelta(seconds=10), usage=(101, 51, 0, 0))
    deduped = deduplicate_events([log, proxy])
    assert [e.event_id for e in deduped] == ["px-legacy"]


def test_mixed_unordered_batch_keeps_proxies_and_sorts_by_timestamp():
    events = [
        _ev("px-b", T0 + timedelta(seconds=100), source="local_proxy", usage=(7, 3, 0, 0)),
        _ev("log-extra", T0 + timedelta(seconds=500), usage=(10, 5, 0, 0)),
        _ev(
            "log-r1",
            T0 + timedelta(seconds=20),
            usage=(999, 999, 0, 0),
            request_id="r1",
        ),
        _ev(
            "px-a",
            T0,
            source="local_proxy",
            usage=(10, 5, 0, 0),
            request_id="r1",
        ),
        _ev("log-near", T0 + timedelta(seconds=101), usage=(8, 2, 0, 0)),
        _ev("log-far", T0 - timedelta(seconds=300), usage=(10, 5, 0, 0)),
    ]
    deduped = deduplicate_events(events)
    assert [e.event_id for e in deduped] == ["log-far", "px-a", "px-b", "log-extra"]
    assert [e.timestamp for e in deduped] == sorted(e.timestamp for e in deduped)


# ---------------------------------------------------------------------------
# A3: request_id model field and log-reader population
# ---------------------------------------------------------------------------


def test_request_id_field_roundtrips_and_legacy_lines_stay_loadable():
    ev = _ev("px-roundtrip", T0, source="local_proxy", request_id="  req-abc  ")
    assert ev.request_id == "req-abc"
    parsed = MeteredLedgerEvent.from_line(ev.to_line())
    assert parsed is not None and parsed.request_id == "req-abc"

    raw = json.loads(ev.to_line())
    del raw["rid"]
    legacy = MeteredLedgerEvent.from_line(json.dumps(raw))
    assert legacy is not None and legacy.request_id is None

    assert _ev("px-empty", T0, request_id="   ").request_id is None
    assert _ev("px-cap", T0, request_id="x" * 200).request_id == "x" * 128


def test_claude_log_keeps_raw_request_id_for_proxy_association():
    # The proxy stores the upstream response header verbatim, so the log side
    # must keep the raw requestId too — hashing it into the event_id scheme
    # would make proxy/log association impossible. event_id stays hash-based
    # so offset-reset re-parses still produce a stable id.
    line = json.dumps(
        {
            "requestId": "req-claude-raw",
            "timestamp": "2026-12-01T10:00:00Z",
            "message": {"model": "claude-sonnet-4", "usage": {"input_tokens": 100, "output_tokens": 50}},
        }
    )
    ev = _parse_claude_line(line, path=Path("session.jsonl"), offset_hint=0, overrides=())
    assert ev is not None
    assert ev.request_id == "req-claude-raw"
    assert ev.event_id == "cl-" + hashlib.sha256(b"req-claude-raw").hexdigest()[:16]

    no_id_line = json.dumps(
        {
            "timestamp": "2026-12-01T10:00:00Z",
            "message": {"model": "claude-sonnet-4", "usage": {"input_tokens": 100, "output_tokens": 50}},
        }
    )
    fallback = _parse_claude_line(no_id_line, path=Path("session.jsonl"), offset_hint=0, overrides=())
    assert fallback is not None and fallback.request_id is None


def test_codex_log_uses_explicit_id_only_and_antigravity_has_none():
    line = json.dumps(
        {
            "id": "resp-codex-1",
            "timestamp": "2026-12-01T10:00:00Z",
            "type": "event_msg",
            "payload": {
                "model": "gpt-5",
                "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 50}},
            },
        }
    )
    ev, _, _ = _parse_codex_line_with_state(line, path=Path("rollout.jsonl"), offset_hint=0, overrides=())
    assert ev is not None and ev.request_id == "resp-codex-1"

    no_id = json.dumps(
        {
            "timestamp": "2026-12-01T10:00:00Z",
            "type": "event_msg",
            "payload": {
                "model": "gpt-5",
                "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 50}},
            },
        }
    )
    ev2, _, _ = _parse_codex_line_with_state(no_id, path=Path("rollout.jsonl"), offset_hint=0, overrides=())
    assert ev2 is not None and ev2.request_id is None

    agy = json.dumps(
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": "2026-12-01T10:00:00Z",
            "model": "gemini-4",
            "input_tokens": 100,
            "output_tokens": 50,
        }
    )
    agy_ev = _parse_antigravity_line(agy, path=Path("transcript.jsonl"), conv_id="conv", offset_hint=0, overrides=())
    assert agy_ev is not None and agy_ev.request_id is None


# ---------------------------------------------------------------------------
# A6: official-bill suppression is scoped per account
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bill_currency", ["CNY", "USD"])
def test_other_account_bill_never_suppresses_enabled_account_estimate(bill_currency: str):
    now = T0
    billing_day = now.astimezone(CN_BILLING_TZ).strftime("%Y-%m-%d")
    cfg_a = MeteredAccountConfig(account_id="acct-a", provider="deepseek", label="A", currency="CNY")
    cfg_b = MeteredAccountConfig(
        account_id="acct-b",
        provider="bailian_metered",
        label="B",
        currency="CNY",
        enabled=False,
    )
    # Same model/day as A's estimate; B's bill must not leak into A's suppression.
    bill_b = OfficialDailyBill(
        date=billing_day,
        account_id="acct-b",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
        actual_cost=Decimal("5.00"),
        currency=bill_currency,
    )
    event_a = _ev(
        "cl-a",
        now,
        usage=(100, 50, 0, 0),
        account_id="acct-a",
        provider="deepseek",
        currency="CNY",
    )

    state_a = reconcile_account(cfg_a, balance=None, bills=[bill_b], events=[event_a], now=now)
    a_bucket = next(b for b in state_a.daily_buckets if b.date == billing_day)
    assert a_bucket.status == "estimated"
    assert a_bucket.estimated_cost == Decimal("0.01")
    assert a_bucket.primary_cost == Decimal("0.01")

    state_b = reconcile_account(
        cfg_b,
        balance=None,
        bills=[bill_b],
        events=(),
        status="disabled",
        now=now,
        already_deduped=True,
    )
    view = build_view_state([state_a, state_b], events=[event_a], bills=[bill_b], now=now)
    view_bucket = next(b for b in view.daily_buckets if b.account_id == "acct-a")
    assert view_bucket.status == "estimated"
    assert view_bucket.estimated_cost == Decimal("0.01")
    assert dict(view.totals_today) == {"CNY": Decimal("0.01")}

    # A different *enabled* account's bill still only contributes its own bucket.
    cfg_b_on = MeteredAccountConfig(account_id="acct-b", provider="bailian_metered", label="B", currency="CNY")
    state_b_on = reconcile_account(cfg_b_on, balance=None, bills=[bill_b], events=(), now=now)
    view_on = build_view_state([state_a, state_b_on], events=[event_a], bills=[bill_b], now=now)
    a_bucket_on = next(b for b in view_on.daily_buckets if b.account_id == "acct-a")
    b_bucket_on = next(b for b in view_on.daily_buckets if b.account_id == "acct-b")
    assert a_bucket_on.status == "estimated" and a_bucket_on.estimated_cost == Decimal("0.01")
    assert b_bucket_on.status == "official" and b_bucket_on.primary_cost == Decimal("5.00")
