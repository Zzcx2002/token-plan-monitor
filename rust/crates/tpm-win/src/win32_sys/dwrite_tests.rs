use super::dwrite::*;

#[test]
fn latin_tnum_ranges_split_at_0x2100_boundary() {
    assert_eq!(
        latin_tnum_ranges("5h 剩余 82.4% · 测试"),
        vec![(0, 3), (5, 9)]
    );
    assert_eq!(latin_tnum_ranges("测试"), Vec::<(u32, u32)>::new());
    assert_eq!(latin_tnum_ranges("128…ok"), vec![(0, 6)]);
}

#[test]
fn layout_cache_separates_max_w_and_evicts_lru_bounded() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dw = DWriteEngine::try_new()?;
    let a = dw.create_layout(
        "Token 82%",
        TextRole::Numeric,
        12.0,
        100.0,
        20.0,
        1.0,
        false,
    )?;
    let b = dw.create_layout(
        "Token 82%",
        TextRole::Numeric,
        12.0,
        200.0,
        20.0,
        1.0,
        false,
    )?;
    assert_ne!(
        a.as_ptr(),
        b.as_ptr(),
        "distinct max_w must cache separately"
    );
    let a2 = dw.create_layout(
        "Token 82%",
        TextRole::Numeric,
        12.0,
        100.0,
        20.0,
        1.0,
        false,
    )?;
    assert_eq!(a.as_ptr(), a2.as_ptr(), "same key must hit cached layout");

    for i in 0..560usize {
        let _ = dw.create_layout(
            &format!("item-{i}"),
            TextRole::Body,
            12.0,
            120.0,
            20.0,
            1.0,
            false,
        )?;
    }
    assert_eq!(dw.layout_cache.borrow().len(), MAX_LAYOUT_CACHE_ENTRIES);
    // Newly inserted hot item must be cached and reused on immediate lookup.
    let hot1 = dw.create_layout("item-559", TextRole::Body, 12.0, 120.0, 20.0, 1.0, false)?;
    let hot2 = dw.create_layout("item-559", TextRole::Body, 12.0, 120.0, 20.0, 1.0, false)?;
    assert_eq!(hot1.as_ptr(), hot2.as_ptr());
    // Oldest item should have been evicted.
    let oldest_key = LayoutCacheKey {
        text: "item-0".to_string(),
        role: TextRole::Body,
        font_dip_bits: 12.0_f32.to_bits(),
        max_w_q: quantize_layout_dim(120.0),
        max_h_q: quantize_layout_dim(20.0),
        dpi_q: quantize_dpi(1.0),
        centered: false,
    };
    assert!(!dw.layout_cache.borrow().contains_key(&oldest_key));
    Ok(())
}

#[test]
fn grayscale_pixels_per_dip_scales_proportionally() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dw = DWriteEngine::try_new()?;
    let measure_w = |ppd: f32| -> Result<u32, String> {
        let (cw, ch) = ((200.0 * ppd).ceil() as u32, (48.0 * ppd).ceil() as u32);
        let mut buf = vec![0u8; (cw * ch * 4) as usize];
        dw.draw_text_grayscale_dpi(
            &mut buf,
            cw,
            ch,
            "Token 128%",
            4.0,
            4.0,
            180.0,
            32.0,
            TextRole::NumericBold,
            14.0,
            ppd,
            (255, 255, 255, 255),
            false,
        )?;
        let (mut min_x, mut max_x) = (cw, 0u32);
        for y in 0..ch {
            for x in 0..cw {
                if buf[((y * cw + x) * 4 + 3) as usize] > 16 {
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                }
            }
        }
        Ok(max_x.saturating_sub(min_x) + 1)
    };
    let w1 = measure_w(1.0)? as f32;
    let w125 = measure_w(1.25)? as f32;
    let w15 = measure_w(1.5)? as f32;
    let w2 = measure_w(2.0)? as f32;
    assert!(w1 > 20.0);
    assert!(
        (w125 / w1 - 1.25).abs() < 0.12,
        "1.25x ratio={} ({w125}/{w1})",
        w125 / w1
    );
    assert!(
        (w15 / w1 - 1.50).abs() < 0.12,
        "1.50x ratio={} ({w15}/{w1})",
        w15 / w1
    );
    assert!(
        (w2 / w1 - 2.00).abs() < 0.12,
        "2.00x ratio={} ({w2}/{w1})",
        w2 / w1
    );
    Ok(())
}

