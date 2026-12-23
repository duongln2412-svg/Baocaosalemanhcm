"""REST API cung cấp dữ liệu báo cáo, làm mới cache và xuất Excel/CSV."""

from __future__ import annotations

from datetime import date
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response

from app.config import get_settings
from app.models.schemas import (
    AdminLoginRequest,
    AuthStatusResponse,
    Cn2026AuthResponse,
    Cn2026UnlockRequest,
    DashboardMeta,
    DashboardPayload,
    DateBasisType,
    PageViewStatsResponse,
    ProductType,
    UploadBatchResponse,
    UploadItemResult,
    ViewHeartbeatRequest,
)
from app.services.analytics import build_dashboard_payload, build_meta, build_status
from app.services.auth import (
    ADMIN_COOKIE_NAME,
    ADMIN_SESSION_TTL_SECONDS,
    CN2026_COOKIE_NAME,
    create_admin_session_token,
    create_cn2026_session_token,
    get_current_admin,
    has_cn2026_access,
    verify_admin_credentials,
    verify_cn2026_password,
)
from app.services.cache import TTLCache
from app.services.exporter import export_csv_bytes, export_excel_bytes
from app.services.page_views import get_page_view_tracker
from app.services.sheets_loader import GoogleSheetsLoader, LoadedDataset
from app.services.sheets_uploader import (
    clear_staged_contracts,
    get_staged_csv_bytes,
    sync_contracts_upload,
    sync_staged_to_sheets,
)

router = APIRouter(prefix="/api", tags=["Báo cáo Kinh doanh API"])

_settings = get_settings()
_loader = GoogleSheetsLoader(_settings)
_cache: TTLCache[LoadedDataset] = TTLCache(ttl_seconds=_settings.cache_ttl_seconds)
_page_views = get_page_view_tracker(_settings)


def get_dataset(force_refresh: bool = False) -> LoadedDataset:
    """Lấy bộ dữ liệu từ cache 5 phút hoặc tải lại trực tiếp từ Google Sheets."""
    return _cache.get_or_load(_loader.load, force_refresh=force_refresh)


def _parse_branches(branches: Optional[str]) -> List[str]:
    if not branches:
        return []
    return [b.strip().upper() for b in branches.split(",") if b.strip()]


@router.get("/meta", response_model=DashboardMeta)
def api_meta() -> DashboardMeta:
    """Trả về danh sách chi nhánh, khoảng ngày mặc định và trạng thái nguồn dữ liệu."""
    dataset = get_dataset(force_refresh=False)
    return build_meta(dataset, cache_ttl_seconds=_cache.ttl_seconds)


@router.get("/dashboard", response_model=DashboardPayload)
def api_dashboard(
    request: Request,
    product: ProductType = Query(default="INT", description="Sản phẩm: INT hoặc FPL"),
    date_basis: DateBasisType = Query(
        default="created",
        description="Cách tính PTTB: 'created' (Ngày tạo HĐ) hoặc 'online' (Ngày online)",
    ),
    branches: Optional[str] = Query(default=None, description="Danh sách chi nhánh ngăn cách bởi dấu phẩy"),
    date_from: Optional[date] = Query(default=None, description="Từ ngày (YYYY-MM-DD)"),
    date_to: Optional[date] = Query(default=None, description="Đến ngày (YYYY-MM-DD)"),
) -> DashboardPayload:
    """Trả về toàn bộ KPI, 4 bảng Tab Phòng KD, 5 bảng Tab Saleman và biểu đồ theo bộ lọc."""
    dataset = get_dataset(force_refresh=False)
    payload = build_dashboard_payload(
        dataset=dataset,
        product=product,
        branches=_parse_branches(branches),
        date_from=date_from,
        date_to=date_to,
        cache_ttl_seconds=_cache.ttl_seconds,
        date_basis=date_basis,
    )
    if not has_cn2026_access(request, settings=_settings):
        payload.cn2026 = {"locked": True}
    return payload


@router.post("/refresh", response_model=DashboardMeta)
def api_refresh() -> DashboardMeta:
    """Xóa cache hiện tại và tải mới ngay lập tức từ Google Sheets."""
    dataset = get_dataset(force_refresh=True)
    return build_meta(dataset, cache_ttl_seconds=_cache.ttl_seconds)


def _require_admin(request: Request) -> str:
    """Chặn các API quản trị (chỉnh sửa/upload/xuất dữ liệu) nếu chưa đăng nhập Admin."""
    username = get_current_admin(request, settings=_settings)
    if not username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản Quản trị viên (Admin) mới được phép thực hiện thao tác này.",
        )
    return username


