//! External stop: identity-checked, TERM first, KILL after the grace period for a process
//! that ignores TERM. Ports IdentityKillTests in test_hardening.py.

mod common;

use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use common::*;
use launchpad_core::process::{start_time, ProcessManager};

#[test]
fn start_time_is_known_for_self_and_none_for_a_missing_pid() {
    assert!(start_time(std::process::id() as i32).is_some());
    assert!(start_time(999_999_999).is_none());
}

#[test]
fn external_stop_escalates_to_kill_for_a_term_ignoring_process() {
    let dir = temp_dir("ident");
    let mark = format!(
        "LP_IDENT_{}_{}",
        std::process::id(),
        dir.file_name().unwrap().to_string_lossy()
    );
    let mut child = Command::new(python())
        .arg(fixture("fake_ignore_term.py"))
        .arg(&mark)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .expect("spawn fixture");
    std::thread::sleep(Duration::from_millis(500)); // let it install its SIGTERM handler

    let mut target = spec("hard", vec!["unused".into()]);
    target.process_pattern = Some(regex::escape(&mark));
    let mut pm = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));

    let pids = pm.stop_external(&target, Duration::from_millis(500));
    assert!(
        pids.contains(&(child.id() as i32)),
        "pattern did not match: {pids:?}"
    );

    let deadline = Instant::now() + Duration::from_secs(8);
    let status = loop {
        pm.tick();
        if let Some(status) = child.try_wait().expect("try_wait") {
            break status;
        }
        assert!(
            Instant::now() < deadline,
            "TERM-ignoring process was never force-killed"
        );
        std::thread::sleep(Duration::from_millis(50));
    };
    assert_eq!(
        status.signal(),
        Some(libc::SIGKILL),
        "expected KILL, got {status:?}"
    );
}

#[test]
fn external_stop_with_no_matching_process_does_nothing() {
    let dir = temp_dir("nomatch");
    let mut target = spec("ghost", vec!["unused".into()]);
    target.process_pattern = Some("lp-no-such-process-xyz-42".into());
    let mut pm = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));
    assert!(pm
        .stop_external(&target, Duration::from_millis(100))
        .is_empty());
    assert!(!pm.has_pending());
}
