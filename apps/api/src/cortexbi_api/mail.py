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
class Attachment:
    filename: str
    content_type: str  # e.g. "application/pdf"
    data: bytes


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str | None = None
    attachments: tuple[Attachment, ...] = ()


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
        for item in email.attachments:
            maintype, _, subtype = item.content_type.partition("/")
            message.add_attachment(item.data, maintype=maintype, subtype=subtype, filename=item.filename)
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


def email_page(heading: str, body_html: str, footer_html: str) -> str:
    """The shared frame of CortexBI's emails: a white card on grey, with inline styles for mail apps."""
    return f"""<!doctype html>
<html><body style="margin:0;background:#f4f6f8;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#0d1b2a">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:12px;padding:32px">
<tr><td>
<p style="margin:0 0 24px;font-weight:600;font-size:15px">CortexBI</p>
<h1 style="margin:0 0 16px;font-size:20px;line-height:1.3">{escape(heading)}</h1>
{body_html}
<p style="margin:24px 0 0;font-size:13px;line-height:1.6;color:#5b6b7b">{footer_html}</p>
</td></tr></table></td></tr></table>
</body></html>
"""


def paragraph(text: str) -> str:
    return f'<p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#33475b">{escape(text)}</p>'


def button(label: str, link: str) -> str:
    return (
        f'<p style="margin:8px 0 8px"><a href="{escape(link, quote=True)}" style="display:inline-block;'
        f"background:#0e7490;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;"
        f'border-radius:8px">{escape(label)}</a></p>'
    )


@dataclass(frozen=True)
class ListItem:
    """One entry of a list email (an alert): a coloured bar, title, body, and a line with a link."""

    title: str
    body: str
    meta: str
    link: str
    link_label: str
    color: str


def item_list(items: list[ListItem], more: tuple[str, str, str] | None = None) -> str:
    """Items as table rows; ``more`` is (text, link label, link) for what didn't fit."""
    rows = [
        f'<tr><td style="border-left:4px solid {escape(i.color, quote=True)};padding:4px 0 4px 14px">'
        f'<p style="margin:0 0 4px;font-weight:600;font-size:15px">{escape(i.title)}</p>'
        f'<p style="margin:0 0 6px;font-size:14px;line-height:1.5;color:#33475b">{escape(i.body)}</p>'
        f'<p style="margin:0;font-size:13px;color:#5b6b7b">{escape(i.meta)} '
        f'<a href="{escape(i.link, quote=True)}" style="color:#0e7490">{escape(i.link_label)}</a></p>'
        f'</td></tr><tr><td style="height:16px"></td></tr>'
        for i in items
    ]
    if more is not None:
        text, label, link = more
        rows.append(
            f'<tr><td style="font-size:13px;color:#5b6b7b">{escape(text)} '
            f'<a href="{escape(link, quote=True)}" style="color:#0e7490">{escape(label)}</a></td></tr>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'


def one_line(text: str) -> str:
    """User-chosen names go into subject headers: collapse whitespace so no line break gets there."""
    return " ".join(text.split())


def invitation_email(*, to: str, inviter: str, workspace: str, role: str, link: str, days: int) -> Email:
    inviter, workspace = one_line(inviter), one_line(workspace)
    role_words = ROLE_WORDS.get(role, role)
    subject = f"{inviter} invited you to {workspace} on CortexBI"
    text = (
        f"{inviter} invited you to join the {workspace} workspace on CortexBI as {role_words}.\n\n"
        f"Accept the invitation:\n{link}\n\n"
        f"The link works for {days} days. If you weren't expecting this, you can ignore this email.\n"
    )
    html = email_page(
        f"{inviter} invited you to {workspace}",
        paragraph(f"You\u2019d join as {role_words}.") + button("Accept invitation", link),
        f"The link works for {days} days. If you weren\u2019t expecting this, ignore this email.<br>"
        f'Button not working? Paste this into your browser:<br><span style="word-break:break-all">'
        f"{escape(link)}</span>",
    )
    return Email(to=to, subject=subject, text=text, html=html)
