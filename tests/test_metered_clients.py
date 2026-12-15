from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from token_plan_monitor.core.models import (
    AuthenticationError,
    ConfigurationError,
    Credentials,
    ParseError,
    ProviderError,
    TransientProviderError,
)
from token_plan_monitor.metered.clients import create_metered_client
from token_plan_monitor.metered.models import MeteredAccountConfig
from token_plan_monitor.metered.providers import validate_upstream_url


class _FakeResponse:
    def __init__(self, status_code: int, payload: object, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[dict] = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return self.handler(kwargs)

    def close(self) -> None:
        pass


def test_ssrf_url_validation():
    assert validate_upstream_url("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    for bad in (
        "http://api.openai.com/v1",
        "https://127.0.0.1:8080/v1",
        "https://10.0.0.1/v1",
        "https://169.254.169.254/latest",
        "https://localhost/v1",
        "https://user:pass@api.openai.com/v1",
    ):
        with pytest.raises(ConfigurationError):
            validate_upstream_url(bad)


def test_deepseek_client_balance_and_auth_error():
    cfg = MeteredAccountConfig(account_id="ds", provider="deepseek", label="DeepSeek", currency="CNY")
    sess = _FakeSession(
        lambda kw: _FakeResponse(
            200,
            {
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "28.50",
                        "granted_balance": "10.00",
                        "topped_up_balance": "18.50",
                    },
                    {"currency": "USD", "total_balance": "2.00"},
                ],
            },
        )
    )
    client = create_metered_client(cfg, api_key="sk-ds-1", session=sess, clock=lambda: datetime(2026, 12, 1, tzinfo=UTC))
    bal = client.fetch_balance()
    assert bal.currency == "CNY"
    assert bal.total_available == Decimal("28.50")
    assert bal.cash_balance == Decimal("18.50")
    assert bal.granted_balance == Decimal("10.00")
    assert len(bal.points) == 2
    assert sess.calls[0]["allow_redirects"] is False

    bad_sess = _FakeSession(lambda kw: _FakeResponse(401, {"error": {"message": "invalid key"}}))
    bad_client = create_metered_client(cfg, api_key="bad", session=bad_sess)
    with pytest.raises(AuthenticationError):
        bad_client.fetch_balance()


def test_mimo_client_balance_and_31day_chunked_daily_bills():
    cfg = MeteredAccountConfig(account_id="mm", provider="xiaomi_mimo", label="MiMo", currency="CNY")
    seen_ranges: list[tuple[str, str]] = []

    def handle(kw):
        url = kw["url"]
        if url.endswith("/balance"):
            return _FakeResponse(
                200,
                {
                    "data": {
                        "currency": "CNY",
                        "total_available": "150.00",
                        "cash_balance": "100.00",
                        "granted_balance": "30.00",
                        "credit_balance": "20.00",
                        "points": "8800",
                    }
                },
            )
        p = kw["params"]
        seen_ranges.append((p["start_date"], p["end_date"]))
        return _FakeResponse(
            200,
            {
                "data": {
                    "items": [
                        {
                            "date": p["start_date"],
                            "model": "mimo-v2.6-pro",
                            "actual_amount": "3.20",
                            "original_amount": "4.00",
                            "discount_amount": "0.50",
                            "grant_amount": "0.30",
                            "input_tokens": 50000,
                            "output_tokens": 12000,
                            "cached_tokens": 20000,
                            "requests": 15,
                        }
                    ]
                }
            },
        )

    client = create_metered_client(cfg, api_key="sk-mm", session=_FakeSession(handle), clock=lambda: datetime(2026, 12, 1, tzinfo=UTC))
    bal = client.fetch_balance()
    assert bal.total_available == Decimal("150.00")
    assert any(p.label == "平台积分" and p.remaining == Decimal("8800") for p in bal.points)

    bills = client.fetch_daily_bills(date(2026, 10, 1), date(2026, 11, 10))
    assert len(seen_ranges) == 2
    assert seen_ranges[0] == ("2026-10-01", "2026-10-31")
    assert seen_ranges[1] == ("2026-11-01", "2026-11-10")
    assert len(bills) == 2
    assert bills[0].actual_cost == Decimal("3.20")
    assert bills[0].grant_offset == Decimal("0.30")
    assert bills[0].usage.cache_read_tokens == 20000


