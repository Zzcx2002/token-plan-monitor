//! macOS loopback listener probe via direct `libSystem` `libproc`
//! (`proc_pidinfo(PROC_PIDLISTFDS)` + `proc_pidfdinfo(PROC_PIDFDSOCKETINFO)`).
//! Zero `lsof`/`netstat` subprocesses. Every `unsafe` call carries `// SAFETY:`.

use std::collections::{HashMap, HashSet};
use std::ffi::c_void;
use std::net::{Ipv4Addr, Ipv6Addr};

const PROC_PIDLISTFDS: i32 = 1;
const PROC_PIDFDSOCKETINFO: i32 = 3;
const PROX_FDTYPE_SOCKET: u32 = 2;
const TSI_S_LISTEN: i32 = 1;
const INI_IPV4: u8 = 0x1;
const INI_IPV6: u8 = 0x2;
const SOCKINFO_TCP: i32 = 2;

const PROC_FDINFO_SIZE: usize = 8;
const SOCKET_FDINFO_SIZE: usize = 792;
// Field offsets verified against the SDK `struct socket_fdinfo` layout (arm64/x86_64).
const OFF_SOI_KIND: usize = 256;
const OFF_IN_LPORT: usize = 268;
const OFF_IN_VFLAG: usize = 288;
const OFF_IN_LADDR6: usize = 312;
const OFF_IN_LADDR4: usize = 324;
const OFF_TCP_STATE: usize = 344;

const INITIAL_FD_BYTES: usize = 8192;
const MAX_FD_BYTES: usize = 8 * 1024 * 1024;
const MAX_BUFFER_RETRIES: usize = 3;

#[repr(C, align(8))]
struct SocketFdInfoBuffer([u8; SOCKET_FDINFO_SIZE]);

extern "C" {
    fn proc_pidinfo(pid: i32, flavor: i32, arg: u64, buffer: *mut c_void, buffersize: i32) -> i32;
    fn proc_pidfdinfo(pid: i32, fd: i32, flavor: i32, buffer: *mut c_void, buffersize: i32) -> i32;
}

/// Fail-closed decode of a single `socket_fdinfo` buffer.
/// Accepts TCP `TSI_S_LISTEN` sockets bound to loopback (`127.0.0.0/8`, `::1`) or
/// unspecified (`0.0.0.0`, `::`) aligned with `sys_win/tcp_ports.rs`.
/// Actual RPC connections remain locked to `is_loopback_host`.
pub(crate) fn decode_loopback_listener(buf: &[u8]) -> Option<u16> {
    if buf.len() < SOCKET_FDINFO_SIZE {
        return None;
    }
    let kind = i32::from_ne_bytes([
        buf[OFF_SOI_KIND],
        buf[OFF_SOI_KIND + 1],
        buf[OFF_SOI_KIND + 2],
        buf[OFF_SOI_KIND + 3],
    ]);
    if kind != SOCKINFO_TCP {
        return None;
    }
    let state = i32::from_ne_bytes([
        buf[OFF_TCP_STATE],
        buf[OFF_TCP_STATE + 1],
        buf[OFF_TCP_STATE + 2],
        buf[OFF_TCP_STATE + 3],
    ]);
    if state != TSI_S_LISTEN {
        return None;
    }
    let port = u16::from_be_bytes([buf[OFF_IN_LPORT], buf[OFF_IN_LPORT + 1]]);
    if port == 0 {
        return None;
    }
    let vflag = buf[OFF_IN_VFLAG];
    if vflag & INI_IPV4 != 0 && vflag & INI_IPV6 == 0 {
        let addr: [u8; 4] = [
            buf[OFF_IN_LADDR4],
            buf[OFF_IN_LADDR4 + 1],
            buf[OFF_IN_LADDR4 + 2],
            buf[OFF_IN_LADDR4 + 3],
        ];
        let ip = Ipv4Addr::from(addr);
        if ip.is_loopback() || ip.is_unspecified() {
            return Some(port);
        }
        return None;
    }
    if vflag & INI_IPV6 != 0 && vflag & INI_IPV4 == 0 {
        let mut addr = [0u8; 16];
        addr.copy_from_slice(&buf[OFF_IN_LADDR6..OFF_IN_LADDR6 + 16]);
        let ip = Ipv6Addr::from(addr);
        if ip.is_loopback() || ip.is_unspecified() {
            return Some(port);
        }
        return None;
    }
    None
}

