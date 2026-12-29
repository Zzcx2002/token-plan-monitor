//! Premultiplied RGBA -> BGRA row swizzle kernels (SSE2 on x86_64, scalar fallback).

/// Single-word premultiplied RGBA -> BGRA scalar row swizzle (tail & non-x86_64 fallback).
#[inline(always)]
pub(super) fn swizzle_rgba_bgra_scalar(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    let dst_px = dst_bgra.as_chunks_mut::<4>().0;
    let src_px = src_rgba.as_chunks::<4>().0;
    for (d, s) in dst_px.iter_mut().zip(src_px.iter()) {
        let v = u32::from_ne_bytes(*s);
        *d = ((v & 0xFF00_FF00) | ((v & 0x00FF_0000) >> 16) | ((v & 0x0000_00FF) << 16))
            .to_ne_bytes();
    }
}

/// Baseline x86_64 SSE2 4-pixel-wide premultiplied RGBA -> BGRA row swizzle with scalar tail.
/// Stays vectorized even when `tpm-win` is compiled with `opt-level = "z"`.
#[cfg(target_arch = "x86_64")]
#[inline]
pub(super) fn swizzle_rgba_bgra_row(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    use std::arch::x86_64::{
        _mm_and_si128, _mm_loadu_si128, _mm_or_si128, _mm_set1_epi32, _mm_slli_epi32,
        _mm_srli_epi32, _mm_storeu_si128,
    };
    let n_px = dst_bgra.len().min(src_rgba.len()) / 4;
    let simd_px = n_px & !3;
    let simd_bytes = simd_px * 4;
    // SAFETY: SSE2 is baseline/mandatory on all x86_64 CPUs; pointers advance strictly within
    // `simd_bytes <= dst_bgra.len().min(src_rgba.len())`, and unaligned ops handle any alignment.
    unsafe {
        let mask_ga = _mm_set1_epi32(0xFF00_FF00u32 as i32);
        let mask_r = _mm_set1_epi32(0x0000_00FF);
        let mask_b = _mm_set1_epi32(0x00FF_0000);
        let mut s_ptr = src_rgba.as_ptr();
        let mut d_ptr = dst_bgra.as_mut_ptr();
        let end = s_ptr.add(simd_bytes);
        while s_ptr < end {
            let v = _mm_loadu_si128(s_ptr.cast());
            let ga = _mm_and_si128(v, mask_ga);
            let r = _mm_slli_epi32(_mm_and_si128(v, mask_r), 16);
            let b = _mm_srli_epi32(_mm_and_si128(v, mask_b), 16);
            _mm_storeu_si128(d_ptr.cast(), _mm_or_si128(ga, _mm_or_si128(r, b)));
            s_ptr = s_ptr.add(16);
            d_ptr = d_ptr.add(16);
        }
    }
    swizzle_rgba_bgra_scalar(
        &mut dst_bgra[simd_bytes..n_px * 4],
        &src_rgba[simd_bytes..n_px * 4],
    );
}

#[cfg(not(target_arch = "x86_64"))]
#[inline(always)]
pub(super) fn swizzle_rgba_bgra_row(dst_bgra: &mut [u8], src_rgba: &[u8]) {
    swizzle_rgba_bgra_scalar(dst_bgra, src_rgba);
}

#[inline(always)]
fn swizzle_rgba_bgra_in_place_scalar(row: &mut [u8]) {
    for px in row.as_chunks_mut::<4>().0 {
        let v = u32::from_ne_bytes(*px);
        *px = ((v & 0xFF00_FF00) | ((v & 0x00FF_0000) >> 16) | ((v & 0x0000_00FF) << 16))
            .to_ne_bytes();
    }
}

/// Baseline x86_64 SSE2 4-pixel-wide in-place premultiplied RGBA -> BGRA row swizzle.
/// Uses a single mutable pointer to guarantee zero aliasing UB under `opt-level = "z"`.
#[cfg(target_arch = "x86_64")]
#[inline]
pub(super) fn swizzle_rgba_bgra_in_place_row(row: &mut [u8]) {
    use std::arch::x86_64::{
        _mm_and_si128, _mm_loadu_si128, _mm_or_si128, _mm_set1_epi32, _mm_slli_epi32,
        _mm_srli_epi32, _mm_storeu_si128,
    };
    let n_px = row.len() / 4;
    let simd_px = n_px & !3;
    let simd_bytes = simd_px * 4;
    // SAFETY: SSE2 is baseline/mandatory on all x86_64 CPUs; `ptr` advances strictly within
    // `simd_bytes <= row.len()` using a single pointer with unaligned load/store.
    unsafe {
        let mask_ga = _mm_set1_epi32(0xFF00_FF00u32 as i32);
        let mask_r = _mm_set1_epi32(0x0000_00FF);
        let mask_b = _mm_set1_epi32(0x00FF_0000);
        let mut ptr = row.as_mut_ptr();
        let end = ptr.add(simd_bytes);
        while ptr < end {
            let v = _mm_loadu_si128(ptr.cast_const().cast());
            let ga = _mm_and_si128(v, mask_ga);
            let r = _mm_slli_epi32(_mm_and_si128(v, mask_r), 16);
            let b = _mm_srli_epi32(_mm_and_si128(v, mask_b), 16);
            _mm_storeu_si128(ptr.cast(), _mm_or_si128(ga, _mm_or_si128(r, b)));
            ptr = ptr.add(16);
        }
    }
    swizzle_rgba_bgra_in_place_scalar(&mut row[simd_bytes..n_px * 4]);
}

#[cfg(not(target_arch = "x86_64"))]
#[inline(always)]
pub(super) fn swizzle_rgba_bgra_in_place_row(row: &mut [u8]) {
    swizzle_rgba_bgra_in_place_scalar(row);
}
