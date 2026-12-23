"""Delivery adapter for verification and password-reset codes.

``SMTP_HOST`` selects SMTP delivery. Without it, or with
``MAIL_TRANSPORT=outbox``, messages are written to the operator-only outbox
for local development. Secrets and codes are never logged or returned by HTTP.
"""

from __future__ import annotations

import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from . import db as d


class DeliveryError(RuntimeError):
    """Raised when an approved delivery transport cannot send a message."""


def outbox_folder() -> Path:
    return Path(os.getenv("MAIL_OUTBOX", "runs/outbox"))


def _write_outbox(email: str, purpose: str, raw: str, expires: int) -> str:
    try:
        folder = outbox_folder()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / d.uid()
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "w"
        ) as stream:
            json.dump(
                dict(email=email, purpose=purpose, token=raw, expires=expires),
                stream,
            )
    except OSError:
        raise DeliveryError("Local mail outbox write failed") from None
    return "outbox"


def _message(email: str, purpose: str, raw: str) -> EmailMessage:
    verify = purpose == "verify"
    msg = EmailMessage()
    msg["To"] = email
    msg["From"] = os.getenv("SMTP_FROM", "").strip() or "SpaceForge <no-reply@localhost>"
    msg["Subject"] = (
        "Verify your SpaceForge email"
        if verify
        else "Reset your SpaceForge password"
    )
    action = "verify your email address" if verify else "reset your password"
    origin = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
    msg.set_content(
        "Use this single-use code to "
        + action
        + ":\n\n"
        + raw
        + "\n\nIt expires in 30 minutes. If you did not request this, ignore this email.\n"
        + (("\nSpaceForge: " + origin + "\n") if origin else "")
    )
    return msg


def _send_smtp(email: str, purpose: str, raw: str) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        raise DeliveryError("SMTP_HOST is not configured")
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        timeout = min(30.0, max(1.0, float(os.getenv("SMTP_TIMEOUT", "10"))))
    except ValueError:
        raise DeliveryError("Invalid SMTP port or timeout") from None
    if not 1 <= port <= 65535:
        raise DeliveryError("Invalid SMTP port or timeout")
    use_ssl = os.getenv("SMTP_SSL", "0") == "1"
    use_starttls = os.getenv("SMTP_STARTTLS", "1") != "0"
    msg = _message(email, purpose, raw)
    server = None
    try:
        if use_ssl:
            server = smtplib.SMTP_SSL(
                host, port, timeout=timeout, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
            server.ehlo()
            if use_starttls:
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
        username = os.getenv("SMTP_USER", "")
        if username:
            server.login(username, os.getenv("SMTP_PASSWORD", ""))
        server.send_message(msg)
    except (OSError, smtplib.SMTPException):
        raise DeliveryError("Email delivery failed") from None
    finally:
        if server is not None:
            try:
                server.quit()
            except (OSError, smtplib.SMTPException):
                pass


def deliver_code(email: str, purpose: str, raw: str, expires: int) -> str:
    """Send one code using SMTP or the development outbox.

    ``MAIL_FAILURE_FALLBACK=1`` writes to the outbox if SMTP fails; it is off by
    default so a hosted deployment does not silently lose customer email.
    """
    transport = os.getenv("MAIL_TRANSPORT", "").strip().lower()
    if not transport:
        transport = "smtp" if os.getenv("SMTP_HOST") else "outbox"
    if transport == "smtp":
        try:
            _send_smtp(email, purpose, raw)
            return "smtp"
        except DeliveryError:
            if os.getenv("MAIL_FAILURE_FALLBACK", "0") == "1":
                return _write_outbox(email, purpose, raw, expires)
            raise
    if transport == "outbox":
        return _write_outbox(email, purpose, raw, expires)
    raise DeliveryError("Unknown MAIL_TRANSPORT")
