//! Process control: launch, stop and crash bookkeeping.
//!
//! Ownership rules (see docs/adr/0003-process-ownership.md):
//! - Launchpad signals only processes it started (recorded with their start time in
//!   `owned.json`) or external matches the user explicitly agreed to stop.
//! - Every signal checks identity first, so a reused PID is never killed.
//! - Stopping never blocks: `tick()` escalates TERM to KILL after the grace period.

pub mod identity;
pub mod matcher;
pub mod table;

use std::collections::{BTreeMap, HashMap};
use std::fs::OpenOptions;
use std::io::Write;
use std::os::unix::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub use identity::start_time;
pub use table::ProcessTable;

use crate::logs::rotate_log;
use crate::owned::{self, OwnedEntry, OwnedFile};
use crate::registry::{AppSpec, Kind};
use crate::{Error, Result};

const MAX_LOG_BYTES: u64 = 5 * 1024 * 1024;
const LOG_KEEP: u32 = 3;
const CRASH_WINDOW: Duration = Duration::from_secs(300);

/// An unexpected non-zero exit of a process Launchpad started.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Crash {
    pub key: String,
    pub code: i32,
}

struct Managed {
    child: Child,
    pid: i32,
    started: SystemTime,
    /// Set when a TERM was sent: (when, grace). After the grace period the group gets KILL.
    term_at: Option<(Instant, Duration)>,
    stop_requested: bool,
    reported: bool,
    restarts: u32,
}

/// Targets to KILL once the grace period is over, each guarded by its start time.
struct PendingKill {
    at: Instant,
    grace: Duration,
    targets: Vec<(i32, Option<String>)>,
}

pub struct ProcessManager {
    pub root: PathBuf,
    pub log_dir: PathBuf,
    pub owned_path: PathBuf,
    pub table: ProcessTable,
    managed: HashMap<String, Managed>,
    records: BTreeMap<String, OwnedEntry>,
    pending: Vec<PendingKill>,
    pub last_exit: HashMap<String, i32>,
    crash_times: HashMap<String, Vec<Instant>>,
}

impl ProcessManager {
    /// Loads ownership records and keeps only those whose process still has the same
    /// start time (so processes from an earlier session are adopted safely).
    pub fn new(root: PathBuf, log_dir: PathBuf, owned_path: PathBuf) -> Self {
        let mut records = owned::load(&owned_path).apps;
        records.retain(|_, e| identity::start_time(e.pid).as_deref() == Some(e.started.as_str()));
        Self {
            root,
            log_dir,
            owned_path,
            table: ProcessTable::default(),
            managed: HashMap::new(),
            records,
            pending: Vec::new(),
            last_exit: HashMap::new(),
            crash_times: HashMap::new(),
        }
    }

    /// PID of a process Launchpad owns for `key`, if it is still the same process.
    pub fn owned_pid(&mut self, key: &str) -> Option<i32> {
        if let Some(m) = self.managed.get_mut(key) {
            return matches!(m.child.try_wait(), Ok(None)).then_some(m.pid);
        }
        let entry = self.records.get(key)?;
        (identity::start_time(entry.pid).as_deref() == Some(entry.started.as_str()))
            .then_some(entry.pid)
    }

    pub fn uptime_s(&mut self, key: &str) -> Option<u64> {
        let m = self.managed.get_mut(key)?;
        if !matches!(m.child.try_wait(), Ok(None)) {
            return None;
        }
        m.started.elapsed().ok().map(|d| d.as_secs())
    }

    /// PIDs matching the app's pattern that Launchpad did not start.
    pub fn external_pids(&mut self, spec: &AppSpec) -> Vec<i32> {
        let mut own: Vec<i32> = self.managed.values().map(|m| m.pid).collect();
        own.extend(self.records.values().map(|e| e.pid));
        matcher::match_external(spec, &self.table, &own)
    }

    pub fn launch(&mut self, spec: &AppSpec) -> Result<i32> {
        if matches!(spec.kind, Kind::Terminal | Kind::Link | Kind::Daemonload) {
            return Err(Error::Invalid(format!(
                "'{}' is not a process app",
                spec.key
            )));
        }
        if spec.cmd.is_empty() {
            return Err(Error::Invalid(format!("'{}' has no command", spec.key)));
        }
        if let Some(pid) = self.owned_pid(&spec.key) {
            return Ok(pid);
        }
        if let Some(problem) = crate::preflight::launch_problem(spec, &self.root) {
            return Err(Error::Invalid(problem));
        }
        std::fs::create_dir_all(&self.log_dir)?;
        let log = self.log_dir.join(format!("{}.log", spec.key));
        rotate_log(&log, MAX_LOG_BYTES, LOG_KEEP);
        let mut out = OpenOptions::new().create(true).append(true).open(&log)?;
        writeln!(
            out,
            "\n--- unix {} launch: {} ---",
            unix_now(),
            spec.cmd.join(" ")
        )?;
        let err = out.try_clone()?;
        let cwd = match &spec.cwd {
            Some(dir) => self.root.join(dir),
            None => self.root.clone(),
        };
        let child = Command::new(&spec.cmd[0])
            .args(&spec.cmd[1..])
            .current_dir(cwd)
            .envs(&spec.env)
            .stdin(Stdio::null())
            .stdout(Stdio::from(out))
            .stderr(Stdio::from(err))
            .process_group(0) // own group: the app survives the Launchpad window closing
            .spawn()
            .map_err(|e| Error::Invalid(format!("could not start '{}': {e}", spec.key)))?;

        let pid = child.id() as i32;
        let started = identity::start_time(pid).unwrap_or_default();
        let restarts = self
            .managed
            .remove(&spec.key)
            .map(|m| m.restarts)
            .unwrap_or(0);
        self.managed.insert(
            spec.key.clone(),
            Managed {
                child,
                pid,
                started: SystemTime::now(),
                term_at: None,
                stop_requested: false,
                reported: false,
                restarts,
            },
        );
        self.records
            .insert(spec.key.clone(), OwnedEntry { pid, started });
        self.last_exit.remove(&spec.key);
        self.table.invalidate();
        self.persist();
        Ok(pid)
    }

