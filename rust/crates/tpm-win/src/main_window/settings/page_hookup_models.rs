#![forbid(unsafe_code)]

//! Clickable fetched-model suggestion chips for Settings Page 5 (`Agent 接入`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::surface_chrome::draw_model_pill_chip;
use crate::main_window::settings::SettingsState;

pub(super) fn fetched_model_chips_height(models: &[String]) -> f32 {
    if models.is_empty() {
        return 0.0;
    }
    let show_n = models.len().min(9);
    let rows = show_n.div_ceil(3) as f32;
    rows * 26.0 + 4.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_fetched_model_chips(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    ix: f32,
    fy: f32,
    iw: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let h = fetched_model_chips_height(&st.hookup_fetched_models);
    if h <= 0.0 {
        return 0.0;
    }
    let chip_w = ((iw - 12.0) / 3.0).max(72.0);
    for (i, m) in st.hookup_fetched_models.iter().take(9).enumerate() {
        let cx = ix + (i % 3) as f32 * (chip_w + 6.0);
        let cy = fy + (i / 3) as f32 * 26.0;
        let short = if m.chars().count() > 18 {
            format!("{}…", m.chars().take(17).collect::<String>())
        } else {
            m.clone()
        };
        draw_model_pill_chip(
            pm,
            texts,
            hits,
            cx,
            cy,
            chip_w,
            22.0,
            &short,
            st.hookup_model == *m,
            HitAction::SettingsSelectHookupModel(m.clone()),
            scale,
            palette,
        );
    }
    h
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_mimo_reuse_controls(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    ix: f32,
    y: f32,
    iw: f32,
    has_mimo_reuse: bool,
    is_mimo: bool,
    is_proxy: bool,
    scale: f32,
    palette: &SemanticPalette,
) {
    use crate::main_window::controls::push_text;
    use crate::main_window::settings::components::draw_checkbox;
    use crate::win32_sys::dwrite::TextRole;
    if has_mimo_reuse {
        draw_checkbox(
            pm,
            texts,
            hits,
            ix + 64.0,
            y + 72.0,
            iw - 64.0,
            "复用套餐页小米 MiMo 监控 Key",
            st.hookup_reuse_mimo_key,
            HitAction::SettingsToggleMimoReuse,
            scale,
            palette,
        );
        let mimo_acc = crate::main_window::settings::apply_hookup::resolve_mimo_plan_account_id(st)
            .and_then(|id| st.plan_accounts.iter().find(|a| a.account_id == id));
        let (hint, hint_col) = if st.hookup_reuse_mimo_key
            && !crate::main_window::settings::security::is_official_mimo_https(&st.hookup_base_url)
        {
            (
                "当前 Base URL 非官方域名，保存时将拒绝复用".to_string(),
                palette.status_warning_text,
            )
        } else if let Some(acc) = mimo_acc {
            let lbl = if acc.label.trim().is_empty() {
                "主账号"
            } else {
                acc.label.trim()
            };
            (format!("将使用：「小米 MiMo · {lbl}」"), palette.muted)
        } else {
            (
                "未检测到可用套餐 Key，请先到套餐页配置".to_string(),
                palette.status_warning_text,
            )
        };
        push_text(
            texts,
            hint,
            ix + 84.0,
            y + 96.0,
            (iw - 84.0).max(120.0),
            16.0,
            TextRole::Body,
            10.5,
            hint_col,
        );
    } else if is_mimo && is_proxy {
        push_text(
            texts,
            "本地代理模式无需复用",
            ix + 64.0,
            y + 78.0,
            (iw - 64.0).max(120.0),
            16.0,
            TextRole::Body,
            10.5,
            palette.muted,
        );
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_readonly_mimo_key_box(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    ix: f32,
    fy: f32,
    iw: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    use crate::main_window::controls::push_text;
    use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
    use crate::win32_sys::dwrite::TextRole;
    push_text(
        texts,
        "推理 API Key",
        ix,
        fy,
        iw,
        16.0,
        TextRole::Body,
        11.5,
        palette.muted,
    );
    fill_rounded_rect(
        pm,
        ix * scale,
        (fy + 18.0) * scale,
        iw * scale,
        29.0 * scale,
        8.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    stroke_rounded_rect(
        pm,
        ix * scale,
        (fy + 18.0) * scale,
        iw * scale,
        29.0 * scale,
        8.0 * scale,
        1.0,
        hex_color(palette.border_subtle, 255),
    );
    push_text(
        texts,
        "已自动复用套餐页 MiMo 监控 Key",
        ix + 10.0,
        fy + 25.0,
        (iw - 20.0).max(80.0),
        16.0,
        TextRole::Body,
        11.5,
        palette.text_tertiary,
    );
    54.0
}
