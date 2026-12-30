//! DirectWrite `IDWriteTextFormat` and bounded LRU `IDWriteTextLayout` cache
//! (extracted from `dwrite.rs` to keep both files well under 520 LOC).

use std::ffi::c_void;
use std::ptr;

use super::dwrite::{DWriteEngine, MAX_LAYOUT_CACHE_ENTRIES};
use super::dwrite_com::{
    quantize_dpi, quantize_layout_dim, ComPtr, DWriteTextRange, TextRole,
    DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT_BOLD,
    DWRITE_FONT_WEIGHT_MEDIUM, DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_WEIGHT_SEMI_BOLD,
    DWRITE_TEXT_ALIGNMENT_CENTER, DWRITE_WORD_WRAPPING_NO_WRAP, IID_IDWRITE_TEXT_FORMAT1,
};
use super::dwrite_renderer::latin_tnum_ranges;
use super::dynload::Hresult;
use super::to_wide_nul;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub(super) struct LayoutCacheKey {
    pub(super) text: String,
    pub(super) role: TextRole,
    pub(super) font_dip_bits: u32,
    pub(super) max_w_q: u32,
    pub(super) max_h_q: u32,
    pub(super) dpi_q: u32,
    pub(super) centered: bool,
}

impl LayoutCacheKey {
    pub(super) fn hash_parts(
        text: &str,
        role: TextRole,
        font_dip_bits: u32,
        max_w_q: u32,
        max_h_q: u32,
        dpi_q: u32,
        centered: bool,
    ) -> u64 {
        use std::hash::{Hash, Hasher};
        let mut h = std::collections::hash_map::DefaultHasher::new();
        text.hash(&mut h);
        role.hash(&mut h);
        font_dip_bits.hash(&mut h);
        max_w_q.hash(&mut h);
        max_h_q.hash(&mut h);
        dpi_q.hash(&mut h);
        centered.hash(&mut h);
        h.finish()
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn matches(
        &self,
        text: &str,
        role: TextRole,
        font_dip_bits: u32,
        max_w_q: u32,
        max_h_q: u32,
        dpi_q: u32,
        centered: bool,
    ) -> bool {
        self.role == role
            && self.font_dip_bits == font_dip_bits
            && self.max_w_q == max_w_q
            && self.max_h_q == max_h_q
            && self.dpi_q == dpi_q
            && self.centered == centered
            && self.text == text
    }
}

const NONE_SLOT: usize = usize::MAX;

pub(super) struct LruSlot {
    key: LayoutCacheKey,
    hash: u64,
    pub(super) layout: ComPtr,
    pub(super) width_dp: Option<f32>,
    lru_prev: usize,
    lru_next: usize,
    bucket_prev: usize,
    bucket_next: usize,
}

/// Zero-allocation-on-hit O(1) intrusive doubly-linked LRU layout cache.
pub(super) struct LayoutLruCache {
    pub(super) slots: Vec<LruSlot>,
    buckets: std::collections::HashMap<u64, usize>,
    head: usize,
    tail: usize,
}

impl LayoutLruCache {
    pub(super) fn new(cap: usize) -> Self {
        Self {
            slots: Vec::with_capacity(cap.min(64)),
            buckets: std::collections::HashMap::with_capacity(cap.min(64)),
            head: NONE_SLOT,
            tail: NONE_SLOT,
        }
    }

    #[cfg(test)]
    pub(super) fn len(&self) -> usize {
        self.slots.len()
    }

