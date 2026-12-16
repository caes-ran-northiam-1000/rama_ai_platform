//! Live status per app, combining ownership, external matches and health probes.

use std::path::Path;
use std::time::Duration;

use serde::Serialize;

use crate::probe;
use crate::process::ProcessManager;
use crate::registry::{AppSpec, Kind};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum RunState {
    Stopped,
    Starting,
    Running,
    /// TERM was sent; the grace period is running and a KILL may follow.
    Stopping,
    /// Something else is answering or matches this app; Launchpad did not start it.
    External,
    /// The executable or folder is missing. Fix it in Settings.
    SetupNeeded,
    /// Last run exited with an error.
    Error,
    /// Open-only link that answers.
    Open,
}

#[derive(Debug, Clone, Serialize)]
pub struct AppStatus {
    pub key: String,
    pub state: RunState,
    pub pid: Option<i32>,
    pub external_pids: Vec<i32>,
    pub probe_ms: Option<u64>,
    pub uptime_s: Option<u64>,
    pub exit_code: Option<i32>,
    pub problem: Option<String>,
}

/// Why an app cannot run as configured, or None.
pub fn setup_problem(spec: &AppSpec, root: &Path) -> Option<String> {
    if matches!(spec.kind, Kind::Link | Kind::Terminal | Kind::Daemonload) {
        return None;
    }
    let exe = spec.cmd.first()?;
    if exe.contains('/') && !Path::new(exe).exists() {
        return Some(format!("missing executable: {exe}"));
    }
    if let Some(cwd) = &spec.cwd {
        if !root.join(cwd).is_dir() {
            return Some(format!("missing folder: {cwd}"));
        }
    }
    None
}

pub fn status_of(pm: &mut ProcessManager, spec: &AppSpec, probe_ms: Option<u64>) -> AppStatus {
    let exit_code = pm.last_exit.get(&spec.key).copied();
    let mut status = AppStatus {
        key: spec.key.clone(),
        state: RunState::Stopped,
        pid: None,
        external_pids: Vec::new(),
        probe_ms,
        uptime_s: None,
        exit_code,
        problem: None,
    };
    if let Some(problem) = setup_problem(spec, &pm.root) {
        status.state = RunState::SetupNeeded;
        status.problem = Some(problem);
        return status;
    }
    let pid = pm.owned_pid(&spec.key);
    let stopping = pm.is_stopping(&spec.key);
    status.pid = pid;
    status.uptime_s = pm.uptime_s(&spec.key);
    status.external_pids = pm.external_pids(spec);
    let external = !status.external_pids.is_empty();
    status.state = match (pid, probe_ms, spec.kind) {
        (_, Some(_), Kind::Link) => RunState::Open,
        (None, _, Kind::Link) => RunState::Stopped,
        (Some(_), _, _) if stopping => RunState::Stopping,
        (Some(_), Some(_), _) => RunState::Running,
        (Some(_), None, _) if spec.probe.is_some() => RunState::Starting,
        (Some(_), None, _) => RunState::Running,
        (None, Some(_), _) => RunState::External,
        (None, None, _) if external => RunState::External,
        (None, None, _) if matches!(exit_code, Some(c) if c != 0) => RunState::Error,
        (None, None, _) => RunState::Stopped,
    };
    status
}

/// Probe every app that declares a probe (in parallel), then build all statuses.
pub fn snapshot(pm: &mut ProcessManager, apps: &[AppSpec], timeout: Duration) -> Vec<AppStatus> {
    let urls: Vec<(String, String)> = apps
        .iter()
        .filter_map(|a| a.probe.clone().map(|p| (a.key.clone(), p)))
        .collect();
    let probes = probe::probe_many(&urls, timeout);
    apps.iter()
        .map(|a| status_of(pm, a, probes.get(&a.key).copied().flatten()))
        .collect()
}
