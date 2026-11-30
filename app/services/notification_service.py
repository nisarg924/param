"""Outbound email and WhatsApp messages to a user's own verified addresses."""

import asyncio
import logging
import smtplib
import ssl
import sys
from datetime import timedelta
from email.message import EmailMessage

from app.config import get_settings
from app.database import utcnow
from app.errors import AppError
from app.models import User
from app.whatsapp import sender

logger = logging.getLogger(__name__)
SERVICE_WINDOW = timedelta(hours=24)


def _send_smtp(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    assert settings.smtp_host  # noqa: S101 - checked by send_email
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings.smtp_from, to, subject
    message.set_content(body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_username and settings.smtp_password:
            smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


async def send_email(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    if not settings.smtp_host:
        if settings.app_env != "development":
            raise AppError("Email delivery is not configured.", 503)
        # Deliberately bypasses redacted logging so a developer can read the code.
        print(f"\n--- DEV EMAIL to {to}: {subject}\n{body}\n---\n", file=sys.stderr, flush=True)
        return
    try:
        await asyncio.to_thread(_send_smtp, to, subject, body)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Email delivery failed: %s", type(exc).__name__)
        raise AppError("Email could not be delivered. Please try again later.", 503) from exc


async def notify_user(user: User, message: str, subject: str = "Message from Param") -> str:
    """Deliver by WhatsApp inside Meta's 24-hour window, otherwise by email."""
    in_window = user.last_whatsapp_at and utcnow() - user.last_whatsapp_at < SERVICE_WINDOW
    if user.phone and in_window and get_settings().whatsapp_enabled:
        await sender.send_text(user.phone, message)
        return "whatsapp"
    await send_email(user.email, subject, message)
    return "email"


async def send_job_alert(user: User, count: int, message: str) -> str:
    """Alerts are business-initiated: outside the window WhatsApp needs a template."""
    settings = get_settings()
    in_window = user.last_whatsapp_at and utcnow() - user.last_whatsapp_at < SERVICE_WINDOW
    if user.phone and settings.whatsapp_enabled and not in_window:
        try:
            await sender.send_template(
                user.phone, settings.whatsapp_alert_template, [user.name, str(count)]
            )
            return "whatsapp_template"
        except AppError:
            logger.warning("Alert template failed; falling back to email")
            await send_email(user.email, "New jobs matching your preferences", message)
            return "email"
    return await notify_user(user, message, "New jobs matching your preferences")
