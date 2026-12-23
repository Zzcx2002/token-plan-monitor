#![forbid(unsafe_code)]

//! Token Stats 4 KPI card grid (`>=640dp` 4-col / `<640dp` 2x2) extracted from `tab_tokens.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{fit_dp, format_tokens_compact, push_text, TextBufItem};
use crate::main_window::tokens_charts::draw_cache_hit_ring;
use crate::render::canvas::{draw_card, hex_color};
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::TextRole;

fn entry_matches_source(row_source: &str, ui_source: &str) -> bool {
    if ui_source == "all" || row_source == ui_source {
        return true;
    }
    let rs = row_source.to_ascii_lowercase();
    match ui_source {
        "proxy" => rs.contains("proxy"),
        "official" => rs.contains("official") || rs.contains("bss") || rs.contains("bill"),
        "claude_code" => rs.contains("claude") || rs == "local_log",
        "codex" => rs.contains("codex"),
        "antigravity" => rs.contains("antigravity"),
        "mimo_code" => rs.contains("mimo"),
        "opencode" => rs.contains("opencode"),
        "hermes" => rs.contains("hermes"),
        "openclaw" => rs.contains("openclaw"),
        "orca" => rs.contains("orca"),
        _ => false,
    }
}

pub(super) fn filter_token_models_by_source_and_model<'a>(
    all: &'a [crate::state_m3::TokenModelRow],
    source_id: &str,
    model_filter: Option<&str>,
) -> Vec<&'a crate::state_m3::TokenModelRow> {
    all.iter()
        .filter(|m| entry_matches_source(&m.source_id, source_id))
        .filter(|m| model_filter.is_none_or(|f| m.model_key == f))
        .collect()
}

pub(super) fn filter_token_models_by_range_and_source<'a>(
    all: &'a [crate::state_m3::TokenModelRow],
    range: crate::state_m3::TokenRange,
    source_id: &str,
    model_filter: Option<&str>,
) -> Vec<&'a crate::state_m3::TokenModelRow> {
    let now_utc = chrono::Utc::now();
    let local_now = now_utc.with_timezone(&chrono::Local);
    let today_start = local_now
        .date_naive()
        .and_hms_opt(0, 0, 0)
        .and_then(|dt| dt.and_local_timezone(chrono::Local).single())
        .map(|dt| dt.timestamp().max(0) as u64)
        .unwrap_or_else(|| now_utc.timestamp().max(0) as u64);
    let now_epoch = now_utc.timestamp().max(0);
    let min_epoch = match range {
        crate::state_m3::TokenRange::Today => today_start as i64,
        crate::state_m3::TokenRange::Days7 => now_epoch.saturating_sub(7 * 86_400),
        crate::state_m3::TokenRange::Days30 => now_epoch.saturating_sub(30 * 86_400),
        crate::state_m3::TokenRange::Days90 | crate::state_m3::TokenRange::Session => 0,
    };
    all.iter()
        .filter(|m| min_epoch == 0 || m.recent_epoch >= min_epoch)
        .filter(|m| entry_matches_source(&m.source_id, source_id))
        .filter(|m| model_filter.is_none_or(|f| m.model_key == f))
        .collect()
}

pub(super) fn sum_token_dims(rows: &[&crate::state_m3::TokenModelRow]) -> TokenDims {
    rows.iter().fold(TokenDims::default(), |mut o, r| {
        o.input = o.input.saturating_add(r.dims.input);
        o.cache_read = o.cache_read.saturating_add(r.dims.cache_read);
        o.cache_write = o.cache_write.saturating_add(r.dims.cache_write);
        o.pure_output = o.pure_output.saturating_add(r.dims.pure_output);
        o.reasoning = o.reasoning.saturating_add(r.dims.reasoning);
        o
    })
}

