"""Định nghĩa schema đầu vào/đầu ra cho Dashboard Báo cáo Kinh doanh."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


ProductType = Literal["INT", "FPL"]
DateBasisType = Literal["created", "online"]


class FilterParams(BaseModel):
    """Tham số lọc dùng chung cho các tab."""

    branches: List[str] = Field(default_factory=list, description="Danh sách mã chi nhánh chọn lọc")
    date_from: Optional[date] = Field(default=None, description="Ngày bắt đầu lọc")
    date_to: Optional[date] = Field(default=None, description="Ngày kết thúc lọc")
    product: ProductType = Field(default="INT", description="Sản phẩm: INT hoặc FPL")
    date_basis: DateBasisType = Field(
        default="created",
        description="Cách tính PTTB: 'created' (Ngày tạo HĐ) hoặc 'online' (Ngày online)",
    )


class DataSourceStatus(BaseModel):
    """Thông tin trạng thái kết nối và cache dữ liệu."""

    mode: str
    is_demo: bool = False
    spreadsheet_id: str = ""
    last_loaded_at: Optional[datetime] = None
    cache_ttl_seconds: int = 300
    warnings: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None
    record_counts: Dict[str, int] = Field(default_factory=dict)
    staged_products: List[str] = Field(default_factory=list)


class UploadItemResult(BaseModel):
    """Kết quả upload & lọc trùng cho từng file (Data INT hoặc Data FPL)."""

    product: ProductType
    target_gid: str
    filename: str
    synced_to_sheets: bool
    storage: str
    message: str
    uploaded_rows: int = 0
    uploaded_unique: int = 0
    internal_duplicates_removed: int = 0
    updated_existing: int = 0
    newly_added: int = 0
    total_after_merge: int = 0


class UploadBatchResponse(BaseModel):
    """Phản hồi API upload cho 1 hoặc cả 2 file Data INT / Data FPL."""

    results: List[UploadItemResult]
    status: DataSourceStatus


class AdminLoginRequest(BaseModel):
    """Thông tin đăng nhập quyền Quản trị viên (Admin)."""

    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class AuthStatusResponse(BaseModel):
    """Trạng thái phân quyền hiện tại của người dùng."""

    is_admin: bool = False
    role: Literal["admin", "viewer"] = "viewer"
    username: Optional[str] = None


class Cn2026UnlockRequest(BaseModel):
    """Yêu cầu mở khóa quyền xem Tab Kết Quả CN 2026 bằng mật khẩu."""

    password: str = Field(..., min_length=1)


class Cn2026AuthResponse(BaseModel):
    """Trạng thái quyền xem Tab Kết Quả CN 2026."""

    unlocked: bool = False


class ViewHeartbeatRequest(BaseModel):
    """Tín hiệu giữ phiên đang xem trang (heartbeat) từ trình duyệt."""

    visitor_id: str = Field(..., min_length=4, max_length=128)
    is_new_visit: bool = False


class PageViewStatsResponse(BaseModel):
    """Thống kê số lượt đang xem và tổng số lượt đã xem trang."""

    active_viewers: int = Field(default=1, ge=0)
    total_views: int = Field(default=0, ge=0)
    storage: str = Field(default="local")


class KPISummary(BaseModel):
    """8 thẻ KPI tổng hợp hiển thị ở đầu trang (kèm so sánh cùng kỳ tháng trước)."""

    total_pttb: int = 0
    total_plan: int = 0
    completion_rate: float = 0.0
    online_count: int = 0
    normal_count: int = 0
    terminated_count: int = 0
    hcm_total: int = 0
    hcm_ratio: float = 0.0
    province_total: int = 0
    total_revenue: float = 0.0
    prev_total_pttb: int = 0
    pttb_mom_diff: int = 0
    pttb_mom_pct: Optional[float] = None


class ProvinceCount(BaseModel):
    """Số lượng hợp đồng theo từng tỉnh."""

    code: str
    name: str
    count: int


class DashboardMeta(BaseModel):
    """Siêu dữ liệu dùng để khởi tạo sidebar và thanh bộ lọc."""

    branches: List[str]
    min_date: Optional[str] = None
    max_date: Optional[str] = None
    default_date_from: str
    default_date_to: str
    status: DataSourceStatus


class DashboardPayload(BaseModel):
    """Dữ liệu tổng hợp trả về cho frontend."""

    product: ProductType
    date_basis: DateBasisType = "created"
    date_from: str
    date_to: str
    prev_date_from: str = ""
    prev_date_to: str = ""
    selected_branches: List[str]
    date_columns: List[str]
    prepaid_columns: List[int]
    package_columns: List[str]
    kpi: KPISummary
    pkd_tables: Dict[str, Any]
    saleman_tables: Dict[str, Any]
    charts: Dict[str, Any]
    cn2026: Dict[str, Any] = Field(default_factory=dict)
    status: DataSourceStatus
