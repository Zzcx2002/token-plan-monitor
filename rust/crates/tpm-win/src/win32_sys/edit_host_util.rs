//! Helper utilities extracted from `edit_host.rs` to keep it under 600 LOC.

use super::dynload_ui::user32_ui;

/// Check if either Shift key is currently held down (for `Shift+Tab` reverse focus loop).
pub fn is_shift_down() -> bool {
    if let Some(u) = user32_ui() {
        // SAFETY: `GetAsyncKeyState(VK_SHIFT)` is read-only and safe on any thread.
        return unsafe { ((u.get_async_key_state)(0x10) as u16) & 0x8000 != 0 };
    }
    false
}

/// Check if either Control key is currently held down (for `Ctrl+1..4` / `Ctrl+R`).
pub fn is_ctrl_down() -> bool {
    if let Some(u) = user32_ui() {
        // SAFETY: `GetAsyncKeyState(VK_CONTROL)` is read-only and safe on any thread.
        return unsafe { ((u.get_async_key_state)(0x11) as u16) & 0x8000 != 0 };
    }
    false
}

#[cfg(test)]
mod tests {
    use std::collections::VecDeque;

    use crate::win32_sys::edit_host::consume_programmatic_echo;

    #[test]
    fn programmatic_en_change_echo_queue_suppresses_sync_and_async_without_dropping_user_input() {
        let mut q = VecDeque::new();
        q.push_back("alpha".to_string());
        q.push_back("beta".to_string());
        // Delayed async echo for the second programmatic write clears both queued echoes.
        assert!(consume_programmatic_echo(&mut q, "beta"));
        assert!(q.is_empty());
        // Real user IME edit arrives right afterward and must NOT be dropped.
        assert!(!consume_programmatic_echo(&mut q, "你好"));
    }
}
