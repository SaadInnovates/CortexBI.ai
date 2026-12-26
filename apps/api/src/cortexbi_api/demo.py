"""The public demo: a throwaway account and workspace per visitor, seeded with sample data.

A visitor who presses "Try the demo" is signed in as a new account that has no password and an
address under a reserved domain (``.invalid`` can never receive mail), as an editor of a new
workspace. Editors can explore everything that matters (analyses, questions, dashboards,
alerts) but can't invite people, add data sources, create API keys or change the AI budget, so
an anonymous visitor can't send email or reach other servers through us. The workspace's AI
allowance is the small monthly budget it starts with. After ``demo_hours`` the cleanup job
deletes the workspace (with its files) and the account.
"""

from __future__ import annotations

import secrets
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import anyio
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.datasets import marketing_spend, retail_sales

from .db import set_tenant, utcnow
from .errors import Forbidden
from .models import Dataset, DatasetStatus, DatasetVersion, Membership, Role, User, Workspace
from .security import NO_PASSWORD
from .services import Services
from .storage import dataset_prefix

log = structlog.get_logger(__name__)

EMAIL_DOMAIN = "demo.cortexbi.invalid"
WORKSPACE_NAME = "Demo workspace"
VISITOR_NAME = "Demo visitor"
NOT_IN_DEMO = "That isn't available in the demo. Create a free account to use it."


def is_demo_address(address: str) -> bool:
    return address.strip().lower().endswith("@" + EMAIL_DOMAIN)


def forbid_demo_user(user: User) -> None:
    if user.demo_expires_at is not None:
        raise Forbidden(NOT_IN_DEMO)


async def forbid_demo_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    expires = await session.scalar(select(Workspace.demo_expires_at).where(Workspace.id == workspace_id))
    if expires is not None:
        raise Forbidden(NOT_IN_DEMO)


async def live_count(session: AsyncSession) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Workspace).where(Workspace.demo_expires_at > utcnow())
    )
    return int(count or 0)


def _sample_files(directory: Path) -> list[tuple[str, str, Path]]:
    """(name, description, CSV path) for each sample dataset; the first is analysed straight away."""
    samples = [
        (
            "Retail sales",
            "Two years of orders by region, product, channel and customer segment. Sample data.",
            retail_sales(rows=3000).frame,
        ),
        (
            "Marketing spend",
            "Weekly spend, clicks and conversions by channel. Sample data: run an analysis on it yourself.",
            marketing_spend().frame,
        ),
    ]
    files = []
    for index, (name, description, frame) in enumerate(samples):
        path = directory / f"sample-{index}.csv"
        frame.to_csv(path, index=False)
        files.append((name, description, path))
    return files


async def _seed(session: AsyncSession, services: Services, workspace: Workspace, user: User) -> None:
    await set_tenant(session, workspace.id)
    queued: list[tuple[DatasetVersion, bool]] = []
    with tempfile.TemporaryDirectory() as tmp:
        files = await anyio.to_thread.run_sync(_sample_files, Path(tmp))
        for index, (name, description, path) in enumerate(files):
            dataset = Dataset(
                workspace_id=workspace.id, name=name, description=description, created_by=user.id
            )
            session.add(dataset)
            await session.flush()
            key = f"{dataset_prefix(workspace.id, dataset.id)}/v1/source.csv"
            await services.storage.upload_file(path, key)
            version = DatasetVersion(
                workspace_id=workspace.id,
                dataset_id=dataset.id,
                version=1,
                status=DatasetStatus.PENDING,
                source_filename=f"{name.lower().replace(' ', '-')}.csv",
                source_format="csv",
                source_key=key,
                size_bytes=path.stat().st_size,
            )
            session.add(version)
            queued.append((version, index == 0))
    await session.commit()
    for version, analyse in queued:
        await services.queue.enqueue(
            "ingest_dataset",
            workspace_id=str(workspace.id),
            version_id=str(version.id),
            then_analyse=analyse,
            run_by=str(user.id),
            scheduled=False,
        )


async def start(session: AsyncSession, services: Services) -> tuple[User, uuid.UUID, datetime]:
    """Create the visitor's account and workspace, and queue the sample data's import and analysis."""
    settings = services.settings
    expires = utcnow() + timedelta(hours=settings.demo_hours)
    user = User(
        email=f"visitor-{secrets.token_hex(8)}@{EMAIL_DOMAIN}",
        name=VISITOR_NAME,
        password_hash=NO_PASSWORD,
        demo_expires_at=expires,
    )
    session.add(user)
    await session.flush()
    workspace = Workspace(
        name=WORKSPACE_NAME,
        slug=f"demo-{secrets.token_hex(5)}",
        created_by=user.id,
        ai_monthly_budget_usd=settings.demo_ai_budget_usd,
        demo_expires_at=expires,
    )
    session.add(workspace)
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.EDITOR))
    await session.commit()
    await _seed(session, services, workspace, user)
    return user, workspace.id, expires


async def cleanup(session: AsyncSession, services: Services, now: datetime | None = None) -> int:
    """Delete expired demo workspaces (rows and files) and demo accounts. Returns workspaces deleted."""
    now = now or utcnow()
    expired = (await session.scalars(select(Workspace.id).where(Workspace.demo_expires_at <= now))).all()
    for workspace_id in expired:
        await set_tenant(session, workspace_id)
        workspace = await session.get(Workspace, workspace_id)
        if workspace is not None:
            await session.delete(workspace)
        await session.commit()
        await services.storage.delete_prefix(f"workspaces/{workspace_id}/")
    users = (await session.scalars(select(User).where(User.demo_expires_at <= now))).all()
    for user in users:
        await session.delete(user)
    await session.commit()
    if expired or users:
        log.info("demo.cleaned", workspaces=len(expired), users=len(users))
    return len(expired)
