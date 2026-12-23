"""Cấu hình ứng dụng đọc từ biến môi trường (.env), không hard-code thông tin nhạy cảm."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Dict, List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Thiết lập hệ thống cho Dashboard Báo cáo Kinh doanh."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_source_mode: str = Field(default="csv_public")
    fallback_to_demo_on_error: bool = Field(default=False)

    google_spreadsheet_id: str = Field(default="1Npm4p59poXrB94NvLf3p4LuOOd6Tdr4dazDhJ8zSeFw")
    google_service_account_file: str = Field(default="./credentials/service_account.json")
    google_service_account_json: str = Field(default="")
    google_apps_script_url: str = Field(default="")
    google_apps_script_secret: str = Field(default="")

    gid_plan_summary: str = Field(default="171964806")
    gid_sales_int: str = Field(default="1845055220")
    gid_sales_fpl: str = Field(default="754259086")
    gid_province_map: str = Field(default="269859099")
    gid_cn_result: str = Field(default="495710582")
    gid_cn_plan: str = Field(default="476746333")
    gid_cnql_pttb: str = Field(default="102241602")

    branch_sheets: str = Field(
        default="SG01,SG02,SG03,SG04,SG06,SG07,SG08,SG09,SG10,SG11,SG16,TCDT"
    )
    branch_sheet_gids: str = Field(
        default='{"SG01":"104385026","SG02":"2034702169","SG03":"981258966","SG04":"1040810533","SG06":"1286128708","SG07":"1924886319","SG08":"1866910113","SG09":"1474007415","SG10":"494367593","SG11":"436929978","SG16":"1165234389","TCDT":"1153317663"}'
    )

    cache_ttl_seconds: int = Field(default=300, ge=30, le=3600)

    app_host: str = Field(default="127.0.0.1")
    app_port: int = Field(default=8000)
    app_debug: bool = Field(default=False)

    # Phân quyền Quản trị viên (Admin) cho chức năng Upload / Cập nhật dữ liệu
    admin_username: str = Field(default="admin")
    admin_password: str = Field(default="Admin@2026")
    cn2026_access_password: str = Field(default="CN2026@HCM")
    session_secret: str = Field(default="")

    # Tùy chọn lưu bộ đếm lượt xem tập trung qua Upstash Redis / Vercel KV REST API
    upstash_redis_rest_url: str = Field(default="")
    upstash_redis_rest_token: str = Field(default="")

    @property
    def branch_sheet_list(self) -> List[str]:
        """Trả về danh sách mã sheet chi nhánh đã chuẩn hóa."""
        return [item.strip().upper() for item in self.branch_sheets.split(",") if item.strip()]

    @property
    def branch_sheet_gid_map(self) -> Dict[str, str]:
        """Parse JSON ánh xạ tên sheet chi nhánh -> gid (dùng cho chế độ csv_public)."""
        if not self.branch_sheet_gids.strip():
            return {}
        try:
            raw = json.loads(self.branch_sheet_gids)
            if isinstance(raw, dict):
                return {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if str(v).strip()}
        except json.JSONDecodeError:
            return {}
        return {}


@lru_cache
def get_settings() -> Settings:
    """Trả về singleton Settings."""
    return Settings()
