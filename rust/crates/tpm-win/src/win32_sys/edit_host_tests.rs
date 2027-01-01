#![forbid(unsafe_code)]

use super::*;

fn sample_spec(x_px: i32, w_px: i32, h_px: i32, visible: bool) -> EditFieldSpec {
    EditFieldSpec {
        id: 1,
        x_px,
        y_px: 40,
        w_px,
        h_px,
        frame_w_px: w_px,
        value: String::new(),
        placeholder: String::new(),
        password: false,
        revealed: false,
        visible,
    }
}

#[test]
fn target_font_px_rounds_12dp_scale() {
    assert_eq!(target_edit_font_px(0.5), 11);
    assert_eq!(target_edit_font_px(1.0), 12);
    assert_eq!(target_edit_font_px(1.25), 15);
    assert_eq!(target_edit_font_px(1.5), 18);
    assert_eq!(target_edit_font_px(2.0), 24);
}

#[test]
fn clip_left_px_hides_overlapping_fields_and_preserves_defaults() {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let mut host = EditHost::new();
    assert_eq!(host.clip_left_px, None);
    host.set_clip_left_px(Some(56));
    assert_eq!(host.clip_left_px, Some(56));
    host.sync_fields(ptr::null_mut(), &[sample_spec(10, 120, 24, true)], 1.0);
    host.set_clip_left_px(None);
    assert_eq!(host.clip_left_px, None);

    assert!(EditHost::is_spec_visible_with_clip(
        &sample_spec(-10, 120, 24, true),
        None
    ));
    assert!(!EditHost::is_spec_visible_with_clip(
        &sample_spec(-10, 120, 24, true),
        Some(184)
    ));
    assert!(!EditHost::is_spec_visible_with_clip(
        &sample_spec(183, 120, 24, true),
        Some(184)
    ));
    assert!(EditHost::is_spec_visible_with_clip(
        &sample_spec(184, 120, 24, true),
        Some(184)
    ));
    assert!(EditHost::is_spec_visible_with_clip(
        &sample_spec(200, 120, 24, true),
        Some(184)
    ));
    assert!(!EditHost::is_spec_visible_with_clip(
        &sample_spec(200, 120, 24, false),
        Some(184)
    ));
    assert!(!EditHost::is_spec_visible_with_clip(
        &sample_spec(200, 4, 24, true),
        Some(184)
    ));
    assert!(!EditHost::is_spec_visible_with_clip(
        &sample_spec(200, 120, 4, true),
        Some(184)
    ));
}

#[test]
fn overlay_occlusion_hides_intersecting_specs_and_tracks_focus() {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let mut s_hit = sample_spec(100, 120, 24, true);
    s_hit.id = 10;
    let mut s_miss = sample_spec(300, 120, 24, true);
    s_miss.id = 11;
    let overlay = [[150, 45, 80, 30]];
    assert!(EditHost::spec_intersects_overlays(&s_hit, &overlay));
    assert!(!EditHost::spec_intersects_overlays(&s_miss, &overlay));

    let mut specs = [s_hit, s_miss];
    assert_eq!(
        EditHost::occlude_specs_for_overlays(&mut specs, &overlay),
        1
    );
    assert!(!specs[0].visible);
    assert!(specs[1].visible);

    let mut host = EditHost::new();
    host.set_overlay_rects_px(&overlay);
    assert_eq!(host.overlay_rects_px, overlay);
    host.remember_occluded_focus(10);
    assert_eq!(host.occluded_focus_id, Some(10));
    host.hide_all();
    assert!(host.overlay_rects_px.is_empty());
    assert_eq!(host.occluded_focus_id, None);
}

#[test]
fn take_restored_overlay_focus_clears_when_scrolled_off() {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let mut s = sample_spec(100, 120, 24, true);
    s.id = 10;
    let overlay = [[150, 45, 80, 30]];
    let mut host = EditHost::new();
    host.set_overlay_rects_px(&overlay);
    host.remember_occluded_focus(10);

    // Still occluded by active overlay -> keep remembered ID.
    assert_eq!(host.take_restored_overlay_focus(&[s.clone()]), None);
    assert_eq!(host.occluded_focus_id(), Some(10));

    // Overlay closed while field is scrolled off-screen -> clear ID with no restore.
    host.set_overlay_rects_px(&[]);
    s.visible = false;
    assert_eq!(host.take_restored_overlay_focus(&[s]), None);
    assert_eq!(host.occluded_focus_id(), None);
}
