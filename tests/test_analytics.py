"""Kiểm thử đơn vị cho các quy tắc nghiệp vụ cốt lõi của Dashboard Báo cáo Kinh doanh."""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import openpyxl
import pandas as pd
from fastapi.testclient import TestClient

from app.config import Settings
from app.services.analytics import build_dashboard_payload
from app.services.exporter import export_csv_bytes, export_excel_bytes
from app.services.sheets_loader import (
    GoogleSheetsLoader,
    LoadedDataset,
    normalize_contracts_df,
    normalize_plan_summary,
    normalize_province_map,
    normalize_saleman_plan,
    parse_branch_and_pkd,
    parse_vietnamese_number,
    parse_vnd_amount,
    rows_to_dataframe,
)
from app.services.sheets_uploader import (
    merge_and_deduplicate_contracts,
    parse_uploaded_file,
)


def test_parse_branch_and_pkd() -> None:
    assert parse_branch_and_pkd("SG01B1") == ("SG01", "SG01B1", 1)
    assert parse_branch_and_pkd(" sg02b2 ") == ("SG02", "SG02B2", 2)
    assert parse_branch_and_pkd("TCDTB1") == ("TCDT", "TCDTB1", 1)
    assert parse_branch_and_pkd("TCĐTB1") == ("TCDT", "TCDTB1", 1)
    assert parse_branch_and_pkd("", "sg16") == ("SG16", "SG16B0", None)


def test_parse_vietnamese_number() -> None:
    assert parse_vietnamese_number("1,250,000") == 1250000.0
    assert parse_vietnamese_number("1.250.000 VNĐ") == 1250000.0
    assert parse_vietnamese_number("") == 0.0
    assert parse_vietnamese_number(None) == 0.0
    # Đơn vị nghìn đồng từ Google Sheets (300 -> 300.000đ, 299 -> 299.000đ) nhưng giữ nguyên 1.000.000đ
    assert parse_vnd_amount("300") == 300000.0
    assert parse_vnd_amount("299") == 299000.0
    assert parse_vnd_amount("612") == 612000.0
    assert parse_vnd_amount("1,000,000") == 1000000.0
    assert parse_vnd_amount("300.000") == 300000.0
    assert parse_vnd_amount("") == 0.0


def test_business_rules_end_to_end() -> None:
    """Kiểm chứng toàn bộ quy tắc: PTTB, tình trạng, tỉ lệ hoàn thành, HCM/tỉnh, trả trước, doanh thu, khử trùng."""
    warnings: list[str] = []

    raw_contracts = pd.DataFrame(
        [
            {
                "CN Quản lý": "HCM_01",
                "CN Bán": "SG01",
                "Phòng kinh doanh": "SG01B1",
                "Gói dịch vụ": "Giga",
                "Hợp đồng": "HD001",
                "Tình trạng": "Bình thường",
                "Ngày tạo HĐ": "01/12/2026",
                "Ngày Online": "02/12/2026",
                "Ngày hủy dịch vụ": "",
                "Acc nhân viên bán": "Nguyễn Văn A",
                "Mã Nhân viên": "NV01",
                "Tiền hòa mạng": "299,000",
                "Số tháng trả trước": "6",
                "Số tiền trả trước": "1,080,000",
            },
            {
                # Dòng trùng mã HĐ HD001 -> phải bị loại bỏ
                "CN Quản lý": "HCM_01",
                "CN Bán": "SG01",
                "Phòng kinh doanh": "SG01B1",
                "Gói dịch vụ": "Giga",
                "Hợp đồng": "HD001",
                "Tình trạng": "Bình thường",
                "Ngày tạo HĐ": "01/12/2026",
                "Ngày Online": "02/12/2026",
                "Ngày hủy dịch vụ": "",
                "Acc nhân viên bán": "Nguyễn Văn A",
                "Mã Nhân viên": "NV01",
                "Tiền hòa mạng": "299,000",
                "Số tháng trả trước": "6",
                "Số tiền trả trước": "1,080,000",
            },
            {
                # Bán tỉnh, ô số tháng trả trước trống -> quy đổi 1 tháng (trả sau), tình trạng chấm dứt
                "CN Quản lý": "BDG",
                "CN Bán": "SG01",
                "Phòng kinh doanh": "SG01B1",
                "Gói dịch vụ": "Sky",
                "Hợp đồng": "HD002",
                "Tình trạng": "Đã chấm dứt",
                "Ngày tạo HĐ": "02/12/2026",
                "Ngày Online": "",
                "Ngày hủy dịch vụ": "03/12/2026",
                "Acc nhân viên bán": "Nguyễn Văn A",
                "Mã Nhân viên": "NV01",
                "Tiền hòa mạng": "300,000",
                "Số tháng trả trước": "",
                "Số tiền trả trước": "0",
            },
        ]
    )

    plan_summary = normalize_plan_summary(
        pd.DataFrame([{"Chi nhánh": "SG01", "Phòng Kinh Doanh": "SG01B1", "Kế hoạch INT": 2, "Kế hoạch FPL": 1}])
    )
    saleman_plan = normalize_saleman_plan(
        pd.DataFrame(
            [
                {
                    "Chi nhánh": "SG01",
                    "Phòng KD": "SG01B1",
                    "Tên IBB theo inside": "Nguyễn Văn A",
                    "Thâm niên": "1 năm",
                    "Kế hoạch INT": 2,
                    "Kế hoạch FPL": 1,
                }
            ]
        )
    )
    province_map = normalize_province_map(pd.DataFrame([{"Mã CNQL": "BDG", "Tên tỉnh": "Bình Dương"}]))
    contracts_df = normalize_contracts_df(raw_contracts, "INT", warnings)

    assert len(contracts_df) == 2  # Đã loại bỏ 1 dòng trùng HD001

    dataset = LoadedDataset(
        plan_summary=plan_summary,
        saleman_plan=saleman_plan,
        sales_int=contracts_df,
        sales_fpl=contracts_df.iloc[0:0],
        province_map=province_map,
        mode="test",
    )

    payload = build_dashboard_payload(
        dataset=dataset,
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 3),
    )

    # Kiểm tra KPI
    assert payload.kpi.total_pttb == 2
    assert payload.kpi.total_plan == 2
    assert payload.kpi.normal_count == 1
    assert payload.kpi.online_count == 1
    assert payload.kpi.terminated_count == 1
    # Tỉ lệ hoàn thành = HĐ bình thường (1) / Kế hoạch (2) = 50.0%
    assert payload.kpi.completion_rate == 50.0
    assert payload.kpi.hcm_total == 1
    assert payload.kpi.province_total == 1
    assert payload.kpi.total_revenue == 1679000.0

    # Kiểm tra quy đổi tỉnh ở Table 2 PKD
    pkd_t2 = payload.pkd_tables["table2"]["rows"][0]
    assert pkd_t2["top_province"]["name"] == "Bình Dương"
    assert pkd_t2["top_province"]["count"] == 1

    # Kiểm tra trả trước / trả sau (ô trống = 1 tháng)
    pkd_t3 = payload.pkd_tables["table3"]["rows"][0]
    assert pkd_t3["months"]["1"] == 1
    assert pkd_t3["months"]["6"] == 1
    assert pkd_t3["prepaid_pct"] == 50.0
    assert pkd_t3["postpaid_pct"] == 50.0

    # Kiểm tra xuất Excel và CSV không lỗi
    xlsx_bytes = export_excel_bytes(payload, table_key="all")
    assert len(xlsx_bytes) > 1000
    csv_bytes = export_csv_bytes(payload, table_key="sm_table5")
    assert "Giga" in csv_bytes.decode("utf-8")


def test_demo_loader_and_export() -> None:
    settings = Settings(data_source_mode="demo")
    dataset = GoogleSheetsLoader(settings).load()
    payload = build_dashboard_payload(dataset, product="INT")
    assert payload.kpi.total_pttb > 0
    assert len(payload.pkd_tables["table1"]["rows"]) > 0
    assert len(payload.saleman_tables["table5"]["rows"]) > 0


