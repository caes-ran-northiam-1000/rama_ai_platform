//! Dependency order and the start plan. Ports DependencyOrderTests in test_hardening.py.

mod common;

use common::*;
use launchpad_core::deps::{plan, start_order};
use launchpad_core::registry::{self, Vars};
use std::path::Path;

fn with_deps(key: &str, deps: &[&str]) -> launchpad_core::registry::AppSpec {
    let mut app = spec(key, vec!["x".into()]);
    app.depends_on = deps.iter().map(|d| d.to_string()).collect();
    app
}

#[test]
fn dependencies_come_first_and_order_is_stable() {
    let apps = vec![
        with_deps("frontend", &["platform"]),
        with_deps("platform", &["loadmodel"]),
        with_deps("loadmodel", &[]),
        with_deps("other", &[]),
    ];
    assert_eq!(
        start_order(&apps).expect("order"),
        vec!["loadmodel", "platform", "frontend", "other"]
    );
}

#[test]
fn unknown_dependency_is_an_error() {
    let err = start_order(&[with_deps("a", &["zzz"])]).expect_err("must fail");
    assert!(err.to_string().contains("unknown"), "{err}");
}

#[test]
fn dependency_cycle_is_an_error() {
    let apps = vec![with_deps("a", &["b"]), with_deps("b", &["a"])];
    let err = start_order(&apps).expect_err("must fail");
    assert!(err.to_string().contains("cycle"), "{err}");
}

#[test]
fn plan_for_the_web_app_starts_model_then_backend_then_web_app() {
    let apps = registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None))
        .expect("parse")
        .into_iter()
        .filter(|a| a.enabled)
        .collect::<Vec<_>>();
    assert_eq!(
        plan(&apps, "frontend").expect("plan"),
        vec!["loadmodel", "platform", "frontend"]
    );
}

#[test]
fn enabled_vision_starts_before_the_backend() {
    let dir = temp_dir("plan-vision");
    let overlay = dir.join("apps.json");
    std::fs::write(&overlay, r#"{"overrides":{"vision":{"enabled":true}}}"#).expect("write");
    let reg = registry::load_from_str(registry::BUILTIN_TOML, &Vars::for_root(None), &overlay)
        .expect("load");
    assert_eq!(
        plan(&reg.apps, "frontend").expect("plan"),
        vec!["loadmodel", "vision", "platform", "frontend"]
    );
    assert!(reg.warnings.is_empty(), "{:?}", reg.warnings);
    let _ = Path::new(".");
}
