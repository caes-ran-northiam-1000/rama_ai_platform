//! Shared app state: settings, registry, process manager, and the snapshot shape sent to
//! the UI.

use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use launchpad_core::paths;
use launchpad_core::process::ProcessManager;
use launchpad_core::registry::{self, AppSpec, Registry, Vars};
use launchpad_core::settings::Settings;
use launchpad_core::status::{self, AppStatus};
use serde::Serialize;

pub struct Inner {
    pub settings: Settings,
    pub vars: Vars,
    pub registry: Registry,
    pub pm: ProcessManager,
    pub builtin: String,
    pub notes: Vec<String>,
}

pub struct AppState {
    inner: Mutex<Inner>,
}

impl AppState {
    pub fn new(builtin: String) -> Result<Self, String> {
        let (settings, notes) = Settings::load(&paths::settings_path());
        let mut inner = Inner {
            settings,
            vars: Vars::default(),
            registry: Registry::default(),
            pm: ProcessManager::new(PathBuf::new(), paths::log_dir(), paths::owned_path()),
            builtin,
            notes,
        };
        inner.reload()?;
        Ok(Self {
            inner: Mutex::new(inner),
        })
    }

    pub fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }
}

pub fn root_of(settings: &Settings) -> Option<PathBuf> {
    (!settings.rama_root.is_empty()).then(|| PathBuf::from(&settings.rama_root))
}

impl Inner {
    /// Rebuild the registry from the bundled text, the overlay and the current root.
    /// The process manager is kept, so running apps stay tracked.
    pub fn reload(&mut self) -> Result<(), String> {
        let root = root_of(&self.settings);
        let vars = Vars::for_root(root.as_deref());
        self.registry = registry::load_from_str(&self.builtin, &vars, &paths::overlay_path())
            .map_err(|e| e.to_string())?;
        self.pm.root = root.unwrap_or_default();
        self.vars = vars;
        Ok(())
    }

    pub fn snapshot(&mut self) -> Snapshot {
        let timeout = Duration::from_millis(self.settings.probe_timeout_ms);
        let statuses = status::snapshot(&mut self.pm, &self.registry.apps, timeout);
        let mut warnings = self.notes.clone();
        warnings.extend(self.registry.warnings.iter().cloned());
        let apps = self
            .registry
            .apps
            .iter()
            .zip(statuses)
            .map(|(spec, status)| AppView {
                spec: spec.clone(),
                status,
            })
            .collect();
        Snapshot {
            apps,
            warnings,
            root_set: root_of(&self.settings).is_some(),
        }
    }
}

#[derive(Serialize, Clone)]
pub struct AppView {
    pub spec: AppSpec,
    pub status: AppStatus,
}

#[derive(Serialize, Clone)]
pub struct Snapshot {
    pub apps: Vec<AppView>,
    pub warnings: Vec<String>,
    pub root_set: bool,
}
