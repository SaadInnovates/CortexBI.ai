"""Row-level security, tested directly against Postgres as the application role.

These do not go through the API: they prove that even a buggy query (a
forgotten ``WHERE workspace_id = ...``) cannot read or write another tenant's
rows, because the database itself refuses.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from cortexbi_api.db import set_tenant
from cortexbi_api.models import Dataset, Membership, Role, User, Workspace
from cortexbi_api.services import Services

pytestmark = pytest.mark.integration


async def _tenant(services: Services, email: str) -> uuid.UUID:
    async with services.sessions() as session:
        user = User(email=email, name=email, password_hash="not-a-real-hash")  # noqa: S106 - never verified
        workspace = Workspace(name=email, slug=email.replace("@", "-"))
        session.add_all([user, workspace])
        await session.flush()
        session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
        await session.commit()
        await set_tenant(session, workspace.id)
        session.add(Dataset(workspace_id=workspace.id, name=f"{email} data"))
        await session.commit()
        return workspace.id


async def test_unscoped_queries_see_nothing(services: Services) -> None:
    await _tenant(services, "a@rls.test")
    async with services.sessions() as session:
        # A query with no tenant set and no WHERE clause: RLS returns zero rows.
        assert await session.scalar(select(func.count()).select_from(Dataset)) == 0


async def test_tenant_sees_only_its_rows_even_without_where(services: Services) -> None:
    ws_a = await _tenant(services, "a@rls.test")
    ws_b = await _tenant(services, "b@rls.test")
    async with services.sessions() as session:
        await set_tenant(session, ws_a)
        names = (await session.scalars(select(Dataset.name))).all()
        assert names == ["a@rls.test data"]

        # Tenant survives commits within the same session (re-applied per transaction).
        await session.commit()
        assert (await session.scalars(select(Dataset.workspace_id))).all() == [ws_a]

        # Writing into another tenant is rejected by the policy's WITH CHECK.
        session.add(Dataset(workspace_id=ws_b, name="smuggled"))
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.commit()


async def test_app_role_cannot_bypass_or_tamper(services: Services) -> None:
    async with services.sessions() as session:
        role = await session.scalar(
            text("SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user")
        )
        assert role is False
        with pytest.raises(DBAPIError):
            await session.execute(text("DELETE FROM audit_log"))
