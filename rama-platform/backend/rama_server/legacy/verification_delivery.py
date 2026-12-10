"""Configured email and SMS delivery for account verification codes."""
from __future__ import annotations

import base64
import os
import smtplib
import ssl
from collections.abc import Mapping
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class VerificationDeliveryError(RuntimeError):
    """A verification code could not be delivered using the configured provider."""


def deliver_verification_code(
    channel: str,
    destination: str,
    code: str,
    account_config: Mapping[str, object],
) -> None:
    if channel == "email":
        _deliver_email(destination, code, _section(account_config, "email"))
    elif channel == "phone":
        _deliver_sms(destination, code, _section(account_config, "sms"))
    else:
        raise ValueError("Unsupported verification channel.")


def _section(config: Mapping[str, object], name: str) -> Mapping[str, object]:
    value = config.get(name, {})
    if not isinstance(value, Mapping):
        raise VerificationDeliveryError(f"Account {name} delivery configuration must be an object.")
    return value


def _deliver_email(destination: str, code: str, config: Mapping[str, object]) -> None:
    if str(config.get("provider") or "").strip().casefold() == "resend":
        from .email_delivery import EmailDeliveryError, send_verification_email
        try:
            send_verification_email(destination, code)
        except EmailDeliveryError as exc:
            raise VerificationDeliveryError(str(exc)) from exc
        return
    host = config.get("smtp_host")
    sender = config.get("from_address")
    security = config.get("security", "starttls")
    port = config.get("smtp_port", 587)
    if (
        not isinstance(host, str) or not host.strip()
        or not isinstance(sender, str) or not sender.strip()
        or isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
        or not isinstance(security, str) or security not in {"starttls", "ssl"}
    ):
        raise VerificationDeliveryError(
            "Email verification delivery is not configured. Set account.email SMTP settings."
        )
    username = os.environ.get("RAMA_SMTP_USERNAME")
    password = os.environ.get("RAMA_SMTP_PASSWORD")
    if bool(username) != bool(password):
        raise VerificationDeliveryError(
            "Email delivery requires both RAMA_SMTP_USERNAME and RAMA_SMTP_PASSWORD."
        )
    message = EmailMessage()
    message["From"] = sender
    message["To"] = destination
    message["Subject"] = "Your Rama verification code"
    message.set_content(
        f"Your Rama verification code is {code}. It expires soon. "
        "If you did not request this code, you can ignore this message."
    )
    try:
        if security == "ssl":
            with smtplib.SMTP_SSL(
                host, port, timeout=10, context=ssl.create_default_context(),
            ) as client:
                _send_email(client, message, username, password)
        else:
            with smtplib.SMTP(host, port, timeout=10) as client:
                client.starttls(context=ssl.create_default_context())
                _send_email(client, message, username, password)
    except (OSError, smtplib.SMTPException) as exc:
        raise VerificationDeliveryError("Email verification delivery failed.") from exc


def _send_email(
    client: smtplib.SMTP,
    message: EmailMessage,
    username: str | None,
    password: str | None,
) -> None:
    if username and password:
        client.login(username, password)
    client.send_message(message)


def _deliver_sms(destination: str, code: str, config: Mapping[str, object]) -> None:
    provider = config.get("provider")
    sender = config.get("from_number")
    account_sid = os.environ.get("RAMA_TWILIO_ACCOUNT_SID")
    auth_token = os.environ.get("RAMA_TWILIO_AUTH_TOKEN")
    if (
        provider != "twilio" or not isinstance(sender, str) or not sender.strip()
        or not account_sid or not auth_token
    ):
        raise VerificationDeliveryError(
            "Phone verification delivery is not configured. Set account.sms Twilio settings "
            "and RAMA_TWILIO_ACCOUNT_SID/RAMA_TWILIO_AUTH_TOKEN."
        )
    endpoint = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    body = urlencode({
        "From": sender,
        "To": destination,
        "Body": f"Your Rama verification code is {code}. It expires in 15 minutes.",
    }).encode("ascii", errors="replace")
    credentials = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    request = Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise VerificationDeliveryError("Phone verification delivery failed.")
    except (HTTPError, URLError, OSError) as exc:
        raise VerificationDeliveryError("Phone verification delivery failed.") from exc


