"""Emailing reports: after a scheduled analysis, or when someone sends one by hand.

The ``email_report`` job renders the PDF once, then queues one ``send_email`` job per recipient,
so a mail server that refuses one address (and a retry) never resends to everyone else.
"""

from __future__ import annotations

import uuid
from html import escape

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ..mail import Email, button, email_page, one_line, paragraph
from ..models import AnalysisRun, AnalysisSchedule, RunStatus, User
from ..notify import member_recipients
from ..services import Services
from . import load_report, render
from .markdown import PRIORITY
from .model import Report

log = structlog.get_logger(__name__)

MAX_RECIPIENTS = 20
MAX_SUBJECT = 140
EMAIL_FIGURES = 4
EMAIL_RECOMMENDATIONS = 3


async def queue_scheduled_report(session: AsyncSession, services: Services, run: AnalysisRun) -> bool:
    """A scheduled run just succeeded: email its report if the schedule names anyone."""
    if not run.params.get("scheduled") or RunStatus(run.status) is not RunStatus.SUCCEEDED:
        return False
    schedule = await session.get(AnalysisSchedule, run.dataset_id)
    if schedule is None or not schedule.report_recipients:
        return False
    await services.queue.enqueue("email_report", workspace_id=str(run.workspace_id), run_id=str(run.id))
    return True


def _figures_html(report: Report) -> str:
    rows = "".join(
        f'<tr><td style="padding:6px 0;border-bottom:1px solid #e3e8ee;font-size:14px;color:#33475b">{escape(label)}</td>'
        f'<td align="right" style="padding:6px 0;border-bottom:1px solid #e3e8ee;font-size:14px;font-weight:600">{escape(value)}</td></tr>'
        for label, value in report.kpis[:EMAIL_FIGURES]
    )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px">{rows}</table>'


def _recommendations_html(report: Report) -> str:
    items = "".join(
        f'<li style="margin:0 0 10px;font-size:14px;line-height:1.5;color:#33475b">'
        f'<strong style="color:#0d1b2a">{escape(r.action)}</strong> '
        f'<span style="color:#5b6b7b">({escape(PRIORITY.get(r.priority, r.priority).lower())} priority)</span></li>'
        for r in report.recommendations[:EMAIL_RECOMMENDATIONS]
    )
    if not items:
        return ""
    heading = '<p style="margin:0 0 8px;font-weight:600;font-size:15px">Recommended next steps</p>'
    return f'{heading}<ul style="margin:0 0 20px;padding-left:18px">{items}</ul>'


def report_email(report: Report, *, to: str, why: str) -> Email:
    """The message around the attached PDF: the headline, a few figures and the top next steps."""
    dataset = one_line(report.dataset)
    headline = one_line(report.headline or "Analysis report")
    subject = f"{dataset}: {headline}"
    if len(subject) > MAX_SUBJECT:
        subject = subject[: MAX_SUBJECT - 1].rstrip() + "\u2026"
    when = (report.analysed_at or report.generated_at).strftime("%d %B %Y").lstrip("0")

    body = (
        (paragraph(report.summary) if report.summary else "")
        + _figures_html(report)
        + _recommendations_html(report)
        + paragraph(f"The full report, from {when}, is attached as a PDF.")
        + button("Open in CortexBI", report.link)
    )
    html = email_page(headline, body, escape(why))

    lines = [headline, ""]
    if report.summary:
        lines += [report.summary, ""]
    lines += [f"{label}: {value}" for label, value in report.kpis[:EMAIL_FIGURES]]
    if report.recommendations:
        lines += ["", "Recommended next steps:"]
        lines += [f"- {r.action}" for r in report.recommendations[:EMAIL_RECOMMENDATIONS]]
    lines += [
        "",
        f"The full report, from {when}, is attached as a PDF.",
        f"Open in CortexBI: {report.link}",
        "",
        why,
    ]
    return Email(to=to, subject=subject, text="\n".join(lines), html=html)


async def send_report(
    session: AsyncSession,
    services: Services,
    run: AnalysisRun,
    *,
    recipients: list[str] | None = None,
    sender_id: uuid.UUID | None = None,
) -> int:
    """Queue the report's emails; returns how many. ``recipients`` None means the schedule's list.

    Recipients are checked against the workspace's members at send time: someone removed since
    they were added gets nothing.
    """
    if RunStatus(run.status) is not RunStatus.SUCCEEDED or not run.result:
        return 0
    if recipients is None:
        schedule = await session.get(AnalysisSchedule, run.dataset_id)
        recipients = list(schedule.report_recipients) if schedule else []
    to = (await member_recipients(session, run.workspace_id, recipients))[:MAX_RECIPIENTS]
    if not to:
        return 0

    report = await load_report(session, services.settings, run)
    pdf = await render(report, "pdf")
    if sender_id is not None:
        sender = await session.get(User, sender_id)
        name = one_line(sender.name or sender.email) if sender else "A teammate"
        why = f"{name} sent you this report from {one_line(report.workspace)} on CortexBI."
    else:
        why = (
            f"You get this because {one_line(report.workspace)} emails this dataset's scheduled analysis to you. "
            "An editor can change who gets it on the dataset's page."
        )
    attachment = (f"{report.filename_stem}.pdf", "application/pdf", pdf)
    for address in to:
        email = report_email(report, to=address, why=why)
        await services.queue.enqueue(
            "send_email",
            to=email.to,
            subject=email.subject,
            text=email.text,
            html=email.html,
            attachments=[attachment],
        )
    log.info("report.emailed", run_id=str(run.id), recipients=len(to), scheduled=sender_id is None)
    return len(to)
