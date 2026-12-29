#![forbid(unsafe_code)]

//! SoA 4-slot hover/toggle tracker (`24 B` exact) for `MainAnimState`.

use tpm_core::presentation::motion::EaseKind;

const QUAD_FWD_BIT: u16 = 0x8000;
const QUAD_PROG_MASK: u16 = 0x7FFF;
const QUAD_MAX_F: f32 = QUAD_PROG_MASK as f32;

/// SoA 4-slot hover/toggle tracker (`24 B` exact: `keys[4]` + packed `prog[4]`).
#[derive(Debug, Clone, Copy, Default)]
pub(super) struct SlotQuad {
    keys: [u32; 4],
    prog: [u16; 4],
}

const _: () = assert!(std::mem::size_of::<SlotQuad>() == 24);

impl SlotQuad {
    pub(super) const fn empty() -> Self {
        Self {
            keys: [0; 4],
            prog: [0; 4],
        }
    }

    #[inline]
    fn forward(packed: u16) -> bool {
        (packed & QUAD_FWD_BIT) != 0
    }

    #[inline]
    fn progress(packed: u16) -> f32 {
        f32::from(packed & QUAD_PROG_MASK) / QUAD_MAX_F
    }

    #[inline]
    fn pack(p: f32, fwd: bool) -> u16 {
        let q = (p.clamp(0.0, 1.0) * QUAD_MAX_F).round() as u16;
        if fwd {
            q | QUAD_FWD_BIT
        } else {
            q
        }
    }

    pub(super) fn is_active(&self) -> bool {
        for i in 0..4 {
            if self.keys[i] == 0 {
                continue;
            }
            let raw = self.prog[i] & QUAD_PROG_MASK;
            let fwd = Self::forward(self.prog[i]);
            if (fwd && raw < QUAD_PROG_MASK) || (!fwd && raw > 0) {
                return true;
            }
        }
        false
    }

    pub(super) fn step(&mut self, dt_s: f32, in_s: f32, out_s: f32, clear_on_one: bool) {
        let dt = dt_s.clamp(0.0, 0.05);
        for i in 0..4 {
            if self.keys[i] == 0 {
                continue;
            }
            let fwd = Self::forward(self.prog[i]);
            let mut raw = self.prog[i] & QUAD_PROG_MASK;
            if fwd {
                let inc = ((dt / in_s) * QUAD_MAX_F)
                    .round()
                    .max(if dt > 0.0 { 1.0 } else { 0.0 }) as u16;
                raw = raw.saturating_add(inc).min(QUAD_PROG_MASK);
                if clear_on_one && raw >= QUAD_PROG_MASK {
                    self.keys[i] = 0;
                    self.prog[i] = 0;
                } else {
                    self.prog[i] = raw | QUAD_FWD_BIT;
                }
            } else {
                let dec = ((dt / out_s) * QUAD_MAX_F)
                    .round()
                    .max(if dt > 0.0 { 1.0 } else { 0.0 }) as u16;
                raw = raw.saturating_sub(dec);
                if raw == 0 {
                    self.keys[i] = 0;
                    self.prog[i] = 0;
                } else {
                    self.prog[i] = raw;
                }
            }
        }
    }

    pub(super) fn snap_all(&mut self, clear_reversed: bool) {
        for i in 0..4 {
            let fwd = Self::forward(self.prog[i]);
            if self.keys[i] != 0 && (fwd || !clear_reversed) {
                self.prog[i] = if fwd {
                    QUAD_PROG_MASK | QUAD_FWD_BIT
                } else {
                    0
                };
            } else {
                self.keys[i] = 0;
                self.prog[i] = 0;
            }
        }
    }

