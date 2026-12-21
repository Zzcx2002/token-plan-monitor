import json

import pytest
import requests

from token_plan_monitor.core.model_catalog import (
    ModelCatalogError,
    fetch_model_ids,
    is_chat_model,
    merge_model_options,
    parse_model_ids,
    resolve_catalog_endpoint,
)
from token_plan_monitor.core.models import ConfigurationError
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.macos.layout import resolve_claude_seed
from token_plan_monitor.providers import ClaudeModelOption, get_provider


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        self.values[(service, username)] = value


class FakeResponse:
    def __init__(self, status_code=200, payload=None, raise_json=False):
        self.status_code = status_code
        self._payload = payload
        self._raise_json = raise_json

    def json(self):
        if self._raise_json:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, response=None, error=None):
        self._response = response
        self._error = error
        self.calls = []

    def get(self, url, headers=None, timeout=None, allow_redirects=None):
        self.calls.append((url, headers, timeout, allow_redirects))
        if self._error is not None:
            raise self._error
        return self._response


# --- URL derivation ---------------------------------------------------------

def test_models_url_derives_same_host_compatible_mode():
    assert resolve_catalog_endpoint("https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic", scope="claude").models_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/models")
    assert resolve_catalog_endpoint("https://token-plan.maas.qianwenaiapi.com/apps/anthropic", scope="claude").models_url == (
        "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1/models")


def test_models_url_strips_trailing_slash_and_anything_after_anthropic_path():
    assert resolve_catalog_endpoint("https://token-plan.maas.aliyuncs.com/apps/anthropic/", scope="claude").models_url == (
        "https://token-plan.maas.aliyuncs.com/compatible-mode/v1/models")
    assert resolve_catalog_endpoint("https://proxy.example.com/apps/anthropic/v1", scope="claude").models_url == (
        "https://proxy.example.com/compatible-mode/v1/models")


def test_models_url_rejects_empty_or_hostless():
    with pytest.raises(ModelCatalogError):
        resolve_catalog_endpoint("", scope="claude")
    with pytest.raises(ModelCatalogError):
        resolve_catalog_endpoint("not-a-url", scope="claude")


@pytest.mark.parametrize("base_url", [
    # Plaintext HTTP would put the Bearer key on the wire in the clear.
    "http://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
    "http://evil.example.com/apps/anthropic",
    # Userinfo smuggles the real host past a path/substring check: the key
    # would go to evil.example.com while the URL reads like a template instance.
    "https://token-plan.cn-beijing@evil.example.com/apps/anthropic",
    "https://user:pass@token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
])
def test_models_url_rejects_plaintext_http_and_userinfo(base_url):
    with pytest.raises(ModelCatalogError):
        resolve_catalog_endpoint(base_url, scope="claude")


@pytest.mark.parametrize("base_url", [
    "http://localhost:8080/apps/anthropic",
    "http://127.0.0.1/apps/anthropic",
])
def test_models_url_allows_local_debug_http(base_url):
    # Same localhost exception as the apply path (normalize_base_url).
    url = resolve_catalog_endpoint(base_url, scope="claude").models_url
    assert url.endswith("/compatible-mode/v1/models")
    assert url.startswith("http://")


# --- Chat-model filtering ---------------------------------------------------

@pytest.mark.parametrize("model_id", [
    "wan2.7-image", "wan2.7-image-pro", "wan3.0-video", "qwen-image-3.0-pro",
    "qwen-audio-3.0-tts-plus", "qwen-audio-3.0-asr-flash",
    "qwen-audio-3.0-realtime-plus", "decision-model-preview",
])
def test_non_chat_models_are_excluded(model_id):
    assert is_chat_model(model_id) is False


@pytest.mark.parametrize("model_id", [
    "auto", "qwen3.8-max", "qwen3.8-flash", "qwen4-max", "qwen4-max-preview",
    "deepseek-v4-pro", "deepseek-v4.1-flash-1017", "glm-5.3",
])
def test_chat_models_are_kept(model_id):
    assert is_chat_model(model_id) is True


# --- Payload parsing --------------------------------------------------------

def test_parse_filters_dedupes_and_preserves_order():
    payload = {"data": [
        {"id": "qwen4-max"}, {"id": "wan3.0-video"}, {"id": "auto"},
        {"id": "qwen4-max"}, {"id": "qwen-audio-3.0-tts-plus"},
        {"id": "glm-5.3"},
    ]}
    assert parse_model_ids(payload) == ("qwen4-max", "auto", "glm-5.3")


def test_parse_rejects_unsafe_ids():
    payload = {"data": [
        {"id": "bad id with spaces"}, {"id": ""}, {"id": "x" * 300},
        {"id": "ok-model"}, {"id": 42}, {"notid": "x"}, "plain-string",
    ]}
    assert parse_model_ids(payload) == ("ok-model",)


@pytest.mark.parametrize("payload", [None, [], {}, {"data": "nope"}, {"data": None}])
def test_parse_rejects_malformed_envelope(payload):
    with pytest.raises(ModelCatalogError):
        parse_model_ids(payload)


# --- Fetch ------------------------------------------------------------------

def test_fetch_sends_bearer_key_to_derived_url_and_returns_ids():
    session = FakeSession(FakeResponse(200, {"data": [{"id": "qwen4-max"}, {"id": "auto"}]}))
    ids = fetch_model_ids("https://token-plan.maas.aliyuncs.com/apps/anthropic", "sk-sp-x", session)
    assert ids == ("qwen4-max", "auto")
    url, headers, _timeout, allow_redirects = session.calls[0]
    assert url == "https://token-plan.maas.aliyuncs.com/compatible-mode/v1/models"
    assert headers["Authorization"] == "Bearer sk-sp-x"
    # A redirect could forward the Bearer key to another host.
    assert allow_redirects is False


