"""Tầng xuất báo cáo Excel (.xlsx định dạng đẹp) và CSV (UTF-8 BOM cho Excel tiếng Việt)."""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.models.schemas import DashboardPayload


def _fmt_date_short(iso_date: str) -> str:
    """Chuyển YYYY-MM-DD sang dd/mm."""
    if len(iso_date) >= 10:
        return f"{iso_date[8:10]}/{iso_date[5:7]}"
    return iso_date


def _fmt_top_province(top_prov: Dict[str, Any] | None) -> str:
    if not top_prov:
        return "—"
    return f"{top_prov['name']} ({top_prov['count']})"


def _fmt_all_provinces(provs: List[Dict[str, Any]]) -> str:
    if not provs:
        return "—"
    return ", ".join(f"{p['name']}: {p['count']}" for p in provs)


def _build_pkd_export_rows(
    table_obj: Dict[str, Any],
    row_fn: Any,
) -> List[List[Any]]:
    """Dựng danh sách dòng xuất Excel/CSV kèm dòng tổng từng chi nhánh và tổng cộng cuối bảng."""
    rows: List[List[Any]] = []
    subtotals = table_obj.get("branch_subtotals", {})
    by_branch: Dict[str, List[Dict[str, Any]]] = {}
    for r in table_obj["rows"]:
        by_branch.setdefault(r["branch_code"], []).append(r)

    for b_code, b_rows in by_branch.items():
        for r in b_rows:
            rows.append(row_fn(r, False))
        sub = subtotals.get(b_code)
        if sub:
            rows.append(row_fn(sub, True))

    rows.append(row_fn(table_obj["totals"], False))
    return rows


def _fmt_optional_pct(val: Any) -> Any:
    return "—" if val is None else val


