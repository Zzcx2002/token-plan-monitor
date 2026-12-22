#![forbid(unsafe_code)]

//! Incremental byte-level SSE usage accumulator supporting OpenAI Chat
//! Completions, OpenAI Responses API, and Anthropic `message_start` +
//! `message_delta` streams.
//!
//! Handles arbitrary UTF-8 multi-byte splits, `\r\n`/`\n` splits across chunks,
//! bounded 64 KiB rolling tail extraction for `data:` lines exceeding 512 KiB,
//! and aborted-stream billing suppression (parity with `_SSEUsageAccumulator`).

use serde_json::Value;

use crate::metered::proxy::parser::{extract_usage_from_payload, extract_usage_from_tail};
use crate::schema::metered_ledger::TokenUsageBreakdown;

pub const MAX_SSE_LINE_BYTES: usize = 512 * 1024;
pub const SSE_ROLLING_TAIL_BYTES: usize = 64 * 1024;

/// Streaming SSE usage state machine operating strictly on raw bytes until `\n`.
#[derive(Debug, Clone)]
pub struct SseUsageAccumulator {
    pub model: Option<String>,
    pub input_tokens: i64,
    pub output_tokens: i64,
    pub cache_read_tokens: i64,
    pub cache_write_tokens: i64,
    pub reasoning_tokens: i64,
    pub reasoning_included_in_output: Option<bool>,
    pub has_usage: bool,
    pub aborted: bool,
    saw_anthropic_start: bool,
    saw_anthropic_delta: bool,
    oversized_data_line: Option<bool>,
    buf: Vec<u8>,
}

impl SseUsageAccumulator {
    pub fn new(fallback_model: Option<String>) -> Self {
        Self {
            model: fallback_model,
            input_tokens: 0,
            output_tokens: 0,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 0,
            reasoning_included_in_output: None,
            has_usage: false,
            aborted: false,
            saw_anthropic_start: false,
            saw_anthropic_delta: false,
            oversized_data_line: None,
            buf: Vec::new(),
        }
    }

    /// Feed an arbitrary byte chunk (may split UTF-8 characters or `\r\n` freely).
    pub fn feed_bytes(&mut self, chunk: &[u8]) {
        self.buf.extend_from_slice(chunk);
        loop {
            match self.buf.iter().position(|&b| b == b'\n') {
                Some(idx) => {
                    let mut line = self.buf.get(..idx).unwrap_or(&[]).to_vec();
                    while line.last() == Some(&b'\r') {
                        line.pop();
                    }
                    self.buf.drain(..idx + 1);
                    self.dispatch_line(&line);
                }
                None => {
                    if self.buf.len() > MAX_SSE_LINE_BYTES {
                        if self.oversized_data_line.is_none() {
                            let trimmed = trim_leading_ws(&self.buf);
                            self.oversized_data_line = Some(trimmed.starts_with(b"data:"));
                        }
                        let drop_len = self.buf.len().saturating_sub(SSE_ROLLING_TAIL_BYTES);
                        self.buf.drain(..drop_len);
                    }
                    break;
                }
            }
        }
    }

    /// Flush any buffered trailing line and return final `(model, usage)`.
    ///
    /// When `aborted` is `true` and an Anthropic stream ended after
    /// `message_start` without `message_delta`, returns `None` usage to
    /// prevent billing incomplete streams.
    pub fn finish(&mut self, aborted: bool) -> (Option<String>, Option<TokenUsageBreakdown>) {
        if aborted {
            self.aborted = true;
        }
        if !self.buf.is_empty() {
            let mut line = std::mem::take(&mut self.buf);
            while line.last() == Some(&b'\r') {
                line.pop();
            }
            self.dispatch_line(&line);
        }
        if !self.has_usage {
            return (self.model.clone(), None);
        }
        if self.aborted && self.saw_anthropic_start && !self.saw_anthropic_delta {
            return (self.model.clone(), None);
        }
        (
            self.model.clone(),
            Some(TokenUsageBreakdown {
                input_tokens: self.input_tokens,
                output_tokens: self.output_tokens,
                cache_read_tokens: self.cache_read_tokens,
                cache_write_tokens: self.cache_write_tokens,
                reasoning_tokens: self.reasoning_tokens,
                requests: 1,
                reasoning_included_in_output: self.reasoning_included_in_output,
                ..Default::default()
            }),
        )
    }

