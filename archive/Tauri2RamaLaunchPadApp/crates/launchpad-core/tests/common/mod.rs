//! Shared helpers for the integration tests: temp folders, fixture paths, app specs.
#![allow(dead_code)]

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use launchpad_core::registry::{AppSpec, Kind};

static COUNTER: AtomicU64 = AtomicU64::new(0);

/// A fresh, empty folder under the system temp dir.
pub fn temp_dir(label: &str) -> PathBuf {
    let n = COUNTER.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let dir = std::env::temp_dir().join(format!("lp-{label}-{}-{n}-{nanos}", std::process::id()));
    std::fs::create_dir_all(&dir).expect("create temp dir");
    dir
}

/// Interpreter for the fixtures. CI and developer machines provide python3; override with
/// LP_TEST_PYTHON.
pub fn python() -> String {
    std::env::var("LP_TEST_PYTHON").unwrap_or_else(|_| "python3".to_string())
}

/// Absolute path to a file in tests/fixtures.
pub fn fixture(name: &str) -> String {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fixtures")
        .join(name)
        .to_string_lossy()
        .into_owned()
}

/// A minimal app spec for tests (a process app, no probe, no port).
pub fn spec(key: &str, cmd: Vec<String>) -> AppSpec {
    AppSpec {
        key: key.to_string(),
        name: key.to_string(),
        glyph: "•".to_string(),
        desc: String::new(),
        kind: Kind::App,
        section: "Tools".to_string(),
        cmd,
        cwd: None,
        env: BTreeMap::new(),
        url: None,
        probe: None,
        port: None,
        process_pattern: None,
        depends_on: Vec::new(),
        external_stop: false,
        stop: true,
        enabled: true,
        interpreter_from: None,
    }
}

/// A port nobody is listening on right now.
pub fn free_port() -> u16 {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
    listener.local_addr().expect("addr").port()
}
