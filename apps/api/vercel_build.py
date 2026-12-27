"""Vercel build step for the API (``[tool.vercel.scripts] build`` in pyproject.toml).

1. Copies ``packages/cortexbi_core`` into ``_vendor/``, because Vercel bundles only this folder.
2. On production builds, migrates the database (as MIGRATION_DATABASE_URL's owner role) before
   the new code goes live, then checks that DATABASE_URL's role can't bypass row-level
   security. A failure stops the deployment, so code never runs against an older schema.
   Preview builds skip both: they share the production database unless you give them their own.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent.parent / "packages" / "cortexbi_core" / "src" / "cortexbi_core"
VENDOR = HERE / "_vendor"
ROLE_QUERY = "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"


def vendor_core() -> None:
    if not CORE.is_dir():
        sys.exit(f"vercel_build: cortexbi_core not found at {CORE}")
    shutil.rmtree(VENDOR, ignore_errors=True)
    shutil.copytree(CORE, VENDOR / "cortexbi_core", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"vercel_build: copied cortexbi_core into {VENDOR}")


def migrate() -> None:
    if not os.environ.get("MIGRATION_DATABASE_URL"):
        sys.exit("vercel_build: set MIGRATION_DATABASE_URL (the database owner) for production builds")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(HERE / "src"), str(VENDOR)])}
    subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "-m", "alembic", "-c", str(HERE / "alembic.ini"), "upgrade", "head"],
        check=True,
        cwd=HERE,
        env=env,
    )
    print("vercel_build: database migrated")


async def check_runtime_role() -> None:
    sys.path[:0] = [str(HERE / "src"), str(VENDOR)]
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
            f"vercel_build: DATABASE_URL connects as {row.current_user!r}, which bypasses row-level "
            "security. Point it at the cortexbi_app role (docs/deploy/vercel.md)."
        )
    print(f"vercel_build: the app connects as {row.current_user!r}, which row-level security applies to")


if __name__ == "__main__":
    vendor_core()
    if os.environ.get("VERCEL_ENV") == "production":
        migrate()
        asyncio.run(check_runtime_role())
    else:
        print("vercel_build: not a production build, so no migrations")
