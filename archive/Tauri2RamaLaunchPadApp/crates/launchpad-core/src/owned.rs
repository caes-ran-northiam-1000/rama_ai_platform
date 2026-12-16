//! Ownership records: which PIDs Launchpad started, with their start time, so a later
//! session (CLI run, app restart) can stop them safely. The start time guards against
//! PID reuse.

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::Result;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OwnedEntry {
    pub pid: i32,
    /// Start time as reported by `ps -o lstart=` when the process was launched.
    pub started: String,
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct OwnedFile {
    #[serde(default)]
    pub apps: BTreeMap<String, OwnedEntry>,
}

/// Missing or unreadable files yield an empty record set (never an error).
pub fn load(path: &Path) -> OwnedFile {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

pub fn save(path: &Path, file: &OwnedFile) -> Result<()> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
    std::fs::write(&tmp, serde_json::to_vec_pretty(file)?)?;
    std::fs::rename(&tmp, path)?;
    Ok(())
}
