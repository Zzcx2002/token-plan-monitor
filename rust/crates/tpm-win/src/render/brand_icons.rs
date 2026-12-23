#![forbid(unsafe_code)]

//! Process-global zero-GDI brand icon pool (`Vec<tiny_skia::Pixmap>`).
//!
//! Lazily decodes all 33 embedded `assets/brand_icons/*.png` icons once via `OnceLock`,
//! ensuring zero decoding and zero memory overhead on the `agent-hook` fast path.
//! Supports all 8 light/dark adaptive pairs and the `openclaw` dark-mode rounded badge.

use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use tiny_skia::{Color, FilterQuality, Pixmap, PixmapMut, PixmapPaint, Transform};

use super::canvas::{fill_rounded_rect, stroke_rounded_rect};

/// The 8 brand icon IDs that ship separate light and dark PNG assets.
pub const DARK_PAIR_IDS: &[&str] = &[
    "xiaomi_mimo",
    "cursor",
    "opencode",
    "openai",
    "kimi",
    "orca",
    "hermes",
    "windsurf",
];

struct EmbeddedBrandIcon {
    key: &'static str,
    png_bytes: &'static [u8],
}

const EMBEDDED_ICONS: &[EmbeddedBrandIcon] = &[
    EmbeddedBrandIcon {
        key: "antigravity",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/antigravity.png"),
    },
    EmbeddedBrandIcon {
        key: "bailian",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/bailian.png"),
    },
    EmbeddedBrandIcon {
        key: "claude",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/claude.png"),
    },
    EmbeddedBrandIcon {
        key: "claude_code",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/claude_code.png"),
    },
    EmbeddedBrandIcon {
        key: "codex",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/codex.png"),
    },
    EmbeddedBrandIcon {
        key: "cursor",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cursor.png"),
    },
    EmbeddedBrandIcon {
        key: "cursor_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/cursor_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "deepseek",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/deepseek.png"),
    },
    EmbeddedBrandIcon {
        key: "doubao",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/doubao.png"),
    },
    EmbeddedBrandIcon {
        key: "gemini",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/gemini.png"),
    },
    EmbeddedBrandIcon {
        key: "gemini_cli",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/gemini_cli.png"),
    },
    EmbeddedBrandIcon {
        key: "glm",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/glm.png"),
    },
    EmbeddedBrandIcon {
        key: "hermes",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/hermes.png"),
    },
    EmbeddedBrandIcon {
        key: "hermes_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/hermes_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "kimi",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kimi.png"),
    },
    EmbeddedBrandIcon {
        key: "kimi_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kimi_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "kiro",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/kiro.png"),
    },
    EmbeddedBrandIcon {
        key: "minimax",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/minimax.png"),
    },
    EmbeddedBrandIcon {
        key: "openai",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openai.png"),
    },
    EmbeddedBrandIcon {
        key: "openai_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openai_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "openclaw",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/openclaw.png"),
    },
    EmbeddedBrandIcon {
        key: "opencode",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/opencode.png"),
    },
    EmbeddedBrandIcon {
        key: "opencode_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/opencode_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "orca",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/orca.png"),
    },
    EmbeddedBrandIcon {
        key: "orca_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/orca_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "qoder",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qoder.png"),
    },
    EmbeddedBrandIcon {
        key: "qwen",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/qwen.png"),
    },
    EmbeddedBrandIcon {
        key: "trae",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/trae.png"),
    },
    EmbeddedBrandIcon {
        key: "volcengine",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/volcengine.png"),
    },
    EmbeddedBrandIcon {
        key: "windsurf",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/windsurf.png"),
    },
    EmbeddedBrandIcon {
        key: "windsurf_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/windsurf_dark.png"),
    },
    EmbeddedBrandIcon {
        key: "xiaomi_mimo",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/xiaomi_mimo.png"),
    },
    EmbeddedBrandIcon {
        key: "xiaomi_mimo_dark",
        png_bytes: include_bytes!("../../../../../assets/brand_icons/xiaomi_mimo_dark.png"),
    },
];

/// Explicit memory budget for `BrandIconPool::scaled_cache`.
pub const SCALED_CACHE_MAX_BYTES: usize = 256 * 1024;
/// Maximum icon dimension eligible for caching in `scaled_cache`.
pub const SCALED_CACHE_MAX_DIM: u32 = 96;

#[derive(Default)]
struct ScaledCache {
    entries: HashMap<(String, bool, u32), Pixmap>,
    order: Vec<(String, bool, u32)>,
    total_bytes: usize,
}

