"""Router hiển thị giao diện web chính bằng Jinja2."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.services.auth import get_current_admin, has_cn2026_access

BASE_DIR = Path(__file__).resolve().parent.parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter(tags=["Giao diện Dashboard"])


def _compute_asset_version() -> str:
    """Tạo chuỗi phiên bản theo nội dung static/js & static/css để tự phá cache trình duyệt/CDN."""
    hasher = hashlib.md5()
    for rel in ("static/js/dashboard.js", "static/css/custom.css"):
        fpath = BASE_DIR / rel
        if fpath.exists():
            hasher.update(fpath.read_bytes())
    return hasher.hexdigest()[:10]


_ASSET_VERSION = _compute_asset_version()


@router.get("/", response_class=HTMLResponse)
def dashboard_home(request: Request) -> HTMLResponse:
    """Render trang chủ Báo cáo Kinh doanh."""
    settings = get_settings()
    admin_user = get_current_admin(request, settings=settings)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "page_title": "Báo cáo Kinh doanh — Dashboard PTTB & Doanh thu",
            "spreadsheet_id": settings.google_spreadsheet_id,
            "gid_sales_int": settings.gid_sales_int,
            "gid_sales_fpl": settings.gid_sales_fpl,
            "cache_ttl_minutes": max(1, settings.cache_ttl_seconds // 60),
            "initial_is_admin": bool(admin_user),
            "initial_admin_username": admin_user or "",
            "initial_cn2026_unlocked": has_cn2026_access(request, settings=settings),
            "asset_version": _ASSET_VERSION,
        },
    )