def test_bailian_and_volcengine_metered_clients():
    creds = Credentials("AK123", "SK456")

    def bailian_handle(kw):
        action = kw["headers"]["x-acs-action"]
        if action == "QueryAccountBalance":
            return _FakeResponse(
                200,
                {
                    "Success": True,
                    "Data": {
                        "Currency": "CNY",
                        "AvailableAmount": "1,234.56",
                        "AvailableCashAmount": "1,000.00",
                        "CreditAmount": "234.56",
                    },
                },
            )
        return _FakeResponse(
            200,
            {
                "Success": True,
                "Data": {
                    "Items": [
                        {
                            "ProductCode": "bailian",
                            "BillingDate": "2026-12-01",
                            "InstanceConfig": "qwen3.8-max",
                            "PretaxAmount": "5.40",
                            "Currency": "CNY",
                        },
                        {
                            "ProductCode": "ecs",
                            "BillingDate": "2026-12-01",
                            "PretaxAmount": "99.00",
                        },
                    ]
                },
            },
        )

    b_cfg = MeteredAccountConfig(account_id="bl", provider="bailian_metered", label="百炼", currency="CNY")
    b_client = create_metered_client(b_cfg, credentials=creds, session=_FakeSession(bailian_handle), clock=lambda: datetime(2026, 12, 1, tzinfo=UTC))
    b_bal = b_client.fetch_balance()
    assert b_bal.total_available == Decimal("1234.56")
    b_bills = b_client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert len(b_bills) == 1
    assert b_bills[0].actual_cost == Decimal("5.40")

    def volc_handle(kw):
        if "Action=QueryBalanceAcct" in kw["url"]:
            return _FakeResponse(
                200,
                {
                    "Result": {
                        "Currency": "CNY",
                        "AvailableBalance": "88.00",
                        "CashBalance": "60.00",
                        "CouponAmount": "28.00",
                    }
                },
            )
        return _FakeResponse(
            200,
            {
                "Result": {
                    "List": [
                        {
                            "Product": "方舟大模型",
                            "ExpenseDate": "2026-12-01",
                            "ModelName": "doubao-seed-1-6",
                            "PayableAmount": "2.15",
                            "Currency": "CNY",
                        }
                    ]
                }
            },
        )

    v_cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="火山", currency="CNY")
    v_client = create_metered_client(v_cfg, credentials=creds, session=_FakeSession(volc_handle), clock=lambda: datetime(2026, 12, 1, tzinfo=UTC))
    v_bal = v_client.fetch_balance()
    assert v_bal.total_available == Decimal("88.00")
    assert v_bal.granted_balance == Decimal("28.00")
    v_bills = v_client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert len(v_bills) == 1
    assert v_bills[0].actual_cost == Decimal("2.15")


def test_bailian_and_volcengine_pagination_truncation_flag(monkeypatch):
    import token_plan_monitor.metered.clients.bailian_metered as bl_mod
    import token_plan_monitor.metered.clients.volcengine_metered as vc_mod

    creds = Credentials("AK123", "SK456")
    monkeypatch.setattr(bl_mod, "MAX_BILL_PAGES", 2)
    monkeypatch.setattr(vc_mod, "MAX_BILL_PAGES", 2)

    b_cfg = MeteredAccountConfig(account_id="bl", provider="bailian_metered", label="百炼", currency="CNY")
    b_sess = _FakeSession(
        lambda kw: _FakeResponse(
            200,
            {
                "Success": True,
                "Data": {
                    "Items": [{"ProductCode": "bailian", "BillingDate": "2026-12-01", "PretaxAmount": "1.00"}],
                    "NextToken": "still-more",
                },
            },
        )
    )
    b_client = create_metered_client(b_cfg, credentials=creds, session=b_sess)
    b_client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert b_client.last_bills_truncated is True

    v_cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="火山", currency="CNY")
    full_page = [{"Product": "方舟大模型", "ExpenseDate": "2026-12-01", "PayableAmount": "0.10"} for _ in range(100)]
    v_sess = _FakeSession(lambda kw: _FakeResponse(200, {"Result": {"List": full_page}}))
    v_client = create_metered_client(v_cfg, credentials=creds, session=v_sess)
    v_client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert v_client.last_bills_truncated is True


