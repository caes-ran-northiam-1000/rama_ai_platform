//! User overlay: `~/.rama_launchpad/apps.json`. Hide built-in apps, override fields
//! (identity fields `key` and `kind` are locked), or add new apps.

use std::collections::BTreeMap;
use std::path::Path;

use serde::Deserialize;
use serde_json::Value;

use super::{expand_value, schema, AppSpec, Vars};

#[derive(Debug, Default, Deserialize)]
pub struct Overlay {
    #[serde(default)]
    pub hidden: Vec<String>,
    #[serde(default)]
    pub overrides: BTreeMap<String, Value>,
    #[serde(default)]
    pub add: Vec<Value>,
}

const LOCKED: [&str; 2] = ["key", "kind"];

/// Missing file: empty overlay. Unreadable or malformed: empty overlay plus a warning.
pub fn load(path: &Path, warnings: &mut Vec<String>) -> Overlay {
    if !path.exists() {
        return Overlay::default();
    }
    let parsed = std::fs::read_to_string(path)
        .map_err(|e| e.to_string())
        .and_then(|text| serde_json::from_str::<Overlay>(&text).map_err(|e| e.to_string()));
    match parsed {
        Ok(overlay) => overlay,
        Err(err) => {
            warnings.push(format!("{}: unreadable ({err})", path.display()));
            Overlay::default()
        }
    }
}

pub fn apply(apps: &mut Vec<AppSpec>, overlay: &Overlay, vars: &Vars, warnings: &mut Vec<String>) {
    for (key, patch) in &overlay.overrides {
        let Some(spec) = apps.iter_mut().find(|a| &a.key == key) else {
            warnings.push(format!("override ignored: unknown app '{key}'"));
            continue;
        };
        let Some(patch) = patch.as_object() else {
            warnings.push(format!("override ignored for '{key}': not an object"));
            continue;
        };
        let Ok(mut value) = serde_json::to_value(&*spec) else {
            continue;
        };
        if let Some(fields) = value.as_object_mut() {
            for (field, new_value) in patch {
                if LOCKED.contains(&field.as_str()) {
                    warnings.push(format!("override '{key}.{field}' ignored (locked)"));
                    continue;
                }
                fields.insert(field.clone(), expand_value(new_value, vars));
            }
        }
        match serde_json::from_value::<AppSpec>(value) {
            Ok(updated) => *spec = updated,
            Err(err) => warnings.push(format!("override '{key}' ignored: {err}")),
        }
    }

    for entry in &overlay.add {
        let key = entry
            .get("key")
            .and_then(Value::as_str)
            .unwrap_or("?")
            .to_string();
        let spec = match serde_json::from_value::<AppSpec>(expand_value(entry, vars)) {
            Ok(spec) => spec,
            Err(err) => {
                warnings.push(format!("added app '{key}' skipped: {err}"));
                continue;
            }
        };
        let problems = schema::validate(&spec);
        if !problems.is_empty() {
            warnings.push(format!(
                "added app '{key}' skipped: {}",
                problems.join("; ")
            ));
            continue;
        }
        if apps.iter().any(|a| a.key == spec.key) {
            warnings.push(format!("added app '{key}' skipped: duplicate key"));
            continue;
        }
        apps.push(spec);
    }
}
