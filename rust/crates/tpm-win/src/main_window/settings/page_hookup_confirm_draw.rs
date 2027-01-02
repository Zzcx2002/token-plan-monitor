#![forbid(unsafe_code)]

//! Drawing primitives for `page_hookup_confirm.rs` (keeps both modules well under `600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    fit_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;

const fn is_cjk_no_line_start(ch: char) -> bool {
    matches!(
        ch,
        '，' | '。' | '；' | '：' | '、' | '）' | '】' | '》' | '”' | '’'
    )
}

const fn is_ascii_token_char(ch: char) -> bool {
    ch.is_ascii_alphanumeric() || matches!(ch, '/' | '-' | '.')
}

fn rebalance_zh_orphan(lines: &mut [String]) {
    if lines.len() < 2 {
        return;
    }
    let last_idx = lines.len() - 1;
    let prev_idx = last_idx - 1;
    let mut prev: Vec<char> = lines[prev_idx].chars().collect();
    let mut last: Vec<char> = lines[last_idx].chars().collect();
    while last.len() <= 3 && prev.len() >= 6 {
        let Some(ch) = prev.pop() else { break };
        last.insert(0, ch);
        if is_cjk_no_line_start(ch) && prev.len() >= 4 {
            if let Some(ch2) = prev.pop() {
                last.insert(0, ch2);
            }
        }
    }
    while prev.len() >= 4
        && prev.last().is_some_and(|&c| is_ascii_token_char(c))
        && last.first().is_some_and(|&c| is_ascii_token_char(c))
    {
        let Some(ch) = prev.pop() else { break };
        last.insert(0, ch);
    }
    lines[prev_idx] = prev.into_iter().collect();
    lines[last_idx] = last.into_iter().collect();
}

#[inline(never)]
pub(super) fn wrap_zh_lines(text: &str, max_chars: usize) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    if chars.is_empty() {
        return Vec::new();
    }
    let limit = max_chars.max(1);
    let mut lines = Vec::new();
    let mut start = 0usize;
    while start < chars.len() {
        let mut end = (start + limit).min(chars.len());
        if end < chars.len() && is_cjk_no_line_start(chars[end]) {
            let mut back = end;
            while back > start + 1 && is_cjk_no_line_start(chars[back]) {
                back -= 1;
            }
            if !is_cjk_no_line_start(chars[back]) {
                end = back;
            }
        }
        lines.push(chars[start..end].iter().collect());
        start = end;
    }
    rebalance_zh_orphan(&mut lines);
    lines
}

#[inline(never)]
pub(crate) fn wrap_zh_lines_dp(text: &str, max_w_dp: f32, font_dp: f32) -> Vec<String> {
    use crate::main_window::controls::estimate_text_width_dp;
    let chars: Vec<char> = text.chars().collect();
    if chars.is_empty() {
        return Vec::new();
    }
    let limit_w = max_w_dp.max(font_dp * 4.0);
    let mut lines = Vec::new();
    let mut start = 0usize;
    while start < chars.len() {
        let mut end = start + 1;
        while end < chars.len() {
            let candidate: String = chars[start..=end].iter().collect();
            if estimate_text_width_dp(&candidate, font_dp) > limit_w {
                break;
            }
            end += 1;
        }
        if end < chars.len() && is_cjk_no_line_start(chars[end]) {
            let mut back = end;
            while back > start + 1 && is_cjk_no_line_start(chars[back]) {
                back -= 1;
            }
            if !is_cjk_no_line_start(chars[back]) {
                end = back;
            }
        }
        if end < chars.len()
            && is_ascii_token_char(chars[end])
            && is_ascii_token_char(chars[end - 1])
        {
            let mut back = end;
            while back > start && is_ascii_token_char(chars[back - 1]) {
                back -= 1;
            }
            if back > start {
                end = back;
            }
        }
        lines.push(chars[start..end].iter().collect());
        start = end;
    }
    rebalance_zh_orphan(&mut lines);
    lines
}

