#![forbid(unsafe_code)]

//! Shared Scheme E-Glass (`D-64f`) borderless Liquid Glass App Icon & mono `"T"` tray renderer.
//! Pure `tiny-skia`, zero intermediate `Pixmap` allocation, zero outline strokes, zero radial grad.
//! Mirrors `assets/brand/e_glass/e_glass_{clear_light,deep,mono_on_light,mono_on_dark}_*.svg`.

#[path = "app_icon_paths.rs"]
mod paths;

use paths::{
    Op, MONO_T, M_BOTCORE, M_CAUSTIC, M_DIAG, M_DOME, M_LENS, M_SOFTSHEEN, M_SPEC, M_SQUIRCLE,
    M_T_BODY, M_T_CROWN, M_T_FOOT, M_T_INNER, M_T_STEM, O_CAUSTIC, O_DOME, O_SPEC, O_SQUIRCLE,
    O_T_BODY,
};
use tiny_skia::{
    Color, FillRule, GradientStop, LinearGradient, Paint, Path, PathBuilder, PixmapMut, Point,
    SpreadMode, Transform,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[allow(dead_code)]
pub enum AppIconStatus {
    Ok,
    Warning,
    Error,
    Active,
    Muted,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AppIconVariant {
    ClearLight,
    Deep,
}

struct EGlassPalette {
    base_top: (u8, u8, u8),
    base_bot: (u8, u8, u8),
    dome: ((u8, u8, u8), f32, f32),
    lens: ((u8, u8, u8), f32),
    diag: ((u8, u8, u8), f32),
    caustic: ((u8, u8, u8), f32),
    softsheen: ((u8, u8, u8), f32),
    spec: ((u8, u8, u8), f32, f32),
    botcore: ((u8, u8, u8), f32),
    drop: ((u8, u8, u8), f32, f32),
    tbody_master: ((u8, u8, u8), (u8, u8, u8)),
    tbody_opt16: ((u8, u8, u8), (u8, u8, u8)),
    tinner: ((u8, u8, u8), f32, f32),
    tcrown: ((u8, u8, u8), f32, f32),
    tstem: ((u8, u8, u8), f32),
    tfoot: ((u8, u8, u8), f32),
}

const CLEAR_LIGHT: EGlassPalette = EGlassPalette {
    base_top: (0x20, 0x80, 0xC9),
    base_bot: (0x15, 0x77, 0xB0),
    dome: ((0xD4, 0xF3, 0xFF), 0.13, 0.14),
    lens: ((0xE4, 0xF8, 0xFF), 0.26),
    diag: ((0xA8, 0xEC, 0xFF), 0.12),
    caustic: ((0x88, 0xEE, 0xFF), 0.21),
    softsheen: ((0xFF, 0xFF, 0xFF), 0.18),
    spec: ((0xFF, 0xFF, 0xFF), 0.68, 0.58),
    botcore: ((0xD2, 0xFC, 0xFF), 0.56),
    drop: ((0x07, 0x45, 0x75), 0.10, 0.16),
    tbody_master: ((0xF2, 0xF9, 0xFF), (0xDF, 0xF2, 0xFF)),
    tbody_opt16: ((0xF6, 0xFB, 0xFF), (0xDF, 0xF2, 0xFF)),
    tinner: ((0xA6, 0xDC, 0xFF), 0.30, 0.08),
    tcrown: ((0xFF, 0xFF, 0xFF), 0.94, 0.08),
    tstem: ((0xFF, 0xFF, 0xFF), 0.64),
    tfoot: ((0xFF, 0xFF, 0xFF), 0.72),
};

const DEEP: EGlassPalette = EGlassPalette {
    base_top: (0x15, 0x37, 0x7F),
    base_bot: (0x0C, 0x20, 0x50),
    dome: ((0x4A, 0xAE, 0xFF), 0.62, 0.62),
    lens: ((0x82, 0xD6, 0xFF), 0.24),
    diag: ((0x42, 0xA4, 0xFF), 0.14),
    caustic: ((0x2C, 0xBE, 0xEE), 0.58),
    softsheen: ((0xDC, 0xF6, 0xFF), 0.16),
    spec: ((0xDC, 0xF6, 0xFF), 0.64, 0.58),
    botcore: ((0x7C, 0xEB, 0xFF), 0.52),
    drop: ((0x05, 0x0E, 0x26), 0.22, 0.36),
    tbody_master: ((0xF2, 0xFC, 0xFF), (0x9C, 0xED, 0xFB)),
    tbody_opt16: ((0xF2, 0xFC, 0xFF), (0x9C, 0xED, 0xFB)),
    tinner: ((0x5C, 0xCF, 0xF2), 0.26, 0.06),
    tcrown: ((0xFF, 0xFF, 0xFF), 0.90, 0.06),
    tstem: ((0xFF, 0xFF, 0xFF), 0.54),
    tfoot: ((0xE8, 0xFF, 0xFF), 0.64),
};

fn rgba(rgb: (u8, u8, u8), alpha: f32) -> Color {
    let a = (alpha.clamp(0.0, 1.0) * 255.0).round() as u8;
    Color::from_rgba8(rgb.0, rgb.1, rgb.2, a)
}

fn trace(x0: f32, y0: f32, u: f32, ops: &[Op]) -> Option<Path> {
    let mut pb = PathBuilder::new();
    for op in ops {
        match *op {
            Op::M(x, y) => pb.move_to(x0 + x * u, y0 + y * u),
            Op::L(x, y) => pb.line_to(x0 + x * u, y0 + y * u),
            Op::C(x1, y1, x2, y2, x, y) => pb.cubic_to(
                x0 + x1 * u,
                y0 + y1 * u,
                x0 + x2 * u,
                y0 + y2 * u,
                x0 + x * u,
                y0 + y * u,
            ),
        }
    }
    pb.close();
    pb.finish()
}

fn fill_solid(pm: &mut PixmapMut<'_>, ops: &[Op], x0: f32, y0: f32, u: f32, color: Color) {
    let Some(path) = trace(x0, y0, u, ops) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    pm.fill_path(
        &path,
        &paint,
        FillRule::Winding,
        Transform::identity(),
        None,
    );
}

#[allow(clippy::too_many_arguments)]
fn fill_grad(
    pm: &mut PixmapMut<'_>,
    ops: &[Op],
    x0: f32,
    y0: f32,
    u: f32,
    p: [f32; 4],
    c0: Color,
    c1: Color,
) {
    let Some(path) = trace(x0, y0, u, ops) else {
        return;
    };
    let stops = vec![GradientStop::new(0.0, c0), GradientStop::new(1.0, c1)];
    let Some(shader) = LinearGradient::new(
        Point::from_xy(x0 + p[0] * u, y0 + p[1] * u),
        Point::from_xy(x0 + p[2] * u, y0 + p[3] * u),
        stops,
        SpreadMode::Pad,
        Transform::identity(),
    ) else {
        return;
    };
    let paint = Paint {
        shader,
        anti_alias: true,
        ..Paint::default()
    };
    pm.fill_path(
        &path,
        &paint,
        FillRule::Winding,
        Transform::identity(),
        None,
    );
}

fn draw_master(pm: &mut PixmapMut<'_>, x0: f32, y0: f32, sz: f32, pal: &EGlassPalette) {
    let u = sz / 1024.0;
    let layers: [(&[Op], [f32; 4], Color, Color); 13] = [
        (
            M_SQUIRCLE,
            [0.0, 88.0, 0.0, 936.0],
            rgba(pal.base_top, 1.0),
            rgba(pal.base_bot, 1.0),
        ),
        (
            M_DOME,
            [0.0, 88.0, 0.0, 495.0],
            rgba(pal.dome.0, pal.dome.1),
            rgba(pal.dome.0, 0.0),
        ),
        (
            M_CAUSTIC,
            [0.0, 936.0, 0.0, 695.0],
            rgba(pal.caustic.0, pal.caustic.1),
            rgba(pal.caustic.0, 0.0),
        ),
        (
            M_LENS,
            [0.0, 108.0, 0.0, 435.0],
            rgba(pal.lens.0, pal.lens.1),
            rgba(pal.lens.0, 0.0),
        ),
        (
            M_DIAG,
            [110.0, 110.0, 540.0, 490.0],
            rgba(pal.diag.0, pal.diag.1),
            rgba(pal.diag.0, 0.0),
        ),
        (
            M_SOFTSHEEN,
            [0.0, 112.0, 0.0, 178.0],
            rgba(pal.softsheen.0, pal.softsheen.1),
            rgba(pal.softsheen.0, 0.0),
        ),
        (
            M_SPEC,
            [0.0, 102.0, 0.0, 148.0],
            rgba(pal.spec.0, pal.spec.1),
            rgba(pal.spec.0, 0.0),
        ),
        (
            M_BOTCORE,
            [0.0, 918.0, 0.0, 872.0],
            rgba(pal.botcore.0, pal.botcore.1),
            rgba(pal.botcore.0, 0.0),
        ),
        (
            M_T_BODY,
            [512.0, 289.0, 512.0, 744.0],
            rgba(pal.tbody_master.0, 1.0),
            rgba(pal.tbody_master.1, 1.0),
        ),
        (
            M_T_INNER,
            [512.0, 308.0, 512.0, 726.0],
            rgba(pal.tinner.0, pal.tinner.1),
            rgba(pal.tinner.0, pal.tinner.2),
        ),
        (
            M_T_CROWN,
            [512.0, 300.0, 512.0, 360.0],
            rgba(pal.tcrown.0, pal.tcrown.1),
            rgba(pal.tcrown.0, pal.tcrown.2),
        ),
        (
            M_T_STEM,
            [512.0, 436.0, 512.0, 694.0],
            rgba(pal.tstem.0, pal.tstem.1),
            rgba(pal.tstem.0, 0.0),
        ),
        (
            M_T_FOOT,
            [512.0, 726.0, 512.0, 688.0],
            rgba(pal.tfoot.0, pal.tfoot.1),
            rgba(pal.tfoot.0, 0.0),
        ),
    ];
    for (ops, p, c0, c1) in &layers[..8] {
        fill_grad(pm, ops, x0, y0, u, *p, *c0, *c1);
    }
    fill_solid(
        pm,
        M_T_BODY,
        x0,
        y0 + 22.0 * u,
        u,
        rgba(pal.drop.0, pal.drop.1),
    );
    fill_solid(
        pm,
        M_T_BODY,
        x0,
        y0 + 11.0 * u,
        u,
        rgba(pal.drop.0, pal.drop.2),
    );
    for (ops, p, c0, c1) in &layers[8..] {
        fill_grad(pm, ops, x0, y0, u, *p, *c0, *c1);
    }
}

fn draw_optical_16(pm: &mut PixmapMut<'_>, x0: f32, y0: f32, sz: f32, pal: &EGlassPalette) {
    let u = sz / 16.0;
    let layers: [(&[Op], [f32; 4], Color, Color); 5] = [
        (
            O_SQUIRCLE,
            [0.0, 1.0, 0.0, 15.0],
            rgba(pal.base_top, 1.0),
            rgba(pal.base_bot, 1.0),
        ),
        (
            O_DOME,
            [0.0, 1.0, 0.0, 7.59375],
            rgba(pal.dome.0, pal.dome.2),
            rgba(pal.dome.0, 0.0),
        ),
        (
            O_CAUSTIC,
            [0.0, 15.0, 0.0, 10.59375],
            rgba(pal.caustic.0, pal.caustic.1),
            rgba(pal.caustic.0, 0.0),
        ),
        (
            O_SPEC,
            [0.0, 1.34375, 0.0, 2.59375],
            rgba(pal.spec.0, pal.spec.2),
            rgba(pal.spec.0, 0.0),
        ),
        (
            O_T_BODY,
            [8.0, 3.8125, 8.0, 12.40625],
            rgba(pal.tbody_opt16.0, 1.0),
            rgba(pal.tbody_opt16.1, 1.0),
        ),
    ];
    for (ops, p, c0, c1) in layers {
        fill_grad(pm, ops, x0, y0, u, p, c0, c1);
    }
}

/// Draw Scheme E-Glass App Icon (`ClearLight` or `Deep`) in physical pixels.
#[inline(never)]
pub fn draw_app_icon_variant(
    pm: &mut PixmapMut<'_>,
    x_px: f32,
    y_px: f32,
    size_px: f32,
    variant: AppIconVariant,
) {
    if !(x_px.is_finite() && y_px.is_finite() && size_px.is_finite() && size_px >= 4.0) {
        return;
    }
    let pal = match variant {
        AppIconVariant::ClearLight => &CLEAR_LIGHT,
        AppIconVariant::Deep => &DEEP,
    };
    if size_px <= 26.0 {
        draw_optical_16(pm, x_px, y_px, size_px, pal);
    } else {
        draw_master(pm, x_px, y_px, size_px, pal);
    }
}

/// Draw default Scheme E-Glass `Clear / Light` icon in physical pixels.
#[inline(never)]
pub fn draw_app_icon(
    pm: &mut PixmapMut<'_>,
    x_px: f32,
    y_px: f32,
    size_px: f32,
    _status: AppIconStatus,
) {
    draw_app_icon_variant(pm, x_px, y_px, size_px, AppIconVariant::ClearLight);
}

/// Draw default Scheme E-Glass `Clear / Light` icon in logical `dp` coordinates.
#[inline(never)]
pub fn draw_app_icon_dp(
    pm: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    size_dp: f32,
    scale: f32,
    status: AppIconStatus,
) {
    draw_app_icon(pm, x_dp * scale, y_dp * scale, size_dp * scale, status);
}

/// Draw pure monochrome solid rounded `"T"` silhouette (zero frame, zero dots).
#[inline(never)]
pub fn draw_tray_mono_t(
    pm: &mut PixmapMut<'_>,
    x_px: f32,
    y_px: f32,
    size_px: f32,
    on_dark_surface: bool,
) {
    if !(x_px.is_finite() && y_px.is_finite() && size_px.is_finite() && size_px >= 4.0) {
        return;
    }
    let color = if on_dark_surface {
        Color::from_rgba8(0xF4, 0xF6, 0xFA, 255)
    } else {
        Color::from_rgba8(0x14, 0x16, 0x1B, 255)
    };
    fill_solid(pm, MONO_T, x_px, y_px, size_px / 16.0, color);
}

#[cfg(test)]
#[path = "app_icon_tests.rs"]
mod tests;
