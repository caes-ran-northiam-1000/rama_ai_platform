//! App registry: typed specs, placeholder expansion and the user overlay.
//!
//! Load order: bundled `apps.toml`, then `~/.rama_launchpad/apps.json` (hide, override,
//! add). Bad entries are reported as warnings and skipped; they never stop startup.

pub mod builtin;
pub mod overlay;
pub mod schema;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::{deps, Result};

pub use builtin::BUILTIN_TOML;
pub use schema::validate;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    /// Native GUI or CLI process Launchpad starts and stops.
    App,
    /// Process plus a browser tab.
    Web,
    /// Background server (daemon, backend).
    Service,
    /// Opens a terminal window (macOS).
    Terminal,
    /// Model load or unload handled through the daemon.
    Daemonload,
    /// Open-only link; never starts a process.
    Link,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AppSpec {
    pub key: String,
    pub name: String,
    #[serde(default = "default_glyph")]
    pub glyph: String,
    #[serde(default = "default_desc")]
    pub desc: String,
    pub kind: Kind,
    #[serde(default = "default_section")]
    pub section: String,
    #[serde(default)]
    pub cmd: Vec<String>,
    #[serde(default)]
    pub cwd: Option<String>,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub probe: Option<String>,
    #[serde(default)]
    pub port: Option<u16>,
    #[serde(default)]
    pub process_pattern: Option<String>,
    #[serde(default)]
    pub depends_on: Vec<String>,
    #[serde(default)]
    pub external_stop: bool,
    /// False for open-only cards: they can never be stopped.
    #[serde(default = "yes")]
    pub stop: bool,
    /// False hides the card (the vision card ships disabled).
    #[serde(default = "yes")]
    pub enabled: bool,
    /// Placeholder the interpreter came from (for example "GUI_PY"), set at load time.
    /// The doctor report shows it.
    #[serde(default)]
    pub interpreter_from: Option<String>,
}

fn default_glyph() -> String {
    "•".into()
}
fn default_desc() -> String {
    "User-defined entry.".into()
}
fn default_section() -> String {
    "Tools".into()
}
fn yes() -> bool {
    true
}

/// Placeholder values used when expanding registry strings.
#[derive(Debug, Clone, Default)]
pub struct Vars(pub BTreeMap<String, String>);

impl Vars {
    /// Build the variables from the Rama checkout (None until the user sets one).
    /// Interpreter resolution mirrors rama_launchpad_core/ui/environment.py.
    pub fn for_root(root: Option<&Path>) -> Self {
        let home = dirs::home_dir().unwrap_or_default();
        let desktop = dirs::desktop_dir().unwrap_or_else(|| home.join("Desktop"));
        let root_path = root.map(Path::to_path_buf).unwrap_or_default();

        let py = pick(root_path.join(".venv/bin/python"), "python3");
        let (gui_py, gui_source) = gui_python(&py);
        let engine_py = pick(root_path.join("rama-platform/.venv/bin/python"), &py);
        let platform_server = root_path
            .join("rama-platform/.venv/bin/rama-server")
            .to_string_lossy()
            .into_owned();
        let tfcc_py = pick(
            PathBuf::from("/Library/Frameworks/Python.framework/Versions/3.15/bin/python3"),
            &py,
        );
        let noteside_py = pick(desktop.join("NoteSidePanel/.venv/bin/python"), &gui_py);
        let maya_py = pick(
            root_path.join("archive/rama-data-workbench/maya_data_workbench/.venv/bin/python"),
            &py,
        );

        let entries: [(&str, String); 16] = [
            ("ROOT", root_path.to_string_lossy().into_owned()),
            ("HOME", home.to_string_lossy().into_owned()),
            ("DESKTOP", desktop.to_string_lossy().into_owned()),
            ("PY", py),
            ("GUI_PY", gui_py),
            ("GUI_PY_SOURCE", gui_source),
            ("ENGINE_PY", engine_py),
            ("PLATFORM_SERVER", platform_server),
            ("NPM", "npm".into()),
            ("BACKEND_URL", "http://127.0.0.1:8798".into()),
            ("V5_FRONTEND_URL", "http://localhost:5173".into()),
            ("V4_LEGACY_URL", "http://127.0.0.1:8798".into()),
            ("VISION_URL", String::new()),
            ("TFCC_PY", tfcc_py),
            ("NOTESIDE_PY", noteside_py),
            ("MAYA_PY", maya_py),
        ];
        Vars(
            entries
                .into_iter()
                .map(|(k, v)| (k.to_string(), v))
                .collect(),
        )
    }