def _volcengine_client(handler):
    from token_plan_monitor.metered.clients.volcengine_metered import VolcengineMeteredClient

    cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="火山", currency="CNY")
    return VolcengineMeteredClient(
        cfg,
        Credentials("AK123", "SK456"),
        session=_FakeSession(handler),
        clock=lambda: datetime(2026, 12, 1, tzinfo=UTC),
    )


def _volcengine_error_body(code: str, *, retry_after=None) -> dict:
    err: dict = {"Code": code, "Message": "business failure"}
    if retry_after is not None:
        err["RetryAfter"] = retry_after
    return {"ResponseMetadata": {"Error": err}}


@pytest.mark.parametrize(
    ("status", "code", "headers", "body_retry", "expected_retry"),
    [
        (200, "Throttling", {"Retry-After": "7"}, None, 7.0),
        (200, "Throttling.User", None, "3", 3.0),
        (200, "InternalError", None, 5, 5.0),
        (200, "ServiceUnavailable.Api", {"Retry-After": "4"}, None, 4.0),
        (429, "Throttling", {"Retry-After": "12"}, None, 12.0),
        (503, "InternalError", None, None, None),
    ],
)
def test_volcengine_allowlisted_transient_errors_carry_retry_after(
    status, code, headers, body_retry, expected_retry
):
    body = _volcengine_error_body(code, retry_after=body_retry)
    client = _volcengine_client(lambda _kw: _FakeResponse(status, body, headers=headers))
    with pytest.raises(TransientProviderError) as exc:
        client.fetch_balance()
    assert exc.value.retry_after == expected_retry
    assert code in exc.value.message


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (200, "InvalidParameter"),
        (200, "InvalidParameter.Action"),
        (200, "InvalidAccessKeyId.NotFound"),
        (200, "SomeBrandNewCode"),
        # A non-allowlisted business code fails closed even when the HTTP
        # status itself is on the transient allowlist.
        (500, "InvalidParameter"),
        (503, "SomeBrandNewCode"),
    ],
)
def test_volcengine_non_allowlisted_business_errors_fail_closed(status, code):
    body = _volcengine_error_body(code)
    client = _volcengine_client(lambda _kw: _FakeResponse(status, body))
    with pytest.raises(ProviderError) as exc:
        client.fetch_balance()
    assert not isinstance(exc.value, TransientProviderError)
    assert code in exc.value.message


@pytest.mark.parametrize("code", ["AuthFailure", "AccessDenied", "SignatureFailure", "Forbidden"])
def test_volcengine_existing_auth_codes_stay_authentication_errors(code):
    body = _volcengine_error_body(code)
    client = _volcengine_client(lambda _kw: _FakeResponse(200, body))
    with pytest.raises(AuthenticationError) as exc:
        client.fetch_balance()
    assert code in exc.value.message


def test_volcengine_http_status_allowlist_fails_closed():
    ok_body = {"ResponseMetadata": {"RequestId": "req-1"}}

    transient = _volcengine_client(lambda _kw: _FakeResponse(503, ok_body, headers={"Retry-After": "9"}))
    with pytest.raises(TransientProviderError) as exc:
        transient.fetch_balance()
    assert exc.value.retry_after == 9.0

    # 501 is >= 500 but not on the allowlist and carries no retryable code:
    # it must stay a permanent ProviderError instead of triggering retries.
    permanent = _volcengine_client(lambda _kw: _FakeResponse(501, ok_body))
    with pytest.raises(ProviderError) as exc:
        permanent.fetch_balance()
    assert not isinstance(exc.value, TransientProviderError)
    assert "501" in exc.value.message


