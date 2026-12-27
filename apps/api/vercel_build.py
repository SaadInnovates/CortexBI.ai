"""Vercel build step for the API (``[tool.vercel.scripts] build`` in pyproject.toml).

1. Copies ``packages/cortexbi_core`` into ``_vendor/``, because Vercel bundles only this folder.
2. On production builds, as the database owner (MIGRATION_DATABASE_URL, else Neon's
   DATABASE_URL_UNPOOLED): creates the app's login role, or resets its password, from
   DB_APP_PASSWORD; migrates the database before the new code goes live; then checks that the
   app's role can't bypass row-level security. A failure stops the deployment, so code never
   runs against an older schema. Preview builds skip all of it: they share the production
   database unless you give them their own.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent.parent / "packages" / "cortexbi_core" / "src" / "cortexbi_core"
VENDOR = HERE / "_vendor"
ROLE_QUERY = "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
SAFE_PASSWORD = re.compile(r"[A-Za-z0-9_-]{24,}")  # goes into SQL and a URL: keep it plain
SAFE_ROLE = re.compile(r"[a-z_][a-z0-9_]*")


def _app_imports() -> None:
    if str(VENDOR) not in sys.path:
        sys.path[:0] = [str(HERE / "src"), str(VENDOR)]


def role_statements(role: str, password: str) -> list[str]:
    """Create the app's login role if it's missing and set its password. New roles get no
    superuser, BYPASSRLS, CREATEDB or CREATEROLE; check_runtime_role verifies that afterwards."""
    if not SAFE_ROLE.fullmatch(role):
        sys.exit(f"vercel_build: DB_APP_ROLE {role!r} must be lowercase letters, digits and _")
    if not SAFE_PASSWORD.fullmatch(password):
        sys.exit("vercel_build: DB_APP_PASSWORD must be 24+ letters, digits, - or _")
    return [
        f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN "
        f"CREATE ROLE {role} LOGIN; END IF; END $$",
        f"ALTER ROLE {role} WITH LOGIN PASSWORD '{password}'",
        f"DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO {role}', current_database()); END $$",
    ]


async def ensure_app_role() -> None:
    _app_imports()
    from cortexbi_api.db import make_engine  # noqa: PLC0415
    from cortexbi_api.settings import get_settings  # noqa: PLC0415

    settings = get_settings()
    if settings.db_app_password is None:
        print("vercel_build: DB_APP_PASSWORD not set, so the app's role is managed by hand")
        return
    statements = role_statements(settings.db_app_role, settings.db_app_password.get_secret_value())
    engine = make_engine(settings.migration_database_url, pool_size=1)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.exec_driver_sql(statement)
    finally:
        await engine.dispose()
    print(f"vercel_build: the app's role {settings.db_app_role!r} is ready")


def vendor_core() -> None:
    if not CORE.is_dir():
        sys.exit(f"vercel_build: cortexbi_core not found at {CORE}")
    shutil.rmtree(VENDOR, ignore_errors=True)
    shutil.copytree(CORE, VENDOR / "cortexbi_core", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"vercel_build: copied cortexbi_core into {VENDOR}")


def migrate() -> None:
    if not (os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL_UNPOOLED")):
        sys.exit(
            "vercel_build: connect Neon (DATABASE_URL_UNPOOLED) or set MIGRATION_DATABASE_URL "
            "(the database owner) for production builds"
        )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(HERE / "src"), str(VENDOR)])}
    subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "-m", "alembic", "-c", str(HERE / "alembic.ini"), "upgrade", "head"],
        check=True,
        cwd=HERE,
        env=env,
    )
    print("vercel_build: database migrated")


async def check_runtime_role() -> None:
    _app_imports()
    from sqlalchemy import text  # noqa: PLC0415

    from cortexbi_api.db import make_engine  # noqa: PLC0415
    from cortexbi_api.settings import get_settings  # noqa: PLC0415

    engine = make_engine(get_settings().database_url, pool_size=1)
    try:
        async with engine.connect() as connection:
            row = (await connection.execute(text(ROLE_QUERY))).one()
    finally:
        await engine.dispose()
    if row.rolsuper or row.rolbypassrls:
        sys.exit(
            f"vercel_build: the app connects as {row.current_user!r}, which bypasses row-level "
            "security. Set DB_APP_PASSWORD (docs/deploy/vercel.md)."
        )
    print(f"vercel_build: the app connects as {row.current_user!r}, which row-level security applies to")


if __name__ == "__main__":
    vendor_core()
    if os.environ.get("VERCEL_ENV") == "production":
        asyncio.run(ensure_app_role())
        migrate()
        asyncio.run(check_runtime_role())
    else:
        print("vercel_build: not a production build, so no migrations")
