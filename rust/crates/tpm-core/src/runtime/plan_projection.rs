#![forbid(unsafe_code)]

//! Burn-rate / ETA `Tiny-Projection` helpers and user `plan_tier_override` hydration (D-60c).
//! Strict divide-by-zero, negative-elapsed, and cold-window guards: NEVER emits `NaN` or `Inf`.

use chrono::{DateTime, Utc};
use serde_json::Value;

use crate::providers::models::sanitize_plan_tier_override;
use crate::runtime::state::PlanAccountView;
use crate::schema::config::PlanAccountConfig;

pub const MIN_PROJECTION_ELAPSED_SECS: i64 = 300;
pub const MAX_PROJECTION_ETA_SECS: u64 = 365 * 86_400;

/// Projected window burn rate (`%/h`), ETA to exhaustion, and elapsed fraction `[0, 1]`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BurnRateProjection {
    pub rate_pct_per_hour: f64,
    pub eta_seconds: Option<u64>,
    pub time_progress: Option<f64>,
}

/// Canonical quota window duration in seconds.
pub fn window_duration_secs(kind: &str) -> Option<i64> {
    match kind.trim() {
        "five_hour" => Some(18_000),
        "weekly" | "seven_day" => Some(604_800),
        "monthly" => Some(2_592_000),
        _ => None,
    }
}

