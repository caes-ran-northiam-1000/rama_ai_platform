//! Readiness probes. Plain HTTP over std TCP: no TLS, no client crate needed,
//! because every Rama probe targets 127.0.0.1 or localhost.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::{Duration, Instant};

/// Milliseconds the URL took to answer with a 2xx or 3xx status, else None.
/// Only `http://` URLs are supported.
pub fn probe_http(url: &str, timeout: Duration) -> Option<u64> {
    let rest = url.strip_prefix("http://")?;
    let (hostport, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    let addr_text = if hostport.contains(':') {
        hostport.to_string()
    } else {
        format!("{hostport}:80")
    };
    let start = Instant::now();
    let addr = addr_text.to_socket_addrs().ok()?.next()?;
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    stream.set_read_timeout(Some(timeout)).ok()?;
    stream.set_write_timeout(Some(timeout)).ok()?;
    write!(
        stream,
        "GET {path} HTTP/1.0\r\nHost: {hostport}\r\nConnection: close\r\n\r\n"
    )
    .ok()?;
    let mut buf = [0u8; 64];
    let n = stream.read(&mut buf).ok()?;
    let head = String::from_utf8_lossy(&buf[..n]);
    let code: u16 = head.split_whitespace().nth(1)?.parse().ok()?;
    if (200..400).contains(&code) {
        Some(start.elapsed().as_millis().max(1) as u64)
    } else {
        None
    }
}

/// Probe many (key, url) pairs in parallel. Wall time is about one timeout.
pub fn probe_many(urls: &[(String, String)], timeout: Duration) -> HashMap<String, Option<u64>> {
    std::thread::scope(|scope| {
        let handles: Vec<_> = urls
            .iter()
            .map(|(key, url)| {
                let key = key.clone();
                let url = url.clone();
                scope.spawn(move || (key, probe_http(&url, timeout)))
            })
            .collect();
        handles.into_iter().filter_map(|h| h.join().ok()).collect()
    })
}

/// True when something accepts TCP connections on 127.0.0.1:port.
pub fn port_busy(port: u16) -> bool {
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

/// PIDs listening on a TCP port, via lsof. Empty when lsof is unavailable.
pub fn port_listeners(port: u16) -> Vec<i32> {
    let spec = format!("-iTCP:{port}");
    let Ok(out) = std::process::Command::new("lsof")
        .args(["-nP", "-t", spec.as_str(), "-sTCP:LISTEN"])
        .output()
    else {
        return Vec::new();
    };
    let mut pids: Vec<i32> = String::from_utf8_lossy(&out.stdout)
        .split_whitespace()
        .filter_map(|token| token.parse().ok())
        .collect();
    pids.sort_unstable();
    pids.dedup();
    pids
}
