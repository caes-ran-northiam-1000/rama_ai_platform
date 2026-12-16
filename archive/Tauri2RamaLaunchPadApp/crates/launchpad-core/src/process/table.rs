//! One cached `ps` snapshot shared by every card, instead of a `pgrep` per card.

use std::process::Command;
use std::sync::Mutex;
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
pub struct ProcRow {
    pub pid: i32,
    pub argv: Vec<String>,
    pub command: String,
}

pub struct ProcessTable {
    ttl: Duration,
    cache: Mutex<Option<(Instant, Vec<ProcRow>)>>,
}

impl ProcessTable {
    pub fn new(ttl: Duration) -> Self {
        Self {
            ttl,
            cache: Mutex::new(None),
        }
    }

    pub fn snapshot(&self) -> Vec<ProcRow> {
        let mut cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((at, rows)) = &*cache {
            if at.elapsed() < self.ttl {
                return rows.clone();
            }
        }
        let rows = read_ps();
        *cache = Some((Instant::now(), rows.clone()));
        rows
    }

    /// Test seam: a table that returns these rows without calling `ps`.
    pub fn from_rows(rows: Vec<ProcRow>) -> Self {
        let table = Self::new(Duration::from_secs(3600));
        *table.cache.lock().unwrap_or_else(|e| e.into_inner()) = Some((Instant::now(), rows));
        table
    }

    pub fn invalidate(&self) {
        *self.cache.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }
}

impl Default for ProcessTable {
    fn default() -> Self {
        Self::new(Duration::from_millis(1500))
    }
}

fn read_ps() -> Vec<ProcRow> {
    let out = Command::new("ps")
        .args(["-axo", "pid=,command="])
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).into_owned())
        .unwrap_or_default();
    let me = std::process::id() as i32;
    out.lines()
        .filter_map(|line| {
            let (pid, command) = line.trim_start().split_once(char::is_whitespace)?;
            let pid: i32 = pid.parse().ok()?;
            if pid == me {
                return None;
            }
            let command = command.trim().to_string();
            // Whitespace split: matching uses argv tokens, so quoting never matters here.
            let argv = command.split_whitespace().map(str::to_string).collect();
            Some(ProcRow { pid, argv, command })
        })
        .collect()
}
