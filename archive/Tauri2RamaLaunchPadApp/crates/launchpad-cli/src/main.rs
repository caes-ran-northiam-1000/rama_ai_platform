//! `rama-launchpad`: headless front door. Same core as the desktop app.
//!
//!   rama-launchpad list
//!   rama-launchpad status --json
//!   rama-launchpad doctor
//!   rama-launchpad start platform          (vision first when enabled)
//!   rama-launchpad stop aib
//!   rama-launchpad stop tfcc --external    (needs allow_external_stop + consent)

use std::path::PathBuf;
use std::process::ExitCode;
use std::thread;
use std::time::{Duration, Instant};

use clap::{Parser, Subcommand};
use launchpad_core::deps;
use launchpad_core::doctor;
use launchpad_core::paths;
use launchpad_core::probe;
use launchpad_core::process::ProcessManager;
use launchpad_core::registry::{self, AppSpec, Kind, Registry, Vars};
use launchpad_core::settings::Settings;
use launchpad_core::status;

#[derive(Parser)]
#[command(name = "rama-launchpad", version, about = "Headless Rama Launchpad")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// List the apps in the registry
    List {
        #[arg(long)]
        json: bool,
    },
    /// Show live status for every app
    Status {
        #[arg(long)]
        json: bool,
    },
    /// Explain each card: interpreter, folder, port and probe, and what blocks it
    Doctor {
        #[arg(long)]
        json: bool,
    },
    /// Start an app after its dependencies, waiting for each probe to answer
    Start { key: String },
    /// Stop an app Launchpad started; --external also stops a process it did not start
    Stop {
        key: String,
        #[arg(long)]
        external: bool,
    },
}

fn main() -> ExitCode {
    match run(Cli::parse()) {
        Ok(code) => code,
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::FAILURE
        }
    }
}