@router.get("/export/excel")
def api_export_excel(
    request: Request,
    table: str = Query(default="all", description="Mã bảng cần xuất hoặc 'all'"),
    product: ProductType = Query(default="INT"),
    date_basis: DateBasisType = Query(default="created"),
    branches: Optional[str] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    _admin: str = Depends(_require_admin),
) -> Response:
    """Xuất file Excel (.xlsx) theo đúng bộ lọc đang áp dụng (chỉ dành cho Admin)."""
    cn_unlocked = has_cn2026_access(request, settings=_settings)
    if table.startswith("cn2026") and not cn_unlocked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vui lòng nhập mật khẩu mở khóa Tab Kết Quả CN 2026 trước khi xuất dữ liệu.",
        )
    dataset = get_dataset(force_refresh=False)
    payload = build_dashboard_payload(
        dataset=dataset,
        product=product,
        branches=_parse_branches(branches),
        date_from=date_from,
        date_to=date_to,
        cache_ttl_seconds=_cache.ttl_seconds,
        date_basis=date_basis,
    )
    if not cn_unlocked:
        payload.cn2026 = {"locked": True}
    try:
        content = export_excel_bytes(payload, table_key=table)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    filename = f"BaoCaoKinhDoanh_{product}_{table}_{payload.date_from}_{payload.date_to}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/csv")
def api_export_csv(
    request: Request,
    table: str = Query(..., description="Mã bảng cần xuất CSV (VD: pkd_table1, sm_table5)"),
    product: ProductType = Query(default="INT"),
    date_basis: DateBasisType = Query(default="created"),
    branches: Optional[str] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    _admin: str = Depends(_require_admin),
) -> Response:
    """Xuất file CSV (UTF-8 BOM) cho một bảng cụ thể (chỉ dành cho Admin)."""
    if table.startswith("cn2026") and not has_cn2026_access(request, settings=_settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vui lòng nhập mật khẩu mở khóa Tab Kết Quả CN 2026 trước khi xuất dữ liệu.",
        )
    dataset = get_dataset(force_refresh=False)
    payload = build_dashboard_payload(
        dataset=dataset,
        product=product,
        branches=_parse_branches(branches),
        date_from=date_from,
        date_to=date_to,
        cache_ttl_seconds=_cache.ttl_seconds,
        date_basis=date_basis,
    )
    try:
        content = export_csv_bytes(payload, table_key=table)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    filename = f"BaoCaoKinhDoanh_{product}_{table}_{payload.date_from}_{payload.date_to}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/auth/me", response_model=AuthStatusResponse)
def api_auth_me(request: Request) -> AuthStatusResponse:
    """Kiểm tra quyền hiện tại (admin hoặc viewer)."""
    username = get_current_admin(request, settings=_settings)
    if username:
        return AuthStatusResponse(is_admin=True, role="admin", username=username)
    return AuthStatusResponse(is_admin=False, role="viewer", username=None)


@router.post("/auth/login", response_model=AuthStatusResponse)
def api_auth_login(
    body: AdminLoginRequest,
    request: Request,
    response: Response,
) -> AuthStatusResponse:
    """Đăng nhập quyền Quản trị viên (Admin) và thiết lập HttpOnly cookie ký số."""
    if not verify_admin_credentials(_settings, body.username, body.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sai tên đăng nhập hoặc mật khẩu Quản trị viên.",
        )
    token = create_admin_session_token(_settings, body.username)
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=token,
        max_age=ADMIN_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return AuthStatusResponse(is_admin=True, role="admin", username=body.username.strip())


@router.post("/auth/logout", response_model=AuthStatusResponse)
def api_auth_logout(response: Response) -> AuthStatusResponse:
    """Đăng xuất quyền Quản trị viên, chuyển về chế độ Người xem."""
    response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/")
    return AuthStatusResponse(is_admin=False, role="viewer", username=None)


@router.get("/auth/cn2026", response_model=Cn2026AuthResponse)
def api_cn2026_status(request: Request) -> Cn2026AuthResponse:
    """Kiểm tra người dùng đã mở khóa Tab Kết Quả CN 2026 hay chưa."""
    return Cn2026AuthResponse(unlocked=has_cn2026_access(request, settings=_settings))


@router.post("/auth/cn2026/unlock", response_model=Cn2026AuthResponse)
def api_cn2026_unlock(
    body: Cn2026UnlockRequest,
    request: Request,
    response: Response,
) -> Cn2026AuthResponse:
    """Xác thực mật khẩu mở khóa Tab Kết Quả CN 2026 và cấp HttpOnly cookie."""
    if not verify_cn2026_password(_settings, body.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sai mật khẩu truy cập Tab Kết Quả CN 2026.",
        )
    token = create_cn2026_session_token(_settings)
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=CN2026_COOKIE_NAME,
        value=token,
        max_age=ADMIN_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return Cn2026AuthResponse(unlocked=True)


@router.post("/auth/cn2026/lock", response_model=Cn2026AuthResponse)
def api_cn2026_lock(response: Response) -> Cn2026AuthResponse:
    """Khóa lại quyền xem Tab Kết Quả CN 2026."""
    response.delete_cookie(key=CN2026_COOKIE_NAME, path="/")
    return Cn2026AuthResponse(unlocked=False)


