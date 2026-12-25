#![forbid(unsafe_code)]

//! Expanded Dynamic Island 3-category Token strip (`D-36`, `<= 120 LOC`).
use super::super::TextRow;
use crate::main_window::controls::{estimate_text_width_dp, format_tokens_compact as fk};
use crate::render::{
    canvas::{fill_circle, fill_rounded_rect as frr},
    gradients::fill_h_grad_rrect,
};
use crate::state::ViewState;
use crate::state_m3::TokenDims;
use crate::win32_sys::dwrite::{DWriteEngine as Dw, TextRole as R};
use tiny_skia::{Color as C, PixmapMut};

const CS: [(u8, u8, u8); 3] = [(0x82, 0xC4, 0xFF), (0xFF, 0xCA, 0x6E), (0x68, 0xE3, 0x9A)];
const LB: [&str; 3] = ["输入", "输出", "缓存读"];

/// Mirrors `main_window::tokens_legends::fold_three_dims` (private to `main_window`).
const fn fold_three_dims(d: TokenDims) -> (u64, u64, u64) {
    (
        d.input.saturating_add(d.cache_write),
        d.pure_output.saturating_add(d.reasoning),
        d.cache_read,
    )
}

pub(in crate::surfaces) fn token_strip_height_dp(st: &ViewState, r2: bool) -> f64 {
    let (a, b, c) = fold_three_dims(st.metered.today_dims);
    let sum = a.saturating_add(b).saturating_add(c);
    if !st.metered.enabled && st.metered.today_tokens == 0 && sum == 0 && !r2 {
        return 0.0;
    }
    24.0 + if sum > 0 { 6.0 } else { 0.0 } + if r2 { 20.0 } else { 0.0 }
}

fn meas(dw: Option<&Dw>, t: &str, r: R, sz: f32, s: f32) -> f32 {
    dw.and_then(|d| d.measure_text_width_dp(t, r, sz, 200.0, 16.0, s))
        .unwrap_or_else(|| estimate_text_width_dp(t, sz))
}

/// Draw Row 1 (`今日` + `输入 / 输出 / 缓存读` + `3dp` bar + divider); `g = [x, y, w, pf, s]`.
pub(in crate::surfaces) fn draw_token_strip_row1(
    v: &mut PixmapMut<'_>,
    tx: &mut Vec<TextRow>,
    dw: Option<&Dw>,
    st: &ViewState,
    g: [f32; 5],
    r2: bool,
) -> f32 {
    let [x, y, w, pf, s] = g;
    let (a, b, c) = fold_three_dims(st.metered.today_dims);
    let (vs, sum) = ([a, b, c], a.saturating_add(b).saturating_add(c));
    let total = st.metered.today_tokens.max(sum);
    let mut ny = y + 24.0;
    if total == 0 {
        let empty = "今日暂无 Token 用量".into();
        tx.push((empty, x, y + 5.0, w, R::Body, 10.0, (0xAB, 0xB6, 0xC7)));
    } else {
        let hd = format!("今日 {}", fk(total));
        let hw = meas(dw, &hd, R::NumericBold, 11.0, s) + 4.0;
        tx.push((hd, x, y + 4.0, hw, R::NumericBold, 11.0, (0xF8, 0xFA, 0xFC)));
        if sum > 0 {
            let ls = [0, 1, 2].map(|i| format!("{} {}", LB[i], fk(vs[i])));
            let ws = [0, 1, 2].map(|i| meas(dw, &ls[i], R::Numeric, 10.0, s) + 2.0);
            let rem = w - hw - 6.0;
            let n = if ws[0] + ws[1] + ws[2] + 36.0 <= rem {
                3
            } else if ws[0] + ws[1] + 22.0 <= rem {
                2
            } else {
                0
            };
            let mut sx = x + w;
            for i in (0..n).rev() {
                sx -= ws[i];
                tx.push((ls[i].clone(), sx, y + 5.0, ws[i], R::Numeric, 10.0, CS[i]));
                let cc = C::from_rgba8(CS[i].0, CS[i].1, CS[i].2, 255);
                fill_circle(v, pf + (sx - 4.5) * s, pf + (y + 11.5) * s, 2.5 * s, cc);
                sx -= 14.0;
            }
            let (by, bh, mut bx) = (pf + (y + 21.0) * s, 3.0 * s, pf + x * s);
            let trk = C::from_rgba8(0x1B, 0x20, 0x2C, 255);
            frr(v, bx, by, w * s, bh, 1.5 * s, trk);
            for (i, &k) in vs.iter().enumerate() {
                let sw = if i == 2 {
                    (pf + (x + w) * s - bx).max(0.0)
                } else {
                    w * s * (k as f32 / sum as f32)
                };
                if k > 0 && sw > 0.5 {
                    let dw = sw.max(2.0 * s).min((pf + (x + w) * s - bx).max(0.0));
                    let cc = C::from_rgba8(CS[i].0, CS[i].1, CS[i].2, 255);
                    frr(v, bx, by, dw, bh, 1.5 * s, cc);
                    bx += sw;
                }
            }
            ny = y + 30.0;
        }
    }
    if r2 {
        let (h, dx, dy) = (w * 0.5 * s, pf + x * s, pf + (ny - 1.0) * s);
        let z = C::from_rgba8(255, 255, 255, 0);
        let m = C::from_rgba8(255, 255, 255, 24);
        fill_h_grad_rrect(v, [dx, dy, h, 1.0, 0.0], z, m);
        fill_h_grad_rrect(v, [dx + h, dy, h, 1.0, 0.0], m, z);
    }
    ny + 10.0
}
