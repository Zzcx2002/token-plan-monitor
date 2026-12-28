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
