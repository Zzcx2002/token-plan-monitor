#![forbid(unsafe_code)]

//! Token Stats 4 KPI card grid (`>=640dp` 4-col / `<640dp` 2x2) extracted from `tab_tokens.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_inset_group_card, fit_dp, format_tokens_compact, push_text, TextBufItem,
};
use crate::main_window::tokens_charts::draw_cache_hit_ring;
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::TextRole;

fn entry_matches_source(row_source: &str, ui_source: &str) -> bool {
    use tpm_core::metered::readers::{
        ANTIGRAVITY_LOG_ACCOUNT_ID, CLAUDE_LOG_ACCOUNT_ID, CODEX_LOG_ACCOUNT_ID,
        HERMES_LOG_ACCOUNT_ID, MIMOCODE_LOG_ACCOUNT_ID, OPENCLAW_LOG_ACCOUNT_ID,
        OPENCODE_LOG_ACCOUNT_ID,
    };
    if ui_source == "all" || row_source == ui_source {
        return true;
    }
    let rs = row_source.trim().to_ascii_lowercase();
    match ui_source {
        "proxy" => rs.contains("proxy"),
        "official" => rs.contains("official") || rs.contains("bss") || rs.contains("bill"),
        "claude_code" => rs == CLAUDE_LOG_ACCOUNT_ID || rs.contains("claude"),
        "codex" => rs == CODEX_LOG_ACCOUNT_ID || rs.contains("codex"),
        "antigravity" => rs == ANTIGRAVITY_LOG_ACCOUNT_ID || rs.contains("antigravity"),
        "mimo_code" => rs == MIMOCODE_LOG_ACCOUNT_ID || rs.contains("mimo"),
        "opencode" => rs == OPENCODE_LOG_ACCOUNT_ID || rs.contains("opencode"),
        "hermes" => rs == HERMES_LOG_ACCOUNT_ID || rs.contains("hermes"),
        "openclaw" => rs == OPENCLAW_LOG_ACCOUNT_ID || rs.contains("openclaw"),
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

#[cfg(test)]
pub(super) fn export_tokens_csv(rows: &[&crate::state_m3::TokenModelRow]) -> String {
    export_tokens_csv_with_baseline(rows, None)
}

pub(super) fn export_tokens_csv_with_baseline(
    rows: &[&crate::state_m3::TokenModelRow],
    baseline: Option<&std::collections::BTreeMap<String, TokenDims>>,
) -> String {
    if rows.is_empty() {
        return String::new();
    }
    let data: Vec<Vec<String>> = rows
        .iter()
        .map(|m| {
            let dims = crate::main_window::tokens_charts::subtract_token_baseline(
                m.dims,
                baseline.and_then(|b| b.get(&m.model_key)),
            );
            let (d_in, d_out, d_cr) = crate::main_window::tokens_legends::fold_three_dims(dims);
            vec![
                m.display_name.clone(),
                m.source_label.clone(),
                m.requests.to_string(),
                d_in.to_string(),
                d_out.to_string(),
                dims.reasoning.to_string(),
                d_cr.to_string(),
                dims.total().to_string(),
            ]
        })
        .collect();
    crate::main_window::controls::format_safe_csv(
        &[
            "模型",
            "来源",
            "请求数",
            "输入",
            "输出",
            "推理",
            "缓存读",
            "总量",
        ],
        &data,
    )
}

pub(super) fn format_tokens_summary(range_label: &str, sum: TokenDims) -> String {
    let (d_in, d_out, d_cr) = crate::main_window::tokens_legends::fold_three_dims(sum);
    format!(
        "Token 统计 ({range_label}) — 总计 {} | 输入 {} | 输出 {}（含推理 {}）| 缓存读 {}（命中 {:.1}%）",
        format_tokens_compact(sum.total()),
        format_tokens_compact(d_in),
        format_tokens_compact(d_out),
        format_tokens_compact(sum.reasoning),
        format_tokens_compact(d_cr),
        sum.cache_hit_rate(),
    )
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn render_token_kpis(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    sum: TokenDims,
    delta: u64,
    origin_x: f32,
    y: f32,
    content_w: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let cols = if content_w >= 640.0 { 4usize } else { 2usize };
    let gap = 8.0_f32;
    let kw = (content_w - gap * (cols as f32 - 1.0)) / cols as f32;
    let kh = 76.0_f32;
    let total_h = 4usize.div_ceil(cols) as f32 * (kh + gap) + 2.0;
    let mut flow = crate::render::layout_kit::VFlow::new(y, body_y - 1.0, viewport_bottom);
    if flow.alloc(total_h, 0.0).is_none() {
        return total_h;
    }
    let (d_in, d_out, d_cr) = crate::main_window::tokens_legends::fold_three_dims(sum);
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
                format_tokens_compact(d_in),
                format_tokens_compact(d_out)
            ),
            format!("含推理 {}", format_tokens_compact(sum.reasoning)),
        ),
        (
            "缓存读",
            format_tokens_compact(d_cr),
            format!("命中率 {:.1}%", sum.cache_hit_rate()),
        ),
        (
            "缓存命中率",
            format!("{:.1}%", sum.cache_hit_rate()),
            if sum.total() > 0 {
                format!("读 {}", format_tokens_compact(d_cr))
            } else {
                "暂无采样".to_string()
            },
        ),
    ];
    for (i, (title, val, sub)) in kpis.iter().enumerate() {
        let kx = origin_x + (i % cols) as f32 * (kw + gap);
        let ky = y + (i / cols) as f32 * (kh + gap);
        draw_inset_group_card(pm, kx, ky, kw, kh, scale, palette);
        push_text(
            texts,
            *title,
            kx + 12.0,
            ky + 12.0,
            kw - 54.0,
            15.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        let vw = if i == 3 { kw - 58.0 } else { kw - 24.0 };
        if let Some((left, right)) = val.split_once(" / ") {
            let mut chosen_dp = None;
            for fdp in [16.0_f32, 14.0, 13.0] {
                if content_w >= 420.0
                    && crate::main_window::controls::estimate_text_width_dp(val, fdp) <= vw
                {
                    chosen_dp = Some(fdp);
                    break;
                }
            }
            if let Some(fdp) = chosen_dp {
                push_text(
                    texts,
                    val.as_str(),
                    kx + 12.0,
                    ky + 29.0,
                    vw,
                    22.0,
                    TextRole::NumericBold,
                    fdp,
                    palette.text,
                );
            } else {
                push_text(
                    texts,
                    left,
                    kx + 12.0,
                    ky + 24.0,
                    vw,
                    14.0,
                    TextRole::NumericBold,
                    12.0,
                    palette.text,
                );
                push_text(
                    texts,
                    right,
                    kx + 12.0,
                    ky + 37.0,
                    vw,
                    14.0,
                    TextRole::NumericBold,
                    12.0,
                    palette.text_secondary,
                );
            }
        } else {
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
        }
        if !sub.is_empty() {
            push_text(
                texts,
                fit_dp(sub, vw, 11.0),
                kx + 12.0,
                ky + 52.0,
                vw,
                14.0,
                TextRole::Numeric,
                11.0,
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
                (ky + 38.0) * scale,
                36.0 * scale,
                4.0 * scale,
                sum.cache_hit_rate(),
                palette,
            );
        }
    }
    total_h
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
            28.0,
            scale,
            "重置会话",
            false,
            crate::main_window::controls::HitAction::ResetTokenSession,
            palette,
        );
    }
    if ts.model_filter.is_some() || ts.source_id != "all" {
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
            28.0,
            scale,
            "返回全部",
            false,
            crate::main_window::controls::HitAction::ClearTokenModelFilter,
            palette,
        );
    }
    y
}