def test_volcengine_mid_sequence_empty_page_continues_until_total_page():
    import json

    pages = {
        0: [
            {
                "Product": "方舟大模型",
                "ExpenseDate": "2026-12-01",
                "ModelName": "doubao-a",
                "PayableAmount": "1.00",
                "Currency": "CNY",
            }
        ],
        100: [],
        200: [
            {
                "Product": "方舟大模型",
                "ExpenseDate": "2026-12-02",
                "ModelName": "doubao-b",
                "PayableAmount": "2.00",
                "Currency": "CNY",
            }
        ],
    }
    seen_offsets: list[int] = []

    def handler(kw):
        payload = json.loads(kw["data"].decode("utf-8"))
        offset = payload["Offset"]
        seen_offsets.append(offset)
        return _FakeResponse(200, {"Result": {"List": pages.get(offset, []), "TotalPage": 3}})

    client = _volcengine_client(handler)
    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 2))

    assert seen_offsets == [0, 100, 200]
    assert client.last_bills_truncated is False
    assert [(bill.date, str(bill.actual_cost)) for bill in bills] == [
        ("2026-12-01", "1.00"),
        ("2026-12-02", "2.00"),
    ]


def test_volcengine_pagination_metadata_prefers_explicit_signals():
    from token_plan_monitor.metered.clients.volcengine_metered import _result_has_more

    assert _result_has_more({"HasNext": True}, 0, 0, 100) is True
    assert _result_has_more({"HasNext": False}, 0, 100, 100) is False
    assert _result_has_more({"TotalPage": 3}, 100, 0, 100) is True
    assert _result_has_more({"TotalPage": 2}, 100, 0, 100) is False
    assert _result_has_more({"TotalCount": 250}, 100, 0, 100) is True
    assert _result_has_more({"TotalCount": 250}, 200, 50, 100) is False
    assert _result_has_more({}, 0, 100, 100) is True
    assert _result_has_more({}, 0, 1, 100) is False


def test_generic_openai_test_connection_ssrf_dns_and_no_proxy(monkeypatch):
    import socket

    from token_plan_monitor.core.models import ConfigurationError
    from token_plan_monitor.metered.clients.generic_openai import GenericOpenAIMeteredClient
    from token_plan_monitor.metered.providers import validate_resolved_host

    cfg = MeteredAccountConfig(
        account_id="compat",
        provider="openai_compatible",
        label="Compat",
        base_url="https://internal-rebind.example.com/v1",
    )
    client = GenericOpenAIMeteredClient(cfg, api_key="sk-test", session=_FakeSession(lambda _kw: _FakeResponse(200, {})))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)
    with pytest.raises(ConfigurationError):
        client.test_connection()

    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy:8080")
    monkeypatch.setenv("NO_PROXY", "internal-rebind.example.com")
    with pytest.raises(ConfigurationError):
        validate_resolved_host("internal-rebind.example.com")

    from token_plan_monitor.metered.providers import validate_upstream_url

    with pytest.raises(ConfigurationError):
        validate_upstream_url("https://100.64.0.1/v1")