    /// Value of a variable, or an empty string.
    pub fn get(&self, name: &str) -> String {
        self.0.get(name).cloned().unwrap_or_default()
    }

    /// Replace `${NAME}` placeholders and a leading `~/`.
    pub fn expand(&self, text: &str) -> String {
        let mut out = text.to_string();
        for (name, value) in &self.0 {
            out = out.replace(&format!("${{{name}}}"), value);
        }
        if let (Some(rest), Some(home)) = (out.strip_prefix("~/"), self.0.get("HOME")) {
            return format!("{home}/{rest}");
        }
        out
    }
}

/// Port of GUI_PY_CANDIDATES in ui/environment.py: the first existing of
/// /opt/anaconda3/bin/python3, the running interpreter (python3 on PATH), then PY.
fn gui_python(py: &str) -> (String, String) {
    let running = which("python3").unwrap_or_else(|| PathBuf::from("python3"));
    let candidates = [
        (
            PathBuf::from("/opt/anaconda3/bin/python3"),
            "candidate 1 of 3: /opt/anaconda3/bin/python3",
        ),
        (running, "candidate 2 of 3: running python3"),
        (PathBuf::from(py), "candidate 3 of 3: PY"),
    ];
    for (path, label) in candidates {
        if path.exists() {
            return (path.to_string_lossy().into_owned(), label.to_string());
        }
    }
    (
        py.to_string(),
        "fallback: PY (no candidate exists)".to_string(),
    )
}

/// Find an executable on PATH.
pub fn which(name: &str) -> Option<PathBuf> {
    let paths = std::env::var_os("PATH")?;
    std::env::split_paths(&paths)
        .map(|dir| dir.join(name))
        .find(|candidate| candidate.is_file())
}

fn pick(candidate: PathBuf, fallback: &str) -> String {
    if candidate.exists() {
        candidate.to_string_lossy().into_owned()
    } else {
        fallback.to_string()
    }
}

/// Expand placeholders recursively through a JSON value.
pub fn expand_value(value: &Value, vars: &Vars) -> Value {
    match value {
        Value::String(s) => Value::String(vars.expand(s)),
        Value::Array(items) => Value::Array(items.iter().map(|v| expand_value(v, vars)).collect()),
        Value::Object(map) => Value::Object(
            map.iter()
                .map(|(k, v)| (k.clone(), expand_value(v, vars)))
                .collect(),
        ),
        other => other.clone(),
    }
}

/// Result of loading the registry: enabled, merged apps plus warnings for the UI.
#[derive(Debug, Clone, Default)]
pub struct Registry {
    pub apps: Vec<AppSpec>,
    pub warnings: Vec<String>,
}

impl Registry {
    pub fn get(&self, key: &str) -> Option<&AppSpec> {
        self.apps.iter().find(|a| a.key == key)
    }
}

/// Load the bundled registry merged with the user overlay at `overlay_path`.
pub fn load(vars: &Vars, overlay_path: &Path) -> Result<Registry> {
    load_from_str(BUILTIN_TOML, vars, overlay_path)
}

/// Same as [`load`], but with the registry text supplied by the caller (the Tauri app
/// reads its copy from the bundle resources).
pub fn load_from_str(builtin: &str, vars: &Vars, overlay_path: &Path) -> Result<Registry> {
    let mut apps = builtin::parse(builtin, vars)?;
    let mut warnings = Vec::new();
    let overlay = overlay::load(overlay_path, &mut warnings);
    overlay::apply(&mut apps, &overlay, vars, &mut warnings);
    if let Err(err) = deps::start_order(&apps) {
        warnings.push(err.to_string());
    }
    apps.retain(|a| a.enabled && !overlay.hidden.contains(&a.key));
    Ok(Registry { apps, warnings })
}
