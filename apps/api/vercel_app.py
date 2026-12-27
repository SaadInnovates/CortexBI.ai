"""Vercel entry point for the API (``[tool.vercel] entrypoint`` in pyproject.toml)."""

# ruff: noqa: I001 - vercel_bootstrap must be imported first

import vercel_bootstrap  # noqa: F401 - must run before the app is imported
from cortexbi_api.main import app

__all__ = ["app"]