    #[cfg(test)]
    pub(super) fn contains_key(&self, k: &LayoutCacheKey) -> bool {
        let hash = LayoutCacheKey::hash_parts(
            &k.text,
            k.role,
            k.font_dip_bits,
            k.max_w_q,
            k.max_h_q,
            k.dpi_q,
            k.centered,
        );
        let mut cur = self.buckets.get(&hash).copied().unwrap_or(NONE_SLOT);
        while cur != NONE_SLOT {
            let s = &self.slots[cur];
            if s.key == *k {
                return true;
            }
            cur = s.bucket_next;
        }
        false
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn lookup_promote(
        &mut self,
        text: &str,
        role: TextRole,
        font_dip_bits: u32,
        max_w_q: u32,
        max_h_q: u32,
        dpi_q: u32,
        centered: bool,
    ) -> Result<usize, u64> {
        let hash = LayoutCacheKey::hash_parts(
            text,
            role,
            font_dip_bits,
            max_w_q,
            max_h_q,
            dpi_q,
            centered,
        );
        let mut cur = self.buckets.get(&hash).copied().unwrap_or(NONE_SLOT);
        while cur != NONE_SLOT {
            if self.slots[cur].key.matches(
                text,
                role,
                font_dip_bits,
                max_w_q,
                max_h_q,
                dpi_q,
                centered,
            ) {
                if cur != self.head {
                    self.detach_lru(cur);
                    self.push_lru_head(cur);
                }
                return Ok(cur);
            }
            cur = self.slots[cur].bucket_next;
        }
        Err(hash)
    }

    pub(super) fn insert(
        &mut self,
        key: LayoutCacheKey,
        hash: u64,
        layout: ComPtr,
        cap: usize,
    ) -> usize {
        let idx = if self.slots.len() < cap.max(1) {
            let id = self.slots.len();
            self.slots.push(LruSlot {
                key,
                hash,
                layout,
                width_dp: None,
                lru_prev: NONE_SLOT,
                lru_next: NONE_SLOT,
                bucket_prev: NONE_SLOT,
                bucket_next: NONE_SLOT,
            });
            id
        } else {
            let victim = self.tail;
            self.unlink_bucket(victim);
            self.detach_lru(victim);
            let slot = &mut self.slots[victim];
            slot.key = key;
            slot.hash = hash;
            slot.layout = layout;
            slot.width_dp = None;
            victim
        };
        self.link_bucket_head(idx, hash);
        self.push_lru_head(idx);
        idx
    }

    fn detach_lru(&mut self, idx: usize) {
        let (prev, next) = (self.slots[idx].lru_prev, self.slots[idx].lru_next);
        if prev != NONE_SLOT {
            self.slots[prev].lru_next = next;
        } else {
            self.head = next;
        }
        if next != NONE_SLOT {
            self.slots[next].lru_prev = prev;
        } else {
            self.tail = prev;
        }
        self.slots[idx].lru_prev = NONE_SLOT;
        self.slots[idx].lru_next = NONE_SLOT;
    }

    fn push_lru_head(&mut self, idx: usize) {
        let old_head = self.head;
        self.slots[idx].lru_prev = NONE_SLOT;
        self.slots[idx].lru_next = old_head;
        if old_head != NONE_SLOT {
            self.slots[old_head].lru_prev = idx;
        } else {
            self.tail = idx;
        }
        self.head = idx;
    }

    fn unlink_bucket(&mut self, idx: usize) {
        let (hash, prev, next) = (
            self.slots[idx].hash,
            self.slots[idx].bucket_prev,
            self.slots[idx].bucket_next,
        );
        if prev != NONE_SLOT {
            self.slots[prev].bucket_next = next;
        } else if next != NONE_SLOT {
            self.buckets.insert(hash, next);
        } else {
            self.buckets.remove(&hash);
        }
        if next != NONE_SLOT {
            self.slots[next].bucket_prev = prev;
        }
        self.slots[idx].bucket_prev = NONE_SLOT;
        self.slots[idx].bucket_next = NONE_SLOT;
    }

    fn link_bucket_head(&mut self, idx: usize, hash: u64) {
        let old_head = self.buckets.get(&hash).copied().unwrap_or(NONE_SLOT);
        self.slots[idx].bucket_prev = NONE_SLOT;
        self.slots[idx].bucket_next = old_head;
        if old_head != NONE_SLOT {
            self.slots[old_head].bucket_prev = idx;
        }
        self.buckets.insert(hash, idx);
    }
}

#[inline]
const fn canonical_cache_role(role: TextRole) -> TextRole {
    match role {
        TextRole::Numeric => TextRole::Body,
        TextRole::NumericBold => TextRole::BodyBold,
        other => other,
    }
}

impl DWriteEngine {
    pub(super) fn get_or_create_format(
        &self,
        role: TextRole,
        font_dip: f32,
        centered: bool,
    ) -> Result<ComPtr, String> {
        let role = canonical_cache_role(role);
        let size = font_dip.max(6.0);
        let key = (role, size.to_bits(), centered);
        if let Some(cached) = self.format_cache.borrow().get(&key) {
            if let Some(cloned) = Self::clone_com(cached) {
                return Ok(cloned);
            }
        }
        let (family, weight, use_mono) = match role {
            TextRole::Body | TextRole::Numeric => ("Segoe UI", DWRITE_FONT_WEIGHT_NORMAL, false),
            TextRole::BodyMedium => ("Segoe UI", DWRITE_FONT_WEIGHT_MEDIUM, false),
            TextRole::BodyBold | TextRole::NumericBold | TextRole::MetricHero => {
                ("Segoe UI", DWRITE_FONT_WEIGHT_BOLD, false)
            }
            TextRole::SubheadLatin | TextRole::MetricKpi | TextRole::TitleSemiBold => {
                ("Segoe UI", DWRITE_FONT_WEIGHT_SEMI_BOLD, false)
            }
            TextRole::Mono => ("Cascadia Mono", DWRITE_FONT_WEIGHT_NORMAL, true),
        };
        let fam_w = to_wide_nul(family);
        let loc_w = to_wide_nul("zh-CN");
        let mut raw_fmt: *mut c_void = ptr::null_mut();
        // SAFETY: Slot 15 matches `IDWriteFactory::CreateTextFormat`.
        let hr_fmt = unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *const u16,
                *mut c_void,
                u32,
                u32,
                u32,
                f32,
                *const u16,
                *mut *mut c_void,
            ) -> Hresult = self.factory.method(15);
            f(
                self.factory.as_ptr(),
                fam_w.as_ptr(),
                ptr::null_mut(),
                weight,
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                size,
                loc_w.as_ptr(),
                &mut raw_fmt,
            )
        };
        if hr_fmt < 0 {
            return Err("CreateTextFormat failed".to_string());
        }
        // SAFETY: Transfers ownership of `raw_fmt`.
        let fmt = unsafe { ComPtr::from_raw(raw_fmt) }
            .ok_or_else(|| "CreateTextFormat returned null".to_string())?;
        // SAFETY: Slot 5 (`SetWordWrapping`) disables wrapping; slot 3 (`SetTextAlignment`)
        // centers action-button labels natively inside DirectWrite (Windows SDK `dwrite.h`).
        unsafe {
            if centered {
                let align: unsafe extern "system" fn(*mut c_void, u32) -> Hresult = fmt.method(3);
                let _ = align(fmt.as_ptr(), DWRITE_TEXT_ALIGNMENT_CENTER);
            }
            let f: unsafe extern "system" fn(*mut c_void, u32) -> Hresult = fmt.method(5);
            let _ = f(fmt.as_ptr(), DWRITE_WORD_WRAPPING_NO_WRAP);
        }
        super::dwrite_com::apply_ellipsis_trimming(&self.factory, &fmt);
        let fallback = if use_mono {
            self.fallback_mono.as_ref()
        } else {
            self.fallback_ui.as_ref()
        };
        if let Some(fb) = fallback {
            if let Some(fmt1) = fmt.query_interface(&IID_IDWRITE_TEXT_FORMAT1) {
                // SAFETY: Slot 34 matches `IDWriteTextFormat1::SetFontFallback`.
                unsafe {
                    let f: unsafe extern "system" fn(*mut c_void, *mut c_void) -> Hresult =
                        fmt1.method(34);
                    let _ = f(fmt1.as_ptr(), fb.as_ptr());
                }
            }
        }
        if let Some(cached) = Self::clone_com(&fmt) {
            let mut cache = self.format_cache.borrow_mut();
            if cache.len() < 64 {
                cache.insert(key, cached);
            }
        }
        Ok(fmt)
    }