#[test]
fn overlong_cjk_and_ascii_clip_and_render_ellipsis() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dw = DWriteEngine::try_new()?;
    let samples = [
        (
            "ASCII",
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_OVERLONG_LABEL",
        ),
        (
            "CJK",
            "这是一段非常非常长的中文标题用来测试省略号裁剪边界不溢出",
        ),
    ];
    let (cw, ch) = (240u32, 32u32);
    let x0 = 8.0f32;
    let max_w = 72.0f32;
    let clip_x_max = (x0 + max_w).ceil() as u32;

    // 1. Grayscale path: 0 pixels past clip_x_max, and inline-object ellipsis invoked.
    for (label, text) in samples {
        super::dwrite_com::INLINE_DRAW_HITS.store(0, std::sync::atomic::Ordering::Relaxed);
        let mut buf = vec![0u8; (cw * ch * 4) as usize];
        dw.draw_text_grayscale_dpi(
            &mut buf,
            cw,
            ch,
            text,
            x0,
            6.0,
            max_w,
            20.0,
            TextRole::Body,
            12.0,
            1.0,
            (255, 255, 255, 255),
            false,
        )?;
        assert!(
            super::dwrite_com::INLINE_DRAW_HITS.load(std::sync::atomic::Ordering::Relaxed) >= 1,
            "{label} grayscale did not invoke IDWriteInlineObject::Draw ellipsis sign"
        );
        let mut max_ink_x = 0u32;
        let mut ink_count = 0usize;
        for y in 0..ch {
            for x in 0..cw {
                let a = buf[((y * cw + x) * 4 + 3) as usize];
                if a > 0 {
                    assert!(
                        x < clip_x_max,
                        "{label} grayscale leaked pixel at x={x} >= clip_x_max={clip_x_max}"
                    );
                    max_ink_x = max_ink_x.max(x);
                    ink_count += 1;
                }
            }
        }
        assert!(ink_count > 10, "{label} grayscale rendered no text");
        assert!(
            max_ink_x > clip_x_max.saturating_sub(24),
            "{label} grayscale expected ellipsis near right edge, max_ink_x={max_ink_x}"
        );
    }

    // 2. ClearType DIB path: 0 pixels past clip_x_max, and inline-object ellipsis invoked.
    let mut dib = super::dib::DibSurface::new(cw, ch)?;
    for (label, text) in samples {
        super::dwrite_com::INLINE_DRAW_HITS.store(0, std::sync::atomic::Ordering::Relaxed);
        dib.pixels_mut().fill(0);
        let item = TextDrawItem {
            text,
            x: x0,
            y: 6.0,
            max_w,
            max_h: 20.0,
            role: TextRole::Body,
            font_px: 12.0,
            rgb: (255, 255, 255),
            centered: false,
        };
        dw.draw_text_cleartype_batch_dpi(&mut dib, &[item], 1.0)?;
        assert!(
            super::dwrite_com::INLINE_DRAW_HITS.load(std::sync::atomic::Ordering::Relaxed) >= 1,
            "{label} cleartype did not invoke IDWriteInlineObject::Draw ellipsis sign"
        );
        let stride = dib.stride_bytes();
        let px = dib.pixels();
        let mut ink_count = 0usize;
        for y in 0..ch as usize {
            for x in 0..cw as usize {
                let off = y * stride + x * 4;
                let lit = px[off] > 0 || px[off + 1] > 0 || px[off + 2] > 0;
                if lit {
                    assert!(
                        (x as u32) < clip_x_max,
                        "{label} cleartype leaked pixel at x={x} >= clip_x_max={clip_x_max}"
                    );
                    ink_count += 1;
                }
            }
        }
        assert!(ink_count > 10, "{label} cleartype rendered no text");
    }
    Ok(())
}

