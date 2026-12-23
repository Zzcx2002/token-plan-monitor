#![forbid(unsafe_code)]

//! Desktop Floating Card (ordinary opaque `HWND` + `WS_CLIPCHILDREN` + Win11 `DWMWCP_ROUND`
//! + `BitBlt(SRCCOPY)`). Zero `WS_EX_LAYERED` / zero `SetWindowRgn`.

use tpm_core::presentation::{
    chrome_button_size, resolve_palette, CARD_DEFAULT_HEIGHT, CARD_DEFAULT_WIDTH, CARD_MIN_HEIGHT,
    CARD_MIN_WIDTH,
};

use super::card_render::{draw_card_body, TextRow};
use super::{
    clamp_to_work_area, dp_to_px, fill_active_rect, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking,
};
use crate::render::canvas::{draw_titlebar_controls, fill_circle, fill_rounded_rect, ControlState};
use crate::state::{CardTabMode, ViewState};
use crate::win32_sys::dwrite::{TextDrawItem, TextRole};
use crate::win32_sys::window::{Win32Window, WindowSpec};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardHitAction {
    None,
    Close,
    ThemeToggle,
    ModePlans,
    ModeMetered,
    ToggleStyle,
    AgentFooter,
}

/// Single shared header/pill/footer geometry source used by both `hit_test` and `render_inner`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CardChromeLayout {
    pub pill_x: f64,
    pub pill_y: f64,
    pub pill_w: f64,
    pub pill_h: f64,
    pub style_x: f64,
    pub style_w: f64,
    pub theme_left: f64,
    pub theme_right: f64,
    pub close_left: f64,
    pub close_right: f64,
    pub close_top: f64,
    pub close_bottom: f64,
    pub footer_top: f64,
}

pub(crate) fn card_chrome_layout(w_dp: f64, h_dp: f64, scale: f64) -> CardChromeLayout {
    let m = chrome_button_size(w_dp);
    let btn_w = m.width_dp as f64;
    let btn_h = m.height_dp as f64;
    let lip = m.edge_lip_px as f64 / scale.max(0.5);
    let pill_w = if w_dp <= 336.0 { 64.0 } else { 74.0 };
    let pill_x = 28.0;
    let style_x = pill_x + pill_w + 6.0;
    let theme_right = w_dp - btn_w * 3.0;
    CardChromeLayout {
        pill_x,
        pill_y: 6.0,
        pill_w,
        pill_h: 20.0,
        style_x,
        style_w: 24.0,
        theme_left: theme_right - 30.0,
        theme_right,
        close_left: w_dp - btn_w,
        close_right: w_dp - lip,
        close_top: lip,
        close_bottom: btn_h,
        footer_top: (h_dp - 24.0).max(34.0),
    }
}

pub struct DesktopCardSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    width_dp: f64,
    height_dp: f64,
    scale: f64,
    is_dark: bool,
    topmost: bool,
    hovered_close: bool,
    pressed_close: bool,
    hovered_theme: bool,
}

