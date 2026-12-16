use launchpad_core::paths;
use launchpad_core::settings::Settings;
use tauri::{State, Window};

use crate::state::AppState;

#[tauri::command]
pub fn open_folder_picker(window: Window) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    use std::sync::mpsc;

    let (tx, rx) = mpsc::channel();

    window.dialog().file().pick_folder(move |result| {
        let _ = tx.send(result);
    });

    // Block briefly to get the result (this is called from the main thread)
    // In production, you'd want to use an async event instead
    let result = rx.recv_timeout(std::time::Duration::from_secs(30))
        .map_err(|e| format!("dialog timeout: {e}"))?;

    let Some(path) = result else {
        return Ok(None);
    };

    Ok(Some(path.to_string()))
}

#[tauri::command]
pub fn get_settings(state: State<'_, AppState>) -> Settings {
    state.lock().settings.clone()
}

/// Merge a partial patch, validate, save atomically, and reload the registry (the root
/// may have changed). Unknown keys in the patch are ignored.
#[tauri::command]
pub fn update_settings(
    patch: serde_json::Value,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    let mut inner = state.lock();
    let mut current = serde_json::to_value(&inner.settings).map_err(|e| e.to_string())?;
    let Some(fields) = current.as_object_mut() else {
        return Err("settings are not an object".into());
    };
    let Some(patch) = patch.as_object() else {
        return Err("settings patch must be an object".into());
    };
    for (key, value) in patch {
        fields.insert(key.clone(), value.clone());
    }
    let next = serde_json::from_value::<Settings>(current)
        .map_err(|e| e.to_string())?
        .normalized();
    next.save(&paths::settings_path())
        .map_err(|e| e.to_string())?;
    inner.settings = next.clone();
    inner.reload()?;
    Ok(next)
}