@router.post("/upload", response_model=UploadBatchResponse)
async def api_upload_contracts(
    file_int: Optional[UploadFile] = File(default=None, description="File dữ liệu Data INT (.xlsx/.xls/.csv)"),
    file_fpl: Optional[UploadFile] = File(default=None, description="File dữ liệu Data FPL (.xlsx/.xls/.csv)"),
    _admin: str = Depends(_require_admin),
) -> UploadBatchResponse:
    """Upload Data INT (gid=1845055220) và/hoặc Data FPL (gid=754259086), lọc trùng giữ chi tiết mới nhất và đồng bộ."""
    uploads: List[tuple[ProductType, UploadFile]] = []
    if file_int is not None and file_int.filename:
        uploads.append(("INT", file_int))
    if file_fpl is not None and file_fpl.filename:
        uploads.append(("FPL", file_fpl))

    if not uploads:
        raise HTTPException(
            status_code=400,
            detail="Vui lòng chọn ít nhất 1 file Dữ liệu Data INT hoặc Dữ liệu Data FPL để tải lên.",
        )

    results: List[UploadItemResult] = []
    for prod, uf in uploads:
        raw_bytes = await uf.read()
        try:
            res = sync_contracts_upload(
                settings=_settings,
                product=prod,
                file_bytes=raw_bytes,
                filename=uf.filename or f"data_{prod.lower()}.xlsx",
            )
            results.append(UploadItemResult(**res))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"[Data {prod}] {exc}") from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"[Data {prod}] Lỗi khi xử lý upload & đồng bộ: {exc}",
            ) from exc

    # Xóa cache và tải lại dữ liệu mới nhất ngay lập tức
    dataset = get_dataset(force_refresh=True)
    return UploadBatchResponse(
        results=results,
        status=build_status(dataset, cache_ttl_seconds=_cache.ttl_seconds),
    )


@router.get("/upload/staged/{product}/download")
def api_download_staged(
    product: ProductType,
    _admin: str = Depends(_require_admin),
) -> Response:
    """Tải file CSV (UTF-8 BOM) đã gộp và lọc trùng của Data INT hoặc Data FPL."""
    content = get_staged_csv_bytes(product)
    if content is None:
        raise HTTPException(
            status_code=404,
            detail=f"Hiện không có file dữ liệu tạm đã lọc trùng cho Data {product}.",
        )
    gid = _settings.gid_sales_int if product == "INT" else _settings.gid_sales_fpl
    filename = f"Data_{product}_gid_{gid}_DaLocTrung.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/upload/staged/{product}", response_model=DashboardMeta)
def api_clear_staged(
    product: ProductType,
    _admin: str = Depends(_require_admin),
) -> DashboardMeta:
    """Xóa bản dữ liệu upload tạm local của Data INT hoặc Data FPL và tải lại từ Google Sheets."""
    clear_staged_contracts(product)
    dataset = get_dataset(force_refresh=True)
    return build_meta(dataset, cache_ttl_seconds=_cache.ttl_seconds)


@router.post("/upload/staged/{product}/sync", response_model=UploadBatchResponse)
def api_sync_staged_to_sheets(
    product: ProductType,
    _admin: str = Depends(_require_admin),
) -> UploadBatchResponse:
    """Đẩy ngay bản dữ liệu đã lọc trùng (staged CSV) lên Google Sheets (gid INT / FPL)."""
    try:
        res = sync_staged_to_sheets(settings=_settings, product=product)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"[Data {product}] Lỗi khi đồng bộ bản lọc trùng lên Google Sheets: {exc}",
        ) from exc

    dataset = get_dataset(force_refresh=True)
    return UploadBatchResponse(
        results=[UploadItemResult(**res)],
        status=build_status(dataset, cache_ttl_seconds=_cache.ttl_seconds),
    )


@router.get("/stats/views", response_model=PageViewStatsResponse)
def api_get_page_views() -> PageViewStatsResponse:
    """Lấy số lượt đang xem và tổng số lượt đã xem trang hiện tại."""
    stats = _page_views.get_stats()
    return PageViewStatsResponse(**stats)


@router.post("/stats/heartbeat", response_model=PageViewStatsResponse)
def api_heartbeat_page_views(body: ViewHeartbeatRequest) -> PageViewStatsResponse:
    """Ghi nhận phiên đang xem trang (heartbeat) và tăng tổng lượt xem nếu mở trang mới."""
    stats = _page_views.record_heartbeat(
        visitor_id=body.visitor_id,
        is_new_visit=body.is_new_visit,
    )
    return PageViewStatsResponse(**stats)


@router.post("/stats/leave", response_model=PageViewStatsResponse)
async def api_leave_page_views(request: Request) -> PageViewStatsResponse:
    """Gỡ phiên khỏi danh sách đang xem khi đóng tab/rời trang (hỗ trợ navigator.sendBeacon)."""
    visitor_id = ""
    try:
        raw_body = await request.body()
        if raw_body:
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                visitor_id = str(parsed.get("visitor_id") or "").strip()
    except Exception:
        visitor_id = ""
    stats = _page_views.record_leave(visitor_id=visitor_id)
    return PageViewStatsResponse(**stats)
