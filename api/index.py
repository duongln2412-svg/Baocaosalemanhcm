"""Entrypoint ASGI cho Vercel Serverless Function."""

from __future__ import annotations

from app.main import app

__all__ = ["app"]