fn query_fd_list(pid: u32) -> Option<Vec<u8>> {
    let pid_i32 = i32::try_from(pid).ok()?;
    if pid_i32 <= 0 {
        return None;
    }
    let mut cap = INITIAL_FD_BYTES;
    for attempt in 0..=MAX_BUFFER_RETRIES {
        if cap == 0 || cap > MAX_FD_BYTES {
            return None;
        }
        let mut buf = vec![0u8; cap];
        // SAFETY: `buf` is a freshly allocated writable buffer of `cap` bytes; `proc_pidinfo`
        // writes at most `cap` bytes and returns the byte count filled (0 on error).
        let filled = unsafe {
            proc_pidinfo(
                pid_i32,
                PROC_PIDLISTFDS,
                0,
                buf.as_mut_ptr().cast::<c_void>(),
                cap as i32,
            )
        };
        if filled > 0 {
            let filled_usize = filled as usize;
            if filled_usize > cap {
                cap = filled_usize.min(MAX_FD_BYTES);
                continue;
            }
            buf.truncate(filled_usize);
            return Some(buf);
        }
        if attempt == MAX_BUFFER_RETRIES {
            return None;
        }
        cap = cap.saturating_mul(2).min(MAX_FD_BYTES);
    }
    None
}

fn query_socket_for_fd(pid: i32, fd: i32) -> Option<SocketFdInfoBuffer> {
    if fd < 0 {
        return None;
    }
    let mut sock = SocketFdInfoBuffer([0u8; SOCKET_FDINFO_SIZE]);
    // SAFETY: `sock.0` is 8-byte aligned writable storage of exactly SOCKET_FDINFO_SIZE bytes;
    // `proc_pidfdinfo` writes at most that many bytes.
    let rc = unsafe {
        proc_pidfdinfo(
            pid,
            fd,
            PROC_PIDFDSOCKETINFO,
            sock.0.as_mut_ptr().cast::<c_void>(),
            SOCKET_FDINFO_SIZE as i32,
        )
    };
    if rc as usize >= SOCKET_FDINFO_SIZE {
        Some(sock)
    } else {
        None
    }
}

fn collect_ports_for_pid(pid: u32, out: &mut Vec<u16>) {
    let Some(fd_bytes) = query_fd_list(pid) else {
        return;
    };
    let Ok(pid_i32) = i32::try_from(pid) else {
        return;
    };
    let (chunks, _) = fd_bytes.as_chunks::<PROC_FDINFO_SIZE>();
    for chunk in chunks {
        let fd = i32::from_ne_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
        let fd_type = u32::from_ne_bytes([chunk[4], chunk[5], chunk[6], chunk[7]]);
        if fd_type != PROX_FDTYPE_SOCKET {
            continue;
        }
        let Some(sock) = query_socket_for_fd(pid_i32, fd) else {
            continue;
        };
        if let Some(port) = decode_loopback_listener(&sock.0) {
            if !out.contains(&port) {
                out.push(port);
            }
        }
    }
    out.sort_unstable();
}

/// Query deduplicated, sorted loopback listening TCP ports for multiple PIDs.
pub fn listening_loopback_ports_by_pid(pids: &HashSet<u32>) -> HashMap<u32, Vec<u16>> {
    let mut out: HashMap<u32, Vec<u16>> = HashMap::new();
    for &pid in pids {
        if pid == 0 {
            continue;
        }
        let mut ports = Vec::new();
        collect_ports_for_pid(pid, &mut ports);
        if !ports.is_empty() {
            out.insert(pid, ports);
        }
    }
    out
}

