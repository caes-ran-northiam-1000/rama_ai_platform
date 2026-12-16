//! Where Launchpad keeps its own files. `RAMA_LAUNCHPAD_HOME` overrides the
//! default `~/.rama_launchpad`, which the tests and CI use.

use std::path::PathBuf;

pub fn data_dir() -> PathBuf {
    if let Some(dir) = std::env::var_os("RAMA_LAUNCHPAD_HOME") {
        return PathBuf::from(dir);
    }
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".rama_launchpad")
}

pub fn log_dir() -> PathBuf {
    data_dir().join("logs")
}

pub fn settings_path() -> PathBuf {
    data_dir().join("settings.json")
}

pub fn overlay_path() -> PathBuf {
    data_dir().join("apps.json")
}

pub fn owned_path() -> PathBuf {
    data_dir().join("owned.json")
}