def build_table_matrix(
    payload: DashboardPayload,
    table_key: str,
) -> Tuple[str, List[str], List[List[Any]]]:
    """Chuyển dữ liệu của một bảng cụ thể thành (tiêu đề sheet, headers, rows)."""
    product = payload.product
    dates = payload.date_columns
    prepaid_cols = payload.prepaid_columns
    pkg_cols = payload.package_columns

    if table_key == "pkd_table1":
        t = payload.pkd_tables["table1"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Kế hoạch",
            "Tổng PTTB lũy kế",
            "Cùng kỳ tháng trước",
            "So sánh cùng kỳ (%)",
            "Tỉ lệ hoàn thành (%)",
            "HĐ đã online",
            "HĐ bình thường",
            "HĐ đã chấm dứt",
        ] + [_fmt_date_short(d) for d in dates]

        rows = _build_pkd_export_rows(
            t,
            lambda r, is_sub: [
                f"Tổng {r['branch_code']}" if is_sub else r["branch_code"],
                "" if is_sub else r["pkd_code"],
                r["plan"] if r.get("plan") is not None else "-",
                r["total_pttb"],
                r.get("prev_total_pttb", 0),
                _fmt_optional_pct(r.get("pttb_mom_pct")),
                _fmt_optional_pct(r.get("completion_rate")),
                r["online_count"],
                r["normal_count"],
                r["terminated_count"],
            ]
            + [r["daily"].get(d, 0) for d in dates],
        )
        return "PKD_1_PTTB", headers, rows

    if table_key == "pkd_table2":
        t = payload.pkd_tables["table2"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Tổng PTTB",
            "PTTB bán HCM",
            "Tỉ lệ HCM (%)",
            "PTTB bán Tỉnh",
            "Tỉ lệ Tỉnh (%)",
            "% Tỉnh cùng kỳ (%)",
            "Chênh lệch % Tỉnh (%)",
            "TOP tỉnh bán nhiều nhất",
            "Chi tiết tất cả tỉnh",
        ]
        rows = _build_pkd_export_rows(
            t,
            lambda r, is_sub: [
                f"Tổng {r['branch_code']}" if is_sub else r["branch_code"],
                "" if is_sub else r["pkd_code"],
                r["total_pttb"],
                r["hcm_count"],
                r["hcm_pct"],
                r["province_count"],
                r["province_pct"],
                _fmt_optional_pct(r.get("prev_province_pct")),
                _fmt_optional_pct(r.get("province_pct_mom_diff")),
                _fmt_top_province(r["top_province"]),
                _fmt_all_provinces(r["all_provinces"]),
            ],
        )
        return "PKD_2_HCM_Tinh", headers, rows

    if table_key == "pkd_table3":
        t = payload.pkd_tables["table3"]
        month_headers = [
            "1 tháng (Trả sau)" if m == 1 else f"{m} tháng"
            for m in prepaid_cols
        ]
        headers = (
            ["Chi nhánh", "Phòng KD", "Tổng PTTB"]
            + month_headers
            + [
                "Tổng Trả trước",
                "Tỉ lệ Trả trước (%)",
                "Tỉ lệ Trả sau (%)",
                "% Trả sau cùng kỳ (%)",
                "Chênh lệch % Trả sau (%)",
            ]
        )
        rows = _build_pkd_export_rows(
            t,
            lambda r, is_sub: [
                f"Tổng {r['branch_code']}" if is_sub else r["branch_code"],
                "" if is_sub else r["pkd_code"],
                r["total_pttb"],
            ]
            + [r["months"].get(str(m), 0) for m in prepaid_cols]
            + [
                r["prepaid_count"],
                r["prepaid_pct"],
                r["postpaid_pct"],
                _fmt_optional_pct(r.get("prev_postpaid_pct")),
                _fmt_optional_pct(r.get("postpaid_pct_mom_diff")),
            ],
        )
        return "PKD_3_TraTruoc", headers, rows

    if table_key == "pkd_table4":
        t = payload.pkd_tables["table4"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Tổng PTTB",
            "Tiền hòa mạng (VNĐ)",
            "Số tiền trả trước (VNĐ)",
            "Tổng doanh thu (VNĐ)",
            "Doanh thu BQ/HĐ (VNĐ)",
            "Tổng doanh thu cùng kỳ (VNĐ)",
            "So sánh DT cùng kỳ (%)",
        ]
        rows = _build_pkd_export_rows(
            t,
            lambda r, is_sub: [
                f"Tổng {r['branch_code']}" if is_sub else r["branch_code"],
                "" if is_sub else r["pkd_code"],
                r["total_pttb"],
                r["install_fee"],
                r["prepaid_amount"],
                r["total_revenue"],
                r["avg_revenue"],
                r.get("prev_total_revenue", 0),
                _fmt_optional_pct(r.get("revenue_mom_pct")),
            ],
        )
        return "PKD_4_DoanhThu", headers, rows

    if table_key == "sm_table1":
        t = payload.saleman_tables["table1"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Tên Saleman (IBB)",
            "Thâm niên",
            f"Kế hoạch {product}",
            f"Thực hiện {product} lũy kế",
            "Cùng kỳ tháng trước",
            "So sánh cùng kỳ (%)",
            "Tỉ lệ hoàn thành (%)",
            "HĐ đã online",
            "HĐ bình thường",
            "HĐ đã chấm dứt",
        ] + [_fmt_date_short(d) for d in dates]
        rows = [
            [
                r["branch_code"],
                r["pkd_code"],
                r["saleman_name"],
                r["seniority"],
                r["plan"],
                r["total_pttb"],
                r.get("prev_total_pttb", 0),
                _fmt_optional_pct(r.get("pttb_mom_pct")),
                r["completion_rate"],
                r["online_count"],
                r["normal_count"],
                r["terminated_count"],
            ]
            + [r["daily"].get(d, 0) for d in dates]
            for r in t["rows"]
        ]
        tot = t["totals"]
        rows.append(
            [
                tot["branch_code"],
                tot["pkd_code"],
                tot["saleman_name"],
                tot["seniority"],
                tot["plan"],
                tot["total_pttb"],
                tot.get("prev_total_pttb", 0),
                _fmt_optional_pct(tot.get("pttb_mom_pct")),
                tot["completion_rate"],
                tot["online_count"],
                tot["normal_count"],
                tot["terminated_count"],
            ]
            + [tot["daily"].get(d, 0) for d in dates]
        )
        return "SM_1_PTTB", headers, rows

    if table_key == "sm_table2":
        t = payload.saleman_tables["table2"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Tên Saleman (IBB)",
            "Tổng PTTB",
            "HĐ bán HCM",
            "Tỉ lệ HCM (%)",
            "HĐ bán Tỉnh",
            "Tỉ lệ Tỉnh (%)",
            "% Tỉnh cùng kỳ (%)",
            "Chênh lệch % Tỉnh (%)",
            "Tỉnh bán nhiều nhất",
            "Chi tiết tất cả tỉnh",
        ]
        rows = [
            [
                r["branch_code"],
                r["pkd_code"],
                r["saleman_name"],
                r["total_pttb"],
                r["hcm_count"],
                r["hcm_pct"],
                r["province_count"],
                r["province_pct"],
                _fmt_optional_pct(r.get("prev_province_pct")),
                _fmt_optional_pct(r.get("province_pct_mom_diff")),
                _fmt_top_province(r["top_province"]),
                _fmt_all_provinces(r["all_provinces"]),
            ]
            for r in t["rows"]
        ]
        tot = t["totals"]
        rows.append(
            [
                tot["branch_code"],
                tot["pkd_code"],
                tot["saleman_name"],
                tot["total_pttb"],
                tot["hcm_count"],
                tot["hcm_pct"],
                tot["province_count"],
                tot["province_pct"],
                _fmt_optional_pct(tot.get("prev_province_pct")),
                _fmt_optional_pct(tot.get("province_pct_mom_diff")),
                _fmt_top_province(tot["top_province"]),
                _fmt_all_provinces(tot["all_provinces"]),
            ]
        )
        return "SM_2_HCM_Tinh", headers, rows

    if table_key == "sm_table3":
        t = payload.saleman_tables["table3"]
        month_headers = [
            "1 tháng (Trả sau)" if m == 1 else f"{m} tháng"
            for m in prepaid_cols
        ]
        headers = (
            ["Chi nhánh", "Phòng KD", "Tên Saleman (IBB)", "Tổng PTTB"]
            + month_headers
            + [
                "Tổng Trả trước",
                "Tỉ lệ Trả trước (%)",
                "Tỉ lệ Trả sau (%)",
                "% Trả sau cùng kỳ (%)",
                "Chênh lệch % Trả sau (%)",
            ]
        )
        rows = [
            [r["branch_code"], r["pkd_code"], r["saleman_name"], r["total_pttb"]]
            + [r["months"].get(str(m), 0) for m in prepaid_cols]
            + [
                r["prepaid_count"],
                r["prepaid_pct"],
                r["postpaid_pct"],
                _fmt_optional_pct(r.get("prev_postpaid_pct")),
                _fmt_optional_pct(r.get("postpaid_pct_mom_diff")),
            ]
            for r in t["rows"]
        ]
        tot = t["totals"]
        rows.append(
            [tot["branch_code"], tot["pkd_code"], tot["saleman_name"], tot["total_pttb"]]
            + [tot["months"].get(str(m), 0) for m in prepaid_cols]
            + [
                tot["prepaid_count"],
                tot["prepaid_pct"],
                tot["postpaid_pct"],
                _fmt_optional_pct(tot.get("prev_postpaid_pct")),
                _fmt_optional_pct(tot.get("postpaid_pct_mom_diff")),
            ]
        )
        return "SM_3_TraTruoc", headers, rows

    if table_key == "sm_table4":
        t = payload.saleman_tables["table4"]
        headers = [
            "Chi nhánh",
            "Phòng KD",
            "Tên Saleman (IBB)",
            "Tổng PTTB",
            "Tiền hòa mạng (VNĐ)",
            "Số tiền trả trước (VNĐ)",
            "Tổng doanh thu (VNĐ)",
            "Doanh thu BQ/HĐ (VNĐ)",
            "Tổng doanh thu cùng kỳ (VNĐ)",
            "So sánh DT cùng kỳ (%)",
        ]
        rows = [
            [
                r["branch_code"],
                r["pkd_code"],
                r["saleman_name"],
                r["total_pttb"],
                r["install_fee"],
                r["prepaid_amount"],
                r["total_revenue"],
                r["avg_revenue"],
                r.get("prev_total_revenue", 0),
                _fmt_optional_pct(r.get("revenue_mom_pct")),
            ]
            for r in t["rows"]
        ]
        tot = t["totals"]
        rows.append(
            [
                tot["branch_code"],
                tot["pkd_code"],
                tot["saleman_name"],
                tot["total_pttb"],
                tot["install_fee"],
                tot["prepaid_amount"],
                tot["total_revenue"],
                tot["avg_revenue"],
                tot.get("prev_total_revenue", 0),
                _fmt_optional_pct(tot.get("revenue_mom_pct")),
            ]
        )
        return "SM_4_DoanhThu", headers, rows

    if table_key == "sm_table5":
        t = payload.saleman_tables["table5"]
        headers = ["Chi nhánh", "Phòng KD", "Tên Saleman (IBB)"] + pkg_cols + ["Tổng cộng"]
        rows = [
            [r["branch_code"], r["pkd_code"], r["saleman_name"]]
            + [r["packages"].get(p, 0) for p in pkg_cols]
            + [r["total_pttb"]]
            for r in t["rows"]
        ]
        tot = t["totals"]
        rows.append(
            [tot["branch_code"], tot["pkd_code"], tot["saleman_name"]]
            + [tot["packages"].get(p, 0) for p in pkg_cols]
            + [tot["total_pttb"]]
        )
        return "SM_5_GoiDichVu", headers, rows

    if table_key in {"cn2026_table1", "cn2026_table2", "cn2026_table3", "cn2026_table4"}:
        sub_key = table_key.replace("cn2026_", "")
        t = (payload.cn2026 or {}).get(sub_key) or {}
        ytd_m = int(t.get("ytd_month") or 0)
        if str(payload.product).upper() == "FPL":
            sheet_names = {
                "cn2026_table1": "CN26_1_GrossFPL",
                "cn2026_table2": "CN26_2_RoiMangFPL",
                "cn2026_table3": "CN26_3_NetFPL",
                "cn2026_table4": "CN26_4_Extra",
            }
        else:
            sheet_names = {
                "cn2026_table1": "CN26_1_GrossINT",
                "cn2026_table2": "CN26_2_RoiMangINT",
                "cn2026_table3": "CN26_3_NetINT",
                "cn2026_table4": "CN26_4_Camera",
            }
        month_headers: List[str] = []
        for m in range(1, 13):
            month_headers.extend([f"T{m} TH", f"T{m} KH", f"T{m} HT (%)"])
        ytd_label = f"T{ytd_m}" if ytd_m > 0 else "YTD"
        headers = (
            [
                "Hạng",
                "Chi nhánh",
                "Mã CN",
                f"Lũy kế TH (T1-{ytd_label})",
                f"Lũy kế KH (T1-{ytd_label})",
                "Tỉ lệ HT Lũy kế (%)",
                "KH Cả năm 2026",
                "Tiến độ KH Năm 2026 (%)",
            ]
            + month_headers
        )

        def _cn_row_vals(r: Dict[str, Any], is_total: bool = False) -> List[Any]:
            m_cells: List[Any] = []
            months = r.get("months") or {}
            for m in range(1, 13):
                cell = months.get(f"T{m}") or {}
                m_cells.extend(
                    [
                        cell.get("actual") if cell.get("actual") is not None else "-",
                        cell.get("plan") if cell.get("plan") is not None else "-",
                        cell.get("rate") if cell.get("rate") is not None else "-",
                    ]
                )
            return [
                "" if is_total else (r.get("rank") if r.get("rank") is not None else "-"),
                r.get("branch_display", ""),
                r.get("branch_code", ""),
                r.get("ytd_actual", 0),
                r.get("ytd_plan", 0),
                r.get("ytd_rate") if r.get("ytd_rate") is not None else "-",
                r.get("year_plan", 0),
                r.get("year_progress_rate") if r.get("year_progress_rate") is not None else "-",
            ] + m_cells

        rows = [_cn_row_vals(r) for r in (t.get("rows") or [])]
        if t.get("totals"):
            rows.append(_cn_row_vals(t["totals"], is_total=True))
        return sheet_names[table_key], headers, rows

    if table_key == "cn2026_table5":
        c5 = (payload.cn2026 or {}).get("table5_chart") or {}
        ytd_m = int(c5.get("ytd_month") or 0)
        ytd_label = f"T1-T{ytd_m}" if ytd_m > 0 else "Y2026"
        headers = [
            "Chi nhánh",
            "Mã CN",
            f"Gross Internet CNQL ({ytd_label})",
            f"Gross FPT Play HĐ CNQL ({ytd_label})",
            f"Camera thiết bị CNQL ({ytd_label})",
        ]
        rows = [
            [
                r.get("branch_display", ""),
                r.get("branch_code", ""),
                r.get("ytd_gross_internet", 0),
                r.get("ytd_gross_fpt_play", 0),
                r.get("ytd_camera", 0),
            ]
            for r in (c5.get("rows") or [])
        ]
        tot = c5.get("totals") or {}
        if tot:
            rows.append(
                [
                    tot.get("branch_display", "HCM"),
                    tot.get("branch_code", "TỔNG HCM"),
                    tot.get("ytd_gross_internet", 0),
                    tot.get("ytd_gross_fpt_play", 0),
                    tot.get("ytd_camera", 0),
                ]
            )
        return "CN26_5_PTTB_CNQL", headers, rows

    raise ValueError(f"Mã bảng xuất không hợp lệ: {table_key}")


