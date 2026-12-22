"""Tests for multi-account metered balance display on the floating desktop card."""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
from token_plan_monitor.core.appearance import DARK, LIGHT, AppearancePreferences
from token_plan_monitor.core.models import MonitorViewState, Settings
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredViewState,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import (
    has_multiple_metered_accounts,
    metered_card_account_rows,
    metered_card_view_model,
)
from token_plan_monitor.ui_tk import desktop_widget as dw_mod
from token_plan_monitor.ui_tk import quota_card_plans as qcp_mod
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget
from token_plan_monitor.ui_tk.desktop_widget_input import handle_widget_press, handle_widget_release
from token_plan_monitor.ui_tk.popup_plans import (
    build_desktop_widget_menu_items,
    build_metered_card_menu_items,
    set_card_metered_mode_action,
    set_card_plan_mode_action,
)
from token_plan_monitor.ui_tk.quota_card import QuotaCard
from token_plan_monitor.ui_tk.quota_card_metered import (
    is_stacked_metered_mode,
    stacked_metered_card_min_height,
)
from token_plan_monitor.ui_tk.quota_card_plans import stacked_layout_key
from token_plan_monitor.ui_tk.settings_view import SettingsDialog
from token_plan_monitor.ui_tk.win32_display import RECT, native_handle