impl DesktopCardSurface {
    pub fn new(
        x: i32,
        y: i32,
        width_dp: u32,
        height_dp: u32,
        is_dark: bool,
        topmost: bool,
    ) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let w = width_dp.max(CARD_MIN_WIDTH as u32) as f64;
        let h = height_dp.max(CARD_MIN_HEIGHT as u32) as f64;
        let win = Win32Window::create(&WindowSpec {
            title: "Token Plan Monitor Card",
            x,
            y,
            width: w as i32,
            height: h as i32,
            layered: false,
            tool_window: true,
            resizable: true,
            is_dark,
            surface_rgb: hex_rgb(pal.surface),
            border_rgb: hex_rgb(pal.border),
            small_round: false,
        })?;
        win.set_topmost(topmost);
        let scale = win.dpi_scale();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            width_dp: w,
            height_dp: h,
            scale,
            is_dark,
            topmost,
            hovered_close: false,
            pressed_close: false,
            hovered_theme: false,
        })
    }

    pub const fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    pub fn rect(&self) -> (i32, i32, i32, i32) {
        self.win.get_rect()
    }

    pub fn move_to(&self, x: i32, y: i32) {
        let (l, t, r, b) = self.win.get_rect();
        let w = (r - l).max(1);
        let h = (b - t).max(1);
        self.win.set_position(x, y, w, h);
    }

    pub fn sync_size_from_window(&mut self) -> (u32, u32) {
        let (l, t, r, b) = self.win.get_rect();
        let scale = self.scale.max(0.5);
        self.width_dp = ((r - l).max(1) as f64 / scale).max(CARD_MIN_WIDTH as f64);
        self.height_dp = ((b - t).max(1) as f64 / scale).max(CARD_MIN_HEIGHT as f64);
        (self.width_dp.round() as u32, self.height_dp.round() as u32)
    }

    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.visible = true;
        self.win.show_no_activate();
        self.render(state, renderer)
    }

    /// Hide desktop card and release backing `DibSurface`/`Pixmap` buffers immediately.
    pub fn hide(&mut self) {
        if self.visible {
            self.win.hide();
            self.visible = false;
        }
        self.backing.release();
    }

    pub fn set_topmost(&mut self, topmost: bool) {
        self.topmost = topmost;
        self.win.set_topmost(topmost);
    }

    pub fn sync_theme(&mut self, is_dark: bool) {
        if self.is_dark == is_dark {
            return;
        }
        self.is_dark = is_dark;
        let pal = resolve_palette(is_dark);
        self.win.set_surface_rgb(hex_rgb(pal.surface));
        self.win.update_chrome(is_dark, hex_rgb(pal.border), false);
    }

    pub fn resize_px(
        &mut self,
        w_px: u32,
        h_px: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<f64, String> {
        let w = w_px.max(1);
        let h = h_px.max(1);
        let scale = self.scale.max(0.5);
        self.width_dp = w as f64 / scale;
        self.height_dp = h as f64 / scale;
        self.win.resize(w as i32, h as i32);
        let tp0 = std::time::Instant::now();
        if self.visible {
            self.render_inner(w, h, state, renderer)?;
        }
        Ok(tp0.elapsed().as_secs_f64() * 1000.0)
    }

    pub fn clamp_to_work_area(&self, work: (i32, i32, i32, i32)) {
        let (l, t, r, b) = self.win.get_rect();
        let (w, h) = ((r - l).max(1), (b - t).max(1));
        let (nx, ny) = clamp_to_work_area(l, t, w, h, work, 8);
        if nx != l || ny != t {
            self.win.set_position(nx, ny, w, h);
        }
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = (dpi as f64 / 96.0).max(0.75);
        }
        let w = dp_to_px(self.width_dp, self.scale) as u32;
        let h = dp_to_px(self.height_dp, self.scale) as u32;
        let _ = self.render_inner(w, h, state, renderer);
    }

    pub fn hit_test(&self, x_px: i32, y_px: i32) -> CardHitAction {
        let s = self.scale;
        let x_dp = x_px as f64 / s;
        let y_dp = y_px as f64 / s;
        let g = card_chrome_layout(self.width_dp, self.height_dp, s);
        if (g.close_top..=g.close_bottom).contains(&y_dp)
            && (g.close_left..=g.close_right).contains(&x_dp)
        {
            return CardHitAction::Close;
        }
        if (2.0..=28.0).contains(&y_dp) && x_dp >= g.theme_left && x_dp < g.theme_right {
            return CardHitAction::ThemeToggle;
        }
        if (g.pill_y..=g.pill_y + g.pill_h).contains(&y_dp) {
            let mid = g.pill_x + g.pill_w * 0.5;
            if x_dp >= g.pill_x && x_dp < mid {
                return CardHitAction::ModePlans;
            }
            if x_dp >= mid && x_dp < g.pill_x + g.pill_w {
                return CardHitAction::ModeMetered;
            }
            if x_dp >= g.style_x && x_dp < g.style_x + g.style_w {
                return CardHitAction::ToggleStyle;
            }
        }
        if y_dp >= g.footer_top {
            return CardHitAction::AgentFooter;
        }
        CardHitAction::None
    }

    pub fn set_hover(&mut self, x_px: i32, y_px: i32) -> bool {
        let hit = self.hit_test(x_px, y_px);
        let nc = hit == CardHitAction::Close;
        let nt = hit == CardHitAction::ThemeToggle;
        let changed = nc != self.hovered_close || nt != self.hovered_theme;
        self.hovered_close = nc;
        self.hovered_theme = nt;
        changed
    }

    #[allow(dead_code)]
    pub fn set_pressed_close(&mut self, pressed: bool) {
        self.pressed_close = pressed;
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        self.sync_theme(state.effective_is_dark());
        self.scale = self.win.dpi_scale();
        let w = dp_to_px(
            self.width_dp.max(CARD_DEFAULT_WIDTH as f64 * 0.8),
            self.scale,
        ) as u32;
        let h = dp_to_px(
            self.height_dp.max(CARD_DEFAULT_HEIGHT as f64 * 0.8),
            self.scale,
        ) as u32;
        self.render_inner(w, h, state, renderer)
    }

    fn render_inner(
        &mut self,
        w: u32,
        h: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let w_dp = w as f64 / self.scale;
        let h_dp = h as f64 / self.scale;

        let (dib, pm) = self.backing.ensure(w, h)?;
        fill_active_rect(pm, w, h, hex_rgb(pal.surface));

        let mut view = pm.as_mut();

        let mut text_items: Vec<TextRow> = Vec::new();
        let text_rgb = hex_rgb(pal.text);

        // Header status dot + mode pill (`套餐` / `按量`).
        let status_hex = match state.worst_quota_tone() {
            "error" => pal.error,
            "warning" => pal.warning,
            _ => pal.success,
        };
        fill_circle(
            &mut view,
            16.0 * s,
            16.0 * s,
            3.5 * s,
            hex_rgba(status_hex, 255),
        );

        let g = card_chrome_layout(w_dp, h_dp, self.scale);
        let pill_w = g.pill_w as f32;
        let pill_x = g.pill_x as f32;
        let pill_y = g.pill_y as f32;
        let pill_h = g.pill_h as f32;
        fill_rounded_rect(
            &mut view,
            pill_x * s,
            pill_y * s,
            pill_w * s,
            pill_h * s,
            10.0 * s,
            hex_rgba(pal.seg_track, 255),
        );
        let thumb_x = if state.card_tab_mode == CardTabMode::Plans {
            pill_x + 2.0
        } else {
            pill_x + pill_w * 0.5
        };
        fill_rounded_rect(
            &mut view,
            thumb_x * s,
            (pill_y + 2.0) * s,
            (pill_w * 0.5 - 2.0) * s,
            (pill_h - 4.0) * s,
            8.0 * s,
            hex_rgba(pal.seg_thumb, 255),
        );
        text_items.push((
            "套餐".to_string(),
            pill_x + 5.0,
            pill_y + 3.0,
            pill_w * 0.5 - 4.0,
            TextRole::Body,
            11.0,
            text_rgb,
        ));
        text_items.push((
            "按量".to_string(),
            pill_x + pill_w * 0.5 + 3.0,
            pill_y + 3.0,
            pill_w * 0.5 - 4.0,
            TextRole::Body,
            11.0,
            text_rgb,
        ));
        // Compact Bar/Ring style toggle chip sharing `g.style_x`/`g.style_w`.
        fill_rounded_rect(
            &mut view,
            g.style_x as f32 * s,
            pill_y * s,
            g.style_w as f32 * s,
            pill_h * s,
            6.0 * s,
            hex_rgba(pal.seg_track, 255),
        );
        let style_glyph = if state.card_style == crate::state::CardStyle::Ring {
            "环"
        } else {
            "条"
        };
        text_items.push((
            style_glyph.to_string(),
            g.style_x as f32 + 6.0,
            pill_y + 3.0,
            g.style_w as f32 - 6.0,
            TextRole::Body,
            10.5,
            text_rgb,
        ));

        // Titlebar controls (`46x32dp` or `<420dp` `38x30dp`, 2px lip, `#C42B1C`/`#B22417` close).
        let close_state = if self.pressed_close {
            ControlState::Pressed
        } else if self.hovered_close {
            ControlState::Hover
        } else {
            ControlState::Normal
        };
        let theme_state = if self.hovered_theme {
            ControlState::Hover
        } else {
            ControlState::Normal
        };
        draw_titlebar_controls(
            &mut view,
            w as f32,
            s,
            pal,
            is_dark,
            close_state,
            theme_state,
        );

        draw_card_body(
            &mut view,
            &mut text_items,
            state,
            renderer,
            pal,
            is_dark,
            w_dp,
            h_dp,
            s,
        );

        dib.copy_from_rgba_premul_strided(pm.data(), pm.width(), w, h);
        if let Some(dw) = renderer.dwrite.as_ref() {
            let draw_list: Vec<TextDrawItem<'_>> = text_items
                .iter()
                .map(|(text, x, y, mw, role, font_px, rgb)| TextDrawItem {
                    text,
                    x: *x,
                    y: *y,
                    max_w: *mw,
                    max_h: 26.0,
                    role: *role,
                    font_px: *font_px,
                    rgb: *rgb,
                })
                .collect();
            let _ = dw.draw_text_cleartype_batch_dpi(dib, &draw_list, s);
        } else {
            for (text, x, y, _, _, font_px, rgb) in &text_items {
                dib.draw_gdi_fallback_text(
                    text,
                    (*x * s) as i32,
                    (*y * s) as i32,
                    (*font_px * s).round() as i32,
                    *rgb,
                    false,
                );
            }
        }
        self.backing.present_opaque(&self.win)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::{fixture_view_state, CardPlanMode, CardStyle};

    #[test]
    fn card_renders_bar_ring_stacked_and_releases_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut card = DesktopCardSurface::new(80, 80, 384, 168, true, true)?;
        let mut state = (*fixture_view_state(true, false)).clone();
        card.show(&state, &renderer)?;
        assert!(card.backing_allocated());
        state.card_style = CardStyle::Ring;
        card.render(&state, &renderer)?;
        state.card_plan_mode = CardPlanMode::Stacked;
        card.render(&state, &renderer)?;
        state.card_tab_mode = CardTabMode::Metered;
        card.render(&state, &renderer)?;
        card.hide();
        assert!(!card.is_visible());
        assert!(!card.backing_allocated());
        // Verify shared chrome geometry at both narrow (<=336dp) and standard (>336dp) widths.
        let narrow = card_chrome_layout(320.0, 140.0, 1.0);
        assert!((narrow.pill_w - 64.0).abs() < f64::EPSILON);
        let wide = card_chrome_layout(400.0, 168.0, 1.0);
        assert!((wide.pill_w - 74.0).abs() < f64::EPSILON);
        let actual = card_chrome_layout(card.width_dp, card.height_dp, card.scale);
        assert_eq!(
            card.hit_test(
                ((actual.style_x + 4.0) * card.scale).round() as i32,
                (14.0 * card.scale).round() as i32
            ),
            CardHitAction::ToggleStyle
        );
        Ok(())
    }
}
