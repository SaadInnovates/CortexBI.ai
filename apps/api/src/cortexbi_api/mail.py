"""Outgoing email: a small Mailer interface with SMTP, log-only and in-memory implementations.

Messages are sent from the worker (the ``send_email`` job) so a slow mail server never holds up
a request. Without ``SMTP_HOST`` the log-only mailer records that a message was skipped; the
features that send mail (invitations) still work, with links copied by hand.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from html import escape
from typing import Protocol

from .settings import Settings

log = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str | None = None


class Mailer(Protocol):
    @property
    def configured(self) -> bool: ...

    async def send(self, email: Email) -> None: ...


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def configured(self) -> bool:
        return True

    def _message(self, email: Email) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self._settings.mail_from
        message["To"] = email.to
        message["Subject"] = email.subject
        domain = parseaddr(self._settings.mail_from)[1].rpartition("@")[2] or "cortexbi.local"
        message["Message-ID"] = make_msgid(domain=domain)
        message.set_content(email.text)
        if email.html is not None:
            message.add_alternative(email.html, subtype="html")
        return message

    def _send_sync(self, message: EmailMessage) -> None:
        s = self._settings
        host = s.smtp_host or ""
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if s.smtp_security == "ssl":
            smtp = smtplib.SMTP_SSL(host, s.smtp_port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
        else:
            smtp = smtplib.SMTP(host, s.smtp_port, timeout=SMTP_TIMEOUT_SECONDS)
        with smtp:
            if s.smtp_security == "starttls":
                smtp.starttls(context=context)
            if s.smtp_username:
                password = s.smtp_password.get_secret_value() if s.smtp_password else ""
                smtp.login(s.smtp_username, password)
            smtp.send_message(message)

    async def send(self, email: Email) -> None:
        await asyncio.to_thread(self._send_sync, self._message(email))


class LogMailer:
    """No SMTP server configured: say so in the log, without the body (it may hold a link)."""

    @property
    def configured(self) -> bool:
        return False

    async def send(self, email: Email) -> None:
        log.warning("Email not sent (SMTP_HOST is not set): %r to %s", email.subject, email.to)


@dataclass
class MemoryMailer:
    """Test double: keeps every message."""

    outbox: list[Email] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        return True

    async def send(self, email: Email) -> None:
        self.outbox.append(email)


def make_mailer(settings: Settings) -> Mailer:
    return SmtpMailer(settings) if settings.smtp_host else LogMailer()


# ----------------------------------------------------------------------------- messages

ROLE_WORDS = {
    "viewer": "a viewer: you can read analyses, dashboards and conversations",
    "editor": "an editor: you can upload data, run analyses and ask questions",
    "admin": "an admin: you can also manage members, data sources and alerts",
    "owner": "an owner, with full control of the workspace",
}


def invitation_email(*, to: str, inviter: str, workspace: str, role: str, link: str, days: int) -> Email:
    # Names are user-chosen: collapse whitespace so no line break can reach a mail header.
    inviter, workspace = " ".join(inviter.split()), " ".join(workspace.split())
    role_words = ROLE_WORDS.get(role, role)
    subject = f"{inviter} invited you to {workspace} on CortexBI"
    text = (
        f"{inviter} invited you to join the {workspace} workspace on CortexBI as {role_words}.\n\n"
        f"Accept the invitation:\n{link}\n\n"
        f"The link works for {days} days. If you weren't expecting this, you can ignore this email.\n"
    )
    html = f"""<!doctype html>
<html><body style="margin:0;background:#f4f6f8;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#0d1b2a">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;border-radius:12px;padding:32px">
<tr><td>
<p style="margin:0 0 24px;font-weight:600;font-size:15px">CortexBI</p>
<h1 style="margin:0 0 12px;font-size:20px;line-height:1.3">{escape(inviter)} invited you to {escape(workspace)}</h1>
<p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#33475b">You&rsquo;d join as {escape(role_words)}.</p>
<p style="margin:0 0 24px"><a href="{escape(link, quote=True)}" style="display:inline-block;background:#0e7490;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:8px">Accept invitation</a></p>
<p style="margin:0;font-size:13px;line-height:1.6;color:#5b6b7b">The link works for {days} days. If you weren&rsquo;t expecting this, ignore this email.<br>
Button not working? Paste this into your browser:<br><span style="word-break:break-all">{escape(link)}</span></p>
</td></tr></table></td></tr></table>
</body></html>
"""
    return Email(to=to, subject=subject, text=text, html=html)
