use std::time::Duration;

use tauri::{AppHandle, Emitter, State};

use crate::state::{AppState, Snapshot};

#[tauri::command]
pub fn get_snapshot(state: State<'_, AppState>) -> Snapshot {
    state.lock().snapshot()
}

/// Start one app. Errors (missing executable, port in use) are returned to the UI, which
/// keeps them on the card. A successful start emits a fresh snapshot at once.
#[tauri::command]
pub fn start_app(key: String, app: AppHandle, state: State<'_, AppState>) -> Result<i32, String> {
    let mut inner = state.lock();
    let spec = inner
        .registry
        .get(&key)
        .cloned()
        .ok_or_else(|| format!("unknown app '{key}'"))?;
    let pid = inner.pm.launch(&spec).map_err(|e| e.to_string())?;
    let _ = app.emit("snapshot", inner.snapshot());
    Ok(pid)
}

/// Stop one app. Owned processes stop without a prompt. External matches need the app
/// (or global) external-stop permission, and the user's confirmation when that setting
/// is on. The backend enforces this, so the UI cannot skip it.
#[tauri::command]
pub fn stop_app(
    key: String,
    external: bool,
    confirmed: bool,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<Vec<i32>, String> {
    let mut inner = state.lock();
    let spec = inner
        .registry
        .get(&key)
        .cloned()
        .ok_or_else(|| format!("unknown app '{key}'"))?;
    if !spec.stop {
        return Err(format!("'{key}' is open-only and cannot be stopped"));
    }
    let grace = Duration::from_secs_f64(inner.settings.stop_grace_s);
    let result = if external {
        if !(spec.external_stop || inner.settings.allow_external_stop) {
            return Err(format!(
                "external stop is not allowed for '{key}'. Turn on \"Allow stopping external processes\" in Settings."
            ));
        }
        if inner.settings.confirm_external_stop && !confirmed {
            return Err("confirmation required to stop an external process".into());
        }
        Ok(inner.pm.stop_external(&spec, grace))
    } else if inner.pm.stop_owned(&key, grace) {
        Ok(Vec::new())
    } else {
        Err(format!("'{key}' is not running under Launchpad"))
    };
    let _ = app.emit("snapshot", inner.snapshot());
    result
}