    /// TERM the process group of an owned app. Returns false when nothing is owned.
    pub fn stop_owned(&mut self, key: &str, grace: Duration) -> bool {
        let Some(pid) = self.owned_pid(key) else {
            return false;
        };
        if let Some(m) = self.managed.get_mut(key) {
            m.stop_requested = true;
            m.term_at = Some((Instant::now(), grace));
            signal_group(pid, libc::SIGTERM);
        } else {
            let started = self.records.get(key).map(|e| e.started.clone());
            signal_group(pid, libc::SIGTERM);
            self.pending.push(PendingKill {
                at: Instant::now(),
                grace,
                targets: vec![(pid, started)],
            });
        }
        true
    }

    /// TERM external matches (only after the caller checked consent). KILL follows after
    /// the grace period, but only for PIDs whose start time has not changed.
    pub fn stop_external(&mut self, spec: &AppSpec, grace: Duration) -> Vec<i32> {
        let pids = self.external_pids(spec);
        let targets: Vec<(i32, Option<String>)> = pids
            .iter()
            .map(|&pid| (pid, identity::start_time(pid)))
            .collect();
        for &pid in &pids {
            // SAFETY: plain signal to a PID that was just matched by name.
            unsafe {
                libc::kill(pid, libc::SIGTERM);
            }
        }
        if !targets.is_empty() {
            self.pending.push(PendingKill {
                at: Instant::now(),
                grace,
                targets,
            });
        }
        self.table.invalidate();
        pids
    }

    /// True while a TERM is in flight for this app: the grace period is running and a
    /// KILL may follow.
    pub fn is_stopping(&self, key: &str) -> bool {
        if self.managed.get(key).is_some_and(|m| m.term_at.is_some()) {
            return true;
        }
        match self.records.get(key) {
            Some(entry) => self
                .pending
                .iter()
                .any(|p| p.targets.iter().any(|(pid, _)| *pid == entry.pid)),
            None => false,
        }
    }

    pub fn has_pending(&self) -> bool {
        !self.pending.is_empty()
    }

    /// Call periodically (every probe interval). Reaps exited children, escalates TERM to
    /// KILL after the grace period, and returns unexpected crashes for the caller to act on.
    pub fn tick(&mut self) -> Vec<Crash> {
        let mut crashes = Vec::new();
        let mut changed = false;
        for (key, m) in self.managed.iter_mut() {
            match m.child.try_wait() {
                Ok(Some(status)) => {
                    if !m.reported {
                        m.reported = true;
                        changed = true;
                        let code = status.code().unwrap_or(-1);
                        self.last_exit.insert(key.clone(), code);
                        self.records.remove(key);
                        if code != 0 && !m.stop_requested {
                            crashes.push(Crash {
                                key: key.clone(),
                                code,
                            });
                        }
                    }
                }
                Ok(None) => {
                    if let Some((at, grace)) = m.term_at {
                        if at.elapsed() >= grace {
                            signal_group(m.pid, libc::SIGKILL);
                            m.term_at = None;
                        }
                    }
                }
                Err(_) => {}
            }
        }

        let before = self.pending.len();
        self.pending.retain(|p| {
            if p.at.elapsed() < p.grace {
                return true;
            }
            for (pid, started) in &p.targets {
                if started.is_some() && identity::start_time(*pid) == *started {
                    // SAFETY: start time still matches, so this is the process we signalled.
                    unsafe {
                        libc::kill(*pid, libc::SIGKILL);
                    }
                }
            }
            false
        });
        if self.pending.len() != before {
            changed = true;
        }

        if changed {
            self.prune_records();
            self.persist();
        }
        crashes
    }

    /// Records one crash. True when the app may still be restarted (within `limit` per 5 min).
    pub fn may_autorestart(&mut self, key: &str, limit: usize) -> bool {
        let now = Instant::now();
        let times = self.crash_times.entry(key.to_string()).or_default();
        times.push(now);
        times.retain(|t| now.duration_since(*t) <= CRASH_WINDOW);
        times.len() <= limit
    }

    pub fn restarts(&self, key: &str) -> u32 {
        self.managed.get(key).map(|m| m.restarts).unwrap_or(0)
    }

    pub fn shutdown_all(&mut self, grace: Duration) {
        let mut keys: Vec<String> = self.managed.keys().cloned().collect();
        keys.extend(self.records.keys().cloned());
        keys.sort();
        keys.dedup();
        for key in keys {
            self.stop_owned(&key, grace);
        }
    }

    fn prune_records(&mut self) {
        let managed = &self.managed;
        self.records.retain(|key, entry| {
            managed.contains_key(key)
                || identity::start_time(entry.pid).as_deref() == Some(entry.started.as_str())
        });
    }

    fn persist(&self) {
        let _ = owned::save(
            &self.owned_path,
            &OwnedFile {
                apps: self.records.clone(),
            },
        );
    }
}

fn signal_group(pid: i32, sig: libc::c_int) {
    // SAFETY: the group was created by us (process_group(0)); fall back to the pid alone.
    unsafe {
        if libc::killpg(pid, sig) != 0 {
            libc::kill(pid, sig);
        }
    }
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}