def test_fetch_non_200_raises():
    session = FakeSession(FakeResponse(401, {}))
    with pytest.raises(ModelCatalogError):
        fetch_model_ids("https://token-plan.maas.aliyuncs.com/apps/anthropic", "k", session)


def test_fetch_network_error_raises():
    session = FakeSession(error=requests.ConnectionError("boom"))
    with pytest.raises(ModelCatalogError):
        fetch_model_ids("https://token-plan.maas.aliyuncs.com/apps/anthropic", "k", session)


def test_fetch_bad_json_raises():
    session = FakeSession(FakeResponse(200, raise_json=True))
    with pytest.raises(ModelCatalogError):
        fetch_model_ids("https://token-plan.maas.aliyuncs.com/apps/anthropic", "k", session)


def test_fetch_empty_chat_list_raises():
    session = FakeSession(FakeResponse(200, {"data": [{"id": "wan3.0-video"}]}))
    with pytest.raises(ModelCatalogError):
        fetch_model_ids("https://token-plan.maas.aliyuncs.com/apps/anthropic", "k", session)


# --- Merge ------------------------------------------------------------------

def test_merge_keeps_curated_labels_and_appends_new_models():
    static = (
        ClaudeModelOption("auto", "auto · 按请求自动匹配"),
        ClaudeModelOption("qwen3.8-max", "qwen3.8-max · 推理/视觉理解"),
        ClaudeModelOption("qwen3.8-flash", "qwen3.8-flash · 推理/视觉理解", lightweight=True),
    )
    fetched = ("qwen3.8-flash", "qwen4-max", "auto", "qwen3.8-max", "qwen4-flash")
    merged = merge_model_options(static, fetched)
    assert [o.id for o in merged] == ["auto", "qwen3.8-max", "qwen3.8-flash", "qwen4-max", "qwen4-flash"]
    by_id = {o.id: o for o in merged}
    assert by_id["auto"].label == "auto · 按请求自动匹配"
    assert by_id["qwen3.8-flash"].lightweight is True
    # New models get plain labels and an inferred lightweight flag.
    assert by_id["qwen4-max"].label == "qwen4-max"
    assert by_id["qwen4-max"].lightweight is False   # "-max" is heavy
    assert by_id["qwen4-flash"].lightweight is True


def test_merge_drops_retired_models():
    static = (ClaudeModelOption("auto", "auto"), ClaudeModelOption("old-model", "old-model"))
    merged = merge_model_options(static, ("auto",))
    assert [o.id for o in merged] == ["auto"]


def test_merge_empty_fetch_keeps_nothing_but_caller_guard_preserves_static():
    # merge itself returns the live set (empty here); the UI only calls it when
    # the cache is non-empty, so the static catalogue is never wiped.
    static = (ClaudeModelOption("auto", "auto"),)
    assert merge_model_options(static, ()) == ()


# --- Storage cache ----------------------------------------------------------

