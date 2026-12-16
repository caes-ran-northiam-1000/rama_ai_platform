//! Rama Launchpad core: registry, dependency order, health probes, process
//! ownership, settings and logs. No Tauri dependency, so the CLI and the tests
//! run without a WebView.

pub mod deps;
pub mod doctor;
pub mod error;
pub mod logs;
pub mod owned;
pub mod paths;
pub mod preflight;
pub mod probe;
pub mod process;
pub mod redact;
pub mod registry;
pub mod settings;
pub mod status;

pub use error::{Error, Result};
