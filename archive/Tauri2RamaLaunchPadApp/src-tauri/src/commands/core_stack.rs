//! The core stack: daemon, then the start plan for the web app (vision first when
//! enabled, then the backend, then the web app). Starting runs on a background thread so
//! the window stays responsive while the vision model loads (up to 120 s). Progress goes
//! to the UI as `core-log` events and `snapshot` events.

use std::time::Duration;

use launchpad_core::deps;
use launchpad_core::probe;
use launchpad_core::registry::Kind;
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

use crate::state::AppState;

#[derive(Serialize, Clone)]
pub struct CoreLog {
    pub key: String,
    pub ok: bool,
    pub message: String,
}

fn log(app: &AppHandle, key: &str, ok: bool, message: impl Into<String>) {
    let _ = app.emit(
        "core-log",
        CoreLog {
            key: key.to_string(),
            ok,
            message: message.into(),
        },
    );
}

fn emit_snapshot(app: &AppHandle) {
    let snapshot = app.state::<AppState>().lock().snapshot();
    let _ = app.emit("snapshot", snapshot);
}

#[tauri::command]
pub fn start_core(app: AppHandle) -> Result<(), String> {
    std::thread::spawn(move || run_core_start(app));
    Ok(())
}

fn run_core_start(app: AppHandle) {
    let (plan, timeout) = {
        let state = app.state::<AppState>();
        let inner = state.lock();
        let timeout = Duration::from_millis(inner.settings.probe_timeout_ms);
        (deps::plan(&inner.registry.apps, "frontend"), timeout)
    };
    let mut steps = vec!["daemon".to_string()];
    match plan {
        Ok(rest) => steps.extend(rest),
        Err(err) => {
            log(
                &app,
                "core",
                false,
                format!("cannot plan the core stack: {err}"),
            );
            return;
        }
    }

    for key in steps {
        let spec = app.state::<AppState>().lock().registry.get(&key).cloned();
        let Some(spec) = spec else {
            log(&app, &key, false, "disabled or not in the registry");
            continue;
        };
        if matches!(spec.kind, Kind::Daemonload | Kind::Link | Kind::Terminal) {
            continue;
        }
        if let Some(url) = &spec.probe {
            if probe::probe_http(url, timeout).is_some() {
                log(&app, &key, true, "already answering");
                continue;
            }
        }
        let launched = app.state::<AppState>().lock().pm.launch(&spec);
        match launched {
            Ok(pid) => log(&app, &key, true, format!("started (pid {pid})")),
            Err(err) => {
                log(&app, &key, false, err.to_string());
                emit_snapshot(&app);
                continue;
            }
        }
        if let Some(url) = spec.probe.clone() {
            let limit = if key == "vision" {
                Duration::from_secs(120)
            } else {
                Duration::from_secs(60)
            };
            let ready = wait_ready(&app, &key, &url, timeout, limit);
            if ready {
                log(&app, &key, true, "ready");
            } else {
                log(&app, &key, false, "not ready in time (check the log)");
            }
        }
        emit_snapshot(&app);
    }
    log(&app, "core", true, "core stack finished");
    emit_snapshot(&app);
}

/// Poll the probe until it answers, the process exits, or the limit passes.
fn wait_ready(app: &AppHandle, key: &str, url: &str, timeout: Duration, limit: Duration) -> bool {
    let deadline = std::time::Instant::now() + limit;
    loop {
        if probe::probe_http(url, timeout).is_some() {
            return true;
        }
        let alive = app.state::<AppState>().lock().pm.owned_pid(key).is_some();
        if !alive || std::time::Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(500));
    }
}

#[tauri::command]
pub fn stop_core(app: AppHandle, state: State<'_, AppState>) -> Vec<String> {
    let mut inner = state.lock();
    let grace = Duration::from_secs_f64(inner.settings.stop_grace_s);
    let mut steps = vec!["daemon".to_string()];
    if let Ok(plan) = deps::plan(&inner.registry.apps, "frontend") {
        steps.extend(plan);
    }
    let mut lines = Vec::new();
    for key in steps.iter().rev() {
        let stopped = inner.pm.stop_owned(key, grace);
        lines.push(format!(
            "{key}: {}",
            if stopped { "stopping" } else { "not running" }
        ));
    }
    let _ = app.emit("snapshot", inner.snapshot());
    lines
}
