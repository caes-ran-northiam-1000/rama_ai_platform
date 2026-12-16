//! User overlay (apps.json): hide, override with locked fields, add, and reporting of bad
//! entries. Ports AppStoreTests in test_core.py and test_overlay in test_hardening.py.

mod common;

use std::path::{Path, PathBuf};

use common::*;
use launchpad_core::registry::{self, Registry, Vars, BUILTIN_TOML};

fn load_with(overlay_json: &str, vars: &Vars) -> (Registry, PathBuf) {
    let dir = temp_dir("overlay");
    let path = dir.join("apps.json");
    std::fs::write(&path, overlay_json).expect("write overlay");
    let reg = registry::load_from_str(BUILTIN_TOML, vars, &path).expect("load");
    (reg, dir)
}

fn has(reg: &Registry, key: &str) -> bool {
    reg.apps.iter().any(|a| a.key == key)
}

#[test]
fn hidden_app_is_removed() {
    let (reg, _) = load_with(r#"{"hidden":["slm"]}"#, &Vars::for_root(None));
    assert!(!has(&reg, "slm"));
    assert_eq!(reg.apps.len(), 27);
}

#[test]
fn override_changes_fields_and_expands_placeholders() {
    let vars = Vars::for_root(Some(Path::new("/opt/rama")));
    let (reg, _) = load_with(
        r#"{"overrides":{"rcs":{"name":"Coffee","env":{"A":"1"}},"workbench":{"cwd":"${ROOT}/data"}}}"#,
        &vars,
    );
    let rcs = reg.get("rcs").expect("rcs");
    assert_eq!(rcs.name, "Coffee");
    assert_eq!(rcs.env.get("A").map(String::as_str), Some("1"));
    let workbench = reg.get("workbench").expect("workbench");
    assert_eq!(workbench.cwd.as_deref(), Some("/opt/rama/data"));
}

#[test]
fn identity_fields_cannot_be_overridden() {
    let (reg, _) = load_with(
        r#"{"overrides":{"rcs":{"key":"other","kind":"link"}}}"#,
        &Vars::for_root(None),
    );
    assert!(has(&reg, "rcs"), "key must stay");
    assert_eq!(
        reg.get("rcs").expect("rcs").kind,
        launchpad_core::registry::Kind::App
    );
    assert!(
        reg.warnings.iter().any(|w| w.contains("locked")),
        "{:?}",
        reg.warnings
    );
}

#[test]
fn unknown_override_is_reported() {
    let (reg, _) = load_with(
        r#"{"overrides":{"zzz":{"name":"x"}}}"#,
        &Vars::for_root(None),
    );
    assert!(
        reg.warnings.iter().any(|w| w.contains("unknown app 'zzz'")),
        "{:?}",
        reg.warnings
    );
}

#[test]
fn valid_added_app_appears_with_home_expanded() {
    let (reg, _) = load_with(
        r#"{"add":[{"key":"my-tool","name":"My Tool","kind":"app","section":"Tools","cmd":["python3","tool.py"],"cwd":"~/code/tool"}]}"#,
        &Vars::for_root(None),
    );
    let tool = reg.get("my-tool").expect("added");
    let cwd = tool.cwd.clone().expect("cwd");
    assert!(!cwd.starts_with('~'), "tilde must expand: {cwd}");
    assert!(cwd.ends_with("code/tool"));
}

#[test]
fn invalid_added_app_is_skipped_with_a_reason() {
    let (reg, _) = load_with(
        r#"{"add":[{"key":"bad","name":"Bad","kind":"app"}]}"#,
        &Vars::for_root(None),
    );
    assert!(!has(&reg, "bad"));
    assert!(
        reg.warnings.iter().any(|w| w.contains("cmd")),
        "{:?}",
        reg.warnings
    );
}

#[test]
fn duplicate_added_key_is_skipped() {
    let (reg, _) = load_with(
        r#"{"add":[{"key":"rcs","name":"Copy","kind":"app","cmd":["x"]}]}"#,
        &Vars::for_root(None),
    );
    assert_eq!(reg.get("rcs").expect("rcs").name, "Rama Coffee Shop");
    assert!(
        reg.warnings.iter().any(|w| w.contains("duplicate")),
        "{:?}",
        reg.warnings
    );
}

#[test]
fn unknown_dependency_in_an_added_app_is_a_warning_not_fatal() {
    let (reg, _) = load_with(
        r#"{"add":[{"key":"orphan","name":"Orphan","kind":"app","cmd":["x"],"depends_on":["ghost"]}]}"#,
        &Vars::for_root(None),
    );
    assert!(has(&reg, "orphan"));
    assert!(
        reg.warnings
            .iter()
            .any(|w| w.contains("dependency problem")),
        "{:?}",
        reg.warnings
    );
}

#[test]
fn malformed_overlay_is_reported_and_builtin_cards_still_load() {
    let (reg, _) = load_with("{", &Vars::for_root(None));
    assert_eq!(reg.apps.len(), 28);
    assert!(
        reg.warnings.iter().any(|w| w.contains("unreadable")),
        "{:?}",
        reg.warnings
    );
}
