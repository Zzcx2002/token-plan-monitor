import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from token_plan_monitor.core.models import (
    AlertSettings,
    ClaudeProviderPrefs,
    ConfigurationError,
    Credentials,
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
)
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.paths import PROJECT_ROOT, data_directory, log_directory
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.macos.layout import (
    CUSTOM_MODEL_MARKER,
    FieldValidationError,
    clamp_card,
    fit_card_size,
    lowest_windows,
    model_popup_index,
    model_popup_restore,
    model_popup_value,
    primary_action,
    resize_card_frame,
    resolve_claude_seed,
    validate_claude_configuration,
    validate_configuration,
)
from token_plan_monitor.providers import get_provider


def test_platform_paths(tmp_path):
    assert data_directory("darwin", tmp_path) == tmp_path / "Library/Application Support/TokenPlanMonitor"
    assert log_directory("darwin", tmp_path) == tmp_path / "Library/Logs/TokenPlanMonitor"
    assert data_directory("win32", tmp_path) == PROJECT_ROOT / "data"
    assert log_directory("win32", tmp_path) == PROJECT_ROOT / "logs"


def test_entrypoint_does_not_import_windows_ui():
    result = subprocess.run([sys.executable, "-c", "import sys; import token_plan_monitor.__main__; assert 'token_plan_monitor.ui_tk' not in sys.modules; assert 'token_plan_monitor.ui_tk.ui' not in sys.modules; assert 'token_plan_monitor.ui_tk.desktop_widget' not in sys.modules"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_settings_keep_secret_and_validate_limits():
    old = Credentials("old", "secret")
    settings, credentials = validate_configuration("volcengine", "old", "", "cn-beijing", "15", old)
    assert credentials == old
    with pytest.raises(FieldValidationError) as failure:
        validate_configuration("volcengine", "new", "", "cn-beijing", "15", old)
    assert failure.value.field == "sk"
    assert settings.refresh_minutes == 15
    assert settings.provider == "volcengine"
    for interval in ("4", "1441", "1.5", "abc"):
        with pytest.raises(ConfigurationError):
            validate_configuration("volcengine", "ak", "sk", "cn-beijing", interval, None)
    with pytest.raises(ConfigurationError):
        validate_configuration("volcengine", "ak", "", "cn-beijing", "15", None)


@pytest.mark.parametrize("field,values", [
    ("ak", ("volcengine", "", "secret", "cn-beijing", "15")),
    ("sk", ("volcengine", "ak", "", "cn-beijing", "15")),
    ("region", ("volcengine", "ak", "secret", "not a region", "15")),
    ("interval", ("volcengine", "ak", "secret", "cn-beijing", "abc")),
    ("interval", ("volcengine", "ak", "secret", "cn-beijing", "4")),
    ("ak", ("bailian", "", "secret", "cn-beijing", "15")),
    ("region", ("bailian", "ak", "secret", "cn-shanghai", "15")),
])
def test_settings_validation_identifies_field(field, values):
    with pytest.raises(FieldValidationError) as failure:
        validate_configuration(*values, None)
    assert failure.value.field == field


def test_bailian_settings_default_region_and_reject_unsupported_one():
    settings, _ = validate_configuration("bailian", "LTAI-test", "secret", "", "15", None)
    assert settings.provider == "bailian"
    assert settings.region == "cn-beijing"
    with pytest.raises(FieldValidationError) as failure:
        validate_configuration("bailian", "LTAI-test", "secret", "cn-hangzhou", "15", None)
    assert failure.value.field == "region"


def test_unknown_provider_is_a_configuration_error():
    with pytest.raises(ConfigurationError):
        validate_configuration("openai", "ak", "sk", "cn-beijing", "15", None)


def test_alert_fields_validate_and_default_without_touching_legacy_calls():
    settings, _ = validate_configuration("volcengine", "ak", "sk", "cn-beijing", "15", None)
    assert settings.alert == AlertSettings()
    settings, _ = validate_configuration(
        "volcengine", "ak", "sk", "cn-beijing", "15", None,
        alert_enabled=False, alert_threshold="25", alert_reset=True)
    assert settings.alert == AlertSettings(enabled=False, threshold_percent=25,
                                           notify_on_reset=True)
    for bad in ("0", "100", "abc", "1.5", ""):
        with pytest.raises(FieldValidationError) as failure:
            validate_configuration("volcengine", "ak", "sk", "cn-beijing", "15", None,
                                   alert_threshold=bad)
        assert failure.value.field == "alert_threshold"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS UserNotifications framework")
def test_notification_guard_and_delivery_path_are_pure():
    from token_plan_monitor.macos.notifications import delivery_path, un_available

    # A bare interpreter (source run / preview) has no bundle proxy: never UN.
    assert un_available(None, "/x/.venv/bin") is False
    assert un_available("com.example.app", "/x/.venv/bin") is False
    assert un_available("com.example.app", "/Applications/TokenPlanMonitor.app") is True
    assert un_available("", "/Applications/TokenPlanMonitor.app") is False
    center, legacy = object(), object()
    assert delivery_path(center, legacy, "authorized") == "un"
    assert delivery_path(center, legacy, "not_determined") == "un"
    assert delivery_path(center, legacy, "denied") == "legacy"
    assert delivery_path(None, legacy, "unavailable") == "legacy"
    assert delivery_path(None, None, "unavailable") == "silent"


@pytest.mark.parametrize("status,category,expected", [
    ("unconfigured", None, ("连接账号", "check-credentials")),
    ("error", "authentication", ("检查凭据", "check-credentials")),
    ("stale", "authentication", ("检查凭据", "check-credentials")),
    ("error", "configuration", ("检查凭据", "check-credentials")),
    ("stale", "network", ("重试", "refresh")),
    ("error", "transient_provider", ("重试", "refresh")),
    ("error", None, ("重试", "refresh")),
    ("ok", None, ("立即刷新", "refresh")),
])
def test_recovery_action_uses_category(status, category, expected):
    state = MonitorViewState(status=status, error_category=category, error="unrelated localized text")
    assert primary_action(state) == expected


def test_lowest_quota_handles_missing_and_tied_windows():
    assert lowest_windows(MonitorViewState()) == frozenset()
    def state(windows):
        return MonitorViewState(snapshot=UsageSnapshot("agent_plan", datetime.now(UTC), tuple(windows)))
    assert lowest_windows(state([QuotaWindow("weekly", 40)])) == {"weekly"}
    assert lowest_windows(state([QuotaWindow("five_hour", 50), QuotaWindow("weekly", 50)])) == {"five_hour", "weekly"}
    assert lowest_windows(state([QuotaWindow("five_hour", 0), QuotaWindow("weekly", 100)])) == {"weekly"}


def test_card_positions_on_negative_displays_and_removed_screens():
    screens = [(0, 30, 1440, 870), (-1920, -240, 1920, 1080)]
    assert clamp_card(-1800, -200, 292, 128, screens) == (-1800, -200)
    assert clamp_card(-1800, -200, 292, 128, screens[:1]) == (0, 30)
    assert clamp_card(None, None, 292, 128, screens) == (1124, 748)
    assert clamp_card(10000, 10000, 292, 128, screens) == (1148, 772)


def test_card_resize_anchors_opposite_edges():
    frame = (100, 200, 384, 160)
    assert resize_card_frame(frame, 40, 20, frozenset({"right", "top"})) == (100, 200, 424, 180)
    assert resize_card_frame(frame, 40, -20, frozenset({"left", "bottom"})) == (140, 180, 344, 180)


def test_card_resize_enforces_minimum_without_moving_anchored_edges():
    frame = (100, 200, 384, 160)
    assert resize_card_frame(frame, 1000, 1000, frozenset({"left", "bottom"})) == (164, 227, 320, 133)
    assert resize_card_frame(frame, -1000, -1000, frozenset({"right", "top"})) == (100, 200, 320, 133)


def test_card_resize_and_restore_respect_screen_bounds():
    frame = (-300, -100, 384, 160)
    screen = (-400, -200, 600, 500)
    assert resize_card_frame(frame, 1000, 1000, frozenset({"right", "top"}), screen) == (-300, -100, 500, 400)
    assert fit_card_size(-300, -100, 1000, 1000, [screen]) == (600, 500)
    assert fit_card_size(-300, -100, 100, 100, [screen]) == (320, 133)
    assert fit_card_size(0, 0, 100, 100, [(0, 0, 200, 100)]) == (320, 133)


def test_keychain_denied_does_not_fall_back_to_files(tmp_path):
    class Denied:
        def get_password(self, *args):
            raise RuntimeError("private backend detail")
        def set_password(self, *args):
            raise RuntimeError("private backend detail")
    storage = Storage(tmp_path, Denied())
    with pytest.raises(ConfigurationError, match="无法读取"):
        storage.load_credentials()
    with pytest.raises(ConfigurationError, match="无法保存"):
        storage.save_credentials(Credentials("ak", "sk"))
    assert list(tmp_path.iterdir()) == []


def test_wake_refresh_only_when_due_and_coalesces(tmp_path):
    from token_plan_monitor.core.models import Settings

    class _MemKeyring:
        def __init__(self):
            self.data = {}
        def get_password(self, service, username):
            return self.data.get((service, username))
        def set_password(self, service, username, value):
            self.data[(service, username)] = value

    now = datetime(2026, 11, 8, tzinfo=UTC)
    monitor = UsageMonitor(Storage(tmp_path, _MemKeyring()), clock=lambda: now)
    monitor.update_configuration(Settings(), Credentials("ak", "sk"), query=False)
    slot = next(iter(monitor._slots.values()))
    slot.pending = False
    monitor._pending = False
    slot.last_attempt_at = now - timedelta(minutes=1)
    monitor.refresh_if_due()
    assert not monitor._pending
    slot.last_attempt_at = now - timedelta(hours=2)
    slot.in_flight = True
    monitor.refresh_if_due()
    assert not monitor._pending
    slot.in_flight = False
    monitor.refresh_if_due()
    assert monitor._pending
    monitor.refresh_if_due()
    assert monitor._pending


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS flock")
def test_lock_survives_duplicate_release_and_recovers_after_crash(tmp_path):
    from token_plan_monitor.core.instance import SingleInstance
    code = "from pathlib import Path; from token_plan_monitor.core.instance import SingleInstance; import sys, threading; lock=SingleInstance('crash',lock_dir=Path(sys.argv[1])); assert lock.acquire(); print('ready',flush=True); threading.Event().wait(30)"
    child = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        duplicate = SingleInstance("crash", lock_dir=tmp_path)
        assert not duplicate.acquire()
        duplicate.release()
        assert not duplicate.acquire()
    finally:
        child.kill()
        child.wait(timeout=5)
    with_lock = SingleInstance("crash", lock_dir=tmp_path)
    try:
        assert with_lock.acquire()
        assert with_lock.acquire()
    finally:
        with_lock.release()


def test_claude_configuration_defaults_come_from_the_provider():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "qwen3.8-max", "", "", "", "sk-sp-held")
    assert request.base_url == "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic"
    assert request.model == "qwen3.8-max"
    assert request.api_key == "sk-sp-held"          # blank field reuses the vault
    assert request.base_url_verified is True
    assert request.rewritten_from is None


def test_custom_model_id_overrides_the_popup_choice():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "qwen-newest", "", "", "key")
    assert request.model == "qwen-newest"


def test_claude_configuration_rewrites_a_compatible_mode_url():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "",
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", "", "key")
    assert request.base_url.endswith("/apps/anthropic")
    assert request.rewritten_from.endswith("/compatible-mode/v1")


@pytest.mark.parametrize("field,args", [
    ("model", ("bailian", "cn-beijing", "", "", "", "", "key")),
    ("model", ("bailian", "cn-beijing", "", "has a space", "", "", "key")),
    ("base_url", ("bailian", "cn-beijing", "auto", "", "https://ark.cn-beijing.volces.com/api/v3", "", "key")),
    ("base_url", ("volcengine", "cn-beijing", "auto", "", "", "", "key")),
    ("api_key", ("bailian", "cn-beijing", "auto", "", "", "", "")),
    ("api_key", ("bailian", "cn-beijing", "auto", "", "", "", "key with space")),
    # Region is interpolated into the provider's URL template, so it must clear
    # the same rule the save path applies. The first row is the reproduced
    # attack: it used to render a URL whose real host was evil.example.com.
    ("region", ("bailian", "cn-beijing@evil.example.com/", "auto", "", "", "", "key")),
    ("region", ("bailian", "cn-shanghai", "auto", "", "", "", "key")),
    # Checked even when a Base URL is typed, so one field never depends on
    # whether another happens to be filled in.
    ("region", ("volcengine", "not a region", "auto", "",
                "https://proxy.example.com/apps/anthropic", "", "key")),
])
def test_claude_validation_identifies_field(field, args):
    with pytest.raises(FieldValidationError) as failure:
        validate_claude_configuration(*args)
    assert failure.value.field == field


def test_claude_validation_falls_back_to_the_provider_default_region():
    """An empty Region still yields the official address -- the same fallback the
    save path has always had, and the reason the rule cannot simply require a
    non-empty value."""
    request = validate_claude_configuration("bailian", "", "auto", "", "", "", "key")
    assert request.base_url == "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic"


def test_claude_validation_accepts_every_supported_bailian_region():
    from urllib.parse import urlsplit

    from token_plan_monitor.core.models import PROVIDER_REGIONS
    for region in PROVIDER_REGIONS["bailian"]:
        request = validate_claude_configuration("bailian", region, "auto", "", "", "", "key")
        host = urlsplit(request.base_url).hostname
        assert host == f"token-plan.{region}.maas.aliyuncs.com", host
    with pytest.raises(FieldValidationError) as failure:
        validate_claude_configuration("bailian", "ap-southeast-1", "auto", "", "", "", "key")
    assert failure.value.field == "region"


def test_claude_provider_switch_does_not_seed_another_providers_official_address():
    bailian_url = "https://token-plan.maas.qianwenaiapi.com/apps/anthropic"
    seed = resolve_claude_seed(get_provider("volcengine"), None, None, live_base_url=bailian_url)
    assert seed["claude_base_url"] == ""
    with pytest.raises(FieldValidationError, match="服务商不匹配"):
        validate_claude_configuration("volcengine", "cn-beijing", "model", "", bailian_url, "key", None)


def test_claude_request_repr_hides_the_inference_key():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "sk-sp-topsecret")
    assert "sk-sp-topsecret" not in repr(request)


def _prefs(model="", custom_model="", base_url=""):
    return ClaudeProviderPrefs(model=model, custom_model=custom_model, base_url=base_url)


def test_never_configured_provider_falls_back_to_the_live_config_not_blank():
    """Regression lock: switching providers used to wipe base URL / model."""
    seed = resolve_claude_seed(
        get_provider("bailian"), None, None,
        live_base_url="https://token-plan.maas.qianwenaiapi.com/apps/anthropic",
        live_model="auto")
    assert seed["claude_base_url"].endswith("qianwenaiapi.com/apps/anthropic")
    assert seed["claude_model"] == "auto"
    assert seed["claude_custom"] == ""


def test_seed_order_is_draft_then_live_then_prefs():
    draft = _prefs(model="qwen3.8-max", base_url="https://draft/apps/anthropic")
    prefs = _prefs(model="qwen3.6-flash", base_url="https://prefs/apps/anthropic")
    live = "https://live/apps/anthropic"

    # What is typed in this session wins over everything.
    seed = resolve_claude_seed(get_provider("bailian"), draft, prefs, live, "auto")
    assert (seed["claude_model"], seed["claude_base_url"]) == (
        "qwen3.8-max", "https://draft/apps/anthropic")

    # Without a draft the file on disk outranks the cache: a hand-edited
    # endpoint must never be silently reverted by the next apply.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs, live, "auto")
    assert (seed["claude_model"], seed["claude_base_url"]) == ("auto", live)

    # The cache only supplies what the live file does not carry.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs, "", "")
    assert (seed["claude_model"], seed["claude_base_url"]) == (
        "qwen3.6-flash", "https://prefs/apps/anthropic")


