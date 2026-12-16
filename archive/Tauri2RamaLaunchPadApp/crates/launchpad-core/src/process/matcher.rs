//! Finds processes that match an app but were not started by Launchpad.

use std::path::Path;

use super::table::ProcessTable;
use crate::registry::{AppSpec, Kind};

/// Editors, pagers and shell tools must never match, even when their argv mentions
/// an app's script name.
const SHELL_TOOLS: [&str; 20] = [
    "vim", "vi", "nvim", "nano", "emacs", "less", "more", "cat", "tail", "grep", "rg", "code",
    "open", "git", "ssh", "tmux", "screen", "pgrep", "ps", "man",
];

/// (pattern, is_regex). A curated `process_pattern` is a regex over the full command
/// line. A derived pattern matches one exact argv token (`-m module` or a `.py` file).
pub fn derive_pattern(spec: &AppSpec) -> Option<(String, bool)> {
    if let Some(pattern) = &spec.process_pattern {
        return Some((pattern.clone(), true));
    }
    for (i, part) in spec.cmd.iter().enumerate() {
        if part == "-m" {
            if let Some(module) = spec.cmd.get(i + 1) {
                return Some((module.clone(), false));
            }
        }
        if part.ends_with(".py") {
            let name = Path::new(part).file_name()?.to_string_lossy().into_owned();
            return Some((name, false));
        }
    }
    None
}

pub fn match_external(spec: &AppSpec, table: &ProcessTable, exclude: &[i32]) -> Vec<i32> {
    if matches!(spec.kind, Kind::Terminal | Kind::Link | Kind::Daemonload) {
        return Vec::new();
    }
    let Some((pattern, is_regex)) = derive_pattern(spec) else {
        return Vec::new();
    };
    let regex = if is_regex {
        match regex::Regex::new(&pattern) {
            Ok(rx) => Some(rx),
            Err(_) => return Vec::new(),
        }
    } else {
        None
    };
    table
        .snapshot()
        .into_iter()
        .filter(|row| !exclude.contains(&row.pid) && !row.argv.is_empty())
        .filter(|row| {
            let exe = Path::new(&row.argv[0])
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default();
            if SHELL_TOOLS.contains(&exe.as_str()) {
                return false;
            }
            match &regex {
                Some(rx) => rx.is_match(&row.command),
                None => row.argv[1..]
                    .iter()
                    .any(|tok| tok == &pattern || tok.ends_with(&format!("/{pattern}"))),
            }
        })
        .map(|row| row.pid)
        .collect()
}
