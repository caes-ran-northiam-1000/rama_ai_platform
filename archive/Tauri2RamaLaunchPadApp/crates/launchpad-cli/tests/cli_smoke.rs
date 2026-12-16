//! The CLI binary end to end, with an isolated RAMA_LAUNCHPAD_HOME.

use std::process::Command;

fn cli(home: &str) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_rama-launchpad"));
    command
        .env("RAMA_LAUNCHPAD_HOME", home)
        .env_remove("RAMA_ROOT");
    command
}

fn home(label: &str) -> String {
    let dir = std::env::temp_dir().join(format!("lp-cli-{label}-{}", std::process::id()));
    std::fs::create_dir_all(&dir).expect("temp home");
    dir.to_string_lossy().into_owned()
}

#[test]
fn list_json_contains_every_visible_card() {
    let out = cli(&home("list"))
        .args(["list", "--json"])
        .output()
        .expect("run");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(text.contains("\"key\": \"platform\""));
    assert!(text.contains("\"key\": \"v4legacy\""));
    assert!(
        !text.contains("\"key\": \"vision\""),
        "vision ships disabled"
    );
}

#[test]
fn unknown_app_is_a_clear_error() {
    let out = cli(&home("unknown"))
        .args(["start", "nope"])
        .output()
        .expect("run");
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("unknown app 'nope'"));
}

#[test]
fn doctor_json_has_globals_and_rows() {
    let out = cli(&home("doctor"))
        .args(["doctor", "--json"])
        .output()
        .expect("run");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(text.contains("\"globals\""));
    assert!(text.contains("\"rows\""));
    assert!(text.contains("\"interpreter_from\": \"GUI_PY\""));
}

#[test]
fn external_stop_requires_permission() {
    let out = cli(&home("ext"))
        .args(["stop", "tfcc", "--external"])
        .output()
        .expect("run");
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("external_stop"));
}