#[inline(never)]
pub(super) fn alert_strip_height(w: f32, msg: &str) -> f32 {
    let chars_per_line = ((w - 24.0) / 11.0).floor().max(18.0) as usize;
    let lines = wrap_zh_lines(msg, chars_per_line);
    14.0 + lines.len() as f32 * 15.0
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_alert_strip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    msg: &str,
    is_red: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let chars_per_line = ((w - 24.0) / 11.0).floor().max(18.0) as usize;
    let lines = wrap_zh_lines(msg, chars_per_line);
    let h = alert_strip_height(w, msg);
    let (bg, border, fg) = if is_red {
        (
            palette.danger_bg,
            palette.danger_border,
            palette.danger_text,
        )
    } else {
        (
            palette.status_warning_tint,
            palette.warning,
            palette.status_warning_text,
        )
    };
    let _ = border;
    let soft = crate::render::surface_tokens::SoftMainTokens::resolve(palette.name == "dark");
    let border_col = if is_red {
        crate::render::surface_tokens::rgba_color(soft.error_border)
    } else {
        crate::render::surface_tokens::rgba_color(soft.warning_border)
    };
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        1.0,
        border_col,
    );
    for (i, line) in lines.iter().enumerate() {
        push_text(
            texts,
            line.clone(),
            x + 12.0,
            y + 7.0 + i as f32 * 15.0,
            w - 24.0,
            15.0,
            TextRole::BodyBold,
            11.0,
            fg,
        );
    }
    h
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_kv_row(
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    key: &str,
    value: &str,
    val_role: TextRole,
    val_color: &str,
    palette: &SemanticPalette,
) -> f32 {
    push_text(
        texts,
        key,
        x,
        y,
        78.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let vw = (w - 82.0).max(80.0);
    let text = if value.starts_with("http://") || value.starts_with("https://") {
        value.to_string()
    } else {
        fit_dp(value, vw, 11.0)
    };
    push_text(
        texts,
        text,
        x + 82.0,
        y,
        vw,
        16.0,
        val_role,
        11.0,
        val_color,
    );
    22.0
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_cancel_button(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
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
        8.0 * scale,
        hex_color(palette.sec_btn_bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        1.0,
        hex_color(palette.sec_btn_border, 255),
    );
    push_text_centered(
        texts,
        "取消",
        x + 4.0,
        y + 7.0,
        w - 8.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        palette.text,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action: HitAction::SettingsCancelHookupConfirm,
        tooltip: None,
    });
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_disabled_confirm_btn(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    label: &str,
    scale: f32,
    palette: &SemanticPalette,
) {
    let (bg_hex, fg) = crate::render::palette_presets::resolve_disabled_primary_btn_colors(
        palette.name == "dark",
        crate::render::palette_presets::active_frame_palette(),
    );
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(bg_hex, 255),
    );
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            8.0 * scale,
            1.0,
            hex_color(palette.border, 255),
        );
    }
    push_text_centered(
        texts,
        label,
        x + 4.0,
        y + 7.0,
        w - 8.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
}

#[cfg(test)]
mod tests {
    use super::{is_cjk_no_line_start, wrap_zh_lines};
    use tpm_core::hookup::matrix::GENERAL_INTERACTIVE_NOTICE;

    #[test]
    fn wrap_zh_lines_general_interactive_notice_all_widths() {
        for max_chars in 22..=70 {
            let lines = wrap_zh_lines(GENERAL_INTERACTIVE_NOTICE, max_chars);
            assert!(!lines.is_empty(), "empty lines for max_chars={max_chars}");
            for line in &lines {
                assert!(
                    line.chars().count() <= max_chars,
                    "line exceeds {max_chars} chars: {line:?}"
                );
                if let Some(first) = line.chars().next() {
                    assert!(
                        !is_cjk_no_line_start(first),
                        "forbidden line start {first:?} for max_chars={max_chars}: {lines:?}"
                    );
                }
            }
            assert_eq!(lines.concat(), GENERAL_INTERACTIVE_NOTICE);
        }
    }

    #[test]
    fn wrap_zh_lines_consecutive_closing_punctuation() {
        let sample = "配置文件（不经中转代理、不修改客户端标识）；请仅限本人交互式编程使用";
        let chars: Vec<char> = sample.chars().collect();
        assert_eq!(chars[20], '）');
        assert_eq!(chars[21], '；');
        for max_chars in 6..=32 {
            let lines = wrap_zh_lines(sample, max_chars);
            for line in &lines {
                assert!(
                    line.chars().count() <= max_chars,
                    "line exceeds {max_chars} chars: {line:?}"
                );
                if let Some(first) = line.chars().next() {
                    assert!(
                        !is_cjk_no_line_start(first),
                        "forbidden line start {first:?} for max_chars={max_chars}: {lines:?}"
                    );
                }
            }
            assert_eq!(lines.concat(), sample);
        }
    }

    #[test]
    fn wrap_zh_lines_edge_inputs_no_panic_no_dropped_chars() {
        for max_chars in [0, 1, 2, 22] {
            assert!(wrap_zh_lines("", max_chars).is_empty());
        }
        for sample in ["，，，", "标识）；请", "AB，C"] {
            for max_chars in [0, 1, 2] {
                let lines = wrap_zh_lines(sample, max_chars);
                assert_eq!(lines.concat(), sample);
                if max_chars >= 1 {
                    for line in &lines {
                        let count = line.chars().count();
                        assert!((1..=max_chars).contains(&count));
                    }
                }
            }
        }
        assert_eq!(wrap_zh_lines("AB，C", 2), vec!["A", "B，", "C"]);
        assert_eq!(wrap_zh_lines("，，，", 2), vec!["，，", "，"]);
    }
}
