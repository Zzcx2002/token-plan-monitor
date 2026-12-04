import subprocess
import sys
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
    now = datetime(2026, 11, 8, tzinfo=UTC)
    monitor = UsageMonitor(Storage(tmp_path, object()), clock=lambda: now)
    monitor._credentials = Credentials("ak", "sk")
    monitor._state = MonitorViewState(last_attempt_at=now - timedelta(minutes=1))
    monitor.refresh_if_due()
    assert not monitor._pending
    monitor._state = MonitorViewState(last_attempt_at=now - timedelta(hours=2))
    monitor._in_flight = True
    monitor.refresh_if_due()
    assert not monitor._pending
    monitor._in_flight = False
    monitor.refresh_if_due()
    assert monitor._pending
    monitor.refresh_if_due()
    assert monitor._pending


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS flock")
def test_lock_survives_duplicate_release_and_recovers_after_crash(tmp_path):
    from token_plan_monitor.core.instance import SingleInstance
    code = "from pathlib import Path; from token_plan_monitor.core.instance import SingleInstance; import sys, time; lock=SingleInstance('crash',lock_dir=Path(sys.argv[1])); assert lock.acquire(); print('ready',flush=True); time.sleep(30)"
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
    from token_plan_monitor.macos.ui import MonitorUI

    ui = Mock()
    ui._applying_claude = False
    ui._pending_claude_writes, ui._claude_key_drafts, ui._claude_drafts = {}, {}, {}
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
    MonitorUI.apply_claude_config(ui)
    text, tone = ui.show_claude_message.call_args.args
    assert tone == "warning" and "钥匙串待保存" in text and str(settings) in text and ".bak." in text
    assert onboarding.exists()
    initial = settings.stat().st_ino
    ui.storage.load_claude_prefs.return_value = ui.storage.save_claude_prefs.call_args.args[0]
    MonitorUI.apply_claude_config(ui)
    assert settings.stat().st_ino == initial and ui.confirm_claude_write.call_count == 1
    ui.storage.save_claude_prefs.assert_called_once()
    settings.write_text('{"external": 1}')
    ui.confirm_claude_write.return_value = False
    MonitorUI.apply_claude_config(ui)
    assert ui.confirm_claude_write.call_count == 2 and settings.read_text() == '{"external": 1}'
    ui.confirm_claude_write.return_value = True
    ui.storage.save_inference_key.side_effect = None
    MonitorUI.apply_claude_config(ui)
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