def test_seed_takes_model_and_custom_from_one_layer_without_mixing():
    draft = _prefs(custom_model="brand-new-model")
    prefs = _prefs(model="auto", base_url="https://prefs/apps/anthropic")
    seed = resolve_claude_seed(get_provider("bailian"), draft, prefs, "", "qwen3.7-max")
    assert seed["claude_custom"] == "brand-new-model"
    assert seed["claude_model"] == ""          # not "auto", not "qwen3.7-max"
    assert seed["claude_base_url"] == "https://prefs/apps/anthropic"


def test_seed_moves_an_uncatalogued_model_into_the_custom_field():
    seed = resolve_claude_seed(get_provider("bailian"), None,
                               _prefs(model="qwen3.8-max-preview"), "", "")
    assert seed["claude_model"] == ""
    assert seed["claude_custom"] == "qwen3.8-max-preview"


def test_ark_has_no_catalogue_so_every_model_is_custom():
    seed = resolve_claude_seed(get_provider("volcengine"), None,
                               _prefs(model="doubao-seed-2-1-pro"), "", "")
    assert seed["claude_model"] == ""
    assert seed["claude_custom"] == "doubao-seed-2-1-pro"


def test_empty_everywhere_uses_the_provider_default_and_no_url():
    assert resolve_claude_seed(get_provider("bailian"), None, None, "", "") == {
        "claude_model": "auto", "claude_custom": "", "claude_base_url": "",
        "claude_auto_model": "", "claude_auto_custom": "",
        "claude_subagent_model": "", "claude_subagent_custom": ""}
    assert resolve_claude_seed(get_provider("volcengine"), None, None, "", "") == {
        "claude_model": "", "claude_custom": "", "claude_base_url": "",
        "claude_auto_model": "", "claude_auto_custom": "",
        "claude_subagent_model": "", "claude_subagent_custom": ""}


def test_auto_pair_seeds_from_live_then_prefs_and_demotes_uncatalogued_ids():
    prefs = ClaudeProviderPrefs(auto_mode_model="qwen3.6-flash")
    # The live classifier variable outranks the cache, like every other field.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs,
                               "", "", "qwen3.8-flash")
    assert seed["claude_auto_model"] == "qwen3.8-flash"
    assert seed["claude_auto_custom"] == ""
    # Without a live value the cached pair is taken together.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs, "", "", "")
    assert seed["claude_auto_model"] == "qwen3.6-flash"
    # An id outside the catalogue lands in the free-form field, not a popup
    # index; there is no provider default for this pair -- unset is a value.
    seed = resolve_claude_seed(get_provider("bailian"), None,
                               ClaudeProviderPrefs(auto_mode_model="brand-new-mini"),
                               "", "", "")
    assert seed["claude_auto_model"] == ""
    assert seed["claude_auto_custom"] == "brand-new-mini"


def test_claude_validation_auto_model_is_optional_and_field_tagged():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key")
    assert request.auto_mode_model == ""
    assert request.auto_mode_model_lightweight is True
    # Custom beats popup, mirroring the main model pair.
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "qwen3.6-flash", "glm-4-custom")
    assert request.auto_mode_model == "glm-4-custom"
    with pytest.raises(FieldValidationError) as failure:
        validate_claude_configuration(
            "bailian", "cn-beijing", "auto", "", "", "", "key", "", "has space")
    assert failure.value.field == "auto_model"


def test_auto_model_lightweight_flag_feeds_only_the_warning():
    # Catalogue knowledge: flash tiers are light, the rest are not.
    assert validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "qwen3.6-flash", "").auto_mode_model_lightweight is True
    assert validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "qwen3.8-max", "").auto_mode_model_lightweight is False
    # Free-form ids fall back to the name heuristic, never block the write.
    assert validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "", "vendor-max-2").auto_mode_model == "vendor-max-2"
    assert validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "", "vendor-max-2").auto_mode_model_lightweight is False
    assert validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "", "vendor-mini-fast").auto_mode_model_lightweight is True


def test_subagent_pair_seeds_from_live_then_prefs_and_demotes_uncatalogued_ids():
    prefs = ClaudeProviderPrefs(subagent_model="qwen3.6-flash")
    # The live subagent variable outranks the cache, like every other field.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs,
                               "", "", "", live_subagent_model="qwen3.8-flash")
    assert seed["claude_subagent_model"] == "qwen3.8-flash"
    assert seed["claude_subagent_custom"] == ""
    # Without a live value the cached pair is taken together.
    seed = resolve_claude_seed(get_provider("bailian"), None, prefs, "", "", "")
    assert seed["claude_subagent_model"] == "qwen3.6-flash"
    # An id outside the catalogue lands in the free-form field; unset is a value.
    seed = resolve_claude_seed(get_provider("bailian"), None,
                               ClaudeProviderPrefs(subagent_model="brand-new-mini"),
                               "", "", "")
    assert seed["claude_subagent_model"] == ""
    assert seed["claude_subagent_custom"] == "brand-new-mini"


def test_seed_resolves_subagent_from_a_lower_layer_when_the_draft_lacks_it():
    # The draft supplies model+base+auto but no subagent; the early-break must
    # not stop before the live layer's subagent value is read.
    draft = ClaudeProviderPrefs(model="auto", base_url="https://x/apps/anthropic",
                                auto_mode_model="qwen3.6-flash")
    seed = resolve_claude_seed(get_provider("bailian"), draft, None,
                               "", "", "", live_subagent_model="qwen3.8-flash")
    assert seed["claude_subagent_model"] == "qwen3.8-flash"
    assert seed["claude_model"] == "auto"
    assert seed["claude_auto_model"] == "qwen3.6-flash"


def test_complete_form_draft_preserves_empty_optional_choices():
    draft = ClaudeProviderPrefs(model="auto")
    prefs = ClaudeProviderPrefs(subagent_custom_model="saved-subagent")
    seed = resolve_claude_seed(
        get_provider("bailian"), draft, prefs, live_auto_model="qwen3.8-flash",
        restore_optional_draft=True,
    )

    assert seed["claude_auto_model"] == seed["claude_auto_custom"] == ""
    assert seed["claude_subagent_model"] == seed["claude_subagent_custom"] == ""


def test_claude_validation_subagent_is_optional_and_field_tagged():
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key")
    assert request.subagent_model == ""
    # Custom beats popup, mirroring the main model and auto pairs.
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "", "", "qwen3.6-flash", "glm-4-custom")
    assert request.subagent_model == "glm-4-custom"
    request = validate_claude_configuration(
        "bailian", "cn-beijing", "auto", "", "", "", "key",
        "", "", "qwen3.6-flash", "")
    assert request.subagent_model == "qwen3.6-flash"
    with pytest.raises(FieldValidationError) as failure:
        validate_claude_configuration(
            "bailian", "cn-beijing", "auto", "", "", "", "key",
            "", "", "", "has space")
    assert failure.value.field == "subagent_model"


# --- Model popup index math (the ±1 convention, one rule for all 3 popups) ---

KNOWN = ["auto", "qwen3.8-max", "qwen3.8-flash"]


def test_model_popup_index_main_popup_has_no_placeholder():
    assert model_popup_index(KNOWN, "qwen3.8-max", "") == 1
    # Custom field wins over any popup selection.
    assert model_popup_index(KNOWN, "qwen3.8-max", "my-model") == len(KNOWN)
    # Build convention: unknown/empty lands on the marker when asked.
    assert model_popup_index(KNOWN, "gone", "", empty_index=len(KNOWN)) == len(KNOWN)
    assert model_popup_index(KNOWN, "", "", empty_index=len(KNOWN)) == len(KNOWN)
    # Refresh convention: empty lands on item 0.
    assert model_popup_index(KNOWN, "", "") == 0


def test_model_popup_index_offset_popups_shift_by_the_placeholder():
    assert model_popup_index(KNOWN, "auto", "", offset=1) == 1
    assert model_popup_index(KNOWN, "qwen3.8-flash", "", offset=1) == 3
    assert model_popup_index(KNOWN, "", "custom", offset=1) == len(KNOWN) + 1
    # Empty selects the placeholder itself ("不设置"/"默认").
    assert model_popup_index(KNOWN, "", "", offset=1) == 0
    assert model_popup_index(KNOWN, "gone", "", offset=1) == 0


def test_model_popup_value_round_trips_and_reads_markers_as_empty():
    for offset in (0, 1):
        for _position, model_id in enumerate(KNOWN):
            index = model_popup_index(KNOWN, model_id, "", offset=offset)
            assert model_popup_value(KNOWN, index, offset) == model_id
        assert model_popup_value(KNOWN, len(KNOWN) + offset, offset) == ""
    assert model_popup_value(KNOWN, 0, 1) == ""  # placeholder
    assert model_popup_value(KNOWN, -1, 0) == ""


def test_model_popup_restore_demotes_retired_ids_to_the_custom_field():
    # A selected model the plan no longer offers becomes custom text, not loss.
    index, demoted = model_popup_restore(KNOWN, "retired-model", "")
    assert index == len(KNOWN)
    assert demoted == "retired-model"
    # Still offered: selection preserved, nothing demoted.
    assert model_popup_restore(KNOWN, "auto", "") == (0, "")
    # Custom already set: marker, no demotion.
    assert model_popup_restore(KNOWN, "auto", "mine") == (len(KNOWN), "")
    # Empty stays at 0 (first model / placeholder).
    assert model_popup_restore(KNOWN, "", "") == (0, "")
    assert model_popup_restore(KNOWN, "", "", offset=1) == (0, "")
    # Offset popups demote to their own marker slot.
    assert model_popup_restore(KNOWN, "gone", "", offset=1) == (len(KNOWN) + 1, "gone")


def test_custom_marker_copy_is_shared():
    assert CUSTOM_MODEL_MARKER == "自定义模型 ID…"


@pytest.mark.parametrize("suffix", ["plan", "coding"])
def test_ark_claude_endpoint_round_trip(suffix, tmp_path):
    from token_plan_monitor.core.claude_code import ENV_BASE_URL, apply_request, read_document_at

    url = f"https://ark.cn-beijing.volces.com/api/{suffix}"
    request = validate_claude_configuration("volcengine", "cn-beijing", "model", "", url, "example", None)
    assert request.base_url_verified
    path = tmp_path / "settings.json"
    apply_request(request, path)
    assert read_document_at(path)[0]["env"][ENV_BASE_URL] == url


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS apply flow")
def test_partial_apply_retries_only_pending_steps_and_reconfirms_external_changes(tmp_path):
    from unittest.mock import Mock

    from token_plan_monitor.core import claude_code
    from token_plan_monitor.macos.claude_settings import ClaudeSettingsController

    ui = Mock()
    ui.runtime = None
    ui._claude_controller = None
    ui._applying_claude = False
    ui._confirm_override = None
    ui._active_hookup_account_id = None
    ui._settings_current = None
    ui.hookup_target = "claude"
    ui._pending_claude_writes, ui._claude_key_drafts, ui._claude_drafts = {}, {}, {}
    ui.storage.load_inference_key.return_value = None
    ctrl = ClaudeSettingsController(ui)
    ctrl.resolve_claude_paths = ui.resolve_claude_paths
    ctrl.claude_form_values = ui.claude_form_values
    ctrl.confirm_claude_write = ui.confirm_claude_write
    ctrl.show_claude_message = ui.show_claude_message
    ui.claude_ctrl = ctrl
    settings, onboarding = tmp_path / "settings.json", tmp_path / "onboarding.json"
    settings.write_text('{"other": 1}')
    ui.resolve_claude_paths.return_value = (settings, onboarding)
    ui.claude_provider = "bailian"
    prefs = ClaudeProviderPrefs(model="auto")
    ui.claude_form_values.return_value = ("auto", "", "", "test-key", prefs)
    ui.fields = {"claude_region": Mock(), "api_key": Mock()}
    ui.fields["claude_region"].stringValue.return_value = "cn-beijing"
    ui.confirm_claude_write.return_value = True
    ui.storage.save_inference_key.side_effect = ConfigurationError("denied")
    ctrl.apply_claude_config()
    text, tone = ui.show_claude_message.call_args.args
    assert tone == "warning" and "钥匙串待保存" in text and str(settings) in text and ".bak." in text
    assert onboarding.exists()
    initial = settings.stat().st_ino
    ui.storage.load_claude_prefs.return_value = ui.storage.save_claude_prefs.call_args.args[0]
    ctrl.apply_claude_config()
    assert settings.stat().st_ino == initial and ui.confirm_claude_write.call_count == 1
    ui.storage.save_claude_prefs.assert_called_once()
    settings.write_text('{"external": 1}')
    ui.confirm_claude_write.return_value = False
    ctrl.apply_claude_config()
    assert ui.confirm_claude_write.call_count == 2 and settings.read_text() == '{"external": 1}'
    ui.confirm_claude_write.return_value = True
    ui.storage.save_inference_key.side_effect = None
    ctrl.apply_claude_config()
    assert claude_code.read_document_at(settings)[0]["external"] == 1
    assert ui.show_claude_message.call_args.args[1] == "ok"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS checksum command")
def test_dmg_and_checksum_rebuild_together(tmp_path, monkeypatch):
    import hashlib

    from scripts import build_macos

    image = tmp_path / "test.dmg"
    checksum = tmp_path / "test.dmg.sha256"
    for payload in (b"first build", b"rebuilt image"):
        monkeypatch.setattr(build_macos, "run", lambda *args, data=payload: args[-1].write_bytes(data))
        build_macos.build_disk_image(tmp_path, image)
        assert checksum.read_text() == f"{hashlib.sha256(payload).hexdigest()}  test.dmg\n"
        subprocess.run(["shasum", "-a", "256", "-c", checksum.name], cwd=tmp_path, check=True)

    previous = (image.read_bytes(), checksum.read_bytes())
    def broken(*args):
        raise OSError("image creation failed")
    monkeypatch.setattr(build_macos, "run", broken)
    with pytest.raises(OSError):
        build_macos.build_disk_image(tmp_path, image)
    assert (image.read_bytes(), checksum.read_bytes()) == previous

    monkeypatch.setattr(build_macos, "run", lambda *args: args[-1].write_bytes(b"newer"))
    original_replace = type(image).replace
    def fail_checksum_install(path, target):
        if target == checksum and path.name == checksum.name:
            raise OSError("checksum rename failed")
        return original_replace(path, target)
    monkeypatch.setattr(type(image), "replace", fail_checksum_install)
    with pytest.raises(OSError):
        build_macos.build_disk_image(tmp_path, image)
    assert (image.read_bytes(), checksum.read_bytes()) == previous


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS AppKit only")
def test_chart_view_tracking_area_includes_mouse_entered_and_exited():
    import AppKit

    from token_plan_monitor.macos.chart import ChartView

    view = ChartView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 320, 180))
    view.updateTrackingAreas()
    areas = list(view.trackingAreas())
    assert len(areas) == 1
    assert (areas[0].options() & AppKit.NSTrackingMouseEnteredAndExited) != 0


# --- Headless macOS controller & widget tests (run cross-platform via Cocoa stubs) ---


