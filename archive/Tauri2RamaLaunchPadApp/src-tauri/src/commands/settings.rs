use launchpad_core::paths;
use launchpad_core::settings::Settings;
use tauri::State;

use crate::state::AppState;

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