    fn dispatch_line(&mut self, raw: &[u8]) {
        let oversized_is_data = self.oversized_data_line.take();
        match oversized_is_data {
            Some(false) => {}
            Some(true) => {
                let (model_str, usage) = extract_usage_from_tail(raw);
                self.apply_usage(model_str, usage, None);
            }
            None => self.process_line(raw),
        }
    }

    fn process_line(&mut self, raw: &[u8]) {
        let Some(after_prefix) = raw.strip_prefix(b"data:") else {
            return;
        };
        let data_part = trim_ascii_ws(after_prefix);
        if data_part.is_empty() || data_part == b"[DONE]" {
            return;
        }
        let Ok(text) = std::str::from_utf8(data_part) else {
            return;
        };
        let Ok(obj) = serde_json::from_str::<Value>(text) else {
            return;
        };
        let (model_str, usage) = extract_usage_from_payload(&obj);
        let event_type = obj.get("type").and_then(Value::as_str);
        self.apply_usage(model_str, usage, event_type);
    }

    fn apply_usage(
        &mut self,
        model_str: Option<String>,
        usage: Option<TokenUsageBreakdown>,
        event_type: Option<&str>,
    ) {
        if let Some(m) = model_str.filter(|s| !s.is_empty()) {
            self.model = Some(m);
        }
        if event_type == Some("message_start") {
            self.saw_anthropic_start = true;
        } else if event_type == Some("message_delta") {
            self.saw_anthropic_delta = true;
        }
        let Some(usage) = usage else {
            return;
        };
        let incoming_nonzero = usage.input_tokens != 0
            || usage.output_tokens != 0
            || usage.cache_read_tokens != 0
            || usage.cache_write_tokens != 0
            || usage.reasoning_tokens != 0;
        let have_nonzero = self.input_tokens != 0
            || self.output_tokens != 0
            || self.cache_read_tokens != 0
            || self.cache_write_tokens != 0
            || self.reasoning_tokens != 0;
        if self.has_usage && have_nonzero && !incoming_nonzero {
            return;
        }
        self.has_usage = true;
        if usage.reasoning_included_in_output.is_some() {
            self.reasoning_included_in_output = usage.reasoning_included_in_output;
        }
        match event_type {
            Some("message_start") => {
                self.input_tokens = usage.input_tokens;
                self.cache_read_tokens = usage.cache_read_tokens;
                self.cache_write_tokens = usage.cache_write_tokens;
                if usage.output_tokens != 0 {
                    self.output_tokens = usage.output_tokens;
                }
                if usage.reasoning_tokens != 0 {
                    self.reasoning_tokens = usage.reasoning_tokens;
                }
            }
            Some("message_delta") => {
                if usage.output_tokens != 0 {
                    self.output_tokens = usage.output_tokens;
                }
                if usage.input_tokens != 0 {
                    self.input_tokens = usage.input_tokens;
                }
                if usage.cache_read_tokens != 0 {
                    self.cache_read_tokens = usage.cache_read_tokens;
                }
                if usage.cache_write_tokens != 0 {
                    self.cache_write_tokens = usage.cache_write_tokens;
                }
                if usage.reasoning_tokens != 0 {
                    self.reasoning_tokens = usage.reasoning_tokens;
                }
            }
            _ => {
                self.input_tokens = usage.input_tokens;
                self.output_tokens = usage.output_tokens;
                self.cache_read_tokens = usage.cache_read_tokens;
                self.cache_write_tokens = usage.cache_write_tokens;
                self.reasoning_tokens = usage.reasoning_tokens;
            }
        }
    }
}

fn trim_leading_ws(bytes: &[u8]) -> &[u8] {
    let start = bytes
        .iter()
        .position(|&b| !matches!(b, b' ' | b'\t' | b'\r' | b'\n' | 0x0b | 0x0c))
        .unwrap_or(bytes.len());
    bytes.get(start..).unwrap_or(&[])
}

fn trim_ascii_ws(bytes: &[u8]) -> &[u8] {
    let lead = trim_leading_ws(bytes);
    let end = lead
        .iter()
        .rposition(|&b| !matches!(b, b' ' | b'\t' | b'\r' | b'\n' | 0x0b | 0x0c))
        .map(|i| i + 1)
        .unwrap_or(0);
    lead.get(..end).unwrap_or(&[])
}