    /// Measure exact rendered text width in DIPs via cached `IDWriteTextLayout::GetMetrics`.
    #[allow(clippy::too_many_arguments)]
    pub fn measure_text_width_dp(
        &self,
        text: &str,
        role: TextRole,
        font_dip: f32,
        max_w: f32,
        max_h: f32,
        ppd: f32,
    ) -> Option<f32> {
        let role = canonical_cache_role(role);
        let clamped_w = max_w.max(1.0);
        let clamped_h = max_h.max(1.0);
        let font_bits = font_dip.max(6.0).to_bits();
        let max_w_q = quantize_layout_dim(clamped_w);
        let max_h_q = quantize_layout_dim(clamped_h);
        let dpi_q = quantize_dpi(ppd.max(0.5));
        let hit = {
            let mut cache = self.layout_cache.borrow_mut();
            match cache.lookup_promote(text, role, font_bits, max_w_q, max_h_q, dpi_q, false) {
                Ok(idx) => {
                    let slot = &mut cache.slots[idx];
                    if let Some(w) = slot.width_dp {
                        Some(w)
                    } else {
                        let w = super::dwrite_com::measure_layout_width(&slot.layout);
                        slot.width_dp = w;
                        w
                    }
                }
                Err(_) => None,
            }
        };
        if hit.is_some() {
            return hit;
        }
        let l = self
            .create_layout(
                text,
                role,
                font_dip,
                clamped_w,
                clamped_h,
                ppd.max(0.5),
                false,
            )
            .ok()?;
        let measured = super::dwrite_com::measure_layout_width(&l);
        if let Some(w) = measured {
            let mut cache = self.layout_cache.borrow_mut();
            if let Ok(idx) =
                cache.lookup_promote(text, role, font_bits, max_w_q, max_h_q, dpi_q, false)
            {
                cache.slots[idx].width_dp = Some(w);
            }
        }
        measured
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn create_layout(
        &self,
        text: &str,
        role: TextRole,
        font_dip: f32,
        max_w: f32,
        max_h: f32,
        pixels_per_dip: f32,
        centered: bool,
    ) -> Result<ComPtr, String> {
        let role = canonical_cache_role(role);
        let clamped_w = max_w.max(1.0);
        let clamped_h = max_h.max(1.0);
        let font_dip_bits = font_dip.max(6.0).to_bits();
        let max_w_q = quantize_layout_dim(clamped_w);
        let max_h_q = quantize_layout_dim(clamped_h);
        let dpi_q = quantize_dpi(pixels_per_dip);
        let hash = {
            let mut cache = self.layout_cache.borrow_mut();
            match cache.lookup_promote(text, role, font_dip_bits, max_w_q, max_h_q, dpi_q, centered)
            {
                Ok(idx) => {
                    if let Some(cloned) = Self::clone_com(&cache.slots[idx].layout) {
                        return Ok(cloned);
                    }
                    LayoutCacheKey::hash_parts(
                        text,
                        role,
                        font_dip_bits,
                        max_w_q,
                        max_h_q,
                        dpi_q,
                        centered,
                    )
                }
                Err(h) => h,
            }
        };

        let fmt = self.get_or_create_format(role, font_dip, centered)?;
        let utf16: Vec<u16> = text.encode_utf16().collect();
        let mut raw_layout: *mut c_void = ptr::null_mut();
        // SAFETY: Slot 18 matches `IDWriteFactory::CreateTextLayout`.
        let hr_lay = unsafe {
            let f: unsafe extern "system" fn(
                *mut c_void,
                *const u16,
                u32,
                *mut c_void,
                f32,
                f32,
                *mut *mut c_void,
            ) -> Hresult = self.factory.method(18);
            f(
                self.factory.as_ptr(),
                utf16.as_ptr(),
                utf16.len() as u32,
                fmt.as_ptr(),
                clamped_w,
                clamped_h,
                &mut raw_layout,
            )
        };
        if hr_lay < 0 {
            return Err("CreateTextLayout failed".to_string());
        }
        // SAFETY: Transfers ownership of `raw_layout`.
        let layout = unsafe { ComPtr::from_raw(raw_layout) }
            .ok_or_else(|| "CreateTextLayout returned null".to_string())?;

        // Apply `tnum` OpenType feature on `< 0x2100` runs for non-monospace UI roles (spec v1.1).
        if role != TextRole::Mono && !utf16.is_empty() {
            for (start, len) in latin_tnum_ranges(text) {
                let range = DWriteTextRange {
                    start_position: start,
                    length: len,
                };
                // SAFETY: Slot 40 matches `IDWriteTextLayout::SetTypography`.
                unsafe {
                    let f: unsafe extern "system" fn(
                        *mut c_void,
                        *mut c_void,
                        DWriteTextRange,
                    ) -> Hresult = layout.method(40);
                    let _ = f(layout.as_ptr(), self.typography_tnum.as_ptr(), range);
                }
            }
            super::dwrite_com::apply_character_spacing(&layout, role, font_dip, utf16.len() as u32);
        }

        if let Some(cached) = Self::clone_com(&layout) {
            let key = LayoutCacheKey {
                text: text.to_string(),
                role,
                font_dip_bits,
                max_w_q,
                max_h_q,
                dpi_q,
                centered,
            };
            self.layout_cache
                .borrow_mut()
                .insert(key, hash, cached, MAX_LAYOUT_CACHE_ENTRIES);
        }
        Ok(layout)
    }
}
