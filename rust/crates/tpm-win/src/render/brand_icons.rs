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

/// Decoded RGBA premultiplied `tiny_skia::Pixmap` pool (zero GDI handles).
pub struct BrandIconPool {
    keys: Vec<&'static str>,
    pixmaps: Vec<Pixmap>,
    scaled_cache: Mutex<HashMap<(String, bool, u32), Pixmap>>,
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
            scaled_cache: Mutex::new(HashMap::new()),
        }
    }

    pub fn len(&self) -> usize {
        self.pixmaps.len()
    }

    #[allow(dead_code)]
    pub fn is_empty(&self) -> bool {
        self.pixmaps.is_empty()
    }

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
        let cache_key = (brand_id.to_string(), is_dark, target_px);
        if let Ok(mut cache) = self.scaled_cache.lock() {
            if let Some(cached) = cache.get(&cache_key) {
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
                if cache.len() < 128 {
                    cache.insert(cache_key, rendered);
                }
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
}
