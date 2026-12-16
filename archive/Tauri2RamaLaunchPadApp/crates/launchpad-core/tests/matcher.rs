//! External-process matching: exact tokens, shell tools excluded, curated regexes, and
//! exclusions. Ports ProcessTests in test_core.py, with the same explicit argv rows.

mod common;

use common::*;
use launchpad_core::process::matcher::{derive_pattern, match_external};
use launchpad_core::process::table::{ProcRow, ProcessTable};
use launchpad_core::registry::{self, Vars};
use std::path::Path;

fn row(pid: i32, argv: &[&str]) -> ProcRow {
    ProcRow {
        pid,
        argv: argv.iter().map(|s| s.to_string()).collect(),
        command: argv.join(" "),
    }
}

#[test]
fn external_match_is_an_exact_token_not_a_substring() {
    let table = ProcessTable::from_rows(vec![
        row(10, &["python3", "/x/studio.py"]),
        row(11, &["vim", "studio.py"]),
        row(12, &["python3", "/x/not_studio.py.bak"]),
        row(13, &["python3", "other.py", "--note", "studio.py is great"]),
    ]);
    let target = spec("t", vec!["python3".into(), "studio.py".into()]);
    assert_eq!(match_external(&target, &table, &[]), vec![10]);
}

#[test]
fn editors_and_shell_tools_are_never_matched() {
    let table = ProcessTable::from_rows(vec![row(11, &["vim", "studio.py"])]);
    let target = spec("t", vec!["python3".into(), "studio.py".into()]);
    assert!(match_external(&target, &table, &[]).is_empty());
}

#[test]
fn curated_regex_pattern_matches_and_respects_exclusions() {
    let table = ProcessTable::from_rows(vec![row(20, &["rama-server", "serve", "--port", "8798"])]);
    let mut target = spec("p", vec!["x".into()]);
    target.process_pattern = Some("rama-server.*--port 8798".into());
    assert_eq!(match_external(&target, &table, &[]), vec![20]);
    assert!(match_external(&target, &table, &[20]).is_empty());
}

#[test]
fn builtin_platform_pattern_matches_the_real_backend_command_line() {
    let apps =
        registry::builtin::parse(registry::BUILTIN_TOML, &Vars::for_root(None)).expect("parse");
    let platform = apps
        .iter()
        .find(|a| a.key == "platform")
        .expect("platform card");
    let command = "python -m rama_server --root ../.. serve --port 8798";
    let table = ProcessTable::from_rows(vec![ProcRow {
        pid: 30,
        argv: command.split_whitespace().map(str::to_string).collect(),
        command: command.to_string(),
    }]);
    assert_eq!(match_external(platform, &table, &[]), vec![30]);
}

#[test]
fn derive_pattern_uses_module_names_and_script_names() {
    let module = spec(
        "m",
        vec!["python3".into(), "-m".into(), "rama_coffee_shop.rcs".into()],
    );
    assert_eq!(
        derive_pattern(&module),
        Some(("rama_coffee_shop.rcs".to_string(), false))
    );
    let script = spec("s", vec!["python3".into(), "/a/b/studio.py".into()]);
    assert_eq!(
        derive_pattern(&script),
        Some(("studio.py".to_string(), false))
    );
    let none = spec("n", vec!["npm".into(), "run".into(), "dev".into()]);
    assert_eq!(derive_pattern(&none), None);
    let _ = Path::new(".");
}