pub(super) fn subtract_token_baseline(
    rows: &[&crate::state_m3::TokenModelRow],
    is_session: bool,
    baseline: &std::collections::BTreeMap<String, TokenDims>,
) -> TokenDims {
    let raw = sum_token_dims(rows);
    if !is_session || baseline.is_empty() {
        return raw;
    }
    rows.iter().fold(TokenDims::default(), |mut o, r| {
        let b = baseline.get(&r.model_key).copied().unwrap_or_default();
        o.input = o.input.saturating_add(r.dims.input.saturating_sub(b.input));
        o.cache_read = o
            .cache_read
            .saturating_add(r.dims.cache_read.saturating_sub(b.cache_read));
        o.cache_write = o
            .cache_write
            .saturating_add(r.dims.cache_write.saturating_sub(b.cache_write));
        o.pure_output = o
            .pure_output
            .saturating_add(r.dims.pure_output.saturating_sub(b.pure_output));
        o.reasoning = o
            .reasoning
            .saturating_add(r.dims.reasoning.saturating_sub(b.reasoning));
        o
    })
}

pub(super) fn export_tokens_csv(rows: &[&crate::state_m3::TokenModelRow]) -> String {
    if rows.is_empty() {
        return String::new();
    }
    let data: Vec<Vec<String>> = rows
        .iter()
        .map(|m| {
            vec![
                m.display_name.clone(),
                m.source_label.clone(),
                m.requests.to_string(),
                m.dims.input.to_string(),
                m.dims.cache_read.to_string(),
                m.dims.cache_write.to_string(),
                m.dims.pure_output.to_string(),
                m.dims.reasoning.to_string(),
                m.dims.total().to_string(),
            ]
        })
        .collect();
    crate::main_window::controls::format_safe_csv(
        &[
            "模型",
            "来源",
            "请求数",
            "输入",
            "缓存读",
            "缓存写",
            "纯输出",
            "推理",
            "总量",
        ],
        &data,
    )
}