#[test]
fn trailing_text_x_reuses_single_layout_cache_entry() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dw = DWriteEngine::try_new()?;
    let before = dw.layout_cache.borrow().len();
    let max_w = 120.0_f32;
    let (x, ret_mw) = crate::surfaces::trailing_text_x(
        Some(&dw),
        "84.2% · 2h",
        TextRole::Numeric,
        10.5,
        max_w,
        20.0,
        1.0,
        200.0,
    );
    assert_eq!(ret_mw, max_w);
    let mut px = vec![0u8; 240 * 32 * 4];
    dw.draw_text_grayscale_dpi(
        &mut px,
        240,
        32,
        "84.2% · 2h",
        x,
        4.0,
        ret_mw,
        20.0,
        TextRole::Numeric,
        10.5,
        1.0,
        (255, 255, 255, 255),
        false,
    )?;
    assert_eq!(dw.layout_cache.borrow().len() - before, 1);
    Ok(())
}

#[test]
fn cjk_grayscale_waiting_input_renders_clean_strokes() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dw = DWriteEngine::try_new()?;
    // Pollute `alpha_scratch` with a larger glyph run first to catch stale-buffer bleed.
    let mut scratch_prime = vec![0u8; 320 * 64 * 4];
    dw.draw_text_grayscale_dpi(
        &mut scratch_prime,
        320,
        64,
        "████████████████",
        0.0,
        0.0,
        320.0,
        64.0,
        TextRole::BodyBold,
        24.0,
        1.0,
        (255, 255, 255, 255),
        false,
    )?;
    for ppd in [1.0_f32, 2.0_f32] {
        let (cw, ch) = ((220.0 * ppd).ceil() as u32, (30.0 * ppd).ceil() as u32);
        let mut px = vec![0u8; (cw * ch * 4) as usize];
        dw.draw_text_grayscale_dpi(
            &mut px,
            cw,
            ch,
            "release-check · 等待输入",
            8.0,
            6.0,
            200.0,
            18.0,
            TextRole::Body,
            11.5,
            ppd,
            (255, 255, 255, 255),
            false,
        )?;
        let (mut ink_rows, mut crisp_px, mut faint_px, mut max_alpha) =
            (0usize, 0usize, 0usize, 0u8);
        let clip_top = (6.0 * ppd).floor() as u32;
        let clip_bot = (24.0 * ppd).ceil() as u32;
        for y in 0..ch {
            let mut row_ink = 0usize;
            for x in 0..cw {
                let a = px[((y * cw + x) * 4 + 3) as usize];
                if a > 0 {
                    assert!(
                        y >= clip_top && y < clip_bot,
                        "ppd={ppd} leaked pixel vertically at y={y}"
                    );
                    row_ink += 1;
                    max_alpha = max_alpha.max(a);
                    if a >= 192 {
                        crisp_px += 1;
                    } else if a < 64 {
                        faint_px += 1;
                    }
                }
            }
            if row_ink > 0 {
                ink_rows += 1;
            }
        }
        let expected_h = (8.0 * ppd) as usize..(18.0 * ppd) as usize;
        assert!(
            expected_h.contains(&ink_rows),
            "ppd={ppd} unexpected CJK ink height {ink_rows}"
        );
        assert!(
            max_alpha >= 220,
            "ppd={ppd} CJK strokes too faint: {max_alpha}"
        );
        assert!(
            crisp_px > faint_px / 2,
            "ppd={ppd} expected crisp G-channel strokes (crisp={crisp_px}, faint={faint_px})"
        );
    }
    Ok(())
}