def test_volcengine_and_bailian_omit_server_product_filter(monkeypatch):
    from datetime import date

    from token_plan_monitor.core.models import Credentials
    from token_plan_monitor.metered.clients.bailian_metered import BailianMeteredClient
    from token_plan_monitor.metered.clients.volcengine_metered import VolcengineMeteredClient
    from token_plan_monitor.metered.models import METERED_PROVIDER_BAILIAN, METERED_PROVIDER_VOLCENGINE

    creds = Credentials(access_key_id="ak", secret_access_key="sk")
    volc_calls: list[dict] = []
    volc = VolcengineMeteredClient(
        MeteredAccountConfig(account_id="v1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc"),
        creds,
    )
    monkeypatch.setattr(
        volc,
        "_call_billing",
        lambda action, body: volc_calls.append(body)
        or {
            "Result": {
                "List": [
                    {
                        "Product": "方舟大模型",
                        "ProductCode": "ark",
                        "ExpenseDate": "2026-12-01",
                        "PayableAmount": "1.25",
                        "Currency": "CNY",
                    },
                    {
                        "Product": "ECS",
                        "ProductCode": "ecs",
                        "ExpenseDate": "2026-12-01",
                        "PayableAmount": "9.00",
                        "Currency": "CNY",
                    },
                ]
            }
        },
    )
    v_bills = volc.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert "Product" not in volc_calls[0]
    assert len(v_bills) == 1 and str(v_bills[0].actual_cost) == "1.25"

    bailian_calls: list[dict] = []
    bailian = BailianMeteredClient(
        MeteredAccountConfig(account_id="b1", provider=METERED_PROVIDER_BAILIAN, label="Bailian"),
        creds,
    )
    monkeypatch.setattr(
        bailian,
        "_call_bss",
        lambda action, params: bailian_calls.append(params)
        or {
            "Data": {
                "Items": [
                    {
                        "ProductCode": "sfm_bailian",
                        "BillingDate": "2026-12-01",
                        "PretaxAmount": "2.50",
                        "Currency": "CNY",
                    },
                    {
                        "ProductCode": "oss",
                        "BillingDate": "2026-12-01",
                        "PretaxAmount": "5.00",
                        "Currency": "CNY",
                    },
                ]
            }
        },
    )
    b_bills = bailian.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert "ProductCode" not in bailian_calls[0]
    assert len(b_bills) == 1 and str(b_bills[0].actual_cost) == "2.50"


def test_mimo_pagination_cursor_loop_empty_rows_and_null_input_tokens(monkeypatch):
    from datetime import date

    from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient, _mimo_next_page, _parse_mimo_daily_rows

    assert _mimo_next_page({"next_cursor": "c2", "has_more": True}, 1) == ("c2", True)
    assert _mimo_next_page({"has_more": True}, 1) == ("", True)

    rows = _parse_mimo_daily_rows(
        {"items": [{"date": "2026-12-01", "input_tokens": None, "prompt_tokens": 100, "cached_tokens": 20, "actual_amount": "0.5"}]},
        "m1",
    )
    assert len(rows) == 1
    assert rows[0].usage.input_tokens == 80
    assert rows[0].usage.cache_read_tokens == 20

    client = XiaomiMiMoClient(
        MeteredAccountConfig(account_id="m1", provider="xiaomi_mimo", label="MiMo"),
        "sk-test",
    )
    # Repeated cursor terminates cleanly without infinite loop
    calls = 0

    def fake_req(_method, _url, **_kw):
        nonlocal calls
        calls += 1
        return {
            "data": {
                "items": [{"date": "2026-12-01", "actual_amount": "0.1"}],
                "next_cursor": "same-cursor",
                "has_more": True,
            }
        }

    monkeypatch.setattr(client, "_request_json", fake_req)
    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert calls == 2
    # The repeated cursor returns the same row twice, but it is deduped by the
    # bill fingerprint now instead of being double-counted.
    assert len(bills) == 1
    assert client.last_bills_truncated is False


