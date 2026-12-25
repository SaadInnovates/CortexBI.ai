"""Reports: a finished analysis as a PDF, HTML or Markdown file, to download or to email."""

from __future__ import annotations

from typing import Literal

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.agents.narrative import Narrative
from cortexbi_core.analytics.models import AnalysisResult

from ..db import utcnow
from ..models import AnalysisRun, Dataset, DatasetVersion, Workspace
from ..settings import Settings
from .html import render_html
from .markdown import render_markdown
from .model import Report, build_report
from .pdf import render_pdf

Format = Literal["pdf", "html", "md"]
MEDIA_TYPES: dict[Format, str] = {
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}

__all__ = ["MEDIA_TYPES", "Format", "Report", "load_report", "render"]


async def load_report(session: AsyncSession, settings: Settings, run: AnalysisRun) -> Report:
    """The report for a run that has results (the caller checks the run is finished and visible)."""
    stored = dict(run.result or {})
    narrative_json = stored.pop("narrative", None)
    dataset = await session.get(Dataset, run.dataset_id)
    version = await session.get(DatasetVersion, run.dataset_version_id)
    workspace = await session.get(Workspace, run.workspace_id)
    return build_report(
        result=AnalysisResult.model_validate(stored),
        narrative=Narrative.model_validate(narrative_json) if narrative_json else None,
        dataset=dataset.name if dataset else "Dataset",
        workspace=workspace.name if workspace else "",
        link=f"{settings.web_url.rstrip('/')}/w/{run.workspace_id}/runs/{run.id}",
        generated_at=utcnow(),
        analysed_at=run.finished_at,
        version=version.version if version else None,
        reviewed=run.reviewed_at is not None and run.review_decision == "approve",
    )


async def render(report: Report, fmt: Format) -> bytes:
    """The file's bytes. Rendering is CPU work, so it runs off the event loop."""
    if fmt == "pdf":
        return await anyio.to_thread.run_sync(render_pdf, report)
    if fmt == "html":
        return (await anyio.to_thread.run_sync(render_html, report)).encode()
    return render_markdown(report).encode()
