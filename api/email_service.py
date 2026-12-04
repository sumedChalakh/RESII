"""
Pluggable email delivery abstraction and template renderer.
Reads all transport settings, sender metadata, and template values from api.config.settings.
"""

import html
import logging
import os
import smtplib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email.message import EmailMessage as StdEmailMessage
from string import Template
from typing import Optional, Tuple

from api.config import settings
from api.constants import SECONDS_PER_MINUTE

logger = logging.getLogger("resii.email")

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates_email")


@dataclass
class RenderedEmail:
    to_email: str
    subject: str
    text_body: str
    html_body: str
    purpose: str
    action_url: str


class EmailBackend(ABC):
    """Abstract transport interface for outbound transactional emails."""

    @abstractmethod
    def send(self, msg: RenderedEmail) -> None:
        pass


class ConsoleEmailBackend(EmailBackend):
    """Development email backend that logs action links without external SMTP network I/O."""

    def send(self, msg: RenderedEmail) -> None:
        local, _, domain = msg.to_email.partition("@")
        masked_to = (local[:2] + "***@" + domain) if domain else "***"
        logger.info(
            "[ConsoleEmailBackend] purpose=%s to=%s subject=%r action_url=%s",
            msg.purpose,
            masked_to,
            msg.subject,
            msg.action_url,
        )


class SMTPEmailBackend(EmailBackend):
    """Production SMTP email backend configured strictly from settings.email."""

    def send(self, msg: RenderedEmail) -> None:
        host = settings.email.SMTP_HOST
        port = settings.email.SMTP_PORT
        from_addr = settings.email.EMAIL_FROM_ADDRESS or (
            f"noreply@{settings.branding.BRAND_DOMAIN}" if settings.branding.BRAND_DOMAIN else ""
        )
        if not host:
            raise RuntimeError("SMTP_HOST is required when EMAIL_BACKEND=smtp.")
        if not from_addr:
            raise RuntimeError("EMAIL_FROM_ADDRESS is required when EMAIL_BACKEND=smtp.")

        from_name = settings.email.EMAIL_FROM_NAME or settings.branding.APP_NAME
        mime_msg = StdEmailMessage()
        mime_msg["Subject"] = msg.subject
        mime_msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
        mime_msg["To"] = msg.to_email
        mime_msg.set_content(msg.text_body)
        mime_msg.add_alternative(msg.html_body, subtype="html")

        with smtplib.SMTP(host, port, timeout=settings.email.SMTP_TIMEOUT_SECONDS) as server:
            if settings.email.SMTP_USE_TLS:
                server.starttls()
            if settings.email.SMTP_USERNAME and settings.email.SMTP_PASSWORD:
                server.login(settings.email.SMTP_USERNAME, settings.email.SMTP_PASSWORD)
            server.send_message(mime_msg)


def get_email_backend() -> EmailBackend:
    """Returns configured email backend instance ('console' or 'smtp')."""
    backend_name = (settings.email.EMAIL_BACKEND or "console").strip().lower()
    if backend_name == "smtp":
        return SMTPEmailBackend()
    if backend_name == "console":
        return ConsoleEmailBackend()
    raise RuntimeError(f"Unsupported EMAIL_BACKEND configured: {backend_name!r}")


def render_email_template(template_base_name: str, context: dict) -> Tuple[str, str]:
    """Loads .txt and .html templates from api/templates_email/ and renders safely."""
    txt_path = os.path.join(TEMPLATES_DIR, f"{template_base_name}.txt")
    html_path = os.path.join(TEMPLATES_DIR, f"{template_base_name}.html")

    with open(txt_path, "r", encoding="utf-8") as f:
        txt_tpl = Template(f.read())
    with open(html_path, "r", encoding="utf-8") as f:
        html_tpl = Template(f.read())

    safe_txt_ctx = {k: str(v) for k, v in context.items()}
    safe_html_ctx = {k: html.escape(str(v), quote=True) for k, v in context.items()}
    return txt_tpl.substitute(safe_txt_ctx), html_tpl.substitute(safe_html_ctx)


def send_transactional_email(
    to_email: str,
    purpose: str,
    subject: str,
    template_base_name: str,
    action_url: str,
    ttl_seconds: int,
    backend: Optional[EmailBackend] = None,
) -> Optional[RenderedEmail]:
    """Renders and dispatches a transactional email when email features are enabled."""
    if not settings.email.EMAIL_FEATURES_ENABLED:
        return None

    app_name = settings.branding.APP_NAME or settings.branding.BRAND_DOMAIN
    support_email = settings.branding.SUPPORT_EMAIL or (
        f"support@{settings.branding.BRAND_DOMAIN}" if settings.branding.BRAND_DOMAIN else ""
    )
    ttl_minutes = max(1, int(round(ttl_seconds / SECONDS_PER_MINUTE)))

    text_body, html_body = render_email_template(
        template_base_name,
        {
            "app_name": app_name,
            "brand_domain": settings.branding.BRAND_DOMAIN,
            "support_email": support_email,
            "action_url": action_url,
            "ttl_minutes": ttl_minutes,
        },
    )
    rendered = RenderedEmail(
        to_email=to_email,
        subject=f"{app_name}: {subject}",
        text_body=text_body,
        html_body=html_body,
        purpose=purpose,
        action_url=action_url,
    )
    transport = backend or get_email_backend()
    transport.send(rendered)
    return rendered
