#![forbid(unsafe_code)]

use super::coalesce_events;
use crate::win32_sys::events::WindowEvent;

#[test]
fn coalesce_merges_wheel_burst_moves_and_duplicate_wake_with_barriers() {
    let mut evs: Vec<(usize, WindowEvent)> = Vec::new();
    for _ in 0..20 {
        evs.push((10, WindowEvent::MouseWheel { delta: -120 }));
    }
    evs.push((10, WindowEvent::Wake));
    evs.push((10, WindowEvent::Wake));
    evs.push((20, WindowEvent::MouseMove { x: 1, y: 2 }));
    evs.push((20, WindowEvent::MouseMove { x: 5, y: 6 }));
    evs.push((20, WindowEvent::LButtonDown { x: 5, y: 6 }));
    evs.push((20, WindowEvent::MouseMove { x: 9, y: 10 }));
    evs.push((20, WindowEvent::MouseMove { x: 12, y: 15 }));
    evs.push((20, WindowEvent::KeyDown { vk: 0x0D }));
    evs.push((10, WindowEvent::MouseWheel { delta: 120 }));

    coalesce_events(&mut evs);
    assert_eq!(evs.len(), 7);
    assert!(matches!(
        evs[0],
        (10, WindowEvent::MouseWheel { delta: -2400 })
    ));
    assert!(matches!(evs[1], (10, WindowEvent::Wake)));
    assert!(matches!(
        evs[2],
        (20, WindowEvent::MouseMove { x: 5, y: 6 })
    ));
    assert!(matches!(
        evs[3],
        (20, WindowEvent::LButtonDown { x: 5, y: 6 })
    ));
    assert!(matches!(
        evs[4],
        (20, WindowEvent::MouseMove { x: 12, y: 15 })
    ));
    assert!(matches!(evs[5], (20, WindowEvent::KeyDown { vk: 0x0D })));
    assert!(matches!(
        evs[6],
        (10, WindowEvent::MouseWheel { delta: 120 })
    ));
}

#[test]
fn wheel_flushes_before_click_and_key_barriers_without_cancellation() {
    let mut trace: Vec<String> = Vec::new();
    let events = vec![
        (10, WindowEvent::MouseWheel { delta: -120 }),
        (10, WindowEvent::LButtonDown { x: 40, y: 80 }),
        (10, WindowEvent::MouseWheel { delta: 120 }),
    ];
    super::dispatch_with_wheel_barriers(events, 10, 20, |hwnd, ev| {
        trace.push(format!("{hwnd}:{ev:?}"));
    });
    assert_eq!(
        trace,
        vec![
            "10:MouseWheel { delta: -120 }",
            "10:LButtonDown { x: 40, y: 80 }",
            "10:MouseWheel { delta: 120 }",
        ]
    );
}

#[test]
fn coalesce_size_collapses_same_hwnd_isolates_other_and_respects_all_five_barriers() {
    let mut same_and_cross = vec![
        (
            10,
            WindowEvent::Size {
                width: 800,
                height: 600,
            },
        ),
        (
            10,
            WindowEvent::Size {
                width: 900,
                height: 650,
            },
        ),
        (
            20,
            WindowEvent::Size {
                width: 320,
                height: 200,
            },
        ),
        (
            20,
            WindowEvent::Size {
                width: 360,
                height: 220,
            },
        ),
        (
            10,
            WindowEvent::Size {
                width: 1000,
                height: 700,
            },
        ),
    ];
    coalesce_events(&mut same_and_cross);
    assert_eq!(
        same_and_cross,
        vec![
            (
                10,
                WindowEvent::Size {
                    width: 900,
                    height: 650
                }
            ),
            (
                20,
                WindowEvent::Size {
                    width: 360,
                    height: 220
                }
            ),
            (
                10,
                WindowEvent::Size {
                    width: 1000,
                    height: 700
                }
            ),
        ]
    );

    let barriers = [
        WindowEvent::EnterSizeMove,
        WindowEvent::ExitSizeMove,
        WindowEvent::DpiChanged {
            dpi: 120,
            rect: (0, 0, 920, 640),
        },
        WindowEvent::Close,
        WindowEvent::Destroy,
    ];
    for barrier in barriers {
        let mut evs = vec![
            (
                10,
                WindowEvent::Size {
                    width: 800,
                    height: 600,
                },
            ),
            (10, barrier.clone()),
            (
                10,
                WindowEvent::Size {
                    width: 900,
                    height: 640,
                },
            ),
        ];
        coalesce_events(&mut evs);
        assert_eq!(evs.len(), 3, "barrier {barrier:?} must split size segments");
        assert_eq!(
            evs[0],
            (
                10,
                WindowEvent::Size {
                    width: 800,
                    height: 600
                }
            )
        );
        assert_eq!(evs[1], (10, barrier));
        assert_eq!(
            evs[2],
            (
                10,
                WindowEvent::Size {
                    width: 900,
                    height: 640
                }
            )
        );
    }
}