def test_mimo_cursor_overlapping_page_keeps_later_new_rows(monkeypatch):
    from datetime import date

    from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient

    client = XiaomiMiMoClient(
        MeteredAccountConfig(account_id="m1", provider="xiaomi_mimo", label="MiMo"),
        "sk-test",
    )
    row_a = {"date": "2026-12-01", "model": "mimo-a", "actual_amount": "0.1"}
    row_b = {"date": "2026-12-02", "model": "mimo-b", "actual_amount": "0.2"}
    calls = 0

    def fake_req(_method, _url, **kw):
        nonlocal calls
        calls += 1
        cursor = (kw.get("params") or {}).get("cursor")
        if cursor is None:
            return {"data": {"items": [row_a], "next_cursor": "c2", "has_more": True}}
        if cursor == "c2":
            # Whole page repeats page 1 but advertises a fresh cursor.
            return {"data": {"items": [row_a], "next_cursor": "c3", "has_more": True}}
        # Page 3 repeats page 1 again and adds a genuinely new row.
        return {"data": {"items": [row_a, row_b], "has_more": False}}

    monkeypatch.setattr(client, "_request_json", fake_req)
    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 2))
    assert calls == 3
    assert [b.date for b in bills] == ["2026-12-01", "2026-12-02"]
    assert [str(b.actual_cost) for b in bills] == ["0.1", "0.2"]
    assert client.last_bills_truncated is False


def test_mimo_fingerprint_dedupes_decimal_representation_variants(monkeypatch):
    from datetime import date

    from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient

    client = XiaomiMiMoClient(
        MeteredAccountConfig(account_id="m1", provider="xiaomi_mimo", label="MiMo"),
        "sk-test",
    )
    calls = 0

    def fake_req(_method, _url, **_kw):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {
                "data": {
                    "items": [
                        {
                            "date": "2026-12-01",
                            "model": "mimo-a",
                            "actual_amount": "0.5",
                            "original_amount": "1.0",
                        }
                    ],
                    "next_cursor": "c2",
                    "has_more": True,
                }
            }
        # Same logical bill on the next page, but with different trailing
        # zeros in the serialized amounts (0.50 vs 0.5, 1.00 vs 1.0).
        return {
            "data": {
                "items": [
                    {
                        "date": "2026-12-01",
                        "model": "mimo-a",
                        "actual_amount": "0.50",
                        "original_amount": "1.00",
                    }
                ],
                "has_more": False,
            }
        }

    monkeypatch.setattr(client, "_request_json", fake_req)
    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert len(bills) == 1
    assert client.last_bills_truncated is False


def test_mimo_cursor_rollback_terminates_without_double_billing(monkeypatch):
    from datetime import date

    from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient

    client = XiaomiMiMoClient(
        MeteredAccountConfig(account_id="m1", provider="xiaomi_mimo", label="MiMo"),
        "sk-test",
    )
    row = {"date": "2026-12-01", "model": "mimo-a", "actual_amount": "0.1"}
    calls = 0

    def fake_req(_method, _url, **kw):
        nonlocal calls
        calls += 1
        # Both pages point at the same cursor, and page 2 repeats page 1.
        return {"data": {"items": [row], "next_cursor": "c1", "has_more": True}}

    monkeypatch.setattr(client, "_request_json", fake_req)
    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert calls == 2
    assert len(bills) == 1
    assert str(bills[0].actual_cost) == "0.1"
    assert client.last_bills_truncated is False


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"items": [42]}, "第 1 行结构无效"),
        ({"items": [{"date": "not-a-date"}]}, "第 1 行日期无效"),
        ({"items": [{"date": "2026-12-01", "actual_amount": "not-a-num"}]}, "第 1 行数值无效"),
        ({"items": [{"date": "2026-12-01"}, {"date": "2026-12-02", "original_amount": "bad"}]}, "第 2 行数值无效"),
    ],
)
def test_parse_mimo_daily_rows_fails_closed_on_bad_rows(body, message):
    from token_plan_monitor.metered.clients.mimo import _parse_mimo_daily_rows

    with pytest.raises(ParseError, match=message):
        _parse_mimo_daily_rows(body, "m1")


def test_parse_mimo_daily_rows_accepts_null_optional_fields():
    from token_plan_monitor.metered.clients.mimo import _parse_mimo_daily_rows

    rows = _parse_mimo_daily_rows(
        {
            "items": [
                {
                    "date": "2026-12-01",
                    "actual_amount": "0.5",
                    "original_amount": None,
                    "discount_amount": None,
                    "gift_amount": None,
                    "input_tokens": None,
                    "output_tokens": None,
                }
            ]
        },
        "m1",
    )
    assert len(rows) == 1
    assert rows[0].actual_cost == Decimal("0.5")
    assert rows[0].original_cost is None
    assert rows[0].usage.input_tokens == 0