/// Elapsed fraction in `[0.0, 1.0]` when `0 < remaining <= duration`; otherwise `None`.
pub fn window_time_progress(
    kind: &str,
    reset_at: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> Option<f64> {
    let duration = window_duration_secs(kind)?;
    if duration <= 0 {
        return None;
    }
    let remaining = (reset_at? - now).num_seconds();
    if remaining <= 0 || remaining > duration {
        return None;
    }
    let progress = (duration - remaining) as f64 / duration as f64;
    progress.is_finite().then(|| progress.clamp(0.0, 1.0))
}

/// Compute burn rate (`%/h`) and ETA from current window usage and reset timestamp.
pub fn project_window_burn_rate(
    kind: &str,
    used_percent: f64,
    reset_at: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> Option<BurnRateProjection> {
    if !used_percent.is_finite() {
        return None;
    }
    let duration = window_duration_secs(kind)?;
    if duration <= 0 {
        return None;
    }
    let remaining = (reset_at? - now).num_seconds();
    if remaining <= 0 {
        return None;
    }
    let elapsed = duration - remaining;
    if elapsed < MIN_PROJECTION_ELAPSED_SECS {
        return None;
    }
    let used = used_percent.clamp(0.0, 100.0);
    if used <= 0.0 {
        return None;
    }
    let elapsed_hours = elapsed as f64 / 3600.0;
    if !elapsed_hours.is_finite() || elapsed_hours <= 0.0 {
        return None;
    }
    let rate = used / elapsed_hours;
    if !rate.is_finite() || rate <= 0.0 {
        return None;
    }
    let eta_seconds = if used >= 100.0 {
        Some(0)
    } else {
        let raw = ((100.0 - used) / rate) * 3600.0;
        (raw.is_finite() && raw >= 0.0 && raw <= MAX_PROJECTION_ETA_SECS as f64)
            .then(|| raw.round() as u64)
    };
    let time_progress = window_time_progress(kind, reset_at, now);
    Some(BurnRateProjection {
        rate_pct_per_hour: rate,
        eta_seconds,
        time_progress,
    })
}

/// Compute burn rate (`%/h`) and ETA from two ordered usage samples.
pub fn project_sample_burn_rate(
    start_epoch_secs: i64,
    start_used_pct: f64,
    end_epoch_secs: i64,
    end_used_pct: f64,
) -> Option<BurnRateProjection> {
    if !start_used_pct.is_finite() || !end_used_pct.is_finite() {
        return None;
    }
    let elapsed = end_epoch_secs.checked_sub(start_epoch_secs)?;
    if elapsed < MIN_PROJECTION_ELAPSED_SECS {
        return None;
    }
    let delta_used = end_used_pct.clamp(0.0, 100.0) - start_used_pct.clamp(0.0, 100.0);
    if !delta_used.is_finite() || delta_used <= 0.0 {
        return None;
    }
    let elapsed_hours = elapsed as f64 / 3600.0;
    if !elapsed_hours.is_finite() || elapsed_hours <= 0.0 {
        return None;
    }
    let rate = delta_used / elapsed_hours;
    if !rate.is_finite() || rate <= 0.0 {
        return None;
    }
    let end_used = end_used_pct.clamp(0.0, 100.0);
    let eta_seconds = if end_used >= 100.0 {
        Some(0)
    } else {
        let raw = ((100.0 - end_used) / rate) * 3600.0;
        (raw.is_finite() && raw >= 0.0 && raw <= MAX_PROJECTION_ETA_SECS as f64)
            .then(|| raw.round() as u64)
    };
    Some(BurnRateProjection {
        rate_pct_per_hour: rate,
        eta_seconds,
        time_progress: None,
    })
}

/// Apply `PlanAccountConfig.extra["plan_tier_override"]` and enforce Gate 0 for source-absent plans.
pub fn apply_plan_tier_override(view: &mut PlanAccountView, cfg: &PlanAccountConfig) {
    if let Some(tier) = cfg
        .extra
        .get("plan_tier_override")
        .and_then(Value::as_str)
        .and_then(sanitize_plan_tier_override)
    {
        view.plan_tier = Some(tier);
        view.plan_tier_source = Some("user".to_string());
        return;
    }
    if cfg.provider == "volcengine"
        && cfg.plan_scope == "coding_plan"
        && view.plan_tier_source.as_deref() == Some("parsed")
    {
        view.plan_tier = None;
        view.plan_tier_source = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
    use crate::providers::models::{QuotaWindow, UsageSnapshot};
    use crate::runtime::collector_live::query_antigravity_with_cli;
    use crate::runtime::collector_local_providers::LocalProviderAccountCache;
    use crate::runtime::collector_plan_view::snapshot_to_plan_view;
    use chrono::Duration;
    use std::collections::BTreeMap;
    use std::sync::atomic::AtomicBool;

    fn utc(iso: &str) -> DateTime<Utc> {
        DateTime::parse_from_rfc3339(iso)
            .map(|d| d.with_timezone(&Utc))
            .unwrap_or_else(|_| Utc::now())
    }

    #[test]
    fn burn_rate_and_eta_cover_normal_and_guards() {
        let now = utc("2026-12-30T10:00:00Z");
        // 5h window with 3h left => 2h elapsed, 40% used => 20%/h, ETA = 3h = 10800s.
        let p = project_window_burn_rate("five_hour", 40.0, Some(now + Duration::hours(3)), now);
        assert!(p.is_some());
        if let Some(proj) = p {
            assert!((proj.rate_pct_per_hour - 20.0).abs() < 1e-9);
            assert_eq!(proj.eta_seconds, Some(10_800));
            assert!(proj.time_progress.is_some_and(|t| (t - 0.4).abs() < 1e-9));
        }
        // Exhausted window yields ETA == 0.
        let exh = project_window_burn_rate("weekly", 100.0, Some(now + Duration::days(4)), now);
        assert!(exh.is_some_and(|x| x.eta_seconds == Some(0) && x.rate_pct_per_hour.is_finite()));
        // Monthly window happy path.
        let mo = project_window_burn_rate("monthly", 25.0, Some(now + Duration::days(15)), now);
        assert!(mo.is_some_and(|x| x.rate_pct_per_hour.is_finite() && x.eta_seconds.is_some()));
        // Zero burn, cold window, negative elapsed, expired, unknown kind, non-finite inputs => None.
        assert_eq!(
            project_window_burn_rate("five_hour", 0.0, Some(now + Duration::hours(3)), now),
            None
        );
        assert_eq!(
            project_window_burn_rate(
                "five_hour",
                10.0,
                Some(now + Duration::seconds(18_000 - 120)),
                now
            ),
            None
        );
        assert_eq!(
            project_window_burn_rate("five_hour", 10.0, Some(now + Duration::hours(6)), now),
            None
        );
        assert_eq!(
            project_window_burn_rate("five_hour", 10.0, Some(now), now),
            None
        );
        assert_eq!(project_window_burn_rate("five_hour", 10.0, None, now), None);
        assert_eq!(
            project_window_burn_rate("unknown", 10.0, Some(now + Duration::hours(2)), now),
            None
        );
        for bad in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY, -5.0] {
            assert_eq!(
                project_window_burn_rate("five_hour", bad, Some(now + Duration::hours(2)), now),
                None
            );
        }
        assert_eq!(
            window_time_progress("five_hour", Some(now + Duration::hours(6)), now),
            None
        );
        assert_eq!(window_time_progress("five_hour", Some(now), now), None);

        // Sample-pair burn rate.
        let sp = project_sample_burn_rate(1_000, 10.0, 4_600, 25.0);
        assert!(sp.is_some_and(|x| (x.rate_pct_per_hour - 15.0).abs() < 1e-9));
        assert_eq!(project_sample_burn_rate(1_000, 10.0, 1_100, 25.0), None);
        assert_eq!(project_sample_burn_rate(4_600, 10.0, 1_000, 25.0), None);
        assert_eq!(project_sample_burn_rate(1_000, 30.0, 4_600, 30.0), None);
        assert_eq!(project_sample_burn_rate(1_000, f64::NAN, 4_600, 25.0), None);
    }

    #[test]
    fn override_priority_and_headless_agy_stale_cache_guard() {
        let mut extra = BTreeMap::new();
        extra.insert(
            "plan_tier_override".to_string(),
            Value::String("  ultra ".into()),
        );
        let cfg_user = PlanAccountConfig {
            account_id: "v1".into(),
            provider: "volcengine".into(),
            region: "cn-beijing".into(),
            label: "Volc".into(),
            enabled: true,
            plan_scope: "coding_plan".into(),
            extra,
        };
        let mut view = PlanAccountView {
            plan_tier: Some("Pro".into()),
            plan_tier_source: Some("parsed".into()),
            ..Default::default()
        };
        apply_plan_tier_override(&mut view, &cfg_user);
        assert_eq!(view.plan_tier.as_deref(), Some("Ultra"));
        assert_eq!(view.plan_tier_source.as_deref(), Some("user"));

        let mut blank_extra = BTreeMap::new();
        blank_extra.insert(
            "plan_tier_override".to_string(),
            Value::String("   ".into()),
        );
        let cfg_volc_coding = PlanAccountConfig {
            extra: blank_extra,
            ..cfg_user.clone()
        };
        let mut parsed_coding = PlanAccountView {
            plan_tier: Some("Pro".into()),
            plan_tier_source: Some("parsed".into()),
            ..Default::default()
        };
        apply_plan_tier_override(&mut parsed_coding, &cfg_volc_coding);
        assert_eq!(parsed_coding.plan_tier, None);
        assert_eq!(parsed_coding.plan_tier_source, None);

        // Stale Tier 1 cached plan name must NOT leak into headless agy fallback view.
        struct FailTransport;
        impl HttpTransport for FailTransport {
            fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
                Err(HttpError::ConnectionReset("offline".into()))
            }
        }
        let now = utc("2026-12-30T10:00:00Z");
        let mut cache = LocalProviderAccountCache::default();
        cache.remember_plan_name(1234, 8443, "Google AI Ultra".into());
        let stop = AtomicBool::new(false);
        let res = query_antigravity_with_cli(
            FailTransport,
            &[],
            "all",
            Some(&mut cache),
            &stop,
            now,
            |ts| {
                let w = QuotaWindow::new(
                    "five_hour",
                    20.0,
                    Some(ts + Duration::hours(3)),
                    Some(100.0),
                    Some(20.0),
                    None,
                )?;
                UsageSnapshot::new("antigravity_plan", Some("Antigravity".into()), ts, vec![w])
            },
        );
        assert!(res.is_ok());
        if let Ok(snap) = res {
            let v = snapshot_to_plan_view("ag1", "Antigravity", "antigravity", &snap, 10.0, now);
            assert_eq!(v.plan_name.as_deref(), Some("Antigravity"));
            assert_eq!(v.plan_tier, None);
            assert_eq!(v.plan_tier_source, None);
            assert_eq!(v.windows[0].quota, Some(100.0));
            assert_eq!(v.windows[0].used, Some(20.0));
            assert!(v.windows[0]
                .burn_rate_pct_per_hour
                .is_some_and(|r| (r - 10.0).abs() < 1e-9));
        }
    }
}
