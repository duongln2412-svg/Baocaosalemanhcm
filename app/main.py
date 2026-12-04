"""Điểm khởi chạy chính của ứng dụng FastAPI Báo cáo Kinh doanh."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.routers import api, pages

BASE_DIR = Path(__file__).resolve().parent.parent


def create_app() -> FastAPI:
    """Khởi tạo và cấu hình ứng dụng FastAPI."""
    settings = get_settings()
    app = FastAPI(
        title="Báo cáo Kinh doanh Dashboard",
        description="Web dashboard theo dõi PTTB, tỉ lệ hoàn thành, cơ cấu HCM/Tỉnh, trả trước và doanh thu từ Google Sheets.",
        version="1.0.0",
        debug=settings.app_debug,
    )

    static_dir = BASE_DIR / "static"
    if not static_dir.exists():
        static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    app.include_router(pages.router)
    app.include_router(api.router)

    @app.get("/health")
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Hệ thống gặp sự cố khi xử lý dữ liệu. Vui lòng thử bấm 'Làm mới dữ liệu' hoặc kiểm tra kết nối Google Sheets.",
                "technical": str(exc),
            },
        )

    return app


app = create_app()