def test_mimo_client_official_balance_infos_and_daily_bill_fields():
    cfg = MeteredAccountConfig(account_id="mm-off", provider="xiaomi_mimo", label="MiMo Official", currency="CNY")

    def handle(kw):
        url = kw["url"]
        if url.endswith("/balance"):
            return _FakeResponse(
                200,
                {
                    "object": "balance",
                    "is_available": True,
                    "balance_infos": [
                        {
                            "currency": "USD",
                            "cash_balance": "10.00",
                            "gift_balance": "0.00",
                            "frozen_balance": "0.00",
                            "credit_limit": "0.00",
                            "credit_available": "0.00",
                            "total_available": "10.00",
                        },
                        {
                            "currency": "CNY",
                            "cash_balance": "100.50",
                            "gift_balance": "20.00",
                            "frozen_balance": "5.00",
                            "credit_limit": "500.00",
                            "credit_available": "380.00",
                            "total_available": "500.50",
                        },
                    ],
                },
            )
        return _FakeResponse(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "date": "2026-12-01",
                        "currency": "CNY",
                        "original_amount": "12.00",
                        "discount_amount": "2.00",
                        "gift_amount": "1.50",
                        "final_paid_amount": "8.50",
                    }
                ],
            },
        )

    client = create_metered_client(
        cfg,
        api_key="sk-mm",
        session=_FakeSession(handle),
        clock=lambda: datetime(2026, 12, 1, tzinfo=UTC),
    )
    bal = client.fetch_balance()
    assert bal.currency == "CNY"
    assert bal.total_available == Decimal("500.50")
    assert bal.cash_balance == Decimal("100.50")
    assert bal.granted_balance == Decimal("20.00")
    assert bal.credit_balance == Decimal("380.00")
    assert bal.frozen_balance == Decimal("5.00")
    assert bal.is_available is True
    assert any(p.label == "赠金余额" and p.remaining == Decimal("20.00") for p in bal.points)
    assert any(p.label == "授信额度" and p.remaining == Decimal("380.00") for p in bal.points)
    assert any(p.label == "USD 余额" and p.remaining == Decimal("10.00") for p in bal.points)

    bills = client.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert len(bills) == 1
    assert bills[0].actual_cost == Decimal("8.50")
    assert bills[0].original_cost == Decimal("12.00")
    assert bills[0].discount_cost == Decimal("2.00")
    assert bills[0].grant_offset == Decimal("1.50")


def test_mimo_client_empty_balance_infos_raises_parse_error():
    cfg = MeteredAccountConfig(account_id="mm-empty", provider="xiaomi_mimo", label="MiMo", currency="CNY")
    client = create_metered_client(
        cfg,
        api_key="sk-mm",
        session=_FakeSession(lambda _kw: _FakeResponse(200, {"object": "balance", "balance_infos": []})),
    )
    with pytest.raises(ParseError):
        client.fetch_balance()

    empty_client = create_metered_client(
        cfg,
        api_key="sk-mm",
        session=_FakeSession(lambda _kw: _FakeResponse(200, {})),
    )
    with pytest.raises(ParseError):
        empty_client.fetch_balance()

    bad_num_client = create_metered_client(
        cfg,
        api_key="sk-mm",
        session=_FakeSession(lambda _kw: _FakeResponse(200, {"balance_infos": [{"currency": "CNY", "total_available": "not-a-num"}]})),
    )
    with pytest.raises(ParseError):
        bad_num_client.fetch_balance()

    from token_plan_monitor.metered.clients.mimo import _mimo_next_page
    assert _mimo_next_page({"next_cursor": "c2", "has_more": False}, 1) == ("", False)