def _write_styled_sheet(wb: Workbook, sheet_name: str, headers: List[str], rows: List[List[Any]]) -> None:
    """Ghi một sheet vào Workbook với định dạng chuyên nghiệp (màu xanh dương đậm, border, auto-width)."""
    ws = wb.create_sheet(title=sheet_name[:31])

    header_fill = PatternFill(start_color="0F2A5F", end_color="0F2A5F", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    total_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
    subtotal_fill = PatternFill(start_color="FFF7ED", end_color="FFF7ED", fill_type="solid")
    bold_font = Font(name="Calibri", size=11, bold=True, color="0F172A")
    regular_font = Font(name="Calibri", size=10, color="1E293B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 28

    total_row_idx = len(rows) + 1
    for r_offset, row_values in enumerate(rows, start=2):
        ws.append(row_values)
        first_val = str(row_values[0]) if row_values else ""
        is_total = r_offset == total_row_idx
        is_subtotal = first_val.startswith("Tổng ") and not is_total

        for c_idx, val in enumerate(row_values, start=1):
            cell = ws.cell(row=r_offset, column=c_idx)
            cell.border = border
            cell.font = bold_font if (is_total or is_subtotal) else regular_font
            if is_total:
                cell.fill = total_fill
            elif is_subtotal:
                cell.fill = subtotal_fill

            if isinstance(val, (int, float)):
                header_text = headers[c_idx - 1]
                if "(%)" in header_text:
                    cell.number_format = "0.0"
                else:
                    cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    # Tự động căn độ rộng cột
    for col_idx, col_title in enumerate(headers, start=1):
        max_len = len(str(col_title))
        for r in rows[:200]:
            if col_idx - 1 < len(r):
                max_len = max(max_len, len(str(r[col_idx - 1])))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 11), 42)

    ws.freeze_panes = "C2"