@pytest.fixture
def fake_cocoa(monkeypatch):
    """Install minimal AppKit/Foundation/Quartz/objc stubs for headless macOS logic tests."""
    import importlib
    import types

    if sys.platform == "darwin":
        pytest.skip("Real AppKit present on macOS; stub suite targets headless cross-platform runs")

    class _Pt:
        def __init__(self, x=0.0, y=0.0):
            self.x, self.y = float(x), float(y)

    class _Sz:
        def __init__(self, w=0.0, h=0.0):
            self.width, self.height = float(w), float(h)

    class _Rect:
        def __init__(self, x=0.0, y=0.0, w=0.0, h=0.0):
            self.origin = _Pt(x, y)
            self.size = _Sz(w, h)

    class _Layer:
        def __init__(self):
            self._props = {}
            self._sublayers = []
            self._anims = {}
            self._path = None
            self._shadow_path = None
            self._shadow_opacity = 0.0
            self._opacity = 1.0
        def setFrame_(self, f): self._frame = f
        def setPath_(self, p): self._path = p
        def path(self): return getattr(self, "_path", None)
        def setShadowPath_(self, p): self._shadow_path = p
        def shadowPath(self): return getattr(self, "_shadow_path", None)
        def presentationLayer(self): return self
        def setFillColor_(self, c): self._fill = c
        def setStrokeColor_(self, c): self._stroke = c
        def setBackgroundColor_(self, c): self._bg = c
        def backgroundColor(self): return getattr(self, "_bg", None)
        def setBorderColor_(self, c): self._border = c
        def setBorderWidth_(self, w): self._bw = w
        def setCornerRadius_(self, r): self._cr = r
        def setCornerCurve_(self, c): self._cc = c
        def setMasksToBounds_(self, m): self._mtb = m
        def setLineWidth_(self, w): self._lw = w
        def setLineCap_(self, c): self._lc = c
        def setLineJoin_(self, j): self._lj = j
        def setHidden_(self, h): self._hidden = bool(h)
        def isHidden(self): return getattr(self, "_hidden", False)
        def setOpacity_(self, o): self._opacity = float(o)
        def opacity(self): return getattr(self, "_opacity", 1.0)
        def setTransform_(self, t): self._transform = t
        def addSublayer_(self, sub): self._sublayers.append(sub)
        def addAnimation_forKey_(self, anim, key): self._anims[key] = anim
        def removeAnimationForKey_(self, key): self._anims.pop(key, None)
        def animationForKey_(self, key): return self._anims.get(key)
        def bounds(self): return _Rect(0, 0, 20, 20)
        def frame(self): return getattr(self, "_frame", _Rect(0, 0, 20, 20))
        def setAnchorPoint_(self, p): self._ap = p
        def setPosition_(self, p): self._pos = p
        def setColors_(self, c): self._colors = c
        def colors(self): return getattr(self, "_colors", None)
        def setStartPoint_(self, p): self._sp = p
        def setEndPoint_(self, p): self._ep = p
        def setMask_(self, m): self._mask = m
        def setStrokeStart_(self, v): self._ss = v
        def setStrokeEnd_(self, v): self._se = v
        def setType_(self, t): self._type = t
        def setLocations_(self, locs): self._locs = locs
        def setShadowOpacity_(self, v): self._shadow_opacity = float(v)
        def shadowOpacity(self): return getattr(self, "_shadow_opacity", 0.0)
        def setShadowRadius_(self, v): pass
        def setShadowOffset_(self, v): pass
        def setShadowColor_(self, v): pass
        def setContentsScale_(self, v): pass
        def setSublayers_(self, v): self._sublayers = list(v or [])
        def sublayers(self): return list(self._sublayers)
        def removeFromSuperlayer(self): pass
        def removeAllAnimations(self): self._anims.clear()
        def setName_(self, n): self._name = n
        def name(self): return getattr(self, "_name", "")
        def setNeedsLayout(self): pass
        def setNeedsDisplay(self): pass
        def setBounds_(self, b): self._bounds = b
        def init(self): return self
        def __getattr__(self, name):
            if name.startswith("set") and name.endswith("_"):
                return lambda *a, **kw: None
            raise AttributeError(name)

    class _Obj:
        @classmethod
        def alloc(cls):
            return cls.__new__(cls)
        def init(self):
            return self
        def __getattr__(self, name):
            if name.startswith("set") and name.endswith("_"):
                return lambda *a, **kw: None
            raise AttributeError(name)

    class _ColorMeta(type):
        def __getattr__(cls, name):
            if name.endswith("Color"):
                return lambda: cls(name)
            raise AttributeError(name)

    class _Color(_Obj, metaclass=_ColorMeta):
        def __init__(self, tag="color"):
            self.tag = tag
        def CGColor(self):
            return self.tag
        def colorWithAlphaComponent_(self, a):
            return _Color(f"{self.tag}@{a}")
        def blendedColorWithFraction_ofColor_(self, f, other):
            return self
        @classmethod
        def colorWithName_dynamicProvider_(cls, name, provider):
            return cls(name)
        @classmethod
        def colorWithSRGBRed_green_blue_alpha_(cls, r, g, b, a):
            return cls(f"rgba({r},{g},{b},{a})")

    class _Font(_Obj):
        def __init__(self, size=13.0):
            self._size = float(size)
        def pointSize(self): return self._size
        def fontDescriptor(self):
            return types.SimpleNamespace(fontDescriptorWithDesign_=lambda d: self)
        @classmethod
        def fontWithDescriptor_size_(cls, desc, s): return cls(s)
        @classmethod
        def systemFontSize(cls): return 13.0
        @classmethod
        def smallSystemFontSize(cls): return 11.0
        @classmethod
        def systemFontOfSize_weight_(cls, s, w): return cls(s)
        @classmethod
        def monospacedDigitSystemFontOfSize_weight_(cls, s, w): return cls(s)
        @classmethod
        def monospacedSystemFontOfSize_weight_(cls, s, w): return cls(s)
        @classmethod
        def fontWithName_size_(cls, n, s): return cls(s)

    class _View(_Obj):
        def initWithFrame_(self, frame):
            self._frame = frame
            self._subviews = []
            self._hidden = False
            self._layer = _Layer()
            self._superview = None
            self._identifier = ""
            self._tooltip = None
            self._target = None
            self._action = None
            self._enabled = True
            self._tracking = []
            return self
        def frame(self): return getattr(self, "_frame", _Rect())
        def setFrame_(self, f): self._frame = f
        def setFrameSize_(self, s):
            cur = self.frame()
            w, h = s if isinstance(s, tuple) else (s.width, s.height)
            self._frame = _Rect(cur.origin.x, cur.origin.y, w, h)
        def setFrameOrigin_(self, p):
            cur = self.frame()
            x, y = p if isinstance(p, tuple) else (p.x, p.y)
            self._frame = _Rect(x, y, cur.size.width, cur.size.height)
        def bounds(self):
            f = self.frame()
            return _Rect(0, 0, f.size.width, f.size.height)
        def intrinsicContentSize(self): return self.frame().size
        def addSubview_(self, v):
            v._superview = self
            self._subviews.append(v)
        def addSubview_positioned_relativeTo_(self, v, pos, rel):
            v._superview = self
            self._subviews.insert(0, v)
        def subviews(self): return list(self._subviews)
        def superview(self): return getattr(self, "_superview", None)
        def wantsLayer(self): return True
        def layer(self): return self._layer
        def isHidden(self): return getattr(self, "_hidden", False)
        def setHidden_(self, h): self._hidden = bool(h)
        def alphaValue(self): return getattr(self, "_alpha", 1.0)
        def setAlphaValue_(self, a): self._alpha = float(a)
        def setImageScaling_(self, s): pass
        def setContentTintColor_(self, c): self._tint = c
        def setIdentifier_(self, i): self._identifier = i
        def identifier(self): return getattr(self, "_identifier", "")
        def setToolTip_(self, t): self._tooltip = t
        def toolTip(self): return getattr(self, "_tooltip", None)
        def setAccessibilityTitle_(self, t): self._a11y_title = t
        def accessibilityTitle(self): return getattr(self, "_a11y_title", "")
        def removeAllToolTips(self): pass
        def addToolTipRect_owner_userData_(self, r, o, u): pass
        def setTarget_(self, t): self._target = t
        def target(self): return getattr(self, "_target", None)
        def setAction_(self, a): self._action = a
        def action(self): return getattr(self, "_action", None)
        def setEnabled_(self, e): self._enabled = bool(e)
        def isEnabled(self): return getattr(self, "_enabled", True)
        def window(self): return None
        def setNeedsDisplay_(self, v): pass
        def viewDidChangeEffectiveAppearance(self): pass
        def updateTrackingAreas(self): pass
        def removeTrackingArea_(self, a): pass
        def addTrackingArea_(self, a): self._tracking.append(a)
        def convertPoint_fromView_(self, pt, view): return pt
        def convertRect_toView_(self, r, view): return r
        def scrollToPoint_(self, pt): pass
        def scrollRectToVisible_(self, r): pass
        def effectiveAppearance(self):
            return types.SimpleNamespace(
                performAsCurrentDrawingAppearance_=lambda fn: fn(),
                bestMatchFromAppearancesWithNames_=lambda names: names[0],
            )
        def hitTest_(self, pt):
            f = self.frame()
            if f.origin.x <= pt.x <= f.origin.x + f.size.width and f.origin.y <= pt.y <= f.origin.y + f.size.height:
                return self
            return None
        def scrollWheel_(self, event): pass
        def keyDown_(self, event): pass
        def setNextKeyView_(self, nxt): self._next_key = nxt

    class _Cell(_Obj):
        def __init__(self, text=""):
            self._text = text
        def cellSizeForBounds_(self, b):
            return _Sz(max(12.0, len(self._text) * 7.0), 16.0)
        def setUsesSingleLineMode_(self, v): pass
        def setScrollable_(self, v): pass

    class _TextField(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._text = ""
            self._font = _Font(13.0)
            self._color = _Color("label")
            self._cell = _Cell("")
            return self
        @classmethod
        def labelWithString_(cls, s):
            v = cls.alloc().initWithFrame_(_Rect(0, 0, max(20, len(s) * 7), 16))
            v.setStringValue_(s)
            return v
        @classmethod
        def wrappingLabelWithString_(cls, s):
            return cls.labelWithString_(s)
        def setStringValue_(self, s):
            self._text = str(s)
            self._cell._text = self._text
        def stringValue(self): return self._text
        def setFont_(self, f): self._font = f
        def font(self): return self._font
        def setTextColor_(self, c): self._color = c
        def textColor(self): return self._color
        def intrinsicContentSize(self): return _Sz(max(12.0, len(self._text) * 7.0), 16.0)
        def cell(self): return self._cell
        def attributedStringValue(self):
            return types.SimpleNamespace(
                boundingRectWithSize_options_=lambda sz, opt: _Rect(0, 0, max(12.0, len(self._text) * 7.0), 16.0),
                size=lambda: _Sz(max(12.0, len(self._text) * 7.0), 16.0),
            )
        def currentEditor(self): return None

    class _Button(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._title = ""
            self._state = 0
            self._font = _Font(13.0)
            return self
        @classmethod
        def buttonWithTitle_target_action_(cls, title, target, action):
            v = cls.alloc().initWithFrame_(_Rect(0, 0, 80, 28))
            v.setTitle_(title)
            v.setTarget_(target)
            v.setAction_(action)
            return v
        @classmethod
        def checkboxWithTitle_target_action_(cls, title, target, action):
            return cls.buttonWithTitle_target_action_(title, target, action)
        def setTitle_(self, t): self._title = t
        def title(self): return self._title
        def setState_(self, s): self._state = s
        def state(self): return self._state
        def setFont_(self, f): self._font = f
        def font(self): return self._font
        def setImagePosition_(self, p): self._img_pos = p
        def imagePosition(self): return getattr(self, "_img_pos", 0)
        def setImage_(self, i): self._img = i
        def image(self): return getattr(self, "_img", None)
        def setBordered_(self, b): self._bordered = b
        def setBezelStyle_(self, s): self._bezel = s
        def setButtonType_(self, t): self._btn_type = t
        def setAttributedTitle_(self, t): self._attr_title = t
        def setKeyEquivalent_(self, k): self._key = k
        def setContentTintColor_(self, c): self._tint = c
        def isTransparent(self): return False

    class _Segments(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._labels = []
            self._selected = 0
            return self
        def setSegmentCount_(self, n): self._labels = [""] * n
        def segmentCount(self): return len(self._labels)
        def setLabel_forSegment_(self, lbl, idx): self._labels[idx] = lbl
        def labelForSegment_(self, idx): return self._labels[idx]
        def setWidth_forSegment_(self, w, idx): pass
        def setSelectedSegment_(self, idx): self._selected = idx
        def selectedSegment(self): return self._selected

    class _PopUp(_View):
        def initWithFrame_pullsDown_(self, frame, pd):
            super().initWithFrame_(frame)
            self._items = []
            self._selected = 0
            return self
        def removeAllItems(self):
            self._items = []
            self._selected = 0
        def addItemsWithTitles_(self, titles):
            self._items.extend(titles)
        def selectItemAtIndex_(self, idx):
            self._selected = idx
        def indexOfSelectedItem(self):
            return self._selected
        def titleOfSelectedItem(self):
            return self._items[self._selected] if 0 <= self._selected < len(self._items) else ""
        def itemTitles(self):
            return list(self._items)

    class _ImageView(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._image = None
            self._tint = None
            return self
        def setImage_(self, img): self._image = img
        def setContentTintColor_(self, c): self._tint = c

    class _Image(_Obj):
        @classmethod
        def imageWithSystemSymbolName_accessibilityDescription_(cls, name, desc):
            return cls()
        def imageWithSymbolConfiguration_(self, cfg): return self
        def initWithData_(self, data): return self
        def setSize_(self, s): self._size = s
        def size(self): return getattr(self, "_size", _Sz(16, 16))

    class _MenuItem(_Obj):
        def initWithTitle_action_keyEquivalent_(self, title, action, key):
            self._title = title
            self._action = action
            self._key = key
            self._target = None
            self._rep = None
            self._state = 0
            self._enabled = True
            self._submenu = None
            return self
        @classmethod
        def separatorItem(cls):
            it = cls.alloc().initWithTitle_action_keyEquivalent_("---", None, "")
            it._sep = True
            return it
        def title(self): return self._title
        def action(self): return self._action
        def setTarget_(self, t): self._target = t
        def target(self): return self._target
        def setRepresentedObject_(self, o): self._rep = o
        def representedObject(self): return self._rep
        def setState_(self, s): self._state = s
        def state(self): return self._state
        def setEnabled_(self, e): self._enabled = bool(e)
        def isEnabled(self): return self._enabled
        def setSubmenu_(self, m): self._submenu = m
        def submenu(self): return self._submenu

    class _Menu(_Obj):
        def initWithTitle_(self, title=""):
            self._title = title
            self._items = []
            return self
        def setAutoenablesItems_(self, v): pass
        def addItem_(self, item): self._items.append(item)
        def insertItem_atIndex_(self, item, idx): self._items.insert(idx, item)
        def addItemWithTitle_action_keyEquivalent_(self, title, action, key):
            item = _MenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            self._items.append(item)
            return item
        def itemArray(self): return list(self._items)
        def numberOfItems(self): return len(self._items)
        def itemWithTitle_(self, title):
            return next((it for it in self._items if it.title() == title), None)
        def itemAtIndex_(self, idx): return self._items[idx]

    class _AttrStr(_Obj):
        def initWithString_attributes_(self, s, attrs):
            self._s = s
            return self
        def addAttribute_value_range_(self, k, v, r): pass
        def size(self): return _Sz(len(self._s) * 7.0, 16.0)
        def boundingRectWithSize_options_(self, sz, opt): return _Rect(0, 0, len(self._s) * 7.0, 16.0)

    class _Window(_Obj):
        def initWithContentRect_styleMask_backing_defer_(self, r, s, b, d):
            self._frame = r
            self._visible = False
            self._content = _View.alloc().initWithFrame_(r)
            return self
        def isVisible(self): return self._visible
        def setFrame_display_(self, r, d): self._frame = r
        def setFrame_display_animate_(self, r, d, a): self._frame = r
        def constrainFrameRect_toScreen_(self, r, s): return r
        def isOnActiveSpace(self): return True
        def setAppearance_(self, app): self._appearance = app
        def appearance(self): return getattr(self, "_appearance", "dark")
        def setIgnoresMouseEvents_(self, v): self._ignores_mouse = bool(v)
        def ignoresMouseEvents(self): return getattr(self, "_ignores_mouse", False)
        def setLevel_(self, lvl): self._level = lvl
        def level(self): return getattr(self, "_level", 0)
        def setHasShadow_(self, v): self._has_shadow = bool(v)
        def hasShadow(self): return getattr(self, "_has_shadow", False)
        def setCollectionBehavior_(self, b): self._collection_behavior = b
        def collectionBehavior(self): return getattr(self, "_collection_behavior", 0)
        def setFrameSize_(self, s):
            w, h = s if isinstance(s, tuple) else (s.width, s.height)
            self._frame = _Rect(self._frame.origin.x, self._frame.origin.y, w, h)
        def frame(self): return self._frame
        def contentView(self): return self._content
        def setContentView_(self, v): self._content = v
        def orderOut_(self, s): self._visible = False
        def orderFrontRegardless(self): self._visible = True
        def makeKeyAndOrderFront_(self, s): self._visible = True
        def isKeyWindow(self): return self._visible
        def firstResponder(self): return None
        def makeFirstResponder_(self, v): return True
        def invalidateCursorRectsForView_(self, v): pass
        def center(self): pass
        def setContentSize_(self, s):
            self._frame = _Rect(self._frame.origin.x, self._frame.origin.y, s.width, s.height)
            self._content.setFrame_(_Rect(0, 0, s.width, s.height))
        def frameRectForContentRect_(self, r): return r
        def screen(self): return None

    class _Scroll(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._doc = _View.alloc().initWithFrame_(frame)
            self._clip = _View.alloc().initWithFrame_(frame)
            return self
        def contentView(self): return self._clip
        def documentView(self): return self._doc
        def setDocumentView_(self, v):
            self._doc = v
            v._enclosing_scroll = self
        def reflectScrolledClipView_(self, c): pass

    class _TableColumn(_Obj):
        def initWithIdentifier_(self, ident):
            self._ident = ident
            return self

    class _TableView(_View):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self._columns = []
            self._header = None
            self._enclosing_scroll = None
            self._selected_row = -1
            return self
        def setHeaderView_(self, h): self._header = h
        def headerView(self): return self._header
        def addTableColumn_(self, c): self._columns.append(c)
        def tile(self): pass
        def enclosingScrollView(self): return self._enclosing_scroll
        def selectedRow(self): return self._selected_row
        def selectRowIndexes_byExtendingSelection_(self, idx, ext): self._selected_row = idx

    class _CocoaMod(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith(("NS", "kCA", "kCG")):
                return name
            raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")

    fake_a = _CocoaMod("AppKit")
    fake_a.NSObject = _Obj
    fake_a.NSView = _View
    fake_a.NSWindow = _Window
    fake_a.NSPanel = _Window
    fake_a.NSScrollView = _Scroll
    fake_a.NSTextField = _TextField
    fake_a.NSSecureTextField = _TextField
    fake_a.NSButton = _Button
    fake_a.NSSwitch = _Button
    fake_a.NSSegmentedControl = _Segments
    fake_a.NSPopUpButton = _PopUp
    fake_a.NSImageView = _ImageView
    fake_a.NSImage = _Image
    fake_a.NSImageSymbolConfiguration = types.SimpleNamespace(
        configurationWithPointSize_weight_=lambda s, w: (s, w),
    )
    fake_a.NSMenu = _Menu
    fake_a.NSMenuItem = _MenuItem
    fake_a.NSColor = _Color
    fake_a.NSFont = _Font
    fake_a.NSMutableParagraphStyle = _Obj
    fake_a.NSVisualEffectView = _View
    fake_a.NSTableView = _TableView
    fake_a.NSTableHeaderView = _View
    fake_a.NSTableColumn = _TableColumn
    fake_a.NSTextFieldCell = _Cell
    fake_a.NSTrackingArea = types.SimpleNamespace(
        alloc=lambda: types.SimpleNamespace(
            initWithRect_options_owner_userInfo_=lambda *a: object()
        )
    )
    fake_a.NSWorkspace = types.SimpleNamespace(
        sharedWorkspace=lambda: types.SimpleNamespace(
            accessibilityDisplayShouldReduceMotion=lambda: True,
            accessibilityDisplayShouldReduceTransparency=lambda: False,
            notificationCenter=lambda: types.SimpleNamespace(
                addObserver_selector_name_object_=lambda *a: None,
                removeObserver_=lambda *a: None,
            ),
        )
    )
    fake_a.NSApplication = types.SimpleNamespace(
        sharedApplication=lambda: types.SimpleNamespace(
            setActivationPolicy_=lambda *a: None,
            setDelegate_=lambda *a: None,
            setMainMenu_=lambda *a: None,
            setAppearance_=lambda *a: None,
            activateIgnoringOtherApps_=lambda *a: None,
            terminate_=lambda *a: None,
        )
    )
    fake_a.NSAppearance = types.SimpleNamespace(appearanceNamed_=lambda n: n)
    fake_a.NSStatusBar = types.SimpleNamespace(
        systemStatusBar=lambda: types.SimpleNamespace(
            statusItemWithLength_=lambda length: None,
            removeStatusItem_=lambda item: None,
        )
    )
    fake_a.NSDistributedNotificationCenter = types.SimpleNamespace(
        defaultCenter=lambda: types.SimpleNamespace(
            addObserver_selector_name_object_=lambda *a: None,
            removeObserver_=lambda *a: None,
        )
    )
    fake_a.NSScreen = types.SimpleNamespace(screens=lambda: [], mainScreen=lambda: None)
    fake_a.NSEvent = types.SimpleNamespace(
        mouseLocation=lambda: _Pt(),
        addGlobalMonitorForEventsMatchingMask_handler_=lambda mask, fn: object(),
        addLocalMonitorForEventsMatchingMask_handler_=lambda mask, fn: object(),
        removeMonitor_=lambda mon: None,
    )
    fake_a.NSCursor = types.SimpleNamespace(
        resizeLeftRightCursor=lambda: None,
        resizeUpDownCursor=lambda: None,
        crosshairCursor=lambda: None,
    )
    fake_a.NSAlert = types.SimpleNamespace(alloc=lambda: _Obj())
    for const_name, const_val in (
        ("NSControlStateValueOff", 0), ("NSControlStateValueOn", 1),
        ("NSTextAlignmentLeft", 0), ("NSTextAlignmentRight", 1), ("NSTextAlignmentCenter", 2),
        ("NSLineBreakByTruncatingTail", 4), ("NSImageScaleProportionallyDown", 0),
        ("NSFontWeightRegular", 0.0), ("NSFontWeightMedium", 0.2),
        ("NSFontWeightSemibold", 0.3), ("NSFontWeightBold", 0.4),
        ("NSFontDescriptorSystemDesignRounded", "rounded"),
        ("NSFontDescriptorSystemDesignMonospaced", "mono"),
        ("NSViewWidthSizable", 2), ("NSViewHeightSizable", 16),
        ("NSViewMinXMargin", 1), ("NSViewMaxXMargin", 4), ("NSViewMinYMargin", 8),
        ("NSWindowBelow", -1), ("NSWindowAbove", 1),
        ("NSBezelStyleRounded", 1), ("NSBezelStyleRecessed", 13), ("NSBezelStyleInline", 15),
        ("NSButtonTypeSwitch", 3), ("NSButtonTypeOnOff", 6),
        ("NSImageOnly", 1), ("NSImageLeft", 2), ("NSImageRight", 3), ("NSNoImage", 0),
        ("NSNoBorder", 0), ("NSAlertStyleWarning", 0), ("NSAlertFirstButtonReturn", 1000),
        ("NSAlertSecondButtonReturn", 1001),
        ("NSFontAttributeName", "font"), ("NSForegroundColorAttributeName", "fg"),
        ("NSParagraphStyleAttributeName", "para"),
        ("NSStringDrawingUsesLineFragmentOrigin", 1), ("NSStringDrawingUsesFontLeading", 2),
        ("NSAppearanceNameAqua", "aqua"), ("NSAppearanceNameDarkAqua", "dark"),
        ("NSAccessibilityButtonRole", "AXButton"),
        ("NSTrackingMouseEnteredAndExited", 1), ("NSTrackingActiveAlways", 2),
        ("NSTrackingActiveInKeyWindow", 4), ("NSTrackingInVisibleRect", 8),
        ("NSWindowCollectionBehaviorCanJoinAllSpaces", 1),
        ("NSWindowCollectionBehaviorStationary", 2),
        ("NSWindowCollectionBehaviorIgnoresCycle", 4),
        ("NSWindowCollectionBehaviorFullScreenNone", 8),
        ("NSWindowCollectionBehaviorMoveToActiveSpace", 16),
        ("NSWindowCollectionBehaviorFullScreenAuxiliary", 256),
        ("NSApplicationActivationPolicyAccessory", 1),
        ("NSVariableStatusItemLength", -1),
        ("NSEventMaskLeftMouseUp", 1), ("NSEventMaskRightMouseUp", 2),
        ("NSEventMaskMouseMoved", 32),
        ("NSEventMaskLeftMouseDown", 4), ("NSEventMaskRightMouseDown", 8),
        ("NSEventTypeLeftMouseDown", 1), ("NSEventTypeRightMouseDown", 3),
        ("NSDeviceIndependentModifierFlagsMask", 0xFFFF),
        ("NSEventModifierFlagCommand", 1 << 20), ("NSEventModifierFlagControl", 1 << 18),
        ("NSLeftArrowFunctionKey", "left"), ("NSRightArrowFunctionKey", "right"),
        ("NSWindowStyleMaskTitled", 1), ("NSWindowStyleMaskClosable", 2),
        ("NSWindowStyleMaskResizable", 8), ("NSWindowStyleMaskBorderless", 0),
        ("NSWindowStyleMaskNonactivatingPanel", 128), ("NSBackingStoreBuffered", 2),
        ("NSVisualEffectMaterialPopover", 6), ("NSVisualEffectBlendingModeBehindWindow", 0),
        ("NSVisualEffectStateActive", 1), ("NSVisualEffectStateInactive", 2),
        ("NSFloatingWindowLevel", 3), ("NSNormalWindowLevel", 0),
        ("NSMainMenuWindowLevel", 24), ("NSStatusWindowLevel", 25),
        ("NSApplicationDidChangeScreenParametersNotification", "screen"),
        ("NSWindowDidUpdateNotification", "focus"),
        ("NSWorkspaceDidWakeNotification", "wake"),
        ("NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification", "ax"),
        ("NSWorkspaceActiveSpaceDidChangeNotification", "space"),
        ("NSWorkspaceDidActivateApplicationNotification", "app_act"),
    ):
        setattr(fake_a, const_name, const_val)

    fake_f = types.ModuleType("Foundation")
    fake_f.NSObject = _Obj
    fake_f.NSMakeRect = lambda x, y, w, h: _Rect(x, y, w, h)
    fake_f.NSMakePoint = lambda x, y: _Pt(x, y)
    fake_f.NSMakeSize = lambda w, h: _Sz(w, h)
    fake_f.NSMakeRange = lambda loc, ln: (loc, ln)
    fake_f.NSIndexSet = types.SimpleNamespace(indexSetWithIndex_=lambda idx: idx)
    fake_f.NSPointInRect = lambda p, r: (
        r.origin.x <= p.x <= r.origin.x + r.size.width
        and r.origin.y <= p.y <= r.origin.y + r.size.height
    )
    fake_f.NSMaxY = lambda r: r.origin.y + r.size.height
    fake_f.NSMaxX = lambda r: r.origin.x + r.size.width
    fake_f.NSInsetRect = lambda r, dx, dy: _Rect(r.origin.x + dx, r.origin.y + dy, r.size.width - 2 * dx, r.size.height - 2 * dy)
    fake_f.NSAttributedString = _AttrStr
    fake_f.NSMutableAttributedString = _AttrStr
    fake_f.NSString = types.SimpleNamespace(
        stringWithString_=lambda s: types.SimpleNamespace(
            sizeWithAttributes_=lambda a: _Sz(len(str(s)) * 7.0, 14.0),
        )
    )
    fake_f.NSData = types.SimpleNamespace(dataWithBytes_length_=lambda d, n: d)
    fake_f.NSBundle = types.SimpleNamespace(
        mainBundle=lambda: types.SimpleNamespace(bundleIdentifier=lambda: None, bundlePath=lambda: None)
    )
    fake_f.NSOperationQueue = types.SimpleNamespace(
        mainQueue=lambda: types.SimpleNamespace(addOperationWithBlock_=lambda fn: fn())
    )
    fake_f.NSNotificationCenter = types.SimpleNamespace(
        defaultCenter=lambda: types.SimpleNamespace(
            addObserver_selector_name_object_=lambda *a: None,
            removeObserver_=lambda *a: None,
        )
    )
    fake_f.NSRunLoop = types.SimpleNamespace(
        mainRunLoop=lambda: types.SimpleNamespace(addTimer_forMode_=lambda *a: None)
    )
    fake_f.NSRunLoopCommonModes = "common"
    fake_f.NSTimer = types.SimpleNamespace(
        timerWithTimeInterval_target_selector_userInfo_repeats_=lambda *a: types.SimpleNamespace(invalidate=lambda: None),
        scheduledTimerWithTimeInterval_repeats_block_=lambda interval, rep, blk: types.SimpleNamespace(invalidate=lambda: None),
    )

    fake_q = _CocoaMod("Quartz")
    fake_q.CALayer = types.SimpleNamespace(layer=_Layer, alloc=_Layer)
    fake_q.CAShapeLayer = types.SimpleNamespace(layer=_Layer, alloc=_Layer)
    fake_q.CAGradientLayer = types.SimpleNamespace(layer=_Layer, alloc=_Layer)
    fake_q.CATransaction = types.SimpleNamespace(
        begin=lambda: None, commit=lambda: None, setDisableActions_=lambda v: None,
    )
    fake_q.CGPathCreateWithRoundedRect = lambda *a: "rrect"
    fake_q.CGPathCreateWithEllipseInRect = lambda *a: "ellipse"
    fake_q.CGPathCreateWithRect = lambda *a: "rect"
    fake_q.CGPathCreateMutable = lambda: []
    fake_q.CGPathMoveToPoint = lambda *a: None
    fake_q.CGPathAddLineToPoint = lambda *a: None
    fake_q.CGPathAddCurveToPoint = lambda *a: None
    fake_q.CGPathAddQuadCurveToPoint = lambda *a: None
    fake_q.CGPathAddArc = lambda *a: None
    fake_q.CGPathCloseSubpath = lambda *a: None
    fake_q.kCALineCapRound = "round"
    fake_q.kCALineCapButt = "butt"
    fake_q.kCALineJoinRound = "round"
    fake_q.kCACornerCurveContinuous = "continuous"
    fake_q.kCAGradientLayerAxial = "axial"
    fake_q.kCAGradientLayerConic = "conic"
    fake_q.kCGDesktopIconWindowLevelKey = 1
    fake_q.CGWindowLevelForKey = lambda k: -20
    fake_q.CATransform3DMakeScale = lambda *a: a
    fake_q.CATransform3DMakeRotation = lambda *a: a
    fake_q.CATransform3DMakeTranslation = lambda *a: a
    fake_q.CATransform3DIdentity = (1, 1, 1)

    fake_objc = types.ModuleType("objc")
    fake_objc.python_method = lambda fn: fn
    fake_objc.super = super

    monkeypatch.setitem(sys.modules, "AppKit", fake_a)
    monkeypatch.setitem(sys.modules, "Foundation", fake_f)
    monkeypatch.setitem(sys.modules, "Quartz", fake_q)
    monkeypatch.setitem(sys.modules, "objc", fake_objc)

    root_pkg = sys.modules.get("token_plan_monitor")
    if root_pkg is not None and "token_plan_monitor.macos" not in sys.modules and hasattr(root_pkg, "macos"):
        delattr(root_pkg, "macos")
    macos_pkg = sys.modules.get("token_plan_monitor.macos")
    if macos_pkg is not None:
        for sub, val in list(vars(macos_pkg).items()):
            if isinstance(val, types.ModuleType) and f"token_plan_monitor.macos.{sub}" not in sys.modules:
                delattr(macos_pkg, sub)

    before = set(sys.modules)
    try:
        yield types.SimpleNamespace(A=fake_a, F=fake_f, Q=fake_q, Rect=_Rect, Pt=_Pt, Sz=_Sz)
    finally:
        macos_pkg = sys.modules.get("token_plan_monitor.macos")
        for mod_name in list(sys.modules):
            if mod_name not in before and mod_name.startswith("token_plan_monitor.macos."):
                sys.modules.pop(mod_name, None)
                if macos_pkg is not None:
                    sub = mod_name.removeprefix("token_plan_monitor.macos.")
                    if "." not in sub and hasattr(macos_pkg, sub):
                        delattr(macos_pkg, sub)
        if "token_plan_monitor.macos" not in before and "token_plan_monitor.macos" in sys.modules:
            sys.modules.pop("token_plan_monitor.macos", None)
            if root_pkg is not None and hasattr(root_pkg, "macos"):
                delattr(root_pkg, "macos")
        importlib.invalidate_caches()


def test_macos_subagent_bugfixes_and_live_clock(fake_cocoa):
    from types import SimpleNamespace

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentNotificationEvent, AgentSession
    from token_plan_monitor.macos.agent_details import AgentDetailsController
    from token_plan_monitor.macos.agent_widgets import AgentChipView, SubagentBadgeView
    from token_plan_monitor.macos.notifications import MacNotifier

    # 1. Notification dedupe key distinguishes main vs subagent sessions
    e1 = AgentNotificationEvent("agent_completed", "claude_code", "Claude Code", "hook:claude_code:s1", is_subagent=False)
    e2 = AgentNotificationEvent("agent_completed", "claude_code", "Claude Code", "hook:claude_code:s1:sub:a1", is_subagent=True)
    assert MacNotifier._event_dedupe_key(e1) != MacNotifier._event_dedupe_key(e2)
    assert MacNotifier._event_dedupe_key(e2) == ("agent_completed", "claude_code", True, "hook:claude_code:s1:sub:a1")

    # 2. AgentChipView passes is_subagent=(is_subagent or lead_is_subagent) and handles waiting_count
    chip = AgentChipView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 120, 22))
    chip.set_chip("Claude ↳ Explore 运行中", "running", visible=True, is_subagent=False, lead_is_subagent=True)
    assert chip._indicator._is_subagent is True
    assert chip._indicator._wave._tone_role == "subagent"
    assert chip._tone == "subagent"
    chip.set_chip("Claude 待确认", "running", visible=True, subagent_waiting_count=1)
    assert chip._tone == "warning"

    # 3. SubagentBadgeView warning styling
    badge = SubagentBadgeView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 60, 18))
    badge.set_role("Explore", warning=True)
    assert badge.fill == "warning-tint"
    badge.set_count(2, warning=True)
    assert badge.fill == "warning-tint"
    badge.set_role("Explore", warning=False)
    assert badge.fill == "subagent-tint"

    # 4. AgentDetailsController: idle parent grouped with active subagent, purple waves, collapsed cue, live clock
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession("claude_code", "Claude Code", "idle", "hook", "hook:claude_code:s1", "空闲", None, now, 10),
            AgentSession(
                "claude_code", "Claude Code", "running", "hook", "hook:claude_code:s1:sub:a1",
                "执行 Grep", now - timedelta(seconds=30), now, 10,
                is_subagent=True, parent_session_id="s1", subagent_id="a1", subagent_type="Explore",
            ),
            AgentSession(
                "codex", "Codex", "waiting_approval", "hook", "hook:codex:orphan:sub:b1",
                "等待确认 · Bash", now - timedelta(seconds=15), now, 20,
                is_subagent=True, parent_session_id="missing", subagent_id="b1", subagent_type="Plan",
            ),
        ),
        observed_at=now,
    )
    details_win = fake_cocoa.A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        fake_cocoa.Rect(0, 0, 480, 400), 0, 0, False,
    )
    details_win._visible = True
    host = SimpleNamespace(
        agent_snapshot=snap,
        details=details_win,
        actions=object(),
        collapsed_agent_groups=set(),
        _just_toggled_agent_group=None,
        _live_ui=False,
        toggle_agent_group_collapse=lambda gk: None,
    )
    ctrl = AgentDetailsController(host)
    content = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 456, 400))
    ctrl._render_details_agents_section(content, 10, 456, 408)
    # Idle parent + running subagent stayed grouped (not split), so subagent indicator has _is_subagent=True
    sub_inds = [ind for ind in host._details_agent_indicators if ind._is_subagent]
    assert len(sub_inds) == 2  # orphan subagent + grouped child subagent both marked is_subagent=True
    assert len(host._details_agent_meta_bindings) == 3

    # Live clock updates elapsed meta labels in-place
    before_meta = [lbl.stringValue() for lbl, _ in host._details_agent_meta_bindings]
    ctrl.refresh_agent_details_clock(now=now + timedelta(seconds=125))
    after_meta = [lbl.stringValue() for lbl, _ in host._details_agent_meta_bindings]
    assert after_meta != before_meta

    # Collapsed parent promotes effective_phase from running subagent
    host.collapsed_agent_groups.add("hook:claude_code:s1")
    ctrl.stop_details_agent_animations()
    content2 = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 456, 400))
    ctrl._render_details_agents_section(content2, 10, 456, 408)
    parent_ind = next(ind for ind in host._details_agent_indicators if ind._phase == "running")
    assert parent_ind._is_subagent is True


