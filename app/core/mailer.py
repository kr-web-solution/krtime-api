"""Optional SMTP sender (payslips / digests)."""

from __future__ import annotations

import logging
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return get_settings().smtp_configured


async def send_email(
    *,
    to: str,
    subject: str,
    body_text: str,
    attachment_name: str | None = None,
    attachment_bytes: bytes | None = None,
    attachment_mime: str = "application/pdf",
) -> bool:
    if not smtp_configured() or not to.strip():
        return False
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body_text)
    if attachment_name and attachment_bytes:
        maintype, _, subtype = attachment_mime.partition("/")
        msg.add_attachment(
            attachment_bytes,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=attachment_name,
        )
    try:
        import aiosmtplib

        # Port 465 = implicit TLS; 587 = STARTTLS when SMTP_TLS=true.
        use_implicit_tls = s.smtp_port == 465
        await aiosmtplib.send(
            msg,
            hostname=s.smtp_host,
            port=s.smtp_port,
            username=s.smtp_user or None,
            password=s.smtp_password or None,
            use_tls=use_implicit_tls,
            start_tls=(s.smtp_tls and not use_implicit_tls),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.exception("SMTP send failed to %s", to)
        return False
