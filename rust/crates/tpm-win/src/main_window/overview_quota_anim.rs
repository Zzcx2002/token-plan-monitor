#![forbid(unsafe_code)]

//! Overview quota bar/ring value spring (`PRESET_CARD_QUOTA: k=310, c=35.21`).
//! Zero bloat on `overview_rings.rs`; silently snaps deltas `< 0.5%` with zero timer arming.

use std::cell::RefCell;

use tpm_core::presentation::motion::SpringTrack;

use crate::state::ViewState;
use crate::surfaces::card::card_anim::PRESET_CARD_QUOTA;

pub const QUOTA_DELTA_THRESHOLD: f32 = 0.5;
pub const MAX_OVERVIEW_QUOTA_SLOTS: usize = 32;

#[derive(Debug, Clone, Copy)]
struct QuotaSlot {
    key: u64,
    track: SpringTrack,
}

impl QuotaSlot {
    const fn empty() -> Self {
        Self {
            key: 0,
            track: SpringTrack::new(0.0),
        }
    }
}

fn quota_slot_key(acc_idx: usize, win_idx: usize, brand_id: &str, label: &str) -> u64 {
    let mut h = 0xcbf2_9ce4_8422_2325_u64;
    for b in (acc_idx as u64).to_le_bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x100_0000_01b3);
    }
    for b in (win_idx as u64).to_le_bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x100_0000_01b3);
    }
    for s in [brand_id, "|", label] {
        for b in s.bytes() {
            h ^= u64::from(b);
            h = h.wrapping_mul(0x100_0000_01b3);
        }
    }
    h.max(1)
}

#[derive(Debug, Clone, Copy)]
pub struct OverviewQuotaAnimState {
    slots: [QuotaSlot; MAX_OVERVIEW_QUOTA_SLOTS],
}

impl Default for OverviewQuotaAnimState {
    fn default() -> Self {
        Self::new()
    }
}

impl OverviewQuotaAnimState {
    pub const fn new() -> Self {
        Self {
            slots: [QuotaSlot::empty(); MAX_OVERVIEW_QUOTA_SLOTS],
        }
    }

    pub fn is_active(&self) -> bool {
        self.slots.iter().any(|s| s.key != 0 && s.track.is_active())
    }

    pub fn snap_all(&mut self) {
        for s in &mut self.slots {
            if s.key != 0 {
                s.track.snap(s.track.target());
            }
        }
    }

    #[cfg(test)]
    pub fn clear(&mut self) {
        self.slots = [QuotaSlot::empty(); MAX_OVERVIEW_QUOTA_SLOTS];
    }

    /// Synchronize quota targets from `state`. Arms spring ONLY when delta `>= 0.5%`.
    pub fn sync_from_state(&mut self, state: &ViewState, instant: bool) -> bool {
        let mut armed = false;
        let mut seen = [false; MAX_OVERVIEW_QUOTA_SLOTS];
        for (ai, acc) in state.accounts.iter().enumerate() {
            for (wi, w) in acc.windows.iter().enumerate() {
                let key = quota_slot_key(ai, wi, &acc.brand_id, &w.label);
                let target = (100.0 - w.used_percent).clamp(0.0, 100.0) as f32;
                if let Some((idx, s)) = self
                    .slots
                    .iter_mut()
                    .enumerate()
                    .find(|(_, s)| s.key == key)
                {
                    seen[idx] = true;
                    if instant {
                        s.track.snap(target);
                    } else if (target - s.track.target()).abs() >= QUOTA_DELTA_THRESHOLD
                        || s.track.is_active()
                    {
                        if s.track.set_target(target, false) {
                            armed = true;
                        }
                    } else {
                        // Silent zero-timer snap on `< 0.5%` delta.
                        s.track.snap(target);
                    }
                } else if let Some((idx, s)) =
                    self.slots.iter_mut().enumerate().find(|(_, s)| s.key == 0)
                {
                    seen[idx] = true;
                    s.key = key;
                    s.track.snap(target);
                }
            }
        }
        for (idx, s) in self.slots.iter_mut().enumerate() {
            if !seen[idx] && s.key != 0 {
                *s = QuotaSlot::empty();
            }
        }
        armed || self.is_active()
    }

    pub fn step(&mut self, dt_s: f32) -> bool {
        let dt = dt_s.clamp(0.0, 0.05);
        for s in &mut self.slots {
            if s.key != 0 && s.track.is_active() {
                s.track.step(dt, PRESET_CARD_QUOTA);
            }
        }
        self.is_active()
    }

    pub fn value_for(
        &self,
        acc_idx: usize,
        win_idx: usize,
        brand_id: &str,
        label: &str,
        fallback: f64,
    ) -> (f64, bool) {
        let key = quota_slot_key(acc_idx, win_idx, brand_id, label);
        self.slots
            .iter()
            .find(|s| s.key == key)
            .map_or((fallback, false), |s| {
                (
                    f64::from(s.track.value().clamp(0.0, 100.0)),
                    s.track.is_active(),
                )
            })
    }
}

thread_local! {
    static FRAME_QUOTA: RefCell<Option<OverviewQuotaAnimState>> = const { RefCell::new(None) };
}

pub(crate) struct OverviewQuotaFrameGuard(Option<OverviewQuotaAnimState>);

impl OverviewQuotaFrameGuard {
    pub(crate) fn enter(snapshot: OverviewQuotaAnimState) -> Self {
        Self(FRAME_QUOTA.with(|c| c.replace(Some(snapshot))))
    }
}

impl Drop for OverviewQuotaFrameGuard {
    fn drop(&mut self) {
        FRAME_QUOTA.with(|c| c.replace(self.0));
    }
}

pub(crate) fn frame_rem_for(
    acc_idx: usize,
    win_idx: usize,
    brand_id: &str,
    label: &str,
    fallback: f64,
) -> f64 {
    FRAME_QUOTA.with(|c| {
        c.borrow().as_ref().map_or(fallback, |st| {
            st.value_for(acc_idx, win_idx, brand_id, label, fallback).0
        })
    })
}

pub(crate) fn frame_account_animating(acc_idx: usize, acc: &crate::state::PlanAccountView) -> bool {
    FRAME_QUOTA.with(|c| {
        c.borrow().as_ref().is_some_and(|st| {
            acc.windows.iter().enumerate().any(|(wi, w)| {
                let fb = (100.0 - w.used_percent).clamp(0.0, 100.0);
                st.value_for(acc_idx, wi, &acc.brand_id, &w.label, fb).1
            })
        })
    })
}
