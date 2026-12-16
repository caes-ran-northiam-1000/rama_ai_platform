//! Persistent user settings. Atomic writes; a corrupt file is backed up, never
//! silently discarded.

use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::Result;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    /// Path to the Rama checkout. Empty until the user sets it.
    pub rama_root: String,
    /// "light" | "dark"
    pub theme: String,
    /// 0 = automatic
    pub columns: u8,
    pub probe_interval_s: f64,
    pub probe_timeout_ms: u64,
    pub stop_grace_s: f64,
    pub restart_delay_s: f64,
    pub allow_external_stop: bool,
    pub confirm_external_stop: bool,
    pub confirm_stop_all: bool,
    pub animations: bool,
    pub log_retention_rows: u32,
    pub tail_lines: u32,
    /// App keys restarted automatically after a crash.
    pub autorestart: Vec<String>,
    /// Max automatic restarts per app within 5 minutes.
    pub autorestart_max: u32,
    /// "default" | "name" | "status"
    pub sort: String,
    /// "leave_running" (matches 3.x) | "ask" | "stop_all"
    pub quit_behavior: String,
    /// Decision 5: no telemetry. Kept as an explicit, default-off flag.
    pub telemetry: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            rama_root: String::new(),
            theme: "light".into(),
            columns: 0,
            probe_interval_s: 2.0,
            probe_timeout_ms: 400,
            stop_grace_s: 3.0,
            restart_delay_s: 2.3,
            allow_external_stop: false,
            confirm_external_stop: true,
            confirm_stop_all: true,
            animations: true,
            log_retention_rows: 100_000,
            tail_lines: 400,
            autorestart: Vec::new(),
            autorestart_max: 3,
            sort: "default".into(),
            quit_behavior: "leave_running".into(),
            telemetry: false,
        }
    }
}

impl Settings {
    /// Clamp numbers into range and fall back to defaults for unknown choices.
    pub fn normalized(mut self) -> Self {
        self.columns = self.columns.min(5);
        self.probe_interval_s = self.probe_interval_s.clamp(0.5, 60.0);
        self.probe_timeout_ms = self.probe_timeout_ms.clamp(100, 5000);
        self.stop_grace_s = self.stop_grace_s.clamp(0.5, 30.0);
        self.restart_delay_s = self.restart_delay_s.clamp(0.0, 30.0);
        self.log_retention_rows = self.log_retention_rows.clamp(1_000, 1_000_000);
        self.tail_lines = self.tail_lines.clamp(50, 5_000);
        self.autorestart_max = self.autorestart_max.clamp(1, 20);
        if !["light", "dark"].contains(&self.theme.as_str()) {
            self.theme = "light".into();
        }
        if !["default", "name", "status"].contains(&self.sort.as_str()) {
            self.sort = "default".into();
        }
        if !["leave_running", "ask", "stop_all"].contains(&self.quit_behavior.as_str()) {
            self.quit_behavior = "leave_running".into();
        }
        self.autorestart.sort();
        self.autorestart.dedup();
        self
    }

    /// Load settings. Returns the settings plus notes for the user (for example, that a
    /// corrupt file was backed up). A missing file yields defaults with no notes.
    pub fn load(path: &Path) -> (Self, Vec<String>) {
        let Ok(text) = std::fs::read_to_string(path) else {
            return (Self::default(), Vec::new());
        };
        match serde_json::from_str::<Settings>(&text) {
            Ok(settings) => (settings.normalized(), Vec::new()),
            Err(err) => {
                let backup = path.with_extension("json.bak");
                let _ = std::fs::copy(path, &backup);
                (
                    Self::default(),
                    vec![format!(
                        "settings.json could not be read ({err}); a copy was saved to {}",
                        backup.display()
                    )],
                )
            }
        }
    }

    /// Atomic write: temp file in the same folder, then rename.
    pub fn save(&self, path: &Path) -> Result<()> {
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        std::fs::rename(&tmp, path)?;
        Ok(())
    }
}