ALL_TABLE_KEYS = [
    "pkd_table1",
    "pkd_table2",
    "pkd_table3",
    "pkd_table4",
    "sm_table1",
    "sm_table2",
    "sm_table3",
    "sm_table4",
    "sm_table5",
    "cn2026_table1",
    "cn2026_table2",
    "cn2026_table3",
    "cn2026_table4",
    "cn2026_table5",
]


def export_excel_bytes(payload: DashboardPayload, table_key: str = "all") -> bytes:
    """Xuất file Excel (.xlsx) cho toàn bộ bảng hoặc 1 bảng chỉ định."""
    wb = Workbook()
    # Xóa sheet mặc định ban đầu
    default_sheet = wb.active
    wb.remove(default_sheet)

    is_fpl = str(payload.product).upper() == "FPL"
    cn_locked = bool((payload.cn2026 or {}).get("locked"))
    if table_key == "all":
        if cn_locked:
            keys = ALL_TABLE_KEYS[:9]
        else:
            keys = ALL_TABLE_KEYS[:12] if is_fpl else ALL_TABLE_KEYS
    elif table_key == "pkd_all":
        keys = ALL_TABLE_KEYS[:4]
    elif table_key == "sm_all":
        keys = ALL_TABLE_KEYS[4:9]
    elif table_key == "cn2026_all":
        keys = ALL_TABLE_KEYS[9:12] if is_fpl else ALL_TABLE_KEYS[9:]
    else:
        keys = [table_key]

    for key in keys:
        sheet_name, headers, rows = build_table_matrix(payload, key)
        _write_styled_sheet(wb, sheet_name, headers, rows)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def export_csv_bytes(payload: DashboardPayload, table_key: str) -> bytes:
    """Xuất file CSV mã hóa UTF-8 with BOM để mở tiếng Việt chuẩn trên Microsoft Excel."""
    _, headers, rows = build_table_matrix(payload, table_key)
    text_io = io.StringIO()
    writer = csv.writer(text_io)
    writer.writerow(headers)
    writer.writerows(rows)
    return ("\ufeff" + text_io.getvalue()).encode("utf-8")
