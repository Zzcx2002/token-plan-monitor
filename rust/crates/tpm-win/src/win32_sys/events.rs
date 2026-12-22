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
    Move {
        x: i32,
        y: i32,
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
    RButtonUp {
        x: i32,
        y: i32,
    },
    MouseWheel {
        delta: i16,
    },
    KeyDown {
        vk: u16,
    },
    Activate {
        active: bool,
    },
    Close,
}

thread_local! {
    static EVENT_QUEUE: RefCell<VecDeque<(usize, WindowEvent)>> = const { RefCell::new(VecDeque::new()) };
}

pub fn push_window_event(hwnd_key: usize, event: WindowEvent) {
    EVENT_QUEUE.with(|q| {
        let mut q = q.borrow_mut();
        if q.len() < 1024 {
            q.push_back((hwnd_key, event));
        }
    });
}

pub fn drain_window_events(out: &mut Vec<(usize, WindowEvent)>) {
    EVENT_QUEUE.with(|q| {
        let mut q = q.borrow_mut();
        out.extend(q.drain(..));
    });
}
