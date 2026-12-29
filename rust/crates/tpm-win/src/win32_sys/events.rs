#![forbid(unsafe_code)]

//! Thread-local UI event queue bridging `wnd_proc` to `#![forbid(unsafe_code)]` surface code.

use std::cell::RefCell;
use std::collections::VecDeque;

/// Strongly-typed Win32 events dispatched from `wnd_proc`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WindowEvent {
    Wake,
    TrayCallback {
        msg: u32,
    },
    TaskbarCreated,
    Timer {
        id: usize,
    },
    ThemeChanged,
    MotionSettingChanged,
    PowerResume,
    SessionUnlock,
    DisplayChanged,
    DpiChanged {
        dpi: u32,
        rect: (i32, i32, i32, i32),
    },
    EnterSizeMove,
    ExitSizeMove,
    Size {
        width: i32,
        height: i32,
    },
    MouseMove {
        x: i32,
        y: i32,
    },
    MouseLeave,
    LButtonDown {
        x: i32,
        y: i32,
    },
    LButtonUp {
        x: i32,
        y: i32,
    },
    LButtonDblClk {
        x: i32,
        y: i32,
    },
    RButtonUp {
        x: i32,
        y: i32,
    },
    ContextMenu {
        x: i32,
        y: i32,
    },
    MouseWheel {
        delta: i16,
    },
    KeyDown {
        vk: u16,
    },
    EditChanged {
        id: u16,
    },
    EditBlur {
        id: u16,
    },
    Activate {
        active: bool,
    },
    KillFocus,
    CaptureChanged,
    Close,
    Destroy,
}

/// Synchronous Win32 modal resize loop notification emitted while `SC_SIZE` / `SC_MOVE` runs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModalResizeEvent {
    EnterSizeMove {
        hwnd_key: usize,
    },
    Size {
        hwnd_key: usize,
        width: i32,
        height: i32,
    },
    ExitSizeMove {
        hwnd_key: usize,
    },
}

pub const MAX_EVENT_QUEUE: usize = 256;

thread_local! {
    static EVENT_QUEUE: RefCell<VecDeque<(usize, WindowEvent)>> = const { RefCell::new(VecDeque::new()) };
}

/// Push a Win32 event into the bounded queue.
/// Duplicate `Wake` events for the same `hwnd_key` are coalesced to avoid burst flooding.
pub fn push_window_event(hwnd_key: usize, event: WindowEvent) {
    EVENT_QUEUE.with(|q| {
        let mut q = q.borrow_mut();
        if matches!(event, WindowEvent::Wake)
            && q.iter()
                .any(|(k, e)| *k == hwnd_key && matches!(e, WindowEvent::Wake))
        {
            return;
        }
        if matches!(event, WindowEvent::PowerResume)
            && q.iter().any(|(_, e)| matches!(e, WindowEvent::PowerResume))
        {
            return;
        }
        if matches!(event, WindowEvent::SessionUnlock)
            && q.iter()
                .any(|(_, e)| matches!(e, WindowEvent::SessionUnlock))
        {
            return;
        }
        if q.len() >= MAX_EVENT_QUEUE {
            // Prefer evicting an older coalescible high-frequency MouseMove before dropping control events.
            if let Some(pos) = q
                .iter()
                .position(|(_, e)| matches!(e, WindowEvent::MouseMove { .. }))
            {
                q.remove(pos);
            } else {
                q.pop_front();
            }
        }
        q.push_back((hwnd_key, event));
    });
}

pub fn drain_window_events(out: &mut Vec<(usize, WindowEvent)>) {
    EVENT_QUEUE.with(|q| {
        let mut q = q.borrow_mut();
        out.extend(q.drain(..));
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_queue_coalesces_wake_and_enforces_bound() {
        let mut buf = Vec::new();
        drain_window_events(&mut buf);
        for _ in 0..50 {
            push_window_event(1, WindowEvent::Wake);
        }
        buf.clear();
        drain_window_events(&mut buf);
        assert_eq!(buf.len(), 1);
        assert_eq!(buf[0], (1, WindowEvent::Wake));

        for i in 0..(MAX_EVENT_QUEUE + 80) {
            push_window_event(2, WindowEvent::MouseMove { x: i as i32, y: 0 });
        }
        buf.clear();
        drain_window_events(&mut buf);
        assert_eq!(buf.len(), MAX_EVENT_QUEUE);
    }
}