pub(super) fn format_tokens_summary(range_label: &str, sum: TokenDims) -> String {
    format!(
        "Token 统计 ({range_label}) — 总计 {} | 输入 {} | 输出 {} (推理 {}) | 缓存读 {} (命中 {:.1}%) | 缓存写 {}",
        format_tokens_compact(sum.total()), format_tokens_compact(sum.input),
        format_tokens_compact(sum.total_output()), format_tokens_compact(sum.reasoning),
        format_tokens_compact(sum.cache_read), sum.cache_hit_rate(), format_tokens_compact(sum.cache_write),
    )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_token_kpis(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    sum: TokenDims,
    delta: u64,
    origin_x: f32,
    y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let cols = if content_w >= 640.0 { 4usize } else { 2usize };
    let gap = 8.0_f32;
    let kw = (content_w - gap * (cols as f32 - 1.0)) / cols as f32;
    let kh = 68.0_f32;
    let kpis = [
        (
            "总 Token",
            format_tokens_compact(sum.total()),
            if delta > 0 {
                format!("+{}", format_tokens_compact(delta))
            } else {
                String::new()
            },
        ),
        (
            "输入 / 输出",
            format!(
                "{} / {}",
                format_tokens_compact(sum.input),
                format_tokens_compact(sum.total_output())
            ),
            format!("推理 {}", format_tokens_compact(sum.reasoning)),
        ),
        (
            "缓存读 / 写",
            format!(
                "{} / {}",
                format_tokens_compact(sum.cache_read),
                format_tokens_compact(sum.cache_write)
            ),
            {
                let cw_tot = sum.cache_read.saturating_add(sum.cache_write);
                if cw_tot > 0 {
                    format!(
                        "读占比 {:.0}%",
                        sum.cache_read as f64 / cw_tot as f64 * 100.0
                    )
                } else {
                    String::new()
                }
            },
        ),
        (
            "缓存命中率",
            format!("{:.1}%", sum.cache_hit_rate()),
            String::new(),
        ),
    ];
    for (i, (title, val, sub)) in kpis.iter().enumerate() {
        let kx = origin_x + (i % cols) as f32 * (kw + gap);
        let ky = y + (i / cols) as f32 * (kh + gap);
        draw_card(
            pm,
            kx * scale,
            ky * scale,
            kw * scale,
            kh * scale,
            12.0 * scale,
            hex_color(palette.card, 255),
            hex_color(palette.border, 255),
        );
        push_text(
            texts,
            *title,
            kx + 12.0,
            ky + 10.0,
            kw - 54.0,
            15.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let vw = if i == 3 { kw - 58.0 } else { kw - 24.0 };
        push_text(
            texts,
            fit_dp(val, vw, 19.0),
            kx + 12.0,
            ky + 28.0,
            vw,
            24.0,
            TextRole::NumericBold,
            19.0,
            palette.text,
        );
        if !sub.is_empty() {
            push_text(
                texts,
                fit_dp(sub, kw - 24.0, 10.5),
                kx + 12.0,
                ky + 51.0,
                kw - 24.0,
                14.0,
                TextRole::Numeric,
                10.5,
                if i == 0 {
                    palette.success
                } else {
                    palette.muted
                },
            );
        }
        if i == 3 {
            draw_cache_hit_ring(
                pm,
                (kx + kw - 28.0) * scale,
                (ky + 34.0) * scale,
                36.0 * scale,
                4.0 * scale,
                sum.cache_hit_rate(),
                palette,
            );
        }
    }
    4usize.div_ceil(cols) as f32 * (kh + gap) + 2.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_token_filter_reset_buttons(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    ts: &crate::main_window::tab_tokens::TokensTabState,
    origin_x: f32,
    content_w: f32,
    mut bx: f32,
    mut y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    if ts.range == crate::state_m3::TokenRange::Session {
        if bx - 70.0 < origin_x + 4.0 {
            y += 30.0;
            bx = origin_x + content_w;
        }
        bx -= 70.0;
        crate::main_window::controls::draw_action_button(
            pm,
            texts,
            hits,
            bx,
            y,
            64.0,
            26.0,
            scale,
            "重置会话",
            false,
            crate::main_window::controls::HitAction::ResetTokenSession,
            palette,
        );
    }
    if ts.model_filter.is_some() {
        if bx - 70.0 < origin_x + 4.0 {
            y += 30.0;
            bx = origin_x + content_w;
        }
        bx -= 70.0;
        crate::main_window::controls::draw_action_button(
            pm,
            texts,
            hits,
            bx,
            y,
            64.0,
            26.0,
            scale,
            "返回全部",
            true,
            crate::main_window::controls::HitAction::ClearTokenModelFilter,
            palette,
        );
    }
    y
}

pub(super) fn sort_token_rows(
    rows: &mut [&crate::state_m3::TokenModelRow],
    sort: crate::state_m3::TokenSort,
) {
    use crate::state_m3::TokenSort;
    match sort {
        TokenSort::Total => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total())),
        TokenSort::Input => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.input)),
        TokenSort::Output => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.total_output())),
        TokenSort::CacheRead => rows.sort_by_key(|a| std::cmp::Reverse(a.dims.cache_read)),
        TokenSort::Recent => rows.sort_by_key(|a| std::cmp::Reverse(a.recent_epoch)),
    }
}

#[cfg(test)]
mod tests {
    use crate::main_window::tab_tokens::TokensTabState;
    use crate::state::fixture_m3_view_state;
    use crate::state_m3::{TokenRange, TokenSort};

    #[test]
    fn tokens_filter_sort_session_reset_and_csv_export_work() {
        let state = fixture_m3_view_state(true);
        let mut ts = TokensTabState::default();
        let all = state
            .m3
            .as_ref()
            .map(|m| m.token_stats.models.as_slice())
            .unwrap_or(&[]);
        assert_eq!(ts.filtered_models(all).len(), 4);
        ts.source_id = "proxy".to_string();
        assert_eq!(ts.filtered_models(all).len(), 1);
        ts.source_id = "all".to_string();
        ts.sort = TokenSort::CacheRead;
        let sorted = ts.filtered_models(all);
        assert!(sorted[0].dims.cache_read >= sorted[1].dims.cache_read);
        ts.range = TokenRange::Session;
        ts.session_baseline = all.iter().map(|m| (m.model_key.clone(), m.dims)).collect();
        assert!(ts.summary_text(&state).contains("总计 0"));
        let csv = ts.export_csv(&state);
        assert!(csv.starts_with('\u{FEFF}'));
        assert!(csv.contains("claude-opus-4-6"));
    }
}