def test_gid_171964806_col_g_and_ten_ibb_multiline_header() -> None:
    """Kiểm tra lấy kế hoạch PKD từ cột G (index 6) của gid=171964806 và cột 'Tên IBB\\n(theo inside)'."""
    raw_sheet_rows = [
        ["BẢNG TỔNG HỢP KẾ HOẠCH THÁNG 12", "", "", "", "", "", "", ""],
        ["STT", "Vùng", "Chi nhánh", "Phòng Kinh Doanh", "Trưởng phòng", "Nhân sự", "Chỉ tiêu tháng", "Ghi chú"],
        ["1", "V5", "SG01", "SG01B1", "Anh A", "5", "85", ""],
        ["2", "V5", "", "SG01B2", "Chị B", "4", "70", ""],
        ["", "", "Tổng SG01", "", "", "9", "155", ""],
        ["", "", "SG02", "", "", "6", "100", "Dòng tổng CN không có PKD"],
        ["3", "V5", "SG02", "SG02B1", "Anh C", "6", "100", ""],
    ]
    raw_df = rows_to_dataframe(raw_sheet_rows)
    plan_df = normalize_plan_summary(raw_df)

    plan_map = {(r["branch_code"], r["pkd_code"]): int(r["plan_int"]) for _, r in plan_df.iterrows()}
    assert plan_map == {
        ("SG01", "SG01B1"): 85,
        ("SG01", "SG01B2"): 70,
        ("SG02", "SG02B1"): 100,
    }

    # Kiểm tra header có xuống dòng 'Tên IBB\n(theo inside)' và khớp với Acc nhân viên bán
    saleman_raw = rows_to_dataframe(
        [
            ["BÁO CÁO NHÂN SỰ SG01", "", "", "", ""],
            ["Phòng KD", "Tên IBB\n(theo inside)", "Thâm niên", "Kế hoạch INT", "Kế hoạch FPL"],
            ["B1", "Trần Minh Tuấn (tuan_tm1)", "2 năm", "25", "10"],
        ]
    )
    sm_plan = normalize_saleman_plan(saleman_raw, default_branch="SG01")
    assert len(sm_plan) == 1
    assert sm_plan.iloc[0]["branch_code"] == "SG01"
    assert sm_plan.iloc[0]["pkd_code"] == "SG01B1"
    assert sm_plan.iloc[0]["saleman_name"] == "Trần Minh Tuấn (tuan_tm1)"
    assert sm_plan.iloc[0]["plan_int"] == 25
    assert sm_plan.iloc[0]["plan_fpl"] == 10

    contracts = normalize_contracts_df(
        pd.DataFrame(
            [
                {
                    "CN Quản lý": "HCM_01",
                    "CN Bán": "SG01",
                    "Phòng kinh doanh": "SG01B1",
                    "Gói dịch vụ": "Giga",
                    "Hợp đồng": "HD9001",
                    "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "02/12/2026",
                    "Ngày Online": "02/12/2026",
                    "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "tuan_tm1",
                    "Mã Nhân viên": "",
                    "Tiền hòa mạng": "299000",
                    "Số tháng trả trước": "6",
                    "Số tiền trả trước": "1080000",
                }
            ]
        ),
        "INT",
        [],
    )
    payload = build_dashboard_payload(
        LoadedDataset(
            plan_summary=plan_df,
            saleman_plan=sm_plan,
            sales_int=contracts,
            sales_fpl=contracts.iloc[0:0],
            province_map={},
            mode="test",
        ),
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 3),
    )
    sm_rows = payload.saleman_tables["table1"]["rows"]
    assert len(sm_rows) == 1
    assert sm_rows[0]["saleman_name"] == "Trần Minh Tuấn (tuan_tm1)"
    assert sm_rows[0]["total_pttb"] == 1
    assert sm_rows[0]["plan"] == 25


def test_real_sheet_two_row_header_mdy_dates_and_hcm_branch_mapping() -> None:
    """Kiểm tra header 2 dòng (gid=171964806), ngày M/D/YYYY, và quy đổi HCM_01 + Phòng kinh doanh 4 -> SG01B4."""
    plan_rows = [
        ["Chi nhánh", "Phòng Kinh Doanh", "Nhân sự", "", "", "", "Kế hoạch Tháng 12", ""],
        ["", "", "13+", "7-12", "Dưới = 6T", "Tổng nhân sự", "Kế hoạch INT", "Kế hoạch FPL"],
        ["SG01", "SG01B4", "5", "0", "1", "6", "327", "178"],
        ["", "Tổng", "5", "0", "1", "6", "327", "178"],
        ["TCDT", "TCDTB1", "9", "1", "4", "14", "890", "623"],
        ["Tổng Cộng", "", "14", "1", "5", "20", "1217", "801"],
    ]
    plan_df = normalize_plan_summary(rows_to_dataframe(plan_rows))
    assert len(plan_df) == 2
    assert int(plan_df.loc[plan_df["pkd_code"] == "SG01B4", "plan_int"].iloc[0]) == 327
    assert int(plan_df.loc[plan_df["pkd_code"] == "TCDTB1", "plan_fpl"].iloc[0]) == 623

    # Bảng mã tỉnh không có tiêu đề dòng đầu (như gid=269859099)
    prov_df = rows_to_dataframe([["AGA", "An Giang"], ["BDA", "Bình Dương"]])
    prov_map = normalize_province_map(prov_df)
    assert prov_map["AGA"] == "An Giang"
    assert prov_map["BDA"] == "Bình Dương"

    # Hợp đồng ngày M/D/YYYY + CN Bán dạng HCM_01 / HCM_TCDT + Phòng kinh doanh dạng chữ
    contracts = normalize_contracts_df(
        pd.DataFrame(
            [
                {
                    "CN Quản lý": "BDG",
                    "CN Bán": "HCM_01",
                    "Phòng kinh doanh": "Phòng kinh doanh 4",
                    "Gói dịch vụ": "Giga",
                    "Hợp đồng": "BDABK5382",
                    "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/1/2026",
                    "Ngày Online": "12/2/2026",
                    "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "HCM.Nhungpy",
                    "Mã Nhân viên": "1001",
                    "Tiền hòa mạng": "300.000",
                    "Số tháng trả trước": "",
                    "Số tiền trả trước": "",
                },
                {
                    "CN Quản lý": "HCM_01",
                    "CN Bán": "HCM_TCDT",
                    "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Sky",
                    "Hợp đồng": "SGAFZ5919",
                    "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/2/2026",
                    "Ngày Online": "12/3/2026",
                    "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "HCM.Loctp5",
                    "Mã Nhân viên": "1002",
                    "Tiền hòa mạng": "300.000",
                    "Số tháng trả trước": "6",
                    "Số tiền trả trước": "1.080.000",
                },
            ]
        ),
        "INT",
        [],
    )
    assert set(contracts["branch_code"]) == {"SG01", "TCDT"}
    assert set(contracts["pkd_code"]) == {"SG01B4", "TCDTB1"}
    assert contracts["created_dt"].dt.strftime("%Y-%m-%d").tolist() == ["2026-12-01", "2026-12-02"]

    payload = build_dashboard_payload(
        LoadedDataset(
            plan_summary=plan_df,
            saleman_plan=normalize_saleman_plan(pd.DataFrame()),
            sales_int=contracts,
            sales_fpl=contracts.iloc[0:0],
            province_map=prov_map,
            mode="test",
        ),
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 3),
    )
    assert payload.kpi.total_pttb == 2
    assert payload.kpi.total_plan == 1217
    assert payload.pkd_tables["table2"]["totals"]["top_province"]["name"] == "Bình Dương"


