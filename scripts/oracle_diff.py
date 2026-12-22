#!/usr/bin/env python3
"""Golden Oracle diff driver comparing frozen Python implementation vs Rust `tpm-oracle`.

Pure Python standard-library CLI. Directly imports frozen `src/token_plan_monitor/`
functions as the authoritative reference oracle and compares outputs field-for-field
and char-for-char against the compiled Release `tpm-oracle` binary.
"""
from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class _StubHttpResponse:
    """Minimal requests.Response-compatible duck object for pure HTTP classification."""

    def __init__(self, status_code: int, headers: dict[str, str], body_text: str) -> None:
        self.status_code = status_code
        self.headers = headers
        self._body_text = body_text

    def json(self) -> Any:
        return json.loads(self._body_text)


def _headers_dict(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        return {str(k): str(v) for k, v in raw}
    return {}


def _err_payload(exc: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "category": getattr(exc, "category", "query"),
        "retry_after": getattr(exc, "retry_after", None),
    }


# ---------------------------------------------------------------------------
# Suite 1: Providers & Request Signers (Python Oracle)
# ---------------------------------------------------------------------------


def _py_suite1(fixture: dict[str, Any]) -> dict[str, Any]:
    from token_plan_monitor.core.models import QueryError, Settings
    from token_plan_monitor.providers import aliyun_signer, volcengine_signer
    from token_plan_monitor.providers.antigravity import (
        AntigravityClient,
        LocalServerEndpoint,
        parse_csrf_and_ports_from_args,
    )
    from token_plan_monitor.providers.bailian import (
        BailianClient,
        _TokenExpired,
        parse_coding_plan_windows,
        parse_token_plan_windows,
        token_plan_spec_suffix,
        unwrap_console_payload,
        valid_coding_plan_instance,
    )
    from token_plan_monitor.providers.codex_parser import (
        extract_latest_rate_limits_from_jsonl_lines,
        parse_codex_rate_limits,
    )
    from token_plan_monitor.providers.mimo import (
        XiaomiMiMoTokenPlanClient,
        parse_token_plan_snapshot,
    )
    from token_plan_monitor.providers.volcengine import (
        VolcengineClient,
        parse_agent_windows,
        parse_coding_windows,
    )

    op = fixture["op"]
    inp = fixture["input"]

    if op == "sign_volcengine":
        try:
            signed = volcengine_signer.sign_request(
                inp.get("access_key_id", ""),
                inp.get("secret_access_key", ""),
                inp.get("action", ""),
                inp.get("region", ""),
                now=_parse_iso_utc(inp["now"]),
                service=inp.get("service", volcengine_signer.SERVICE),
                version=inp.get("version", volcengine_signer.API_VERSION),
                body=inp.get("body", "").encode("utf-8"),
                extra_query=inp.get("extra_query"),
            )
            return {
                "ok": True,
                "method": signed.method,
                "url": signed.url,
                "headers": dict(signed.headers),
                "body_utf8": signed.body.decode("utf-8"),
            }
        except QueryError as exc:
            return _err_payload(exc)

    if op == "sign_aliyun_acs3":
        try:
            signed = aliyun_signer.sign_request(
                inp.get("access_key_id", ""),
                inp.get("secret_access_key", ""),
                host=inp.get("host", ""),
                path=inp.get("path", ""),
                action=inp.get("action", ""),
                version=inp.get("version", ""),
                body=inp.get("body", "").encode("utf-8"),
                query=inp.get("query", ""),
                method=inp.get("method", "POST"),
                security_token=inp.get("security_token"),
                now=_parse_iso_utc(inp["now"]),
                nonce=inp.get("nonce"),
            )
            return {
                "ok": True,
                "method": signed.method,
                "url": signed.url,
                "headers": dict(signed.headers),
                "body_utf8": signed.body.decode("utf-8"),
            }
        except QueryError as exc:
            return _err_payload(exc)

    if op == "volcengine_parse_agent":
        from token_plan_monitor.core.models import UsageSnapshot

        try:
            body = inp["body"]
            res = body.get("Result", body) if isinstance(body, dict) else body
            windows = parse_agent_windows(res)
            if not windows:
                return {"ok": True, "snapshot": None}
            plan_type = res.get("PlanType") if isinstance(res, dict) else None
            suffix = plan_type.strip() if isinstance(plan_type, str) else ""
            if suffix and suffix.isascii() and suffix.islower():
                suffix = suffix.capitalize()
            snap = UsageSnapshot(
                plan_type="agent_plan",
                plan_name=f"Agent Plan {suffix}".strip(),
                queried_at=_parse_iso_utc(inp["queried_at"]),
                windows=windows,
            )
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "volcengine_parse_coding":
        from token_plan_monitor.core.models import UsageSnapshot

        try:
            body = inp["body"]
            res = body.get("Result", body) if isinstance(body, dict) else body
            windows = parse_coding_windows(res)
            if not windows:
                return {"ok": True, "snapshot": None}
            snap = UsageSnapshot(
                plan_type="coding_plan",
                plan_name="Coding Plan",
                queried_at=_parse_iso_utc(inp["queried_at"]),
                windows=windows,
            )
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "volcengine_http_classify":
        resp = _StubHttpResponse(int(inp["status"]), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        stub_session = SimpleNamespace(request=lambda **kw: resp)
        from token_plan_monitor.core.models import Credentials

        client = VolcengineClient(
            Settings(provider="volcengine", region="cn-beijing"),
            Credentials("ak-demo", "sk-demo"),
            session=stub_session,
        )
        try:
            body = client._call("GetAFPUsage")
            return {"ok": True, "body": body}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_parse_token_plan":
        from token_plan_monitor.core.models import UsageSnapshot

        try:
            payload = unwrap_console_payload(inp["envelope"])
            windows = parse_token_plan_windows(payload)
            if not windows:
                return {"ok": True, "snapshot": None}
            sub_env = inp.get("subscription_envelope")
            suffix = token_plan_spec_suffix(unwrap_console_payload(sub_env)) if sub_env is not None else ""
            snap = UsageSnapshot(
                plan_type="token_plan",
                plan_name=f"Token Plan 个人版{suffix}",
                queried_at=_parse_iso_utc(inp["queried_at"]),
                windows=windows,
            )
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_parse_coding_plan":
        from token_plan_monitor.core.models import UsageSnapshot

        try:
            payload = unwrap_console_payload(inp["envelope"])
            inst = valid_coding_plan_instance(payload)
            windows = parse_coding_plan_windows(inst) if inst else ()
            if not windows or inst is None:
                return {"ok": True, "snapshot": None}
            itype = inst.get("instanceType")
            suffix = itype.strip() if isinstance(itype, str) else ""
            snap = UsageSnapshot(
                plan_type="coding_plan",
                plan_name=f"Coding Plan {suffix}".strip(),
                queried_at=_parse_iso_utc(inp["queried_at"]),
                windows=windows,
            )
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_pop_classify":
        from token_plan_monitor.core.models import Credentials
        from token_plan_monitor.providers.bailian import _raise_for_pop_status
        from token_plan_monitor.providers.http_common import parse_retry_after

        resp = _StubHttpResponse(int(inp["status"]), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        client = BailianClient(
            Settings(provider="bailian", region="cn-beijing"),
            Credentials("ak-demo", "sk-demo"),
            session=SimpleNamespace(),
        )
        try:
            body = client._decode_json(resp, "阿里云百炼令牌接口")
            if not isinstance(body, dict):
                from token_plan_monitor.core.models import ParseError

                raise ParseError("令牌接口响应顶层必须是 JSON 对象")
            _raise_for_pop_status(resp.status_code, body, retry_after=parse_retry_after(resp.headers))
            return {"ok": True, "body": body}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_gateway_classify":
        from token_plan_monitor.core.models import Credentials

        resp = _StubHttpResponse(int(inp["status"]), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        stub_session = SimpleNamespace(request=lambda **kw: resp)
        client = BailianClient(
            Settings(provider="bailian", region="cn-beijing"),
            Credentials("ak-demo", "sk-demo"),
            session=stub_session,
        )
        try:
            payload = client._gateway_call("zeldaHttp.demo", {}, "tok-demo")
            return {"ok": True, "outcome": "payload", "payload": payload}
        except _TokenExpired:
            return {"ok": True, "outcome": "token_expired"}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "mimo_parse_snapshot":
        try:
            snap = parse_token_plan_snapshot(inp["body"], _parse_iso_utc(inp["queried_at"]))
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "mimo_http_classify":
        from token_plan_monitor.core.models import api_key_credentials

        resp = _StubHttpResponse(int(inp["status"]), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        stub_session = SimpleNamespace(request=lambda **kw: resp)
        client = XiaomiMiMoTokenPlanClient(
            Settings(provider="xiaomi_mimo", region="cn"),
            api_key_credentials("tp-demo-key-0000"),
            session=stub_session,
        )
        try:
            body = client._request_token_plan()
            return {"ok": True, "body": body}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "antigravity_client_query":
        now = _parse_iso_utc(inp["now"])
        endpoints = [
            LocalServerEndpoint(
                pid=int(ep["pid"]),
                host=ep["host"],
                port=int(ep["port"]),
                csrf_token=ep["csrf_token"],
                scheme=ep.get("scheme", "https"),
            )
            for ep in inp.get("endpoints", [])
        ]
        routes: dict[str, tuple[int, dict[str, Any]]] = {}
        for item in inp.get("responses", []):
            raw_body = item.get("body", {})
            if isinstance(raw_body, str):
                try:
                    decoded = json.loads(raw_body)
                except ValueError:
                    decoded = {}
            else:
                decoded = raw_body
            routes[item["method_path"]] = (int(item.get("status", 200)), decoded)

        def _rpc(_ep: LocalServerEndpoint, method_path: str, _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return routes.get(method_path, (404, {}))

        client = AntigravityClient(
            Settings(provider="antigravity", region="local"),
            discover_fn=lambda: endpoints,
            rpc_fn=_rpc,
            clock=lambda: now,
        )
        try:
            snap = client.query()
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "antigravity_parse_args":
        token, ports = parse_csrf_and_ports_from_args(inp["args"])
        return {"csrf_token": token, "ports": ports}

    if op == "codex_parse_rate_limits":
        try:
            snap = parse_codex_rate_limits(inp["raw"], _parse_iso_utc(inp["queried_at"]))
            return {"ok": True, "snapshot": snap.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "codex_rpc_error_classify":
        from token_plan_monitor.core.models import (
            AuthenticationError,
            NoActivePlanError,
            ProviderError,
            safe_error,
        )
        from token_plan_monitor.providers.codex import _AUTH_MARKERS, _NO_PLAN_MARKERS

        resp = inp["resp"]
        try:
            if isinstance(resp, dict) and isinstance(resp.get("error"), dict):
                err = resp["error"]
                code = str(err.get("code") or "").strip()
                message = str(err.get("message") or "").strip()
                lowered = f"{code} {message}".lower()
                if code in ("-32601", "method_not_found") or "method not found" in lowered or "unsupported method" in lowered:
                    raise ProviderError(f"codex app-server 不支持限流查询方法：{safe_error(code, message)}")
                if any(mark in lowered for mark in _AUTH_MARKERS):
                    raise AuthenticationError("Codex 未登录 ChatGPT 订阅账号，请先在终端执行 codex login")
                if any(mark in lowered for mark in _NO_PLAN_MARKERS):
                    raise NoActivePlanError("当前 Codex 账号暂无 ChatGPT 订阅套餐配额")
                raise ProviderError(f"codex app-server 返回错误：{safe_error(code, message)}")
            return {"ok": True}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "codex_parse_jsonl":
        from token_plan_monitor.core.models import datetime_to_iso

        now = _parse_iso_utc(inp["now"])
        hit = extract_latest_rate_limits_from_jsonl_lines(inp.get("lines", []))
        if hit is None:
            return {"found": False}
        rl, ts = hit
        observed = ts or now
        try:
            snap = parse_codex_rate_limits(rl, observed)
            return {
                "found": True,
                "observed_at": datetime_to_iso(ts),
                "snapshot": snap.to_dict(),
            }
        except QueryError as exc:
            return _err_payload(exc)

    raise ValueError(f"Unsupported suite1 op: {op}")


# ---------------------------------------------------------------------------
# Suite 5: 4-CLI Hookup & Guards (Python Oracle)
# ---------------------------------------------------------------------------


def _py_suite5(fixture: dict[str, Any]) -> dict[str, Any]:
    from token_plan_monitor.core import claude_code, codex_cli, hermes_cli, hookup_presets, openclaw_cli
    from token_plan_monitor.core.models import QueryError

    op = fixture["op"]
    inp = fixture["input"]

    if op == "claude_normalize_url":
        try:
            norm, rewritten = claude_code.normalize_base_url(inp["raw"], inp["provider"])
            return {"ok": True, "normalized": norm, "rewritten_from": rewritten}
        except QueryError:
            return {"ok": False}

    if op == "codex_normalize_url":
        try:
            norm, rewritten = codex_cli.normalize_codex_base_url(inp["raw"], inp["provider"])
            return {"ok": True, "normalized": norm, "rewritten_from": rewritten}
        except QueryError:
            return {"ok": False}

    if op == "hermes_normalize_url":
        try:
            norm, rewritten = hermes_cli.normalize_hermes_base_url(
                inp["raw"], inp["provider"], inp["api_mode"]
            )
            return {"ok": True, "normalized": norm, "rewritten_from": rewritten}
        except QueryError:
            return {"ok": False}

    if op == "openclaw_normalize_url":
        try:
            norm, rewritten = openclaw_cli.normalize_openclaw_base_url(
                inp["raw"], inp["provider"], inp["api"]
            )
            return {"ok": True, "normalized": norm, "rewritten_from": rewritten}
        except QueryError:
            return {"ok": False}

    if op == "mimo_guards":
        return {
            "url_results": [hookup_presets.is_mimo_official_token_plan_url(u) for u in inp.get("urls", [])],
            "key_results": [hookup_presets.is_reusable_mimo_monitor_key(k) for k in inp.get("keys", [])],
        }

    if op == "derive_preset":
        opt_raw = inp["option"]
        mi_raw = opt_raw.get("metered_info")
        mi = hookup_presets.MeteredSourceInfo(**mi_raw) if isinstance(mi_raw, dict) else None
        opt = hookup_presets.HookupSourceOption(
            source_id=opt_raw["source_id"],
            kind=opt_raw["kind"],
            label=opt_raw["label"],
            provider=opt_raw.get("provider", ""),
            account_id=opt_raw.get("account_id", ""),
            account_label=opt_raw.get("account_label", ""),
            region=opt_raw.get("region", ""),
            plan_type=opt_raw.get("plan_type", ""),
            icon_id=opt_raw.get("icon_id"),
            metered_info=mi,
        )
        try:
            preset = hookup_presets.derive_hookup_preset(
                inp["target_id"],
                opt,
                api_mode=inp.get("api_mode", ""),
                proxy_running=bool(inp.get("proxy_running", False)),
                proxy_port=inp.get("proxy_port"),
                proxy_token=inp.get("proxy_token", ""),
                has_existing_key=bool(inp.get("has_existing_key", False)),
            )
            return {"ok": True, "preset": dataclasses.asdict(preset)}
        except QueryError:
            return {"ok": False}

    with tempfile.TemporaryDirectory(prefix="tpm-py-oracle-s5-") as tmp_str:
        tmp = Path(tmp_str)
        data_dir = tmp / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        prev_data_dir = os.environ.get("TOKEN_PLAN_MONITOR_DATA_DIR")
        os.environ["TOKEN_PLAN_MONITOR_DATA_DIR"] = str(data_dir)
        try:
            if op == "claude_apply":
                settings_path = tmp / ".claude" / "settings.json"
                claude_json_path = tmp / ".claude.json"
                if "initial_settings_text" in inp and inp["initial_settings_text"] is not None:
                    settings_path.parent.mkdir(parents=True, exist_ok=True)
                    settings_path.write_text(inp["initial_settings_text"], encoding="utf-8")
                if "initial_claude_json_text" in inp and inp["initial_claude_json_text"] is not None:
                    claude_json_path.write_text(inp["initial_claude_json_text"], encoding="utf-8")
                req_d = inp["request"]
                req = claude_code.ClaudeApplyRequest(
                    provider=req_d["provider"],
                    base_url=req_d["base_url"],
                    model=req_d["model"],
                    api_key=req_d["api_key"],
                    rewritten_from=req_d.get("rewritten_from"),
                    base_url_verified=bool(req_d.get("base_url_verified", True)),
                    auto_mode_model=req_d.get("auto_mode_model", ""),
                    auto_mode_model_lightweight=bool(req_d.get("auto_mode_model_lightweight", True)),
                    subagent_model=req_d.get("subagent_model", ""),
                )
                try:
                    res = claude_code.apply_request(req, settings_path, clock=lambda: 1700000100.0)
                except QueryError:
                    return {"ok": False}
                out: dict[str, Any] = {
                    "ok": True,
                    "settings_json": json.loads(settings_path.read_text(encoding="utf-8")),
                    "set_keys": sorted(res.set_keys),
                    "added_keys": sorted(res.added_keys),
                    "removed_keys": sorted(res.removed_keys),
                    "preserved_env_keys": res.preserved_env_keys,
                    "created": res.created,
                    "backup_created": res.backup_path is not None,
                }
                if inp.get("mark_onboarding"):
                    out["onboarding_ok"] = claude_code.mark_onboarding_completed(
                        claude_json_path, clock=lambda: 1700000100.0
                    )
                    if claude_json_path.exists():
                        raw_onb = claude_json_path.read_text(encoding="utf-8")
                        try:
                            out["claude_json"] = json.loads(raw_onb)
                        except ValueError:
                            out["claude_json_raw"] = raw_onb
                return out

            if op == "codex_apply":
                codex_dir = tmp / ".codex"
                codex_dir.mkdir(parents=True, exist_ok=True)
                cfg_path = codex_dir / "config.toml"
                auth_path = codex_dir / "auth.json"
                if inp.get("initial_toml") is not None:
                    cfg_path.write_text(inp["initial_toml"], encoding="utf-8")
                sentinel = inp.get("auth_json_sentinel")
                if sentinel is not None:
                    auth_path.write_text(sentinel, encoding="utf-8")
                req_d = inp["request"]
                req = codex_cli.CodexApplyRequest(
                    provider=req_d["provider"],
                    provider_id=req_d["provider_id"],
                    provider_name=req_d["provider_name"],
                    base_url=req_d["base_url"],
                    model=req_d["model"],
                    wire_api=req_d.get("wire_api", "responses"),
                    auth_style=req_d.get("auth_style", "bearer"),
                    api_key=req_d.get("api_key", ""),
                    env_key=req_d.get("env_key", ""),
                    reasoning_effort=req_d.get("reasoning_effort", ""),
                    rewritten_from=req_d.get("rewritten_from"),
                    base_url_verified=bool(req_d.get("base_url_verified", True)),
                )
                try:
                    res = codex_cli.apply_codex_request(cfg_path, req, now=1700000200.0)
                except QueryError:
                    return {"ok": False}
                auth_ok = (
                    auth_path.exists() and auth_path.read_text(encoding="utf-8") == sentinel
                    if sentinel is not None
                    else not auth_path.exists()
                )
                return {
                    "ok": True,
                    "toml_text": cfg_path.read_text(encoding="utf-8"),
                    "auth_json_unchanged": auth_ok,
                    "created": res.created,
                    "backup_created": res.backup_path is not None,
                }

            if op == "codex_restore":
                codex_dir = tmp / ".codex"
                codex_dir.mkdir(parents=True, exist_ok=True)
                cfg_path = codex_dir / "config.toml"
                auth_path = codex_dir / "auth.json"
                if inp.get("initial_toml") is not None:
                    cfg_path.write_text(inp["initial_toml"], encoding="utf-8")
                sentinel = inp.get("auth_json_sentinel")
                if sentinel is not None:
                    auth_path.write_text(sentinel, encoding="utf-8")
                try:
                    res = codex_cli.restore_codex_openai_default(cfg_path, now=1700000250.0)
                except QueryError:
                    return {"ok": False}
                auth_ok = (
                    auth_path.exists() and auth_path.read_text(encoding="utf-8") == sentinel
                    if sentinel is not None
                    else not auth_path.exists()
                )
                return {
                    "ok": True,
                    "toml_text": cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else "",
                    "auth_json_unchanged": auth_ok,
                    "restored_default": res.restored_default,
                    "model": res.model,
                }

            if op == "hermes_apply":
                hdir = tmp / ".hermes"
                hdir.mkdir(parents=True, exist_ok=True)
                cfg_path = hdir / "config.yaml"
                env_path = hdir / ".env"
                if inp.get("initial_yaml") is not None:
                    cfg_path.write_bytes(inp["initial_yaml"].encode("utf-8"))
                sentinel = inp.get("env_sentinel")
                if sentinel is not None:
                    env_path.write_bytes(sentinel.encode("utf-8"))
                req_d = inp["request"]
                req = hermes_cli.HermesApplyRequest(
                    provider=req_d["provider"],
                    slug=req_d["slug"],
                    provider_name=req_d["provider_name"],
                    base_url=req_d["base_url"],
                    model=req_d["model"],
                    api_mode=req_d.get("api_mode", "chat_completions"),
                    auth_style=req_d.get("auth_style", "api_key"),
                    api_key=req_d.get("api_key", ""),
                    env_key=req_d.get("env_key", ""),
                    reasoning_effort=req_d.get("reasoning_effort", ""),
                    rewritten_from=req_d.get("rewritten_from"),
                    base_url_verified=bool(req_d.get("base_url_verified", True)),
                )
                try:
                    res = hermes_cli.apply_hermes_config(cfg_path, req, now=1700000300.0)
                except QueryError:
                    return {"ok": False}
                yaml_text = cfg_path.read_bytes().decode("utf-8")
                env_ok = (
                    env_path.exists() and env_path.read_bytes().decode("utf-8") == sentinel
                    if sentinel is not None
                    else not env_path.exists()
                )
                return {
                    "ok": True,
                    "yaml_text": yaml_text,
                    "parsed_config": hermes_cli.read_hermes_config(yaml_text),
                    "env_unchanged": env_ok,
                    "created": res.created,
                    "backup_created": res.backup_path is not None,
                }

            if op == "hermes_restore":
                hdir = tmp / ".hermes"
                hdir.mkdir(parents=True, exist_ok=True)
                cfg_path = hdir / "config.yaml"
                env_path = hdir / ".env"
                if inp.get("initial_yaml") is not None:
                    cfg_path.write_bytes(inp["initial_yaml"].encode("utf-8"))
                sentinel = inp.get("env_sentinel")
                if sentinel is not None:
                    env_path.write_bytes(sentinel.encode("utf-8"))
                try:
                    res = hermes_cli.restore_hermes_default(cfg_path, now=1700000350.0)
                except QueryError:
                    return {"ok": False}
                yaml_text = cfg_path.read_bytes().decode("utf-8") if cfg_path.exists() else ""
                env_ok = (
                    env_path.exists() and env_path.read_bytes().decode("utf-8") == sentinel
                    if sentinel is not None
                    else not env_path.exists()
                )
                return {
                    "ok": True,
                    "yaml_text": yaml_text,
                    "env_unchanged": env_ok,
                    "restored_default": res.restored_default,
                }

            if op in ("openclaw_apply", "openclaw_restore"):
                state_dir = tmp / ".openclaw"
                agent_dir = state_dir / "agents" / "main" / "agent"
                paths = openclaw_cli.OpenClawPaths(
                    config_path=state_dir / "openclaw.json",
                    auth_profiles_path=agent_dir / "auth-profiles.json",
                    models_path=agent_dir / "models.json",
                    state_dir=state_dir,
                    agent_id="main",
                )
                for key, target in (
                    ("initial_config", paths.config_path),
                    ("initial_auth", paths.auth_profiles_path),
                    ("initial_models", paths.models_path),
                ):
                    val = inp.get(key)
                    if val is not None:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        text = val if isinstance(val, str) else (json.dumps(val, ensure_ascii=False, indent=2) + "\n")
                        target.write_text(text, encoding="utf-8")

                if op == "openclaw_apply":
                    req_d = inp["request"]
                    req = openclaw_cli.OpenClawApplyRequest(
                        provider=req_d["provider"],
                        provider_id=req_d["provider_id"],
                        provider_name=req_d["provider_name"],
                        base_url=req_d["base_url"],
                        model=req_d["model"],
                        api=req_d.get("api", "openai-completions"),
                        auth_style=req_d.get("auth_style", "api_key"),
                        api_key=req_d.get("api_key", ""),
                        env_key=req_d.get("env_key", ""),
                        agent_id=req_d.get("agent_id", "main"),
                        rewritten_from=req_d.get("rewritten_from"),
                        base_url_verified=bool(req_d.get("base_url_verified", True)),
                    )
                    try:
                        res = openclaw_cli.apply_openclaw_config(paths, req, now=1700000400.0)
                    except QueryError:
                        return {"ok": False}
                    return {
                        "ok": True,
                        "config_json": json.loads(paths.config_path.read_text(encoding="utf-8")) if paths.config_path.exists() else None,
                        "auth_json": json.loads(paths.auth_profiles_path.read_text(encoding="utf-8")) if paths.auth_profiles_path.exists() else None,
                        "models_json": json.loads(paths.models_path.read_text(encoding="utf-8")) if paths.models_path.exists() else None,
                        "models_json_synced": res.models_json_synced,
                        "created": res.created,
                        "backup_count": len(res.backup_paths),
                    }

                try:
                    res = openclaw_cli.restore_openclaw_default(paths, now=1700000450.0)
                except QueryError:
                    return {"ok": False}
                return {
                    "ok": True,
                    "config_json": json.loads(paths.config_path.read_text(encoding="utf-8")) if paths.config_path.exists() else None,
                    "auth_json": json.loads(paths.auth_profiles_path.read_text(encoding="utf-8")) if paths.auth_profiles_path.exists() else None,
                    "models_json": json.loads(paths.models_path.read_text(encoding="utf-8")) if paths.models_path.exists() else None,
                    "models_json_synced": res.models_json_synced,
                    "restored_default": res.restored_default,
                }
        finally:
            if prev_data_dir is None:
                os.environ.pop("TOKEN_PLAN_MONITOR_DATA_DIR", None)
            else:
                os.environ["TOKEN_PLAN_MONITOR_DATA_DIR"] = prev_data_dir

    raise ValueError(f"Unsupported suite5 op: {op}")


# ---------------------------------------------------------------------------
# Suite 2: Metered API Clients & 7 Local Log / SQLite Readers (Python Oracle)
# ---------------------------------------------------------------------------


def _event_to_json(ev: Any) -> dict[str, Any]:
    return json.loads(ev.to_line())


def _parse_py_overrides(inp: dict[str, Any]) -> tuple[Any, ...]:
    from token_plan_monitor.metered.pricing import ModelPriceRule

    raw = inp.get("overrides") or []
    return tuple(ModelPriceRule.from_dict(item) for item in raw)


def _build_py_orca_index(step: dict[str, Any]) -> Any:
    from token_plan_monitor.core.orca_discovery import OrcaSessionIndex, OrcaSessionInfo

    has_any = any(k in step for k in ("orca_native_ids", "orca_workspace_roots", "orca_user_data_dir"))
    if not has_any:
        return None
    sessions = []
    for idx, triple in enumerate(step.get("orca_native_ids") or []):
        if isinstance(triple, list) and len(triple) == 3:
            sessions.append(
                OrcaSessionInfo(
                    orca_session_id=str(triple[2]),
                    agent_id=str(triple[0]),
                    native_session_ids=(str(triple[1]),),
                    updated_at_ms=idx + 1,
                )
            )
    user_dir = Path(step["orca_user_data_dir"]) if step.get("orca_user_data_dir") else None
    ws_roots = tuple(Path(p) for p in (step.get("orca_workspace_roots") or []))
    return OrcaSessionIndex(
        tuple(sessions),
        orca_user_data_dir=user_dir,
        orca_workspace_roots=ws_roots,
    )


def _py_suite2(fixture: dict[str, Any]) -> dict[str, Any]:
    import sqlite3
    from datetime import date

    from token_plan_monitor.core.models import Credentials, QueryError
    from token_plan_monitor.metered.clients.bailian_metered import BailianMeteredClient
    from token_plan_monitor.metered.clients.deepseek import DeepSeekClient
    from token_plan_monitor.metered.clients.generic_openai import GenericOpenAIMeteredClient
    from token_plan_monitor.metered.clients.mimo import XiaomiMiMoClient
    from token_plan_monitor.metered.clients.volcengine_metered import VolcengineMeteredClient
    from token_plan_monitor.metered.hermes_sqlite_reader import HermesSqliteTokenReader
    from token_plan_monitor.metered.log_line_parsers import (
        parse_antigravity_line,
        parse_claude_line,
        parse_codex_line_with_state,
        parse_openclaw_line,
    )
    from token_plan_monitor.metered.log_reader import MeteredLogReader
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredLogReaderConfig
    from token_plan_monitor.metered.sqlite_log_reader import SqliteSessionTokenReader

    op = fixture["op"]
    inp = fixture["input"]

    def _queued_session(pages: list[dict[str, Any]]) -> Any:
        queue = list(pages)

        def _req(**_kw: Any) -> _StubHttpResponse:
            page = queue.pop(0) if queue else {"status": 200, "body": {}}
            body = page.get("body", "")
            body_text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
            return _StubHttpResponse(int(page.get("status", 200)), _headers_dict(page.get("headers")), body_text)

        return SimpleNamespace(request=_req, close=lambda: None)

    if op == "volcengine_balance":
        now = _parse_iso_utc(inp["queried_at"])
        cfg = MeteredAccountConfig(account_id="volc_1", provider="volcengine_metered", label="volc")
        sess = _queued_session([{"status": 200, "body": inp["body"]}])
        client = VolcengineMeteredClient(cfg, Credentials("ak-demo", "sk-demo"), session=sess, clock=lambda: now)
        try:
            bal = client.fetch_balance()
            return {"ok": True, "balance": bal.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "volcengine_http_classify":
        now = _parse_iso_utc(inp["now"])
        cfg = MeteredAccountConfig(account_id="volc_1", provider="volcengine_metered", label="volc")
        resp = _StubHttpResponse(int(inp.get("status", 200)), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        sess = SimpleNamespace(request=lambda **_kw: resp, close=lambda: None)
        client = VolcengineMeteredClient(cfg, Credentials("ak-demo", "sk-demo"), session=sess, clock=lambda: now)
        try:
            body = client._call_billing(inp.get("action", "QueryBalanceAcct"))
            return {"ok": True, "body": body}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "volcengine_bills":
        now = _parse_iso_utc(inp["now"])
        cfg = MeteredAccountConfig(
            account_id=inp.get("account_id", "volc_1"),
            provider="volcengine_metered",
            label="volc",
            region=inp.get("region", "cn-beijing"),
        )
        sess = _queued_session(inp["pages"])
        client = VolcengineMeteredClient(cfg, Credentials("ak-demo", "sk-demo"), session=sess, clock=lambda: now)
        try:
            bills = client.fetch_daily_bills(date.fromisoformat(inp["start_date"]), date.fromisoformat(inp["end_date"]))
            return {"ok": True, "bills": [b.to_dict() for b in bills], "truncated": client.last_bills_truncated}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_balance":
        now = _parse_iso_utc(inp["queried_at"])
        cfg = MeteredAccountConfig(account_id="bailian_1", provider="bailian_metered", label="bailian")
        sess = _queued_session([{"status": 200, "body": inp["body"]}])
        client = BailianMeteredClient(cfg, Credentials("ak-demo", "sk-demo"), session=sess, clock=lambda: now)
        try:
            bal = client.fetch_balance()
            return {"ok": True, "balance": bal.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "bailian_bills":
        now = _parse_iso_utc(inp["now"])
        cfg = MeteredAccountConfig(
            account_id=inp.get("account_id", "bailian_1"),
            provider="bailian_metered",
            label="bailian",
        )
        sess = _queued_session(inp["pages"])
        client = BailianMeteredClient(cfg, Credentials("ak-demo", "sk-demo"), session=sess, clock=lambda: now)
        try:
            bills = client.fetch_daily_bills(date.fromisoformat(inp["start_date"]), date.fromisoformat(inp["end_date"]))
            return {"ok": True, "bills": [b.to_dict() for b in bills], "truncated": client.last_bills_truncated}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "deepseek_balance":
        now = _parse_iso_utc(inp["queried_at"])
        cfg = MeteredAccountConfig(
            account_id="ds_1",
            provider="deepseek",
            label="deepseek",
            currency=inp.get("currency", "CNY"),
        )
        resp = _StubHttpResponse(int(inp.get("status", 200)), _headers_dict(inp.get("headers")), inp.get("body_text", ""))
        sess = SimpleNamespace(request=lambda **_kw: resp, close=lambda: None)
        try:
            client = DeepSeekClient(cfg, "sk-ds-demo", session=sess, clock=lambda: now)
            bal = client.fetch_balance()
            return {"ok": True, "balance": bal.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "mimo_balance":
        now = _parse_iso_utc(inp["queried_at"])
        cfg = MeteredAccountConfig(
            account_id="mimo_1",
            provider="xiaomi_mimo",
            label="mimo",
            currency=inp.get("currency", "CNY"),
        )
        sess = _queued_session([{"status": 200, "body": inp["body"]}])
        try:
            client = XiaomiMiMoClient(cfg, "sk-mimo-demo", session=sess, clock=lambda: now)
            bal = client.fetch_balance()
            return {"ok": True, "balance": bal.to_dict()}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "mimo_bills":
        now = _parse_iso_utc(inp["now"])
        cfg = MeteredAccountConfig(
            account_id=inp.get("account_id", "mimo_1"),
            provider="xiaomi_mimo",
            label="mimo",
        )
        sess = _queued_session(inp["pages"])
        try:
            client = XiaomiMiMoClient(cfg, "sk-mimo-demo", session=sess, clock=lambda: now)
            bills = client.fetch_daily_bills(date.fromisoformat(inp["start_date"]), date.fromisoformat(inp["end_date"]))
            return {"ok": True, "bills": [b.to_dict() for b in bills], "truncated": client.last_bills_truncated}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "openai_compat_balance":
        now = _parse_iso_utc(inp["queried_at"])
        cfg = MeteredAccountConfig(
            account_id="oai_1",
            provider="openai_compatible",
            label="oai",
            currency="USD",
            base_url=inp.get("base_url", ""),
        )
        resp = _StubHttpResponse(int(inp.get("status", 200)), {}, inp.get("body_text", "{}"))
        sess = SimpleNamespace(request=lambda **_kw: resp, close=lambda: None)
        try:
            client = GenericOpenAIMeteredClient(cfg, inp.get("api_key", ""), session=sess, clock=lambda: now)
            bal = client.fetch_balance()
            return {"ok": True, "balance": bal.to_dict() if bal is not None else None}
        except QueryError as exc:
            return _err_payload(exc)

    if op == "jsonl_claude":
        overrides = _parse_py_overrides(inp)
        fb = _parse_iso_utc(inp["fallback_ts"])
        host = inp.get("host")
        p = Path(inp.get("file_name", "session.jsonl"))
        evs = []
        for line in inp["lines"]:
            ev = parse_claude_line(line, path=p, offset_hint=0, overrides=overrides, fallback_ts=fb, host=host)
            if ev is not None:
                evs.append(_event_to_json(ev))
        return {"events": evs}

    if op == "jsonl_codex":
        overrides = _parse_py_overrides(inp)
        fb = _parse_iso_utc(inp["fallback_ts"])
        host = inp.get("host")
        p = Path(inp.get("file_name", "rollout.jsonl"))
        model = ""
        last_total = -1
        evs = []
        for line in inp["lines"]:
            ev, model, last_total = parse_codex_line_with_state(
                line,
                path=p,
                offset_hint=0,
                overrides=overrides,
                fallback_model=model,
                last_total_tokens=last_total,
                fallback_ts=fb,
                host=host,
            )
            if ev is not None:
                evs.append(_event_to_json(ev))
        return {"events": evs, "final_model": model, "final_total_tokens": last_total}

    if op == "jsonl_antigravity":
        overrides = _parse_py_overrides(inp)
        fb = _parse_iso_utc(inp["fallback_ts"])
        host = inp.get("host")
        p = Path(inp.get("path_display", "transcript.jsonl"))
        conv_id = inp.get("conv_id", "conv-1")
        evs = []
        for line in inp["lines"]:
            ev = parse_antigravity_line(
                line, path=p, conv_id=conv_id, offset_hint=0, overrides=overrides, fallback_ts=fb, host=host
            )
            if ev is not None:
                evs.append(_event_to_json(ev))
        return {"events": evs}

    if op == "jsonl_openclaw":
        overrides = _parse_py_overrides(inp)
        fb = _parse_iso_utc(inp["fallback_ts"])
        host = inp.get("host")
        p = Path(inp.get("file_name", "session.jsonl"))
        evs = []
        for line in inp["lines"]:
            ev = parse_openclaw_line(line, path=p, offset_hint=0, overrides=overrides, fallback_ts=fb, host=host)
            if ev is not None:
                evs.append(_event_to_json(ev))
        return {"events": evs}

    if op == "jsonl_incremental_file":
        overrides = _parse_py_overrides(inp)
        kind = inp["kind"]
        rel_path = inp["rel_path"]
        root_is_orca = bool(inp.get("root_is_orca", False))
        with tempfile.TemporaryDirectory(prefix="tpm-py-s2-jsonl-") as tmp_str:
            root = Path(tmp_str)
            fp = root / rel_path
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(inp["initial_content"].encode("utf-8"))
            os.utime(fp, (1797940000, 1797940000))
            reader = MeteredLogReader(
                claude_root=root if kind == "claude" else root / "_none_c",
                codex_root=root if kind == "codex" else root / "_none_x",
                antigravity_root=root if kind == "antigravity" else root / "_none_a",
                openclaw_roots=(root,) if kind == "openclaw" else (),
                hermes_db_paths=(),
                mimocode_db_paths=(),
                opencode_db_paths=(),
                pricing_overrides=lambda: overrides,
            )
            if kind == "antigravity":
                p1, _ = reader._scan_antigravity_root(root, overrides=overrides, root_is_orca=root_is_orca)
            else:
                p1, _ = reader._scan_root(root, kind=kind, overrides=overrides, root_is_orca=root_is_orca)
            if inp.get("append_content") is not None:
                with fp.open("ab") as h:
                    h.write(inp["append_content"].encode("utf-8"))
                os.utime(fp, (1797940020, 1797940020))
            if kind == "antigravity":
                p2, _ = reader._scan_antigravity_root(root, overrides=overrides, root_is_orca=root_is_orca)
            else:
                p2, _ = reader._scan_root(root, kind=kind, overrides=overrides, root_is_orca=root_is_orca)
            cur = reader._cursors.get(fp)
            return {
                "poll1_events": [_event_to_json(e) for e in p1],
                "poll2_events": [_event_to_json(e) for e in p2],
                "cursor_offset": cur.offset if cur is not None else 0,
            }

    if op == "sqlite_session_poll":
        overrides = _parse_py_overrides(inp)
        kind = inp["kind"]
        db_name = inp.get("db_name", "opencode.db")
        with tempfile.TemporaryDirectory(prefix="tpm-py-s2-sqlite-") as tmp_str:
            db_path = Path(tmp_str) / db_name
            conn = sqlite3.connect(str(db_path))
            conn.executescript(inp["init_sql"])
            conn.commit()
            conn.close()
            os.utime(db_path, (1797940000, 1797940000))
            wal = db_path.with_name(f"{db_path.name}-wal")
            shm = db_path.with_name(f"{db_path.name}-shm")
            reader = SqliteSessionTokenReader()
            polls = []
            sidecar_absent = True
            for idx, step in enumerate(inp["steps"]):
                if step.get("update_sql"):
                    c2 = sqlite3.connect(str(db_path))
                    c2.executescript(step["update_sql"])
                    c2.commit()
                    c2.close()
                    t_s = 1797940010 + idx * 10
                    os.utime(db_path, (t_s, t_s))
                orca_idx = _build_py_orca_index(step)
                evs, dirty = reader.poll_db(
                    db_path,
                    kind=kind,
                    overrides=overrides,
                    orca_index=orca_idx,
                    root_is_orca=bool(step.get("root_is_orca", False)),
                )
                if wal.exists() or shm.exists():
                    sidecar_absent = False
                cur = reader._cursors.get(db_path)
                polls.append(
                    {
                        "events": [_event_to_json(e) for e in evs],
                        "dirty": dirty,
                        "pending_ids": list(cur.pending_ids) if cur is not None else [],
                        "last_id": cur.last_id if cur is not None else "",
                    }
                )
            return {"polls": polls, "sidecar_files_absent": sidecar_absent}

    if op == "hermes_sqlite_poll":
        overrides = _parse_py_overrides(inp)
        with tempfile.TemporaryDirectory(prefix="tpm-py-s2-hermes-") as tmp_str:
            db_path = Path(tmp_str) / "state.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(inp["init_sql"])
            conn.commit()
            conn.close()
            os.utime(db_path, (1797940000, 1797940000))
            wal = db_path.with_name(f"{db_path.name}-wal")
            shm = db_path.with_name(f"{db_path.name}-shm")
            reader = HermesSqliteTokenReader()
            polls = []
            sidecar_absent = True
            for idx, step in enumerate(inp["steps"]):
                if step.get("update_sql"):
                    c2 = sqlite3.connect(str(db_path))
                    c2.executescript(step["update_sql"])
                    c2.commit()
                    c2.close()
                    t_s = 1797940010 + idx * 10
                    os.utime(db_path, (t_s, t_s))
                orca_idx = _build_py_orca_index(step)
                evs, dirty = reader.poll_db(
                    db_path,
                    overrides=overrides,
                    orca_index=orca_idx,
                    root_is_orca=bool(step.get("root_is_orca", False)),
                    local_proxy_ports=tuple(int(p) for p in (step.get("local_proxy_ports") or ())),
                    now_utc=_parse_iso_utc(step["now_utc"]),
                )
                if wal.exists() or shm.exists():
                    sidecar_absent = False
                cur = reader._cursors.get(db_path)
                polls.append(
                    {
                        "events": [_event_to_json(e) for e in evs],
                        "dirty": dirty,
                        "watermark_count": len(cur.watermarks) if cur is not None else 0,
                    }
                )
            return {"polls": polls, "sidecar_files_absent": sidecar_absent}

    raise ValueError(f"Unsupported suite2 op: {op}")


# ---------------------------------------------------------------------------
# Suite 3: Pricing, Reconciler, TokenStats & CSV Export (Python Oracle)
# ---------------------------------------------------------------------------


def _py_suite3(fixture: dict[str, Any]) -> dict[str, Any]:
    from datetime import timedelta, timezone
    from decimal import Decimal

    from token_plan_monitor.core import export as core_export
    from token_plan_monitor.core.models import datetime_to_iso
    from token_plan_monitor.metered import token_presentation, token_stats
    from token_plan_monitor.metered.models import (
        FxConversionConfig,
        MeteredAccountConfig,
        MeteredBalance,
        MeteredLedgerEvent,
        OfficialDailyBill,
        TokenUsageBreakdown,
        decimal_to_str,
    )
    from token_plan_monitor.metered.pricing import BUILTIN_PRICE_RULES, estimate_cost
    from token_plan_monitor.metered.reconciler import (
        approx_converted,
        build_model_breakdown,
        build_view_state,
        deduplicate_events,
        reconcile_account,
    )

    op = fixture["op"]
    inp = fixture["input"]

    def _load_events(raw_list: Any) -> list[MeteredLedgerEvent]:
        out = []
        for item in raw_list or []:
            ev = MeteredLedgerEvent.from_line(json.dumps(item, ensure_ascii=False))
            if ev is not None:
                out.append(ev)
        return out

    def _load_bills(raw_list: Any) -> list[OfficialDailyBill]:
        return [OfficialDailyBill.from_dict(item) for item in (raw_list or [])]

    def _bucket_json(b: Any) -> dict[str, Any]:
        return {
            "date": b.date,
            "account_id": b.account_id,
            "currency": b.currency,
            "official_cost": decimal_to_str(b.official_cost),
            "estimated_cost": decimal_to_str(b.estimated_cost),
            "primary_cost": decimal_to_str(b.primary_cost),
            "cache_saved_cost": decimal_to_str(b.cache_saved_cost),
            "status": b.status,
            "usage": b.usage.to_dict(),
        }

    def _model_cost_json(m: Any) -> dict[str, Any]:
        return {
            "model": m.model,
            "currency": m.currency,
            "cost": decimal_to_str(m.cost),
            "usage": m.usage.to_dict(),
            "is_other": m.is_other,
            "has_unpriced": m.has_unpriced,
        }

    def _dim_json(c: Any) -> dict[str, Any]:
        return {
            "input_tokens": c.input_tokens,
            "pure_output_tokens": c.pure_output_tokens,
            "reasoning_tokens": c.reasoning_tokens,
            "output_tokens": c.output_tokens,
            "cache_read_tokens": c.cache_read_tokens,
            "cache_write_tokens": c.cache_write_tokens,
            "total_tokens": c.total_tokens,
            "requests": c.requests,
        }

    def _model_tok_json(m: Any) -> dict[str, Any]:
        return {
            "model": m.model,
            "model_key": m.model_key,
            "short_label": m.short_label,
            "display_name": m.display_name,
            "sources": list(m.sources),
            "hosts": list(m.hosts),
            "usage": _dim_json(m.usage),
            "share_of_total": m.share_of_total,
            "last_event_at": datetime_to_iso(m.last_event_at),
            "is_active": m.is_active,
            "recent_delta_tokens": m.recent_delta_tokens,
        }

    def _act_bucket_json(b: Any) -> dict[str, Any]:
        return {
            "label": b.label,
            "start_at": datetime_to_iso(b.start_at.astimezone(UTC)),
            "end_at": datetime_to_iso(b.end_at.astimezone(UTC)),
            "usage": _dim_json(b.usage),
            "by_model": [[mk, _dim_json(u)] for mk, u in b.by_model],
            "is_current": b.is_current,
        }

    def _build_py_view(data: dict[str, Any]) -> tuple[Any, datetime]:
        accounts = [MeteredAccountConfig.from_dict(a) for a in (data.get("accounts") or [])]
        events = _load_events(data.get("events"))
        bills = _load_bills(data.get("bills"))
        now = _parse_iso_utc(data["now"])
        fx = FxConversionConfig.from_dict(data.get("fx"))
        balances_raw = data.get("balances") or {}
        acct_states = []
        for cfg in accounts:
            b_raw = balances_raw.get(cfg.account_id)
            bal = MeteredBalance.from_dict(b_raw) if isinstance(b_raw, dict) else None
            acct_states.append(reconcile_account(cfg, balance=bal, bills=bills, events=events, now=now))
        view = build_view_state(
            acct_states,
            events=events,
            bills=bills,
            fx_config=fx,
            proxy_running=bool(data.get("proxy_running", False)),
            log_reader_active=bool(data.get("log_reader_active", True)),
            now=now,
        )
        if "official_token_bills" in data:
            view = dataclasses.replace(view, official_token_bills=tuple(_load_bills(data["official_token_bills"])))
        return view, now

    if op == "pricing_catalog_summary":
        return {"count": len(BUILTIN_PRICE_RULES), "rules": [r.to_dict() for r in BUILTIN_PRICE_RULES]}

    if op == "pricing_estimate":
        overrides = _parse_py_overrides(inp)
        usage = TokenUsageBreakdown.from_dict(inp.get("usage"))
        ts = _parse_iso_utc(inp["timestamp"])
        est = estimate_cost(
            inp["provider"],
            inp["model"],
            usage,
            ts,
            overrides=overrides,
            fallback_currency=inp.get("fallback_currency", "CNY"),
        )
        return {
            "cost": decimal_to_str(est.cost),
            "cache_saved": decimal_to_str(est.cache_saved),
            "currency": est.currency,
            "rule_id": est.rule_id,
            "off_peak_applied": est.off_peak_applied,
        }

    if op == "dedup_events":
        events = _load_events(inp.get("events"))
        deduped = deduplicate_events(events)
        return {"events": [_event_to_json(e) for e in deduped]}

    if op == "approx_converted":
        fx = FxConversionConfig.from_dict(inp.get("fx"))
        totals = [(str(c), Decimal(str(a))) for c, a in (inp.get("totals") or [])]
        res = approx_converted(totals, fx)
        return {"converted": [res[0], decimal_to_str(res[1])] if res is not None else None}

    if op == "model_breakdown":
        events = _load_events(inp.get("events"))
        bills = _load_bills(inp.get("bills"))
        tz_raw = inp.get("tz_by_account")
        tz_map = (
            {str(k): timezone(timedelta(seconds=int(v))) for k, v in tz_raw.items()}
            if isinstance(tz_raw, dict)
            else None
        )
        mp_map = inp.get("month_prefix_by_account")
        top_n = inp["top_n"] if "top_n" in inp else 4
        rows = build_model_breakdown(
            events,
            bills,
            month_prefix=inp["month_prefix"],
            top_n=top_n,
            tz_by_account=tz_map,
            month_prefix_by_account=mp_map,
            date_lt=inp.get("date_lt"),
            date_gte=inp.get("date_gte"),
        )
        return {"rows": [_model_cost_json(r) for r in rows]}

    if op == "reconcile_view":
        view, _ = _build_py_view(inp)
        return {
            "accounts": [
                {
                    "account_id": a.config.account_id,
                    "display_currency": a.display_currency,
                    "today_cost": decimal_to_str(a.today_cost),
                    "today_status": a.today_status,
                    "month_cost": decimal_to_str(a.month_cost),
                    "month_status": a.month_status,
                    "cache_saved_month": decimal_to_str(a.cache_saved_month),
                    "today_usage": a.today_usage.to_dict(),
                    "month_usage": a.month_usage.to_dict(),
                    "model_breakdown": [_model_cost_json(m) for m in a.model_breakdown],
                    "daily_buckets": [_bucket_json(b) for b in a.daily_buckets],
                }
                for a in view.accounts
            ],
            "daily_buckets": [_bucket_json(b) for b in view.daily_buckets],
            "model_summaries": [_model_cost_json(m) for m in view.model_summaries],
            "totals_today": [[c, decimal_to_str(d)] for c, d in view.totals_today],
            "totals_month": [[c, decimal_to_str(d)] for c, d in view.totals_month],
            "approx_today": [view.approx_today[0], decimal_to_str(view.approx_today[1])] if view.approx_today else None,
            "approx_month": [view.approx_month[0], decimal_to_str(view.approx_month[1])] if view.approx_month else None,
            "cache_saved_month": [[c, decimal_to_str(d)] for c, d in view.cache_saved_month],
            "total_tokens_month": view.total_tokens_month,
            "live_tokens_per_min": view.live_tokens_per_min,
            "event_ids": [e.event_id for e in view.events],
        }

    if op in ("token_stats", "token_island_summary"):
        view, now = _build_py_view(inp)
        token_stats.clear_token_stats_cache()
        prev_local_tz = token_stats._local_tz
        if "tz_offset_sec" in inp and inp["tz_offset_sec"] is not None:
            fixed_tz = timezone(timedelta(seconds=int(inp["tz_offset_sec"])))
            token_stats._local_tz = lambda: fixed_tz
        try:
            sess_start = _parse_iso_utc(inp["session_started_at"]) if inp.get("session_started_at") else None
            if op == "token_stats":
                s = token_stats.build_token_stats(
                    view,
                    range_key=inp.get("range_key", "today"),
                    source_filter=inp.get("source_filter", "all"),
                    model_filter=inp.get("model_filter"),
                    sort_key=inp.get("sort_key", "total"),
                    now=now,
                    session_started_at=sess_start,
                    recent_window_sec=float(inp.get("recent_window_sec", 15.0)),
                )
                return {
                    "range_key": s.range_key,
                    "source_filter": s.source_filter,
                    "model_filter": s.model_filter,
                    "sort_key": s.sort_key,
                    "generated_at": datetime_to_iso(s.generated_at),
                    "session_started_at": datetime_to_iso(s.session_started_at),
                    "totals": _dim_json(s.totals),
                    "all_totals": _dim_json(s.all_totals),
                    "models": [_model_tok_json(m) for m in s.models],
                    "all_models": [_model_tok_json(m) for m in s.all_models],
                    "buckets": [_act_bucket_json(b) for b in s.buckets],
                    "live_tokens_per_min": s.live_tokens_per_min,
                    "live_active": s.live_active,
                    "active_model": s.active_model,
                    "recent_delta_tokens": s.recent_delta_tokens,
                    "available_sources": list(s.available_sources),
                    "available_models": list(s.available_models),
                    "has_any_data": s.has_any_data,
                    "log_reader_active": s.log_reader_active,
                    "proxy_running": s.proxy_running,
                }
            isl = token_stats.build_token_island_summary(view, now=now, session_started_at=sess_start)
            return {
                "today_total": isl.today_total,
                "session_total": isl.session_total,
                "live_tokens_per_min": isl.live_tokens_per_min,
                "recent_delta": isl.recent_delta,
                "active_model": isl.active_model,
                "active_model_short": isl.active_model_short,
                "cache_hit_ratio": isl.cache_hit_ratio,
                "is_live": isl.is_live,
                "has_data": isl.has_data,
                "top_models": [
                    {
                        "model": r.model,
                        "short_label": r.short_label,
                        "total_tokens": r.total_tokens,
                        "input_tokens": r.input_tokens,
                        "output_tokens": r.output_tokens,
                        "cache_tokens": r.cache_tokens,
                        "is_active": r.is_active,
                        "recent_delta": r.recent_delta,
                    }
                    for r in isl.top_models
                ],
            }
        finally:
            token_stats._local_tz = prev_local_tz
            token_stats.clear_token_stats_cache()

    if op == "csv_export":
        kind = inp["kind"]
        if kind == "cells":
            return {"cells": [core_export.sanitize_csv_cell(c) for c in inp.get("cells", [])]}
        if kind == "events":
            events = _load_events(inp.get("events"))
            with tempfile.TemporaryDirectory(prefix="tpm-py-s3-csv-") as tmp_str:
                out_p = Path(tmp_str) / "events.csv"
                core_export.export_metered_csv(events, out_p)
                text = out_p.read_text(encoding="utf-8")
            if not inp.get("with_bom", True) and text.startswith("\ufeff"):
                text = text[1:]
            return {"csv": text}
        if kind == "daily_buckets":
            view, _ = _build_py_view(inp)
            return {
                "csv": core_export.export_metered_daily_buckets_csv(
                    view.daily_buckets, currency_code=inp.get("currency_code", "USD")
                )
            }
        if kind == "token_stats":
            view, now = _build_py_view(inp)
            token_stats.clear_token_stats_cache()
            prev_local_tz = token_stats._local_tz
            if "tz_offset_sec" in inp and inp["tz_offset_sec"] is not None:
                fixed_tz = timezone(timedelta(seconds=int(inp["tz_offset_sec"])))
                token_stats._local_tz = lambda: fixed_tz
            try:
                sess_start = _parse_iso_utc(inp["session_started_at"]) if inp.get("session_started_at") else None
                snap = token_stats.build_token_stats(
                    view,
                    range_key=inp.get("range_key", "today"),
                    source_filter=inp.get("source_filter", "all"),
                    model_filter=inp.get("model_filter"),
                    sort_key=inp.get("sort_key", "total"),
                    now=now,
                    session_started_at=sess_start,
                )
                return {"csv": token_presentation.format_token_stats_csv(snap)}
            finally:
                token_stats._local_tz = prev_local_tz
                token_stats.clear_token_stats_cache()
        raise ValueError(f"Unsupported csv_export kind: {kind}")

    raise ValueError(f"Unsupported suite3 op: {op}")


# ---------------------------------------------------------------------------
# Suite 6: Loopback HTTP/SSE Proxy (Python Oracle)
# ---------------------------------------------------------------------------


def _py_usage_dict(usage: Any) -> dict[str, Any] | None:
    if usage is None:
        return None
    return {
        "input_tokens": int(usage.input_tokens),
        "output_tokens": int(usage.output_tokens),
        "cache_read_tokens": int(usage.cache_read_tokens),
        "cache_write_tokens": int(usage.cache_write_tokens),
        "reasoning_tokens": int(usage.reasoning_tokens),
        "requests": int(usage.requests),
        "reasoning_included_in_output": usage.reasoning_included_in_output,
    }


def _py_headers_list(raw: Any) -> list[tuple[str, str]]:
    if isinstance(raw, list):
        return [(str(item[0]), str(item[1])) for item in raw if isinstance(item, list) and len(item) >= 2]
    if isinstance(raw, dict):
        return [(str(k), str(v)) for k, v in raw.items()]
    return []


def _py_build_metered_account(raw: dict[str, Any]) -> Any:
    from token_plan_monitor.metered.models import MeteredAccountConfig

    return MeteredAccountConfig.from_dict(raw)


def _py_suite6(fixture: dict[str, Any]) -> dict[str, Any]:
    import hmac

    from token_plan_monitor.core.models import ConfigurationError
    from token_plan_monitor.metered.models import MeteredLedgerEvent
    from token_plan_monitor.metered.providers import resolve_account_upstream_url
    from token_plan_monitor.metered.proxy import (
        ProxyAccountRoute,
        _SSEUsageAccumulator,
        _extract_bearer_token,
        _is_allowed_loopback_host,
        _maybe_inject_stream_usage,
        extract_usage_from_payload,
        parse_proxy_route_path,
        resolve_target_url,
    )

    op = fixture["op"]
    inp = fixture["input"]

    if op == "parse_route":
        res = parse_proxy_route_path(inp.get("raw_path", ""))
        if res is None:
            return {"parsed": None}
        acct_id, rest_path, query = res
        return {
            "parsed": {
                "account_id": acct_id,
                "rest_path": rest_path,
                "query": query,
            }
        }

    if op == "resolve_target_url":
        acct = _py_build_metered_account(inp["account"])
        headers = dict(_py_headers_list(inp.get("headers")))
        try:
            upstream = resolve_account_upstream_url(acct.provider, acct.base_url, anthropic=False)
        except ConfigurationError:
            return {"ok": False, "category": "configuration"}
        try:
            anthropic_up = resolve_account_upstream_url(acct.provider, acct.base_url, anthropic=True)
        except ConfigurationError:
            anthropic_up = upstream
        route = ProxyAccountRoute(
            config=acct,
            upstream_url=upstream,
            anthropic_upstream_url=anthropic_up,
            api_key=None,
        )
        try:
            url = resolve_target_url(
                route,
                inp.get("rest_path", ""),
                inp.get("query", ""),
                headers=headers,
            )
            return {"ok": True, "url": url}
        except ConfigurationError:
            return {"ok": False, "category": "configuration"}

    if op == "host_check":
        return {"allowed": _is_allowed_loopback_host(inp.get("host"))}

    if op == "auth_check":
        hdr_list = _py_headers_list(inp.get("headers"))

        def _get_hdr(name: str) -> str | None:
            target = name.lower()
            for k, v in hdr_list:
                if k.lower() == target:
                    return v
            return None

        if not _is_allowed_loopback_host(_get_hdr("Host")):
            return {"status": 403}
        if _get_hdr("Origin") is not None or _get_hdr("Sec-Fetch-Site") is not None:
            return {"status": 403}
        acct = _py_build_metered_account(inp["account"])
        api_key = inp.get("api_key")
        expected_token = (inp.get("proxy_token") or "").strip() or None
        if acct.proxy_inject_key or not acct.allow_unauthenticated_passthrough:
            if not expected_token:
                return {"status": 503}
            if acct.proxy_inject_key:
                candidates = [
                    _get_hdr("X-TPM-Proxy-Token"),
                    _get_hdr("x-api-key"),
                    _extract_bearer_token(_get_hdr("Authorization")),
                ]
            else:
                candidates = [_get_hdr("X-TPM-Proxy-Token")]
            matched = any(
                isinstance(cand, str)
                and cand.strip()
                and hmac.compare_digest(cand.strip(), expected_token)
                for cand in candidates
            )
            if not matched:
                return {"status": 401}
        if acct.proxy_inject_key and not (isinstance(api_key, str) and api_key.strip()):
            return {"status": 503}
        return {"status": 200}

    if op == "maybe_inject_stream":
        rest_path = inp.get("rest_path", "")
        if "prefix" in inp:
            prefix = inp["prefix"].encode("utf-8")
            filler = b"a" * int(inp.get("filler_bytes", 0))
            suffix = inp.get("suffix", "").encode("utf-8")
            body = prefix + filler + suffix
        else:
            body = inp.get("body", "").encode("utf-8")
        out_body, model, is_stream = _maybe_inject_stream_usage(body, rest_path)
        include_usage = None
        if len(out_body) <= 2 * 1024 * 1024:
            try:
                parsed = json.loads(out_body.decode("utf-8"))
                if isinstance(parsed, dict) and isinstance(parsed.get("stream_options"), dict):
                    val = parsed["stream_options"].get("include_usage")
                    if isinstance(val, bool):
                        include_usage = val
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
        forwarded_json = None
        if inp.get("return_json", False):
            try:
                forwarded_json = json.loads(out_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                forwarded_json = None
        return {
            "model": model,
            "is_stream": is_stream,
            "mutated": out_body != body,
            "include_usage": include_usage,
            "orig_len": len(body),
            "out_len": len(out_body),
            "forwarded_json": forwarded_json,
        }

    if op == "extract_usage":
        model, usage = extract_usage_from_payload(inp.get("payload"))
        return {"model": model, "usage": _py_usage_dict(usage)}

    if op == "sse_stream":
        acc = _SSEUsageAccumulator(fallback_model=inp.get("fallback_model"))
        if "chunks_hex" in inp:
            for hx in inp["chunks_hex"]:
                acc.feed_bytes(bytes.fromhex(hx.strip()))
        else:
            for ch in inp.get("chunks", []):
                if isinstance(ch, str):
                    acc.feed_bytes(ch.encode("utf-8"))
                elif isinstance(ch, dict) and "repeat_byte" in ch:
                    b = ch.get("byte", "x").encode("utf-8")[:1] or b"x"
                    acc.feed_bytes(b * int(ch["repeat_byte"]))
        model, usage = acc.finish(aborted=bool(inp.get("aborted", False)))
        return {
            "model": model,
            "has_usage": acc.has_usage,
            "aborted": acc.aborted,
            "usage": _py_usage_dict(usage),
        }

    if op == "spool_replay_dedup":
        seen: set[str] = set()
        ids: list[str] = []
        for line in inp.get("lines", []):
            ev = MeteredLedgerEvent.from_line(str(line).strip())
            if ev is not None and ev.event_id.strip() and ev.event_id not in seen:
                seen.add(ev.event_id)
                ids.append(ev.event_id)
        return {"count": len(ids), "event_ids": ids}

    raise ValueError(f"Unsupported suite6 op: {op}")


# ---------------------------------------------------------------------------
# Suite 4: 14 Agents, Orca Read-Only SQLite/Fusion, FSM, Grouping, Notices
# ---------------------------------------------------------------------------


def _s4_dt_to_iso_z(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    utc = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    if utc.microsecond == 0:
        return utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def _s4_parse_opt_dt(raw: Any) -> datetime | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_iso_utc(str(raw))


def _s4_parse_session(raw: dict[str, Any]) -> Any:
    from token_plan_monitor.agent.models import AgentSession

    upd = _s4_parse_opt_dt(raw.get("updated_at")) or datetime.fromtimestamp(0, tz=UTC)
    return AgentSession(
        agent_id=str(raw.get("agent_id", "")),
        label=str(raw.get("label", "")),
        phase=str(raw.get("phase", "")),
        source=str(raw.get("source", "")),
        session_key=str(raw.get("session_key", "")),
        detail=str(raw.get("detail", "")),
        started_at=_s4_parse_opt_dt(raw.get("started_at")),
        updated_at=upd,
        pid=int(raw["pid"]) if raw.get("pid") is not None else None,
        is_subagent=bool(raw.get("is_subagent", False)),
        parent_session_id=raw.get("parent_session_id") or None,
        subagent_id=raw.get("subagent_id") or None,
        subagent_type=str(raw.get("subagent_type", "")),
        host_app=str(raw.get("host_app", "")),
        workspace_label=str(raw.get("workspace_label", "")),
        orca_session_id=raw.get("orca_session_id") or None,
        parent_orca_session_id=raw.get("parent_orca_session_id") or None,
    )


def _s4_session_to_json(s: Any) -> dict[str, Any]:
    return {
        "agent_id": s.agent_id,
        "label": s.label,
        "phase": s.phase,
        "source": s.source,
        "session_key": s.session_key,
        "detail": s.detail,
        "started_at": _s4_dt_to_iso_z(s.started_at),
        "updated_at": _s4_dt_to_iso_z(s.updated_at),
        "pid": s.pid,
        "is_subagent": s.is_subagent,
        "parent_session_id": s.parent_session_id,
        "subagent_id": s.subagent_id,
        "subagent_type": s.subagent_type,
        "host_app": s.host_app,
        "workspace_label": s.workspace_label,
        "orca_session_id": s.orca_session_id,
        "parent_orca_session_id": s.parent_orca_session_id,
    }


def _py_suite4(fixture: dict[str, Any]) -> dict[str, Any]:
    import sqlite3
    import uuid

    from token_plan_monitor.agent.activity import merge_agent_signals
    from token_plan_monitor.agent.detector import ProcessActivityTracker, match_process
    from token_plan_monitor.agent.grouping import (
        format_elapsed,
        group_agent_sessions,
        session_status_text,
        subagent_display_role,
        visible_hud_sessions,
    )
    from token_plan_monitor.agent.models import (
        AGENT_CATALOG,
        AGENT_CATALOG_BY_ID,
        AGENT_CATALOG_VERSION,
        DEFAULT_ENABLED_AGENTS,
        V2_AUTO_ENABLED_AGENTS,
        AgentActivitySnapshot,
        AgentPreferences,
        CustomAgentSpec,
        agent_brand_icon_id,
        agent_display_label,
        agent_sf_symbol,
        format_custom_patterns,
        parse_custom_patterns,
    )
    from token_plan_monitor.agent.notifications import evaluate_agent_notifications, id_matches
    from token_plan_monitor.agent.orca_fusion import (
        merge_orca_sessions,
        resolve_authoritative_orca_parent,
    )
    from token_plan_monitor.core.agent_prefs import migrate_agent_preferences_dict
    from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
    from token_plan_monitor.core.orca_orchestration import OrcaOrchestrationCache
    from token_plan_monitor.core.orca_sqlite import extract_lease_meta
    from token_plan_monitor.core.process_utils import ProcessSample

    op = fixture["op"]
    inp = fixture.get("input") or {}

    if op == "catalog_info":
        entries = [
            {
                "agent_id": e.agent_id,
                "label": e.label,
                "short_label": e.short_label,
                "sf_symbol": e.sf_symbol,
                "default_enabled": e.default_enabled,
                "supports_claude_hook": e.supports_claude_hook,
                "process_names": list(e.process_names),
                "arg_markers": list(e.arg_markers),
                "cpu_active_threshold": e.cpu_active_threshold,
                "is_ide_host": e.is_ide_host,
                "brand_icon": e.brand_icon,
            }
            for e in AGENT_CATALOG
        ]
        lookup_id = str(inp.get("lookup_id") or "")
        custom_raw = str(inp.get("custom_patterns") or "")
        try:
            specs = parse_custom_patterns(custom_raw)
            custom_json: dict[str, Any] = {
                "ok": True,
                "formatted": format_custom_patterns(specs),
                "specs": [s.to_dict() for s in specs],
            }
        except ValueError:
            custom_json = {"ok": False}
        raw_prefs = inp.get("prefs_raw")
        if isinstance(raw_prefs, dict):
            migrated_dict, migrated = migrate_agent_preferences_dict(raw_prefs)
            enabled_agents = list(AgentPreferences.from_dict(migrated_dict).enabled_agents)
        else:
            migrated = False
            enabled_agents = list(AgentPreferences().enabled_agents)
        return {
            "catalog_version": AGENT_CATALOG_VERSION,
            "count": len(AGENT_CATALOG),
            "default_enabled_agents": list(DEFAULT_ENABLED_AGENTS),
            "v2_auto_enabled_agents": list(V2_AUTO_ENABLED_AGENTS),
            "entries": entries,
            "lookup": None
            if not lookup_id
            else {
                "display_label": agent_display_label(lookup_id, short=False),
                "short_label": agent_display_label(lookup_id, short=True),
                "sf_symbol": agent_sf_symbol(lookup_id),
                "brand_icon": agent_brand_icon_id(lookup_id),
            },
            "custom": custom_json,
            "migrated": migrated,
            "enabled_agents": enabled_agents,
        }

    if op == "match_process":
        enabled_ids = inp.get("enabled_agents")
        if enabled_ids is None:
            enabled_entries = list(AGENT_CATALOG)
        else:
            enabled_entries = [AGENT_CATALOG_BY_ID[a] for a in enabled_ids if a in AGENT_CATALOG_BY_ID]
        custom_specs = [
            s
            for item in (inp.get("custom_agents") or [])
            if (s := CustomAgentSpec.from_dict(item)) is not None
        ]
        results = []
        for raw in inp.get("samples") or []:
            sample = ProcessSample(
                pid=int(raw["pid"]),
                ppid=int(raw["ppid"]),
                cpu_percent=float(raw["cpu_percent"]),
                comm=str(raw["comm"]),
                args=str(raw.get("args", "")),
            )
            matched = match_process(sample, enabled_entries, custom_specs)
            if matched is None:
                results.append({"pid": sample.pid, "matched": False})
            else:
                aid, label, thresh, is_ide = matched
                results.append(
                    {
                        "pid": sample.pid,
                        "matched": True,
                        "agent_id": aid,
                        "label": label,
                        "cpu_threshold": thresh,
                        "is_ide_host": is_ide,
                    }
                )
        return {"results": results}

    if op == "process_tracker":
        raw_prefs = inp.get("prefs")
        if isinstance(raw_prefs, dict):
            migrated_dict, _ = migrate_agent_preferences_dict(raw_prefs)
            prefs = AgentPreferences.from_dict(migrated_dict)
        else:
            prefs = AgentPreferences()
        tracker = ProcessActivityTracker()
        out_ticks = []
        for tick in inp["ticks"]:
            now = _parse_iso_utc(tick["now"])
            samples = [
                ProcessSample(
                    pid=int(raw["pid"]),
                    ppid=int(raw["ppid"]),
                    cpu_percent=float(raw["cpu_percent"]),
                    comm=str(raw["comm"]),
                    args=str(raw.get("args", "")),
                )
                for raw in (tick.get("samples") or [])
            ]
            sessions, _ = tracker.evaluate(samples, prefs, now)
            sessions.sort(key=lambda s: s.session_key)
            out_ticks.append({"sessions": [_s4_session_to_json(s) for s in sessions]})
        return {"ticks": out_ticks}

    if op == "extract_lease_meta":
        claim, live, pid, slept = extract_lease_meta(inp)
        return {
            "claim_status": claim,
            "lease_live": live,
            "owner_pid": pid,
            "slept_at_ms": slept,
        }

    if op == "orca_sqlite_discovery":
        now_utc = _parse_iso_utc(inp["now"])
        unicode_path = bool(inp.get("unicode_path", False))
        folder = (
            f"tpm-orca-中文测试-{uuid.uuid4().hex}"
            if unicode_path
            else f"tpm-orca-oracle-{uuid.uuid4().hex}"
        )
        tmpdir = Path(tempfile.gettempdir()) / folder
        tmpdir.mkdir(parents=True, exist_ok=True)
        try:
            domain_db = tmpdir / "agent-session-domain.db"
            conn = sqlite3.connect(str(domain_db))
            try:
                conn.executescript(
                    """
                    CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT);
                    CREATE TABLE journal_items (
                        session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER,
                        turn_completed_at TEXT, payload_json TEXT, hidden INTEGER NOT NULL DEFAULT 0,
                        subagent_row TEXT, subagent_group_key TEXT, producer_parent_ref TEXT, producer_agent_id TEXT
                    );
                    CREATE TABLE journal_item_subagent_names (
                        session_id TEXT, subagent_id TEXT, hidden INTEGER NOT NULL DEFAULT 0
                    );
                    """
                )
                for row in inp.get("domain_sessions") or []:
                    conn.execute(
                        "INSERT INTO agent_session_records VALUES (?, ?, ?)",
                        (
                            row.get("session_id", ""),
                            row.get("adopted_native_id"),
                            json.dumps(row.get("record"), ensure_ascii=False),
                        ),
                    )
                for row in inp.get("journal_items") or []:
                    conn.execute(
                        "INSERT INTO journal_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            row.get("session_id", ""),
                            row.get("kind", ""),
                            row.get("lifecycle_state", ""),
                            int(row.get("ordinal", 0)),
                            row.get("turn_completed_at"),
                            json.dumps(row.get("payload") or {}, ensure_ascii=False),
                            int(row.get("hidden", 0)),
                            row.get("subagent_row"),
                            row.get("subagent_group_key"),
                            row.get("producer_parent_ref"),
                            row.get("producer_agent_id"),
                        ),
                    )
                for row in inp.get("subagent_names") or []:
                    conn.execute(
                        "INSERT INTO journal_item_subagent_names VALUES (?, ?, ?)",
                        (row.get("session_id", ""), row.get("subagent_id", ""), int(row.get("hidden", 0))),
                    )
                conn.commit()
            finally:
                conn.close()

            dispatches = inp.get("dispatches") or []
            if dispatches:
                orch_db = tmpdir / "orchestration.db"
                conn = sqlite3.connect(str(orch_db))
                try:
                    conn.executescript(
                        """
                        CREATE TABLE dispatch_contexts (
                            id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, assignee_orca_session_id TEXT,
                            creator_orca_session_id TEXT, creator_dispatch_id TEXT, status TEXT, depth INTEGER,
                            dispatched_at TEXT, completed_at TEXT, last_heartbeat_at TEXT
                        );
                        CREATE TABLE worker_dispatches (dispatch_id TEXT PRIMARY KEY, state TEXT, stage TEXT, worktree_id TEXT, start_options TEXT);
                        CREATE TABLE worker_presence (dispatch_id TEXT PRIMARY KEY, presence TEXT);
                        """
                    )
                    for d in dispatches:
                        conn.execute(
                            "INSERT INTO dispatch_contexts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                d.get("id", ""),
                                d.get("run_id", ""),
                                d.get("task_id", ""),
                                d.get("assignee", ""),
                                d.get("creator", ""),
                                d.get("creator_dispatch_id", ""),
                                d.get("status", ""),
                                int(d.get("depth", 0)),
                                d.get("dispatched_at"),
                                d.get("completed_at"),
                                d.get("last_heartbeat_at"),
                            ),
                        )
                        if "start_options" in d and d["start_options"] is not None:
                            conn.execute(
                                "INSERT INTO worker_dispatches VALUES (?, ?, ?, ?, ?)",
                                (
                                    d.get("id", ""),
                                    d.get("worker_state", ""),
                                    d.get("worker_stage", ""),
                                    d.get("worktree_id", ""),
                                    json.dumps(d["start_options"], ensure_ascii=False),
                                ),
                            )
                        if d.get("presence") is not None:
                            conn.execute(
                                "INSERT INTO worker_presence VALUES (?, ?)",
                                (d.get("id", ""), d["presence"]),
                            )
                    conn.commit()
                finally:
                    conn.close()

            lookback = float(inp.get("lookback_seconds", 180.0))
            comp_ttl = float(inp.get("completed_ttl_seconds", 15.0))
            disc = OrcaDiscoveryCache(user_data_dir=tmpdir, min_refresh_cooldown_seconds=0.0)
            acts = disc.poll_live_activities(
                now_utc, lookback_seconds=lookback, completed_ttl_seconds=comp_ttl
            )
            acts.sort(key=lambda a: a.orca_session_id)
            orch_cache = OrcaOrchestrationCache(
                user_data_dir=tmpdir, min_refresh_cooldown_seconds=0.0
            )
            orch = orch_cache.snapshot(now_utc=now_utc)
            _, index = disc.refresh_index()
            resolutions = []
            for q in inp.get("resolve_parents") or []:
                o_sid, p_orca, p_nat, role = resolve_authoritative_orca_parent(
                    orca_session_id=q.get("orca_session_id"),
                    agent_id=str(q.get("agent_id", "")),
                    native_session_id=str(q.get("native_session_id", "")),
                    orca_index=index,
                    orchestration=orch,
                )
                resolutions.append(
                    {
                        "orca_session_id": o_sid,
                        "parent_orca_session_id": p_orca,
                        "parent_native_session_id": p_nat,
                        "role_hint": role,
                    }
                )
            side_effects = [
                name
                for name in (
                    "agent-session-domain.db-wal",
                    "agent-session-domain.db-shm",
                    "orchestration.db-wal",
                    "orchestration.db-shm",
                )
                if (tmpdir / name).exists()
            ]
            return {
                "activities": [
                    {
                        "orca_session_id": a.orca_session_id,
                        "agent_id": a.agent_id,
                        "native_session_id": a.native_session_id,
                        "phase": a.phase,
                        "detail": a.detail,
                        "workspace_label": a.workspace_label,
                        "owner_pid": a.owner_pid,
                        "parent_orca_session_id": a.parent_orca_session_id,
                        "subagent_group_key": a.subagent_group_key,
                    }
                    for a in acts
                ],
                "parent_resolutions": resolutions,
                "wal_shm_side_effects": side_effects,
            }
        finally:
            import shutil

            shutil.rmtree(tmpdir, ignore_errors=True)

    if op == "orca_fusion":
        merged = {s.session_key: s for s in (_s4_parse_session(x) for x in (inp.get("merged") or []))}
        prev_by_key = {s.session_key: s for s in (_s4_parse_session(x) for x in (inp.get("prev") or []))}
        orca_sessions = [_s4_parse_session(x) for x in (inp.get("orca_sessions") or [])]
        merge_orca_sessions(orca_sessions, prev_by_key, merged)
        return {"merged": [_s4_session_to_json(merged[k]) for k in sorted(merged)]}

    if op == "merge_agent_signals":
        raw_prefs = inp.get("prefs")
        if isinstance(raw_prefs, dict):
            migrated_dict, _ = migrate_agent_preferences_dict(raw_prefs)
            prefs = AgentPreferences.from_dict(migrated_dict)
        else:
            prefs = AgentPreferences()
        dwell = float(inp.get("completed_dwell_seconds", 8.0))
        grace = float(inp.get("exit_grace_seconds", 2.5))
        prev = None
        out_ticks = []
        for tick in inp["ticks"]:
            now = _parse_iso_utc(tick["now"])
            hooks = [_s4_parse_session(x) for x in (tick.get("hooks") or [])]
            procs = [_s4_parse_session(x) for x in (tick.get("processes") or [])]
            logs = [_s4_parse_session(x) for x in (tick.get("logs") or [])]
            snap = merge_agent_signals(
                hooks,
                procs,
                prefs,
                prev,
                now,
                log_sessions=logs,
                completed_dwell_seconds=dwell,
                exit_grace_seconds=grace,
            )
            out_ticks.append(
                {
                    "has_live_activity": snap.has_live_activity,
                    "primary_phase": snap.primary_phase,
                    "tray_activity": snap.tray_activity,
                    "sessions": [_s4_session_to_json(s) for s in snap.sessions],
                }
            )
            prev = snap
        return {"ticks": out_ticks}

    if op == "grouping":
        sessions = tuple(_s4_parse_session(x) for x in (inp.get("sessions") or []))
        include_idle = bool(inp.get("include_idle", False))
        compact = bool(inp.get("compact", False))
        now_opt = _s4_parse_opt_dt(inp.get("now"))
        snap = AgentActivitySnapshot(sessions=sessions, observed_at=now_opt)
        visible = visible_hud_sessions(snap, include_idle=include_idle)
        groups = group_agent_sessions(snap, include_idle=include_idle)
        elapsed_out = (
            format_elapsed(_s4_parse_opt_dt(inp["elapsed_started_at"]), now=now_opt)
            if ("elapsed_started_at" in inp and now_opt is not None)
            else ""
        )
        return {
            "visible_keys": [s.session_key for s in visible],
            "elapsed": elapsed_out,
            "groups": [
                {
                    "group_key": g.group_key,
                    "agent_id": g.agent_id,
                    "effective_phase": g.effective_phase,
                    "display_phase_expanded": g.display_phase(collapsed=False),
                    "display_phase_collapsed": g.display_phase(collapsed=True),
                    "has_waiting_subagent": g.has_waiting_subagent,
                    "parent_title": g.parent_title(short=False),
                    "parent_title_short": g.parent_title(short=True),
                    "conversation_id": g.conversation_id,
                    "conversation_tag": g.conversation_tag,
                    "parent_waiting_subagents": g.parent_waiting_subagents,
                    "host_app": g.host_app,
                    "workspace_label": g.workspace_label,
                    "parent_status": None
                    if g.parent is None
                    else session_status_text(
                        g.parent, compact=compact, waiting_for_subagents=g.parent_waiting_subagents
                    ),
                    "subagents": [
                        {
                            "session_key": sub.session_key,
                            "phase": sub.phase,
                            "role": subagent_display_role(sub),
                            "status": session_status_text(sub, compact=compact, waiting_for_subagents=False),
                        }
                        for sub in g.subagents
                    ],
                }
                for g in groups
            ],
        }

    if op == "notifications":
        raw_prefs = inp.get("prefs")
        if isinstance(raw_prefs, dict):
            migrated_dict, _ = migrate_agent_preferences_dict(raw_prefs)
            prefs = AgentPreferences.from_dict(migrated_dict)
        else:
            prefs = AgentPreferences()
        id_checks = [id_matches(str(a), str(b)) for a, b in (inp.get("id_pairs") or [])]
        prev = None
        cooldowns: dict[tuple[str, ...], datetime] = {}
        out_ticks = []
        for tick in inp.get("ticks") or []:
            now = _parse_iso_utc(tick["now"])
            cur = AgentActivitySnapshot(
                sessions=tuple(_s4_parse_session(x) for x in (tick.get("sessions") or [])),
                observed_at=now,
            )
            events, next_cd = evaluate_agent_notifications(prev, cur, prefs, cooldowns, now)
            out_ticks.append(
                {
                    "events": [
                        {
                            "category": e.category,
                            "agent_id": e.agent_id,
                            "label": e.label,
                            "session_key": e.session_key,
                            "detail": e.detail,
                            "is_subagent": e.is_subagent,
                            "subagent_type": e.subagent_type,
                            "host_app": e.host_app,
                            "workspace_label": e.workspace_label,
                        }
                        for e in events
                    ],
                    "cooldown_count": len(next_cd),
                }
            )
            cooldowns = next_cd
            prev = cur
        return {"id_checks": id_checks, "ticks": out_ticks}

    if op == "snapshot_props":
        sessions = tuple(_s4_parse_session(x) for x in (inp.get("sessions") or []))
        snap = AgentActivitySnapshot(
            sessions=sessions, observed_at=_s4_parse_opt_dt(inp.get("observed_at"))
        )
        return {
            "has_live_activity": snap.has_live_activity,
            "primary_phase": snap.primary_phase,
            "tray_activity": snap.tray_activity,
            "main_count": len(snap.main_sessions),
            "subagent_count": len(snap.subagent_sessions),
            "active_count": len(snap.active_sessions),
            "waiting_count": len(snap.waiting_sessions),
            "running_count": len(snap.running_sessions),
            "standby_count": len(snap.standby_sessions),
            "idle_count": len(snap.idle_sessions),
            "structural_key": [list(t) for t in snap.structural_key()],
        }

    raise ValueError(f"Unsupported suite4 op: {op}")


# ---------------------------------------------------------------------------
# Suite Registry & Exact Diff Engine
# ---------------------------------------------------------------------------

SUITES: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "suite1_providers": ("suite1-provider", _py_suite1),
    "suite2_metered_readers": ("suite2-metered-readers", _py_suite2),
    "suite3_reconciler_stats": ("suite3-reconciler-stats", _py_suite3),
    "suite4_agents_orca": ("suite4-agents-orca", _py_suite4),
    "suite5_hookup": ("suite5-hookup", _py_suite5),
    "suite6_proxy": ("suite6-proxy", _py_suite6),
}


def _values_equal(py_val: Any, rs_val: Any) -> bool:
    if type(py_val) is bool or type(rs_val) is bool:
        return type(py_val) is type(rs_val) and py_val == rs_val
    if isinstance(py_val, (int, float)) and isinstance(rs_val, (int, float)):
        return py_val == rs_val or abs(float(py_val) - float(rs_val)) <= 1e-12
    if type(py_val) is not type(rs_val):
        return False
    if isinstance(py_val, dict):
        if set(py_val.keys()) != set(rs_val.keys()):
            return False
        return all(_values_equal(py_val[k], rs_val[k]) for k in py_val)
    if isinstance(py_val, list):
        if len(py_val) != len(rs_val):
            return False
        return all(_values_equal(a, b) for a, b in zip(py_val, rs_val))
    return py_val == rs_val


def _default_oracle_bin() -> Path:
    exe = "tpm-oracle.exe" if sys.platform == "win32" else "tpm-oracle"
    return REPO_ROOT / "rust" / "target" / "release" / exe


def _run_rust_oracle(oracle_bin: Path, subcmd: str, fixture_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [str(oracle_bin), subcmd, "--file", str(fixture_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"tpm-oracle {subcmd} failed (exit {proc.returncode}) on {fixture_path.name}: {proc.stderr.strip()}"
        )
    return json.loads(proc.stdout)


def _format_diff(py_out: Any, rs_out: Any, label: str) -> str:
    py_lines = json.dumps(py_out, ensure_ascii=False, indent=2, sort_keys=True).splitlines(keepends=True)
    rs_lines = json.dumps(rs_out, ensure_ascii=False, indent=2, sort_keys=True).splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(py_lines, rs_lines, fromfile=f"python/{label}", tofile=f"rust/{label}")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Golden Oracle Python <-> Rust exact diff runner")
    parser.add_argument("--suite", action="append", choices=sorted(SUITES), help="Suite(s) to execute")
    parser.add_argument("--all", action="store_true", help="Run all registered suites")
    parser.add_argument("--oracle-bin", type=Path, default=_default_oracle_bin(), help="Path to tpm-oracle binary")
    parser.add_argument("--golden-dir", type=Path, default=REPO_ROOT / "rust" / "golden", help="Golden fixtures root")
    args = parser.parse_args(argv)

    selected = list(SUITES) if (args.all or not args.suite) else list(dict.fromkeys(args.suite))
    if not args.oracle_bin.is_file():
        print(f"ERROR: tpm-oracle binary not found at {args.oracle_bin}", file=sys.stderr)
        print("Build it with: cargo build --manifest-path rust/Cargo.toml --release -p tpm-oracle", file=sys.stderr)
        return 1

    total_fixtures = 0
    total_diffs = 0
    for suite_name in selected:
        subcmd, py_fn = SUITES[suite_name]
        suite_dir = args.golden_dir / suite_name
        fixture_paths = sorted(suite_dir.glob("*.json"))
        if not fixture_paths:
            print(f"ERROR: no JSON fixtures found in {suite_dir}", file=sys.stderr)
            return 1
        suite_diffs = 0
        for fpath in fixture_paths:
            total_fixtures += 1
            fixture = json.loads(fpath.read_text(encoding="utf-8"))
            py_out = py_fn(fixture)
            rs_out = _run_rust_oracle(args.oracle_bin, subcmd, fpath)
            if not _values_equal(py_out, rs_out):
                suite_diffs += 1
                total_diffs += 1
                print(f"DIFF [{suite_name}/{fpath.name}] ({fixture.get('op')}):")
                print(_format_diff(py_out, rs_out, f"{suite_name}/{fpath.name}"))
        print(f"[{suite_name}] {len(fixture_paths)} fixtures, {suite_diffs} diff")

    print(f"TOTAL: {total_fixtures} fixtures, {total_diffs} diff")
    return 0 if total_diffs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
