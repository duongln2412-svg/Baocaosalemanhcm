"""Router hiển thị giao diện web chính bằng Jinja2."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.services.auth import get_current_admin
from app.services.page_views import get_page_view_tracker

BASE_DIR = Path(__file__).resolve().parent.parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter(tags=["Giao diện Dashboard"])


@router.get("/", response_class=HTMLResponse)
def dashboard_home(request: Request) -> HTMLResponse:
    """Render trang chủ Báo cáo Kinh doanh."""
    settings = get_settings()
    admin_user = get_current_admin(request, settings=settings)
    view_stats = get_page_view_tracker(settings).get_stats()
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
            "initial_active_viewers": max(1, int(view_stats.get("active_viewers", 0))),
            "initial_total_views": max(1, int(view_stats.get("total_views", 0))),
        },
    )
