#![forbid(unsafe_code)]

//! Pure string concatenation, decimal formatting, and FX rate parsing helpers
//! shared by `tpm-core::runtime`, `tpm-ffi`, and `tpm-win`.

use std::collections::BTreeMap;

use rust_decimal::Decimal;

/// Concatenate two string slices without pulling in `core::fmt`.
#[inline(never)]
pub fn concat2(a: &str, b: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len());
    s.push_str(a);
    s.push_str(b);
    s
}

/// Concatenate three string slices without pulling in `core::fmt`.
#[inline(never)]
pub fn concat3(a: &str, b: &str, c: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len() + c.len());
    s.push_str(a);
    s.push_str(b);
    s.push_str(c);
    s
}

/// Append an unsigned integer in base 10 without pulling in `core::fmt` landing pads.
#[inline(never)]
pub fn push_u64_dec(out: &mut String, mut n: u64) {
    let mut buf = [0u8; 20];
    let mut i = buf.len();
    loop {
        i -= 1;
        buf[i] = b'0' + (n % 10) as u8;
        n /= 10;
        if n == 0 {
            break;
        }
    }
    for &b in &buf[i..] {
        out.push(b as char);
    }
}

/// Append a zero-padded 2-digit decimal (`00..99`).
#[inline(never)]
pub fn push_u64_dec2(out: &mut String, n: u64) {
    let v = n % 100;
    out.push((b'0' + (v / 10) as u8) as char);
    out.push((b'0' + (v % 10) as u8) as char);
}

/// Extract a positive USD->CNY conversion rate from `prefs.fx.rates`.
pub fn parse_usd_to_cny_rate(rates: &BTreeMap<String, String>) -> Option<Decimal> {
    rates
        .get("USD")
        .or_else(|| rates.get("usd"))
        .and_then(|s| s.trim().parse::<Decimal>().ok())
        .filter(|&r| r > Decimal::ZERO)
}
