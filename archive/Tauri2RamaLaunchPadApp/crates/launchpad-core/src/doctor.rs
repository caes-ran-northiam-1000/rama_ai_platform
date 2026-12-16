//! `doctor`: for every card, what it will run, which interpreter it resolved to, and
//! what is blocking it. The desktop app and the CLI both show this report.

use std::path::Path;
use std::time::Duration;

use serde::Serialize;

use crate::probe;
use crate::registry::{which, AppSpec, Kind, Vars};
use crate::status::setup_problem;

#[derive(Debug, Clone, Serialize)]
pub struct DoctorRow {
    pub key: String,
    pub name: String,
    pub kind: Kind,
    /// First element of the command.
    pub executable: Option<String>,
    /// Placeholder the executable resolved from, e.g. "GUI_PY".
    pub interpreter_from: Option<String>,
    pub executable_found: Option<bool>,
    pub cwd: Option<String>,
    pub cwd_found: Option<bool>,
    pub port: Option<u16>,
    /// "free", "in use", "in use by PID n", or empty when no port is declared.
    pub port_state: String,
    pub probe: Option<String>,
    pub probe_ms: Option<u64>,
    pub problem: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct DoctorReport {
    /// (label, value) pairs for the shared interpreters and paths.
    pub globals: Vec<(String, String)>,
    pub rows: Vec<DoctorRow>,
}

pub fn report(apps: &[AppSpec], vars: &Vars, root: &Path, timeout: Duration) -> DoctorReport {
    let root_label = if root.as_os_str().is_empty() {
        "not set".to_string()
    } else {
        root.display().to_string()
    };
    let globals = vec![
        ("Rama root".to_string(), root_label),
        ("PY".to_string(), vars.get("PY")),
        ("GUI_PY".to_string(), vars.get("GUI_PY")),
        ("GUI_PY chosen by".to_string(), vars.get("GUI_PY_SOURCE")),
        ("ENGINE_PY".to_string(), vars.get("ENGINE_PY")),
        ("npm".to_string(), vars.get("NPM")),
    ];
    DoctorReport {
        globals,
        rows: apps.iter().map(|spec| row(spec, root, timeout)).collect(),
    }
}

fn row(spec: &AppSpec, root: &Path, timeout: Duration) -> DoctorRow {
    let executable = spec.cmd.first().cloned();
    let executable_found = executable.as_ref().map(|exe| {
        if exe.contains('/') {
            Path::new(exe).exists()
        } else {
            which(exe).is_some()
        }
    });
    let cwd_found = spec.cwd.as_ref().map(|c| root.join(c).is_dir());
    let port_state = match spec.port {
        None => String::new(),
        Some(port) if !probe::port_busy(port) => "free".to_string(),
        Some(port) => match probe::port_listeners(port).first() {
            Some(pid) => format!("in use by PID {pid}"),
            None => "in use".to_string(),
        },
    };
    let probe_ms = spec
        .probe
        .as_deref()
        .and_then(|url| probe::probe_http(url, timeout));
    DoctorRow {
        key: spec.key.clone(),
        name: spec.name.clone(),
        kind: spec.kind,
        executable,
        interpreter_from: spec.interpreter_from.clone(),
        executable_found,
        cwd: spec.cwd.clone(),
        cwd_found,
        port: spec.port,
        port_state,
        probe: spec.probe.clone(),
        probe_ms,
        problem: setup_problem(spec, root),
    }
}
