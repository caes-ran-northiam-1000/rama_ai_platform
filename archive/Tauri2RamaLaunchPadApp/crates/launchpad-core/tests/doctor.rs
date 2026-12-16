//! Doctor report: per-card interpreter provenance, cwd checks, and the GUI interpreter.

mod common;

use std::path::Path;
use std::time::Duration;

use common::*;
use launchpad_core::doctor::report;
use launchpad_core::registry::{self, Vars};

#[test]
fn doctor_explains_each_card_when_no_root_is_set() {
    let vars = Vars::for_root(None);
    let dir = temp_dir("doctor");
    let apps = registry::load_from_str(registry::BUILTIN_TOML, &vars, &dir.join("none.json"))
        .expect("load")
        .apps;
    let r = report(&apps, &vars, Path::new(""), Duration::from_millis(100));

    assert_eq!(r.rows.len(), 28);
    assert!(r
        .globals
        .iter()
        .any(|(k, v)| k == "Rama root" && v == "not set"));
    assert!(r.globals.iter().any(|(k, _)| k == "GUI_PY chosen by"));

    let gui = r
        .rows
        .iter()
        .find(|row| row.key == "sentiment")
        .expect("sentiment row");
    assert_eq!(gui.interpreter_from.as_deref(), Some("GUI_PY"));
    assert!(
        gui.problem.is_some(),
        "its folder is missing without a root"
    );

    let rcs = r.rows.iter().find(|row| row.key == "rcs").expect("rcs row");
    assert_eq!(rcs.interpreter_from.as_deref(), Some("PY"));
    assert_eq!(rcs.port_state, "");
}

#[test]
fn gui_interpreter_source_names_a_candidate_or_the_fallback() {
    let source = Vars::for_root(None).get("GUI_PY_SOURCE");
    assert!(
        source.starts_with("candidate") || source.starts_with("fallback"),
        "unexpected source: {source}"
    );
    assert!(!Vars::for_root(None).get("GUI_PY").is_empty());
}
