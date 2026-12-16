//! Port preflight: a busy declared port is reported before the child is spawned, with the
//! owning PID when lsof can tell. Ports PortTests in test_hardening.py.

mod common;

use std::net::TcpListener;

use common::*;
use launchpad_core::preflight::launch_problem;
use launchpad_core::probe::{port_busy, port_listeners};
use launchpad_core::process::ProcessManager;

#[test]
fn busy_port_is_reported_and_launch_is_refused_before_spawning() {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
    let port = listener.local_addr().expect("addr").port();

    let mut blocked = spec(
        "blocked",
        vec![python(), fixture("fake_sleep.py"), "5".into()],
    );
    blocked.port = Some(port);

    let problem = launch_problem(&blocked, &temp_dir("pf")).expect("expected a problem");
    assert!(
        problem.contains(&format!("port {port} is already in use")),
        "{problem}"
    );

    let dir = temp_dir("pf-launch");
    let mut pm = ProcessManager::new(dir.clone(), dir.join("logs"), dir.join("owned.json"));
    let err = pm.launch(&blocked).expect_err("launch must be refused");
    assert!(err.to_string().contains("already in use"), "{err}");
    assert_eq!(
        pm.owned_pid("blocked"),
        None,
        "nothing may have been started"
    );

    let owners = port_listeners(port);
    if !owners.is_empty() {
        assert!(
            owners.contains(&(std::process::id() as i32)),
            "lsof owners: {owners:?}"
        );
    }
    drop(listener);
}

#[test]
fn free_port_passes_preflight() {
    let port = free_port();
    assert!(!port_busy(port));
    let mut app = spec("free", vec![python(), fixture("fake_sleep.py"), "1".into()]);
    app.port = Some(port);
    assert_eq!(launch_problem(&app, &temp_dir("pf-free")), None);
}
