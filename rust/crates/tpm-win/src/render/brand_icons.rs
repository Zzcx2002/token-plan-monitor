#![forbid(unsafe_code)]

//! Process-global zero-GDI brand icon pool (`Vec<tiny_skia::Pixmap>`).
//!
//! Lazily decodes all 48 embedded `assets/brand_icons/*.png` icons once via `OnceLock`,
//! ensuring zero decoding and zero memory overhead on the `agent-hook` fast path.
//! Supports all 16 light/dark adaptive pairs and the borderless circular Dynamic Island badge.

use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use tiny_skia::{FilterQuality, Pixmap, PixmapMut, PixmapPaint, Transform};

use super::brand_icons_scale::{
    brand_icon_alias_override, decode_png_premul, downsample_box_premul, draw_openclaw_shaped_into,
    EMBEDDED_ICONS,
};

/// The 19 brand icon IDs that ship separate light and dark PNG assets.
pub const DARK_PAIR_IDS: &[&str] = &[
    "xiaomi_mimo",
    "cursor",
    "opencode",
    "openai",
    "kimi",
    "orca",
    "hermes",
    "windsurf",
    "openclaw",
    "qoder",
    "qwen",
    "trae",
    "codex",
    "gemini_cli",
    "kiro",
    "zcode",
    "github_copilot",
    "cline",
    "roo_code",
];

/// Explicit memory budget for `BrandIconPool::scaled_cache`.
pub const SCALED_CACHE_MAX_BYTES: usize = 256 * 1024;
/// Maximum icon dimension eligible for caching in `scaled_cache`.
pub const SCALED_CACHE_MAX_DIM: u32 = 96;