def test_macos_multi_plan_ui_switching_menu_card_details_history_settings(fake_cocoa, tmp_path):
    from token_plan_monitor.core.appearance import AppearancePreferences
    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.macos.card_plans import stacked_card_min_height
    from token_plan_monitor.macos.ui import MonitorUI

    class _MemKeyring:
        def __init__(self):
            self.data = {}
        def get_password(self, service, username):
            return self.data.get((service, username))
        def set_password(self, service, username, value):
            self.data[(service, username)] = value
        def delete_password(self, service, username):
            self.data.pop((service, username), None)

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    s1 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing",
        account_id="volc_main", account_label="方舟主号", target_id="volc_main:agent_plan",
        snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 25, now + timedelta(hours=3)),)),
    )
    s2 = MonitorViewState(
        status="ok", provider="bailian", region="cn-beijing",
        account_id="bailian_team", account_label="百炼团队", target_id="bailian_team:token_plan",
        snapshot=UsageSnapshot("token_plan", now, (QuotaWindow("monthly", 88, now + timedelta(days=5)),)),
    )
    s3 = MonitorViewState(
        status="error", provider="antigravity", region="local",
        account_id="default_antigravity", account_label="", target_id="default_antigravity:antigravity_plan",
        error="未检测到本地服务",
    )
    accts = (
        PlanAccountConfig("volc_main", "volcengine", "cn-beijing", "方舟主号", True, "all"),
        PlanAccountConfig("bailian_team", "bailian", "cn-beijing", "百炼团队", True, "token_plan"),
        PlanAccountConfig("default_antigravity", "antigravity", "local", "", True, "all"),
    )
    multi = MultiPlanViewState(
        items=(s1, s2, s3), accounts=accts, active_target_id=s1.target_id, overview_mode="all",
    )

    class _MultiMonitor:
        def __init__(self):
            self.multi = multi
            self.on_state = None
            self.on_multi_state = None
            self.notifier = None
            self.saved_calls = []
        def start(self): pass
        def stop(self): pass
        def get_state(self): return self.multi.active_state
        def get_multi_state(self): return self.multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass
        def set_active_target(self, target_id, *, persist=True):
            self.multi = MultiPlanViewState(
                items=self.multi.items, accounts=self.multi.accounts,
                active_target_id=target_id, overview_mode=self.multi.overview_mode,
            )
            return self.multi
        def set_overview_mode(self, mode, *, persist=True):
            self.multi = MultiPlanViewState(
                items=self.multi.items, accounts=self.multi.accounts,
                active_target_id=self.multi.active_target_id, overview_mode=mode,
            )
            return Settings(overview_mode=mode)
        def save_accounts(self, accounts, **kwargs):
            self.saved_calls.append((tuple(accounts), kwargs))
            return (1, 1)
        def test_plan_account(self, account, credentials):
            return [s1.snapshot]

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id=s1.target_id))
    mon = _MultiMonitor()
    ui = MonitorUI(mon, storage)

    assert ui.multi_state.has_multiple
    assert ui.state.target_id == s1.target_id

    # Menu: multi-plan lines, 切换套餐 submenu with checkmark, 悬浮卡：多套餐同屏 toggle
    menu = ui.make_menu()
    switch_item = menu.itemWithTitle_("切换套餐")
    assert switch_item is not None and switch_item.submenu().numberOfItems() == 3
    assert switch_item.submenu().itemAtIndex_(0).state() == 1
    assert switch_item.submenu().itemAtIndex_(1).state() == 0
    stacked_item = menu.itemWithTitle_("悬浮卡：多套餐同屏")
    assert stacked_item is not None and stacked_item.state() == 0

    # Actions trampolines: nextPlan_, prevPlan_, toggleCardPlanMode_
    ui.actions.nextPlan_(None)
    assert ui.state.target_id == s2.target_id
    ui.actions.prevPlan_(None)
    assert ui.state.target_id == s1.target_id
    ui.actions.toggleCardPlanMode_(None)
    assert ui.card_plan_mode == "stacked"
    assert storage.load_appearance() == AppearancePreferences(card_plan_mode="stacked")
    assert stacked_card_min_height(3) >= 133
    assert stacked_card_min_height(5) > stacked_card_min_height(3)

    # CardView scrollWheel_ cycles plan target
    ui.create_card()
    ui.card._visible = True
    ui.render_card()
    assert sum(not r.isHidden() for r in ui.card_stacked_rows) == 3
    wheel_ev = type("Wheel", (), {"scrollingDeltaY": lambda self: -3.0, "deltaY": lambda self: -3.0})()
    ui.card_view.scrollWheel_(wheel_ev)
    assert ui.state.target_id == s2.target_id

    # Details window: overview 'all' -> switcher -> focus single plan
    ui.show_details()
    assert ui.details_plan_switcher is not None
    assert ui.details_plan_switcher.segmentCount() == 4  # 全部 (3) + 3 plans
    ui.command(f"focus-plan:{s2.target_id}")
    assert ui.multi_state.overview_mode == "single"
    assert ui.state.target_id == s2.target_id
    ui.details_plan_switcher.setSelectedSegment_(0)
    ui.actions.planSegmentChanged_(ui.details_plan_switcher)
    assert ui.multi_state.overview_mode == "all"

    # History window: account switcher shown for multi-plan & switches target
    ui.show_history()
    assert not ui.history_plan_account_control.isHidden()
    assert len(ui.history_plan_account_control.itemTitles()) == 3
    ui.history_plan_account_control.selectItemAtIndex_(1)
    ui.command("history-plan-account")
    assert ui.history_target_id == s2.target_id

    # Settings: account tab multi-plan CRUD + preferences card_plan_mode
    ui.open_settings("account")
    assert ui.plan_account_popup is not None
    assert len(ui.plan_account_popup.itemTitles()) == 3
    # Active target is s2 (bailian_team), so opening settings selects bailian_team with bailian provider
    assert ui._plan_selected_id == "bailian_team"
    assert ui.settings_provider == "bailian"
    # Switch configured account popup to volc_main
    ui.plan_account_popup.selectItemAtIndex_(0)
    ui.command("plan-account-popup")
    ui.flush_settings_rebuild()
    assert ui._plan_selected_id == "volc_main"
    assert ui.settings_provider == "volcengine"
    ui.fields["ak"].setStringValue_("AK-test")
    ui.fields["sk"].setStringValue_("SK-test")
    ui.save_settings()
    assert len(mon.saved_calls) == 1
    assert mon.saved_calls[0][1]["query_account_id"] == "volc_main"

    # Test connection action populates _plan_test_events and drains cleanly
    ui._account_query = None
    ui.set_account_editable(True)
    ui.plan_test_account_action()
    deadline = time.monotonic() + 2.0
    waiter = threading.Event()
    while time.monotonic() < deadline and ui._plan_test_events.empty():
        waiter.wait(0.01)
    ui.drain_plan_test()
    assert "连接成功" in ui.setting_error.stringValue()

    # Delete account action invokes save_accounts with deleted_account_ids
    ui._confirm_override = True
    ui.plan_delete_account_action()
    ui._confirm_override = None
    assert mon.saved_calls[-1][1]["deleted_account_ids"] == ("volc_main",)

    ui.show_settings_page("preferences")
    ui.card_plan_mode_segments.setSelectedSegment_(0)
    ui.save_monitor_preferences()
    assert ui.card_plan_mode == "single"
    assert storage.load_appearance().card_plan_mode == "single"

    # Details >4 plans renders NSPopUpButton switcher instead of KeyboardSegments
    extra_items = tuple(
        MonitorViewState(
            status="ok", provider="volcengine", account_id=f"acct_{i}",
            account_label=f"账号{i}", target_id=f"acct_{i}:agent_plan",
        )
        for i in range(5)
    )
    ui.render(MultiPlanViewState(items=extra_items, active_target_id="acct_0:agent_plan", overview_mode="all"))
    ui.render_details()
    assert hasattr(ui.details_plan_switcher, "indexOfSelectedItem")
    assert len(ui.details_plan_switcher.itemTitles()) == 6  # 全部 (5) + 5 plans

    # drain_events prefers multi_events over redundant single events
    ui.multi_events.put(multi)
    ui.events.put(s3)
    ui.drain_events()
    assert ui.multi_state.has_multiple and ui.state.target_id == s1.target_id

    # refresh_display_clock calls agent_details_ctrl.refresh_agent_details_clock
    called = []
    ui.agent_details_ctrl.refresh_agent_details_clock = lambda now=None: called.append(now)
    ui._display_second = -1
    ui.refresh_display_clock()
    assert len(called) == 1


