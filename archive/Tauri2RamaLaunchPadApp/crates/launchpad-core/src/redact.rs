//! Masks secrets before text reaches the UI, exports or diagnostics.

use regex::Regex;
use std::sync::OnceLock;

fn assignment() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(
            r"(?i)((?:api[_-]?key|access[_-]?token|token|secret|password|passwd)\s*[=:]\s*)(\S+)",
        )
        .expect("valid regex")
    })
}

fn bare_key() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"sk-[A-Za-z0-9_\-]{16,}").expect("valid regex"))
}

pub fn redact(text: &str) -> String {
    let once = assignment().replace_all(text, "${1}[REDACTED]");
    bare_key().replace_all(&once, "[REDACTED]").into_owned()
}
