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
# Suite Registry & Exact Diff Engine
# ---------------------------------------------------------------------------

SUITES: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "suite1_providers": ("suite1-provider", _py_suite1),
    "suite5_hookup": ("suite5-hookup", _py_suite5),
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
