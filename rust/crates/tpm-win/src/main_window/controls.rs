#![forbid(unsafe_code)]

//! Shared UI control types, text measurement/binary-search ellipsis (`…`), dashed primitives,
//! and `UTF-8-SIG` formula-safe CSV export. Widget renderers live in `widgets.rs` and are re-exported.

use tiny_skia::{Color, LineCap, Paint, PathBuilder, PixmapMut, Stroke, StrokeDash, Transform};
use tpm_core::metered::csv_export::{csv_escape_field, sanitize_csv_cell};
use tpm_core::presentation::{parse_hex_rgb, SemanticPalette};

use crate::render::canvas::{fill_rounded_rect, hex_color, rounded_rect_path, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::state_m3::{
    HistoryMode, HistoryRange, MainTab, MeteredMetric, SparklineMode, TokenRange, TokenSort,
};
use crate::win32_sys::dwrite::{TextDrawItem, TextRole};

pub(super) fn draw_popup_shadow(
    pm: &mut PixmapMut<'_>,
    rect: [f32; 4],
    radius: f32,
    scale: f32,
    is_dark: bool,
) {
    let [x, y, w, h] = rect;
    let (rgb, layers): ((u8, u8, u8), [(f32, u8); 3]) = if is_dark {
        ((0, 0, 0), [(5.0, 20), (3.0, 26), (1.5, 31)])
    } else {
        ((20, 23, 31), [(5.0, 6), (2.5, 9), (1.0, 12)])
    };
    for (spread, alpha) in layers {
        fill_rounded_rect(
            pm,
            (x - spread) * scale,
            (y + 2.0 - spread * 0.6) * scale,
            (w + spread * 2.0) * scale,
            (h + spread * 2.0) * scale,
            (radius + spread * 0.6) * scale,
            crate::render::canvas::rgb_color(rgb, alpha),
        );
    }
}

pub use crate::main_window::widgets::{
    draw_action_button, draw_fluent_scrollbar, draw_fluent_select, draw_fluent_select_popup,
    draw_fluent_select_popup_with_icons, draw_fluent_select_with_icon, draw_hover_tooltip,
    draw_segmented_bar, draw_segmented_bar_with_icons,
};

/// Re-center `draw_action_button` labels using exact DWrite `IDWriteTextLayout::GetMetrics`,
/// eliminating `estimate_text_width_dp` CJK `-6..-10px` leftward drift (`UI-P2-1`).
#[inline(never)]
pub(crate) fn recenter_action_button_texts(
    texts: &mut [TextBufItem],
    hits: &[HitRegion],
    dwrite: Option<&crate::win32_sys::dwrite::DWriteEngine>,
    scale: f32,
) {
    let Some(dw) = dwrite else {
        return;
    };
    for item in texts.iter_mut() {
        if item.role != TextRole::Body || (item.font_dp - 11.5).abs() > 0.01 {
            continue;
        }
        let Some(hit) = hits.iter().find(|h| {
            !matches!(h.action, HitAction::None | HitAction::ScrollbarTrack)
                && h.h >= 20.0
                && h.h <= 34.0
                && (item.max_w - (h.w - 6.0)).abs() < 0.05
                && (item.y - (h.y + ((h.h - 15.0) * 0.5).max(1.0))).abs() < 0.5
                && item.x >= h.x
                && item.x <= h.x + h.w
        }) else {
            continue;
        };
        if let Some(measured) = dw.measure_text_width_dp(
            &item.text,
            item.role,
            item.font_dp,
            item.max_w,
            item.max_h,
            scale,
        ) {
            item.x = hit.x + ((hit.w - measured) * 0.5).max(2.0);
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HitAction {
    None,
    ChromeMinimize,
    ChromeMaximize,
    ChromeClose,
    ChromeTheme,
    SwitchTab(MainTab),
    // Overview
    SelectPlan(Option<usize>),
    SelectOverviewMode(u8), // 0=Both, 1=Plan, 2=Metered
    ToggleOverviewSort,
    CopyDiagnostics,
    RefreshNow,
    TogglePlanDropdown,
    HookupMenu(usize),
    HookupMenuTarget(usize, String),
    ToggleMeteredBreakdown,
    JumpModelTokens(String),
    ToggleAgentExpandAll,
    ToggleSubagentExpand(String),
    ToggleGroupCollapse(String),
    OpenAgentsSettings,
    // Tokens
    SelectTokenRange(TokenRange),
    ToggleTokenCurrency,
    ToggleTokenSourceDropdown,
    SelectTokenSource(String),
    ToggleTokenModelDropdown,
    SelectTokenModel(Option<String>),
    SelectTokenSort(TokenSort),
    ResetTokenSession,
    ClearTokenModelFilter,
    CopyTokenSummary,
    ExportTokenCsv,
    ToggleSparklineMode(SparklineMode),
    // History
    SelectHistoryMode(HistoryMode),
    SelectHistoryRange(HistoryRange),
    SelectHistoryWindowKind(u8), // 0=all, 1=5h, 2=7d
    ToggleHistoryCurrency,
    ToggleHistoryMetricDropdown,
    SelectHistoryMetric(MeteredMetric),
    ToggleHistoryAccountDropdown,
    SelectHistoryAccount(Option<String>),
    ToggleHistoryTable,
    SortHistoryTable(usize),
    ExportHistoryCsv,
    ExportHistoryJson,
    // Settings (5-tab hybrid form + 4-CLI hookup)
    SelectSettingsSubtab(usize),
    ToggleCardStyle,
    ToggleTopmost,
    SettingsToggleSection(String),
    SettingsToggleReveal(u16),
    SettingsAddPlanAccount,
    SettingsSelectPlanAccount(usize),
    SettingsSelectAccountProvider(String),
    SettingsSelectAccountRegion(String),
    SettingsSelectAccountScope(String),
    SettingsTestAccountConnectivity,
    SettingsSaveAccount,
    SettingsDeletePlanAccount,
    SettingsToggleAccountNotify,
    SettingsPushPlanToHookup(usize),
    SettingsRefreshBalances,
    SettingsAddMeteredAccount,
    SettingsSelectMeteredAccount(usize),
    SettingsDeleteMeteredAccount,
    SettingsToggleMeteredCurrency,
    SettingsToggleMeteredAccount(usize),
    SettingsToggleProxy,
    SettingsCopyProxyToken,
    SettingsToggleLogSource(String),
    SettingsToggleMeteredOrca,
    SettingsToggleMeteredFxEnabled,
    SettingsToggleMeteredIncludeUsage,
    SettingsToggleMeteredRespectEnvProxy,
    SettingsToggleMeteredUnauthPassthrough,
    SettingsToggleMeteredAlert,
    SettingsSaveMetered,
    SettingsSetTheme(String),
    SettingsToggleStartup,
    SettingsToggleDefaultCard,
    SettingsSavePrefs,
    SettingsExportConfig,
    SettingsToggleAgentMaster,
    SettingsToggleAgentIsland,
    SettingsToggleAgentOnCard,
    SettingsToggleAgentItem(String),
    SettingsToggleAgentNotifyComplete,
    SettingsToggleAgentNotifySubagent,
    SettingsToggleAgentNotifyApproval,
    SettingsToggleAgentIdleIsland,
    SettingsToggleAgentOrca,
    SettingsInstallClaudeHook,
    SettingsRemoveClaudeHook,
    SettingsCopyAntigravityHook,
    SettingsCopyGenericHook,
    SettingsProbeAgentsNow,
    SettingsSaveAgents,
    SettingsSelectHookupCli(String),
    SettingsSelectHookupProvider(String),
    SettingsSelectHookupSource(String),
    SettingsToggleMimoReuse,
    SettingsFetchHookupModels,
    SettingsApplyHookup,
    SettingsRestoreHookup,
    SettingsSelectHookupApiMode(String),
    SettingsSelectHookupAuthStyle(String),
    SettingsSelectHookupEffort(String),
    SettingsSelectHookupRegion(String),
    SettingsSelectHookupModel(String),
    SettingsSelectHookupPlanAccount(usize),
    SettingsSelectHookupOpenclawAgent(String),
    SettingsOpenHookupConfigDir,
    // Scrollbar thumb
    ScrollbarTrack,
}

#[derive(Debug, Clone)]
pub struct HitRegion {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
    pub action: HitAction,
    pub tooltip: Option<Vec<String>>,
}

impl HitRegion {
    pub fn contains(&self, px: f32, py: f32) -> bool {
        px >= self.x && px <= self.x + self.w && py >= self.y && py <= self.y + self.h
    }
}

/// Owned text draw entry pushed during layout/render before borrowing into `TextDrawItem`.
#[derive(Debug, Clone)]
pub struct TextBufItem {
    pub text: String,
    pub x: f32,
    pub y: f32,
    pub max_w: f32,
    pub max_h: f32,
    pub role: TextRole,
    pub font_dp: f32,
    pub rgb: (u8, u8, u8),
}

impl TextBufItem {
    pub fn as_draw_item(&self) -> TextDrawItem<'_> {
        TextDrawItem {
            text: &self.text,
            x: self.x,
            y: self.y,
            max_w: self.max_w,
            max_h: self.max_h,
            role: self.role,
            font_px: self.font_dp,
            rgb: self.rgb,
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub fn push_text(
    texts: &mut Vec<TextBufItem>,
    text: impl Into<String>,
    x: f32,
    y: f32,
    max_w: f32,
    max_h: f32,
    role: TextRole,
    font_dp: f32,
    hex: &str,
) {
    if max_w <= 1.0 || max_h <= 1.0 {
        return;
    }
    let rgb = parse_hex_rgb(hex).unwrap_or((200, 200, 200));
    texts.push(TextBufItem {
        text: text.into(),
        x,
        y,
        max_w,
        max_h,
        role,
        font_dp,
        rgb,
    });
}

/// Deterministic DIP width estimate separating Latin (`< 0x2100`) and CJK (`>= 0x2100`) glyphs.
pub fn estimate_text_width_dp(text: &str, font_dp: f32) -> f32 {
    let mut w = 0.0_f32;
    for ch in text.chars() {
        let adv = if (ch as u32) >= 0x2100 {
            1.04
        } else if ch == '%' {
            0.90
        } else if matches!(ch, 'M' | 'W') {
            0.88
        } else if matches!(ch, 'm' | 'w') {
            0.86
        } else if ch.is_ascii_uppercase() {
            0.68
        } else if ch.is_ascii_digit() {
            0.60
        } else if ch == '/' {
            0.48
        } else if ch == ' ' {
            0.30
        } else if matches!(ch, 'i' | 'l' | 'I' | '.' | ',' | ':' | ';' | '!' | '|') {
            0.32
        } else if ch == '…' {
            0.90
        } else {
            0.58
        };
        w += adv * font_dp;
    }
    w * 1.06
}

/// Pixel-width binary-search ellipsis truncation (`…`) operating on Unicode scalar boundaries.
pub fn fit_label_text<F>(text: &str, max_width_dp: f32, measure: F) -> String
where
    F: Fn(&str) -> f32,
{
    if max_width_dp <= 0.0 || text.is_empty() {
        return String::new();
    }
    if measure(text) <= max_width_dp {
        return text.to_string();
    }
    let chars: Vec<char> = text.chars().collect();
    if measure("…") > max_width_dp {
        return "…".to_string();
    }
    let mut lo = 0usize;
    let mut hi = chars.len();
    let mut best = 0usize;
    while lo <= hi {
        let mid = lo + (hi - lo) / 2;
        let mut candidate: String = chars[..mid].iter().collect();
        candidate.push('…');
        if measure(&candidate) <= max_width_dp {
            best = mid;
            lo = mid + 1;
        } else if mid == 0 {
            break;
        } else {
            hi = mid - 1;
        }
    }
    let mut out: String = chars[..best].iter().collect();
    out.push('…');
    out
}

pub fn fit_dp(text: &str, max_width_dp: f32, font_dp: f32) -> String {
    fit_label_text(text, max_width_dp, |s| estimate_text_width_dp(s, font_dp))
}

pub fn format_tokens_compact(n: u64) -> String {
    if n >= 1_000_000_000 {
        format!("{:.2}B", n as f64 / 1_000_000_000.0)
    } else if n >= 1_000_000 {
        format!("{:.2}M", n as f64 / 1_000_000.0)
    } else if n >= 1_000 {
        format!("{:.1}K", n as f64 / 1_000.0)
    } else {
        n.to_string()
    }
}

#[allow(clippy::too_many_arguments)]
pub fn draw_dashed_line(
    pm: &mut PixmapMut<'_>,
    x0: f32,
    y0: f32,
    x1: f32,
    y1: f32,
    width: f32,
    dash: [f32; 2],
    color: Color,
) {
    let mut pb = PathBuilder::new();
    pb.move_to(x0, y0);
    pb.line_to(x1, y1);
    let Some(path) = pb.finish() else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    let stroke = Stroke {
        width: width.max(0.5),
        line_cap: LineCap::Butt,
        dash: StrokeDash::new(vec![dash[0].max(0.5), dash[1].max(0.5)], 0.0),
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

#[allow(clippy::too_many_arguments)]
pub fn draw_dashed_rounded_rect(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    radius: f32,
    stroke_w: f32,
    dash: [f32; 2],
    fill: Color,
    border: Color,
) {
    fill_rounded_rect(pm, x, y, w, h, radius, fill);
    let inset = stroke_w * 0.5;
    let Some(path) = rounded_rect_path(
        x + inset,
        y + inset,
        (w - stroke_w).max(0.5),
        (h - stroke_w).max(0.5),
        (radius - inset).max(0.0),
    ) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(border);
    let stroke = Stroke {
        width: stroke_w.max(0.5),
        dash: StrokeDash::new(vec![dash[0].max(0.5), dash[1].max(0.5)], 0.0),
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

/// Export a formula-sanitized `UTF-8-SIG` (BOM) CSV string using `tpm-core::metered::csv_export`.
pub fn format_safe_csv(headers: &[&str], rows: &[Vec<String>]) -> String {
    let mut out = String::from("\u{FEFF}");
    let head_line = headers
        .iter()
        .map(|h| csv_escape_field(&sanitize_csv_cell(h)))
        .collect::<Vec<_>>()
        .join(",");
    out.push_str(&head_line);
    out.push_str("\r\n");
    for row in rows {
        let line = row
            .iter()
            .map(|c| csv_escape_field(&sanitize_csv_cell(c)))
            .collect::<Vec<_>>()
            .join(",");
        out.push_str(&line);
        out.push_str("\r\n");
    }
    out
}

pub fn draw_seam(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    stroke_line(
        pm,
        &[(x * scale, y * scale), ((x + w) * scale, y * scale)],
        1.0,
        hex_color(palette.seam, 255),
    );
}

pub fn draw_card_well(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        10.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        10.0 * scale,
        1.0,
        hex_color(palette.border_subtle, 255),
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn binary_search_ellipsis_handles_unicode_safely() {
        let s = "会话 #01 · token-plan-monitor 中文长标题验证测试";
        let clipped = fit_dp(s, 110.0, 12.0);
        assert!(clipped.ends_with('…'));
        assert!(estimate_text_width_dp(&clipped, 12.0) <= 110.0);
        assert_eq!(fit_dp("短标题", 200.0, 12.0), "短标题");
    }

    #[test]
    fn format_safe_csv_adds_bom_and_neutralizes_formulas() {
        let csv = format_safe_csv(
            &["模型", "备注"],
            &[vec!["=SUM(A1)".to_string(), "@cmd".to_string()]],
        );
        assert!(csv.starts_with('\u{FEFF}'));
        assert!(csv.contains("'=SUM(A1)"));
        assert!(csv.contains("'@cmd"));
    }
}