def test_macos_popup_duplicate_titles_and_disambiguation(fake_cocoa, tmp_path):
    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.macos.ui import MonitorUI
    from token_plan_monitor.macos.widgets import disambiguate_titles, set_popup_titles
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredViewState,
    )

    # 1. Real-AppKit-like popup where addItemsWithTitles_ silently deduplicates, while NSMenu keeps 1:1 indices
    class _AppKitDedupPopUp:
        def __init__(self):
            self._menu = fake_cocoa.A.NSMenu.alloc().initWithTitle_("")
            self._selected = 0

        def menu(self):
            return self._menu

        def removeAllItems(self):
            self._menu._items.clear()
            self._selected = 0

        def addItemsWithTitles_(self, titles):
            seen = set()
            for t in titles:
                if t not in seen:
                    seen.add(t)
                    self._menu.addItemWithTitle_action_keyEquivalent_(t, None, "")

        def selectItemAtIndex_(self, idx):
            if not 0 <= idx < self._menu.numberOfItems():
                raise IndexError("NSRangeException")
            self._selected = idx

        def itemTitles(self):
            return [it.title() for it in self._menu.itemArray()]

    popup = _AppKitDedupPopUp()
    set_popup_titles(popup, ["火山方舟", "火山方舟", "火山方舟"])
    assert len(popup.itemTitles()) == 3
    popup.selectItemAtIndex_(2)  # must not raise NSRangeException

    # 2. Disambiguation preserves 1:1 length and makes duplicates distinct
    assert disambiguate_titles(["火山方舟", "火山方舟"], ["volc_1", "volc_2"]) == [
        "火山方舟 (volc_1)", "火山方舟 (volc_2)",
    ]
    assert disambiguate_titles(["A", "A", "A"]) == ["A", "A #2", "A #3"]
    assert disambiguate_titles(["A", "B"], ["h1", "h2"]) == ["A", "B"]

    # 3. End-to-end duplicate account labels in settings, history (plan & metered), and details >4 switcher
    class _MemKeyring:
        def __init__(self):
            self.data = {}
        def get_password(self, s, u): return self.data.get((s, u))
        def set_password(self, s, u, v): self.data[(s, u)] = v
        def delete_password(self, s, u): self.data.pop((s, u), None)

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    accts = tuple(
        PlanAccountConfig(f"volc_{i}", "volcengine", "cn-beijing", "工作号", True, "agent_plan")
        for i in range(5)
    )
    items = tuple(
        MonitorViewState(
            status="ok", provider="volcengine", region="cn-beijing",
            account_id=f"volc_{i}", account_label="工作号", target_id=f"volc_{i}:agent_plan",
            snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 40, now + timedelta(hours=2)),)),
        )
        for i in range(5)
    )
    multi = MultiPlanViewState(items=items, accounts=accts, active_target_id="volc_0:agent_plan", overview_mode="all")

    class _Mon:
        on_state = on_multi_state = notifier = None
        def start(self): pass
        def stop(self): pass
        def get_state(self): return items[0]
        def get_multi_state(self): return multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id="volc_0:agent_plan"))
    ui = MonitorUI(_Mon(), storage)

    ui.open_settings("account")
    plan_titles = ui.plan_account_popup.itemTitles()
    assert len(plan_titles) == 5 and len(set(plan_titles)) == 5

    ui.show_details()
    sw_titles = ui.details_plan_switcher.itemTitles()
    assert len(sw_titles) == 6 and len(set(sw_titles)) == 6

    ui.show_history()
    hist_plan_titles = ui.history_plan_account_control.itemTitles()
    assert len(hist_plan_titles) == 5 and len(set(hist_plan_titles)) == 5
    ui.history_plan_account_control.selectItemAtIndex_(3)
    ui.command("history-plan-account")
    assert ui.history_target_id == "volc_3:agent_plan"

    m_cfg1 = MeteredAccountConfig("m1", "openai_compatible", "同名按量", base_url="https://a.example", currency="USD")
    m_cfg2 = MeteredAccountConfig("m2", "openai_compatible", "同名按量", base_url="https://b.example", currency="USD")
    ui.metered_state = MeteredViewState(
        accounts=(MeteredAccountState(config=m_cfg1), MeteredAccountState(config=m_cfg2)),
    )
    ui.view_mode = "metered"
    ui.render_history()
    m_titles = ui.history_metered_account_control.itemTitles()
    assert len(m_titles) == 3 and len(set(m_titles)) == 3


