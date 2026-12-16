//! Log rotation and tail reads. Ports LogRotationTests and test_tail_file.

mod common;

use common::*;
use launchpad_core::logs::{rotate_log, tail};

#[test]
fn does_not_rotate_under_the_limit() {
    let dir = temp_dir("rot-small");
    let log = dir.join("app.log");
    std::fs::write(&log, vec![b'x'; 10]).expect("write");
    assert!(!rotate_log(&log, 100, 2));
    assert!(log.exists());
}

#[test]
fn rotates_only_over_the_limit_and_keeps_limited_history() {
    let dir = temp_dir("rot");
    let log = dir.join("app.log");
    std::fs::write(&log, vec![b'x'; 10]).expect("write");
    assert!(!rotate_log(&log, 100, 2));

    for i in 0..4u8 {
        std::fs::write(&log, vec![b'A' + i; 200]).expect("write");
        assert!(rotate_log(&log, 100, 2), "iteration {i} should rotate");
    }
    assert!(!log.exists());

    let mut names: Vec<String> = std::fs::read_dir(&dir)
        .expect("read_dir")
        .map(|e| e.expect("entry").file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    assert_eq!(
        names,
        vec!["app.log.1".to_string(), "app.log.2".to_string()]
    );
    assert_eq!(
        std::fs::read(dir.join("app.log.1")).expect("read")[0],
        b'D',
        "newest rotated copy"
    );
    assert_eq!(std::fs::read(dir.join("app.log.2")).expect("read")[0], b'C');
}

#[test]
fn tail_returns_the_last_lines_and_handles_missing_files() {
    let dir = temp_dir("tail");
    let path = dir.join("x.log");
    let body: Vec<String> = (0..1000).map(|n| n.to_string()).collect();
    std::fs::write(&path, body.join("\n")).expect("write");
    assert_eq!(tail(&path, 3), "997\n998\n999");
    assert_eq!(tail(&dir.join("none.log"), 3), "");
}

#[test]
fn tail_redacts_secrets() {
    let dir = temp_dir("tail-redact");
    let path = dir.join("y.log");
    std::fs::write(&path, "started\napi_key=abc123secret\n").expect("write");
    let text = tail(&path, 5);
    assert!(text.contains("api_key=[REDACTED]"), "{text}");
    assert!(!text.contains("abc123secret"));
}
