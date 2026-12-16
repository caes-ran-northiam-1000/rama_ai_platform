//! Start order from `depends_on` declarations. Pure: no I/O.

use std::collections::{HashMap, HashSet};

use crate::registry::AppSpec;
use crate::{Error, Result};

/// Keys in a valid start order (dependencies first). Apps without dependencies keep
/// their declared relative order. Errors on unknown dependencies and cycles.
pub fn start_order(apps: &[AppSpec]) -> Result<Vec<String>> {
    let known: HashSet<&str> = apps.iter().map(|a| a.key.as_str()).collect();
    for app in apps {
        let missing: Vec<&str> = app
            .depends_on
            .iter()
            .map(String::as_str)
            .filter(|d| !known.contains(d))
            .collect();
        if !missing.is_empty() {
            return Err(Error::Deps(format!(
                "{} depends on unknown app(s): {}",
                app.key,
                missing.join(", ")
            )));
        }
    }

    let deps: HashMap<&str, &[String]> = apps
        .iter()
        .map(|a| (a.key.as_str(), a.depends_on.as_slice()))
        .collect();
    let mut state: HashMap<&str, u8> = HashMap::new(); // 1 = visiting, 2 = done
    let mut order: Vec<String> = Vec::new();
    let mut trail: Vec<&str> = Vec::new();

    fn visit<'a>(
        key: &'a str,
        deps: &HashMap<&'a str, &'a [String]>,
        state: &mut HashMap<&'a str, u8>,
        order: &mut Vec<String>,
        trail: &mut Vec<&'a str>,
    ) -> Result<()> {
        match state.get(key) {
            Some(2) => return Ok(()),
            Some(1) => {
                trail.push(key);
                return Err(Error::Deps(format!(
                    "dependency cycle: {}",
                    trail.join(" -> ")
                )));
            }
            _ => {}
        }
        state.insert(key, 1);
        trail.push(key);
        for dep in deps.get(key).copied().unwrap_or(&[]) {
            visit(dep.as_str(), deps, state, order, trail)?;
        }
        trail.pop();
        state.insert(key, 2);
        order.push(key.to_string());
        Ok(())
    }

    for app in apps {
        visit(app.key.as_str(), &deps, &mut state, &mut order, &mut trail)?;
    }
    Ok(order)
}

/// Start plan for `key`: its dependencies and itself, in start order. The vision model
/// is an implicit prerequisite of the backend (the Python app starts it first), so when
/// it is registered and enabled, `platform` waits for it.
pub fn plan(apps: &[AppSpec], key: &str) -> Result<Vec<String>> {
    let mut augmented: Vec<AppSpec> = apps.to_vec();
    if apps.iter().any(|a| a.key == "vision") {
        if let Some(platform) = augmented.iter_mut().find(|a| a.key == "platform") {
            if !platform.depends_on.iter().any(|d| d == "vision") {
                platform.depends_on.push("vision".to_string());
            }
        }
    }
    let order = start_order(&augmented)?;
    let mut needed: HashSet<String> = HashSet::new();
    let mut stack = vec![key.to_string()];
    while let Some(current) = stack.pop() {
        if needed.insert(current.clone()) {
            if let Some(spec) = augmented.iter().find(|a| a.key == current) {
                stack.extend(spec.depends_on.iter().cloned());
            }
        }
    }
    Ok(order.into_iter().filter(|k| needed.contains(k)).collect())
}