fn run(cli: Cli) -> Result<ExitCode, String> {
    let (settings, notes) = Settings::load(&paths::settings_path());
    for note in notes {
        eprintln!("warning: {note}");
    }
    let root: Option<PathBuf> = std::env::var_os("RAMA_ROOT")
        .map(PathBuf::from)
        .or_else(|| (!settings.rama_root.is_empty()).then(|| PathBuf::from(&settings.rama_root)));
    let vars = Vars::for_root(root.as_deref());
    let registry = registry::load(&vars, &paths::overlay_path()).map_err(|e| e.to_string())?;
    for warning in &registry.warnings {
        eprintln!("warning: {warning}");
    }
    let root_path = root.clone().unwrap_or_default();
    let mut pm = ProcessManager::new(root_path.clone(), paths::log_dir(), paths::owned_path());
    let timeout = Duration::from_millis(settings.probe_timeout_ms);
    let grace = Duration::from_secs_f64(settings.stop_grace_s);

    match cli.command {
        Command::List { json } => {
            if json {
                print_json(&registry.apps)?;
            } else {
                for app in &registry.apps {
                    println!(
                        "{:<22} {:<11} {:<16} {}",
                        app.key,
                        kind_name(app.kind),
                        app.section,
                        app.name
                    );
                }
            }
            Ok(ExitCode::SUCCESS)
        }
        Command::Status { json } => {
            let rows = status::snapshot(&mut pm, &registry.apps, timeout);
            if json {
                print_json(&rows)?;
            } else {
                for row in &rows {
                    let detail = row.problem.clone().unwrap_or_default();
                    println!(
                        "{:<22} {:<12} {}",
                        row.key,
                        format!("{:?}", row.state),
                        detail
                    );
                }
            }
            Ok(ExitCode::SUCCESS)
        }
        Command::Doctor { json } => {
            let report = doctor::report(&registry.apps, &vars, &root_path, timeout);
            if json {
                print_json(&report)?;
            } else {
                for (label, value) in &report.globals {
                    println!("{label:<20} {value}");
                }
                println!();
                for row in &report.rows {
                    let interp = match (&row.executable, &row.interpreter_from) {
                        (Some(exe), Some(from)) => format!("{from} -> {exe}"),
                        (Some(exe), None) => exe.clone(),
                        (None, _) => "(no command)".to_string(),
                    };
                    let problem = row.problem.clone().unwrap_or_else(|| "ok".to_string());
                    println!(
                        "{:<22} {:<48} port: {:<18} {}",
                        row.key, interp, row.port_state, problem
                    );
                }
            }
            Ok(ExitCode::SUCCESS)
        }
        Command::Start { key } => {
            start(&mut pm, &registry, &key, timeout)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Stop { key, external } => {
            let spec = find(&registry, &key)?;
            if !spec.stop {
                return Err(format!("'{key}' is open-only and cannot be stopped"));
            }
            if external {
                if !(spec.external_stop || settings.allow_external_stop) {
                    return Err(format!(
                        "'{key}' is not marked external_stop; enable allow_external_stop in Settings first"
                    ));
                }
                let pids = pm.stop_external(spec, grace);
                println!("{key}: sent TERM to external pid(s) {pids:?}");
            } else if !pm.stop_owned(&key, grace) {
                println!("{key}: not running under Launchpad (use --external to stop a process it did not start)");
                return Ok(ExitCode::SUCCESS);
            } else {
                println!("{key}: stopping");
            }
            wait_until(&mut pm, grace + Duration::from_secs(3), |pm| {
                !pm.has_pending() && pm.owned_pid(&key).is_none()
            });
            Ok(ExitCode::SUCCESS)
        }
    }
}

fn start(
    pm: &mut ProcessManager,
    registry: &Registry,
    key: &str,
    timeout: Duration,
) -> Result<(), String> {
    find(registry, key)?;
    for step in deps::plan(&registry.apps, key).map_err(|e| e.to_string())? {
        let spec = find(registry, &step)?;
        match spec.kind {
            Kind::Daemonload => {
                println!("{step}: model loads through the daemon; nothing to start here");
                continue;
            }
            Kind::Link | Kind::Terminal => {
                println!("{step}: open-only; skipped");
                continue;
            }
            _ => {}
        }
        if let Some(url) = &spec.probe {
            if probe::probe_http(url, timeout).is_some() {
                println!("{step}: already answering at {url}");
                continue;
            }
        }
        let pid = pm.launch(spec).map_err(|e| format!("{step}: {e}"))?;
        println!("{step}: started (pid {pid})");
        if let Some(url) = &spec.probe {
            let limit = if step == "vision" {
                Duration::from_secs(120)
            } else {
                Duration::from_secs(60)
            };
            let ready = wait_until(pm, limit, |_| probe::probe_http(url, timeout).is_some());
            println!(
                "{step}: {}",
                if ready {
                    "ready"
                } else {
                    "not ready in time (check the log)"
                }
            );
        }
    }
    Ok(())
}

/// Poll `check` (ticking the manager) until it returns true or the timeout passes.
fn wait_until<F>(pm: &mut ProcessManager, timeout: Duration, mut check: F) -> bool
where
    F: FnMut(&mut ProcessManager) -> bool,
{
    let deadline = Instant::now() + timeout;
    loop {
        pm.tick();
        if check(pm) {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn find<'a>(registry: &'a Registry, key: &str) -> Result<&'a AppSpec, String> {
    registry
        .get(key)
        .ok_or_else(|| format!("unknown app '{key}' (see: rama-launchpad list)"))
}

fn kind_name(kind: Kind) -> &'static str {
    match kind {
        Kind::App => "app",
        Kind::Web => "web",
        Kind::Service => "service",
        Kind::Terminal => "terminal",
        Kind::Daemonload => "daemonload",
        Kind::Link => "link",
    }
}

fn print_json<T: serde::Serialize>(value: &T) -> Result<(), String> {
    let text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    println!("{text}");
    Ok(())
}
