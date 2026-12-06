"""Send one-use links through the configured transactional SMTP relay."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.config import Settings

_LINKS = {
    "register": ("Verify your email", "/verify-email/"),
    "enroll": ("Verify your account email", "/verify-email/"),
    "reset": ("Reset your password", "/reset-password/"),
}


def _send(settings: Settings, message: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


async def send_account_link(settings: Settings, email: str, purpose: str, token: str) -> None:
    subject, path = _LINKS[purpose]
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = email
    message["Subject"] = subject
    # A fragment stays out of HTTP request URLs and server access logs.
    url = f"{settings.public_base_url.rstrip('/')}{path}#{purpose}={token}"
    message.set_content(
        f"{subject} for YouTube Visibility Engine. This link expires in 30 minutes.\n\n{url}"
    )
    await asyncio.to_thread(_send, settings, message)