def test_ecom_bo_and_special_rooms_routing_and_subtotals() -> None:
    """Kiểm tra tách 'Ecom + Dịch thuật + Prepaid' thành 5 phòng: DVKH, Kỹ Thuật, Đội Ecom, Prepaid, KXD."""
    plan_df = normalize_plan_summary(
        pd.DataFrame(
            [
                {"Chi nhánh": "SG01", "Phòng Kinh Doanh": "SG01B1", "Kế hoạch INT": 10, "Kế hoạch FPL": 5},
                {"Chi nhánh": "SG01", "Phòng Kinh Doanh": "Ecom + Dịch thuật + Prepaid", "Kế hoạch INT": 20, "Kế hoạch FPL": 0},
                {"Chi nhánh": "SG08", "Phòng Kinh Doanh": "Ecom + Dịch thuật + Prepaid", "Kế hoạch INT": 15, "Kế hoạch FPL": 0},
            ]
        )
    )
    contracts = normalize_contracts_df(
        pd.DataFrame(
            [
                # Phòng kỹ thuật thuộc SG01 -> Phòng Kỹ Thuật của SG01
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kỹ thuật",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "HD_KT1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/1/2026", "Ngày Online": "12/1/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_kt", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                # Phòng CUS, Quay giao dich, Văn phòng thuộc SG01 -> Phòng DVKH của SG01 (3 HĐ)
                {
                    "CN Quản lý": "BDG", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng CUS",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "HD_CUS1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/1/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_cus", "Mã Nhân viên": "2",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "6", "Số tiền trả trước": "1.080.000",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Quay giao dich",
                    "Gói dịch vụ": "Sky", "Hợp đồng": "HD_GD1", "Tình trạng": "Đã chấm dứt hợp đồng",
                    "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "12/2/2026",
                    "Acc nhân viên bán": "nv_gd", "Mã Nhân viên": "3",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Văn phòng",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "HD_VP1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_vp", "Mã Nhân viên": "3b",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                # HCM_ECOM có CN Quản lý = HCM_01 -> Đội Ecom của SG01
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_ECOM", "Phòng kinh doanh": "Phòng kinh doanh 2",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "HD_ECOM1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "12/2/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_ecom", "Mã Nhân viên": "4",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                # HNI_ECOM có CN Quản lý = HCM_08 -> Đội Ecom của SG08
                {
                    "CN Quản lý": "HCM_08", "CN Bán": "HNI_ECOM", "Phòng kinh doanh": "Phòng nghiệp vụ",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "HD_HNI1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/1/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_hni", "Mã Nhân viên": "5",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                # CN Bán = HCM, CN Quản lý = HCM_TCDT -> Prepaid của TCDT
                {
                    "CN Quản lý": "HCM_TCDT", "CN Bán": "HCM", "Phòng kinh doanh": "",
                    "Gói dịch vụ": "Sky", "Hợp đồng": "HD_PRE1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_pre", "Mã Nhân viên": "6",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
                # Không xác định được cả CN Bán và Phòng KD, CN Quản lý = HCM_08 -> Phòng KXD của SG08
                {
                    "CN Quản lý": "HCM_08", "CN Bán": "", "Phòng kinh doanh": "",
                    "Gói dịch vụ": "Meta", "Hợp đồng": "HD_KXD1", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "nv_kxd", "Mã Nhân viên": "7",
                    "Tiền hòa mạng": "300.000", "Số tháng trả trước": "", "Số tiền trả trước": "",
                },
            ]
        ),
        "INT",
        [],
    )

    assert set(contracts["branch_code"]) == {"SG01", "SG08", "TCDT"}
    assert set(contracts["pkd_code"]) == {"Phòng DVKH", "Phòng Kỹ Thuật", "Đội Ecom", "Prepaid", "Phòng KXD"}

    payload = build_dashboard_payload(
        LoadedDataset(
            plan_summary=plan_df,
            saleman_plan=normalize_saleman_plan(pd.DataFrame()),
            sales_int=contracts,
            sales_fpl=contracts.iloc[0:0],
            province_map={"BDG": "Bình Dương"},
            mode="test",
        ),
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 3),
    )

    t1_rows = {(r["branch_code"], r["pkd_code"]): r for r in payload.pkd_tables["table1"]["rows"]}
    assert ("SG01", "Ecom + Dịch thuật + Prepaid") not in t1_rows
    assert t1_rows[("SG01", "Phòng Kỹ Thuật")]["total_pttb"] == 1
    assert t1_rows[("SG01", "Phòng DVKH")]["total_pttb"] == 3
    assert t1_rows[("SG01", "Đội Ecom")]["total_pttb"] == 1
    assert t1_rows[("SG08", "Đội Ecom")]["total_pttb"] == 1
    assert t1_rows[("SG08", "Phòng KXD")]["total_pttb"] == 1
    assert t1_rows[("TCDT", "Prepaid")]["total_pttb"] == 1

    # 5 phòng tách không hiển thị kế hoạch / tỉ lệ hoàn thành kế hoạch
    for k in [
        ("SG01", "Phòng Kỹ Thuật"),
        ("SG01", "Phòng DVKH"),
        ("SG01", "Đội Ecom"),
        ("SG08", "Đội Ecom"),
        ("SG08", "Phòng KXD"),
        ("TCDT", "Prepaid"),
    ]:
        assert t1_rows[k]["plan"] is None
        assert t1_rows[k]["completion_rate"] is None

    # Kế hoạch gom chung của SG01 (20) & SG08 (15) vẫn được giữ trong tổng chi nhánh & tổng toàn hệ thống
    assert payload.pkd_tables["table1"]["branch_subtotals"]["SG01"]["plan"] == 30
    assert payload.pkd_tables["table1"]["branch_subtotals"]["SG08"]["plan"] == 15
    assert payload.kpi.total_plan == 45

    for t_key in ("table1", "table2", "table3", "table4"):
        assert "SG01" in payload.pkd_tables[t_key]["branch_subtotals"]
        assert "SG08" in payload.pkd_tables[t_key]["branch_subtotals"]
        assert "TCDT" in payload.pkd_tables[t_key]["branch_subtotals"]

    assert payload.charts["contract_status_pie"]["values"] == [2, 7, 1]

    # Tab Saleman (bảng 1..5) loại bỏ toàn bộ saleman thuộc 5 phòng đã tách
    for sm_key in ("table1", "table2", "table3", "table4", "table5"):
        assert all(
            r["pkd_code"] not in {"Phòng DVKH", "Phòng Kỹ Thuật", "Đội Ecom", "Prepaid", "Phòng KXD", "Ecom + Dịch thuật + Prepaid"}
            for r in payload.saleman_tables[sm_key]["rows"]
        )
        assert payload.saleman_tables[sm_key]["totals"]["total_pttb"] == 0


def test_upload_deduplicate_keep_latest_and_api(tmp_path: Path, monkeypatch) -> None:
    """Kiểm tra upload Excel/CSV, lọc trùng giữ chi tiết mới nhất và endpoint POST /api/upload."""
    # 1. Kiểm tra merge_and_deduplicate_contracts giữ bản mới nhất cả nội bộ file lẫn ghi đè sheet cũ
    existing_df = pd.DataFrame(
        [
            {
                "STT": "1",
                "CN Quản lý": "HCM_01",
                "CN Bán": "HCM_01",
                "Phòng kinh doanh": "Phòng kinh doanh 1",
                "Loại dịch vụ": "INT",
                "Hợp đồng": "SGA0001",
                "Tình trạng": "Chờ triển khai",
                "Ngày tạo HĐ": "12/1/2026",
                "Ngày Online": "",
                "Ngày hủy dịch vụ": "",
                "Tiền hòa mạng": "300.000",
                "Loại dịch vụ_2": "Cá nhân",
            },
            {
                "STT": "2",
                "CN Quản lý": "HCM_02",
                "CN Bán": "HCM_02",
                "Phòng kinh doanh": "Phòng kinh doanh 2",
                "Loại dịch vụ": "INT",
                "Hợp đồng": "SGA0002",
                "Tình trạng": "Bình thường",
                "Ngày tạo HĐ": "12/1/2026",
                "Ngày Online": "12/1/2026",
                "Ngày hủy dịch vụ": "",
                "Tiền hòa mạng": "300.000",
                "Loại dịch vụ_2": "Doanh nghiệp",
            },
        ]
    )

    # Tạo file Excel (.xlsx) upload gồm:
    # - SGA0001 xuất hiện 2 lần (lần 1 cũ hơn, lần 2 mới hơn có Ngày Online = 12/3/2026) -> phải giữ lần 2 và ghi đè sheet cũ
    # - SGA0003 là hợp đồng mới hoàn toàn
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(
        [
            "STT", "CN Quản lý", "CN Bán", "Phòng kinh doanh", "Loại dịch vụ",
            "Hợp đồng", "Tình trạng", "Ngày tạo HĐ", "Ngày Online", "Ngày hủy dịch vụ",
            "Tiền hòa mạng", "Loại dịch vụ",
        ]
    )
    ws.append(["1", "HCM_01", "HCM_01", "Phòng kinh doanh 1", "INT", "SGA0001", "Bình thường", date(2026, 12, 1), date(2026, 12, 2), "", 300000, "Cá nhân"])
    ws.append(["2", "HCM_01", "HCM_01", "Phòng kinh doanh 1", "INT", "sga0001", "Bình thường", date(2026, 12, 1), date(2026, 12, 3), "", 400000, "Hộ gia đình"])
    ws.append(["3", "BDG", "HCM_01", "Phòng kinh doanh 1", "INT", "BDA0003", "Bình thường", date(2026, 12, 3), date(2026, 12, 3), "", 299000, "Cá nhân"])
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)
    xlsx_bytes = xlsx_buf.getvalue()

    uploaded_df = parse_uploaded_file(xlsx_bytes, "data_int.xlsx")
    merged_df, stats = merge_and_deduplicate_contracts(existing_df, uploaded_df)

    assert stats["uploaded_rows"] == 3
    assert stats["internal_duplicates_removed"] == 1
    assert stats["updated_existing"] == 1
    assert stats["newly_added"] == 1
    assert stats["total_after_merge"] == 3
    assert merged_df["STT"].tolist() == ["1", "2", "3"]

    row_sga1 = merged_df.loc[merged_df["Hợp đồng"].str.upper() == "SGA0001"].iloc[0]
    assert row_sga1["Tình trạng"] == "Bình thường"
    assert row_sga1["Ngày Online"] == "12/3/2026"
    assert row_sga1["Tiền hòa mạng"] == "400000"
    assert row_sga1["Loại dịch vụ_2"] == "Hộ gia đình"

    # 2. Kiểm tra phân quyền Admin & endpoint POST /api/upload + download + delete trong thư mục tạm
    from app.routers import api as api_router
    from app.services import sheets_uploader
    from app.main import app

    monkeypatch.setattr(sheets_uploader, "STAGED_DIR", tmp_path)
    demo_settings = Settings(
        data_source_mode="demo",
        google_service_account_file=str(tmp_path / "missing.json"),
        google_service_account_json="",
        google_apps_script_url="",
        google_apps_script_secret="",
        admin_username="admin",
        admin_password="SecretTestPassword!",
        session_secret="test-secret-key",
    )
    monkeypatch.setattr(api_router, "_settings", demo_settings)
    monkeypatch.setattr(api_router, "_loader", GoogleSheetsLoader(demo_settings))
    api_router._cache.invalidate()

    csv_fpl = (
        "STT,CN Quản lý,CN Bán,Phòng kinh doanh,Hợp đồng,Tình trạng,Ngày tạo HĐ,Ngày Online,Acc nhân viên bán\n"
        "1,HCM_01,HCM_01,Phòng kinh doanh 1,FPL_UP_01,Bình thường,12/3/2026,12/3/2026,HCM.Nhungpy\n"
        "2,HCM_01,HCM_01,Phòng kinh doanh 1,FPL_UP_01,Đã chấm dứt hợp đồng,12/3/2026,12/3/2026,HCM.Nhungpy\n"
    ).encode("utf-8-sig")

    client = TestClient(app)

    # Người xem (chưa đăng nhập Admin) -> bị chặn 403 khi gọi upload/export/download/delete
    assert client.get("/api/auth/me").json() == {"is_admin": False, "role": "viewer", "username": None}
    blocked = client.post(
        "/api/upload",
        files={"file_int": ("upload_int.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert blocked.status_code == 403
    assert client.get("/api/export/excel?table=all&product=INT").status_code == 403
    assert client.get("/api/export/csv?table=pkd_table1&product=INT").status_code == 403
    assert client.get("/api/upload/staged/INT/download").status_code == 403
    assert client.delete("/api/upload/staged/INT").status_code == 403

    # Đăng nhập sai mật khẩu -> 401
    bad_login = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad_login.status_code == 401

    # Đăng nhập đúng tài khoản Admin -> 200 và được phép upload
    ok_login = client.post("/api/auth/login", json={"username": "admin", "password": "SecretTestPassword!"})
    assert ok_login.status_code == 200
    assert ok_login.json() == {"is_admin": True, "role": "admin", "username": "admin"}
    assert client.get("/api/auth/me").json()["is_admin"] is True

    resp = client.post(
        "/api/upload",
        files={
            "file_int": ("upload_int.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            "file_fpl": ("upload_fpl.csv", csv_fpl, "text/csv"),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["results"]) == 2
    res_by_prod = {r["product"]: r for r in body["results"]}
    assert res_by_prod["INT"]["target_gid"] == "1845055220"
    assert res_by_prod["FPL"]["target_gid"] == "754259086"
    assert res_by_prod["FPL"]["internal_duplicates_removed"] == 1
    assert set(body["status"]["staged_products"]) == {"INT", "FPL"}

    dl = client.get("/api/upload/staged/INT/download")
    assert dl.status_code == 200
    assert "BDA0003" in dl.text

    # Admin được phép xuất Excel & CSV
    assert client.get("/api/export/excel?table=pkd_table1&product=INT").status_code == 200
    assert client.get("/api/export/csv?table=pkd_table1&product=INT").status_code == 200

    clr = client.delete("/api/upload/staged/INT")
    assert clr.status_code == 200
    assert "INT" not in clr.json()["status"]["staged_products"]

    # Đăng xuất -> quay về viewer và bị chặn lại 403
    logout_res = client.post("/api/auth/logout")
    assert logout_res.status_code == 200
    assert logout_res.json()["is_admin"] is False
    assert client.delete("/api/upload/staged/FPL").status_code == 403


def test_page_view_tracking_and_api(tmp_path, monkeypatch) -> None:
    """Kiểm tra đếm 'Số lượt đang xem' (realtime) & 'Số lượt đã xem' (tổng lượt) và API/HTML."""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import api as api_router
    from app.services.page_views import PageViewTracker

    stats_file = tmp_path / "page_views.json"
    tracker = PageViewTracker(stats_file=stats_file, active_ttl_seconds=60)

    # 1. Phiên 1 mở trang -> đang xem = 1, đã xem = 1
    s1 = tracker.record_heartbeat("visitor-001", is_new_visit=True, now=1000.0)
    assert s1["active_viewers"] == 1
    assert s1["total_views"] == 1

    # Heartbeat định kỳ của phiên 1 -> không tăng tổng lượt đã xem
    s1_ping = tracker.record_heartbeat("visitor-001", is_new_visit=False, now=1025.0)
    assert s1_ping["active_viewers"] == 1
    assert s1_ping["total_views"] == 1

    # Phiên 2 mở trang -> đang xem = 2, đã xem = 2
    s2 = tracker.record_heartbeat("visitor-002", is_new_visit=True, now=1030.0)
    assert s2["active_viewers"] == 2
    assert s2["total_views"] == 2

    # Phiên 1 tải lại trang (F5: cùng visitor_id, is_new_visit=True) -> đang xem vẫn 2, đã xem = 3
    s1_reload = tracker.record_heartbeat("visitor-001", is_new_visit=True, now=1035.0)
    assert s1_reload["active_viewers"] == 2
    assert s1_reload["total_views"] == 3

    # Phiên 2 đóng tab -> đang xem giảm còn 1, đã xem vẫn 3
    s2_leave = tracker.record_leave("visitor-002", now=1040.0)
    assert s2_leave["active_viewers"] == 1
    assert s2_leave["total_views"] == 3

    # Quá thời gian TTL (60s) không heartbeat -> tự động loại phiên hết hạn
    s_expired = tracker.get_stats(now=1200.0)
    assert s_expired["active_viewers"] == 0
    assert s_expired["total_views"] == 3

    # Khởi tạo lại tracker đọc cùng file -> giữ nguyên tổng lượt đã xem
    reloaded_tracker = PageViewTracker(stats_file=stats_file, active_ttl_seconds=60)
    assert reloaded_tracker.get_stats(now=1205.0)["total_views"] == 3

    # 2. Kiểm tra qua API FastAPI và giao diện HTML
    api_tracker = PageViewTracker(stats_file=tmp_path / "api_views.json", active_ttl_seconds=60)
    monkeypatch.setattr(api_router, "_page_views", api_tracker)

    client = TestClient(app)

    r1 = client.post("/api/stats/heartbeat", json={"visitor_id": "tab-alpha-1", "is_new_visit": True})
    assert r1.status_code == 200
    assert r1.json()["active_viewers"] == 1
    assert r1.json()["total_views"] == 1

    r2 = client.post("/api/stats/heartbeat", json={"visitor_id": "tab-beta-2", "is_new_visit": True})
    assert r2.status_code == 200
    assert r2.json()["active_viewers"] == 2
    assert r2.json()["total_views"] == 2

    r_get = client.get("/api/stats/views")
    assert r_get.status_code == 200
    assert r_get.json()["active_viewers"] == 2
    assert r_get.json()["total_views"] == 2

    # Kiểm tra sendBeacon dạng text/plain khi đóng tab
    r_leave = client.post(
        "/api/stats/leave",
        content='{"visitor_id": "tab-beta-2"}',
        headers={"Content-Type": "text/plain"},
    )
    assert r_leave.status_code == 200
    assert r_leave.json()["active_viewers"] == 1
    assert r_leave.json()["total_views"] == 2

    # Trang chủ đã bỏ hiển thị "Số lượt đang xem" và "Số lượt đã xem"
    home = client.get("/")
    assert home.status_code == 200
    assert "Số lượt đang xem" not in home.text
    assert "Số lượt đã xem" not in home.text


def test_apps_script_webhook_sync_and_staged_push(tmp_path, monkeypatch) -> None:
    """Kiểm tra đồng bộ nhiều lô (replace + append) qua Google Apps Script Web App và API đẩy bản staged."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import app
    from app.routers import api as api_router
    from app.services import sheets_uploader
    from app.services.sheets_loader import GoogleSheetsLoader

    monkeypatch.setattr(sheets_uploader, "STAGED_DIR", tmp_path)

    sent_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, written_rows: int, gid: str) -> None:
            self._data = {"ok": True, "gid": gid, "sheet_name": "Data INT", "written_rows": written_rows}
            self.text = str(self._data)

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._data

    class FakeHttpxClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def post(self, url: str, json: dict, headers: dict):
            sent_payloads.append({"url": url, "json": json})
            return FakeResp(len(json["rows"]), json["gid"])

    monkeypatch.setattr(sheets_uploader.httpx, "Client", FakeHttpxClient)

    settings = Settings(
        data_source_mode="demo",
        google_service_account_file=str(tmp_path / "missing.json"),
        google_apps_script_url="https://script.google.com/macros/s/fake-deploy/exec",
        google_apps_script_secret="my-secret",
        admin_username="admin",
        admin_password="SecretTestPassword!",
        session_secret="test-secret-key",
    )

    # 1. Kiểm tra chia lô replace -> append
    rows = [["STT", "Hợp đồng"]] + [[str(i), f"SGA{i:04d}"] for i in range(1, 6)]
    res = sheets_uploader._sync_rows_via_apps_script(settings, "1845055220", rows, chunk_size=3)
    assert res["written_rows"] == 6
    assert len(sent_payloads) == 2
    assert sent_payloads[0]["json"]["mode"] == "replace"
    assert sent_payloads[0]["json"]["start_row"] == 1
    assert sent_payloads[0]["json"]["secret"] == "my-secret"
    assert sent_payloads[1]["json"]["mode"] == "append"
    assert sent_payloads[1]["json"]["start_row"] == 4

    # 2. Kiểm tra API POST /api/upload/staged/INT/sync
    staged_file = tmp_path / "staged_int.csv"
    staged_file.write_text(
        "STT,CN Quản lý,CN Bán,Phòng kinh doanh,Hợp đồng,Tình trạng,Ngày tạo HĐ\n"
        "1,HCM_01,HCM_01,Phòng kinh doanh 1,SGA9001,Bình thường,12/5/2026\n",
        encoding="utf-8-sig",
    )

    monkeypatch.setattr(api_router, "_settings", settings)
    monkeypatch.setattr(api_router, "_loader", GoogleSheetsLoader(settings))
    api_router._cache.invalidate()

    client = TestClient(app)
    # Chưa đăng nhập Admin -> 403
    assert client.post("/api/upload/staged/INT/sync").status_code == 403

    # Đăng nhập Admin -> đẩy staged lên Apps Script thành công & tự xóa file tạm
    assert client.post("/api/auth/login", json={"username": "admin", "password": "SecretTestPassword!"}).status_code == 200
    sync_resp = client.post("/api/upload/staged/INT/sync")
    assert sync_resp.status_code == 200
    body = sync_resp.json()
    assert body["results"][0]["synced_to_sheets"] is True
    assert body["results"][0]["target_gid"] == "1845055220"
    assert body["results"][0]["storage"] == "google_sheets_apps_script"
    assert not staged_file.exists()


def test_parse_vn_date_series_mdy_with_old_year_outlier() -> None:
    """Đảm bảo cột ngày M/D/YYYY có dòng năm cũ (6/29/2020) và 11/30/2026 không bị hiểu nhầm 12/1..12/4 thành tháng 1..4."""
    from app.services.sheets_loader import parse_vn_date_series

    s_mdy = pd.Series(
        ["12/1/2026", "12/2/2026", "12/3/2026", "12/4/2026", "11/30/2026", "6/29/2020"]
    )
    parsed_mdy = parse_vn_date_series(s_mdy).dt.strftime("%Y-%m-%d").tolist()
    assert parsed_mdy == [
        "2026-12-01",
        "2026-12-02",
        "2026-12-03",
        "2026-12-04",
        "2026-11-30",
        "2020-06-29",
    ]

    # Dữ liệu DD/MM/YYYY chuẩn VN vẫn parse đúng
    s_dmy = pd.Series(["01/12/2026", "02/12/2026", "30/11/2026", "29/06/2020"])
    parsed_dmy = parse_vn_date_series(s_dmy).dt.strftime("%Y-%m-%d").tolist()
    assert parsed_dmy == ["2026-12-01", "2026-12-02", "2026-11-30", "2020-06-29"]


def test_mom_same_period_previous_month_comparisons() -> None:
    """Kiểm tra toàn bộ chỉ số So sánh cùng kỳ tháng trước cho KPI, 4 bảng PKD và 4 bảng Saleman."""
    from app.services.analytics import _shift_prev_month

    # Kiểm tra dịch ngày cùng kỳ an toàn cho ngày cuối tháng và đầu năm
    assert _shift_prev_month(date(2026, 12, 4)) == date(2026, 11, 4)
    assert _shift_prev_month(date(2026, 3, 31)) == date(2026, 2, 28)
    assert _shift_prev_month(date(2026, 1, 15)) == date(2025, 12, 15)

    plan_df = normalize_plan_summary(
        pd.DataFrame(
            [
                {"Chi nhánh": "SG01", "Phòng Kinh Doanh": "SG01B1", "Kế hoạch INT": 20, "Kế hoạch FPL": 10},
                {"Chi nhánh": "SG02", "Phòng Kinh Doanh": "SG02B1", "Kế hoạch INT": 10, "Kế hoạch FPL": 5},
            ]
        )
    )
    saleman_df = normalize_saleman_plan(
        pd.DataFrame(
            [
                {"Chi nhánh": "SG01", "Phòng KD": "SG01B1", "Tên IBB (theo inside)": "Nguyen Van A", "Acc": "a_nv", "Kế hoạch INT": 10, "Kế hoạch FPL": 5},
                {"Chi nhánh": "SG02", "Phòng KD": "SG02B1", "Tên IBB (theo inside)": "Tran Thi B", "Acc": "b_tt", "Kế hoạch INT": 10, "Kế hoạch FPL": 5},
            ]
        )
    )

    # Kỳ hiện tại: 01/12/2026 - 04/12/2026 (3 HĐ: 2 cho SG01B1/A, 1 cho SG02B1/B)
    # Cùng kỳ tháng trước: 01/11/2026 - 04/11/2026 (2 HĐ: 2 cho SG01B1/A, 0 cho SG02B1/B)
    # Dòng ngoài cùng kỳ: 10/11/2026 (KHÔNG được tính vào cùng kỳ 01/11-04/11)
    contracts = normalize_contracts_df(
        pd.DataFrame(
            [
                # --- KỲ HIỆN TẠI (01/12 - 04/12) ---
                # SG01B1 / A: 1 HCM trả trước 6T (doanh thu 300k + 1200k = 1.500k)
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "DEC_01", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/1/2026", "Ngày Online": "12/2/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "a_nv", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "6", "Số tiền trả trước": "1200000",
                },
                # SG01B1 / A: 1 Tỉnh trả sau 1T (doanh thu 300k)
                {
                    "CN Quản lý": "BDG", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Sky", "Hợp đồng": "DEC_02", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/3/2026", "Ngày Online": "12/3/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "a_nv", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "", "Số tiền trả trước": "0",
                },
                # SG02B1 / B: 1 Tỉnh trả sau 1T (doanh thu 300k)
                {
                    "CN Quản lý": "LAN", "CN Bán": "HCM_02", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "DEC_03", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "12/4/2026", "Ngày Online": "", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "b_tt", "Mã Nhân viên": "2",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "1", "Số tiền trả trước": "0",
                },
                # --- CÙNG KỲ THÁNG TRƯỚC (01/11 - 04/11) ---
                # SG01B1 / A: 2 HĐ đều HCM, đều trả sau 1T (doanh thu 300k + 300k = 600k)
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "NOV_01", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "11/1/2026", "Ngày Online": "11/2/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "a_nv", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "", "Số tiền trả trước": "0",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "NOV_02", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "11/4/2026", "Ngày Online": "11/4/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "a_nv", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "1", "Số tiền trả trước": "0",
                },
                # --- NGOÀI CÙNG KỲ (10/11) -> PHẢI BỊ LOẠI ---
                {
                    "CN Quản lý": "BDG", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                    "Gói dịch vụ": "Giga", "Hợp đồng": "NOV_OUT", "Tình trạng": "Bình thường",
                    "Ngày tạo HĐ": "11/10/2026", "Ngày Online": "11/10/2026", "Ngày hủy dịch vụ": "",
                    "Acc nhân viên bán": "a_nv", "Mã Nhân viên": "1",
                    "Tiền hòa mạng": "300000", "Số tháng trả trước": "6", "Số tiền trả trước": "1200000",
                },
            ]
        ),
        "INT",
        [],
    )

    ds = LoadedDataset(
        plan_summary=plan_df,
        saleman_plan=saleman_df,
        sales_int=contracts,
        sales_fpl=contracts.iloc[0:0],
        province_map={"BDG": "Bình Dương", "LAN": "Long An"},
        mode="test",
    )

    payload = build_dashboard_payload(
        ds,
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 4),
    )

    # 1. Khoảng ngày cùng kỳ & KPI tổng hợp
    assert payload.prev_date_from == "2026-11-01"
    assert payload.prev_date_to == "2026-11-04"
    assert payload.kpi.total_pttb == 3
    assert payload.kpi.prev_total_pttb == 2
    assert payload.kpi.pttb_mom_diff == 1
    assert payload.kpi.pttb_mom_pct == 50.0  # (3 - 2) / 2 * 100

    # 2. Tab 1 PKD — Table 1..4 (detail SG01B1, subtotal SG01, grand total)
    pkd1_sg1 = next(r for r in payload.pkd_tables["table1"]["rows"] if r["pkd_code"] == "SG01B1")
    assert pkd1_sg1["total_pttb"] == 2
    assert pkd1_sg1["prev_total_pttb"] == 2
    assert pkd1_sg1["pttb_mom_pct"] == 0.0
    assert payload.pkd_tables["table1"]["totals"]["prev_total_pttb"] == 2
    assert payload.pkd_tables["table1"]["totals"]["pttb_mom_pct"] == 50.0

    # Table 2 (% Tỉnh cùng kỳ): SG01B1 kỳ này 50.0%, cùng kỳ 0.0% -> chênh +50.0%
    pkd2_sg1 = next(r for r in payload.pkd_tables["table2"]["rows"] if r["pkd_code"] == "SG01B1")
    assert pkd2_sg1["province_pct"] == 50.0
    assert pkd2_sg1["prev_province_pct"] == 0.0
    assert pkd2_sg1["province_pct_mom_diff"] == 50.0
    assert payload.pkd_tables["table2"]["totals"]["prev_province_pct"] == 0.0
    assert payload.pkd_tables["table2"]["totals"]["province_pct_mom_diff"] == 66.7  # 66.7% - 0.0%

    # Table 3 (% Trả sau cùng kỳ): SG01B1 kỳ này 50.0%, cùng kỳ 100.0% -> chênh -50.0%
    pkd3_sg1 = next(r for r in payload.pkd_tables["table3"]["rows"] if r["pkd_code"] == "SG01B1")
    assert pkd3_sg1["postpaid_pct"] == 50.0
    assert pkd3_sg1["prev_postpaid_pct"] == 100.0
    assert pkd3_sg1["postpaid_pct_mom_diff"] == -50.0
    assert payload.pkd_tables["table3"]["totals"]["prev_postpaid_pct"] == 100.0
    assert payload.pkd_tables["table3"]["totals"]["postpaid_pct_mom_diff"] == -33.3  # 66.7% - 100.0%

    # Table 4 (Tổng doanh thu cùng kỳ): SG01B1 kỳ này 1.800k, cùng kỳ 600k -> +200.0%
    pkd4_sg1 = next(r for r in payload.pkd_tables["table4"]["rows"] if r["pkd_code"] == "SG01B1")
    assert pkd4_sg1["total_revenue"] == 1800000
    assert pkd4_sg1["prev_total_revenue"] == 600000
    assert pkd4_sg1["revenue_mom_pct"] == 200.0
    assert payload.pkd_tables["table4"]["totals"]["prev_total_revenue"] == 600000
    assert payload.pkd_tables["table4"]["totals"]["revenue_mom_pct"] == 250.0  # (2.1M - 600k)/600k

    # 3. Tab 2 Saleman — Table 1..4
    sm1_a = next(r for r in payload.saleman_tables["table1"]["rows"] if r["saleman_name"] == "Nguyen Van A")
    sm1_b = next(r for r in payload.saleman_tables["table1"]["rows"] if r["saleman_name"] == "Tran Thi B")
    assert sm1_a["prev_total_pttb"] == 2 and sm1_a["pttb_mom_pct"] == 0.0
    assert sm1_b["prev_total_pttb"] == 0 and sm1_b["pttb_mom_pct"] is None and sm1_b["pttb_mom_diff"] == 1

    sm2_a = next(r for r in payload.saleman_tables["table2"]["rows"] if r["saleman_name"] == "Nguyen Van A")
    assert sm2_a["prev_province_pct"] == 0.0 and sm2_a["province_pct_mom_diff"] == 50.0

    sm3_a = next(r for r in payload.saleman_tables["table3"]["rows"] if r["saleman_name"] == "Nguyen Van A")
    assert sm3_a["prev_postpaid_pct"] == 100.0 and sm3_a["postpaid_pct_mom_diff"] == -50.0

    sm4_a = next(r for r in payload.saleman_tables["table4"]["rows"] if r["saleman_name"] == "Nguyen Van A")
    assert sm4_a["prev_total_revenue"] == 600000 and sm4_a["revenue_mom_pct"] == 200.0

    # 4. Xuất Excel chứa đầy đủ các cột cùng kỳ mới
    xlsx_data = export_excel_bytes(payload, table_key="all")
    assert len(xlsx_data) > 2000


def test_cn2026_results_plan_ranking_and_cnql_chart():
    """Kiểm tra Tab Kết Quả CN 2026: parse số liệu 2026, Bảng 1–4 xếp hạng đúng quy tắc & Table 5 CNQL + Excel."""
    import io
    import openpyxl
    from app.services.sheets_loader import parse_2026_number, parse_multi_section_2026_sheet

    # 1. Parse số liệu kiểu vi_VN của sheet 2026
    assert parse_2026_number("2,506") == 2506
    assert parse_2026_number("1,42") == 1420
    assert parse_2026_number("8,7") == 8700
    assert parse_2026_number("190") == 190
    assert parse_2026_number("-") is None
    assert parse_2026_number("") is None

    def _make_grid(sections):
        rows = []
        for title, items in sections:
            rows.append(["", title] + [""] * 12)
            rows.append(["Chi nhánh"] + [f"T{m}" for m in range(1, 13)] + ["Y2026"])
            for label, vals in items:
                rows.append([label] + vals)
            rows.append([""] * 14)
        return rows

    # Mock sheet gid=495710582 (Thực hiện T1, T2 có số; T3..T12 là "-")
    res_df = _make_grid([
        ("Gross Internet (CN bán)", [
            ("HCM-1", ["120", "130"] + ["-"] * 10 + ["250"]),
            ("HCM-2", ["80", "90"] + ["-"] * 10 + ["170"]),
            ("HCM-TCDT", ["10", "15"] + ["-"] * 10 + ["25"]),
            ("HCM", ["210", "235"] + ["-"] * 10 + ["445"]),
        ]),
        ("Rời mạng Internet (CNQL)", [
            ("HCM-1", ["60", "60"] + ["-"] * 10 + ["120"]),   # Plan T1+T2=100 -> 120% (cao hơn -> hạng 2)
            ("HCM-2", ["40", "40"] + ["-"] * 10 + ["80"]),    # Plan T1+T2=100 -> 80% (thấp nhất -> hạng 1)
            ("HCM", ["100", "100"] + ["-"] * 10 + ["200"]),
        ]),
        ("Net Internet (CN bán)", [
            ("HCM-1", ["60", "70"] + ["-"] * 10 + ["130"]),
            ("HCM-2", ["40", "50"] + ["-"] * 10 + ["90"]),
            ("HCM", ["100", "120"] + ["-"] * 10 + ["220"]),
        ]),
        ("Camera (thiết bị) theo CN bán", [
            ("HCM-1", ["50", "55"] + ["-"] * 10 + ["105"]),
            ("HCM-2", ["60", "60"] + ["-"] * 10 + ["120"]),
            ("HCM", ["110", "115"] + ["-"] * 10 + ["225"]),
        ]),
        ("Gross FPT Play theo Hợp đồng (CN bán)", [
            ("HCM-1", ["90", "100"] + ["-"] * 10 + ["190"]),
            ("HCM-2", ["110", "110"] + ["-"] * 10 + ["220"]),
            ("HCM", ["200", "210"] + ["-"] * 10 + ["410"]),
        ]),
        ("Rời mạng FPT Play theo Hợp đồng (CNQL)", [
            ("HCM-1", ["30", "35"] + ["-"] * 10 + ["65"]),
            ("HCM-2", ["55", "55"] + ["-"] * 10 + ["110"]),
            ("HCM", ["85", "90"] + ["-"] * 10 + ["175"]),
        ]),
        ("Net FPT Play theo Hợp đồng (CN bán)", [
            ("HCM-1", ["60", "65"] + ["-"] * 10 + ["125"]),
            ("HCM-2", ["55", "55"] + ["-"] * 10 + ["110"]),
            ("HCM", ["115", "120"] + ["-"] * 10 + ["235"]),
        ]),
    ])

    # Mock sheet gid=476746333 (Kế hoạch đủ 12 tháng T1..T12)
    plan_df = _make_grid([
        ("Gross Internet (CN bán)", [
            ("HCM-1", ["100"] * 12 + ["1,200"]),  # YTD 250 / 200 = 125.0%
            ("HCM-2", ["100"] * 12 + ["1,200"]),  # YTD 170 / 200 = 85.0%
            ("HCM", ["200"] * 12 + ["2,400"]),
        ]),
        ("Rời mạng Internet (CNQL)", [
            ("HCM-1", ["50"] * 12 + ["600"]),     # YTD 120 / 100 = 120.0%
            ("HCM-2", ["50"] * 12 + ["600"]),     # YTD 80 / 100 = 80.0%
            ("HCM", ["100"] * 12 + ["1,200"]),
        ]),
        ("Net Internet (CN bán)", [
            ("HCM-1", ["50"] * 12 + ["600"]),     # YTD 130 / 100 = 130.0%
            ("HCM-2", ["50"] * 12 + ["600"]),     # YTD 90 / 100 = 90.0%
            ("HCM", ["100"] * 12 + ["1,200"]),
        ]),
        ("Camera (thiết bị) theo CN bán", [
            ("HCM-1", ["50"] * 12 + ["600"]),     # YTD 105 / 100 = 105.0%
            ("HCM-2", ["50"] * 12 + ["600"]),     # YTD 120 / 100 = 120.0% -> Hạng 1
            ("HCM", ["100"] * 12 + ["1,200"]),
        ]),
        ("Gross FPT Play theo Hợp đồng (CN bán)", [
            ("HCM-1", ["100"] * 12 + ["1,200"]),  # YTD 190 / 200 = 95.0%
            ("HCM-2", ["100"] * 12 + ["1,200"]),  # YTD 220 / 200 = 110.0% -> Hạng 1
            ("HCM", ["200"] * 12 + ["2,400"]),
        ]),
        ("Rời mạng FPT Play theo Hợp đồng (CNQL)", [
            ("HCM-1", ["50"] * 12 + ["600"]),     # YTD 65 / 100 = 65.0% -> Hạng 1 (thấp nhất)
            ("HCM-2", ["50"] * 12 + ["600"]),     # YTD 110 / 100 = 110.0% -> Hạng 2
            ("HCM", ["100"] * 12 + ["1,200"]),
        ]),
        ("Net FPT Play theo Hợp đồng (CN bán)", [
            ("HCM-1", ["50"] * 12 + ["600"]),     # YTD 125 / 100 = 125.0% -> Hạng 1
            ("HCM-2", ["50"] * 12 + ["600"]),     # YTD 110 / 100 = 110.0% -> Hạng 2
            ("HCM", ["100"] * 12 + ["1,200"]),
        ]),
    ])

    # Mock sheet gid=102241602 (PTTB CNQL)
    cnql_df = _make_grid([
        ("Gross Internet CNQL", [
            ("HCM-1", ["120", "130"] + ["-"] * 10 + ["250"]),
            ("HCM-2", ["80", "90"] + ["-"] * 10 + ["170"]),
            ("HCM", ["200", "220"] + ["-"] * 10 + ["420"]),
        ]),
        ("Gross FPT Play theo Hợp đồng CNQL", [
            ("HCM-1", ["90", "95"] + ["-"] * 10 + ["185"]),
            ("HCM-2", ["70", "65"] + ["-"] * 10 + ["135"]),
            ("HCM", ["160", "160"] + ["-"] * 10 + ["320"]),
        ]),
        ("Camera (thiết bị) CNQL", [
            ("HCM-1", ["50", "55"] + ["-"] * 10 + ["105"]),
            ("HCM-2", ["60", "60"] + ["-"] * 10 + ["120"]),
            ("HCM", ["110", "115"] + ["-"] * 10 + ["225"]),
        ]),
    ])

    base_ds = GoogleSheetsLoader(Settings(data_source_mode="demo"))._load_demo([])
    ds = LoadedDataset(
        plan_summary=base_ds.plan_summary,
        saleman_plan=base_ds.saleman_plan,
        sales_int=base_ds.sales_int,
        sales_fpl=base_ds.sales_fpl,
        province_map=base_ds.province_map,
        cn_result_2026=parse_multi_section_2026_sheet(res_df),
        cn_plan_2026=parse_multi_section_2026_sheet(plan_df),
        cnql_pttb_2026=parse_multi_section_2026_sheet(cnql_df),
        mode="test",
    )

    payload = build_dashboard_payload(
        ds,
        product="INT",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 4),
    )

    cn = payload.cn2026
    assert cn["ytd_month"] == 2

    # Table 1: Gross Internet — Hạng 1 là HCM-1 (125.0%), Hạng 2 là HCM-2 (85.0%), HCM-TCDT rank None
    t1 = cn["table1"]
    assert t1["is_inverse"] is False
    assert t1["rows"][0]["branch_display"] == "HCM-1" and t1["rows"][0]["rank"] == 1
    assert t1["rows"][0]["ytd_rate"] == 125.0
    assert t1["rows"][0]["year_progress_rate"] == 20.8  # 250 / 1200
    assert t1["rows"][1]["branch_display"] == "HCM-2" and t1["rows"][1]["rank"] == 2
    assert t1["rows"][2]["branch_display"] == "HCM-TCDT" and t1["rows"][2]["rank"] is None
    assert t1["totals"]["ytd_actual"] == 445

    # Table 2: Rời mạng Internet (CNQL) — Đảo ngược: thấp nhất xếp hạng 1
    t2 = cn["table2"]
    assert t2["is_inverse"] is True
    assert t2["rows"][0]["branch_display"] == "HCM-2" and t2["rows"][0]["rank"] == 1
    assert t2["rows"][0]["ytd_rate"] == 80.0
    assert t2["rows"][1]["branch_display"] == "HCM-1" and t2["rows"][1]["rank"] == 2
    assert t2["rows"][1]["ytd_rate"] == 120.0

    # Table 3: Net Internet
    t3 = cn["table3"]
    assert t3["rows"][0]["branch_display"] == "HCM-1" and t3["rows"][0]["ytd_rate"] == 130.0

    # Table 4: Camera (thiết bị)
    t4 = cn["table4"]
    assert t4["rows"][0]["branch_display"] == "HCM-2" and t4["rows"][0]["rank"] == 1
    assert t4["rows"][0]["ytd_rate"] == 120.0

    # Table 5: Biểu đồ CNQL
    c5 = cn["table5_chart"]
    assert c5["ytd_month"] == 2
    assert c5["periods"] == ["Y2026", "T1", "T2"]
    assert c5["labels"] == ["HCM-1", "HCM-2"]
    assert c5["series_by_period"]["Y2026"]["gross_internet"] == [250, 170]
    assert c5["series_by_period"]["Y2026"]["gross_fpt_play"] == [185, 135]
    assert c5["series_by_period"]["Y2026"]["camera"] == [105, 120]
    assert c5["totals"]["ytd_gross_internet"] == 420

    # Xuất Excel Tab Kết Quả CN 2026
    xlsx_cn = export_excel_bytes(payload, table_key="cn2026_all")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_cn))
    assert wb.sheetnames == [
        "CN26_1_GrossINT",
        "CN26_2_RoiMangINT",
        "CN26_3_NetINT",
        "CN26_4_Camera",
        "CN26_5_PTTB_CNQL",
    ]

    # Kiểm tra sản phẩm FPL: chỉ có Bảng 1–3 (Gross/Rời mạng/Net FPT Play), bỏ Bảng 4–5
    payload_fpl = build_dashboard_payload(
        ds,
        product="FPL",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 4),
    )
    cn_fpl = payload_fpl.cn2026
    assert cn_fpl["product"] == "FPL"
    assert cn_fpl["table4"] is None
    assert cn_fpl["table5_chart"] is None

    # Table 1 FPL: Gross FPT Play -> HCM-2 (110%) Hạng 1, HCM-1 (95%) Hạng 2
    assert cn_fpl["table1"]["is_inverse"] is False
    assert cn_fpl["table1"]["rows"][0]["branch_display"] == "HCM-2" and cn_fpl["table1"]["rows"][0]["rank"] == 1
    assert cn_fpl["table1"]["rows"][0]["ytd_rate"] == 110.0
    assert cn_fpl["table1"]["totals"]["ytd_actual"] == 410

    # Table 2 FPL: Rời mạng FPT Play -> Đảo ngược: HCM-1 (65%) Hạng 1, HCM-2 (110%) Hạng 2
    assert cn_fpl["table2"]["is_inverse"] is True
    assert cn_fpl["table2"]["rows"][0]["branch_display"] == "HCM-1" and cn_fpl["table2"]["rows"][0]["rank"] == 1
    assert cn_fpl["table2"]["rows"][0]["ytd_rate"] == 65.0

    # Table 3 FPL: Net FPT Play -> HCM-1 (125%) Hạng 1, HCM-2 (110%) Hạng 2
    assert cn_fpl["table3"]["is_inverse"] is False
    assert cn_fpl["table3"]["rows"][0]["branch_display"] == "HCM-1" and cn_fpl["table3"]["rows"][0]["rank"] == 1
    assert cn_fpl["table3"]["rows"][0]["ytd_rate"] == 125.0

    xlsx_fpl = export_excel_bytes(payload_fpl, table_key="cn2026_all")
    wb_fpl = openpyxl.load_workbook(io.BytesIO(xlsx_fpl))
    assert wb_fpl.sheetnames == [
        "CN26_1_GrossFPL",
        "CN26_2_RoiMangFPL",
        "CN26_3_NetFPL",
    ]


def test_date_basis_created_vs_online_for_int_and_fpl(monkeypatch):
    """Kiểm tra lựa chọn Ngày tạo HĐ vs Ngày online áp dụng cho cả INT và FPL ở Tab PKD & Saleman."""
    from app.main import app
    from app.routers import api as api_router

    plan_df = normalize_plan_summary(
        pd.DataFrame(
            [{"Chi nhánh": "SG01", "Phòng Kinh Doanh": "SG01B1", "Kế hoạch INT": "10", "Kế hoạch FPL": "10"}]
        )
    )
    saleman_df = normalize_saleman_plan(
        pd.DataFrame(
            [{"Chi nhánh": "SG01", "Phòng KD": "SG01B1", "Tên IBB (theo inside)": "Nguyen Van A", "Acc bán hàng": "HCM.Nguyen Van A", "Kế hoạch INT": "5", "Kế hoạch FPL": "5"}],
        ),
        default_branch="SG01",
    )

    def _make_contracts(prod: str):
        return normalize_contracts_df(
            pd.DataFrame(
                [
                    # Tạo 30/11, Online 02/12 -> chỉ tính trong 01-05/12 khi chọn Ngày online (cột 02/12)
                    {
                        "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                        "Hợp đồng": f"{prod}_1", "Tình trạng": "Bình thường",
                        "Ngày tạo HĐ": "11/30/2026", "Ngày Online": "12/2/2026",
                        "Acc nhân viên bán": "HCM.Nguyen Van A", "Tiền hòa mạng": "100",
                    },
                    # Tạo 02/12, chưa Online -> chỉ tính khi chọn Ngày tạo HĐ (cột 02/12)
                    {
                        "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                        "Hợp đồng": f"{prod}_2", "Tình trạng": "Bình thường",
                        "Ngày tạo HĐ": "12/2/2026", "Ngày Online": "",
                        "Acc nhân viên bán": "HCM.Nguyen Van A", "Tiền hòa mạng": "200",
                    },
                    # Tạo 01/12, Online 03/12 -> tính cả 2, nhưng rơi vào 2026-12-01 (created) vs 2026-12-03 (online)
                    {
                        "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "Phòng kinh doanh 1",
                        "Hợp đồng": f"{prod}_3", "Tình trạng": "Bình thường",
                        "Ngày tạo HĐ": "12/1/2026", "Ngày Online": "12/3/2026",
                        "Acc nhân viên bán": "HCM.Nguyen Van A", "Tiền hòa mạng": "300",
                    },
                ]
            ),
            prod,
            [],
        )

    ds = LoadedDataset(
        plan_summary=plan_df,
        saleman_plan=saleman_df,
        sales_int=_make_contracts("INT"),
        sales_fpl=_make_contracts("FPL"),
        province_map={"BDG": "Bình Dương"},
        mode="test",
    )

    for prod in ("INT", "FPL"):
        # 1. Ngày tạo HĐ -> INT_2/FPL_2 (02/12) + INT_3/FPL_3 (01/12) = 2 HĐ
        p_created = build_dashboard_payload(
            ds, product=prod, date_from=date(2026, 12, 1), date_to=date(2026, 12, 4), date_basis="created"
        )
        assert p_created.date_basis == "created"
        assert p_created.kpi.total_pttb == 2
        pkd_c = next(r for r in p_created.pkd_tables["table1"]["rows"] if r["pkd_code"] == "SG01B1")
        sm_c = next(r for r in p_created.saleman_tables["table1"]["rows"] if r["saleman_name"] == "Nguyen Van A")
        assert pkd_c["total_pttb"] == 2
        assert pkd_c["daily"]["2026-12-01"] == 1
        assert pkd_c["daily"]["2026-12-02"] == 1
        assert pkd_c["daily"]["2026-12-03"] == 0
        assert sm_c["total_pttb"] == 2
        assert sm_c["daily"]["2026-12-01"] == 1 and sm_c["daily"]["2026-12-02"] == 1

        # 2. Ngày online -> INT_1/FPL_1 (02/12) + INT_3/FPL_3 (03/12) = 2 HĐ, đồng thời tháng 11 có 0 online
        p_online = build_dashboard_payload(
            ds, product=prod, date_from=date(2026, 12, 1), date_to=date(2026, 12, 4), date_basis="online"
        )
        assert p_online.date_basis == "online"
        assert p_online.kpi.total_pttb == 2
        assert p_online.kpi.online_count == 2
        pkd_o = next(r for r in p_online.pkd_tables["table1"]["rows"] if r["pkd_code"] == "SG01B1")
        sm_o = next(r for r in p_online.saleman_tables["table1"]["rows"] if r["saleman_name"] == "Nguyen Van A")
        assert pkd_o["total_pttb"] == 2
        assert pkd_o["daily"]["2026-12-01"] == 0
        assert pkd_o["daily"]["2026-12-02"] == 1
        assert pkd_o["daily"]["2026-12-03"] == 1
        assert sm_o["total_pttb"] == 2
        assert sm_o["daily"]["2026-12-02"] == 1 and sm_o["daily"]["2026-12-03"] == 1

    # 3. Kiểm tra API /api/dashboard nhận date_basis=online cho cả INT & FPL
    monkeypatch.setattr(api_router, "get_dataset", lambda force_refresh=False: ds)
    client = TestClient(app)
    for prod in ("INT", "FPL"):
        resp = client.get(f"/api/dashboard?product={prod}&date_basis=online&date_from=2026-12-01&date_to=2026-12-04")
        assert resp.status_code == 200
        body = resp.json()
        assert body["date_basis"] == "online"
        assert body["kpi"]["total_pttb"] == 2
        assert body["pkd_tables"]["table1"]["totals"]["daily"]["2026-12-03"] == 1


def test_ttl_cache_single_flight_prevents_duplicate_loads():
    """Kiểm tra TTLCache chỉ gọi loader 1 lần duy nhất khi nhiều request đến cùng lúc lúc cache trống."""
    import threading
    import time
    from app.services.cache import TTLCache

    cache: TTLCache[str] = TTLCache(ttl_seconds=60)
    call_count = 0
    count_lock = threading.Lock()

    def _slow_loader() -> str:
        nonlocal call_count
        time.sleep(0.15)
        with count_lock:
            call_count += 1
        return "dataset-v1"

    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(cache.get_or_load(_slow_loader))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert call_count == 1
    assert results == ["dataset-v1"] * 5


def test_cn2026_password_gate_and_export_protection(monkeypatch):
    """Kiểm tra cổng mật khẩu cho Tab Kết Quả CN 2026: khóa mặc định, sai pass 401, đúng pass mở khóa & xuất Excel."""
    from app.main import app
    from app.routers import api as api_router
    from app.routers import pages as pages_router

    test_settings = Settings(
        data_source_mode="demo",
        admin_username="admin",
        admin_password="AdminTestPassword!",
        cn2026_access_password="SecretCN2026Password!",
        session_secret="cn2026-test-secret",
    )
    demo_ds = GoogleSheetsLoader(test_settings)._load_demo([])
    monkeypatch.setattr(api_router, "_settings", test_settings)
    monkeypatch.setattr(api_router, "get_dataset", lambda force_refresh=False: demo_ds)
    monkeypatch.setattr(pages_router, "get_settings", lambda: test_settings)

    client = TestClient(app)

    # 1. Chưa nhập mật khẩu -> cn2026 bị khóa trên /api/auth/cn2026, /api/dashboard và HTML
    assert client.get("/api/auth/cn2026").json() == {"unlocked": False}
    dash_locked = client.get("/api/dashboard?product=INT").json()
    assert dash_locked["cn2026"] == {"locked": True}
    html_locked = client.get("/").text
    assert "cn2026_unlocked: false" in html_locked

    # 2. Nhập sai mật khẩu -> 401
    bad = client.post("/api/auth/cn2026/unlock", json={"password": "wrong-password"})
    assert bad.status_code == 401
    assert client.get("/api/auth/cn2026").json() == {"unlocked": False}

    # 3. Admin đã đăng nhập nhưng chưa mở khóa CN 2026 -> bị chặn 403 khi xuất cn2026_* và table=all bỏ qua CN26_*
    assert (
        client.post("/api/auth/login", json={"username": "admin", "password": "AdminTestPassword!"}).status_code
        == 200
    )
    assert client.get("/api/export/excel?table=cn2026_all&product=INT").status_code == 403
    assert client.get("/api/export/csv?table=cn2026_table1&product=INT").status_code == 403
    exp_all_locked = client.get("/api/export/excel?table=all&product=INT")
    assert exp_all_locked.status_code == 200
    wb_locked = openpyxl.load_workbook(io.BytesIO(exp_all_locked.content))
    assert not any(name.startswith("CN26_") for name in wb_locked.sheetnames)

    # 4. Nhập đúng mật khẩu CN 2026 -> 200, mở khóa xem /api/dashboard, HTML và xuất Excel cn2026_all
    ok = client.post("/api/auth/cn2026/unlock", json={"password": "SecretCN2026Password!"})
    assert ok.status_code == 200
    assert ok.json() == {"unlocked": True}
    assert client.get("/api/auth/cn2026").json() == {"unlocked": True}

    dash_unlocked = client.get("/api/dashboard?product=INT").json()
    assert dash_unlocked["cn2026"].get("locked") is not True
    assert "table1" in dash_unlocked["cn2026"]
    assert "cn2026_unlocked: true" in client.get("/").text

    exp_cn_ok = client.get("/api/export/excel?table=cn2026_all&product=INT")
    assert exp_cn_ok.status_code == 200
    wb_ok = openpyxl.load_workbook(io.BytesIO(exp_cn_ok.content))
    assert "CN26_1_GrossINT" in wb_ok.sheetnames

    # 5. Khóa lại -> trở về trạng thái bị khóa
    lock_resp = client.post("/api/auth/cn2026/lock")
    assert lock_resp.status_code == 200
    assert lock_resp.json() == {"unlocked": False}
    assert client.get("/api/dashboard?product=INT").json()["cn2026"] == {"locked": True}


def test_customer_type_pie_chart_from_doi_tuong_kh():
    """Kiểm tra biểu đồ tròn Cơ cấu Đối tượng KH lấy đúng dữ liệu từ cột 'Đối tượng KH' (hỗ trợ cả NFD Unicode)."""
    plan_df = normalize_plan_summary(
        pd.DataFrame([{"Chi nhánh": "SG01", "Phòng Kinh Doanh": "SG01B1", "Kế hoạch INT": "10", "Kế hoạch FPL": "10"}])
    )
    # Dùng đúng chuỗi NFD 'Đối tượng KH' như trên Google Sheet thực tế
    contracts = normalize_contracts_df(
        pd.DataFrame(
            [
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "SG01B1",
                    "Hợp đồng": "KH_1", "Tình trạng": "Bình thường", "Ngày tạo HĐ": "12/1/2026",
                    "Đối tượng KH": "Đối tượng khác",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "SG01B1",
                    "Hợp đồng": "KH_2", "Tình trạng": "Bình thường", "Ngày tạo HĐ": "12/1/2026",
                    "Đối tượng KH": "Đối tượng khác",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "SG01B1",
                    "Hợp đồng": "KH_3", "Tình trạng": "Bình thường", "Ngày tạo HĐ": "12/2/2026",
                    "Đối tượng KH": "KH Phú Mỹ Hưng",
                },
                {
                    "CN Quản lý": "HCM_01", "CN Bán": "HCM_01", "Phòng kinh doanh": "SG01B1",
                    "Hợp đồng": "KH_4", "Tình trạng": "Bình thường", "Ngày tạo HĐ": "12/2/2026",
                    "Đối tượng KH": "",
                },
            ]
        ),
        "INT",
        [],
    )
    ds = LoadedDataset(
        plan_summary=plan_df,
        saleman_plan=normalize_saleman_plan(pd.DataFrame()),
        sales_int=contracts,
        sales_fpl=contracts.iloc[0:0],
        province_map={},
        mode="test",
    )
    payload = build_dashboard_payload(ds, product="INT", date_from=date(2026, 12, 1), date_to=date(2026, 12, 3))
    pie = payload.charts["customer_type_pie"]
    assert pie["labels"] == ["Đối tượng khác", "KH Phú Mỹ Hưng", "Chưa xác định"]
    assert pie["values"] == [2, 1, 1]