def test_macos_stacked_plan_row_hittest_and_click_drag(fake_cocoa):
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.macos.card_plans import StackedPlanRowView

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    state = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing",
        account_id="volc_1", account_label="主号", target_id="volc_1:agent_plan",
        snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 30, now + timedelta(hours=2)),)),
    )
    row = StackedPlanRowView.alloc().initWithFrame_(fake_cocoa.Rect(14, 34, 240, 28))
    selected = []
    row.configure_plan(state, quota_display(state, now), is_active=False, on_select=selected.append)

    assert row.acceptsFirstMouse_(None) is True
    assert row.hitTest_(fake_cocoa.Pt(40, 48)) is row
    assert row.hitTest_(fake_cocoa.Pt(5, 48)) is None
    row.setHidden_(True)
    assert row.hitTest_(fake_cocoa.Pt(40, 48)) is None
    row.setHidden_(False)

    def _ev(x, y, mods=0):
        return type("Ev", (), {"locationInWindow": lambda self: fake_cocoa.Pt(x, y), "modifierFlags": lambda self: mods})()

    # mouseUp without prior mouseDown must not select
    row.mouseUp_(_ev(20, 14))
    assert selected == []

    # Click with slight jitter <= 5pt inside bounds selects
    row.mouseDown_(_ev(20, 14))
    row.mouseUp_(_ev(23, 17))
    assert selected == ["volc_1:agent_plan"]
    assert row._pressed is False

    # Drag > 5pt does not select and resets _pressed
    row.mouseDown_(_ev(20, 14))
    row.mouseDragged_(_ev(32, 14))
    row.mouseUp_(_ev(32, 14))
    assert selected == ["volc_1:agent_plan"]
    assert row._pressed is False

    # Release outside bounds does not select
    row.mouseDown_(_ev(20, 14))
    row.mouseUp_(_ev(20, 40))
    assert selected == ["volc_1:agent_plan"]


def test_macos_settings_creating_new_plan_test_seq_cred_isolation_and_popup_refresh(fake_cocoa, tmp_path):
    from token_plan_monitor.core.models import Credentials, Settings
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.macos.settings_window import SettingsWindowController
    from token_plan_monitor.macos.ui import MonitorUI

    assert not hasattr(SettingsWindowController, "_build_alert_group")

    class _MemKeyring:
        def __init__(self):
            self.data = {}
        def get_password(self, s, u): return self.data.get((s, u))
        def set_password(self, s, u, v): self.data[(s, u)] = v
        def delete_password(self, s, u): self.data.pop((s, u), None)

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    accts = (
        PlanAccountConfig("volc_main", "volcengine", "cn-beijing", "方舟主号", True, "all"),
        PlanAccountConfig("bailian_team", "bailian", "cn-beijing", "百炼团队", True, "token_plan"),
    )
    s1 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing", revision=1,
        account_id="volc_main", account_label="方舟主号", target_id="volc_main:agent_plan",
        snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 25, now + timedelta(hours=3)),)),
    )
    s2 = MonitorViewState(
        status="ok", provider="bailian", region="cn-beijing", revision=1,
        account_id="bailian_team", account_label="百炼团队", target_id="bailian_team:token_plan",
        snapshot=UsageSnapshot("token_plan", now, (QuotaWindow("monthly", 60, now + timedelta(days=5)),)),
    )
    multi = MultiPlanViewState(items=(s1, s2), accounts=accts, active_target_id=s1.target_id, overview_mode="all")

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id=s1.target_id))
    storage.save_credentials(Credentials("AK-volc-default", "SK-volc-default"), "volcengine")
    storage.save_credentials(Credentials("AK-volc-main", "SK-volc-main"), "volcengine", account_id="volc_main")
    storage.save_credentials(Credentials("AK-bailian", "SK-bailian"), "bailian", account_id="bailian_team")

    class _Mon:
        on_state = on_multi_state = notifier = None
        def __init__(self):
            self.rev = 1
        def start(self): pass
        def stop(self): pass
        def get_state(self): return s1
        def get_multi_state(self): return multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass
        def save_accounts(self, accounts, **kwargs):
            self.rev += 1
            storage.save_settings(Settings(provider=accounts[0].provider, accounts=tuple(accounts)))
            return (self.rev, 1)

    ui = MonitorUI(_Mon(), storage)
    ui.open_settings("account")

    # P1 #10: "新增账号" appends "（新增账号）" at end and selects it so Account 0 is selectable
    ui.plan_new_account_action()
    titles = ui.plan_account_popup.itemTitles()
    assert titles[-1] == "（新增账号）"
    assert ui.plan_account_popup.indexOfSelectedItem() == len(titles) - 1
    assert ui._plan_account_ids[-1] is None
    ui.plan_account_popup.selectItemAtIndex_(0)
    ui.command("plan-account-popup")
    ui.flush_settings_rebuild()
    assert ui._plan_selected_id == "volc_main"
    assert "（新增账号）" not in ui.plan_account_popup.itemTitles()

    # P1 #16: Mid-edit provider switch in multi-account setup does NOT leak default provider credentials
    ui.plan_account_popup.selectItemAtIndex_(1)
    ui.command("plan-account-popup")
    ui.flush_settings_rebuild()
    assert ui._plan_selected_id == "bailian_team"
    assert ui.settings_provider == "bailian"
    ui.provider_popup.selectItemAtIndex_(0)  # volcengine
    ui.provider_changed("account")
    ui.flush_settings_rebuild()
    assert ui.settings_provider == "volcengine"
    assert ui.existing is None
    assert ui.fields["ak"].stringValue() == ""

    # P1 #9: _plan_test_seq invalidates on provider switch, account select, new, delete, save, close;
    # and drain_plan_test_events does not re-enable plan_test_btn while _account_query is active
    stale_seq = ui._plan_test_seq
    ui._plan_test_inflight = True
    ui.provider_changed("account")
    assert ui._plan_test_seq > stale_seq and ui._plan_test_inflight is False

    ui._plan_test_events.put((stale_seq, True, "stale result"))
    ui.drain_plan_test()
    assert "stale result" not in ui.setting_error.stringValue()

    seq_before_new = ui._plan_test_seq
    ui._plan_test_inflight = True
    ui.plan_new_account_action()
    assert ui._plan_test_seq > seq_before_new and ui._plan_test_inflight is False

    # Save new enabled account -> refreshes plan_account_popup immediately & invalidates test seq
    ui.fields["plan_label"].setStringValue_("新方舟号")
    ui.fields["ak"].setStringValue_("AK-new")
    ui.fields["sk"].setStringValue_("SK-new")
    seq_before_save = ui._plan_test_seq
    ui.save_settings()
    assert ui._plan_test_seq > seq_before_save
    assert any("新方舟号" in t for t in ui.plan_account_popup.itemTitles())
    assert "（新增账号）" not in ui.plan_account_popup.itemTitles()
    assert ui.plan_test_btn.isEnabled() is False

    # Even a matching-seq test event must NOT re-enable plan_test_btn during active _account_query
    ui._plan_test_events.put((ui._plan_test_seq, True, "race ok"))
    ui.drain_plan_test()
    assert ui.plan_test_btn.isEnabled() is False

    # P1 #11: Failed query refreshes popup while preserving error banner & focus on "ak"
    focused = []
    ui.focus_settings_field = lambda key, shake=False: focused.append(key)
    new_acct_id = ui._plan_selected_id
    err_state = MonitorViewState(
        status="error", provider="volcengine", region="cn-beijing", revision=ui._account_query[0],
        attempt_id=ui._account_query[1] + 1, account_id=new_acct_id, error="鉴权失败", error_category="authentication",
    )
    ui.update_account_query(err_state)
    assert "已保存，查询失败" in ui.setting_error.stringValue()
    assert focused == ["ak"]
    assert any("新方舟号" in t for t in ui.plan_account_popup.itemTitles())

    # Background-tab non-closing success refreshes popup without switching tabs
    ui.show_settings_page("preferences")
    ui._account_query = (99, 1)
    ui._account_query_id = new_acct_id
    updated_accts = tuple(
        PlanAccountConfig(a.account_id, a.provider, a.region, "后台重命名" if a.account_id == new_acct_id else a.label, a.enabled, a.plan_scope)
        for a in storage.load_settings().effective_accounts()
    )
    storage.save_settings(Settings(provider="volcengine", accounts=updated_accts))
    ok_state = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing", revision=99,
        attempt_id=2, account_id=new_acct_id,
        snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 50, now + timedelta(hours=2)),)),
    )
    ui.update_account_query(ok_state)
    assert ui.settings.isVisible() and ui.settings_page == "preferences"
    assert any("后台重命名" in t for t in ui.plan_account_popup.itemTitles())
    assert ui.settings_messages["account"] == ("连接成功", "ok")

    # close_settings & delete also bump _plan_test_seq
    ui.show_settings_page("account")
    seq_before_del = ui._plan_test_seq
    ui._plan_test_inflight = True
    ui._confirm_override = True
    ui.plan_delete_account_action()
    ui._confirm_override = None
    assert ui._plan_test_seq > seq_before_del and ui._plan_test_inflight is False

    seq_before_close = ui._plan_test_seq
    ui._plan_test_inflight = True
    ui.close_settings()
    assert ui._plan_test_seq > seq_before_close and ui._plan_test_inflight is False


def test_macos_card_stacked_height_restore_spinner_theme_and_history_layout(fake_cocoa, tmp_path):
    from token_plan_monitor.core.appearance import RING_CARD_MIN_HEIGHT
    from token_plan_monitor.core.models import Settings, WidgetPreferences
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.macos.ui import MonitorUI
    from token_plan_monitor.macos.widgets import HISTORY_WIDTH
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredViewState,
    )

    class _MemKeyring:
        def __init__(self):
            self.data = {}
        def get_password(self, s, u): return self.data.get((s, u))
        def set_password(self, s, u, v): self.data[(s, u)] = v
        def delete_password(self, s, u): self.data.pop((s, u), None)

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    items = tuple(
        MonitorViewState(
            status="ok", provider="volcengine", region="cn-beijing",
            account_id=f"acct_{i}", account_label=f"账号{i}", target_id=f"acct_{i}:agent_plan",
            snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 30, now + timedelta(hours=2)),)),
            is_refreshing=(i == 1),
            history=(
                UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 30, now + timedelta(hours=2)),)),
                UsageSnapshot("coding_plan", now, (QuotaWindow("five_hour", 40, now + timedelta(hours=2)),)),
            ),
        )
        for i in range(4)
    )
    accts = tuple(
        PlanAccountConfig(f"acct_{i}", "volcengine", "cn-beijing", f"账号{i}", True, "all")
        for i in range(4)
    )
    multi = MultiPlanViewState(
        items=items, accounts=accts, active_target_id="acct_0:agent_plan",
        is_refreshing=True, overview_mode="all",
    )

    class _Mon:
        on_state = on_multi_state = notifier = None
        def start(self): pass
        def stop(self): pass
        def get_state(self): return items[0]
        def get_multi_state(self): return multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id="acct_0:agent_plan"))
    storage.save_widget_preferences(WidgetPreferences(height=136, visible=True))
    ui = MonitorUI(_Mon(), storage)

    # P1 #14: apply_appearance_theme also calls apply_island_materials
    island_calls = []
    ui.island_ctrl.apply_island_materials = lambda: island_calls.append(True)
    ui.apply_appearance_theme("dark")
    assert island_calls == [True]

    # P1 #13: restore single-mode height on stacked -> single (and clamp to new min height)
    ui.create_card()
    ui.card._visible = True
    ui.render_card()
    single_h = ui.card.frame().size.height
    assert single_h == 136

    ui.set_card_plan_mode("stacked", persist=False)
    stacked_h = ui.card.frame().size.height
    assert stacked_h > single_h
    assert ui._single_card_height == single_h

    # P2 #20: stacked spinner visibility follows multi_state.is_refreshing when active item is idle
    revealed = []
    ui.card_refresh_button.set_revealed = lambda flag, animate=True: revealed.append(flag)
    assert ui.state.is_refreshing is False and ui.multi_state.is_refreshing is True
    ui._card_hovered = False
    ui._card_show_text = False
    ui.update_refresh_visibility(animate=False)
    assert revealed[-1] is True

    ui.set_card_plan_mode("single", persist=False)
    assert ui.card.frame().size.height == single_h

    # Clamp restored single height when switching quota_style to ring before returning to single
    ui.set_card_plan_mode("stacked", persist=False)
    ui.quota_style = "ring"
    ui.set_card_plan_mode("single", persist=False)
    assert ui.card.frame().size.height >= RING_CARD_MIN_HEIGHT

    # P2 #20: history_window non-overlapping header layout at width=600 when pill + both popups are visible
    m_cfg = MeteredAccountConfig("m1", "openai_compatible", "按量主号", base_url="https://a.example", currency="USD")
    ui.metered_state = MeteredViewState(accounts=(MeteredAccountState(config=m_cfg),))
    ui.show_history()
    assert not ui.history_mode_pill.isHidden()
    assert not ui.history_plan_control.isHidden()
    assert not ui.history_plan_account_control.isHidden()

    f_title = ui.history_title.frame()
    f_acct = ui.history_plan_account_control.frame()
    f_plan = ui.history_plan_control.frame()
    f_pill = ui.history_mode_pill.frame()
    assert f_title.size.width >= 90
    assert fake_cocoa.F.NSMaxX(f_title) <= f_acct.origin.x
    assert fake_cocoa.F.NSMaxX(f_acct) <= f_plan.origin.x
    assert fake_cocoa.F.NSMaxX(f_plan) <= f_pill.origin.x
    assert fake_cocoa.F.NSMaxX(f_pill) <= HISTORY_WIDTH