class _MemKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self._data.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self._data[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self._data.pop((service, key), None)


def _make_acct(
    account_id: str,
    *,
    provider: str = "deepseek",
    label: str = "",
    enabled: bool = True,
    status: str = "ok",
    avail: Decimal | None = None,
    currency: str = "CNY",
    threshold: Decimal | None = None,
    points: tuple[PointsBalance, ...] = (),
    today_cost: Decimal = Decimal("0"),
    month_cost: Decimal = Decimal("0"),
    monthly_budget: Decimal | None = None,
) -> MeteredAccountState:
    cfg = MeteredAccountConfig(
        account_id=account_id,
        provider=provider,
        label=label or account_id,
        enabled=enabled,
        currency=currency,
        balance_alert_threshold=threshold,
        monthly_budget=monthly_budget,
    )
    bal = (
        MeteredBalance(currency=currency, total_available=avail, points=points)
        if (avail is not None or points)
        else None
    )
    return MeteredAccountState(
        config=cfg,
        status=status,
        balance=bal,
        today_cost=today_cost,
        month_cost=month_cost,
        today_usage=TokenUsageBreakdown(100, 50, 150, 0, 0, 1) if today_cost > 0 else TokenUsageBreakdown(),
        month_usage=TokenUsageBreakdown(1000, 500, 1500, 0, 0, 10) if month_cost > 0 else TokenUsageBreakdown(),
        display_currency=currency,
    )


def _make_view_state(accounts: tuple[MeteredAccountState, ...]) -> MeteredViewState:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    by_curr_today: dict[str, Decimal] = {}
    by_curr_month: dict[str, Decimal] = {}
    for a in accounts:
        if not a.config.enabled:
            continue
        by_curr_today[a.display_currency] = by_curr_today.get(a.display_currency, Decimal("0")) + a.today_cost
        by_curr_month[a.display_currency] = by_curr_month.get(a.display_currency, Decimal("0")) + a.month_cost
    return MeteredViewState(
        revision=1,
        accounts=accounts,
        totals_today=tuple(by_curr_today.items()),
        totals_month=tuple(by_curr_month.items()),
        updated_at=now,
    )


def test_appearance_card_metered_mode_defaults_and_validation() -> None:
    prefs = AppearancePreferences("dark", "ring", "stacked")
    assert prefs.card_metered_mode == "stacked"
    assert prefs.to_dict()["card_metered_mode"] == "stacked"
    assert AppearancePreferences.from_dict({"card_metered_mode": "summary"}).card_metered_mode == "summary"
    assert AppearancePreferences.from_dict({"card_metered_mode": "invalid"}).card_metered_mode == "stacked"
    with pytest.raises(ValueError):
        AppearancePreferences(card_metered_mode="invalid")


def test_metered_card_account_rows_sorting_and_formatting() -> None:
    local_no_bal = _make_acct(
        "local_claude", provider="openai_compatible", label="本地 Claude",
        today_cost=Decimal("4.20"), month_cost=Decimal("18.50"),
    )
    err_bal_capable = _make_acct(
        "mimo_err", provider="xiaomi_mimo", label="小米 MiMo", status="error",
        today_cost=Decimal("1.10"),
    )
    low_bal = _make_acct(
        "ds_low", provider="deepseek", label="DeepSeek",
        avail=Decimal("8.50"), threshold=Decimal("10"), today_cost=Decimal("2.00"),
    )
    pts_bal = _make_acct(
        "volc_pts", provider="volcengine_metered", label="DeepSeek",
        points=(PointsBalance("赠金", Decimal("500"), unit="积分"),),
    )
    disabled_acct = _make_acct(
        "disabled_1", provider="deepseek", label="停用账号", enabled=False, avail=Decimal("99"),
    )

    rows = metered_card_account_rows((local_no_bal, err_bal_capable, low_bal, pts_bal, disabled_acct))
    assert [r.account_id for r in rows] == ["ds_low", "volc_pts", "mimo_err", "local_claude"]
    assert rows[0].primary_value == "¥8.50"
    assert rows[0].primary_tone == "warning"
    assert rows[0].secondary_text == "今 ¥2.00"
    assert rows[1].label == "DeepSeek (volc_pts)"
    assert rows[1].primary_tone == "info"
    assert rows[2].primary_value == "查询失败"
    assert rows[2].primary_tone == "error"
    assert rows[3].primary_value == "今 ¥4.20"
    assert rows[3].secondary_text == "月 ¥18.50"

    vm = metered_card_view_model(_make_view_state((local_no_bal, low_bal)))
    assert "今日 ¥6.20" in vm.summary_strip
    assert "本月 ¥18.50" in vm.summary_strip
    assert len(vm.account_rows) == 2


def test_windows_quota_card_and_widget_stacked_metered_height_and_clicks(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    a1 = _make_acct("ds", label="DeepSeek", avail=Decimal("42.00"), today_cost=Decimal("1.20"), month_cost=Decimal("12.00"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", label="小米 MiMo", avail=Decimal("18.50"), today_cost=Decimal("0.80"), month_cost=Decimal("5.00"))
    a3 = _make_acct("bailian", provider="bailian_metered", label="百炼", avail=Decimal("100.00"))
    a4 = _make_acct("compat1", provider="openai_compatible", label="中转 A", month_cost=Decimal("3.00"))
    a5 = _make_acct("compat2", provider="openai_compatible", label="中转 B", month_cost=Decimal("4.00"))

    card = QuotaCard(tk_root, dict(LIGHT.colors), "Microsoft YaHei UI", "default")
    card.pack()
    card.metered_state = _make_view_state((a1,))
    card.view_mode = "metered"
    card.card_metered_mode = "stacked"
    assert is_stacked_metered_mode(card) is False
    card.draw()
    assert card._metered_row_rects == []

    card.metered_state = _make_view_state((a1, a2, a3, a4, a5))
    assert is_stacked_metered_mode(card) is True
    min_h = stacked_metered_card_min_height(card.metered_state)
    card.configure(width=320, height=min_h)
    tk_root.update_idletasks()
    card.draw()
    assert len(card._metered_row_rects) == 4
    hit_rect, hit_id = card._metered_row_rects[0]
    assert hit_id == "ds"
    assert card.metered_row_hit((hit_rect[0] + hit_rect[2]) / 2, (hit_rect[1] + hit_rect[3]) / 2) == "ds"

    opened: list[str] = []
    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: opened.append("open"),
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        on_toggle_card_metered_mode=lambda: None,
        colors=dict(DARK.colors),
        font_family="Microsoft YaHei UI",
        card_metered_mode="stacked",
    )
    try:
        single_h = widget.min_size()[1]
        assert single_h == 124
        widget.set_metered_state(_make_view_state((a1, a2)), "metered")
        stacked_h = widget.min_size()[1]
        assert stacked_h > single_h
        assert widget._size[1] >= stacked_h

        # Switching back to summary restores single-mode height
        widget.set_card_metered_mode("summary")
        assert widget.min_size()[1] == single_h
        assert widget._size[1] == single_h

        # Switch back to stacked, then click a metered row -> opens details
        widget.set_card_metered_mode("stacked")
        widget.window.geometry(f"{widget._size[0]}x{widget._size[1]}+100+100")
        tk_root.update_idletasks()
        widget.card.draw()
        r0, _ = widget.card._metered_row_rects[0]
        cx, cy = round((r0[0] + r0[2]) / 2), round((r0[1] + r0[3]) / 2)
        ev = SimpleNamespace(widget=widget.card, x=cx, y=cy, x_root=100 + cx, y_root=100 + cy)
        handle_widget_press(widget, ev)
        handle_widget_release(widget, ev)
        assert opened == ["open"]

        # Context menu shows toggle even when multi_state has only 1 plan
        menu_items = build_desktop_widget_menu_items(widget)
        labels = [getattr(it, "label", "") for it in menu_items]
        assert "按量卡：多余额同屏" in labels
    finally:
        widget.close()


def test_windows_monitor_ui_and_settings_card_metered_mode_persistence(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    monitor = MagicMock()
    app = SimpleNamespace(
        root=tk_root,
        storage=storage,
        monitor=monitor,
        theme_mode="light",
        quota_style="default",
        card_plan_mode="single",
        card_metered_mode="stacked",
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
        desktop_widget=MagicMock(),
        _settings_dialog=None,
        tray_ctrl=SimpleNamespace(_update_tray_menu=MagicMock()),
        theme_ctrl=SimpleNamespace(_set_quota_style=MagicMock()),
    )
    app.set_card_plan_mode = lambda m, persist=True: set_card_plan_mode_action(app, m, persist=persist)
    app.set_card_metered_mode = lambda m, persist=True: set_card_metered_mode_action(app, m, persist=persist)

    assert app.card_metered_mode == "stacked"
    app.set_card_metered_mode("summary")
    assert app.card_metered_mode == "summary"
    assert storage.load_appearance().card_metered_mode == "summary"

    # Plan mode update must preserve card_metered_mode
    app.set_card_plan_mode("stacked")
    saved = storage.load_appearance()
    assert saved.card_plan_mode == "stacked"
    assert saved.card_metered_mode == "summary"

    # SettingsDialog saves card_metered_mode
    dialog = SettingsDialog(app)
    dialog.settings = Settings()
    dialog.original_mode = app.theme_mode
    dialog._appearance_committed = False
    dialog._clear_errors = MagicMock()
    dialog.show_form_message = MagicMock()
    dialog.entries = {
        "refresh": SimpleNamespace(get=lambda: "10"),
        "alert_threshold": SimpleNamespace(get=lambda: "80"),
    }
    dialog.alert_enabled = SimpleNamespace(get=lambda: True)
    dialog.alert_reset = SimpleNamespace(get=lambda: False)
    dialog.quota_style_var = SimpleNamespace(get=lambda: app.quota_style)
    dialog.card_plan_mode_var = SimpleNamespace(get=lambda: "stacked")
    dialog.card_metered_mode_var = SimpleNamespace(get=lambda: "stacked")
    dialog._save_preferences()
    assert app.card_metered_mode == "stacked"
    assert storage.load_appearance().card_metered_mode == "stacked"


def test_lowest_balance_never_compares_raw_amounts_across_currencies() -> None:
    # JPY 1000 must not lose to USD 5 merely because 5 < 1000. With a 1:1 count tie and
    # no CNY candidate the alphabetically-first currency (JPY) is the dominant group.
    jpy = _make_acct("a_jpy", currency="JPY", label="日元账号", avail=Decimal("1000"))
    usd = _make_acct("a_usd", currency="USD", label="美元账号", avail=Decimal("5"))
    lowest = metered_card_view_model(_make_view_state((jpy, usd))).columns[2]
    assert lowest.title == "最低余额"
    assert lowest.value == "¥1000.00"
    assert lowest.subtitle == "日元账号 · JPY"


def test_lowest_balance_dominant_currency_majority_then_cny_tie() -> None:
    jpy_hi = _make_acct("a_jpy_hi", currency="JPY", label="日元高", avail=Decimal("1000"))
    jpy_lo = _make_acct("a_jpy_lo", currency="JPY", label="日元低", avail=Decimal("150"))
    usd = _make_acct("a_usd", currency="USD", label="美元账号", avail=Decimal("5"))
    # JPY has two candidates vs one USD candidate -> rank the lower JPY only.
    lowest = metered_card_view_model(_make_view_state((jpy_hi, jpy_lo, usd))).columns[2]
    assert lowest.value == "¥150.00"
    assert lowest.subtitle == "日元低 · JPY"

    # Equal single-candidate counts: CNY wins the tie even though USD 2 is numerically lower.
    cny = _make_acct("a_cny", currency="CNY", label="人民币账号", avail=Decimal("100"))
    lowest_cny = metered_card_view_model(_make_view_state((cny, usd))).columns[2]
    assert lowest_cny.value == "¥100.00"
    assert lowest_cny.subtitle == "人民币账号 · CNY"


def test_lowest_balance_cross_currency_error_tone_still_surfaces() -> None:
    # Tone priority is cross-currency: a $0 (error) USD account must not vanish
    # from the card just because CNY holds more candidates (dominance rule).
    cny_hi = _make_acct("a_cny_hi", currency="CNY", label="人民币高", avail=Decimal("100"))
    cny_lo = _make_acct("a_cny_lo", currency="CNY", label="人民币低", avail=Decimal("50"))
    usd_empty = _make_acct("a_usd_empty", currency="USD", label="美元空", avail=Decimal("0"))
    lowest = metered_card_view_model(_make_view_state((cny_hi, cny_lo, usd_empty))).columns[2]
    # Value still comes from the dominant currency (CNY's lowest)…
    assert lowest.value == "¥50.00"
    assert lowest.subtitle == "人民币低 · CNY · 美元空 余额异常"
    # …but the badge tone reflects the cross-currency worst (error), not "ok".
    assert lowest.tone == "error"

    # Same-shape guard: all-ok multi-currency keeps the plain dominant pick.
    usd_ok = _make_acct("a_usd_ok", currency="USD", label="美元账号", avail=Decimal("5"))
    calm = metered_card_view_model(_make_view_state((cny_hi, cny_lo, usd_ok))).columns[2]
    assert calm.tone == "ok"
    assert calm.subtitle == "人民币低 · CNY"


def test_empty_money_fallback_placeholder_currency_scope() -> None:
    # No enabled accounts -> explicit placeholder, never a hard-coded "¥0.00".
    empty_vm = metered_card_view_model(MeteredViewState())
    assert empty_vm.columns[0].value == "—"
    assert empty_vm.columns[1].value == "—"

    # A single enabled currency keeps the existing formatted zero.
    cny = _make_acct("a_cny", currency="CNY", label="人民币")
    single_vm = metered_card_view_model(MeteredViewState(accounts=(cny,)))
    assert single_vm.columns[0].value == "¥0.00"
    assert single_vm.columns[1].value == "¥0.00"

    # Multiple enabled currencies with no totals -> ambiguous, so show "—".
    usd = _make_acct("a_usd", currency="USD", label="美元")
    multi_vm = metered_card_view_model(MeteredViewState(accounts=(cny, usd)))
    assert multi_vm.columns[0].value == "—"
    assert multi_vm.columns[1].value == "—"


def test_build_metered_card_menu_items_requires_multiple_accounts() -> None:
    a1 = _make_acct("ds", avail=Decimal("10"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", avail=Decimal("5"))
    assert not has_multiple_metered_accounts(_make_view_state((a1,)))
    assert build_metered_card_menu_items(_make_view_state((a1,)), card_metered_mode="stacked", on_toggle_card_metered_mode=lambda: None) == []
    items = build_metered_card_menu_items(_make_view_state((a1, a2)), card_metered_mode="summary", on_toggle_card_metered_mode=lambda: None)
    assert len(items) == 1
    assert items[0].label == "按量卡：紧凑汇总"
    assert items[0].checked is False


def test_metered_refresh_button_hover_cleanup_and_3_currency_summary(tk_root: tk.Tk, tmp_path) -> None:
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.ui_tk.card_hover import _metered_account_row_info, build_menu_summary_header

    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    calls: list[str] = []
    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: calls.append("plan"),
        on_metered_refresh=lambda: calls.append("metered"),
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
    )
    try:
        a1 = _make_acct("ds", avail=Decimal("20.00"), today_cost=Decimal("1.00"))
        a2 = _make_acct("mimo", provider="xiaomi_mimo", avail=Decimal("10.00"), today_cost=Decimal("2.00"))
        widget.set_metered_state(_make_view_state((a1, a2)), "metered")
        widget.card.set_card_hovered(True)
        widget.window.geometry(f"{widget._size[0]}x{widget._size[1]}+100+100")
        tk_root.update_idletasks()
        widget.card.draw()
        rx1, ry1, rx2, ry2 = widget.card._refresh_rect
        rx, ry = round((rx1 + rx2) / 2), round((ry1 + ry2) / 2)
        ev = SimpleNamespace(widget=widget.card, x=rx, y=ry, x_root=100 + rx, y_root=100 + ry)
        handle_widget_press(widget, ev)
        handle_widget_release(widget, ev)
        assert calls == ["metered"]

        widget.card.set_metered_row_hovered("ds")
        widget._hide_hover_if_outside()
        assert widget.card._metered_row_hovered is None
    finally:
        widget.close()

    # 3-currency summary strip spacing
    cny = _make_acct("a_cny", currency="CNY", today_cost=Decimal("1.00"), avail=Decimal("10"))
    usd = _make_acct("a_usd", currency="USD", today_cost=Decimal("2.00"), avail=Decimal("10"))
    eur = _make_acct("a_eur", provider="openai_compatible", currency="EUR", today_cost=Decimal("3.00"))
    vm3 = metered_card_view_model(_make_view_state((cny, usd, eur)))
    assert "¥1.00 +$2.00 +€3.00" in vm3.summary_strip

    # card_hover points-only and currency-mismatch threshold
    pts_acct = _make_acct("pts", provider="volcengine_metered", points=(PointsBalance("赠金", Decimal("50"), unit="积分"),))
    dot, right, _ = _metered_account_row_info(pts_acct, dict(LIGHT.colors))
    assert dot == LIGHT.colors["status_info_dot"]
    assert "50" in right

    mismatch = _make_acct("mm", currency="CNY", avail=Decimal("5.00"), threshold=Decimal("10"))
    mismatch = MeteredAccountState(
        config=mismatch.config,
        status="ok",
        balance=MeteredBalance(currency="USD", total_available=Decimal("5.00")),
        display_currency="USD",
    )
    dot_mm, _, _ = _metered_account_row_info(mismatch, dict(LIGHT.colors))
    assert dot_mm == LIGHT.colors["status_ok_dot"]

    hdr = build_menu_summary_header(
        MonitorViewState(status="ok"),
        quota_display(MonitorViewState(status="ok")),
        metered_state=MeteredViewState(
            accounts=(cny, usd),
            totals_today=(("CNY", Decimal("1")), ("USD", Decimal("2"))),
            approx_today=("CNY", Decimal("15")),
        ),
    )
    assert "≈" in hdr.metered_line


def _pump_tk(root: tk.Tk, ms: int = 40) -> None:
    root.update_idletasks()
    root.after(ms, root.quit)
    root.mainloop()


def _assert_win32_region_matches_rect(widget: DesktopWidget) -> None:
    if sys.platform != "win32":
        return
    from token_plan_monitor.ui_tk.win32_effects import is_win11

    hwnd = native_handle(widget.window)
    win_rect = RECT()
    rgn_rect = RECT()
    assert ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(win_rect))
    rect_wh = (win_rect.right - win_rect.left, win_rect.bottom - win_rect.top)
    rgn_type = ctypes.windll.user32.GetWindowRgnBox(ctypes.c_void_p(hwnd), ctypes.byref(rgn_rect))
    if is_win11():
        assert rgn_type == 0  # Native Win11 DWMWCP_ROUND must never mix SetWindowRgn
    elif rgn_type != 0:
        rgn_wh = (rgn_rect.right - rgn_rect.left, rgn_rect.bottom - rgn_rect.top)
        assert rgn_wh == rect_wh
    assert (widget.card.winfo_width(), widget.card.winfo_height()) == rect_wh


def test_desktop_widget_metered_region_sync_and_glass_disabled(
    tk_root: tk.Tk, tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    region_calls: list[tuple[int | None, int | None, int]] = []
    orig_dw_region = dw_mod.set_rounded_region
    orig_qcp_region = qcp_mod.set_rounded_region

    def _spy_dw_region(win, radius, *, width=None, height=None, redraw=True):
        region_calls.append((width, height, radius))
        return orig_dw_region(win, radius, width=width, height=height, redraw=redraw)

    def _spy_qcp_region(win, radius, *, width=None, height=None, redraw=True):
        region_calls.append((width, height, radius))
        return orig_qcp_region(win, radius, width=width, height=height, redraw=redraw)

    monkeypatch.setattr(dw_mod, "set_rounded_region", _spy_dw_region)
    monkeypatch.setattr(qcp_mod, "set_rounded_region", _spy_qcp_region)

    a1 = _make_acct("ds", label="DeepSeek", avail=Decimal("42.00"), today_cost=Decimal("1.20"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", label="小米 MiMo", avail=Decimal("18.50"))
    a3 = _make_acct("bailian", provider="bailian_metered", label="百炼", avail=Decimal("100.00"))
    a4 = _make_acct("compat1", provider="openai_compatible", label="中转 A", month_cost=Decimal("3.00"))

    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        colors=dict(DARK.colors),
        font_family="Microsoft YaHei UI",
        card_metered_mode="stacked",
    )
    try:
        widget.show()
        _pump_tk(tk_root)
        assert widget.window.attributes("-transparentcolor") == ""
        _assert_win32_region_matches_rect(widget)

        for accts in ((a1, a2), (a1, a2, a3), (a1, a2, a3, a4)):
            region_calls.clear()
            widget.set_metered_state(_make_view_state(accts), "metered")
            _pump_tk(tk_root)
            assert any(w == widget._size[0] and h == widget._size[1] for w, h, _ in region_calls)
            _assert_win32_region_matches_rect(widget)

        region_calls.clear()
        widget.set_card_metered_mode("summary")
        _pump_tk(tk_root)
        assert any(w == widget._size[0] and h == widget._size[1] for w, h, _ in region_calls)
        _assert_win32_region_matches_rect(widget)

        widget.set_card_metered_mode("stacked")
        _pump_tk(tk_root)
        _assert_win32_region_matches_rect(widget)

        region_calls.clear()
        widget.set_metered_state(_make_view_state((a1, a2, a3, a4)), "plan")
        _pump_tk(tk_root)
        assert any(w == widget._size[0] and h == widget._size[1] for w, h, _ in region_calls)
        _assert_win32_region_matches_rect(widget)
    finally:
        widget.close()


def test_stacked_metered_agent_strip_grows_and_shrinks_with_region(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    a1 = _make_acct("ds", label="DeepSeek", avail=Decimal("42.00"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", label="小米 MiMo", avail=Decimal("18.50"))
    now = datetime.now(UTC)
    active_snap = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="claude_code",
                label="Claude Code",
                phase="running",
                source="hook",
                session_key="s1",
                detail="Editing",
                started_at=now,
                updated_at=now,
            ),
        ),
    )

    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
        card_metered_mode="stacked",
    )
    try:
        widget.show()
        widget.set_metered_state(_make_view_state((a1, a2)), "metered")
        _pump_tk(tk_root)
        base_h = widget._size[1]
        base_key = stacked_layout_key(widget)
        assert base_key == ("metered", 2, False)

        widget.set_agent_activity(active_snap, show_on_card=True)
        _pump_tk(tk_root)
        agent_h = widget._size[1]
        assert stacked_layout_key(widget) == ("metered", 2, True)
        assert agent_h > base_h
        _assert_win32_region_matches_rect(widget)

        widget.set_agent_activity(AgentActivitySnapshot(), show_on_card=True)
        _pump_tk(tk_root)
        assert stacked_layout_key(widget) == ("metered", 2, False)
        assert widget._size[1] == base_h
        _assert_win32_region_matches_rect(widget)
    finally:
        widget.close()


def test_stacked_metered_mode_does_not_pollute_saved_window_geometry(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    storage.save_window_size("widget", (304.0, 124.0))
    a1 = _make_acct("ds", label="DeepSeek", avail=Decimal("42.00"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", label="小米 MiMo", avail=Decimal("18.50"))
    a3 = _make_acct("bailian", provider="bailian_metered", label="百炼", avail=Decimal("100.00"))

    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        colors=dict(DARK.colors),
        font_family="Microsoft YaHei UI",
        card_metered_mode="stacked",
    )
    try:
        widget.show()
        _pump_tk(tk_root)
        assert widget.geometry.suspend_save is False

        widget.set_metered_state(_make_view_state((a1, a2, a3)), "metered")
        _pump_tk(tk_root)
        assert widget.geometry.suspend_save is True
        widget.geometry.flush()
        saved = storage.load_window_size("widget")
        assert saved is not None
        assert saved[1] == pytest.approx(124.0, abs=1.0)

        widget.set_card_metered_mode("summary")
        _pump_tk(tk_root)
        assert widget.geometry.suspend_save is False
    finally:
        widget.close()


def test_desktop_widget_on_size_preserves_dpi_synced_size_and_region(monkeypatch: pytest.MonkeyPatch) -> None:
    widget = object.__new__(DesktopWidget)
    widget._scale = 1.0
    widget._size = (320, 160)
    widget.window = SimpleNamespace()
    region_calls: list[tuple[int | None, int | None]] = []
    monkeypatch.setattr(
        dw_mod,
        "set_rounded_region",
        lambda _win, _rad, *, width=None, height=None, redraw=True: region_calls.append((width, height)),
    )

    def _dpi_resync() -> bool:
        widget._scale = 1.5
        widget._size = (480, 240)
        return True

    widget._sync_dpi_scale = _dpi_resync
    ev = SimpleNamespace(widget=widget.window, width=320, height=160)
    widget._on_size(ev)
    assert widget._size == (480, 240)
    assert region_calls == []


def test_sync_widget_min_height_skips_resize_before_geometry_initialized(monkeypatch: pytest.MonkeyPatch) -> None:
    a1 = _make_acct("ds", label="DeepSeek", avail=Decimal("42.00"))
    a2 = _make_acct("mimo", provider="xiaomi_mimo", label="小米 MiMo", avail=Decimal("18.50"))
    geom_calls: list[str] = []
    region_calls: list[tuple[int | None, int | None]] = []
    monkeypatch.setattr(qcp_mod, "dpi_scale", lambda _w: 1.25)
    monkeypatch.setattr(
        qcp_mod,
        "set_rounded_region",
        lambda _win, _rad, *, width=None, height=None, redraw=True: region_calls.append((width, height)),
    )
    win = SimpleNamespace(
        winfo_viewable=lambda: False,
        geometry=lambda spec: geom_calls.append(spec),
    )
    geom = SimpleNamespace(
        initialized=False,
        size=(304.0, 168.0),
        suspend_save=False,
        minimum=(304, 124),
        set_minimum=lambda m: setattr(geom, "minimum", m),
    )
    widget = SimpleNamespace(
        window=win,
        geometry=geom,
        card=SimpleNamespace(has_agent_strip=False, quota_style="ring"),
        _size=(380, 1),
        _view_mode="metered",
        _card_metered_mode="stacked",
        _metered_state=_make_view_state((a1, a2)),
        min_size=lambda: (304, 165),
    )
    qcp_mod.sync_widget_min_height(widget)
    assert geom_calls == []
    assert region_calls == []
    assert widget._size == (380, 1)
    assert widget._in_stacked_layout is True
    assert widget._single_card_height == round(168.0 * 1.25)
    assert geom.suspend_save is True
    assert geom.minimum == (304, 165)


def test_window_geometry_skips_configure_flush_while_suspend_save(tk_root: tk.Tk, tmp_path) -> None:
    from token_plan_monitor.ui_tk.window_geometry import WindowGeometry

    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    storage.save_window_size("widget", (304.0, 124.0))
    win = tk.Toplevel(tk_root)
    win.withdraw()
    try:
        geom = WindowGeometry(win, storage, "widget", (304, 124))
        geom.initialized = True
        geom.pending = win.after(50, geom.flush)
        geom.suspend_save = True
        geom._changed(SimpleNamespace(widget=win, width=420, height=340))
        assert geom.pending is None
        assert storage.load_window_size("widget") == (304.0, 124.0)
    finally:
        win.destroy()
