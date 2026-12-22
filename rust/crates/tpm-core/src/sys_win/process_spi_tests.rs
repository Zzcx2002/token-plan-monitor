use super::*;

#[test]
fn enumerates_self_pid_and_steady_state_zero_open_process() -> CoreResult<()> {
    let self_pid = std::process::id();
    let self_exe = std::env::current_exe()
        .ok()
        .and_then(|p| {
            p.file_name()
                .map(|n| normalize_win_exe(&n.to_string_lossy()))
        })
        .unwrap_or_default();
    assert!(!self_exe.is_empty());

    let mut candidates = HashSet::new();
    candidates.insert(self_exe);

    let mut sampler = SpiProcessSampler::new();
    let first = sampler.poll(&candidates, None)?;
    assert!(first.iter().any(|r| r.pid == self_pid));
    assert!(
        sampler.last_stats().open_process_calls >= 1,
        "first poll must resolve cmdline for self candidate"
    );

    let second = sampler.poll(&candidates, None)?;
    assert!(second.iter().any(|r| r.pid == self_pid));
    assert_eq!(
        sampler.last_stats().open_process_calls,
        0,
        "steady-state poll must perform zero OpenProcess calls"
    );
    assert!(sampler.last_stats().cmdline_cache_hits >= 1);
    Ok(())
}

#[test]
fn empty_candidates_perform_zero_open_process() -> CoreResult<()> {
    let mut sampler = SpiProcessSampler::new();
    let rows = sampler.poll(&HashSet::new(), None)?;
    assert!(!rows.is_empty());
    assert_eq!(sampler.last_stats().open_process_calls, 0);
    Ok(())
}

#[test]
fn cmdline_cache_enforces_1024_hard_cap() {
    let mut cache = HashMap::new();
    let base = Instant::now();
    for i in 0..1500_u32 {
        insert_cmdline_bounded(
            &mut cache,
            (i, 1),
            format!("cmd-{i}"),
            base + Duration::from_millis(i as u64),
            CMDLINE_CACHE_TTL,
        );
    }
    assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
    assert_eq!(MAX_CMDLINE_CACHE_ENTRIES, 1024);
    assert!(!cache.contains_key(&(0, 1)));
    assert!(!cache.contains_key(&(475, 1)));
    assert!(cache.contains_key(&(476, 1)));
    assert!(cache.contains_key(&(1499, 1)));
    insert_cmdline_bounded(
        &mut cache,
        (1499, 1),
        "updated".to_string(),
        base + Duration::from_millis(2000),
        CMDLINE_CACHE_TTL,
    );
    assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
    assert_eq!(
        cache.get(&(1499, 1)).map(|e| e.value.as_str()),
        Some("updated")
    );
}

#[test]
fn cmdline_cache_evicts_expired_before_oldest_fresh() {
    let mut cache = HashMap::new();
    let base = Instant::now();
    let ttl = Duration::from_secs(10);
    insert_cmdline_bounded(&mut cache, (1, 1), "expired".to_string(), base, ttl);
    for i in 2..=MAX_CMDLINE_CACHE_ENTRIES as u32 {
        insert_cmdline_bounded(
            &mut cache,
            (i, 1),
            format!("fresh-{i}"),
            base + Duration::from_secs(10) + Duration::from_micros(i as u64),
            ttl,
        );
    }
    insert_cmdline_bounded(
        &mut cache,
        (9999, 1),
        "newest".to_string(),
        base + Duration::from_secs(15),
        ttl,
    );
    assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
    assert!(!cache.contains_key(&(1, 1)));
    assert!(cache.contains_key(&(2, 1)));
    assert!(cache.contains_key(&(9999, 1)));
}

#[test]
fn monotonic_delta_is_non_negative_and_tracks_elapsed() {
    let t0 = Instant::now();
    assert_eq!(monotonic_delta_100ns(None, t0), 0);
    let t1 = t0 + std::time::Duration::from_millis(250);
    assert_eq!(monotonic_delta_100ns(Some(t0), t1), 2_500_000);
    assert_eq!(monotonic_delta_100ns(Some(t1), t0), 0);
}