#[cfg(test)]
pub(super) fn sort_token_rows(
    rows: &mut [&crate::state_m3::TokenModelRow],
    sort: crate::state_m3::TokenSort,
) {
    sort_token_rows_with_baseline(rows, sort, None);
}

pub(super) fn sort_token_rows_with_baseline(
    rows: &mut [&crate::state_m3::TokenModelRow],
    sort: crate::state_m3::TokenSort,
    baseline: Option<&std::collections::BTreeMap<String, TokenDims>>,
) {
    use crate::state_m3::TokenSort;
    let eff = |r: &crate::state_m3::TokenModelRow| {
        crate::main_window::tokens_charts::subtract_token_baseline(
            r.dims,
            baseline.and_then(|b| b.get(&r.model_key)),
        )
    };
    tpm_core::small_sort::sort_by(rows, |a, b| {
        let (da, db) = (eff(a), eff(b));
        let primary = match sort {
            TokenSort::Total => db.total().cmp(&da.total()),
            TokenSort::Input => crate::main_window::tokens_legends::fold_three_dims(db)
                .0
                .cmp(&crate::main_window::tokens_legends::fold_three_dims(da).0),
            TokenSort::Output => db.total_output().cmp(&da.total_output()),
            TokenSort::CacheRead => db.cache_read.cmp(&da.cache_read),
            TokenSort::Recent => b.recent_epoch.cmp(&a.recent_epoch),
        };
        primary
            .then_with(|| a.model_key.cmp(&b.model_key))
            .then_with(|| a.source_id.cmp(&b.source_id))
            .then_with(|| a.source_label.cmp(&b.source_label))
            .then_with(|| a.requests.cmp(&b.requests))
    });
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
        assert!(
            csv.contains(",0,0,0,0,0"),
            "session CSV should subtract baseline: {csv}"
        );
        assert!(!csv.contains("缓存写"));
        // P1-7: Session baseline must NOT leak into Today / 7d / 30d / 90d.
        for r in [
            TokenRange::Today,
            TokenRange::Days7,
            TokenRange::Days30,
            TokenRange::Days90,
        ] {
            ts.range = r;
            assert!(
                !ts.summary_text(&state).contains("总计 0"),
                "baseline leaked into {r:?}"
            );
        }
        assert!(super::export_tokens_csv(&[]).is_empty());
        // Verify `TokenSort::Input` sorts by folded `display_in` (`input + cache_write`).
        let a = crate::state_m3::TokenModelRow {
            model_key: "a".to_string(),
            display_name: "A".to_string(),
            brand_id: "claude".to_string(),
            source_id: "claude_code".to_string(),
            source_label: "Claude Code".to_string(),
            requests: 1,
            dims: crate::state_m3::TokenDims {
                input: 100,
                cache_write: 50,
                ..Default::default()
            },
            recent_epoch: 1,
            active_live: false,
        };
        let b = crate::state_m3::TokenModelRow {
            model_key: "b".to_string(),
            dims: crate::state_m3::TokenDims {
                input: 120,
                cache_write: 0,
                ..Default::default()
            },
            ..a.clone()
        };
        let mut pair = [&b, &a];
        super::sort_token_rows(&mut pair, TokenSort::Input);
        assert_eq!(pair[0].model_key, "a");
    }

    #[test]
    fn local_log_sources_attribute_strictly_without_claude_collapse() {
        use super::entry_matches_source;
        let pairs = [
            ("local_claude_log", "claude_code"),
            ("local_codex_log", "codex"),
            ("local_antigravity_log", "antigravity"),
            ("local_mimocode_log", "mimo_code"),
            ("local_opencode_log", "opencode"),
            ("local_hermes_log", "hermes"),
            ("local_openclaw_log", "openclaw"),
        ];
        for (raw, expected_ui) in pairs {
            assert!(
                entry_matches_source(raw, expected_ui),
                "{raw} -> {expected_ui}"
            );
            for (_, other_ui) in pairs {
                if other_ui != expected_ui {
                    assert!(
                        !entry_matches_source(raw, other_ui),
                        "{raw} must not match {other_ui}"
                    );
                }
            }
        }
        assert!(!entry_matches_source("local_log", "claude_code"));
    }
}
