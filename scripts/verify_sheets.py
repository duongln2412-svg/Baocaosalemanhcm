"""Script Bước 1: Kiểm tra kết nối Google Sheets, chuẩn hóa dữ liệu và in bảng kiểm tra.

Chạy từ thư mục gốc dự án:
    python scripts/verify_sheets.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings
from app.services.analytics import build_dashboard_payload
from app.services.sheets_loader import GoogleSheetsLoader


def main() -> None:
    settings = get_settings()
    print("=" * 72)
    print("KIỂM TRA KẾT NỐI & CHUẨN HÓA DỮ LIỆU GOOGLE SHEETS")
    print("=" * 72)
    print(f"- Chế độ nguồn dữ liệu (DATA_SOURCE_MODE): {settings.data_source_mode}")
    print(f"- Spreadsheet ID: {settings.google_spreadsheet_id}")

    loader = GoogleSheetsLoader(settings)
    dataset = loader.load()

    if dataset.error_message:
        print(f"\n[LỖI KẾT NỐI] {dataset.error_message}")
    if dataset.warnings:
        print("\n[CẢNH BÁO]")
        for warn in dataset.warnings:
            print(f"  * {warn}")

    print("\n[THỐNG KÊ BẢN GHI SAU CHUẨN HÓA]")
    print(f"  - Tổng hợp kế hoạch PKD : {len(dataset.plan_summary)} dòng")
    print(f"  - Kế hoạch Saleman      : {len(dataset.saleman_plan)} nhân viên")
    print(f"  - Hợp đồng INT          : {len(dataset.sales_int)} hợp đồng")
    print(f"  - Hợp đồng FPL          : {len(dataset.sales_fpl)} hợp đồng")
    print(f"  - Bảng mã tỉnh          : {len(dataset.province_map)} tỉnh/thành")

    payload = build_dashboard_payload(dataset, product="INT")
    kpi = payload.kpi
    print("\n[BẢNG KIỂM TRA KPI TỔNG HỢP - SẢN PHẨM INT]")
    print(f"  - Khoảng ngày     : {payload.date_from} -> {payload.date_to}")
    print(f"  - Tổng PTTB       : {kpi.total_pttb:,}")
    print(f"  - Tổng Kế hoạch   : {kpi.total_plan:,}")
    print(f"  - Tỉ lệ hoàn thành: {kpi.completion_rate:.1f}% (HĐ bình thường / Kế hoạch)")
    print(f"  - HĐ đã online    : {kpi.online_count:,}")
    print(f"  - HĐ bình thường  : {kpi.normal_count:,}")
    print(f"  - HĐ đã chấm dứt  : {kpi.terminated_count:,}")
    print(f"  - Bán khu vực HCM : {kpi.hcm_total:,} ({kpi.hcm_ratio:.1f}%)")
    print(f"  - Bán tỉnh        : {kpi.province_total:,}")
    print(f"  - Tổng doanh thu  : {kpi.total_revenue:,.0f} VNĐ")

    print("\n[5 DÒNG ĐẦU BẢNG TỔNG HỢP PHÒNG KD (TABLE 1)]")
    for row in payload.pkd_tables["table1"]["rows"][:5]:
        print(
            f"  {row['branch_code']:<5} | {row['pkd_code']:<8} | KH={row['plan']:<4} "
            f"| PTTB={row['total_pttb']:<4} | BT={row['normal_count']:<4} "
            f"| HT={row['completion_rate']:>5.1f}%"
        )
    print("=" * 72)


if __name__ == "__main__":
    main()
