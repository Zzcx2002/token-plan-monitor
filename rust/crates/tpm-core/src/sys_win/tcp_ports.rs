//! Win32 `GetExtendedTcpTable` loopback listening port lookup (`iphlpapi`, 0 new crates).
//! Every `unsafe` block is guarded by compile-time layout assertions and checked byte bounds.

use std::collections::{HashMap, HashSet};
use std::net::{Ipv4Addr, Ipv6Addr};

#[cfg(windows)]
const AF_INET: u32 = 2;
#[cfg(windows)]
const AF_INET6: u32 = 23;
#[cfg(windows)]
const TCP_TABLE_OWNER_PID_LISTENER: i32 = 3;
#[cfg(windows)]
const NO_ERROR: u32 = 0;
#[cfg(windows)]
const ERROR_INSUFFICIENT_BUFFER: u32 = 122;
#[cfg(windows)]
const MAX_RETRIES: usize = 3;
#[cfg(windows)]
const MAX_TABLE_BYTES: usize = 8 * 1024 * 1024;

#[repr(C)]
#[derive(Clone, Copy)]
struct MibTcpRowOwnerPid {
    _state: u32,
    local_addr: u32,
    local_port: u32,
    _remote: [u32; 2],
    owning_pid: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct MibTcp6RowOwnerPid {
    local_addr: [u8; 16],
    _local_scope: u32,
    local_port: u32,
    _remote_addr: [u8; 16],
    _remote_scope: u32,
    _remote_port: u32,
    _state: u32,
    owning_pid: u32,
}

const _: () = {
    assert!(size_of::<MibTcpRowOwnerPid>() == 24 && align_of::<MibTcpRowOwnerPid>() <= 4);
    assert!(size_of::<MibTcp6RowOwnerPid>() == 56 && align_of::<MibTcp6RowOwnerPid>() <= 4);
};

#[cfg(windows)]
#[link(name = "iphlpapi")]
extern "system" {
    fn GetExtendedTcpTable(
        table: *mut std::ffi::c_void,
        size: *mut u32,
        order: i32,
        af: u32,
        class: i32,
        reserved: u32,
    ) -> u32;
}

/// Decode Win32 `dwLocalPort` (network byte order in low 16 bits), skipping port `0`.
pub(crate) fn decode_tcp_port(dw_local_port: u32) -> Option<u16> {
    let port = u16::from_be((dw_local_port & 0xFFFF) as u16);
    (port != 0).then_some(port)
}

/// Fail-closed IPv4 filter: accepts only loopback (`127.0.0.0/8`) and unspecified (`0.0.0.0`).
pub(crate) fn is_allowed_ipv4(dw_local_addr: u32) -> bool {
    let ip = Ipv4Addr::from(dw_local_addr.to_ne_bytes());
    ip.is_loopback() || ip.is_unspecified()
}

/// Fail-closed IPv6 filter: accepts only loopback (`::1`) and unspecified (`::`).
pub(crate) fn is_allowed_ipv6(octets: [u8; 16]) -> bool {
    let ip = Ipv6Addr::from(octets);
    ip.is_loopback() || ip.is_unspecified()
}

/// Checked bounds guard before reading rows from a `Vec<u32>` TCP table buffer.
pub(crate) fn checked_table_row_count(
    buf_u32_len: usize,
    num_entries: usize,
    row_size: usize,
) -> Option<usize> {
    let buf_bytes = buf_u32_len.checked_mul(4)?;
    let needed = 4usize.checked_add(num_entries.checked_mul(row_size)?)?;
    (needed <= buf_bytes).then_some(num_entries)
}

fn parse_table<R: Copy>(
    buf: &[u32],
    pids: &HashSet<u32>,
    out: &mut HashMap<u32, Vec<u16>>,
    extract: impl Fn(R) -> Option<(u32, u16)>,
) {
    let Some(&raw_count) = buf.first() else {
        return;
    };
    let Some(count) = checked_table_row_count(buf.len(), raw_count as usize, size_of::<R>()) else {
        return;
    };
    // SAFETY: `buf` is 4-byte aligned, `R` has align <= 4, and bounds were checked above.
    let base = unsafe { buf.as_ptr().add(1).cast::<R>() };
    for idx in 0..count {
        // SAFETY: `idx < count` stays strictly inside `buf`.
        let row = unsafe { std::ptr::read(base.add(idx)) };
        if let Some((pid, port)) = extract(row) {
            if pids.contains(&pid) {
                let entry = out.entry(pid).or_default();
                if !entry.contains(&port) {
                    entry.push(port);
                }
            }
        }
    }
}

fn extract_v4(r: MibTcpRowOwnerPid) -> Option<(u32, u16)> {
    is_allowed_ipv4(r.local_addr)
        .then(|| decode_tcp_port(r.local_port).map(|p| (r.owning_pid, p)))
        .flatten()
}

fn extract_v6(r: MibTcp6RowOwnerPid) -> Option<(u32, u16)> {
    is_allowed_ipv6(r.local_addr)
        .then(|| decode_tcp_port(r.local_port).map(|p| (r.owning_pid, p)))
        .flatten()
}

#[cfg(windows)]
fn query_tcp_table(af: u32) -> Option<Vec<u32>> {
    let mut size: u32 = 0;
    let cls = TCP_TABLE_OWNER_PID_LISTENER;
    // SAFETY: Null buffer queries the required byte count into `size`.
    let rc0 = unsafe { GetExtendedTcpTable(std::ptr::null_mut(), &mut size, 0, af, cls, 0) };
    if rc0 != NO_ERROR && rc0 != ERROR_INSUFFICIENT_BUFFER {
        return None;
    }
    for _ in 0..MAX_RETRIES {
        let req = size as usize;
        if !(4..=MAX_TABLE_BYTES).contains(&req) {
            return None;
        }
        let bytes = req.div_ceil(4).checked_mul(4)?;
        if bytes > MAX_TABLE_BYTES {
            return None;
        }
        let mut buf = vec![0u32; bytes / 4];
        let mut actual = bytes as u32;
        // SAFETY: `buf` is freshly allocated, 4-byte aligned, and spans `actual` bytes.
        let rc =
            unsafe { GetExtendedTcpTable(buf.as_mut_ptr().cast(), &mut actual, 0, af, cls, 0) };
        if rc == NO_ERROR {
            buf.truncate((actual as usize).min(bytes) / 4);
            return Some(buf);
        }
        if rc != ERROR_INSUFFICIENT_BUFFER {
            return None;
        }
        size = actual;
    }
    None
}

/// Query deduplicated, sorted loopback listening TCP ports for multiple PIDs (IPv4 + IPv6).
pub fn listening_loopback_ports_by_pid(pids: &HashSet<u32>) -> HashMap<u32, Vec<u16>> {
    let mut out: HashMap<u32, Vec<u16>> = HashMap::new();
    #[cfg(windows)]
    {
        let target: HashSet<u32> = pids.iter().copied().filter(|&p| p != 0).collect();
        if target.is_empty() {
            return out;
        }
        if let Some(b4) = query_tcp_table(AF_INET) {
            parse_table(&b4, &target, &mut out, extract_v4);
        }
        if let Some(b6) = query_tcp_table(AF_INET6) {
            parse_table(&b6, &target, &mut out, extract_v6);
        }
        out.values_mut().for_each(|v| v.sort_unstable());
    }
    #[cfg(not(windows))]
    let _ = pids;
    out
}

/// Query deduplicated, sorted loopback listening TCP ports for a single PID (IPv4 + IPv6).
pub fn listening_loopback_ports_for_pid(pid: u32) -> Vec<u16> {
    if pid == 0 {
        return Vec::new();
    }
    let mut pids = HashSet::with_capacity(1);
    pids.insert(pid);
    listening_loopback_ports_by_pid(&pids)
        .remove(&pid)
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn v4(o: [u8; 4]) -> u32 {
        u32::from_ne_bytes(o)
    }

    #[test]
    fn port_decoding_and_loopback_filters() {
        assert_eq!(decode_tcp_port(0), None);
        assert_eq!(decode_tcp_port(0xFFFF_0000), None);
        assert_eq!(decode_tcp_port(0x901F), Some(8080));
        assert_eq!(decode_tcp_port(0xABCD_901F), Some(8080));
        assert_eq!(decode_tcp_port(0xBB01), Some(443));
        assert_eq!(decode_tcp_port(0xFFFF), Some(65535));
        for ok in [[127, 0, 0, 1], [127, 0, 1, 2], [0, 0, 0, 0]] {
            assert!(is_allowed_ipv4(v4(ok)));
        }
        let mut bad_v4 = vec![[192, 168, 1, 1], [10, 0, 0, 1]];
        bad_v4.extend([[169, 254, 1, 1], [8, 8, 8, 8]]);
        for bad in bad_v4 {
            assert!(!is_allowed_ipv4(v4(bad)));
        }
        let lo = Ipv6Addr::LOCALHOST;
        assert!(is_allowed_ipv6(lo.octets()) && is_allowed_ipv6(Ipv6Addr::UNSPECIFIED.octets()));
        for bad in [
            Ipv6Addr::new(0xfe80, 0, 0, 0, 0, 0, 0, 1),
            Ipv6Addr::new(0x2001, 0xdb8, 0, 0, 0, 0, 0, 1),
            Ipv6Addr::new(0xfc00, 0, 0, 0, 0, 0, 0, 1),
            Ipv4Addr::new(192, 168, 1, 1).to_ipv6_mapped(),
        ] {
            assert!(!is_allowed_ipv6(bad.octets()));
        }
    }

    #[test]
    fn bounds_guards_and_synthetic_tables() {
        assert_eq!(checked_table_row_count(0, 0, 24), None);
        assert_eq!(checked_table_row_count(1, 0, 24), Some(0));
        assert_eq!(checked_table_row_count(7, 1, 24), Some(1));
        assert_eq!(checked_table_row_count(6, 1, 24), None);
        assert_eq!(checked_table_row_count(15, 1, 56), Some(1));
        assert_eq!(checked_table_row_count(14, 1, 56), None);
        assert_eq!(checked_table_row_count(usize::MAX, usize::MAX, 24), None);
        assert_eq!(checked_table_row_count(100, usize::MAX / 24 + 1, 24), None);

        let mut b4 = vec![4u32];
        for (a, p) in [
            (v4([127, 0, 0, 1]), 0x901F),
            (v4([192, 168, 1, 5]), 0xBB01),
            (0, 0),
            (0, 0x901F),
        ] {
            b4.extend_from_slice(&[2, a, p, 0, 0, 42]);
        }
        let pids = HashSet::from([42u32]);
        let mut out = HashMap::new();
        parse_table(&b4, &pids, &mut out, extract_v4);
        assert_eq!(out.get(&42), Some(&vec![8080]));

        let mut b6 = vec![2u32];
        for (addr, p) in [
            (Ipv6Addr::LOCALHOST.octets(), 0xBB01u32),
            (
                Ipv6Addr::new(0xfe80, 0, 0, 0, 0, 0, 0, 1).octets(),
                0x5000u32,
            ),
        ] {
            for &c in addr.as_chunks::<4>().0 {
                b6.push(u32::from_ne_bytes(c));
            }
            b6.extend_from_slice(&[0, p, 0, 0, 0, 0, 0, 0, 2, 42]);
        }
        parse_table(&b6, &pids, &mut out, extract_v6);
        assert_eq!(out.get(&42), Some(&vec![8080, 443]));
    }

    #[cfg(windows)]
    #[test]
    fn live_windows_loopback_listener_is_discovered() {
        assert!(listening_loopback_ports_for_pid(0).is_empty());
        if let Ok(listener) = std::net::TcpListener::bind("127.0.0.1:0") {
            if let Ok(addr) = listener.local_addr() {
                assert!(listening_loopback_ports_for_pid(std::process::id()).contains(&addr.port()));
            }
        }
    }
}
