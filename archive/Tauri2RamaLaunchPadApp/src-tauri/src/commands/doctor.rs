use std::time::Duration;

use launchpad_core::doctor::{self, DoctorReport};
use tauri::State;

use crate::state::AppState;

#[tauri::command]
pub fn run_doctor(state: State<'_, AppState>) -> DoctorReport {
    let inner = state.lock();
    let timeout = Duration::from_millis(inner.settings.probe_timeout_ms);
    doctor::report(&inner.registry.apps, &inner.vars, &inner.pm.root, timeout)
}
