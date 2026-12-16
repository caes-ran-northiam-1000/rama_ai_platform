//! Size-based log rotation and tail reads.

use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use crate::redact::redact;

/// Rotate `path` when it exceeds `max_bytes`: `x.log` -> `x.log.1` -> ... -> `x.log.<keep>`.
/// Returns true when a rotation happened.
pub fn rotate_log(path: &Path, max_bytes: u64, keep: u32) -> bool {
    let Ok(meta) = std::fs::metadata(path) else {
        return false;
    };
    if meta.len() <= max_bytes {
        return false;
    }
    for i in (1..=keep).rev() {
        let src = if i == 1 {
            path.to_path_buf()
        } else {
            numbered(path, i - 1)
        };
        let dst = numbered(path, i);
        if src.exists() {
            let _ = std::fs::rename(&src, &dst);
        }
    }
    true
}

fn numbered(path: &Path, n: u32) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(format!(".{n}"));
    PathBuf::from(name)
}

/// Last `lines` lines of a file (reads at most 256 KiB from the end), redacted.
pub fn tail(path: &Path, lines: usize) -> String {
    const MAX_READ: u64 = 256 * 1024;
    let Ok(mut file) = std::fs::File::open(path) else {
        return String::new();
    };
    let Ok(size) = file.seek(SeekFrom::End(0)) else {
        return String::new();
    };
    let start = size.saturating_sub(MAX_READ);
    if file.seek(SeekFrom::Start(start)).is_err() {
        return String::new();
    }
    let mut buf = Vec::new();
    if file.read_to_end(&mut buf).is_err() {
        return String::new();
    }
    let text = String::from_utf8_lossy(&buf);
    let all: Vec<&str> = text.lines().collect();
    let from = all.len().saturating_sub(lines);
    redact(&all[from..].join("\n"))
}