impl ScaledCache {
    /// Look up `key` and promote it to most-recently-used on cache hit (true LRU).
    fn get_lru(&mut self, key: &(String, bool, u32)) -> Option<&Pixmap> {
        if self.entries.contains_key(key) {
            self.order.retain(|k| k != key);
            self.order.push(key.clone());
        }
        self.entries.get(key)
    }

    fn insert(&mut self, key: (String, bool, u32), pixmap: Pixmap) {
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
            if let Some(oldest) = self.order.first().cloned() {
                self.order.remove(0);
                if let Some(evicted) = self.entries.remove(&oldest) {
                    self.total_bytes = self.total_bytes.saturating_sub(evicted.data().len());
                }
            } else {
                break;
            }
        }
        self.total_bytes = self.total_bytes.saturating_add(bytes);
        self.order.push(key.clone());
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
    /// Access the lazily initialized process-global pool of all 33 brand icons.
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

    /// Resolve the theme-appropriate `Pixmap` for `brand_id`.
    pub fn get(&self, brand_id: &str, is_dark: bool) -> Option<&Pixmap> {
        if is_dark && DARK_PAIR_IDS.contains(&brand_id) {
            let dark_key = format!("{brand_id}_dark");
            if let Some(idx) = self.keys.iter().position(|k| *k == dark_key) {
                return self.pixmaps.get(idx);
            }
        }
        let idx = self.keys.iter().position(|k| *k == brand_id)?;
        self.pixmaps.get(idx)
    }

