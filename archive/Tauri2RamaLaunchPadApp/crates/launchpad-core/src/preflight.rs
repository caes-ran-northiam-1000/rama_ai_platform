//! Checks that run before a child process is spawned, so the failure message names the
//! cause ("port 8798 is already in use by PID 123") instead of a bind error in the log.

use std::path::Path;

use crate::probe;
use crate::registry::AppSpec;
use crate::status::setup_problem;

/// Why `spec` should not be launched right now, or None.
pub fn launch_problem(spec: &AppSpec, root: &Path) -> Option<String> {
    if let Some(problem) = setup_problem(spec, root) {
        return Some(problem);
    }
    let port = spec.port?;
    if !probe::port_busy(port) {
        return None;
    }
    Some(match probe::port_listeners(port).first() {
        Some(pid) => format!("port {port} is already in use by PID {pid}"),
        None => format!("port {port} is already in use"),
    })
}
