"""Resend email delivery for Rama verification codes (stdlib only)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

RESEND_ENDPOINT = "https://api.resend.com/emails"
DEFAULT_FROM = "onboarding@resend.dev"
REQUEST_TIMEOUT_SECONDS = 15


class EmailDeliveryError(RuntimeError):
    """An email could not be delivered through the configured provider."""


def _api_key() -> str:
    key = os.environ.get("RESEND_API_KEY", "").strip()
    if not key:
        raise EmailDeliveryError("Email delivery is not configured.")
    return key


def send_verification_email(destination: str, code: str) -> None:
    """Send a verification code through the Resend HTTP API (stdlib only)."""
    _send_via_urllib(destination, code)


def _send_via_urllib(destination: str, code: str) -> None:
    """Send a six-digit verification code via the Resend API.

    Never logs the code or API key; raises EmailDeliveryError on failure.
    """
    sender = os.environ.get("EMAIL_FROM", "").strip() or DEFAULT_FROM
    subject = "Verify your Rama AI account"
    text_body = (
        "Welcome to Rama AI!\n\n"
        f"Your email verification code is:\n{code}\n\n"
        "This code expires in 15 minutes.\n"
        "If you did not create this account, you can ignore this email.\n"
    )
    html_body = (
        "<div style=\"font-family:system-ui,-apple-system,sans-serif;max-width:520px;margin:0 auto;"
        "color:#1c1c1e;line-height:1.6\">"
        "<h2 style=\"margin:0 0 12px\">Verify your Rama AI account</h2>"
        "<p>Welcome to Rama AI!</p>"
        "<p>Your email verification code is:</p>"
        f"<p style=\"font-size:28px;font-weight:700;letter-spacing:6px;margin:12px 0\">{code}</p>"
        "<p style=\"color:#6b6b70;font-size:13px\">This code expires in 15 minutes. "
        "If you did not create this account, you can ignore this email.</p>"
        "</div>"
    )
    payload = {
        "from": sender,
        "to": [destination],
        "subject": subject,
        "text": text_body,
        "html": html_body,
    }
    request = urllib.request.Request(
        RESEND_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_api_key()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if response.status >= 400:
                raise EmailDeliveryError("Email provider rejected the message.")
    except EmailDeliveryError:
        raise
    except urllib.error.HTTPError as exc:
        raise EmailDeliveryError(f"Email provider returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EmailDeliveryError("Email provider is unreachable.") from exc