def test_macos_quota_alert_dedupe_key_multi_plan_targets(fake_cocoa):
    from token_plan_monitor.core.alerts import AlertEvent
    from token_plan_monitor.macos.notifications import MacNotifier

    ev_a = AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10, "Agent Plan", target_id="acct_a:agent_plan")
    ev_b = AlertEvent("low_quota", "five_hour", "volcengine", 6.0, 10, "Agent Plan", target_id="acct_b:agent_plan")
    ev_a_new = AlertEvent("low_quota", "five_hour", "volcengine", 3.0, 10, "Agent Plan", target_id="acct_a:agent_plan")
    ev_no_tid_v = AlertEvent("low_quota", "five_hour", "volcengine", 7.0, 10, "Agent Plan")
    ev_no_tid_b = AlertEvent("low_quota", "five_hour", "bailian", 7.0, 10, "Token Plan")

    assert MacNotifier._event_dedupe_key(ev_a) == ("low_quota", "five_hour", "acct_a:agent_plan")
    assert MacNotifier._event_dedupe_key(ev_b) == ("low_quota", "five_hour", "acct_b:agent_plan")
    assert MacNotifier._event_dedupe_key(ev_no_tid_v) == ("low_quota", "five_hour", "volcengine")
    assert MacNotifier._event_dedupe_key(ev_no_tid_b) == ("low_quota", "five_hour", "bailian")

    notifier = MacNotifier(center=None, legacy_center=None)
    notifier._enqueue_pending(ev_a)
    notifier._enqueue_pending(ev_b)
    notifier._enqueue_pending(ev_a_new)
    assert len(notifier._pending) == 2
    assert {e.target_id: e.remaining_percent for e in notifier._pending} == {
        "acct_a:agent_plan": 3.0,
        "acct_b:agent_plan": 6.0,
    }


def test_macos_stacked_plan_row_drag_passthrough_and_active_click(fake_cocoa, tmp_path):
    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.macos.card_plans import StackedPlanRowView
    from token_plan_monitor.macos.ui import MonitorUI

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    s1 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing",
        account_id="volc_1", account_label="主号", target_id="volc_1:agent_plan",
        snapshot=UsageSnapshot("agent_plan", now, (QuotaWindow("five_hour", 30, now + timedelta(hours=2)),)),
    )
    s2 = MonitorViewState(
        status="ok", provider="bailian", region="cn-beijing",
        account_id="bailian_2", account_label="副号", target_id="bailian_2:token_plan",
        snapshot=UsageSnapshot("token_plan", now, (QuotaWindow("monthly", 50, now + timedelta(days=3)),)),
    )

    class _FakeParent(fake_cocoa.A.NSView):
        def initWithFrame_(self, frame):
            super().initWithFrame_(frame)
            self.calls = []
            return self
        def mouseDown_(self, event):
            self.calls.append(("down", event))
        def mouseDragged_(self, event):
            self.calls.append(("drag", event))
        def mouseUp_(self, event):
            self.calls.append(("up", event))

    parent = _FakeParent.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 320, 180))
    row = StackedPlanRowView.alloc().initWithFrame_(fake_cocoa.Rect(14, 34, 240, 28))
    parent.addSubview_(row)

    selected = []
    opened = []
    row.configure_plan(
        s1, quota_display(s1, now), is_active=False,
        on_select=selected.append, on_open_details=lambda: opened.append("details"),
    )

    def _ev(x, y, mods=0):
        return type("Ev", (), {"locationInWindow": lambda self: fake_cocoa.Pt(x, y), "modifierFlags": lambda self: mods})()

    # Drag > 5pt forwards saved press event once to superview, then drag & mouseUp without selecting
    ev_down = _ev(20, 14)
    ev_small = _ev(23, 16)
    ev_drag1 = _ev(32, 14)
    ev_drag2 = _ev(45, 20)
    ev_up = _ev(45, 20)
    row.mouseDown_(ev_down)
    row.mouseDragged_(ev_small)
    assert parent.calls == []
    row.mouseDragged_(ev_drag1)
    assert parent.calls == [("down", ev_down), ("drag", ev_drag1)]
    row.mouseDragged_(ev_drag2)
    assert parent.calls == [("down", ev_down), ("drag", ev_drag1), ("drag", ev_drag2)]
    row.mouseUp_(ev_up)
    assert parent.calls == [("down", ev_down), ("drag", ev_drag1), ("drag", ev_drag2), ("up", ev_up)]
    assert selected == [] and opened == []
    assert row._pressed is False and row._dragging is False

    # Inactive row click selects target without opening details
    row.mouseDown_(_ev(20, 14))
    row.mouseUp_(_ev(21, 14))
    assert selected == ["volc_1:agent_plan"] and opened == []

    # Active row click calls on_open_details when provided
    row.configure_plan(
        s1, quota_display(s1, now), is_active=True,
        on_select=selected.append, on_open_details=lambda: opened.append("details"),
    )
    row.mouseDown_(_ev(20, 14))
    row.mouseUp_(_ev(20, 14))
    assert opened == ["details"]
    assert selected == ["volc_1:agent_plan"]

    # Active row click falls back to on_select when on_open_details is None
    row.configure_plan(s1, quota_display(s1, now), is_active=True, on_select=selected.append)
    row.mouseDown_(_ev(20, 14))
    row.mouseUp_(_ev(20, 14))
    assert selected == ["volc_1:agent_plan", "volc_1:agent_plan"]

    # End-to-end: render_stacked_plan_card wires on_open_details=shell.show_details and CardView drag clamps/saves
    class _MemKeyring:
        def __init__(self): self.data = {}
        def get_password(self, s, u): return self.data.get((s, u))
        def set_password(self, s, u, v): self.data[(s, u)] = v
        def delete_password(self, s, u): self.data.pop((s, u), None)

    accts = (
        PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "主号", True, "agent_plan"),
        PlanAccountConfig("bailian_2", "bailian", "cn-beijing", "副号", True, "token_plan"),
    )
    multi = MultiPlanViewState(items=(s1, s2), accounts=accts, active_target_id=s1.target_id, overview_mode="all")

    class _Mon:
        on_state = on_multi_state = notifier = None
        def start(self): pass
        def stop(self): pass
        def get_state(self): return s1
        def get_multi_state(self): return multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id=s1.target_id))
    ui = MonitorUI(_Mon(), storage)
    ui.create_card()
    ui.card._visible = True
    ui.set_card_plan_mode("stacked", persist=False)
    active_row = ui.card_stacked_rows[0]
    assert active_row._is_active is True
    assert active_row._on_open_details == ui.details_ctrl.show_details

    # Dragging active_row inside real CardView forwards to CardView and invokes clamp_and_save_card()
    clamped = []
    ui.card_ctrl.clamp_and_save_card = lambda: clamped.append(True)
    ui.card_view.window = lambda: ui.card
    mouse_pts = iter([fake_cocoa.Pt(100, 100), fake_cocoa.Pt(100, 100), fake_cocoa.Pt(130, 110)])
    ui.card_view._mouse_location = lambda: next(mouse_pts)
    active_row.mouseDown_(_ev(20, 14))
    active_row.mouseDragged_(_ev(32, 14))
    active_row.mouseDragged_(_ev(50, 24))
    active_row.mouseUp_(_ev(50, 24))
    assert clamped == [True]


def test_macos_precommit_account_drafts_provider_switch_history_queryerror_and_details(
    fake_cocoa, monkeypatch, tmp_path,
):
    from token_plan_monitor.core.models import Credentials, QueryError, Settings
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig
    from token_plan_monitor.macos.ui import MonitorUI
    ui_mod = sys.modules["token_plan_monitor.macos.ui"]

    class _MemKeyring:
        def __init__(self): self.data = {}
        def get_password(self, s, u): return self.data.get((s, u))
        def set_password(self, s, u, v): self.data[(s, u)] = v
        def delete_password(self, s, u): self.data.pop((s, u), None)

    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    hist_a = (
        UsageSnapshot("agent_plan", now, (
            QuotaWindow("five_hour", 25, now + timedelta(hours=3)),
            QuotaWindow("weekly", 40, now + timedelta(days=3)),
        )),
        UsageSnapshot("coding_plan", now, (
            QuotaWindow("five_hour", 35, now + timedelta(hours=3)),
            QuotaWindow("weekly", 55, now + timedelta(days=3)),
        )),
    )
    s1 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing", revision=1,
        account_id="volc_1", account_label="方舟一号", target_id="volc_1:agent_plan",
        snapshot=hist_a[0], history=hist_a,
    )
    s2 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing", revision=1,
        account_id="volc_2", account_label="方舟二号", target_id="volc_2:agent_plan",
        snapshot=hist_a[0], history=hist_a,
    )
    s3 = MonitorViewState(
        status="ok", provider="bailian", region="cn-beijing", revision=2,
        account_id="bailian_1", account_label="百炼号", target_id="bailian_1:token_plan",
        snapshot=UsageSnapshot("token_plan", now, (QuotaWindow("monthly", 60, now + timedelta(days=5)),)),
    )
    accts = (
        PlanAccountConfig("volc_1", "volcengine", "cn-beijing", "方舟一号", True, "all"),
        PlanAccountConfig("volc_2", "volcengine", "cn-beijing", "方舟二号", True, "all"),
        PlanAccountConfig("bailian_1", "bailian", "cn-beijing", "百炼号", True, "token_plan"),
    )
    multi = MultiPlanViewState(items=(s1, s2, s3), accounts=accts, active_target_id=s1.target_id, overview_mode="all")

    class _Mon:
        on_state = on_multi_state = notifier = None
        def __init__(self):
            self.fail_overview = False
            self.fail_active = False
            self.rev = 1
        def start(self): pass
        def stop(self): pass
        def get_state(self): return s1
        def get_multi_state(self): return multi
        def request_refresh(self, target_id=None): pass
        def refresh_if_due(self): pass
        def set_overview_mode(self, mode, *, persist=True):
            if self.fail_overview:
                raise QueryError("保存总览模式失败")
            return Settings(overview_mode=mode)
        def set_active_target(self, target_id, *, persist=True):
            if self.fail_active:
                raise QueryError("保存当前套餐失败")
            return MultiPlanViewState(
                items=multi.items, accounts=multi.accounts,
                active_target_id=target_id, overview_mode=multi.overview_mode,
            )
        def save_accounts(self, accounts, **kwargs):
            self.rev += 1
            storage.save_settings(Settings(provider=accounts[0].provider, accounts=tuple(accounts)))
            return (self.rev, 1)

    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings(provider="volcengine", accounts=accts, active_target_id=s1.target_id))
    storage.save_credentials(Credentials("AK-1", "SK-1"), "volcengine", account_id="volc_1")
    mon = _Mon()
    ui = MonitorUI(mon, storage)

    # 1. History filter persistence across active-card switches, reset only when rendered History target changes
    ui.show_history()
    ui.history._visible = True
    ui.history_plan_account_control.selectItemAtIndex_(1)  # s2
    ui.command("history-plan-account")
    assert ui.history_target_id == s2.target_id
    ui.history_plan_control.selectItemAtIndex_(1)  # coding_plan
    ui.command("history-plan")
    ui.history_kind_control.setSelectedSegment_(1)  # weekly
    ui.command("history-kind")
    ui.history_table_expanded.add("weekly")
    assert ui.history_plan == "coding_plan" and ui.history_kind == "weekly"

    # Active card switches from s1 (volcengine/cn-beijing/rev1) -> s3 (bailian/cn-shanghai/rev2):
    # History is still viewing s2, so filters & expanded table MUST be preserved.
    ui.render(MultiPlanViewState(items=(s1, s2, s3), accounts=accts, active_target_id=s3.target_id, overview_mode="all"))
    assert ui.state.target_id == s3.target_id
    assert ui.history_target_id == s2.target_id
    assert ui.history_plan == "coding_plan"
    assert ui.history_kind == "weekly"
    assert "weekly" in ui.history_table_expanded

    # Now rendered History target s2 bumps revision -> filters & expanded table MUST reset.
    s2_rev2 = MonitorViewState(
        status="ok", provider="volcengine", region="cn-beijing", revision=2,
        account_id="volc_2", account_label="方舟二号", target_id="volc_2:agent_plan",
        snapshot=hist_a[0], history=hist_a,
    )
    ui.render(MultiPlanViewState(items=(s1, s2_rev2, s3), accounts=accts, active_target_id=s3.target_id, overview_mode="all"))
    assert ui.history_plan is None
    assert ui.history_kind == "five_hour"
    assert ui.history_table_expanded == set()

    # 2. Provider switch preserves typed alias & enabled checkbox (including local_ls & creating_new)
    ui.open_settings("account")
    ui.plan_new_account_action()
    ui.fields["plan_label"].setStringValue_("我的自定义别名")
    ui.plan_enabled_btn.setState_(fake_cocoa.A.NSControlStateValueOff)
    # Switch from volcengine -> antigravity (local_ls)
    ag_idx = [p.id for p in __import__("token_plan_monitor.providers", fromlist=["PROVIDERS"]).PROVIDERS].index("antigravity")
    bl_idx = [p.id for p in __import__("token_plan_monitor.providers", fromlist=["PROVIDERS"]).PROVIDERS].index("bailian")
    ui.provider_popup.selectItemAtIndex_(ag_idx)
    ui.provider_changed("account")
    ui.flush_settings_rebuild()
    assert ui.settings_provider == "antigravity"
    assert ui.fields["plan_label"].stringValue() == "我的自定义别名"
    assert ui.plan_enabled_btn.state() == fake_cocoa.A.NSControlStateValueOff

    # Switch from local_ls (antigravity) -> bailian also preserves edited alias & enabled state
    ui.fields["plan_label"].setStringValue_("本地切换别名")
    ui.provider_popup.selectItemAtIndex_(bl_idx)
    ui.provider_changed("account")
    ui.flush_settings_rebuild()
    assert ui.settings_provider == "bailian"
    assert ui.fields["plan_label"].stringValue() == "本地切换别名"
    assert ui.plan_enabled_btn.state() == fake_cocoa.A.NSControlStateValueOff

    # 3. save_plan_account_settings clears shell.account_drafts (multi-account branch)
    ui.account_drafts["stale_prov"] = ("AK-old", "SK-old", "cn-beijing", "旧草稿")
    ui.fields["ak"].setStringValue_("AK-new")
    ui.fields["sk"].setStringValue_("SK-new")
    ui.save_settings()
    assert ui.account_drafts == {}

    # Also verify legacy branch (monitor without save_accounts) clears shell.account_drafts
    class _LegacyMon:
        on_state = notifier = None
        def start(self): pass
        def stop(self): pass
        def get_state(self): return s1
        def request_refresh(self): pass
        def refresh_if_due(self): pass
        def update_configuration(self, settings, creds, query=True): return (5, 1)

    legacy_storage = Storage(tmp_path / "legacy", _MemKeyring())
    legacy_ui = MonitorUI(_LegacyMon(), legacy_storage)
    legacy_ui.open_settings("account")
    legacy_ui.account_drafts["bailian"] = ("AK-draft", "SK-draft", "cn-beijing", "草稿")
    legacy_ui.fields["ak"].setStringValue_("AK-leg")
    legacy_ui.fields["sk"].setStringValue_("SK-leg")
    legacy_ui.save_settings()
    assert legacy_ui.account_drafts == {}

    # 4. QueryError handling on set_card_plan_mode, select_plan_target, set_overview_plan_mode
    alerts = []
    monkeypatch.setattr(ui_mod, "alert", alerts.append)
    orig_save_app = storage.save_appearance
    monkeypatch.setattr(storage, "save_appearance", lambda app: (_ for _ in ()).throw(QueryError("外观写入失败")))
    assert ui.card_plan_mode == "single"
    ui.set_card_plan_mode("stacked", persist=True)
    assert ui.card_plan_mode == "single"
    assert alerts[-1] == "外观写入失败"
    monkeypatch.setattr(storage, "save_appearance", orig_save_app)

    mon.fail_overview = True
    ui.set_overview_plan_mode("single")
    assert ui.multi_state.overview_mode == "all"
    assert alerts[-1] == "保存总览模式失败"

    ui.select_plan_target(s2.target_id, switch_overview_to_single=True)
    assert ui.multi_state.overview_mode == "all"
    assert ui.state.target_id == s3.target_id
    assert alerts[-1] == "保存总览模式失败"

    mon.fail_overview = False
    mon.fail_active = True
    ui.select_plan_target(s2.target_id, switch_overview_to_single=False)
    assert ui.state.target_id == s3.target_id
    assert alerts[-1] == "保存当前套餐失败"

    # 5. details_window: overview_mode == "all" with all plans unconfigured -> enabled "连接账号"
    u1 = MonitorViewState(status="unconfigured", provider="volcengine", account_id="u1", target_id="u1:agent_plan")
    u2 = MonitorViewState(status="unconfigured", provider="bailian", account_id="u2", target_id="u2:token_plan")
    ui.render(MultiPlanViewState(items=(u1, u2), active_target_id=u1.target_id, overview_mode="all"))
    ui.show_details()
    assert ui.primary_button.title() == "连接账号"
    assert ui.primary_button.identifier() == "check-credentials"
    assert ui.primary_button.isEnabled() is True

    # When refreshing while unconfigured -> disabled "正在刷新…"
    ui.render(MultiPlanViewState(items=(u1, u2), active_target_id=u1.target_id, overview_mode="all", is_refreshing=True))
    ui.render_details()
    assert ui.primary_button.title() == "正在刷新…"
    assert ui.primary_button.identifier() == "refresh"
    assert ui.primary_button.isEnabled() is False

    # When at least one plan is configured -> enabled "立即刷新"
    ui.render(MultiPlanViewState(items=(s1, u2), active_target_id=s1.target_id, overview_mode="all"))
    ui.render_details()
    assert ui.primary_button.title() == "立即刷新"
    assert ui.primary_button.identifier() == "refresh"
    assert ui.primary_button.isEnabled() is True


