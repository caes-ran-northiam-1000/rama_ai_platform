//! The bundled registry, compiled into the core as the default source.

use serde::Deserialize;

use super::{AppSpec, Vars};
use crate::Result;

/// The bundled `apps/registry/apps.toml` (source of truth; copied to src-tauri resources).
pub const BUILTIN_TOML: &str = include_str!("../../../../apps/registry/apps.toml");

#[derive(Deserialize)]
struct File {
    #[serde(default)]
    app: Vec<AppSpec>,
}

pub fn parse(text: &str, vars: &Vars) -> Result<Vec<AppSpec>> {
    let file: File = toml::from_str(text)?;
    Ok(file
        .app
        .into_iter()
        .map(|app| expand_spec(app, vars))
        .collect())
}

fn expand_spec(mut app: AppSpec, vars: &Vars) -> AppSpec {
    // Record which placeholder the executable came from before expanding it.
    app.interpreter_from = app
        .cmd
        .first()
        .and_then(|first| first.strip_prefix("${"))
        .and_then(|rest| rest.strip_suffix('}'))
        .map(str::to_string);
    app.cmd = app.cmd.iter().map(|s| vars.expand(s)).collect();
    app.cwd = app.cwd.map(|s| vars.expand(&s));
    for value in app.env.values_mut() {
        *value = vars.expand(value);
    }
    app.url = app.url.map(|s| vars.expand(&s));
    app.probe = app.probe.map(|s| vars.expand(&s));
    app
}
