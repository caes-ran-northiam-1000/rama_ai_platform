//! HTTP readiness probes against a std listener on a background thread.
//! Ports ProbeTests in test_core.py.

mod common;

use std::io::{Read, Write};
use std::net::TcpListener;
use std::time::Duration;

use common::*;
use launchpad_core::probe::{probe_http, probe_many};

fn serve_once(status: &'static str) -> (String, std::thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
    let port = listener.local_addr().expect("addr").port();
    let handle = std::thread::spawn(move || {
        if let Ok((mut stream, _)) = listener.accept() {
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf);
            let body = format!("HTTP/1.0 {status}\r\nContent-Length: 2\r\n\r\nok");
            let _ = stream.write_all(body.as_bytes());
        }
    });
    (format!("http://127.0.0.1:{port}/health"), handle)
}

#[test]
fn ok_response_is_ready() {
    let (url, handle) = serve_once("200 OK");
    assert!(probe_http(&url, Duration::from_secs(2)).is_some());
    handle.join().expect("server thread");
}

#[test]
fn not_found_is_not_ready() {
    let (url, handle) = serve_once("404 Not Found");
    assert!(probe_http(&url, Duration::from_secs(2)).is_none());
    handle.join().expect("server thread");
}

#[test]
fn closed_port_is_not_ready() {
    let port = free_port();
    assert!(probe_http(
        &format!("http://127.0.0.1:{port}/"),
        Duration::from_millis(300)
    )
    .is_none());
}

#[test]
fn https_is_not_supported_and_reports_none() {
    assert!(probe_http("https://127.0.0.1:1/", Duration::from_millis(100)).is_none());
}

#[test]
fn probe_many_is_keyed_by_app() {
    let (ok_url, handle) = serve_once("200 OK");
    let closed = format!("http://127.0.0.1:{}/", free_port());
    let urls = vec![("ok".to_string(), ok_url), ("closed".to_string(), closed)];
    let results = probe_many(&urls, Duration::from_millis(400));
    assert!(results["ok"].is_some());
    assert!(results["closed"].is_none());
    handle.join().expect("server thread");
}
