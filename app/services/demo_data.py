"""Sinh bộ dữ liệu mẫu bám sát 100% cấu trúc 5 nguồn Google Sheets.

Dùng cho chế độ DATA_SOURCE_MODE=demo hoặc kiểm thử tự động khi chưa cấu hình Service Account.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Dict, List, Tuple

import pandas as pd


DEMO_BRANCHES: List[str] = [
    "SG01", "SG02", "SG03", "SG04", "SG06", "SG07",
    "SG08", "SG09", "SG10", "SG11", "SG16", "TCDT",
]

DEMO_PROVINCE_MAP: List[Tuple[str, str]] = [
    ("BDG", "Bình Dương"),
    ("DNI", "Đồng Nai"),
    ("LAN", "Long An"),
    ("VTU", "Bà Rịa - Vũng Tàu"),
    ("TNI", "Tây Ninh"),
    ("BPC", "Bình Phước"),
    ("TGG", "Tiền Giang"),
    ("CTO", "Cần Thơ"),
    ("DTP", "Đồng Tháp"),
    ("BTN", "Bình Thuận"),
    ("LDG", "Lâm Đồng"),
    ("KHA", "Khánh Hòa"),
    ("DNG", "Đà Nẵng"),
    ("HNI", "Hà Nội"),
]

INT_PACKAGES: List[Tuple[str, int, int]] = [
    ("Giga", 299000, 180000),
    ("Sky", 299000, 225000),
    ("Meta", 299000, 325000),
    ("Super150", 299000, 245000),
    ("F-Game", 350000, 275000),
    ("Lux500", 500000, 800000),
]

FPL_PACKAGES: List[Tuple[str, int, int]] = [
    ("MAX", 0, 88000),
    ("VIP", 0, 120000),
    ("SMAX+", 110000, 98000),
    ("K+ Combo", 150000, 175000),
    ("IZi", 0, 44000),
]

FIRST_NAMES = [
    "Nguyễn Văn", "Trần Thị", "Lê Hoàng", "Phạm Minh", "Huỳnh Thanh",
    "Võ Quốc", "Đặng Ngọc", "Bùi Anh", "Đỗ Hữu", "Hồ Mỹ",
    "Ngô Tuấn", "Dương Thảo", "Lý Gia", "Phan Đức", "Trương Khánh",
]
LAST_NAMES = [
    "An", "Bình", "Cường", "Dũng", "Hà", "Hải", "Huy", "Khoa", "Linh",
    "Long", "Minh", "Nam", "Ngọc", "Phúc", "Quân", "Sơn", "Thảo", "Trang", "Tú", "Việt",
]
SENIORITIES = ["< 3 tháng", "3 - 6 tháng", "6 - 12 tháng", "1 - 2 năm", "> 2 năm"]
CHANNELS = ["IBB", "D2D", "Telesales", "Online", "Điểm bán"]
SOURCES = ["Khách tự tìm", "Cộng tác viên", "Tái ký", "Giới thiệu", "Sự kiện"]
PAY_METHODS = ["Chuyển khoản", "Tiền mặt", "Ví điện tử", "Thẻ ngân hàng"]


def generate_demo_raw_tables(reference_date: date | None = None) -> Dict[str, pd.DataFrame]:
    """Tạo toàn bộ DataFrame thô (chưa qua chuẩn hóa) giống hệt dữ liệu Google Sheets."""
    rng = random.Random(202612)
    ref_day = reference_date or date.today()
    # Tạo dữ liệu trải dài 14 ngày gần nhất để các preset Hôm nay / Tuần này / Tháng này đều có số liệu đẹp
    days_span = 14
    start_day = ref_day - timedelta(days=days_span - 1)

    province_df = pd.DataFrame(
        [{"Mã CNQL": code, "Tên tỉnh": name} for code, name in DEMO_PROVINCE_MAP]
    )

    plan_rows: List[Dict[str, object]] = []
    saleman_rows: List[Dict[str, object]] = []
    saleman_roster: List[Dict[str, object]] = []

    for b_idx, branch in enumerate(DEMO_BRANCHES):
        num_pkd = 2 if branch == "TCDT" else 3
        for p_idx in range(1, num_pkd + 1):
            pkd_code = f"{branch}B{p_idx}"
            pkd_plan_int = 0
            pkd_plan_fpl = 0
            num_sales = 3 if b_idx < 6 else 2
            for s_idx in range(1, num_sales + 1):
                fn = FIRST_NAMES[(b_idx * 7 + p_idx * 3 + s_idx) % len(FIRST_NAMES)]
                ln = LAST_NAMES[(b_idx * 5 + p_idx * 2 + s_idx * 3) % len(LAST_NAMES)]
                full_name = f"{fn} {ln}"
                acc_name = f"{branch.lower()}_{p_idx}_nv{s_idx:02d}"
                emp_code = f"NV{b_idx + 1:02d}{p_idx}{s_idx:02d}"
                seniority = SENIORITIES[(b_idx + p_idx + s_idx) % len(SENIORITIES)]
                plan_int = rng.randint(12, 26)
                plan_fpl = rng.randint(8, 18)
                pkd_plan_int += plan_int
                pkd_plan_fpl += plan_fpl

                # Cột theo đúng sheet chi nhánh: Tên IBB\n(theo inside), Thâm niên, Kế hoạch INT, Kế hoạch FPL
                saleman_rows.append(
                    {
                        "Chi nhánh": branch,
                        "Phòng KD": pkd_code,
                        "Tên IBB\n(theo inside)": f"{full_name} ({acc_name})",
                        "Acc nhân viên bán": acc_name,
                        "Mã Nhân viên": emp_code,
                        "Thâm niên": seniority,
                        "Kế hoạch INT": plan_int,
                        "Kế hoạch FPL": plan_fpl,
                    }
                )
                saleman_roster.append(
                    {
                        "branch": branch,
                        "pkd": pkd_code,
                        "name": f"{full_name} ({acc_name})",
                        "acc": acc_name,
                        "emp_code": emp_code,
                        "plan_int": plan_int,
                        "plan_fpl": plan_fpl,
                    }
                )

            # Mô phỏng đúng cấu trúc gid=171964806 với kế hoạch PKD nằm ở cột G (index 6)
            plan_rows.append(
                {
                    "STT": len(plan_rows) + 1,
                    "Vùng": "Vùng 5 - HCM",
                    "Chi nhánh": branch,
                    "Phòng Kinh Doanh": pkd_code,
                    "Trưởng phòng": f"TP {pkd_code}",
                    "Nhân sự": num_sales,
                    "Kế hoạch": pkd_plan_int,
                    "Kế hoạch FPL": pkd_plan_fpl,
                }
            )

    plan_summary_df = pd.DataFrame(plan_rows)
    saleman_plan_df = pd.DataFrame(saleman_rows)

    def _build_contracts(product: str) -> pd.DataFrame:
        packages = INT_PACKAGES if product == "INT" else FPL_PACKAGES
        rows: List[Dict[str, object]] = []
        seq = 1
        for sm in saleman_roster:
            base_plan = int(sm["plan_int"] if product == "INT" else sm["plan_fpl"])
            # Dao động tỷ lệ hoàn thành từ ~55% đến ~135% để kiểm chứng đủ 3 màu progress bar
            factor = rng.uniform(0.55, 1.38)
            contract_count = max(2, int(round(base_plan * factor)))
            for _ in range(contract_count):
                created = start_day + timedelta(days=rng.randint(0, days_span - 1))
                status_roll = rng.random()
                if status_roll < 0.72:
                    status = "Bình thường"
                    online_dt = created + timedelta(days=rng.randint(0, 2))
                    if online_dt > ref_day:
                        online_dt = ref_day
                    online_str = online_dt.strftime("%d/%m/%Y") if rng.random() < 0.86 else ""
                    cancel_str = ""
                elif status_roll < 0.85:
                    status = "Chờ triển khai"
                    online_str = ""
                    cancel_str = ""
                else:
                    status = "Đã chấm dứt" if rng.random() < 0.65 else "Hủy hợp đồng"
                    online_str = ""
                    cancel_dt = min(ref_day, created + timedelta(days=rng.randint(1, 4)))
                    cancel_str = cancel_dt.strftime("%d/%m/%Y")

                # 68% bán HCM_, 32% bán tỉnh
                if rng.random() < 0.68:
                    hcm_num = rng.choice(["01", "02", "03", "04", "06", "07", "08", "09", "10", "11", "16"])
                    cnql = f"HCM_{hcm_num}"
                else:
                    cnql = rng.choice([p[0] for p in DEMO_PROVINCE_MAP])

                pkg_name, install_fee, arpu = rng.choice(packages)
                prepaid_choice = rng.choices(
                    ["", "3", "6", "12"],
                    weights=[0.30, 0.14, 0.34, 0.22],
                    k=1,
                )[0]
                prepaid_months_int = int(prepaid_choice) if prepaid_choice else 1
                bonus_months = 1 if prepaid_months_int == 6 else (2 if prepaid_months_int == 12 else 0)
                prepaid_amount = 0 if prepaid_choice == "" else arpu * prepaid_months_int
                pay_method = rng.choice(PAY_METHODS)
                contract_code = f"{product}{created.strftime('%y%m%d')}{seq:05d}"

                rows.append(
                    {
                        "STT": seq,
                        "Vùng miền": "Vùng 5 - HCM",
                        "CN Quản lý": cnql,
                        "CN Bán": sm["branch"],
                        "Phòng kinh doanh": sm["pkd"],
                        "Kênh bán": rng.choice(CHANNELS),
                        "Gói dịch vụ": pkg_name,
                        "Nguồn bán": rng.choice(SOURCES),
                        "Loại dịch vụ": product,
                        "Hợp đồng": contract_code,
                        "Thiết bị đăng ký": "Wifi 6 AX3000" if product == "INT" else "FPT Play Box 650",
                        "Thiết bị triển khai": "Wifi 6 AX3000" if online_str else "",
                        "Tình trạng": status,
                        "Tên khách hàng": f"Khách hàng {seq:04d}",
                        "Ngày tạo HĐ": created.strftime("%d/%m/%Y"),
                        "Ngày Online": online_str,
                        "Ngày hủy dịch vụ": cancel_str,
                        "Acc nhân viên bán": sm["name"],
                        "Mã Nhân viên": sm["emp_code"],
                        "Quận/Huyện": "Quận 1" if cnql.startswith("HCM_") else "TP Thủ Dầu Một",
                        "Xã/Phường": "Phường Bến Nghé",
                        "Thông số tập điểm": f"TP-{rng.randint(100, 999)}",
                        "CLBH Net Thời điểm hiện tại": "Đạt",
                        "Tiền hòa mạng": f"{install_fee:,}",
                        "Số tháng trả trước": prepaid_choice,
                        "Số tháng tặng thêm": bonus_months,
                        "Hình thức thanh toán": "Trả trước" if prepaid_choice else "Trả sau",
                        "Số tiền trả trước": f"{prepaid_amount:,}",
                        "ARPU Trả trước": arpu if prepaid_choice else 0,
                        "Khuyến mãi trả sau": "Giảm 10%" if not prepaid_choice else "",
                        "ARPU Trả sau": arpu if not prepaid_choice else 0,
                        "Số quyết định (theo saleplatform)": f"QD-{created.year}-{rng.randint(10, 99)}",
                        "Mã chính sách": f"CS{rng.randint(100, 999)}",
                        "Tên chính sách": f"Chính sách {pkg_name} T{created.month}",
                        "Nhóm chính sách": "Khách hàng mới",
                        "PTTT": pay_method,
                        "Loại chính sách": "Chuẩn",
                        "Loại dịch vụ_2": "Cá nhân",
                        "Đối tượng KH": "Hộ gia đình",
                    }
                )
                seq += 1

        # Thêm 2 dòng trùng mã HĐ để kiểm chứng bộ chuẩn hóa tự động loại bỏ dòng trùng
        if rows:
            rows.append(dict(rows[0]))
            rows.append(dict(rows[-1]))

        return pd.DataFrame(rows)

    return {
        "plan_summary": plan_summary_df,
        "saleman_plan": saleman_plan_df,
        "sales_int": _build_contracts("INT"),
        "sales_fpl": _build_contracts("FPL"),
        "province_map": province_df,
    }
