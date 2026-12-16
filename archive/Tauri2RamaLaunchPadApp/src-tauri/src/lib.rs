//! Rama Launchpad desktop app: Tauri shell around `launchpad-core`.
//!
//! Threads: a ticker thread ticks the process manager every probe interval, handles
//! crash auto-restart and emits a `snapshot` event. Commands read or change state under
//! one mutex, so the UI and the ticker never race.

mod commands;
mod state;

use std::time::Duration;

use tauri::{Emitter, Manager};

use state::AppState;

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let path = app
                .path()
                .resolve("resources/apps.toml", tauri::path::BaseDirectory::Resource)?;
            let builtin = std::fs::read_to_string(&path)
                .map_err(|e| format!("cannot read bundled registry {}: {e}", path.display()))?;
            app.manage(AppState::new(builtin)?);
            spawn_ticker(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::apps::get_snapshot,
            commands::apps::start_app,
            commands::apps::stop_app,
            commands::settings::get_settings,
            commands::settings::update_settings,
            commands::settings::open_folder_picker,
            commands::logs::tail_log,
            commands::core_stack::start_core,
            commands::core_stack::stop_core,
            commands::doctor::run_doctor,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Rama Launchpad");
}

fn spawn_ticker(handle: tauri::AppHandle) {
    std::thread::spawn(move || loop {
        let state = handle.state::<AppState>();
        let (interval, snapshot) = {
            let mut inner = state.lock();
            let crashes = inner.pm.tick();
            restart_crashed(&mut inner, crashes);
            let interval = Duration::from_secs_f64(inner.settings.probe_interval_s);
            (interval, inner.snapshot())
        };
        let _ = handle.emit("snapshot", snapshot);
        std::thread::sleep(interval);
    });
}

/// Restart apps the user opted into, up to `autorestart_max` times in five minutes.
fn restart_crashed(inner: &mut state::Inner, crashes: Vec<launchpad_core::process::Crash>) {
    let max = inner.settings.autorestart_max as usize;
    for crash in crashes {
        if !inner.settings.autorestart.contains(&crash.key) {
            continue;
        }
        if !inner.pm.may_autorestart(&crash.key, max) {
            continue;
        }
        if let Some(spec) = inner.registry.get(&crash.key).cloned() {
            let _ = inner.pm.launch(&spec);
        }
    }
}
