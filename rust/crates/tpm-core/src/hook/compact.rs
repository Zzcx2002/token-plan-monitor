#![forbid(unsafe_code)]

use std::io::Read;

pub const MAX_HOOK_STDIN_BYTES: usize = 256 * 1024;
pub const MAX_HOOK_STREAM_BYTES: usize = 16 * 1024 * 1024;
const MAX_COMPACT_STR_BYTES: usize = 512;

/// Read bounded hook stdin, compacting >512-byte JSON strings when input exceeds 256 KiB
/// so trailing keys (like `session_id`) survive without retaining large tool payloads.
/// Returns `(text, truncated)`.
pub fn read_bounded_stdin_from<R: Read>(mut reader: R) -> (String, bool) {
    let mut first = vec![0u8; MAX_HOOK_STDIN_BYTES + 1];
    let mut filled = 0usize;
    while filled < first.len() {
        match reader.read(&mut first[filled..]) {
            Ok(0) => break,
            Ok(n) => filled += n,
            Err(_) => break,
        }
    }
    first.truncate(filled);
    if first.len() <= MAX_HOOK_STDIN_BYTES {
        return (String::from_utf8_lossy(&first).into_owned(), false);
    }

    let mut compactor = JsonStringCompactor::new(MAX_HOOK_STDIN_BYTES);
    let mut total_read = first.len();
    if compactor.feed(&first) {
        return (compactor.finish(), true);
    }

    let mut chunk = vec![0u8; 64 * 1024];
    while total_read < MAX_HOOK_STREAM_BYTES {
        let to_read = chunk.len().min(MAX_HOOK_STREAM_BYTES - total_read);
        match reader.read(&mut chunk[..to_read]) {
            Ok(0) => return (compactor.finish(), false),
            Ok(n) => {
                total_read += n;
                if compactor.feed(&chunk[..n]) {
                    return (compactor.finish(), true);
                }
            }
            Err(_) => return (compactor.finish(), true),
        }
    }
    (compactor.finish(), true)
}

/// Apply the same compaction/truncation policy to an in-memory stdin override string.
pub fn compact_or_bound_str(raw: &str) -> (String, bool) {
    if raw.len() <= MAX_HOOK_STDIN_BYTES {
        return (raw.to_string(), false);
    }
    read_bounded_stdin_from(raw.as_bytes())
}

struct JsonStringCompactor {
    out: Vec<u8>,
    max_out: usize,
    in_str: bool,
    escaped: bool,
    str_buf: Vec<u8>,
    str_len: usize,
}

impl JsonStringCompactor {
    fn new(max_out: usize) -> Self {
        Self {
            out: Vec::with_capacity(4096),
            max_out,
            in_str: false,
            escaped: false,
            str_buf: Vec::with_capacity(MAX_COMPACT_STR_BYTES + 2),
            str_len: 0,
        }
    }

    /// Feed bytes into the compactor. Returns `true` if `max_out` was exceeded (truncated).
    fn feed(&mut self, bytes: &[u8]) -> bool {
        for &b in bytes {
            if !self.in_str {
                if self.out.len() >= self.max_out {
                    return true;
                }
                self.out.push(b);
                if b == b'"' {
                    self.in_str = true;
                    self.escaped = false;
                    self.str_buf.clear();
                    self.str_len = 0;
                }
            } else if self.escaped {
                self.escaped = false;
                if self.str_len <= MAX_COMPACT_STR_BYTES {
                    self.str_buf.push(b);
                }
                self.str_len = self.str_len.saturating_add(1);
            } else if b == b'\\' {
                self.escaped = true;
                if self.str_len <= MAX_COMPACT_STR_BYTES {
                    self.str_buf.push(b);
                }
                self.str_len = self.str_len.saturating_add(1);
            } else if b == b'"' {
                if self.str_len <= MAX_COMPACT_STR_BYTES {
                    if self.out.len() + self.str_buf.len() + 1 > self.max_out {
                        return true;
                    }
                    self.out.extend_from_slice(&self.str_buf);
                    self.out.push(b'"');
                } else {
                    if self.out.len() + 1 > self.max_out {
                        return true;
                    }
                    self.out.push(b'"');
                }
                self.in_str = false;
                self.str_buf.clear();
                self.str_len = 0;
            } else {
                if self.str_len < MAX_COMPACT_STR_BYTES {
                    self.str_buf.push(b);
                } else if self.str_len == MAX_COMPACT_STR_BYTES {
                    self.str_buf.clear();
                }
                self.str_len = self.str_len.saturating_add(1);
            }
        }
        false
    }

    fn finish(self) -> String {
        String::from_utf8_lossy(&self.out).into_owned()
    }
}