    pub(super) fn hover_set(&mut self, key: u32, instant: bool) -> bool {
        if key == 0 {
            return self.hover_clear(instant);
        }
        let (mut dirty, mut found) = (false, false);
        for i in 0..4 {
            if self.keys[i] == key {
                found = true;
                let fwd = Self::forward(self.prog[i]);
                let raw = self.prog[i] & QUAD_PROG_MASK;
                if !fwd || (instant && raw < QUAD_PROG_MASK) {
                    let next_raw = if instant { QUAD_PROG_MASK } else { raw };
                    self.prog[i] = next_raw | QUAD_FWD_BIT;
                    dirty = true;
                }
            } else if self.keys[i] != 0 && (Self::forward(self.prog[i]) || instant) {
                if instant {
                    self.keys[i] = 0;
                    self.prog[i] = 0;
                } else {
                    self.prog[i] &= QUAD_PROG_MASK;
                }
                dirty = true;
            }
        }
        if !found {
            let mut pick = 0usize;
            let mut best = u16::MAX;
            for i in 0..4 {
                if self.keys[i] == 0 {
                    pick = i;
                    break;
                }
                let raw = self.prog[i] & QUAD_PROG_MASK;
                if raw < best {
                    best = raw;
                    pick = i;
                }
            }
            self.keys[pick] = key;
            self.prog[pick] = Self::pack(if instant { 1.0 } else { 0.0 }, true);
            dirty = true;
        }
        dirty
    }

    pub(super) fn hover_clear(&mut self, instant: bool) -> bool {
        let mut dirty = false;
        for i in 0..4 {
            if self.keys[i] != 0 && (instant || Self::forward(self.prog[i])) {
                if instant {
                    self.keys[i] = 0;
                    self.prog[i] = 0;
                } else {
                    self.prog[i] &= QUAD_PROG_MASK;
                }
                dirty = true;
            }
        }
        dirty
    }

    pub(super) fn hover_val(&self, key: u32) -> f32 {
        if key == 0 {
            return 0.0;
        }
        for i in 0..4 {
            if self.keys[i] == key {
                let p = Self::progress(self.prog[i]);
                return if Self::forward(self.prog[i]) {
                    EaseKind::Enter.sample(p)
                } else {
                    1.0 - EaseKind::Exit.sample(1.0 - p)
                };
            }
        }
        0.0
    }

    pub(super) fn toggle_set(&mut self, key: u32, checked: bool, instant: bool) -> bool {
        if key == 0 {
            return false;
        }
        let target_raw = if checked { QUAD_PROG_MASK } else { 0 };
        for i in 0..4 {
            if self.keys[i] == key {
                let fwd = Self::forward(self.prog[i]);
                let raw = self.prog[i] & QUAD_PROG_MASK;
                let changed = fwd != checked || raw != target_raw;
                if instant {
                    self.keys[i] = 0;
                    self.prog[i] = 0;
                } else {
                    self.prog[i] = if checked { raw | QUAD_FWD_BIT } else { raw };
                }
                return changed;
            }
        }
        if instant {
            return true;
        }
        let mut pick = 0usize;
        let mut best_rem = u32::MAX;
        for i in 0..4 {
            if self.keys[i] == 0 {
                pick = i;
                break;
            }
            let raw = self.prog[i] & QUAD_PROG_MASK;
            let rem = if Self::forward(self.prog[i]) {
                u32::from(QUAD_PROG_MASK - raw)
            } else {
                u32::from(raw)
            };
            if rem < best_rem {
                best_rem = rem;
                pick = i;
            }
        }
        self.keys[pick] = key;
        self.prog[pick] = if checked {
            QUAD_FWD_BIT
        } else {
            QUAD_PROG_MASK
        };
        true
    }

    pub(super) fn toggle_val(&self, key: u32, fallback_checked: bool) -> f32 {
        if key != 0 {
            for i in 0..4 {
                if self.keys[i] == key && Self::forward(self.prog[i]) == fallback_checked {
                    return EaseKind::Move.sample(Self::progress(self.prog[i]));
                }
            }
        }
        if fallback_checked {
            1.0
        } else {
            0.0
        }
    }
}