def test_card_header_layout_320px_has_zero_overlap(fake_cocoa):
    from token_plan_monitor.macos.card_layout import compute_card_header_layout

    geom = compute_card_header_layout(
        320.0, 14.0,
        title_gap=8.0, btn_size=26.0,
        show_text=False, show_pill=True, pill_w=60.0,
        show_mode_pill=True, mode_w=84.0,
        show_pager=True, pager_w=66.0,
    )
    assert geom.pill_x is not None
    assert geom.mode_x is not None
    assert geom.pager_x is not None
    assert geom.title_x + geom.title_w <= geom.pager_x
    assert geom.pager_x + 66.0 <= geom.mode_x
    assert geom.mode_x + 84.0 <= geom.pill_x
    assert geom.pill_x + 60.0 <= geom.btn_x


def test_rounded_bar_corner_radius_clamps_to_half_height(fake_cocoa):
    from token_plan_monitor.macos.metered_views import rounded_bar_corner_radius

    assert rounded_bar_corner_radius(20.0, 3.0) == pytest.approx(1.5)
    assert rounded_bar_corner_radius(4.0, 10.0) == pytest.approx(1.4)
    assert rounded_bar_corner_radius(20.0, 20.0) == pytest.approx(3.0)
    assert rounded_bar_corner_radius(10.0, 0.0) == pytest.approx(0.0)


def test_metered_account_popup_sentinel_and_history_currencies(fake_cocoa):
    from token_plan_monitor.macos.history_metered import metered_history_currencies
    from token_plan_monitor.macos.metered_settings import metered_account_popup_items
    from token_plan_monitor.metered.models import METERED_PROVIDER_OPENAI_COMPAT, MeteredAccountConfig

    accts = [
        MeteredAccountConfig(account_id="a1", provider="deepseek", label="DS", currency="CNY"),
        MeteredAccountConfig(account_id="a2", provider=METERED_PROVIDER_OPENAI_COMPAT, label="OA", currency="USD"),
    ]
    titles, ids, sel = metered_account_popup_items(accts, ["DS", "OA"], True, None)
    assert titles[-1] == "（新增账号）"
    assert ids == ["a1", "a2", None]
    assert sel == 2

    titles2, ids2, sel2 = metered_account_popup_items(accts, ["DS", "OA"], False, "a2")
    assert titles2 == ["DS", "OA"]
    assert ids2 == ["a1", "a2"]
    assert sel2 == 1

    assert metered_history_currencies(accts) == ("CNY", "USD")


def test_island_appkit_snap_and_clamped_drop(fake_cocoa, monkeypatch):
    from token_plan_monitor.macos.agent_island_notch import (
        compute_notch_layout,
        extract_screen_metrics,
        resolve_island_screen,
    )

    mbp = type("Scr", (), {
        "localizedName": lambda self: "Built-in Retina Display",
        "deviceDescription": lambda self: {"NSScreenNumber": 1},
        "frame": lambda self: fake_cocoa.Rect(0.0, 0.0, 1470.0, 956.0),
        "visibleFrame": lambda self: fake_cocoa.Rect(0.0, 58.0, 1470.0, 865.0),
        "safeAreaInsets": lambda self: type("Edge", (), {"top": 32.0})(),
        "auxiliaryTopLeftArea": lambda self: fake_cocoa.Rect(0.0, 924.0, 645.5, 32.0),
        "auxiliaryTopRightArea": lambda self: fake_cocoa.Rect(824.5, 924.0, 645.5, 32.0),
    })()
    ext = type("Scr", (), {
        "localizedName": lambda self: "External 4K",
        "deviceDescription": lambda self: {"NSScreenNumber": 2},
        "frame": lambda self: fake_cocoa.Rect(1470.0, 0.0, 2560.0, 1440.0),
        "visibleFrame": lambda self: fake_cocoa.Rect(1470.0, 0.0, 2560.0, 1415.0),
    })()

    m1 = extract_screen_metrics(mbp)
    m2 = extract_screen_metrics(ext)
    assert m1.has_notch is True and abs(m1.notch_width - 179.0) < 0.1
    assert m2.has_notch is False and m2.notch_width == 0.0
    assert resolve_island_screen([m2, m1], None) == m1
    assert resolve_island_screen([m2, m1], "2:External 4K") == m2

    plan = compute_notch_layout(
        m1, "compact",
        left_wing_need=100.0, right_wing_need=110.0,
        compact_single_need=200.0, expanded_content_h=150.0,
    )
    assert abs((plan.canvas_frame[1] + plan.canvas_frame[3]) - 956.0) < 0.1
    assert plan.left_wing_rect[0] + plan.left_wing_rect[2] <= plan.notch_dead_x0
    assert plan.right_wing_rect[0] >= plan.notch_dead_x1


def test_macos_island_pin_metered_test_invalidation_and_null_event(fake_cocoa, tmp_path, monkeypatch):
    import AppKit as A

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState
    from token_plan_monitor.macos import ui as ui_mod

    monkeypatch.setattr(A, "NSWindowCollectionBehaviorMoveToActiveSpace", 1, raising=False)
    monkeypatch.setattr(A, "NSWindowCollectionBehaviorCanJoinAllSpaces", 2, raising=False)
    monkeypatch.setattr(A, "NSWindowCollectionBehaviorFullScreenAuxiliary", 4, raising=False)
    monkeypatch.setattr(A, "NSWindowCollectionBehaviorStationary", 8, raising=False)

    class _MemKeyring:
        def __init__(self):
            self._data = {}

        def get_password(self, service, key):
            return self._data.get((service, key))

        def set_password(self, service, key, val):
            self._data[(service, key)] = val

        def delete_password(self, service, key):
            self._data.pop((service, key), None)

    storage = Storage(tmp_path, _MemKeyring())
    mon = UsageMonitor(storage)
    ui = ui_mod.MonitorUI(mon, storage)
    ui.create_card()

    # 1. statusClick_ with currentEvent() == None must not crash
    from types import SimpleNamespace

    from token_plan_monitor.macos import actions as actions_mod
    monkeypatch.setattr(actions_mod.A.NSApplication, "sharedApplication", staticmethod(lambda: SimpleNamespace(currentEvent=lambda: None)))
    opened_details = []
    monkeypatch.setattr(ui.details_ctrl, "show_details", lambda: opened_details.append(True))
    ui.actions.statusClick_(None)
    assert opened_details == [True]

    # 2. invalidate_metered_test bumps seq and clears inflight
    ui._metered_test_seq = 4
    ui._metered_test_inflight = True
    ui.invalidate_metered_test()
    assert ui._metered_test_seq == 5
    assert ui._metered_test_inflight is False

    # 3. Island click-to-pin prevents mouse exit collapse
    now = datetime.now(UTC)
    ui._island_expanded = False
    ui._island_pinned = False
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(AgentSession(
            agent_id="claude_code",
            session_key="s1", source="hook", label="Claude",
            phase="running", started_at=now - timedelta(seconds=5),
        ),),
    )
    ui.toggle_agent_island_expanded(from_click=True)
    assert ui._island_expanded is True
    assert ui._island_pinned is True
    ui._on_island_mouse_exited()
    assert ui._island_expanded is True  # pinned stays open

    # 4. Stacked card clamp_and_save_card preserves single-mode preferences.height
    orig_h = ui.preferences.height
    s1 = MonitorViewState(status="ok", provider="volcengine", account_id="a1", target_id="a1:agent_plan")
    s2 = MonitorViewState(status="ok", provider="bailian", account_id="a2", target_id="a2:token_plan")
    ui.set_card_plan_mode("stacked", persist=False)
    ui.render(MultiPlanViewState(items=(s1, s2), active_target_id=s1.target_id))
    ui.clamp_and_save_card()
    assert ui.preferences.height == orig_h


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS AppKit only")
def test_macos_agent_details_signature_uses_valid_session_fields_and_enabled():
    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.macos.agent_details import AgentDetailsController

    now = datetime.now(UTC)
    s1 = AgentSession(
        agent_id="claude_code",
        session_key="k1",
        source="hook",
        label="Claude",
        phase="running",
        detail="Bash",
        started_at=now,
        is_subagent=True,
        parent_session_id="p1",
        subagent_id="sub1",
        subagent_type="Explore",
    )
    snap = AgentActivitySnapshot(sessions=(s1,))
    sig_enabled = AgentDetailsController._agent_details_signature(snap, {"g1"}, enabled=True)
    sig_disabled = AgentDetailsController._agent_details_signature(snap, {"g1"}, enabled=False)
    assert sig_enabled != sig_disabled
    assert sig_enabled[0] is True
    assert sig_enabled[1][0][:4] == ("k1", "Claude", "running", True)
    assert AgentDetailsController._agent_details_signature(None, set()) is None


_ESC_PROBE_CACHE: dict[type, type] = {}


def test_details_window_escape_handling(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    if sys.platform == "darwin":
        import AppKit as A

        A.NSApplication.sharedApplication()
        rect = A.NSMakeRect(0, 0, 200, 200)
    else:
        cocoa = request.getfixturevalue("fake_cocoa")
        A = cocoa.A
        rect = cocoa.Rect(0, 0, 200, 200)

    from token_plan_monitor.macos import window_views

    DetailsWindow = window_views.DetailsWindow
    probe_cls = _ESC_PROBE_CACHE.get(DetailsWindow)
    if probe_cls is None:
        class _EscProbeDetailsWindow(DetailsWindow):
            def firstResponder(self):
                return getattr(self, "_test_fr", None)

            def cancelOperation_(self, sender):
                self._test_cancels.append(sender)

        probe_cls = _EscProbeDetailsWindow
        _ESC_PROBE_CACHE[DetailsWindow] = probe_cls

    win = probe_cls.alloc().initWithContentRect_styleMask_backing_defer_(
        rect,
        A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
        A.NSBackingStoreBuffered,
        False,
    )
    win._test_fr = None
    win._test_cancels = []

    super_state = {"pke_return": False, "pke_calls": 0, "kd_calls": 0}

    class _SuperProxy:
        def performKeyEquivalent_(self, _ev):
            super_state["pke_calls"] += 1
            return super_state["pke_return"]

        def keyDown_(self, _ev):
            super_state["kd_calls"] += 1

    real_super = window_views.objc.super

    def _fake_super(cls, inst=None):
        if cls is DetailsWindow and inst is win:
            return _SuperProxy()
        return real_super(cls, inst) if inst is not None else real_super(cls)

    monkeypatch.setattr(window_views.objc, "super", _fake_super)

    def _ev(*, flags: int = 0, key_code: int = 53, chars_ign: str = "\x1b", chars: str = "\x1b"):
        return SimpleNamespace(
            modifierFlags=lambda: flags,
            keyCode=lambda: key_code,
            charactersIgnoringModifiers=lambda: chars_ign,
            characters=lambda: chars,
        )

    def _reset() -> None:
        win._test_cancels.clear()
        super_state["pke_calls"] = 0
        super_state["kd_calls"] = 0
        super_state["pke_return"] = False

    try:
        # (a) Unmodified Esc (including CapsLock 1 << 16) closes via performKeyEquivalent_ and keyDown_
        for esc_ev in (
            _ev(flags=0, key_code=53, chars_ign="\x1b", chars="\x1b"),
            _ev(flags=1 << 16, key_code=53, chars_ign="\x1b", chars="\x1b"),
            _ev(flags=0, key_code=53, chars_ign="", chars=""),
            _ev(flags=0, key_code=0, chars_ign="\x1b", chars=""),
            _ev(flags=0, key_code=0, chars_ign="", chars="\x1b"),
        ):
            _reset()
            assert bool(win.performKeyEquivalent_(esc_ev)) is True
            assert super_state["pke_calls"] == 1
            assert win._test_cancels == [None]

            _reset()
            win.keyDown_(esc_ev)
            assert win._test_cancels == [None]
            assert super_state["kd_calls"] == 0

        # (b) Modified Esc (Shift/Control/Option/Command) and non-Esc pass through to super
        for passthrough_ev in (
            _ev(flags=1 << 17),
            _ev(flags=1 << 18),
            _ev(flags=1 << 19),
            _ev(flags=1 << 20),
            _ev(flags=0, key_code=0, chars_ign="a", chars="a"),
        ):
            _reset()
            assert bool(win.performKeyEquivalent_(passthrough_ev)) is False
            assert super_state["pke_calls"] == 1
            assert win._test_cancels == []

            _reset()
            win.keyDown_(passthrough_ev)
            assert win._test_cancels == []
            assert super_state["kd_calls"] == 1

        # (c) Editable or IME-composing responder blocks Esc; read-only responder allows Esc
        for blocked_fr in (
            SimpleNamespace(hasMarkedText=lambda: False, isEditable=lambda: True),
            SimpleNamespace(hasMarkedText=lambda: True, isEditable=lambda: False),
        ):
            win._test_fr = blocked_fr
            _reset()
            assert bool(win.performKeyEquivalent_(_ev())) is False
            assert win._test_cancels == []
            assert super_state["pke_calls"] == 1

            _reset()
            win.keyDown_(_ev())
            assert win._test_cancels == []
            assert super_state["kd_calls"] == 1

        win._test_fr = SimpleNamespace(hasMarkedText=lambda: False, isEditable=lambda: False)
        _reset()
        assert bool(win.performKeyEquivalent_(_ev())) is True
        assert win._test_cancels == [None]
        _reset()
        win.keyDown_(_ev())
        assert win._test_cancels == [None]
        assert super_state["kd_calls"] == 0

        # (d) super().performKeyEquivalent_() returning True short-circuits without cancelOperation_
        win._test_fr = None
        _reset()
        super_state["pke_return"] = True
        assert bool(win.performKeyEquivalent_(_ev())) is True
        assert super_state["pke_calls"] == 1
        assert win._test_cancels == []
    finally:
        if sys.platform == "darwin":
            win.orderOut_(None)



