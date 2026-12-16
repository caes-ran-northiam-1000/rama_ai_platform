//! Process ownership: launch, owned stop, crash bookkeeping, auto-restart limits,
//! cross-session adoption, PID-reuse refusal, and probe-based status.
//! Ports tests/test_core.py (ProcessTests, LaunchdTests) and test_hardening.py.

mod common;

use std::time::{Duration, Instant};

use common::*;
use launchpad_core::owned::{self, OwnedEntry, OwnedFile};
use launchpad_core::probe::probe_http;
use launchpad_core::process::{Crash, ProcessManager};
use launchpad_core::status::{status_of, RunState};

fn manager(label: &str) -> (ProcessManager, PathBufAlias) {
    let dir = temp_dir(label);
    let pm = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));
    (pm, dir)
}

type PathBufAlias = std::path::PathBuf;

/// Calls `check` until it returns true or the timeout passes. `check` does its own ticks.
fn wait_for<F>(timeout: Duration, mut check: F) -> bool
where
    F: FnMut() -> bool,
{
    let deadline = Instant::now() + timeout;
    loop {
        if check() {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[test]
fn launched_app_is_owned_and_stop_terminates_it_without_a_crash() {
    let (mut pm, _dir) = manager("own");
    let pid = pm
        .launch(&spec(
            "sleeper",
            vec![python(), fixture("fake_sleep.py"), "30".into()],
        ))
        .expect("launch");
    assert_eq!(pm.owned_pid("sleeper"), Some(pid));

    assert!(pm.stop_owned("sleeper", Duration::from_secs(1)));
    assert!(
        pm.is_stopping("sleeper"),
        "a TERM is in flight, so the app is stopping"
    );

    let mut crashes: Vec<Crash> = Vec::new();
    let exited = wait_for(Duration::from_secs(5), || {
        crashes.extend(pm.tick());
        pm.owned_pid("sleeper").is_none()
    });
    assert!(exited, "process did not exit after TERM");
    assert!(
        crashes.is_empty(),
        "SIGTERM is a clean stop, not a crash: {crashes:?}"
    );
}

#[test]
fn nonzero_exit_is_reported_as_a_crash_with_its_code() {
    let (mut pm, dir) = manager("crash");
    pm.launch(&spec("crasher", vec![python(), fixture("fake_exit1.py")]))
        .expect("launch");

    let mut crashes: Vec<Crash> = Vec::new();
    let seen = wait_for(Duration::from_secs(5), || {
        crashes.extend(pm.tick());
        !crashes.is_empty()
    });
    assert!(seen, "crash was not reported");
    assert_eq!(
        crashes,
        vec![Crash {
            key: "crasher".into(),
            code: 1
        }]
    );
    assert_eq!(pm.last_exit.get("crasher"), Some(&1));
    assert!(
        dir.join("logs/crasher.log").exists(),
        "launch output is logged"
    );

    let s = spec("crasher", vec![python(), fixture("fake_exit1.py")]);
    assert_eq!(status_of(&mut pm, &s, None).state, RunState::Error);
}

#[test]
fn autorestart_is_rate_limited_per_five_minutes() {
    let (mut pm, _dir) = manager("rate");
    let results: Vec<bool> = (0..4).map(|_| pm.may_autorestart("c", 2)).collect();
    assert_eq!(results, vec![true, true, false, false]);
}

#[test]
fn stop_owned_is_false_for_an_app_nobody_started() {
    let (mut pm, _dir) = manager("none");
    assert!(!pm.stop_owned("never-started", Duration::from_secs(1)));
    assert!(!pm.is_stopping("never-started"));
}

#[test]
fn a_record_whose_start_time_does_not_match_is_dropped_and_never_signalled() {
    let dir = temp_dir("reuse");
    let me = std::process::id() as i32;
    let mut apps = std::collections::BTreeMap::new();
    apps.insert(
        "impostor".to_string(),
        OwnedEntry {
            pid: me,
            started: "Mon Jan  1 00:00:00 1990".to_string(),
        },
    );
    owned::save(&dir.join("owned.json"), &OwnedFile { apps }).expect("save");

    let mut pm = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));
    assert_eq!(
        pm.owned_pid("impostor"),
        None,
        "a reused PID must not count as owned"
    );
    assert!(!pm.stop_owned("impostor", Duration::from_secs(1)));
    // Reaching this line proves the recorded PID (this test process) was not signalled.
}

#[test]
fn a_second_session_adopts_and_can_stop_a_process_the_first_started() {
    let (mut first, dir) = manager("adopt");
    let pid = first
        .launch(&spec(
            "adopted",
            vec![python(), fixture("fake_sleep.py"), "30".into()],
        ))
        .expect("launch");

    let mut second = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));
    assert_eq!(second.owned_pid("adopted"), Some(pid));
    assert!(second.stop_owned("adopted", Duration::from_secs(1)));

    // The first session still holds the child handle, so it must reap the exited child
    // (otherwise the zombie keeps the start time and looks alive).
    let stopped = wait_for(Duration::from_secs(5), || {
        first.tick();
        second.tick();
        second.owned_pid("adopted").is_none()
    });
    assert!(stopped, "second session could not stop the adopted process");
}

#[test]
fn http_fixture_reports_running_once_its_probe_answers() {
    let (mut pm, _dir) = manager("http");
    let port = free_port();
    let url = format!("http://127.0.0.1:{port}/");
    let mut web = spec(
        "web",
        vec![python(), fixture("fake_http.py"), port.to_string()],
    );
    web.port = Some(port);
    web.probe = Some(url.clone());

    pm.launch(&web).expect("launch");
    let answered = wait_for(Duration::from_secs(10), || {
        pm.tick();
        probe_http(&url, Duration::from_millis(300)).is_some()
    });
    assert!(answered, "fake_http never answered");

    let status = status_of(&mut pm, &web, probe_http(&url, Duration::from_millis(300)));
    assert_eq!(status.state, RunState::Running);
    assert!(pm.stop_owned("web", Duration::from_secs(1)));
    assert!(wait_for(Duration::from_secs(5), || {
        pm.tick();
        pm.owned_pid("web").is_none()
    }));
}
