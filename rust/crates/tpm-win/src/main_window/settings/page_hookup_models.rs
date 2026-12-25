#![forbid(unsafe_code)]

//! Inline live model catalog dropdown, 3-state source badge, out-of-allowlist amber warning,
//! MiMo `D-HM-3` read-only notice, and Bailian/Volcengine inference-key reuse toggle.

use tiny_skia::PixmapMut;
use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::presentation::brand::{format_model_display_name, model_brand_icon_id};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{fit_dp, push_text, HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_checkbox, BadgeTone,
};
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

const PRIMARY_VISIBLE_MODELS: usize = 8;
const ROW_H_DP: f32 = 28.0;

pub(super) fn is_current_model_out_of_allowlist(st: &SettingsState) -> bool {
    if st.hookup_source_kind != "plan" {
        return false;
    }
    let m = st.hookup_model.trim();
    if m.is_empty() || st.hookup_catalog_models.is_empty() {
        return false;
    }
    if st.hookup_provider == "volcengine" && m.eq_ignore_ascii_case("ark-code-latest") {
        return false;
    }
    !st.hookup_catalog_models
        .iter()
        .any(|entry| entry.id.eq_ignore_ascii_case(m))
}

fn filtered_models(st: &SettingsState) -> Vec<&CatalogModelEntry> {
    let q = st.hookup_model.trim();
    if q.is_empty()
        || st
            .hookup_catalog_models
            .iter()
            .any(|m| m.id.eq_ignore_ascii_case(q))
    {
        return st.hookup_catalog_models.iter().collect();
    }
    let ql = q.to_ascii_lowercase();
    st.hookup_catalog_models
        .iter()
        .filter(|m| {
            m.id.to_ascii_lowercase().contains(&ql) || m.label.to_ascii_lowercase().contains(&ql)
        })
        .collect()
}