def test_catalog_round_trip_and_provider_isolation(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    assert storage.load_model_catalog("bailian") == ()
    storage.save_model_catalog("bailian", ("auto", "qwen4-max"))
    assert storage.load_model_catalog("bailian") == ("auto", "qwen4-max")
    assert storage.load_model_catalog("volcengine") == ()
    storage.save_model_catalog("volcengine", ("other",))
    assert storage.load_model_catalog("bailian") == ("auto", "qwen4-max")
    assert storage.load_model_catalog("volcengine") == ("other",)


def test_catalog_rejects_unknown_provider(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    with pytest.raises(ConfigurationError):
        storage.save_model_catalog("nope", ("auto",))


def test_corrupt_catalog_falls_back_to_empty(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    storage.models_path.write_text("{not json", encoding="utf-8")
    assert storage.load_model_catalog("bailian") == ()
    storage.models_path.write_text(json.dumps({"schema_version": 999, "providers": {}}), encoding="utf-8")
    assert storage.load_model_catalog("bailian") == ()


def test_catalog_load_filters_unsafe_ids(tmp_path):
    storage = Storage(tmp_path, FakeKeyring())
    storage.models_path.write_text(json.dumps({
        "schema_version": 1,
        "providers": {"bailian": {"ids": ["ok-model", "bad id", "", 42, "ok-model"]}},
    }), encoding="utf-8")
    assert storage.load_model_catalog("bailian") == ("ok-model",)


# --- Seed integration -------------------------------------------------------

def test_fetched_model_lands_in_popup_not_custom_field():
    spec = get_provider("bailian")
    fetched = ("auto", "qwen4-max")
    options = merge_model_options(spec.claude_models, fetched)
    # A live config pointing at a newly fetched model stays in the dropdown.
    seed = resolve_claude_seed(spec, None, None, "", "qwen4-max", "", model_options=options)
    assert seed["claude_model"] == "qwen4-max"
    assert seed["claude_custom"] == ""
    # Without the merged options the same id is demoted to the custom field.
    seed_static = resolve_claude_seed(spec, None, None, "", "qwen4-max", "")
    assert seed_static["claude_model"] == ""
    assert seed_static["claude_custom"] == "qwen4-max"


@pytest.mark.skipif(__import__("sys").platform != "darwin", reason="macOS settings actions")
def test_open_switch_and_cancel_send_no_custom_catalog_requests():
    from unittest.mock import Mock

    from token_plan_monitor.macos.claude_settings import ClaudeSettingsController
    from token_plan_monitor.macos.ui import MonitorUI

    ui = Mock()
    ui.runtime = None
    ui._claude_controller = None
    ui._catalog_inflight = set()
    ui.claude_provider = "bailian"
    ui._catalog_fetch_target.return_value = ("https://proxy.example:8443/apps/anthropic", "test-key")
    ctrl = ClaudeSettingsController(ui)
    ctrl._catalog_fetch_target = ui._catalog_fetch_target
    ctrl.confirm_catalog_origin = ui.confirm_catalog_origin
    ctrl._start_model_fetch = ui._start_model_fetch
    ctrl._set_catalog_status = ui._set_catalog_status
    ui.claude_ctrl = ctrl
    for provider in ("bailian", "volcengine"):
        MonitorUI._maybe_auto_fetch(ui, provider)
    ui.confirm_catalog_origin.return_value = False
    MonitorUI.refresh_models(ui)
    ui.confirm_catalog_origin.assert_called_once_with("bailian", "https://proxy.example:8443")
    ui._start_model_fetch.assert_not_called()
    ui.confirm_catalog_origin.return_value = True
    MonitorUI.refresh_models(ui)
    assert ui._start_model_fetch.call_count == 1

    ui._start_model_fetch.reset_mock()
    official = get_provider("bailian").default_claude_base_url("cn-beijing")
    ui._catalog_fetch_target.return_value = (official, "test-key")
    MonitorUI._maybe_auto_fetch(ui, "volcengine")
    ui._start_model_fetch.assert_not_called()
    MonitorUI._maybe_auto_fetch(ui, "bailian")
    ui._start_model_fetch.assert_called_once_with("bailian", official, "test-key")


def test_fetch_model_ids_rejects_oversized_stream():
    from token_plan_monitor.core.model_catalog import MAX_CATALOG_BYTES, ModelCatalogError, fetch_model_ids

    class StreamSession:
        def get(self, url, headers=None, timeout=None, allow_redirects=None):
            class Resp:
                status_code = 200
                def iter_content(self, chunk_size=65536):
                    yield b"x" * (MAX_CATALOG_BYTES + 1)
                def close(self):
                    pass
            return Resp()
        def close(self):
            pass

    with pytest.raises(ModelCatalogError, match="过大"):
        fetch_model_ids("https://example.com/apps/anthropic", "sk-test", session=StreamSession())



def test_fetch_model_ids_stream_request_exception_and_utf8_bom():
    import requests as req_mod

    # 1. RequestException raised inside iter_content becomes ModelCatalogError, and stream=True is passed.
    class FailingStreamSession(req_mod.Session):
        def __init__(self):
            super().__init__()
            self.seen_stream = None

        def get(self, url, **kwargs):
            self.seen_stream = kwargs.get("stream")
            class Resp:
                status_code = 200
                def iter_content(self, chunk_size=65536):
                    raise req_mod.exceptions.ChunkedEncodingError("stream broke")
                def close(self):
                    pass
            return Resp()

    sess = FailingStreamSession()
    with pytest.raises(ModelCatalogError):
        fetch_model_ids("https://example.com/apps/anthropic", "sk-test", session=sess)
    assert sess.seen_stream is True

    # 2. UTF-8 BOM in response body is decoded cleanly.
    class BomSession(req_mod.Session):
        def get(self, url, **kwargs):
            class Resp:
                status_code = 200
                def iter_content(self, chunk_size=65536):
                    yield b"\xef\xbb\xbf" + b'{"data": [{"id": "qwen3-max"}]}'
                def close(self):
                    pass
            return Resp()

    assert fetch_model_ids("https://example.com/apps/anthropic", "sk-test", session=BomSession()) == ("qwen3-max",)


def test_resolve_endpoint_all_providers_and_idempotency():
    # Volcengine Ark Claude & Codex
    ep_plan = resolve_catalog_endpoint("https://ark.cn-beijing.volces.com/api/plan", provider="volcengine")
    assert ep_plan.models_url == "https://ark.cn-beijing.volces.com/api/plan/v3/models"
    assert ep_plan.origin == "https://ark.cn-beijing.volces.com"
    assert ep_plan.is_official is True
    assert resolve_catalog_endpoint("https://ark.cn-beijing.volces.com/api/plan", provider="bailian", scope="claude").is_official is False

    ep_coding = resolve_catalog_endpoint("https://ark.cn-shanghai.volces.com/api/coding", provider="volcengine")
    assert ep_coding.models_url == "https://ark.cn-shanghai.volces.com/api/coding/v3/models"
    assert ep_coding.is_official is True
    assert resolve_catalog_endpoint("https://ark.cn-shanghai.volces.com/api/coding/v3", provider="volcengine", scope="codex").is_official is True

    ep_compat = resolve_catalog_endpoint("https://ark.cn-beijing.volces.com/api/compatible", provider="volcengine")
    assert ep_compat.models_url == "https://ark.cn-beijing.volces.com/api/v3/models"
    assert ep_compat.is_official is True

    # Bailian Coding Plan -> /v1/models (not /compatible-mode/v1/models)
    ep_bl_coding = resolve_catalog_endpoint("https://coding.dashscope.aliyuncs.com/apps/anthropic", provider="bailian")
    assert ep_bl_coding.models_url == "https://coding.dashscope.aliyuncs.com/v1/models"
    assert ep_bl_coding.is_official is True
    assert resolve_catalog_endpoint("https://coding.dashscope.aliyuncs.com/apps/anthropic", scope="claude").models_url == "https://coding.dashscope.aliyuncs.com/v1/models"
    assert resolve_catalog_endpoint("https://coding.dashscope.aliyuncs.com/apps/anthropic", scope="codex").models_url == "https://coding.dashscope.aliyuncs.com/v1/models"

    # Bailian qianwenaiapi.com & dashscope.aliyuncs.com official
    ep_q = resolve_catalog_endpoint("https://token-plan.maas.qianwenaiapi.com/apps/anthropic", provider="bailian", scope="claude")
    assert ep_q.origin == "https://token-plan.maas.qianwenaiapi.com"
    assert ep_q.is_official is True
    ep_ds = resolve_catalog_endpoint("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", provider="bailian", scope="codex")
    assert ep_ds.origin == "https://dashscope-intl.aliyuncs.com"
    assert ep_ds.is_official is True

    # MiMo /anthropic/v1 & Anthropic native
    assert resolve_catalog_endpoint("https://token-plan-cn.xiaomimimo.com/anthropic/v1", scope="claude").models_url == "https://token-plan-cn.xiaomimimo.com/v1/models"
    ep_ant = resolve_catalog_endpoint("https://api.anthropic.com")
    assert ep_ant.models_url == "https://api.anthropic.com/v1/models"
    assert ep_ant.protocol == "anthropic"
    assert ep_ant.is_official is False

    # Idempotent /models & suffix stripping + local proxy + IPv6 loopback
    assert resolve_catalog_endpoint("https://api.openai.com/v1/models", scope="codex").models_url == "https://api.openai.com/v1/models"
    assert resolve_catalog_endpoint("https://api.openai.com/v1/responses", scope="codex").models_url == "https://api.openai.com/v1/models"
    assert resolve_catalog_endpoint("https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", scope="claude").models_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/models"
    )
    ep_proxy = resolve_catalog_endpoint("http://127.0.0.1:9000/p/acct1/anthropic")
    assert ep_proxy.models_url == "http://127.0.0.1:9000/p/acct1/v1/models"
    assert ep_proxy.is_local_proxy is True
    assert resolve_catalog_endpoint("http://[::1]:8080/apps/anthropic", scope="claude").models_url == "http://[::1]:8080/compatible-mode/v1/models"

    for bad in ("https://:443/v1", "https://example.com:99999/v1", "https://example.com/v1?x=1", "https://example.com/a b"):
        with pytest.raises(ModelCatalogError):
            resolve_catalog_endpoint(bad, scope="codex")


def test_fetch_anthropic_headers_pagination_proxy_token_and_errors():
    class _AntSession(requests.Session):
        def __init__(self):
            super().__init__()
            self.requests = []

        def get(self, url, **kwargs):
            self.requests.append((url, dict(kwargs)))
            page = 2 if "after_id=m2" in url else 1

            class _Resp:
                status_code = 200
                headers = {"Content-Type": "application/json"}

                def iter_content(self, chunk_size=65536):
                    if page == 1:
                        yield b'{"data":[{"id":"claude-sonnet-4"},{"id":"m2"}],"has_more":true,"last_id":"m2"}'
                    else:
                        yield b'{"data":[{"id":"claude-opus-4"}],"has_more":false}'

                def close(self):
                    pass

            return _Resp()

    sess = _AntSession()
    ids = fetch_model_ids("https://api.anthropic.com", "sk-ant-1", session=sess)
    assert ids == ("claude-sonnet-4", "m2", "claude-opus-4")
    assert len(sess.requests) == 2
    _, kw1 = sess.requests[0]
    assert kw1["headers"]["x-api-key"] == "sk-ant-1"
    assert kw1["headers"]["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in kw1["headers"]
    assert kw1["stream"] is True

    # Local proxy with empty key + proxy_token sends X-TPM-Proxy-Token only
    proxy_sess = _AntSession()
    fetch_model_ids("http://127.0.0.1:9123/p/a1/anthropic", "", session=proxy_sess, proxy_token="ptok-1")
    assert proxy_sess.requests[0][1]["headers"]["X-TPM-Proxy-Token"] == "ptok-1"
    assert "Authorization" not in proxy_sess.requests[0][1]["headers"]

    # Invalid API key checks
    with pytest.raises(ModelCatalogError, match="API Key"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "", session=sess)
    with pytest.raises(ModelCatalogError, match="ASCII"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "sk-\ncrlf", session=sess)

    # HTTP 200 error payload, HTML, 401/404/302, Timeout/SSLError
    class _ErrSess(requests.Session):
        def __init__(self, status=200, body=b"{}", ctype="application/json", exc=None):
            super().__init__()
            self._status = status
            self._body = body
            self._ctype = ctype
            self._exc = exc

        def get(self, url, **kwargs):
            if self._exc is not None:
                raise self._exc

            status, body, ctype = self._status, self._body, self._ctype

            class _Resp:
                status_code = status
                headers = {"Content-Type": ctype}

                def iter_content(self, chunk_size=65536):
                    yield body

                def close(self):
                    pass

            return _Resp()

    with pytest.raises(ModelCatalogError, match="invalid key"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(200, b'{"error":{"message":"invalid key"}}'))
    with pytest.raises(ModelCatalogError, match="网页"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(200, b"<!DOCTYPE html><html></html>", "text/html"))
    with pytest.raises(ModelCatalogError, match="401"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(401, b'{"error":{"message":"bad token"}}'))
    with pytest.raises(ModelCatalogError, match="404"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(404, b""))
    with pytest.raises(ModelCatalogError, match="重定向"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(302, b""))
    with pytest.raises(ModelCatalogError, match="超时"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(exc=requests.Timeout()))
    with pytest.raises(ModelCatalogError, match="SSL"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "k", session=_ErrSess(exc=requests.exceptions.SSLError()))


def test_chat_model_filter_precision():
    for kept in ("swan-v1", "taiwan-llm-7b", "kwan-chat", "doubao-seed-2.0-code", "ark-code-latest"):
        assert is_chat_model(kept) is True
    for excluded in (
        "text-embedding-3-large", "doubao-embedding-large", "gte-rerank-v2",
        "omni-moderation-latest", "doubao-seedream-3.0-t2i", "doubao-seedance-1.0-pro",
        "cosyvoice-v2", "paraformer-v2", "dall-e-3", "whisper-1", "sora-2", "wanx2.1-t2v",
    ):
        assert is_chat_model(excluded) is False
    assert is_chat_model("custom-m", {"id": "custom-m", "type": "embedding"}) is False


def test_storage_url_isolation_ttl_clear_and_controller_races(tmp_path):
    import threading
    import time

    from token_plan_monitor.core.claude_controller import ClaudeHookupState
    from token_plan_monitor.core.codex_controller import CodexHookupState

    storage = Storage(tmp_path, FakeKeyring())
    plan_url = "https://ark.cn-beijing.volces.com/api/plan"
    coding_url = "https://ark.cn-beijing.volces.com/api/coding"
    storage.save_model_catalog("volcengine", ("plan-m1",), scope="claude", base_url=plan_url)
    storage.save_model_catalog("volcengine", ("coding-m1",), scope="claude", base_url=coding_url)
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=plan_url) == ("plan-m1",)
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=coding_url) == ("coding-m1",)
    # Codex does not bleed Claude entries
    assert storage.load_model_catalog("volcengine", scope="codex", base_url=plan_url) == ()
    # TTL expiry
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=plan_url, max_age_seconds=-1) == ()
    storage.clear_model_catalog("volcengine", scope="claude", base_url=plan_url)
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=plan_url) == ()
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=coding_url) == ("coding-m1",)

    # Controller seq correlation: slow auto-fetch is superseded by manual refresh
    gate_first = threading.Event()
    started_first = threading.Event()

    def fake_fetch(url, _key):
        if "plan" in url:
            started_first.set()
            gate_first.wait(timeout=2)
            return ("stale-plan",)
        return ("fresh-coding",)

    ctrl = ClaudeHookupState(storage, fetch_model_ids_fn=fake_fetch)
    assert ctrl.start_model_fetch("volcengine", plan_url, "k", manual=False) is True
    assert started_first.wait(timeout=1)
    assert ctrl.should_auto_fetch("volcengine", plan_url) is False
    # Manual refresh on new URL supersedes the in-flight auto-fetch
    assert ctrl.start_model_fetch("volcengine", coding_url, "k", manual=True) is True
    # Wait for coding fetch to finish first, then release stale plan fetch
    deadline = time.monotonic() + 2.0
    drained = []
    while time.monotonic() < deadline and not drained:
        drained.extend(ctrl.drain_catalog_events())
        time.sleep(0.01)
    assert drained == [("volcengine", ("fresh-coding",), None)]
    gate_first.set()
    time.sleep(0.05)
    assert ctrl.drain_catalog_events() == []
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=coding_url) == ("fresh-coding",)
    # Plan cache must not have been overwritten by the stale slow response
    assert storage.load_model_catalog("volcengine", scope="claude", base_url=plan_url) == ()

    # CodexHookupState empty result turns into error and is not saved
    c_ctrl = CodexHookupState(storage, fetch_model_ids_fn=lambda _u, _k: ())
    assert c_ctrl.start_model_fetch("volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "k", manual=True)
    deadline = time.monotonic() + 2.0
    c_drained = []
    while time.monotonic() < deadline and not c_drained:
        c_drained.extend(c_ctrl.drain_catalog_events())
        time.sleep(0.01)
    assert c_drained[0][1] is None and "空" in (c_drained[0][2] or "")

    # 120s cooldown check & Thread.start() failure rollback
    from token_plan_monitor.core.controller_base import AUTO_FETCH_COOLDOWN_SECONDS
    t_now = time.monotonic()
    assert ctrl.should_auto_fetch("volcengine", coding_url, now=t_now) is False
    assert ctrl.should_auto_fetch("volcengine", coding_url, now=t_now + AUTO_FETCH_COOLDOWN_SECONDS + 1.0) is True

    class _BoomThread:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            raise RuntimeError("cannot start thread")

    import token_plan_monitor.core.controller_base as cb_mod
    orig_thread = cb_mod.threading.Thread
    cb_mod.threading.Thread = _BoomThread
    try:
        assert ctrl.start_model_fetch("bailian", "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic", "k", manual=True) is False
    finally:
        cb_mod.threading.Thread = orig_thread
    assert "bailian" not in ctrl.catalog_inflight
    err_events = ctrl.drain_catalog_events()
    assert len(err_events) == 1 and "线程" in (err_events[0][2] or "")


def test_volcengine_plan_openapi_catalog_and_controller_aksk(tmp_path):
    import json
    import time
    from urllib.parse import parse_qs, urlsplit

    import requests

    from token_plan_monitor.core.claude_controller import ClaudeHookupState
    from token_plan_monitor.core.codex_controller import CodexHookupState
    from token_plan_monitor.core.model_catalog import (
        fetch_openai_model_ids,
        parse_volcengine_plan_model_ids,
        volcengine_plan_catalog_action,
    )
    from token_plan_monitor.core.models import Credentials, PlanAccountConfig, Settings
    from token_plan_monitor.core.storage import Storage

    # 1. Action routing
    assert volcengine_plan_catalog_action("https://ark.cn-beijing.volces.com/api/plan") == (
        "ListArkAgentPlanModel", "cn-beijing"
    )
    assert volcengine_plan_catalog_action("https://ark.cn-beijing.volces.com/api/plan/v3") == (
        "ListArkAgentPlanModel", "cn-beijing"
    )
    assert volcengine_plan_catalog_action("https://ark.cn-shanghai.volces.com/api/coding") == (
        "ListArkCodingPlanModel", "cn-shanghai"
    )
    assert volcengine_plan_catalog_action("https://ark.cn-shanghai.volces.com/api/coding/v3") == (
        "ListArkCodingPlanModel", "cn-shanghai"
    )
    assert volcengine_plan_catalog_action("https://ark.cn-beijing.volces.com/api/compatible") is None
    assert volcengine_plan_catalog_action("https://ark.cn-beijing.volces.com/api/v3") is None
    assert volcengine_plan_catalog_action("https://custom.example.com/api/plan") is None
    assert volcengine_plan_catalog_action("http://ark.cn-beijing.volces.com/api/plan") is None

    # 2. domain / output_modalities chat model filter
    assert is_chat_model("foo-model", {"domain": "ImageGeneration"}) is False
    assert is_chat_model("foo-model", {"domain": "VideoGeneration"}) is False
    assert is_chat_model("foo-model", {"domain": "Embedding"}) is False
    assert is_chat_model("foo-model", {"modalities": {"output_modalities": ["image"]}}) is False
    assert is_chat_model("foo-model", {"modalities": {"output_modalities": ["text", "image"]}}) is True
    assert is_chat_model("foo-model", {"domain": "LLM", "modalities": {"output_modalities": ["text"]}}) is True

    # 3. Parser: deduplication, non-chat filtering, ark-code-latest prepend, errors
    parsed = parse_volcengine_plan_model_ids({
        "ResponseMetadata": {"RequestId": "r1"},
        "Result": {
            "Datas": [
                {"ModelID": "doubao-seed-2.1-pro"},
                {"ModelID": "doubao-seed-2.1-pro"},
                {"ModelID": "doubao-embedding-vision"},
                {"ModelID": "doubao-seedream-5-0-pro"},
                {"ModelID": "doubao-seedance-2.0"},
                {"ModelID": "doubao-seed-tts-2.0"},
                {"ModelID": "doubao-seed-asr-2.0"},
                {"ModelID": "deepseek-v4-pro"},
            ]
        },
    })
    assert parsed == ("ark-code-latest", "doubao-seed-2.1-pro", "deepseek-v4-pro")
    parsed_with_alias = parse_volcengine_plan_model_ids({
        "Result": {"Datas": [{"ModelID": "doubao-seed-evolving"}, {"ModelID": "ark-code-latest"}]}
    })
    assert parsed_with_alias == ("doubao-seed-evolving", "ark-code-latest")
    with pytest.raises(ModelCatalogError, match="InvalidAccessKey"):
        parse_volcengine_plan_model_ids({
            "ResponseMetadata": {"Error": {"Code": "InvalidAccessKey", "Message": "bad ak"}},
        })
    with pytest.raises(ModelCatalogError, match="空"):
        parse_volcengine_plan_model_ids({"Result": {"Datas": []}})

    # 4. Signed OpenAPI fetch for Agent Plan & Coding Plan
    class _PostSession(requests.Session):
        def __init__(self, status=200, payload=None):
            super().__init__()
            self.status = status
            self.payload = payload if payload is not None else {
                "Result": {"Datas": [{"ModelID": "doubao-seed-2.1-pro"}]}
            }
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            raw = json.dumps(self.payload).encode("utf-8")
            status = self.status

            class _Resp:
                status_code = status
                headers = {"Content-Type": "application/json"}

                def iter_content(self, chunk_size=65536):
                    yield raw

                def close(self):
                    pass

            return _Resp()

    agent_sess = _PostSession()
    ids = fetch_model_ids(
        "https://ark.cn-beijing.volces.com/api/plan",
        "",
        provider="volcengine",
        credentials=Credentials("AKLTtest", "sktest"),
        session=agent_sess,
    )
    assert ids == ("ark-code-latest", "doubao-seed-2.1-pro")
    u_agent, kw_agent = agent_sess.calls[0]
    parts_agent = urlsplit(u_agent)
    qs_agent = parse_qs(parts_agent.query)
    assert f"{parts_agent.scheme}://{parts_agent.netloc}" == "https://open.volcengineapi.com"
    assert qs_agent["Action"] == ["ListArkAgentPlanModel"]
    assert qs_agent["Region"] == ["cn-beijing"]
    assert qs_agent["Version"] == ["2024-01-01"]
    assert kw_agent["headers"]["Authorization"].startswith("HMAC-SHA256 ")
    assert kw_agent["data"] == b"{}"
    assert kw_agent["allow_redirects"] is False

    coding_sess = _PostSession()
    coding_ids = fetch_openai_model_ids(
        "https://ark.cn-shanghai.volces.com/api/coding/v3",
        "",
        provider="volcengine",
        credentials=Credentials("AKLTtest", "sktest"),
        session=coding_sess,
    )
    assert coding_ids == ("ark-code-latest", "doubao-seed-2.1-pro")
    u_coding, kw_coding = coding_sess.calls[0]
    qs_coding = parse_qs(urlsplit(u_coding).query)
    assert qs_coding["Action"] == ["ListArkCodingPlanModel"]
    assert qs_coding["Region"] == ["cn-shanghai"]
    assert kw_coding["headers"]["Authorization"].startswith("HMAC-SHA256 ")
    assert kw_coding["data"] == b"{}"

    err_sess = _PostSession(
        status=401,
        payload={"ResponseMetadata": {"Error": {"Code": "InvalidAccessKey", "Message": "invalid token"}}},
    )
    with pytest.raises(ModelCatalogError, match="AK/SK 鉴权失败（HTTP 401）"):
        fetch_model_ids(
            "https://ark.cn-beijing.volces.com/api/plan",
            "",
            provider="volcengine",
            credentials=Credentials("AKLTbad", "skbad"),
            session=err_sess,
        )

    # 5. Missing AK/SK guidance
    with pytest.raises(ModelCatalogError, match="AK/SK"):
        fetch_model_ids("https://ark.cn-beijing.volces.com/api/plan", "", provider="volcengine", credentials=None)

    class _Http401Session(requests.Session):
        def get(self, url, **kwargs):
            class _Resp:
                status_code = 401
                headers = {"Content-Type": "application/json"}

                def iter_content(self, chunk_size=65536):
                    yield b'{"error":{"message":"bad key"}}'

                def close(self):
                    pass

            return _Resp()

    with pytest.raises(ModelCatalogError, match=r"AK/SK.*401"):
        fetch_model_ids(
            "https://ark.cn-beijing.volces.com/api/plan",
            "dummy-key",
            provider="volcengine",
            credentials=None,
            session=_Http401Session(),
        )

    # 6. Controller resolves legacy default and multi-account scoped AK/SK
    class _MemVault:
        def __init__(self):
            self.data = {}

        def get_password(self, service, user):
            return self.data.get((service, user))

        def set_password(self, service, user, val):
            self.data[(service, user)] = val

        def delete_password(self, service, user):
            self.data.pop((service, user), None)

    storage = Storage(tmp_path, keyring_backend=_MemVault())
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing"))
    storage.save_credentials(Credentials("ak-legacy", "sk-legacy"), "volcengine")
    captured = []

    def _spy(base_url, api_key, *, provider="", proxy_token="", credentials=None, region=""):
        captured.append((provider, base_url, api_key, credentials, region))
        return ("ark-code-latest", "doubao-seed-2.1-pro")

    c_state = ClaudeHookupState(storage, fetch_model_ids_fn=_spy)
    assert c_state.start_model_fetch("volcengine", "https://ark.cn-beijing.volces.com/api/plan", "", manual=True)
    deadline = time.monotonic() + 2.0
    drained = []
    while time.monotonic() < deadline and not drained:
        drained.extend(c_state.drain_catalog_events())
        time.sleep(0.01)
    assert drained[0][1] == ("ark-code-latest", "doubao-seed-2.1-pro")
    assert captured[-1][3] == Credentials("ak-legacy", "sk-legacy")
    assert captured[-1][4] == "cn-beijing"

    # Multi-account scoped entry matching coding_plan preferred over legacy
    storage.save_settings(Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig(account_id="acct-agent", provider="volcengine", region="cn-beijing", plan_scope="agent_plan"),
            PlanAccountConfig(account_id="acct-coding", provider="volcengine", region="cn-shanghai", plan_scope="coding_plan"),
        ),
    ))
    storage.save_credentials(Credentials("ak-agent", "sk-agent"), "volcengine", account_id="acct-agent")
    storage.save_credentials(Credentials("ak-coding", "sk-coding"), "volcengine", account_id="acct-coding")
    x_state = CodexHookupState(storage, fetch_model_ids_fn=_spy)
    assert x_state.start_model_fetch("volcengine", "https://ark.cn-beijing.volces.com/api/coding/v3", "", manual=True)
    deadline = time.monotonic() + 2.0
    drained = []
    while time.monotonic() < deadline and not drained:
        drained.extend(x_state.drain_catalog_events())
        time.sleep(0.01)
    assert captured[-1][3] == Credentials("ak-coding", "sk-coding")
    assert captured[-1][4] == "cn-shanghai"


