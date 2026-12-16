//! The bundled registry: all 29 launch cards from Rama Launchpad 3.1, valid specs,
//! vision disabled by default, and interpreter provenance recorded per card.

mod common;

use std::collections::HashSet;

use common::temp_dir;
use launchpad_core::deps::start_order;
use launchpad_core::registry::{self, validate, Vars};

#[test]
fn builtin_has_all_29_launch_cards_with_unique_keys() {
    let apps =
        registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None)).expect("parse");
    assert_eq!(apps.len(), 29);
    let keys: HashSet<&str> = apps.iter().map(|a| a.key.as_str()).collect();
    assert_eq!(keys.len(), 29, "duplicate keys");
}

#[test]
fn only_the_vision_card_ships_disabled() {
    let apps =
        registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None)).expect("parse");
    let disabled: Vec<&str> = apps
        .iter()
        .filter(|a| !a.enabled)
        .map(|a| a.key.as_str())
        .collect();
    assert_eq!(disabled, vec!["vision"]);
}

#[test]
fn every_builtin_card_is_valid() {
    let apps =
        registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None)).expect("parse");
    for app in &apps {
        assert!(
            validate(app).is_empty(),
            "{} invalid: {:?}",
            app.key,
            validate(app)
        );
    }
}

#[test]
fn loaded_registry_has_28_visible_cards_and_no_warnings() {
    let dir = temp_dir("schema");
    let reg = registry::load_from_str(
        registry::BUILTIN_TOML,
        &Vars::for_root(None),
        &dir.join("missing-apps.json"),
    )
    .expect("load");
    assert_eq!(reg.apps.len(), 28);
    assert!(reg.warnings.is_empty(), "{:?}", reg.warnings);
    let order = start_order(&reg.apps).expect("order");
    let at = |k: &str| order.iter().position(|x| x == k).expect(k);
    assert!(at("loadmodel") < at("platform"));
    assert!(at("platform") < at("frontend"));
}

#[test]
fn interpreter_provenance_is_recorded_per_card() {
    let apps =
        registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None)).expect("parse");
    let from = |key: &str| {
        apps.iter()
            .find(|a| a.key == key)
            .unwrap_or_else(|| panic!("no card {key}"))
            .interpreter_from
            .clone()
    };
    assert_eq!(from("rcs").as_deref(), Some("PY"));
    assert_eq!(from("sentiment").as_deref(), Some("GUI_PY"));
    assert_eq!(from("daemon").as_deref(), Some("ENGINE_PY"));
    assert_eq!(from("frontend").as_deref(), Some("NPM"));
    assert_eq!(
        from("aib"),
        None,
        "aib runs a venv binary, not a placeholder"
    );
}

#[test]
fn validate_rejects_bad_specs() {
    let mut bad_port = common::spec("p1", vec!["x".into()]);
    bad_port.port = Some(0);
    assert!(validate(&bad_port).iter().any(|p| p.contains("port")));

    let bad_key = common::spec("bad key!", vec!["x".into()]);
    assert!(validate(&bad_key).iter().any(|p| p.contains("key")));

    let mut self_dep = common::spec("loop", vec!["x".into()]);
    self_dep.depends_on = vec!["loop".into()];
    assert!(validate(&self_dep).iter().any(|p| p.contains("depend")));

    let mut no_cmd = common::spec("empty", vec![]);
    no_cmd.kind = launchpad_core::registry::Kind::App;
    assert!(validate(&no_cmd).iter().any(|p| p.contains("cmd")));
}