pub(super) fn catalog_meta_height(st: &SettingsState) -> f32 {
    let mut h = 24.0; // source badge row
    if is_current_model_out_of_allowlist(st) {
        h += 22.0;
    }
    let prog = st.dropdown_progress();
    if prog > 0.01 {
        let count = filtered_models(st).len();
        let full_h = if count == 0 {
            34.0
        } else {
            let has_overflow = count > PRIMARY_VISIBLE_MODELS;
            let show_n = if st.hookup_mixed_models_expanded {
                count.min(20)
            } else {
                count.min(PRIMARY_VISIBLE_MODELS)
            };
            let mut inner = 8.0 + show_n as f32 * ROW_H_DP;
            if has_overflow {
                inner += 26.0;
                if st.hookup_mixed_models_expanded {
                    inner += 24.0;
                }
            }
            inner
        };
        h += full_h * prog + 6.0;
    }
    h
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_catalog_meta_and_dropdown(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    ix: f32,
    mut y: f32,
    iw: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let start_y = y;

    // Pure-Chinese 3-state source badge (`实时查询` / `已缓存` / `内置目录回退`).
    let (badge, tone) = match st.hookup_models_source {
        ModelListSource::LiveOnline => (
            ModelListSource::LiveOnline.badge_label(),
            BadgeTone::Success,
        ),
        ModelListSource::LocalCache => (ModelListSource::LocalCache.badge_label(), BadgeTone::Info),
        ModelListSource::StaticFallback | ModelListSource::Empty => (
            ModelListSource::StaticFallback.badge_label(),
            BadgeTone::Warning,
        ),
    };
    let bw = draw_badge_pill(pm, texts, ix, y, badge, tone, scale, palette);
    let mut hx = ix + bw + 8.0;
    let total = st.hookup_catalog_models.len();
    if total > 0 {
        let count_lbl = if st.hookup_models_cache_stale {
            format!("共 {total} 个模型 · 缓存已超 24 小时，建议手动刷新")
        } else {
            format!("共 {total} 个可选模型")
        };
        push_text(
            texts,
            fit_dp(&count_lbl, (iw - (hx - ix)).max(60.0), 10.5),
            hx,
            y + 3.0,
            (iw - (hx - ix)).max(60.0),
            15.0,
            TextRole::Body,
            10.5,
            if st.hookup_models_cache_stale {
                palette.status_warning_text
            } else {
                palette.muted
            },
        );
        hx += 100.0;
    }
    let _ = hx;
    y += 24.0;

    if is_current_model_out_of_allowlist(st) {
        let warn = "不在当前目录";
        let ww = badge_pill_width(warn);
        draw_badge_pill(pm, texts, ix, y, warn, BadgeTone::Warning, scale, palette);
        push_text(
            texts,
            fit_dp(
                "自定义模型将在确认卡进行二次风险确认",
                (iw - ww - 8.0).max(80.0),
                10.5,
            ),
            ix + ww + 8.0,
            y + 3.0,
            (iw - ww - 8.0).max(80.0),
            14.0,
            TextRole::Body,
            10.5,
            palette.status_warning_text,
        );
        y += 22.0;
    }

    let prog = st.dropdown_progress();
    if prog > 0.01 {
        let matches = filtered_models(st);
        let has_overflow = matches.len() > PRIMARY_VISIBLE_MODELS;
        let show_n = if st.hookup_mixed_models_expanded {
            matches.len().min(20)
        } else {
            matches.len().min(PRIMARY_VISIBLE_MODELS)
        };
        let target_h = if matches.is_empty() {
            34.0
        } else {
            let mut inner = 8.0 + show_n as f32 * ROW_H_DP;
            if has_overflow {
                inner += 26.0;
                if st.hookup_mixed_models_expanded {
                    inner += 24.0;
                }
            }
            inner
        };
        let vis_h = (target_h * prog).max(8.0);
        fill_rounded_rect(
            pm,
            ix * scale,
            y * scale,
            iw * scale,
            vis_h * scale,
            8.0 * scale,
            hex_color(palette.card, 255),
        );
        stroke_rounded_rect(
            pm,
            ix * scale,
            y * scale,
            iw * scale,
            vis_h * scale,
            8.0 * scale,
            1.0,
            hex_color(palette.border, 255),
        );
        if prog > 0.55 {
            if matches.is_empty() {
                push_text(
                    texts,
                    "无匹配模型，可直接保留手动输入 ID",
                    ix + 10.0,
                    y + 9.0,
                    iw - 20.0,
                    16.0,
                    TextRole::Body,
                    11.0,
                    palette.muted,
                );
            } else {
                let mut ry = y + 4.0;
                if has_overflow && st.hookup_mixed_models_expanded {
                    fill_rounded_rect(
                        pm,
                        (ix + 6.0) * scale,
                        ry * scale,
                        (iw - 12.0) * scale,
                        20.0 * scale,
                        5.0 * scale,
                        hex_color(palette.status_warning_tint, 255),
                    );
                    push_text(
                        texts,
                        fit_dp(
                            "混排或扩展模型可能受套餐档位限制，请以官方控制台为准",
                            iw - 24.0,
                            10.0,
                        ),
                        ix + 12.0,
                        ry + 3.0,
                        iw - 24.0,
                        14.0,
                        TextRole::Body,
                        10.0,
                        palette.status_warning_text,
                    );
                    ry += 24.0;
                }
                let mult_col_w = if matches.iter().take(show_n).any(|m| m.multiplier.is_some()) {
                    64.0
                } else {
                    8.0
                };
                for m in matches.iter().take(show_n) {
                    let selected = st.hookup_model.trim().eq_ignore_ascii_case(&m.id);
                    if selected {
                        fill_rounded_rect(
                            pm,
                            (ix + 4.0) * scale,
                            ry * scale,
                            (iw - 8.0) * scale,
                            (ROW_H_DP - 2.0) * scale,
                            6.0 * scale,
                            hex_color(palette.info_surface, 255),
                        );
                    }
                    let mut tx = ix + 10.0;
                    if let Some(pool) = icons {
                        if let Some(bid) = model_brand_icon_id(&m.id) {
                            draw_resolved_icon_dp(
                                pm,
                                pool,
                                IconRef::resolve(bid),
                                tx,
                                ry + 6.0,
                                14.0,
                                scale,
                                is_dark,
                            );
                            tx += 20.0;
                        }
                    }
                    if let Some(mult) = m.multiplier {
                        let m_txt = format!("{mult:.2}x");
                        let mw = badge_pill_width(&m_txt).min(58.0);
                        draw_badge_pill(
                            pm,
                            texts,
                            ix + iw - mw - 8.0,
                            ry + 3.0,
                            &m_txt,
                            BadgeTone::Info,
                            scale,
                            palette,
                        );
                    }
                    let mult_w = mult_col_w;
                    let display = format_model_display_name(&m.id);
                    let avail = (ix + iw - mult_w - tx).max(60.0);
                    let name_w = (avail * 0.56).max(48.0);
                    push_text(
                        texts,
                        fit_dp(&display, name_w, 11.0),
                        tx,
                        ry + 6.0,
                        name_w,
                        16.0,
                        if selected {
                            TextRole::BodyBold
                        } else {
                            TextRole::Body
                        },
                        11.0,
                        palette.text,
                    );
                    let id_x = tx + name_w + 6.0;
                    let id_w = (ix + iw - mult_w - id_x).max(36.0);
                    let display_id = m.id.replace('_', "-");
                    push_text(
                        texts,
                        fit_dp(&display_id, id_w, 10.0),
                        id_x,
                        ry + 7.0,
                        id_w,
                        14.0,
                        TextRole::Numeric,
                        10.0,
                        palette.muted,
                    );
                    hits.push(HitRegion {
                        x: ix + 4.0,
                        y: ry,
                        w: iw - 8.0,
                        h: ROW_H_DP,
                        action: HitAction::SettingsSelectHookupModel(m.id.clone()),
                        tooltip: None,
                    });
                    ry += ROW_H_DP;
                }
                if has_overflow {
                    let toggle_lbl = if st.hookup_mixed_models_expanded {
                        "收起混排与扩展模型".to_string()
                    } else {
                        format!(
                            "展开其余 {} 个混排/扩展模型",
                            matches.len() - PRIMARY_VISIBLE_MODELS
                        )
                    };
                    push_text(
                        texts,
                        toggle_lbl,
                        ix + 12.0,
                        ry + 5.0,
                        iw - 24.0,
                        16.0,
                        TextRole::BodyBold,
                        10.5,
                        palette.accent_link,
                    );
                    hits.push(HitRegion {
                        x: ix + 4.0,
                        y: ry,
                        w: iw - 8.0,
                        h: 24.0,
                        action: HitAction::SettingsToggleHookupMixedModels,
                        tooltip: None,
                    });
                }
            }
        }
        y += vis_h + 6.0;
    }

    y - start_y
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
    is_mimo: bool,
    is_proxy: bool,
    scale: f32,
    palette: &SemanticPalette,
) {
    if is_mimo && !is_proxy {
        // D-HM-3: read-only single-use Vault key for /v1/models ONLY; never reused for write or EDIT_HOOK_KEY.
        push_text(
            texts,
            fit_dp(
                "刷新目录单次只读 MiMo 套餐密钥（限 3 个官方域名），不回填输入框且不用于写入。",
                (iw - 64.0).max(120.0),
                10.5,
            ),
            ix + 64.0,
            y + 78.0,
            (iw - 64.0).max(120.0),
            16.0,
            TextRole::Body,
            10.5,
            palette.muted,
        );
    } else if is_mimo && is_proxy {
        push_text(
            texts,
            "按量本地代理模式不使用 MiMo 套餐密钥。",
            ix + 64.0,
            y + 78.0,
            (iw - 64.0).max(120.0),
            16.0,
            TextRole::Body,
            10.5,
            palette.muted,
        );
    } else if st.hookup_source_kind == "plan"
        && matches!(st.hookup_provider.as_str(), "volcengine" | "bailian")
    {
        draw_checkbox(
            pm,
            texts,
            hits,
            ix + 64.0,
            y + 72.0,
            (iw - 64.0).max(160.0),
            "写入时安全保存推理密钥至凭据库供本账号复用（留空可瞬时读取）",
            st.hookup_save_inference_key,
            HitAction::SettingsToggleHookupSaveInferenceKey,
            scale,
            palette,
        );
    }
}
