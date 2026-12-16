//! Process identity: the start time reported by `ps`. A PID plus its start time
//! identifies one process, so a reused PID never matches.

use std::process::Command;

/// Start time string for `pid`, or None when the process is gone.
/// `LC_ALL=C` keeps the format stable across locales.
pub fn start_time(pid: i32) -> Option<String> {
    let out = Command::new("ps")
        .env("LC_ALL", "C")
        .args(["-o", "lstart=", "-p", &pid.to_string()])
        .output()
        .ok()?;
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if text.is_empty() {
        None
    } else {
        Some(text)
    }
}
