use launchpad_core::{logs, paths};
use tauri::State;

use crate::state::AppState;

/// Last lines of an app's log, redacted. The key must be a registry app (no path tricks).
#[tauri::command]
pub fn tail_log(
    key: String,
    lines: Option<usize>,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let inner = state.lock();
    if inner.registry.get(&key).is_none() {
        return Err(format!("unknown app '{key}'"));
    }
    let count = lines.unwrap_or(inner.settings.tail_lines as usize);
    Ok(logs::tail(
        &paths::log_dir().join(format!("{key}.log")),
        count,
    ))
}