/// Query deduplicated, sorted loopback listening TCP ports for a single PID.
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

    fn synth_socket(state: i32, kind: i32, vflag: u8, port: u16, addr: &[u8]) -> [u8; 792] {
        let mut buf = [0u8; SOCKET_FDINFO_SIZE];
        buf[OFF_TCP_STATE..OFF_TCP_STATE + 4].copy_from_slice(&state.to_ne_bytes());
        buf[OFF_SOI_KIND..OFF_SOI_KIND + 4].copy_from_slice(&kind.to_ne_bytes());
        buf[OFF_IN_LPORT..OFF_IN_LPORT + 2].copy_from_slice(&port.to_be_bytes());
        buf[OFF_IN_VFLAG] = vflag;
        if vflag & INI_IPV4 != 0 {
            buf[OFF_IN_LADDR4..OFF_IN_LADDR4 + 4].copy_from_slice(&addr[..4]);
        } else if vflag & INI_IPV6 != 0 {
            buf[OFF_IN_LADDR6..OFF_IN_LADDR6 + 16].copy_from_slice(&addr[..16]);
        }
        buf
    }

    #[test]
    fn decode_is_fail_closed_for_loopback_listeners_only() {
        let v4_loop = synth_socket(TSI_S_LISTEN, SOCKINFO_TCP, INI_IPV4, 8080, &[127, 0, 0, 1]);
        assert_eq!(decode_loopback_listener(&v4_loop), Some(8080));
        let v4_loop2 = synth_socket(TSI_S_LISTEN, SOCKINFO_TCP, INI_IPV4, 8081, &[127, 0, 1, 2]);
        assert_eq!(decode_loopback_listener(&v4_loop2), Some(8081));
        let v4_any = synth_socket(TSI_S_LISTEN, SOCKINFO_TCP, INI_IPV4, 8080, &[0, 0, 0, 0]);
        assert_eq!(decode_loopback_listener(&v4_any), Some(8080));
        let v4_lan = synth_socket(TSI_S_LISTEN, SOCKINFO_TCP, INI_IPV4, 443, &[192, 168, 1, 5]);
        assert_eq!(decode_loopback_listener(&v4_lan), None);
        let v6_loop = synth_socket(
            TSI_S_LISTEN,
            SOCKINFO_TCP,
            INI_IPV6,
            9000,
            &Ipv6Addr::LOCALHOST.octets(),
        );
        assert_eq!(decode_loopback_listener(&v6_loop), Some(9000));
        let v6_any = synth_socket(
            TSI_S_LISTEN,
            SOCKINFO_TCP,
            INI_IPV6,
            9000,
            &Ipv6Addr::UNSPECIFIED.octets(),
        );
        assert_eq!(decode_loopback_listener(&v6_any), Some(9000));
        let v6_lan = synth_socket(
            TSI_S_LISTEN,
            SOCKINFO_TCP,
            INI_IPV6,
            9000,
            &Ipv6Addr::new(0xfe80, 0, 0, 0, 0, 0, 0, 1).octets(),
        );
        assert_eq!(decode_loopback_listener(&v6_lan), None);
        let established = synth_socket(4, SOCKINFO_TCP, INI_IPV4, 9000, &[127, 0, 0, 1]);
        assert_eq!(decode_loopback_listener(&established), None);
        let not_tcp = synth_socket(TSI_S_LISTEN, 1, INI_IPV4, 9000, &[127, 0, 0, 1]);
        assert_eq!(decode_loopback_listener(&not_tcp), None);
        let zero_port = synth_socket(TSI_S_LISTEN, SOCKINFO_TCP, INI_IPV4, 0, &[127, 0, 0, 1]);
        assert_eq!(decode_loopback_listener(&zero_port), None);
        assert_eq!(decode_loopback_listener(&v4_loop[..791]), None);
    }

    #[test]
    fn live_macos_loopback_listener_is_discovered() {
        assert!(listening_loopback_ports_for_pid(0).is_empty());
        if let Ok(listener) = std::net::TcpListener::bind("127.0.0.1:0") {
            if let Ok(addr) = listener.local_addr() {
                assert!(listening_loopback_ports_for_pid(std::process::id()).contains(&addr.port()));
            }
        }
    }
}
