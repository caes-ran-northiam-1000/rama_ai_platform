//! Validation for app specs. Pure data checks; never runs anything.

use super::{AppSpec, Kind};

/// Human-readable problems. An empty list means the spec is usable.
pub fn validate(spec: &AppSpec) -> Vec<String> {
    let mut problems = Vec::new();
    if spec.key.trim().is_empty() {
        problems.push("missing 'key'".to_string());
    } else if !spec
        .key
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        problems.push("key may only contain letters, digits, '-' and '_'".to_string());
    }
    if spec.name.trim().is_empty() {
        problems.push("missing 'name'".to_string());
    }
    if matches!(spec.kind, Kind::App | Kind::Web | Kind::Service) && spec.cmd.is_empty() {
        problems.push("cmd must be a non-empty list".to_string());
    }
    if spec.port == Some(0) {
        problems.push("port must be 1-65535".to_string());
    }
    if spec.depends_on.iter().any(|d| d == &spec.key) {
        problems.push("an app cannot depend on itself".to_string());
    }
    problems
}