def test_volcengine_plan_review_regressions(tmp_path, monkeypatch):
    import json
    import time
    from urllib.parse import parse_qs, urlsplit

    import requests

    from token_plan_monitor.core.claude_controller import ClaudeHookupState
    from token_plan_monitor.core.codex_controller import CodexHookupState
    from token_plan_monitor.core.model_catalog import (
        fetch_volcengine_plan_model_ids,
        parse_volcengine_plan_model_ids,
        volcengine_plan_catalog_action,
    )
    from token_plan_monitor.core.models import (
        ConfigurationError,
        Credentials,
        PlanAccountConfig,
        Settings,
    )
    from token_plan_monitor.core.storage import Storage

    # 1. host_region validates REGION_PATTERN; redundant host checks cleaned
    assert volcengine_plan_catalog_action("https://ark.test.volces.com/api/plan") == (
        "ListArkAgentPlanModel", ""
    )

    # 2. AK/SK/Region ASCII & CRLF rejection
    with pytest.raises(ModelCatalogError, match="ASCII"):
        fetch_volcengine_plan_model_ids("ListArkAgentPlanModel", "AK中文", "sk", "cn-beijing")
    with pytest.raises(ModelCatalogError, match="ASCII"):
        fetch_volcengine_plan_model_ids("ListArkAgentPlanModel", "AK\r\nBad", "sk", "cn-beijing")
    with pytest.raises(ModelCatalogError, match="ASCII"):
        fetch_volcengine_plan_model_ids("ListArkAgentPlanModel", "AK", "sk\nbad", "cn-beijing")
    with pytest.raises(ModelCatalogError, match="ASCII"):
        fetch_volcengine_plan_model_ids("ListArkAgentPlanModel", "AK", "sk", "cn-北京")

    # 3. HTTP 200 auth error classification (including "token") and Code sanitization
    with pytest.raises(ModelCatalogError, match="AK/SK 鉴权失败"):
        parse_volcengine_plan_model_ids({
            "ResponseMetadata": {"Error": {"Code": "InvalidToken\nBad", "Message": "expired"}},
        })

    # 4. HTTP 404 ResourceNotFound.Plan preserves detail; Timeout/SSLError handled
    class _PostMock(requests.Session):
        def __init__(self, status=404, payload=None, exc=None):
            super().__init__()
            self.status = status
            self.payload = payload
            self.exc = exc

        def post(self, url, **kwargs):
            if self.exc is not None:
                raise self.exc
            raw = json.dumps(self.payload).encode("utf-8")
            status = self.status

            class _Resp:
                status_code = status
                headers = {"Content-Type": "application/json"}

                def iter_content(self, chunk_size=65536):
                    yield raw

                def close(self):
                    pass

            return _Resp()

    with pytest.raises(ModelCatalogError, match="ResourceNotFound\\.Plan"):
        fetch_volcengine_plan_model_ids(
            "ListArkAgentPlanModel",
            "AKLTtest",
            "sktest",
            "cn-beijing",
            session=_PostMock(
                status=404,
                payload={"ResponseMetadata": {"Error": {"Code": "ResourceNotFound.Plan", "Message": "no plan"}}},
            ),
        )
    with pytest.raises(ModelCatalogError, match="超时"):
        fetch_volcengine_plan_model_ids(
            "ListArkAgentPlanModel", "AKLTtest", "sktest", session=_PostMock(exc=requests.Timeout())
        )
    with pytest.raises(ModelCatalogError, match="SSL"):
        fetch_volcengine_plan_model_ids(
            "ListArkAgentPlanModel", "AKLTtest", "sktest", session=_PostMock(exc=requests.exceptions.SSLError())
        )

    # 5. Foreign-provider credentials NOT sent to Volcengine OpenAPI; proxy_token NOT leaked to remote
    seen_get = []

    class _SpySession(requests.Session):
        def get(self, url, **kwargs):
            seen_get.append((url, kwargs))

            class _Resp:
                status_code = 200
                headers = {"Content-Type": "application/json"}

                def iter_content(self, chunk_size=65536):
                    yield b'{"data":[{"id":"gpt-5"}]}'

                def close(self):
                    pass

            return _Resp()

        def post(self, url, **kwargs):
            raise AssertionError("must not POST foreign-provider credentials to Volcengine OpenAPI")

    fetch_model_ids(
        "https://ark.cn-beijing.volces.com/api/plan",
        "sk-foreign",
        provider="bailian",
        proxy_token="secret-proxy-tok",
        credentials=Credentials("ak-bailian", "sk-bailian"),
        session=_SpySession(),
    )
    assert "X-TPM-Proxy-Token" not in seen_get[0][1]["headers"]

    # 6. Real end-to-end CodexHookupState -> fetch_openai_model_ids honors account region (cn-shanghai)
    class _MemVault:
        def __init__(self):
            self.data = {}

        def get_password(self, service, user):
            return self.data.get((service, user))

        def set_password(self, service, user, val):
            self.data[(service, user)] = val

        def delete_password(self, service, user):
            self.data.pop((service, user), None)

    storage = Storage(tmp_path, keyring_backend=_MemVault())
    storage.save_settings(Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig(account_id="acct-all", provider="volcengine", region="cn-beijing", plan_scope="all"),
            PlanAccountConfig(account_id="acct-coding", provider="volcengine", region="cn-shanghai", plan_scope="coding_plan"),
        ),
    ))
    storage.save_credentials(Credentials("ak-all", "sk-all"), "volcengine", account_id="acct-all")
    storage.save_credentials(Credentials("ak-coding", "sk-coding"), "volcengine", account_id="acct-coding")
    posted = []

    def _fake_post(self, url, **kwargs):
        posted.append((url, kwargs))

        class _Resp:
            status_code = 200
            headers = {"Content-Type": "application/json"}

            def iter_content(self, chunk_size=65536):
                yield b'{"Result":{"Datas":[{"ModelID":"doubao-seed-evolving"}]}}'

            def close(self):
                pass

        return _Resp()

    monkeypatch.setattr(requests.Session, "post", _fake_post)
    x_state = CodexHookupState(storage)
    assert x_state.start_model_fetch("volcengine", "https://ark.cn-beijing.volces.com/api/coding/v3", "", manual=True)
    deadline = time.monotonic() + 2.0
    drained = []
    while time.monotonic() < deadline and not drained:
        drained.extend(x_state.drain_catalog_events())
        time.sleep(0.01)
    assert drained[0][1] == ("ark-code-latest", "doubao-seed-evolving")
    qs = parse_qs(urlsplit(posted[-1][0]).query)
    assert qs["Action"] == ["ListArkCodingPlanModel"]
    assert qs["Region"] == ["cn-shanghai"]

    # 7. Disabled account skipped and multi-account mode does NOT fall back to legacy vault
    storage2 = Storage(tmp_path / "s2", keyring_backend=_MemVault())
    storage2.save_credentials(Credentials("ak-legacy", "sk-legacy"), "volcengine")
    storage2.save_settings(Settings(
        provider="volcengine",
        region="cn-beijing",
        accounts=(
            PlanAccountConfig(
                account_id="acct-disabled",
                provider="volcengine",
                region="cn-shanghai",
                plan_scope="agent_plan",
                enabled=False,
            ),
        ),
    ))
    storage2.save_credentials(Credentials("ak-dis", "sk-dis"), "volcengine", account_id="acct-disabled")
    c_state2 = ClaudeHookupState(storage2)
    assert c_state2.resolve_control_plane_credentials("volcengine", "https://ark.cn-beijing.volces.com/api/plan") == (
        None, "cn-beijing"
    )

    # 8. Cross-provider settings.region does NOT bleed into Volcengine legacy fallback
    storage3 = Storage(tmp_path / "s3", keyring_backend=_MemVault())
    storage3.save_credentials(Credentials("ak-volc", "sk-volc"), "volcengine")
    storage3.save_settings(Settings(provider="xiaomi_mimo", region="cn"))
    c_state3 = ClaudeHookupState(storage3)
    assert c_state3.resolve_control_plane_credentials("volcengine", "https://ark.cn-beijing.volces.com/api/plan") == (
        Credentials("ak-volc", "sk-volc"), "cn-beijing"
    )

    # 9. Keychain ConfigurationError propagates instead of being swallowed
    class _LockedStorage:
        def load_settings(self):
            return Settings(provider="volcengine", region="cn-beijing")

        def load_credentials(self, provider, account_id=None):
            raise ConfigurationError("钥匙串已锁定")

    c_locked = ClaudeHookupState(_LockedStorage())
    with pytest.raises(ConfigurationError, match="钥匙串已锁定"):
        c_locked.resolve_control_plane_credentials("volcengine", "https://ark.cn-beijing.volces.com/api/plan")