type ScaledCacheKey = (&'static str, bool, u32);

#[derive(Default)]
struct ScaledCache {
    entries: HashMap<ScaledCacheKey, Pixmap>,
    order: Vec<ScaledCacheKey>,
    total_bytes: usize,
}

impl ScaledCache {
    fn get_lru(&mut self, key: &ScaledCacheKey) -> Option<&Pixmap> {
        if self.entries.contains_key(key) {
            self.order.retain(|k| k != key);
            self.order.push(*key);
        }
        self.entries.get(key)
    }

    fn insert(&mut self, key: ScaledCacheKey, pixmap: Pixmap) {
        let bytes = pixmap.data().len();
        if bytes > SCALED_CACHE_MAX_BYTES {
            return;
        }
        if let Some(prev) = self.entries.remove(&key) {
            self.total_bytes = self.total_bytes.saturating_sub(prev.data().len());
            self.order.retain(|k| k != &key);
        }
        while self.total_bytes.saturating_add(bytes) > SCALED_CACHE_MAX_BYTES
            || self.entries.len() >= 128
        {
            if let Some(oldest) = self.order.first().copied() {
                self.order.remove(0);
                if let Some(evicted) = self.entries.remove(&oldest) {
                    self.total_bytes = self.total_bytes.saturating_sub(evicted.data().len());
                }
            } else {
                break;
            }
        }
        self.total_bytes = self.total_bytes.saturating_add(bytes);
        self.order.push(key);
        self.entries.insert(key, pixmap);
    }

    #[cfg(test)]
    fn byte_len(&self) -> usize {
        self.total_bytes
    }

    fn clear(&mut self) {
        self.entries.clear();
        self.order.clear();
        self.total_bytes = 0;
    }
}

/// Decoded RGBA premultiplied `tiny_skia::Pixmap` pool (zero GDI handles).
pub struct BrandIconPool {
    keys: Vec<&'static str>,
    pixmaps: Vec<Pixmap>,
    scaled_cache: Mutex<ScaledCache>,
}

static POOL: OnceLock<BrandIconPool> = OnceLock::new();

impl BrandIconPool {
    /// Access the lazily initialized process-global pool of all 48 brand icons.
    pub fn global() -> &'static Self {
        POOL.get_or_init(Self::decode_all)
    }

    fn decode_all() -> Self {
        let mut keys = Vec::with_capacity(EMBEDDED_ICONS.len());
        let mut pixmaps = Vec::with_capacity(EMBEDDED_ICONS.len());
        for entry in EMBEDDED_ICONS {
            if let Some(pm) = decode_png_premul(entry.png_bytes) {
                keys.push(entry.key);
                pixmaps.push(pm);
            }
        }
        Self {
            keys,
            pixmaps,
            scaled_cache: Mutex::new(ScaledCache::default()),
        }
    }

    /// Return current byte usage of the scaled icon cache (`<= 256 KB`).
    #[cfg(test)]
    pub fn scaled_cache_bytes(&self) -> usize {
        self.scaled_cache.lock().map(|c| c.byte_len()).unwrap_or(0)
    }

    /// Release all cached scaled bitmaps (e.g. after theme change or memory trim).
    #[allow(dead_code)]
    pub fn clear_scaled_cache(&self) {
        if let Ok(mut c) = self.scaled_cache.lock() {
            c.clear();
        }
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub fn len(&self) -> usize {
        self.pixmaps.len()
    }

    #[allow(dead_code)]
    pub fn is_empty(&self) -> bool {
        self.pixmaps.is_empty()
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub fn decoded_bytes(&self) -> usize {
        self.pixmaps.iter().map(|p| p.data().len()).sum()
    }

    /// Resolve the theme-appropriate `Pixmap` for `brand_id` via `tpm-core::presentation::brand`.
    pub fn get(&self, brand_id: &str, is_dark: bool) -> Option<&Pixmap> {
        let key = match brand_icon_alias_override(brand_id)
            .or_else(|| tpm_core::presentation::brand::canonical_brand_icon_id(brand_id))
        {
            Some(c) => c,
            None if brand_id.ends_with("_dark") => brand_id,
            None => return None,
        };
        if is_dark && DARK_PAIR_IDS.contains(&key) {
            let dark_key = format!("{key}_dark");
            if let Some(idx) = self.keys.iter().position(|k| *k == dark_key) {
                return self.pixmaps.get(idx);
            }
        }
        let idx = self.keys.iter().position(|k| *k == key)?;
        self.pixmaps.get(idx)
    }

    /// Draw a brand icon into `dst` at `(x, y)` (auto-applies `brand_needs_dark_backing` badge).
    pub fn draw_into(
        &self,
        dst: &mut PixmapMut<'_>,
        brand_id: &str,
        is_dark: bool,
        x: f32,
        y: f32,
        size: f32,
    ) -> bool {
        self.draw_into_shaped(dst, brand_id, is_dark, false, x, y, size)
    }

    /// Draw a brand icon using optional circular dark backing (e.g. Dynamic Island).
    #[allow(clippy::too_many_arguments)]
    pub fn draw_into_shaped(
        &self,
        dst: &mut PixmapMut<'_>,
        brand_id: &str,
        is_dark: bool,
        circular_backing: bool,
        x: f32,
        y: f32,
        size: f32,
    ) -> bool {
        let Some(src) = self.get(brand_id, is_dark) else {
            return false;
        };
        let canonical = tpm_core::presentation::brand::canonical_brand_icon_id(brand_id);
        let needs_backing =
            canonical.is_some_and(tpm_core::presentation::brand::brand_needs_dark_backing);
        let use_circular_backing = needs_backing && is_dark && circular_backing;
        let cache_id: Option<&'static str> = if use_circular_backing {
            Some("openclaw_circle")
        } else {
            canonical.or_else(|| self.keys.iter().copied().find(|&k| k == brand_id))
        };
        let paint = PixmapPaint {
            opacity: 1.0,
            blend_mode: tiny_skia::BlendMode::SourceOver,
            quality: FilterQuality::Bilinear,
        };
        let blit = PixmapPaint {
            opacity: 1.0,
            blend_mode: tiny_skia::BlendMode::SourceOver,
            quality: FilterQuality::Nearest,
        };
        let target_px = (size.round() as u32).clamp(1, 256);
        let should_box_down = target_px.saturating_mul(2) <= src.width()
            && target_px.saturating_mul(2) <= src.height();
        let backing_src = if use_circular_backing {
            self.get(brand_id, false).unwrap_or(src)
        } else {
            src
        };
        let cacheable = target_px <= SCALED_CACHE_MAX_DIM;
        if let (true, Some(cid)) = (cacheable, cache_id) {
            let cache_key = (cid, is_dark, target_px);
            if let Ok(mut cache) = self.scaled_cache.lock() {
                if let Some(cached) = cache.get_lru(&cache_key) {
                    dst.draw_pixmap(
                        x.round() as i32,
                        y.round() as i32,
                        cached.as_ref(),
                        &blit,
                        Transform::identity(),
                        None,
                    );
                    return true;
                }
                let rendered_opt = if !use_circular_backing && should_box_down {
                    downsample_box_premul(src, target_px, target_px)
                } else if let Some(mut rendered) = Pixmap::new(target_px, target_px) {
                    let mut rv = rendered.as_mut();
                    if use_circular_backing {
                        draw_openclaw_shaped_into(
                            &mut rv,
                            backing_src,
                            true,
                            true,
                            0.0,
                            0.0,
                            target_px as f32,
                        );
                    } else {
                        let sx = target_px as f32 / src.width() as f32;
                        let sy = target_px as f32 / src.height() as f32;
                        rv.draw_pixmap(
                            0,
                            0,
                            src.as_ref(),
                            &paint,
                            Transform::from_scale(sx, sy),
                            None,
                        );
                    }
                    Some(rendered)
                } else {
                    None
                };
                if let Some(rendered) = rendered_opt {
                    dst.draw_pixmap(
                        x.round() as i32,
                        y.round() as i32,
                        rendered.as_ref(),
                        &blit,
                        Transform::identity(),
                        None,
                    );
                    cache.insert(cache_key, rendered);
                    return true;
                }
            }
        }
        if use_circular_backing {
            draw_openclaw_shaped_into(dst, backing_src, true, true, x, y, size);
            return true;
        }
        if should_box_down {
            if let Some(down) = downsample_box_premul(src, target_px, target_px) {
                dst.draw_pixmap(
                    x.round() as i32,
                    y.round() as i32,
                    down.as_ref(),
                    &blit,
                    Transform::identity(),
                    None,
                );
                return true;
            }
        }
        let sx = size / src.width() as f32;
        let sy = size / src.height() as f32;
        dst.draw_pixmap(
            0,
            0,
            src.as_ref(),
            &paint,
            Transform::from_scale(sx, sy).post_translate(x, y),
            None,
        );
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loads_all_48_brand_icons_with_19_adaptive_pairs() {
        let pool = BrandIconPool::global();
        assert!(!pool.is_empty());
        assert_eq!(pool.len(), 48);
        assert_eq!(DARK_PAIR_IDS.len(), 19);
        assert!(pool.decoded_bytes() > 0);
        for &id in DARK_PAIR_IDS {
            assert!(pool.get(id, false).is_some(), "missing light icon for {id}");
            assert!(pool.get(id, true).is_some(), "missing dark icon for {id}");
        }
        assert!(pool.get("openclaw", true).is_some());
        assert!(pool.get("zcode", false).is_some());
        assert!(pool.get("zcode", true).is_some());
        assert!(pool.get("copilot_cli", false).is_some());
        assert!(pool.get("copilot_cli", true).is_some());
        assert!(pool.get("cline", false).is_some());
        assert!(pool.get("cline", true).is_some());
        assert!(pool.get("roo_code", false).is_some());
        assert!(pool.get("roo_code", true).is_some());
        let ds_light = pool.get("deepseek", false).map(Pixmap::data);
        for alias in ["dsh", "deepseek_harness", "local_dsh_log"] {
            assert_eq!(pool.get(alias, false).map(Pixmap::data), ds_light);
            assert_eq!(pool.get(alias, true).map(Pixmap::data), ds_light);
        }
    }

    #[test]
    fn openclaw_dark_mode_uses_transparent_pair_and_borderless_circle_badge() {
        let pool = BrandIconPool::global();
        let Some(mut pm) = Pixmap::new(32, 32) else {
            return;
        };
        assert!(pool.draw_into(&mut pm.as_mut(), "openclaw", true, 0.0, 0.0, 32.0));
        assert_eq!(pm.pixel(0, 0).map(|p| p.alpha()), Some(0));
        assert!(pm.data().as_chunks::<4>().0.iter().any(|px| px[3] > 0));

        let Some(mut circ) = Pixmap::new(40, 40) else {
            return;
        };
        assert!(pool.draw_into_shaped(&mut circ.as_mut(), "openclaw", true, true, 0.0, 0.0, 40.0));
        let alpha = circ.pixel(20, 2).map(|p| p.alpha()).unwrap_or(0);
        assert!(
            (86..=94).contains(&alpha),
            "expected borderless alpha ~90, got {alpha}"
        );
    }

    #[test]
    fn scaled_cache_uses_downsample_box_premul_for_2x_or_more_reduction() {
        let pool = BrandIconPool::decode_all();
        let Some(src) = pool.get("qoder", false) else {
            return;
        };
        let Some(expected) = downsample_box_premul(src, 16, 16) else {
            return;
        };
        let Some(mut dst) = Pixmap::new(16, 16) else {
            return;
        };
        assert!(pool.draw_into(&mut dst.as_mut(), "qoder", false, 0.0, 0.0, 16.0));
        assert_eq!(dst.data(), expected.data());
    }

    #[test]
    fn scaled_cache_enforces_256kb_and_96px_cap() {
        let pool = BrandIconPool::decode_all();
        let Some(mut pm) = Pixmap::new(160, 160) else {
            return;
        };
        let mut view = pm.as_mut();
        // >96px must never enter scaled_cache.
        assert!(pool.draw_into(&mut view, "claude", false, 0.0, 0.0, 128.0));
        assert_eq!(pool.scaled_cache_bytes(), 0);
        // Flood with many 64px icons (16 KB each): must stay <= 256 KB.
        for entry in EMBEDDED_ICONS {
            assert!(pool.draw_into(&mut view, entry.key, false, 0.0, 0.0, 64.0));
            assert!(pool.scaled_cache_bytes() <= SCALED_CACHE_MAX_BYTES);
        }
        assert!(pool.scaled_cache_bytes() > 0);
        assert!(pool.scaled_cache_bytes() <= SCALED_CACHE_MAX_BYTES);
    }

    #[test]
    fn scaled_cache_evicts_least_recently_used() {
        const KEYS: &[&str] = &[
            "k0", "k1", "k2", "k3", "k4", "k5", "k6", "k7", "k8", "k9", "k10", "k11", "k12", "k13",
            "k14", "k15",
        ];
        let mut cache = ScaledCache::default();
        let mk = |id: &'static str| (id, false, 64u32);
        for &k in KEYS {
            if let Some(pm) = Pixmap::new(64, 64) {
                cache.insert(mk(k), pm);
            }
        }
        assert_eq!(cache.byte_len(), SCALED_CACHE_MAX_BYTES);
        assert!(cache.get_lru(&mk("k0")).is_some());
        if let Some(pm) = Pixmap::new(64, 64) {
            cache.insert(mk("k16"), pm);
        }
        assert!(cache.get_lru(&mk("k0")).is_some(), "touched k0 must stay");
        assert!(
            cache.get_lru(&mk("k1")).is_none(),
            "untouched k1 must be evicted"
        );
        assert!(cache.get_lru(&mk("k16")).is_some());
    }
}
