"""Volcengine Ark control-plane OpenAPI model catalog fetching."""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import requests

from .model_catalog_http import (
    MAX_CATALOG_BYTES,
    ModelCatalogError,
    _decode_json_payload,
    _extract_payload_error,
    _http_status_error,
    _read_bounded_bytes,
    _resolve_proxies_for_url,
    _sanitize_error_snippet,
    _strip_endpoint_suffixes,
    is_chat_model,
)
from .models import MODEL_ID_PATTERN, REGION_PATTERN, QueryError

_VOLC_AUTH_ERROR_MARKERS = (
    "auth", "signature", "accessdenied", "denied", "unauthorized",
    "forbidden", "credential", "invalidaccesskey", "token",
)


def _is_volc_auth_error(code: str) -> bool:
    lowered = (code or "").lower()
    return bool(lowered and any(marker in lowered for marker in _VOLC_AUTH_ERROR_MARKERS))


def volcengine_plan_catalog_action(base_url: str) -> tuple[str, str] | None:
    """Return ``(OpenAPI action, host_region)`` for Volcengine Plan URLs, else None."""
    try:
        parsed = urlsplit((base_url or "").strip())
    except ValueError:
        return None
    if parsed.scheme != "https":
        return None
    host = (parsed.hostname or "").lower()
    if not (host.endswith(".volces.com") and host.startswith("ark.")):
        return None
    parts = host.split(".")
    host_region = (
        parts[1]
        if (
            len(parts) == 4
            and parts[0] == "ark"
            and parts[2] == "volces"
            and parts[3] == "com"
            and REGION_PATTERN.fullmatch(parts[1]) is not None
        )
        else ""
    )
    path = _strip_endpoint_suffixes(parsed.path.rstrip("/"))
    if path in ("/api/plan", "/api/plan/v3", "/api/plan/v3/models"):
        return ("ListArkAgentPlanModel", host_region)
    if path in ("/api/coding", "/api/coding/v3", "/api/coding/v3/models"):
        return ("ListArkCodingPlanModel", host_region)
    return None


def _extract_volcengine_openapi_error(payload: Mapping[str, Any]) -> tuple[str, str] | None:
    metadata = payload.get("ResponseMetadata")
    err = metadata.get("Error") if isinstance(metadata, Mapping) else None
    if err is None:
        err = payload.get("Error")
    if not isinstance(err, Mapping):
        return None
    code = _sanitize_error_snippet(err.get("Code"), limit=80) if isinstance(err.get("Code"), str) else ""
    message = _sanitize_error_snippet(err.get("Message"), limit=120) if isinstance(err.get("Message"), str) else ""
    if not code and not message:
        return None
    return code, message


def parse_volcengine_plan_model_ids(
    payload: Any,
    *,
    include_auto_alias: bool = True,
) -> tuple[str, ...]:
    """Extract chat model IDs from a Volcengine ``ListArk*PlanModel`` OpenAPI response."""
    if not isinstance(payload, dict):
        raise ModelCatalogError("火山方舟套餐模型响应不是 JSON 对象")
    openapi_err = _extract_volcengine_openapi_error(payload)
    if openapi_err is not None:
        code, message = openapi_err
        detail = f"{code}: {message}" if code and message else (code or message)
        if _is_volc_auth_error(code):
            raise ModelCatalogError(f"火山方舟 AK/SK 鉴权失败，请检查「账号」页凭据：{detail}")
        raise ModelCatalogError(f"火山方舟 OpenAPI 错误：{detail}")
    result = payload.get("Result", payload)
    if not isinstance(result, dict):
        raise ModelCatalogError("火山方舟套餐模型响应缺少 Result 对象")
    datas = result.get("Datas")
    if not isinstance(datas, list):
        raise ModelCatalogError("火山方舟套餐模型响应缺少 Datas 数组")
    seen: set[str] = set()
    ids: list[str] = []
    for item in datas:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("ModelID")
        if not isinstance(raw_id, str):
            raw_id = item.get("model_id")
        if not isinstance(raw_id, str):
            raw_id = item.get("id")
        if not isinstance(raw_id, str):
            continue
        model_id = raw_id.strip()
        if not model_id or MODEL_ID_PATTERN.fullmatch(model_id) is None:
            continue
        if not is_chat_model(model_id, item) or model_id in seen:
            continue
        seen.add(model_id)
        ids.append(model_id)
    if not ids:
        raise ModelCatalogError("模型列表为空")
    if include_auto_alias and "ark-code-latest" not in seen:
        ids.insert(0, "ark-code-latest")
    return tuple(ids)


