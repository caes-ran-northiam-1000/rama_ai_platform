//! Secret masking before text reaches the UI.

use launchpad_core::redact::redact;

#[test]
fn masks_key_and_token_assignments() {
    assert_eq!(redact("api_key=abc123"), "api_key=[REDACTED]");
    assert_eq!(redact("TOKEN: xyz"), "TOKEN: [REDACTED]");
    assert_eq!(redact("password = hunter2"), "password = [REDACTED]");
    assert_eq!(redact("access_token=zz9"), "access_token=[REDACTED]");
}

#[test]
fn masks_bare_sk_style_keys() {
    assert_eq!(
        redact("used key sk-abcdefghijklmnop1234 today"),
        "used key [REDACTED] today"
    );
}

#[test]
fn leaves_ordinary_text_alone() {
    let line = "platform started on 127.0.0.1:8798";
    assert_eq!(redact(line), line);
}
