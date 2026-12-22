"""Pure hookup source aggregation, endpoint preset derivation, and proxy fill rules."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

from ..providers import get_provider
from .brand_icons import metered_account_brand_icon, provider_brand_icon
from .claude_code import MIMO_TOKEN_PLAN_HOSTS, metered_proxy_anthropic_url
from .codex_cli import metered_proxy_openai_url
from .hookup_state import HOOKUP_TO_METERED_PROVIDER, metered_proxy_url_for_target
from .hookup_targets import GENERIC_HOOKUP_TARGET_IDS, HOOKUP_TARGET_ORDER, get_hookup_target
from .models import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO, QueryError, Settings
from .plan_presentation import disambiguate_titles
from .presentation import PLAN_LABELS

PLAN_ENDPOINT_PRESETS: dict[str, tuple[tuple[str, str], ...]] = {
    PROVIDER_VOLCENGINE: (("自定义或选择套餐…", ""), ("Agent Plan（/api/plan/v3）", "agent_plan"), ("Coding Plan（/api/coding/v3）", "coding_plan")),
    PROVIDER_BAILIAN: (("Token Plan（compatible-mode）", "token_plan"), ("Coding Plan（coding.dashscope）", "coding_plan")),
}
_VALID_PLAN_TYPES = {PROVIDER_VOLCENGINE: frozenset(("agent_plan", "coding_plan")), PROVIDER_BAILIAN: frozenset(("token_plan", "coding_plan")), PROVIDER_XIAOMI_MIMO: frozenset(("token_plan",))}
_METERED_TO_HOOKUP = {v: k for k, v in HOOKUP_TO_METERED_PROVIDER.items()}
AK_SK_INFERENCE_KEY_HINT = "监控 AK/SK 与推理 Key 独立，请确认下方 API Key"
MIMO_REUSE_CHECKBOX_LABEL = "复用已保存的 Token Plan 监控 Key（tp-…，仅限官方域名）"


@dataclass(frozen=True)
class MeteredSourceInfo:
    account_id: str
    provider: str
    label: str
    enabled: bool = True
    proxy_inject_key: bool = False
    allow_unauthenticated_passthrough: bool = False


@dataclass(frozen=True)
class HookupSourceOption:
    source_id: str
    kind: str
    label: str
    provider: str = ""
    account_id: str = ""
    account_label: str = ""
    region: str = ""
    plan_type: str = ""
    icon_id: str | None = None
    metered_info: MeteredSourceInfo | None = None


@dataclass(frozen=True)
class HookupPreset:
    target_id: str
    provider: str
    account_id: str = ""
    account_label: str = ""
    region: str = ""
    plan_type: str = ""
    base_url: str = ""
    wire_api: str = ""
    api_mode: str = ""
    auth_style: str = ""
    api_key: str = ""
    is_metered_proxy: bool = False
    supports_mimo_key_reuse: bool = False
    key_hint: str = ""
    feedback_message: str = ""
    feedback_tone: str = "ok"


def is_mimo_official_token_plan_url(base_url: str) -> bool:
    if not base_url or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base_url) or "?" in base_url or "#" in base_url:
        return False
    try:
        p = urlsplit(base_url)
    except ValueError:
        return False
    return (
        p.scheme.lower() == "https"
        and not p.query
        and not p.fragment
        and p.username is None
        and p.password is None
        and p.port is None
        and "@" not in p.netloc
        and (p.hostname or "").lower() in MIMO_TOKEN_PLAN_HOSTS
    )


def resolve_scoped_hookup_account_id(settings: Settings | None, provider: str, account_id: str | None) -> str | None:
    if not account_id or not provider or settings is None:
        return None
    return account_id if any(a.account_id == account_id and a.provider == provider for a in settings.effective_accounts()) else None


def is_reusable_mimo_monitor_key(secret: str | None) -> bool:
    clean = (secret or "").strip()
    return bool(clean) and not clean.lower().startswith("sk-")


def load_reusable_mimo_key(storage: Any, account_id: str) -> str | None:
    try:
        creds = storage.load_credentials(PROVIDER_XIAOMI_MIMO, account_id=account_id or None)
    except (QueryError, TypeError):
        return None
    secret = getattr(creds, "secret_access_key", None) or getattr(creds, "secret_key", None)
    return str(secret).strip() if isinstance(secret, str) and is_reusable_mimo_monitor_key(secret) else None


def mimo_reuse_confirm_line(account_label: str, base_url: str) -> str:
    host = (urlsplit((base_url or "").strip()).hostname or "").lower()
    return f"凭据来源：复用账号「{account_label or get_provider(PROVIDER_XIAOMI_MIMO).label}」已保存的 Token Plan 监控 Key（仅限官方域名 {host}）"


def resolve_plan_push(account: Any, target_id: str, states: Sequence[Any], *, snapshot: Any = None) -> tuple[str, str, str, str] | None:
    if account is None or not getattr(account, "enabled", True):
        return None
    prov = getattr(account, "provider", "")
    if target_id not in HOOKUP_TARGET_ORDER or not prov or not get_provider(prov).supports_claude_hookup:
        return None
    aid = getattr(account, "account_id", "") or ""
    pt = str(getattr(snapshot, "plan_type", "") or getattr(account, "plan_type", "") or "").strip() or resolve_active_plan_type(prov, states, account_id=aid or None, plan_scope=getattr(account, "plan_scope", ""))
    return prov, aid, pt, (f"plan:{aid}:{pt}" if (aid and pt) else (f"plan:{aid}" if aid else "manual"))


def collect_plan_states(single: Any, multi: Any) -> tuple[Any, ...]:
    return tuple(it for it in (single, *(getattr(multi, "items", ()) or ())) if it is not None)


def metered_source_infos_from_state(metered_state: Any, *, excluded_ids: Collection[str] = ()) -> tuple[MeteredSourceInfo, ...]:
    if metered_state is None:
        return ()
    excluded, out = set(excluded_ids), []
    for item in getattr(metered_state, "accounts", ()) or ():
        cfg = getattr(item, "config", None)
        aid = getattr(cfg, "account_id", "") if cfg is not None else ""
        if aid and aid not in excluded:
            out.append(MeteredSourceInfo(account_id=aid, provider=str(getattr(cfg, "provider", "") or ""), label=str(getattr(cfg, "label", "") or aid), enabled=bool(getattr(cfg, "enabled", True)), proxy_inject_key=bool(getattr(cfg, "proxy_inject_key", False)), allow_unauthenticated_passthrough=bool(getattr(cfg, "allow_unauthenticated_passthrough", False))))
    return tuple(out)


def resolve_account_region(settings: Settings | None, provider: str, *, account_id: str | None = None) -> str:
    spec = get_provider(provider)
    if settings is not None:
        accts = settings.effective_accounts()
        if account_id and (exact := next((a for a in accts if a.account_id == account_id and a.region), None)):
            return exact.region
        if match := next((a for a in accts if a.provider == provider and a.enabled and a.region), None) or next((a for a in accts if a.provider == provider and a.region), None):
            return match.region
        if settings.provider == provider and settings.region:
            return settings.region
    return spec.default_region


def resolve_active_plan_type(provider: str, states: Sequence[Any] = (), *, account_id: str | None = None, explicit_plan_type: str = "", plan_scope: str = "") -> str:
    valid = _VALID_PLAN_TYPES.get(provider)
    if explicit_plan_type and (valid is None or explicit_plan_type in valid):
        return explicit_plan_type
    for item in states:
        if item is None or getattr(item, "provider", "") != provider or (account_id and getattr(item, "account_id", "") != account_id):
            continue
        pt = str(getattr(getattr(item, "snapshot", None), "plan_type", "") or getattr(item, "plan_type", "") or "").strip()
        if pt and (valid is None or pt in valid):
            return pt
    return plan_scope if plan_scope and plan_scope != "all" and (valid is None or plan_scope in valid) else ""


def resolve_metered_proxy_fill(
    target_id: str, provider: str, accounts: Sequence[MeteredSourceInfo], *,
    proxy_running: bool, proxy_port: int | None, proxy_token: str = "",
    preferred_account_id: str | None = None, api_mode: str = "", has_existing_key: bool = False,
) -> HookupPreset:
    if not proxy_running or isinstance(proxy_port, bool) or not isinstance(proxy_port, int) or proxy_port <= 0:
        return HookupPreset(target_id=target_id, provider=provider, is_metered_proxy=True, feedback_message="本地计量代理未运行，请先在「按量」页签开启", feedback_tone="warning")
    if not accounts:
        return HookupPreset(target_id=target_id, provider=provider, is_metered_proxy=True, feedback_message="暂无可用的按量账号", feedback_tone="warning")
    acct = next((a for a in accounts if preferred_account_id and a.account_id == preferred_account_id), None)
    if acct is None:
        mapped = HOOKUP_TO_METERED_PROVIDER.get(provider, provider)
        acct = next((a for a in accounts if a.provider == mapped and a.enabled), next((a for a in accounts if a.provider == mapped), next((a for a in accounts if a.enabled), accounts[0])))
    url, auth = (metered_proxy_anthropic_url(proxy_port, acct.account_id), "") if target_id == "claude" else ((metered_proxy_openai_url(proxy_port, acct.account_id), "bearer") if target_id == "codex" else (metered_proxy_url_for_target(target_id, proxy_port, acct.account_id, api_mode), "api_key"))
    tok, api_key, head = (proxy_token or "").strip(), "", f"已填入本地代理：{acct.label}（{url}）"
    if acct.proxy_inject_key:
        api_key, msg, tone = (tok, f"{head}（已填入本地代理令牌）", "ok") if tok else ("", f"{head}，但代理令牌尚未就绪，直接请求可能返回 401", "warning")
    elif acct.allow_unauthenticated_passthrough:
        msg, tone = (f"{head}（透传模式）", "ok") if has_existing_key else (f"{head}（透传模式），请填写上游 API Key（否则将返回 401）", "warning")
    else:
        msg, tone = f"{head}，当前账号未开启密钥注入且禁用透传，未携带有效密钥将返回 401", "warning"
    return HookupPreset(target_id=target_id, provider=_METERED_TO_HOOKUP.get(acct.provider, provider), account_id=acct.account_id, account_label=acct.label, base_url=url, auth_style=auth if api_key else "", api_key=api_key, is_metered_proxy=True, feedback_message=msg, feedback_tone=tone)


def build_hookup_sources(settings: Settings | None, *, plan_states: Sequence[Any] = (), metered_accounts: Sequence[MeteredSourceInfo] = (), proxy_running: bool = False) -> tuple[HookupSourceOption, ...]:
    manual, combined = HookupSourceOption(source_id="manual", kind="manual", label="手动配置"), []
    if settings is not None:
        for acct in settings.effective_accounts():
            if not acct.enabled or not get_provider(acct.provider).supports_claude_hookup:
                continue
            name, icon, pts = acct.label or get_provider(acct.provider).label, provider_brand_icon(acct.provider), []
            for st in plan_states:
                if st is not None and getattr(st, "account_id", "") == acct.account_id:
                    pt = str(getattr(getattr(st, "snapshot", None), "plan_type", "") or getattr(st, "plan_type", "") or "").strip()
                    if pt and pt not in pts:
                        pts.append(pt)
            for pt in (pts or [acct.plan_scope if acct.plan_scope and acct.plan_scope != "all" else ""]):
                sid, plabel = (f"plan:{acct.account_id}:{pt}" if pt else f"plan:{acct.account_id}"), (PLAN_LABELS.get(pt, pt) if pt else "")
                combined.append(HookupSourceOption(source_id=sid, kind="plan", label=f"套餐 · {name} · {plabel}" if plabel else f"套餐 · {name}", provider=acct.provider, account_id=acct.account_id, account_label=name, region=acct.region, plan_type=pt, icon_id=icon))
    if proxy_running:
        for m in metered_accounts:
            if m.enabled:
                combined.append(HookupSourceOption(source_id=f"proxy:{m.account_id}", kind="metered_proxy", label=f"代理 · {m.label} ({m.provider})", provider=_METERED_TO_HOOKUP.get(m.provider, ""), account_id=m.account_id, account_label=m.label, icon_id=metered_account_brand_icon(m.provider, m.account_id), metered_info=m))
    if combined:
        combined = [replace(o, label=t) for o, t in zip(combined, disambiguate_titles([o.label for o in combined], [o.source_id for o in combined]))]
    return (manual, *combined)


def derive_hookup_preset(target_id: str, option: HookupSourceOption, *, settings: Settings | None = None, plan_states: Sequence[Any] = (), api_mode: str = "", proxy_running: bool = False, proxy_port: int | None = None, proxy_token: str = "", has_existing_key: bool = False) -> HookupPreset:
    if option.kind == "metered_proxy":
        return resolve_metered_proxy_fill(target_id, option.provider, (option.metered_info,) if option.metered_info else (), proxy_running=proxy_running, proxy_port=proxy_port, proxy_token=proxy_token, preferred_account_id=option.account_id, api_mode=api_mode, has_existing_key=has_existing_key)
    if option.kind != "plan" or not option.provider:
        return HookupPreset(target_id=target_id, provider=option.provider)
    prov, spec = option.provider, get_provider(option.provider)
    region = option.region or resolve_account_region(settings, prov, account_id=option.account_id or None)
    pt = resolve_active_plan_type(prov, plan_states, account_id=option.account_id or None, explicit_plan_type=option.plan_type)
    wire, mode = "", api_mode
    if target_id == "codex":
        url, wire = spec.default_codex_base_url(region, pt), spec.default_codex_wire_api(pt)
    elif target_id in GENERIC_HOOKUP_TARGET_IDS:
        mode = api_mode or get_hookup_target(target_id).default_api_mode
        url = spec.default_hookup_base_url(region, api_mode=mode, plan_type=pt)
    else:
        url = spec.default_claude_base_url(region, pt)
    is_mimo = prov == PROVIDER_XIAOMI_MIMO
    return HookupPreset(target_id=target_id, provider=prov, account_id=option.account_id, account_label=option.account_label or spec.label, region=region, plan_type=pt, base_url=url, wire_api=wire, api_mode=mode, supports_mimo_key_reuse=is_mimo and is_mimo_official_token_plan_url(url), key_hint="" if is_mimo else AK_SK_INFERENCE_KEY_HINT)