def fetch_volcengine_plan_model_ids(
    action: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "cn-beijing",
    session: Any = None,
    timeout: float = 15,
    *,
    body: bytes = b"{}",
) -> tuple[str, ...]:
    """Query Volcengine Ark Plan models via control-plane OpenAPI (VolcSignatureV4)."""
    from ..providers.volcengine_signer import OPENAPI_HOST, sign_request

    ak = (access_key_id or "").strip()
    sk = (secret_access_key or "").strip()
    if not ak or not sk:
        raise ModelCatalogError("需使用火山方舟 AK/SK 查询套餐模型，请先在「账号」页配置")
    clean_region = (region or "").strip() or "cn-beijing"
    if (
        any(ord(ch) < 33 or ord(ch) > 126 for ch in ak)
        or any(ord(ch) < 33 or ord(ch) > 126 for ch in clean_region)
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in sk)
    ):
        raise ModelCatalogError("火山方舟 AK/SK 或 Region 包含非法或非 ASCII 字符，请检查「账号」页凭据")
    try:
        signed = sign_request(ak, sk, action, clean_region, body=body)
    except QueryError as exc:
        raise ModelCatalogError(exc.message) from exc
    if not signed.url.startswith(f"https://{OPENAPI_HOST}/"):
        raise ModelCatalogError("拒绝访问非官方火山方舟 OpenAPI 地址")

    owned_session = session is None
    http = session if session is not None else requests.Session()
    if owned_session:
        http.verify = True
        http.trust_env = False
    is_real_session = isinstance(http, requests.Session)
    timeout_val = float(timeout) if isinstance(timeout, (int, float)) else 15.0
    effective_timeout: Any = (min(5.0, timeout_val), timeout_val) if is_real_session else timeout
    deadline = time.monotonic() + max(timeout_val, 15.0)
    try:
        response = None
        try:
            post_kwargs: dict[str, Any] = {
                "headers": signed.headers,
                "data": signed.body,
                "timeout": effective_timeout,
                "allow_redirects": False,
            }
            if is_real_session:
                post_kwargs["stream"] = True
            if owned_session:
                proxies = _resolve_proxies_for_url(signed.url)
                if proxies is not None:
                    post_kwargs["proxies"] = proxies
            response = http.post(signed.url, **post_kwargs)
            if response.status_code != 200:
                code = ""
                message = ""
                detail = ""
                err_payload: Any = None
                try:
                    if callable(getattr(response, "iter_content", None)):
                        raw_err = _read_bounded_bytes(
                            response, max_bytes=8192, deadline=deadline, truncate_on_limit=True
                        )
                        if raw_err:
                            err_payload = json.loads(raw_err.decode("utf-8-sig"))
                    elif callable(getattr(response, "json", None)):
                        err_payload = response.json()
                except Exception:
                    err_payload = None
                if isinstance(err_payload, Mapping):
                    openapi_err = _extract_volcengine_openapi_error(err_payload)
                    if openapi_err is not None:
                        code, message = openapi_err
                        detail = f"{code}: {message}" if code and message else (code or message)
                    else:
                        detail = _extract_payload_error(err_payload)
                if response.status_code in (401, 403) or _is_volc_auth_error(code):
                    suffix = f"：{detail}" if detail else ""
                    raise ModelCatalogError(
                        f"火山方舟 AK/SK 鉴权失败（HTTP {response.status_code}），请检查「账号」页凭据{suffix}"
                    )
                if detail:
                    raise ModelCatalogError(f"火山方舟 OpenAPI 错误（HTTP {response.status_code}）：{detail}")
                if 300 <= response.status_code < 400:
                    raise ModelCatalogError(
                        f"火山方舟 OpenAPI 触发重定向（HTTP {response.status_code}），已拒绝转发凭据"
                    )
                raise _http_status_error(response.status_code, "")
            if callable(getattr(response, "iter_content", None)):
                raw_bytes = _read_bounded_bytes(
                    response, max_bytes=MAX_CATALOG_BYTES, deadline=deadline
                )
                payload = _decode_json_payload(response, raw_bytes)
            else:
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ModelCatalogError("模型列表响应不是有效 JSON") from exc
        except UnicodeEncodeError as exc:
            raise ModelCatalogError("火山方舟 AK/SK 或 Region 包含非 ASCII 字符，请检查「账号」页凭据") from exc
        except requests.Timeout as exc:
            raise ModelCatalogError("获取模型列表超时，请检查网络或代理设置") from exc
        except requests.exceptions.SSLError as exc:
            raise ModelCatalogError("TLS/SSL 证书校验失败，请检查网络或代理设置") from exc
        except requests.exceptions.ProxyError as exc:
            raise ModelCatalogError("系统代理连接失败，请检查代理设置") from exc
        except requests.RequestException as exc:
            raise ModelCatalogError("无法连接模型列表接口") from exc
        finally:
            if response is not None and callable(getattr(response, "close", None)):
                response.close()
    finally:
        if owned_session:
            http.close()

    return parse_volcengine_plan_model_ids(payload)
