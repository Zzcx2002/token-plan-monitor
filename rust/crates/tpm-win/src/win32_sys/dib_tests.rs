use super::*;

#[test]
fn swizzle_sse2_matches_scalar_for_all_tails() {
    for n_px in [0usize, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 63, 64, 65] {
        let src: Vec<u8> = (0..n_px * 4)
            .map(|i| ((i * 37 + 13) & 0xFF) as u8)
            .collect();
        let mut dst_simd = vec![0xAAu8; n_px * 4];
        let mut dst_scalar = vec![0xAAu8; n_px * 4];
        swizzle_rgba_bgra_row(&mut dst_simd, &src);
        swizzle_rgba_bgra_scalar(&mut dst_scalar, &src);
        assert_eq!(dst_simd, dst_scalar, "mismatch at n_px={n_px}");
    }
}

#[test]
fn swizzle_in_place_sse2_matches_copy_for_all_tails() {
    for n_px in [0usize, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 63, 64, 65] {
        let src: Vec<u8> = (0..n_px * 4)
            .map(|i| ((i * 37 + 13) & 0xFF) as u8)
            .collect();
        let mut in_place = src.clone();
        let mut copied = vec![0xAAu8; n_px * 4];
        swizzle_rgba_bgra_in_place_row(&mut in_place);
        swizzle_rgba_bgra_row(&mut copied, &src);
        assert_eq!(in_place, copied, "in-place mismatch at n_px={n_px}");
    }
}

#[test]
fn swizzle_rect_in_place_matches_full_and_preserves_outside_and_involution() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let (w, h) = (37u32, 23u32);
    let mut dib = DibSurface::new(w, h)?;
    assert_eq!(dib.capacity(), (64, 64));
    let (cw, ch, stride) = (64usize, 64usize, dib.stride_bytes());
    for (row, col) in (0..ch).flat_map(|r| (0..cw).map(move |c| (r, c))) {
        let off = row * stride + col * 4;
        let r = ((row * 13 + col * 7 + 11) & 0xFF) as u8;
        let g = ((row * 5 + col * 19 + 3) & 0xFF) as u8;
        dib.pixels_mut()[off..off + 4].copy_from_slice(&[
            r,
            g,
            r.wrapping_add(97),
            ((row + col) as u8) | 0x80,
        ]);
    }
    let orig = dib.pixels().to_vec();
    let mut full_dib = DibSurface::new(w, h)?;
    full_dib.pixels_mut().copy_from_slice(&orig);
    full_dib.swizzle_rgba_to_bgra_in_place();
    let full = full_dib.pixels().to_vec();
    let active = [
        (3, 2, 13, 7),
        (1, 0, 1, 1),
        (0, 0, 4, 3),
        (30, 18, 20, 20),
        (10, 5, u32::MAX, u32::MAX),
        (0, 0, w, h),
    ];
    for (rx, ry, rw, rh) in active {
        dib.swizzle_rect_in_place(rx, ry, rw, rh);
        let (x0, y0) = (rx.min(w) as usize, ry.min(h) as usize);
        let (x1, y1) = (
            rx.saturating_add(rw).min(w) as usize,
            ry.saturating_add(rh).min(h) as usize,
        );
        for (row, col) in (0..ch).flat_map(|r| (0..cw).map(move |c| (r, c))) {
            let off = row * stride + col * 4;
            let inside = row >= y0 && row < y1 && col >= x0 && col < x1;
            let got = &dib.pixels()[off..off + 4];
            assert_eq!(
                got,
                &if inside { &full } else { &orig }[off..off + 4],
                "({rx},{ry},{rw},{rh}) r={row} c={col}"
            );
            if inside {
                assert_ne!(got, &orig[off..off + 4]);
            }
        }
        dib.swizzle_rect_in_place(rx, ry, rw, rh);
        assert_eq!(dib.pixels(), orig.as_slice(), "inv ({rx},{ry},{rw},{rh})");
    }
    let noops = [
        (5, 5, 0, 10),
        (5, 5, 10, 0),
        (0, 0, 0, 0),
        (w, 0, 10, 10),
        (100, 0, 10, 10),
        (0, h, 10, 10),
        (0, 100, 10, 10),
        (u32::MAX, 0, u32::MAX, 10),
        (0, u32::MAX, 10, u32::MAX),
    ];
    for (rx, ry, rw, rh) in noops {
        dib.swizzle_rect_in_place(rx, ry, rw, rh);
        assert_eq!(dib.pixels(), orig.as_slice(), "noop ({rx},{ry},{rw},{rh})");
    }
    Ok(())
}
