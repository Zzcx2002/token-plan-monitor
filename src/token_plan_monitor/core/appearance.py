"""Application appearance is independent of account and quota configuration."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType, ModuleType
from typing import Any

_winreg: ModuleType | None
try:
    import winreg as _winreg
except ModuleNotFoundError:
    _winreg = None

winreg = _winreg

THEME_MODES = ("light", "dark", "system")
THEME_LABELS = {"light": "浅色", "dark": "深色", "system": "跟随系统"}
QUOTA_STYLE_LABEL = "剩余额度图形"
QUOTA_STYLE_LABELS = {"default": "默认", "ring": "圆环"}
QUOTA_STYLES = tuple(QUOTA_STYLE_LABELS)
CARD_PLAN_MODE_LABEL = "多套餐卡片模式"
CARD_PLAN_MODE_LABELS = {"single": "单套餐切换", "stacked": "多套餐同屏"}
CARD_PLAN_MODES = ("single", "stacked")
CARD_METERED_MODE_LABEL = "多按量卡片模式"
CARD_METERED_MODE_LABELS = {"summary": "紧凑汇总", "stacked": "多余额同屏"}
CARD_METERED_MODES = ("summary", "stacked")


@dataclass(frozen=True)
class AppearancePreferences:
    theme: str = "system"
    quota_style: str = "default"
    card_plan_mode: str = "single"
    card_metered_mode: str = "stacked"

    def __post_init__(self) -> None:
        if self.theme not in THEME_MODES:
            raise ValueError("Unknown appearance theme")
        if self.quota_style not in QUOTA_STYLES:
            raise ValueError("Unknown quota style")
        if self.card_plan_mode not in CARD_PLAN_MODES:
            raise ValueError("Unknown card plan mode")
        if self.card_metered_mode not in CARD_METERED_MODES:
            raise ValueError("Unknown card metered mode")

    def to_dict(self) -> dict[str, str]:
        return {
            "theme": self.theme,
            "quota_style": self.quota_style,
            "card_plan_mode": self.card_plan_mode,
            "card_metered_mode": self.card_metered_mode,
        }

    @classmethod
    def from_dict(cls, value: Any) -> AppearancePreferences:
        if not isinstance(value, dict):
            return cls()
        mode = value.get("theme")
        quota_style = value.get("quota_style")
        card_plan_mode = value.get("card_plan_mode")
        card_metered_mode = value.get("card_metered_mode")
        return cls(
            mode if mode in THEME_MODES else "system",
            quota_style if quota_style in QUOTA_STYLES else "default",
            card_plan_mode if card_plan_mode in CARD_PLAN_MODES else "single",
            card_metered_mode if card_metered_mode in CARD_METERED_MODES else "stacked",
        )


@dataclass(frozen=True)
class Theme:
    name: str
    colors: Mapping[str, str]
    shadow_opacity: float


LIGHT = Theme("light", MappingProxyType({
    "surface": "#F3F4F6", "card": "#FFFFFF", "card_elevated": "#FFFFFF",
    "border": "#D8DCE3", "border_subtle": "#E5E7EB",
    "seam": "#E2E5EC", "field": "#F8FAFC", "field_outline": "#CBD2DF",
    "well_inset": "#EAECEF", "hud_slot": "#F3F4F6", "hud_slot_active": "#E6F0FF",
    "island_surface": "#FFFFFF", "island_border": "#D8DCE3",
    "text": "#14171F", "text_secondary": "#3D4452", "muted": "#5E6675",
    "text_tertiary": "#737C8C", "accent": "#007AFF",
    "accent_active": "#0062CC", "accent_start": "#55B2FF",
    "chrome_close_hover": "#C42B1C", "chrome_close_pressed": "#B22417", "chrome_close_fg": "#FFFFFF",
    "button_top": "#0073E6", "button_hover": "#006BDA", "button_bottom": "#0067D6",
    "button_pressed": "#0062CC", "button_disabled": "#B6CBE5",
    "button_text": "#FFFFFF",
    "sec_btn_bg": "#FFFFFF", "sec_btn_hover": "#F3F6FA", "sec_btn_pressed": "#E5EBF4",
    "sec_btn_border": "#CFD6E3", "card_sec_btn_bg": "#F6F8FB", "card_sec_btn_hover": "#EBF0F7",
    "card_sec_btn_pressed": "#DCE4F0", "sec_btn_disabled_bg": "#F3F4F6",
    "card_sec_btn_disabled_bg": "#F3F5F9", "sec_btn_disabled_fg": "#949CAB",
    "danger_bg": "#FDF2F2", "danger_hover": "#FCE4E5", "danger_pressed": "#F8D0D2",
    "danger_border": "#E8A8AE", "danger_text": "#B91C2C",
    "ghost_hover": "#E5EBF4", "ghost_pressed": "#D8E1EE",
    "seg_track": "#E5E7EB", "seg_track_border": "#D8DCE3",
    "seg_thumb": "#FFFFFF", "seg_thumb_border": "#CFD6E3", "seg_hover": "#ECEFF4",
    "success": "#248A3D",
    "warning": "#B85A00", "warning_start": "#F6B34E", "warning_surface": "#FFF3E2",
    "error": "#C92A39", "info_surface": "#E7F1FF", "trough": "#E2E7F0",
    "subagent": "#6129A8", "subagent_surface": "#F2ECFA", "subagent_rail": "#C5B0E8",
    "status_ok_tint": "#E6F5EC", "status_ok_dot": "#248A3D", "status_ok_text": "#1A6E31",
    "status_warning_tint": "#FFF3E2", "status_warning_dot": "#D97706", "status_warning_text": "#964A00",
    "status_error_tint": "#FDECEC", "status_error_dot": "#DC2626", "status_error_text": "#B3202D",
    "status_info_tint": "#E7F1FF", "status_info_dot": "#007AFF", "status_info_text": "#0056B3",
    "status_waiting_tint": "#ECF2F8", "status_waiting_dot": "#5B7FA6", "status_waiting_text": "#3E5C7A",
    "status_muted_tint": "#ECEFF4", "status_muted_dot": "#646975", "status_muted_text": "#4E535F",
    "chart_grid": "#E8EBF0", "chart_area": "#EAF3FF",
    "headroom_abundant_start": "#16A34A", "headroom_abundant": "#34C759",
    "headroom_steady_start": "#0066E6", "headroom_steady": "#3B9BFF",
    "headroom_tight_start": "#D97706", "headroom_tight": "#F59E0B",
    "headroom_critical_start": "#DC2626", "headroom_critical": "#F97316",
    "headroom_tick": "#C4C9D4", "headroom_threshold": "#C2600A",
    "depleted_trough": "#FDE8E8",
    "card_top": "#FFFFFF", "card_bottom": "#FFFFFF", "highlight": "#FFFFFF",
    "hover": "#E5E7EB", "pressed": "#D8DCE3", "focus": "#007AFF",
    "metered_official": "#004DA1", "metered_official_tint": "#E7F1FF",
    "metered_estimate": "#854500", "metered_estimate_tint": "#FFF3E2",
    "metered_cache": "#0D6133", "metered_cache_tint": "#E6F5EC",
    "metered_reasoning": "#6129A8", "metered_reasoning_tint": "#F2ECFA",
    "metered_points": "#005E6B", "metered_points_tint": "#E5F5F7",
}), 0.14)

DARK = Theme("dark", MappingProxyType({
    "surface": "#1C1E24", "card": "#252830", "card_elevated": "#2C303A",
    "border": "#313540", "border_subtle": "#2D313B",
    "seam": "#2D313B", "field": "#1F2229", "field_outline": "#424857",
    "well_inset": "#1F2229", "hud_slot": "#292D36", "hud_slot_active": "#243247",
    "island_surface": "#252830", "island_border": "#313540",
    "text": "#F5F7FA", "text_secondary": "#BCC4D2", "muted": "#939BA9",
    "text_tertiary": "#737B8C", "accent": "#409CFF",
    "accent_active": "#2584E6", "accent_start": "#70BEFF",
    "chrome_close_hover": "#C42B1C", "chrome_close_pressed": "#B22417", "chrome_close_fg": "#FFFFFF",
    "button_top": "#006CE0", "button_hover": "#0062CC", "button_bottom": "#005EC4",
    "button_pressed": "#0052AD", "button_disabled": "#243F5E",
    "button_text": "#FFFFFF",
    "sec_btn_bg": "#252830", "sec_btn_hover": "#2F333E", "sec_btn_pressed": "#383D4A",
    "sec_btn_border": "#3D4250", "card_sec_btn_bg": "#2C303A", "card_sec_btn_hover": "#343946",
    "card_sec_btn_pressed": "#3E4453", "sec_btn_disabled_bg": "#1F2229",
    "card_sec_btn_disabled_bg": "#242730", "sec_btn_disabled_fg": "#666D7D",
    "danger_bg": "#341F24", "danger_hover": "#44252C", "danger_pressed": "#542B34",
    "danger_border": "#7A3842", "danger_text": "#FF949E",
    "ghost_hover": "#2C303A", "ghost_pressed": "#363B48",
    "seg_track": "#1F2229", "seg_track_border": "#2D313B",
    "seg_thumb": "#2C303A", "seg_thumb_border": "#424857", "seg_hover": "#252830",
    "success": "#68D391",
    "warning": "#FFB75E", "warning_start": "#FFD28C", "warning_surface": "#382C20",
    "error": "#FF8791", "info_surface": "#203249", "trough": "#333845",
    "subagent": "#CFB3FF", "subagent_surface": "#2E253D", "subagent_rail": "#6E5499",
    "status_ok_tint": "#1A3326", "status_ok_dot": "#34D399", "status_ok_text": "#68D391",
    "status_warning_tint": "#382C20", "status_warning_dot": "#FBBF24", "status_warning_text": "#FFB75E",
    "status_error_tint": "#3C2226", "status_error_dot": "#F87171", "status_error_text": "#FF8791",
    "status_info_tint": "#1E314A", "status_info_dot": "#60A5FA", "status_info_text": "#85C2FF",
    "status_waiting_tint": "#222C38", "status_waiting_dot": "#7BA3CC", "status_waiting_text": "#9EC0E2",
    "status_muted_tint": "#2C3038", "status_muted_dot": "#ADB2BD", "status_muted_text": "#ADB2BD",
    "chart_grid": "#30343D", "chart_area": "#1E2E42",
    "headroom_abundant_start": "#22C55E", "headroom_abundant": "#4ADE80",
    "headroom_steady_start": "#2584F5", "headroom_steady": "#68B5FF",
    "headroom_tight_start": "#F59E0B", "headroom_tight": "#FCD34D",
    "headroom_critical_start": "#EF4444", "headroom_critical": "#FB923C",
    "headroom_tick": "#525866", "headroom_threshold": "#FFB75E",
    "depleted_trough": "#4A262A",
    "card_top": "#252830", "card_bottom": "#252830", "highlight": "#3D4250",
    "hover": "#2F333E", "pressed": "#383D4A", "focus": "#70BEFF",
    "metered_official": "#85C2FF", "metered_official_tint": "#1D3048",
    "metered_estimate": "#FFBD52", "metered_estimate_tint": "#3B2E1B",
    "metered_cache": "#61D98F", "metered_cache_tint": "#1B3527",
    "metered_reasoning": "#CFB3FF", "metered_reasoning_tint": "#2E253D",
    "metered_points": "#61D6E6", "metered_points_tint": "#18353A",
}), 0.30)


def system_theme() -> str:
    if winreg is None:
        return "light"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def resolve_theme(mode: str) -> Theme:
    name = system_theme() if mode == "system" else mode
    return DARK if name == "dark" else LIGHT


# Logical pixels; widget code applies the current Tk DPI scale.
OUTER_PADDING = 16
SECTION_GAP = 10
CARD_BAR_HEIGHT = 6
DETAIL_BAR_HEIGHT = 7
POPUP_BAR_HEIGHT = 5
RING_CARD_MIN_HEIGHT = 168
CARD_RING_SIZE = 66
CARD_RING_STROKE = 4
DETAIL_RING_SIZE = 24
DETAIL_RING_STROKE = 3
POPUP_RING_SIZE = 82
POPUP_RING_STROKE = 6
POPUP_RING_COMPACT_SIZE = 64
POPUP_RING_COMPACT_STROKE = 5
RING_CARD_MARGIN = 16
RING_CARD_HEADER_CENTER = 20
RING_CARD_FOOTER_INSET = 8
# Allow a point for the antialiased edge, plus four points of air inside the stroke.
RING_CARD_VALUE_WIDTH = CARD_RING_SIZE - 2 * (1 + CARD_RING_STROKE + 4)
RING_ACTION_HEIGHT = 32
RING_GAP = 8
RING_DETAIL_MAX_HEIGHT = 420
RING_DETAIL_DYNAMIC_CAP = 780


def dynamic_ring_detail_max_height(work_h: float, scale: float = 1.0) -> int:
    """Return adaptive ring-mode main window height ceiling ``min(780, work_h - 120)`` in pixels."""
    s = max(0.5, float(scale))
    work_dp = float(work_h) / s
    cap_dp = min(float(RING_DETAIL_DYNAMIC_CAP), max(float(RING_DETAIL_MAX_HEIGHT), work_dp - 120.0))
    return round(cap_dp * s)


@dataclass(frozen=True)
class RingFonts:
    title: int
    value: int
    period: int
    caption: int
    action: int
    icon: int


RING_CARD_FONTS = RingFonts(title=12, value=13, period=11, caption=10, action=11, icon=14)
RING_DETAIL_FONTS = RingFonts(title=16, value=18, period=12, caption=11, action=12, icon=12)


@dataclass(frozen=True)
class RingCardLayout:
    column_width: float
    centers: tuple[float, ...]
    ring_top: float
    footer_center: float


@dataclass(frozen=True)
class AdaptiveRingCardLayout:
    """Responsive HUD ring layout geometry shared across Windows and macOS."""

    slot_top: float
    slot_height: float
    column_width: float
    centers: tuple[float, ...]
    diameter: float
    stroke: float
    label_height: float
    gap_top_label: float
    risk_height: float
    footer_center: float


def adaptive_ring_card_layout(
    width: float,
    height: float,
    count: int,
    *,
    has_footer: bool,
    show_agents: bool,
    has_any_risk: bool,
) -> AdaptiveRingCardLayout:
    """Compute responsive HUD ring geometry shared between Windows and macOS."""
    margin = float(RING_CARD_MARGIN)
    gutter = 8.0
    slot_top = 34.0
    agent_reserve = 26.0 if show_agents else 0.0
    bottom_pad = (44.0 if has_footer else 12.0) + agent_reserve
    slot_bottom = max(slot_top + 90.0, height - bottom_pad)
    slot_h = slot_bottom - slot_top

    n = max(1, count)
    if n == 1:
        col_w = min(220.0, max(80.0, width - 2.0 * margin))
        start_x = (width - col_w) / 2.0
    else:
        col_w = max(72.0, (width - 2.0 * margin - (n - 1) * gutter) / n)
        start_x = margin
    centers = tuple(start_x + col_w / 2.0 + idx * (col_w + gutter) for idx in range(count))

    label_h = 15.0
    gap_top_label = 5.0
    risk_h = 16.0 if has_any_risk else 0.0
    max_d_h = slot_h - 14.0 - label_h - gap_top_label - risk_h
    max_d_w = col_w - 16.0
    diameter = float(max(52, min(74, round(min(max_d_h, max_d_w)))))
    stroke = float(max(4, round(diameter * 0.088)))
    footer_center = height - RING_CARD_FOOTER_INSET - RING_ACTION_HEIGHT / 2.0
    return AdaptiveRingCardLayout(
        slot_top=slot_top,
        slot_height=slot_h,
        column_width=col_w,
        centers=centers,
        diameter=diameter,
        stroke=stroke,
        label_height=label_h,
        gap_top_label=gap_top_label,
        risk_height=risk_h,
        footer_center=footer_center,
    )


def stacked_card_min_height(
    item_count: int,
    *,
    max_visible: int = 4,
    row_height: int = 34,
    row_gap: int = 6,
    header_height: int = 34,
    footer_height: int = 22,
    extra_caption_height: int = 16,
    min_height: int = 124,
) -> int:
    """Compute minimum desktop card height for stacked multi-plan rows."""
    count = max(0, int(item_count))
    visible = max(1, min(max_visible, count))
    overflow_h = extra_caption_height if count > max_visible else 0
    rows_h = visible * row_height + max(0, visible - 1) * row_gap + overflow_h
    return max(min_height, header_height + rows_h + footer_height + 8)


def installed_fonts(families: tuple[str, ...]) -> tuple[str, str]:
    """Select local Chinese body and Latin numeric families without downloads."""
    available = {name.casefold(): name for name in families}
    def choose(candidates: tuple[str, ...]) -> str:
        return next((available[name.casefold()] for name in candidates
                     if name.casefold() in available), candidates[-1])
    latin = choose((
        "SF Pro Text",
        "SF Pro Display",
        "Segoe UI Variable Text",
        "Segoe UI Variable Display",
        "Segoe UI",
    ))
    chinese = choose(("PingFang SC", "苹方-简", "Microsoft YaHei UI"))
    return chinese, latin


def installed_numeric_font(families: tuple[str, ...]) -> str:
    """Select a Latin numeric face with tabular digits (avoids Win11 Segoe UI Variable width jitter)."""
    available = {name.casefold(): name for name in families}
    for candidate in ("SF Pro Text", "SF Pro Display", "Segoe UI", "Microsoft YaHei UI"):
        match = available.get(candidate.casefold())
        if match is not None:
            return match
    return "Segoe UI"


def installed_latin_semibold_font(families: Iterable[str]) -> str:
    """Select a clean Latin semibold family for non-tabular display labels."""
    available = {name.casefold(): name for name in families}
    for candidate in (
        "Segoe UI Variable Text Semibold",
        "Segoe UI Semibold",
        "SF Pro Text",
        "Segoe UI",
    ):
        match = available.get(candidate.casefold())
        if match is not None:
            return match
    return "Segoe UI"


def installed_mono_font(families: tuple[str, ...]) -> str:
    """Select a crisp local monospace family for API keys, URLs, and model IDs."""
    available = {name.casefold(): name for name in families}
    for candidate in ("Cascadia Mono", "JetBrains Mono", "Consolas", "SF Mono", "Menlo", "Courier New"):
        match = available.get(candidate.casefold())
        if match is not None:
            return match
    return "Consolas"


def headroom_palette(colors: Mapping[str, str], level: str) -> tuple[str, str]:
    """Return ``(start_hex, end_hex)`` for a headroom tier."""
    key = f"headroom_{level}" if f"headroom_{level}" in colors else "headroom_steady"
    end = colors.get(key, colors["accent"])
    start = colors.get(f"{key}_start", end)
    return start, end


def headroom_threshold_color(colors: Mapping[str, str], remaining: float,
                             threshold: float) -> str | None:
    """Return the threshold tick color, highlighted when remaining drops below threshold."""
    if remaining < threshold:
        return colors["error"]
    return colors.get("headroom_threshold")
