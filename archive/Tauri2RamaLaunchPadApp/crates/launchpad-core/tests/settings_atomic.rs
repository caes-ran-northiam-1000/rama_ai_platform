//! Settings: defaults, clamping, atomic saves, and corrupt-file recovery.

mod common;

use common::*;
use launchpad_core::settings::Settings;

#[test]
fn defaults_match_the_python_app() {
    let s = Settings::default();
    assert_eq!(s.probe_timeout_ms, 400);
    assert_eq!(s.stop_grace_s, 3.0);
    assert!(!s.allow_external_stop);
    assert!(s.confirm_external_stop);
    assert_eq!(s.quit_behavior, "leave_running");
    assert!(!s.telemetry, "decision 5: no telemetry");
}

#[test]
fn out_of_range_values_are_clamped_and_bad_choices_reset() {
    let s = Settings {
        columns: 9,
        probe_interval_s: 0.01,
        theme: "neon".into(),
        sort: "zzz".into(),
        quit_behavior: "x".into(),
        autorestart_max: 0,
        ..Settings::default()
    }
    .normalized();
    assert_eq!(s.columns, 5);
    assert_eq!(s.probe_interval_s, 0.5);
    assert_eq!(s.theme, "light");
    assert_eq!(s.sort, "default");
    assert_eq!(s.quit_behavior, "leave_running");
    assert_eq!(s.autorestart_max, 1);
}

#[test]
fn save_then_load_round_trips_and_leaves_no_temp_files() {
    let dir = temp_dir("settings");
    let path = dir.join("settings.json");
    let original = Settings {
        rama_root: "/x".into(),
        theme: "dark".into(),
        ..Settings::default()
    };
    original.save(&path).expect("save");

    let (loaded, notes) = Settings::load(&path);
    assert!(notes.is_empty());
    assert_eq!(loaded.rama_root, "/x");
    assert_eq!(loaded.theme, "dark");

    let temps: Vec<String> = std::fs::read_dir(&dir)
        .expect("read_dir")
        .map(|e| e.expect("entry").file_name().to_string_lossy().into_owned())
        .filter(|name| name.ends_with(".tmp"))
        .collect();
    assert!(temps.is_empty(), "leftover temp files: {temps:?}");
}

#[test]
fn corrupt_file_is_backed_up_and_defaults_are_used() {
    let dir = temp_dir("settings-bad");
    let path = dir.join("settings.json");
    std::fs::write(&path, "{not json").expect("write");

    let (s, notes) = Settings::load(&path);
    assert_eq!(s, Settings::default());
    assert_eq!(notes.len(), 1);
    assert!(notes[0].contains("a copy was saved"), "{notes:?}");
    assert!(dir.join("settings.json.bak").exists());
}

#[test]
fn missing_file_gives_defaults_without_notes() {
    let dir = temp_dir("settings-missing");
    let (s, notes) = Settings::load(&dir.join("nope.json"));
    assert_eq!(s, Settings::default());
    assert!(notes.is_empty());
}
