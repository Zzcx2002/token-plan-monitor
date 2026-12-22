#![forbid(unsafe_code)]

//! Token Stats 4 KPI card grid (`>=640dp` 4-col / `<640dp` 2x2) extracted from `tab_tokens.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{fit_dp, format_tokens_compact, push_text, TextBufItem};
use crate::main_window::tokens_charts::draw_cache_hit_ring;
use crate::render::canvas::{draw_card, hex_color};
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::TextRole;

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
            String::new(),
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