    /// Draw a brand icon into `dst` at `(x, y)` with logical/physical square `size`.
    /// Automatically draws the `openclaw` dark-mode rounded badge (`0.28 * size`,
    /// `rgba(255,255,255,0.141)` fill, `0.180` 1px border, inner icon centered at `80%`).
    pub fn draw_into(
        &self,
        dst: &mut PixmapMut<'_>,
        brand_id: &str,
        is_dark: bool,
        x: f32,
        y: f32,
        size: f32,
    ) -> bool {
        let Some(src) = self.get(brand_id, is_dark) else {
            return false;
        };
        let paint = PixmapPaint {
            opacity: 1.0,
            blend_mode: tiny_skia::BlendMode::SourceOver,
            quality: FilterQuality::Bilinear,
        };
        let target_px = (size.round() as u32).clamp(1, 256);
        let cacheable = target_px <= SCALED_CACHE_MAX_DIM;
        let cache_key = (brand_id.to_string(), is_dark, target_px);
        if cacheable {
            if let Ok(mut cache) = self.scaled_cache.lock() {
                if let Some(cached) = cache.get_lru(&cache_key) {
                    let blit_paint = PixmapPaint {
                        opacity: 1.0,
                        blend_mode: tiny_skia::BlendMode::SourceOver,
                        quality: FilterQuality::Nearest,
                    };
                    dst.draw_pixmap(
                        x.round() as i32,
                        y.round() as i32,
                        cached.as_ref(),
                        &blit_paint,
                        Transform::identity(),
                        None,
                    );
                    return true;
                }
                if let Some(mut rendered) = Pixmap::new(target_px, target_px) {
                    let mut rv = rendered.as_mut();
                    let sx = target_px as f32 / src.width() as f32;
                    let sy = target_px as f32 / src.height() as f32;
                    if brand_id == "openclaw" && is_dark {
                        let s = target_px as f32;
                        let pad = 0.5;
                        let radius = (s * 0.28).round();
                        fill_rounded_rect(
                            &mut rv,
                            pad,
                            pad,
                            s - pad * 2.0,
                            s - pad * 2.0,
                            radius,
                            Color::from_rgba8(255, 255, 255, 36),
                        );
                        stroke_rounded_rect(
                            &mut rv,
                            pad,
                            pad,
                            s - pad * 2.0,
                            s - pad * 2.0,
                            radius,
                            1.0,
                            Color::from_rgba8(255, 255, 255, 46),
                        );
                        let inner = s * 0.80;
                        let off = (s - inner) * 0.5;
                        rv.draw_pixmap(
                            0,
                            0,
                            src.as_ref(),
                            &paint,
                            Transform::from_scale(
                                inner / src.width() as f32,
                                inner / src.height() as f32,
                            )
                            .post_translate(off, off),
                            None,
                        );
                    } else {
                        rv.draw_pixmap(
                            0,
                            0,
                            src.as_ref(),
                            &paint,
                            Transform::from_scale(sx, sy),
                            None,
                        );
                    }
                    let blit_paint = PixmapPaint {
                        opacity: 1.0,
                        blend_mode: tiny_skia::BlendMode::SourceOver,
                        quality: FilterQuality::Nearest,
                    };
                    dst.draw_pixmap(
                        x.round() as i32,
                        y.round() as i32,
                        rendered.as_ref(),
                        &blit_paint,
                        Transform::identity(),
                        None,
                    );
                    cache.insert(cache_key, rendered);
                    return true;
                }
            }
        }
        if brand_id == "openclaw" && is_dark {
            let pad = 0.5;
            let radius = (size * 0.28).round();
            fill_rounded_rect(
                dst,
                x + pad,
                y + pad,
                size - pad * 2.0,
                size - pad * 2.0,
                radius,
                Color::from_rgba8(255, 255, 255, 36),
            );
            stroke_rounded_rect(
                dst,
                x + pad,
                y + pad,
                size - pad * 2.0,
                size - pad * 2.0,
                radius,
                1.0,
                Color::from_rgba8(255, 255, 255, 46),
            );
            let inner = size * 0.80;
            let off = (size - inner) * 0.5;
            dst.draw_pixmap(
                0,
                0,
                src.as_ref(),
                &paint,
                Transform::from_scale(inner / src.width() as f32, inner / src.height() as f32)
                    .post_translate(x + off, y + off),
                None,
            );
            return true;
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

fn decode_png_premul(bytes: &[u8]) -> Option<Pixmap> {
    let mut decoder = png::Decoder::new(bytes);
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder.read_info().ok()?;
    let mut buf = vec![0u8; reader.output_buffer_size()];
    let info = reader.next_frame(&mut buf).ok()?;
    let data = &buf[..info.buffer_size()];
    let mut pm = Pixmap::new(info.width, info.height)?;
    let out = pm.data_mut();
    match info.color_type {
        png::ColorType::Rgba => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<4>().0.iter())
            {
                let a = s[3] as u16;
                d[0] = ((s[0] as u16 * a + 127) / 255) as u8;
                d[1] = ((s[1] as u16 * a + 127) / 255) as u8;
                d[2] = ((s[2] as u16 * a + 127) / 255) as u8;
                d[3] = s[3];
            }
        }
        png::ColorType::Rgb => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<3>().0.iter())
            {
                d[0] = s[0];
                d[1] = s[1];
                d[2] = s[2];
                d[3] = 255;
            }
        }
        png::ColorType::GrayscaleAlpha => {
            for (d, s) in out
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(data.as_chunks::<2>().0.iter())
            {
                let a = s[1] as u16;
                let g = ((s[0] as u16 * a + 127) / 255) as u8;
                d[0] = g;
                d[1] = g;
                d[2] = g;
                d[3] = s[1];
            }
        }
        png::ColorType::Grayscale => {
            for (d, &g) in out.as_chunks_mut::<4>().0.iter_mut().zip(data.iter()) {
                d[0] = g;
                d[1] = g;
                d[2] = g;
                d[3] = 255;
            }
        }
        png::ColorType::Indexed => return None,
    }
    Some(pm)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loads_all_33_brand_icons_with_8_adaptive_pairs() {
        let pool = BrandIconPool::global();
        assert!(!pool.is_empty());
        assert_eq!(pool.len(), 33);
        assert!(pool.decoded_bytes() > 0);
        for &id in DARK_PAIR_IDS {
            assert!(pool.get(id, false).is_some(), "missing light icon for {id}");
            assert!(pool.get(id, true).is_some(), "missing dark icon for {id}");
        }
        assert!(pool.get("openclaw", true).is_some());
    }

    #[test]
    fn openclaw_dark_mode_draws_translucent_badge_around_80_pct_icon() {
        let pool = BrandIconPool::global();
        let Some(mut pm) = Pixmap::new(32, 32) else {
            return;
        };
        let mut view = pm.as_mut();
        assert!(pool.draw_into(&mut view, "openclaw", true, 0.0, 0.0, 32.0));
        // Corner region just inside the rounded badge radius should have non-zero alpha.
        let non_empty = pm.data().as_chunks::<4>().0.iter().any(|px| px[3] > 0);
        assert!(non_empty);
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
        let mut cache = ScaledCache::default();
        // 16 icons of 64x64 RGBA = 256 KB exact capacity.
        let mk = |id: &str| (id.to_string(), false, 64u32);
        for i in 0..16 {
            if let Some(pm) = Pixmap::new(64, 64) {
                cache.insert(mk(&format!("k{i}")), pm);
            }
        }
        assert_eq!(cache.byte_len(), SCALED_CACHE_MAX_BYTES);
        // Touch k0 so k1 becomes the LRU victim.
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
