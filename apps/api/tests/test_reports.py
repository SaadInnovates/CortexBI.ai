"""Reports: PDF, HTML and Markdown downloads, emailing them, and scheduled report emails."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from cortexbi_api.alerting import run_due_schedules
from cortexbi_api.db import utcnow
from cortexbi_api.mail import MemoryMailer
from cortexbi_api.models import AnalysisSchedule
from cortexbi_api.reports.html import render_html
from cortexbi_api.reports.markdown import render_markdown
from cortexbi_api.reports.model import Block, Chart, Recommendation, Report, Table, compact
from cortexbi_api.reports.pdf import render_pdf
from cortexbi_api.services import Services

from .test_ai import _ready_dataset, _run

HOSTILE = '<script>alert("x")</script><img src=x onerror=alert(1)>'


def _report(**changes: Any) -> Report:
    base: dict[str, Any] = {
        "dataset": "Ventes Ünïcödé Ελληνικά Кириллица",
        "workspace": "Acme",
        "generated_at": datetime(2026, 12, 26, 9, 0, tzinfo=UTC),
        "analysed_at": datetime(2026, 12, 25, 8, 0, tzinfo=UTC),
        "version": 3,
        "rows": 1200,
        "columns": 7,
        "link": "https://app.example.com/w/1/runs/2",
        "headline": "Revenue rose 12%",
        "summary": "A strong quarter.",
        "kpis": (("Total revenue", "$1.20M"), ("Gross margin", "41.0%")),
        "findings": (Block("Totals", bullets=("Revenue is $1.20M.",)),),
        "recommendations": (Recommendation("high", "Restock the North", "It sold out twice."),),
        "analysis": (
            Block(
                "Trends",
                table=Table(("Metric", "Overall"), (("revenue", "+12.0%"),), numeric=(1,)),
                charts=(Chart("revenue by month", ("Jan 2026", "Feb 2026", "Mar 2026"), (1.0, 3.0, 2.0)),),
            ),
        ),
        "notes": ("3 duplicate rows were removed before the analysis.",),
        "ai_written": True,
    }
    return Report(**{**base, **changes})


def test_number_formatting_matches_the_app() -> None:
    assert compact(44_310_000, money=True) == "$44.31M"
    assert compact(-29_600, money=True) == "-$29.6K"
    assert compact(831) == "831"
    assert compact(8861.84) == "8,861.84"
    assert compact(float("nan")) == "n/a"


def test_all_formats_render_and_text_from_data_is_escaped() -> None:
    report = _report(
        dataset=HOSTILE,
        headline=HOSTILE,
        findings=(Block(HOSTILE, bullets=(HOSTILE,)),),
        kpis=((HOSTILE, "1"),),
        analysis=(
            Block(
                "Trends",
                table=Table(("a|b", "c"), ((HOSTILE, "x|y"),)),
                charts=(Chart(HOSTILE, (HOSTILE, "b"), (1.0, 2.0)),),
            ),
        ),
    )

    html = render_html(report)
    assert "<script" not in html
    assert "<img" not in html
    assert "&lt;script&gt;" in html
    assert html.startswith("<!doctype html>")

    markdown = render_markdown(report)
    assert not re.search(r"(?<!\\)<", markdown), "every < from the data is escaped"
    assert "\\<script\\>" in markdown
    assert "a\\|b" in markdown, "pipes can't break a table row"

    pdf = render_pdf(_report())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 5_000


def test_filename_is_safe() -> None:
    assert _report(dataset="Q4 / sales: final").filename_stem == "q4---sales--final-report-2026-12-25"
    assert _report(dataset="../../etc").filename_stem == "etc-report-2026-12-25"
    assert _report(dataset="///").filename_stem == "analysis-report-2026-12-25"


async def test_finished_runs_download_in_three_formats(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "reports@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    run = await _run(client, queue, ws, dataset_id)
    url = f"/api/v1/workspaces/{ws}/runs/{run['id']}/report"

    pdf = await client.get(url)  # PDF by default
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
    disposition = pdf.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="retail-report-')
    assert disposition.endswith('.pdf"')
    assert pdf.headers["cache-control"] == "private, no-store"

    html = await client.get(url, params={"format": "html"})
    assert html.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in html.headers["content-security-policy"]
    assert html.headers["x-content-type-options"] == "nosniff"
    assert "<h1>retail</h1>" in html.text
    assert "Key figures" in html.text
    assert "<svg" in html.text, "trend charts are inline SVG"
    assert "<script" not in html.text

    markdown = await client.get(url, params={"format": "md"})
    assert markdown.headers["content-type"].startswith("text/markdown")
    assert markdown.text.startswith("# retail: analysis report")
    assert f"/w/{ws}/runs/{run['id']}" in markdown.text, "links back to the run"

    assert (await client.get(url, params={"format": "docx"})).status_code == 422

    # Not finished yet: nothing to export.
    queued = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id})
    pending = await client.get(f"/api/v1/workspaces/{ws}/runs/{queued.json()['id']}/report")
    assert pending.status_code == 409
    await queue.drain()

    # Another workspace's run doesn't exist, as far as an outsider can tell.
    outsider = make_client()
    await register(outsider, "reports-outsider@example.com")
    assert (await outsider.get(url)).status_code == 404


async def test_reports_wait_for_approval(
    client: httpx.AsyncClient, queue: Any, register: Any, first_workspace: Any
) -> None:
    await register(client, "reports-review@example.com")
    ws = await first_workspace(client)
    await client.patch(f"/api/v1/workspaces/{ws}", json={"review_policy": "always"})
    dataset_id = await _ready_dataset(client, queue, ws)
    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "awaiting_review"
    url = f"/api/v1/workspaces/{ws}/runs/{run['id']}/report"
    assert (await client.get(url)).status_code == 409

    await client.post(f"/api/v1/workspaces/{ws}/runs/{run['id']}/review", json={"decision": "approve"})
    approved = await client.get(url, params={"format": "md"})
    assert approved.status_code == 200
    assert "A person reviewed and approved it." in approved.text


async def test_reports_email_only_to_members_with_the_pdf_attached(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    mailer = services.mailer
    assert isinstance(mailer, MemoryMailer)
    await register(client, "report-owner@example.com", "Rhea")
    ws = await first_workspace(client)
    viewer = make_client()
    await register(viewer, "report-viewer@example.com", "Vic")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "report-viewer@example.com"})
    dataset_id = await _ready_dataset(client, queue, ws)
    run = await _run(client, queue, ws, dataset_id)
    url = f"/api/v1/workspaces/{ws}/runs/{run['id']}/report/email"

    refused = await client.post(url, json={"recipients": ["stranger@example.com"]})
    assert refused.status_code == 422
    assert refused.json()["type"].endswith("/invalid_recipients")
    assert "stranger@example.com" in refused.json()["detail"]
    assert (await client.post(url, json={"recipients": []})).status_code == 422

    # A viewer can share what they can read, with members.
    sent = await viewer.post(url, json={"recipients": ["Report-Owner@example.com"]})
    assert sent.status_code == 202
    assert sent.json() == {"queued": 1}
    await queue.drain()
    assert len(mailer.outbox) == 1
    message = mailer.outbox[0]
    assert message.to == "report-owner@example.com"
    assert message.subject.startswith("retail: ")
    assert "Vic sent you this report" in message.text
    assert message.html is not None
    assert "Open in CortexBI" in message.html
    (attachment,) = message.attachments
    assert attachment.content_type == "application/pdf"
    assert attachment.filename.startswith("retail-report-")
    assert attachment.data.startswith(b"%PDF-")


async def test_scheduled_runs_email_their_report(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    mailer = services.mailer
    assert isinstance(mailer, MemoryMailer)
    await register(client, "sched-owner@example.com", "Sol")
    ws = await first_workspace(client)
    mate = make_client()
    await register(mate, "sched-mate@example.com", "Mai")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "sched-mate@example.com"})
    dataset_id = await _ready_dataset(client, queue, ws)
    url = f"/api/v1/workspaces/{ws}/datasets/{dataset_id}/schedule"

    outsider = await client.put(
        url, json={"frequency": "weekly", "report_recipients": ["nobody@example.com"]}
    )
    assert outsider.status_code == 422
    schedule = (
        await client.put(
            url,
            json={
                "frequency": "weekly",
                "report_recipients": ["sched-mate@example.com", "SCHED-OWNER@example.com"],
            },
        )
    ).json()
    assert sorted(schedule["report_recipients"]) == ["sched-mate@example.com", "sched-owner@example.com"]
    # Changing the frequency alone keeps the list.
    daily = (await client.put(url, json={"frequency": "daily"})).json()
    assert len(daily["report_recipients"]) == 2

    # A run someone starts by hand isn't emailed.
    await _run(client, queue, ws, dataset_id)
    assert mailer.outbox == []

    async with services.sessions() as session:
        await session.execute(update(AnalysisSchedule).values(next_run_at=utcnow() - timedelta(minutes=1)))
        await session.commit()
    assert await run_due_schedules(services) == 1
    await queue.drain()
    assert sorted(m.to for m in mailer.outbox) == ["sched-mate@example.com", "sched-owner@example.com"]
    message = mailer.outbox[0]
    assert "scheduled analysis" in message.text
    assert message.attachments[0].data.startswith(b"%PDF-")

    # Clearing the list stops the emails.
    cleared = (await client.put(url, json={"frequency": "daily", "report_recipients": []})).json()
    assert cleared["report_recipients"] == []


pytestmark = pytest.mark.integration
