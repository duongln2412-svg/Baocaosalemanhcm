"""Tầng đọc và chuẩn hóa dữ liệu từ Google Sheets (Service Account / CSV công khai / Demo).

Tuân thủ chặt chẽ các quy tắc chuẩn hóa dữ liệu:
- Trim khoảng trắng trên toàn bộ cột chuỗi
- Đồng nhất chữ hoa cho mã Chi nhánh, Phòng KD, CN Quản lý
- Tách mã Chi nhánh & số Phòng KD từ ký hiệu dạng SG01B1 -> (SG01, 1)
- Parse ngày định dạng dd/mm/yyyy (có hỗ trợ timestamp và yyyy-mm-dd)
- Ép kiểu số cho các cột tiền, kế hoạch, số tháng trả trước
- Xử lý ô trống/NaN an toàn, khử cột trùng tên (VD: cột 'Loại dịch vụ' xuất hiện 2 lần)
- Loại bỏ dòng trùng mã Hợp đồng nếu có
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pandas as pd

from app.config import Settings
from app.services.demo_data import generate_demo_raw_tables


# Các cột bắt buộc tối thiểu của bảng hợp đồng để không làm sập trang khi sheet thiếu cột
REQUIRED_CONTRACT_COLUMNS = [
    "CN Quản lý",
    "CN Bán",
    "Phòng kinh doanh",
    "Gói dịch vụ",
    "Hợp đồng",
    "Tình trạng",
    "Ngày tạo HĐ",
    "Ngày Online",
    "Ngày hủy dịch vụ",
    "Acc nhân viên bán",
    "Mã Nhân viên",
    "Tiền hòa mạng",
    "Số tháng trả trước",
    "Số tiền trả trước",
]


@dataclass
class LoadedDataset:
    """Bộ dữ liệu đã được đọc và chuẩn hóa hoàn chỉnh, sẵn sàng cho tầng tính toán."""

    plan_summary: pd.DataFrame
    saleman_plan: pd.DataFrame
    sales_int: pd.DataFrame
    sales_fpl: pd.DataFrame
    province_map: Dict[str, str]
    mode: str
    is_demo: bool = False
    spreadsheet_id: str = ""
    loaded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    warnings: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    cn_result_2026: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    cn_plan_2026: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    cnql_pttb_2026: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _cached_branches: Optional[List[str]] = field(default=None, repr=False, compare=False)
    _cached_date_bounds: Optional[Tuple[Optional[date], Optional[date]]] = field(default=None, repr=False, compare=False)


def _map_unique(series: pd.Series, fn: Callable[[Any], Any]) -> pd.Series:
    """Áp dụng hàm Python theo giá trị duy nhất để tăng tốc xử lý gấp nhiều lần trên DataFrame lớn."""
    if series.empty:
        return series
    unique_vals = series.unique().tolist()
    mapping = {val: fn(val) for val in unique_vals}
    return series.map(mapping)


def strip_accents(text: str) -> str:
    """Bỏ dấu tiếng Việt để so khớp chuỗi linh hoạt (trạng thái, tên cột)."""
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def normalize_key(text: Any) -> str:
    """Chuẩn hóa khóa so khớp chuỗi: trim, gom khoảng trắng, lowercase, bỏ dấu."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return ""
    cleaned = re.sub(r"\s+", " ", str(text).strip()).lower()
    return strip_accents(cleaned)


def normalize_code(value: Any) -> str:
    """Chuẩn hóa mã định danh (Chi nhánh, Phòng KD, CNQL): bỏ dấu tiếng Việt, trim + UPPERCASE (VD: TCĐT -> TCDT)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    cleaned = strip_accents(str(value).strip())
    return re.sub(r"\s+", "", cleaned).upper()


def normalize_branch_code(value: Any) -> str:
    """Chuẩn hóa mã chi nhánh: quy đổi HCM_01/HCM-1..HCM-16 -> SG01..SG16, HCM_TCDT/HCM-TCDT -> TCDT."""
    code = normalize_code(value)
    if not code:
        return ""
    if code in {"HCM_TCDT", "HCM-TCDT", "HCMTCDT"}:
        return "TCDT"
    match_hcm = re.match(r"^HCM[-_]?(\d{1,2})$", code)
    if match_hcm:
        return f"SG{int(match_hcm.group(1)):02d}"
    return code


def parse_branch_and_pkd(pkd_value: Any, fallback_branch: Any = "") -> Tuple[str, str, Optional[int]]:
    """Tách mã chi nhánh và số phòng từ ký hiệu Phòng KD (VD: SG01B1 -> ('SG01', 'SG01B1', 1))."""
    raw_pkd_str = str(pkd_value).strip() if pkd_value is not None else ""
    pkd_code = normalize_code(raw_pkd_str)
    branch_fallback = normalize_branch_code(fallback_branch)

    if pkd_code:
        # Khớp mẫu phổ biến: SG01B1, SG16B2, TCDTB1, HCM_01B3
        match = re.match(r"^([A-Z0-9_]+?)B(\d+)$", pkd_code)
        if match:
            branch = normalize_branch_code(match.group(1))
            room_no = int(match.group(2))
            return branch, f"{branch}B{room_no}", room_no
        # Khớp mẫu có gạch ngang hoặc khoảng trắng đã gom: SG01-P1, SG01_B2
        match_alt = re.match(r"^([A-Z0-9_]+?)[-_]?(?:B|P|PKD)(\d+)$", pkd_code)
        if match_alt:
            branch = normalize_branch_code(match_alt.group(1))
            room_no = int(match_alt.group(2))
            return branch, f"{branch}B{room_no}", room_no
        # Khớp mẫu chỉ ghi tên phòng ngắn (VD: B1, P1, PKD 1, Phòng kinh doanh 4) khi đã biết chi nhánh
        if branch_fallback:
            match_short = re.match(r"^(?:B|P|PKD|PHONG|PHONGKD|PHONGKINHDOANH)?(\d+)$", pkd_code)
            if match_short:
                room_no = int(match_short.group(1))
                return branch_fallback, f"{branch_fallback}B{room_no}", room_no
        # Giữ nguyên tên phòng đặc thù dễ đọc (VD: Phòng kỹ thuật, Ecom + Dịch thuật + Prepaid)
        branch = branch_fallback or pkd_code or "KHÁC"
        return branch, raw_pkd_str, None

    branch = branch_fallback or "KHÁC"
    pkd_final = branch if branch in {"HCM_ECOM", "HNI_ECOM"} else f"{branch}B0"
    return branch, pkd_final, None


ROOM_DVKH = "Phòng DVKH"
ROOM_KY_THUAT = "Phòng Kỹ Thuật"
ROOM_DOI_ECOM = "Đội Ecom"
ROOM_PREPAID = "Prepaid"
ROOM_KXD = "Phòng KXD"
SPLIT_PKD_ROOMS = (
    ROOM_DVKH,
    ROOM_KY_THUAT,
    ROOM_DOI_ECOM,
    ROOM_PREPAID,
    ROOM_KXD,
)
LEGACY_COMBINED_PKD = "Ecom + Dịch thuật + Prepaid"
ECOM_PREPAID_PKD = LEGACY_COMBINED_PKD
EXCLUDED_SALEMAN_PKDS = frozenset({*SPLIT_PKD_ROOMS, LEGACY_COMBINED_PKD})
_STANDARD_BRANCH_RE = re.compile(r"^(SG\d{2}|TCDT)$")


def is_standard_branch(code: str) -> bool:
    """Kiểm tra mã chi nhánh chuẩn (SG01..SG16, TCDT)."""
    return bool(_STANDARD_BRANCH_RE.match(code or ""))


def _classify_special_pkd_keyword(pkd_key: str) -> Optional[str]:
    """Phân loại tên phòng đặc thù theo từ khóa chuẩn hóa."""
    if not pkd_key:
        return None
    if (
        "dvkh" in pkd_key
        or "cus" in pkd_key
        or "giao dich" in pkd_key
        or "van phong" in pkd_key
    ):
        return ROOM_DVKH
    if "ky thuat" in pkd_key:
        return ROOM_KY_THUAT
    return None


def resolve_contract_org(
    pkd_value: Any,
    cn_ban_value: Any,
    cn_quan_ly_value: Any,
) -> Tuple[str, str, Optional[int]]:
    """Quy đổi Chi nhánh và Phòng KD cho từng hợp đồng theo quy tắc tách 5 phòng:

    - Đội Ecom: CN Bán là 'HNI_ECOM' hoặc 'HCM_ECOM' -> chi nhánh theo CN Quản lý.
    - Prepaid: CN Bán là 'HCM' -> chi nhánh theo CN Quản lý.
    - Phòng DVKH: gồm 'Phòng CUS', 'Quay giao dich' / 'Phòng giao dịch', 'Văn phòng'.
    - Phòng Kỹ Thuật: gồm 'Phòng kỹ thuật'.
    - Phòng KXD: các trường hợp không xác định được cả CN Bán chuẩn lẫn Phòng Kinh Doanh -> chi nhánh theo CN Quản lý.
    """
    cn_ban_norm = normalize_branch_code(cn_ban_value)
    cn_ql_norm = normalize_branch_code(cn_quan_ly_value)
    pkd_key = normalize_key(pkd_value)

    if cn_ban_norm in {"HCM_ECOM", "HNI_ECOM"}:
        target_branch = cn_ql_norm or cn_ban_norm or "KHÁC"
        return target_branch, ROOM_DOI_ECOM, None

    if cn_ban_norm == "HCM":
        target_branch = cn_ql_norm or "HCM"
        return target_branch, ROOM_PREPAID, None

    special_room = _classify_special_pkd_keyword(pkd_key)

    if is_standard_branch(cn_ban_norm):
        if special_room is not None:
            return cn_ban_norm, special_room, None
        branch, pkd, room_no = parse_branch_and_pkd(pkd_value, cn_ban_norm)
        if room_no is not None:
            return branch, pkd, room_no
        return branch, ROOM_KXD, None

    # Không xác định được CN Bán chuẩn (trống, KhácBO, HCMBO...)
    target_branch = cn_ql_norm or cn_ban_norm or "KHÁC"
    if special_room is not None:
        return target_branch, special_room, None
    return target_branch, ROOM_KXD, None


def format_pkd_label(pkd_code: str) -> str:
    """Chuyển SG01B1 thành nhãn dễ đọc 'Phòng KD 1 (SG01B1)'."""
    branch, code, room_no = parse_branch_and_pkd(pkd_code)
    if room_no is not None:
        return f"{code} (PKD {room_no})"
    return code or branch


def deduplicate_columns(columns: List[Any]) -> List[str]:
    """Khử tên cột trùng lặp (VD: 'Loại dịch vụ' xuất hiện 2 lần trong sheet hợp đồng)."""
    seen: Dict[str, int] = {}
    result: List[str] = []
    for idx, col in enumerate(columns):
        base = str(col).strip() if col is not None else ""
        if not base:
            base = f"Unnamed_{idx}"
        if base in seen:
            seen[base] += 1
            result.append(f"{base}_{seen[base]}")
        else:
            seen[base] = 1
            result.append(base)
    return result


def _strip_brackets_key(text: Any) -> str:
    """Chuẩn hóa khóa và bỏ dấu ngoặc đơn/vuông để khớp 'Tên IBB\\n(theo inside)' với 'Tên IBB theo inside'."""
    key = normalize_key(text)
    return re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", key)).strip()


def find_column(df: pd.DataFrame, candidates: List[str], exclude: Optional[List[str]] = None) -> Optional[str]:
    """Tìm tên cột thực tế trong DataFrame không phân biệt hoa/thường/dấu/xuống dòng."""
    if df.empty and len(df.columns) == 0:
        return None
    excluded_set = set(exclude or [])
    cols = [col for col in df.columns if col not in excluded_set]
    norm_map = {normalize_key(col): col for col in cols}
    plain_map = {_strip_brackets_key(col): col for col in cols}

    for cand in candidates:
        key = normalize_key(cand)
        if key in norm_map:
            return norm_map[key]
    for cand in candidates:
        pkey = _strip_brackets_key(cand)
        if pkey in plain_map:
            return plain_map[pkey]
    # Fallback tìm chứa từ khóa
    for cand in candidates:
        key = normalize_key(cand)
        for col_key, original in norm_map.items():
            if key and key in col_key:
                return original
    return None


def parse_vietnamese_number(value: Any) -> float:
    """Ép kiểu số an toàn cho cột tiền/số lượng từ Google Sheets (xử lý dấu phẩy, chấm, VNĐ)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text or text in {"-", "--", "N/A", "nan", "None", "#N/A", "#VALUE!"}:
        return 0.0
    # Loại bỏ ký hiệu tiền tệ và khoảng trắng
    text = re.sub(r"(?i)(vnđ|vnd|đ|₫|\s)", "", text)
    # Xử lý phân cách hàng nghìn theo chuẩn VN hoặc US
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # 1.234.567,89 -> 1234567.89
            text = text.replace(".", "").replace(",", ".")
        else:
            # 1,234,567.89 -> 1234567.89
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif "." in text:
        parts = text.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            text = text.replace(".", "")

    try:
        return float(text)
    except ValueError:
        return 0.0


def parse_vnd_amount(value: Any) -> float:
    """Ép kiểu tiền VNĐ: nếu Google Sheets rút gọn đơn vị nghìn đồng (VD: 300, 299, 612), tự nhân 1.000đ.

    Các giá trị đã đầy đủ đơn vị VNĐ (VD: 300.000, 1.000.000, 2.127.273) được giữ nguyên.
    """
    num = parse_vietnamese_number(value)
    if 0 < num < 10000:
        return round(num * 1000.0, 0)
    return num


def parse_vn_date_series(series: pd.Series) -> pd.Series:
    """Parse cột ngày hỗ trợ cả dd/mm/yyyy (VN) và m/d/yyyy (Google Sheets locale US).

    Tối ưu hiệu năng bằng cách chỉ parse các chuỗi ngày duy nhất rồi map ngược về Series gốc.
    """
    if series.empty:
        return pd.to_datetime(series, errors="coerce")

    cleaned = series.astype(str).str.strip()
    cleaned = cleaned.replace({"": pd.NA, "nan": pd.NA, "None": pd.NA, "NaT": pd.NA, "-": pd.NA})
    vc = cleaned.value_counts(dropna=True)
    if vc.empty:
        return pd.to_datetime(cleaned, errors="coerce")

    uniq_series = pd.Series(vc.index.astype(str), index=vc.index)
    weights = pd.Series(vc.values, index=vc.index)

    # Nếu chuỗi có dạng ISO yyyy-mm-dd thì parse trực tiếp theo dict giá trị duy nhất
    if uniq_series.str.match(r"^\d{4}-\d{1,2}-\d{1,2}").all():
        parsed_iso = pd.to_datetime(uniq_series, errors="coerce")
        ts_map = dict(zip(uniq_series.values, parsed_iso.values))
        return pd.to_datetime(cleaned.map(ts_map), errors="coerce")

    # Bước 1: Kiểm tra bằng chứng trực tiếp từ p1/p2/yyyy theo trọng số số lượng dòng
    extracted = uniq_series.str.extract(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})")
    p1 = pd.to_numeric(extracted[0], errors="coerce")
    p2 = pd.to_numeric(extracted[1], errors="coerce")
    dmy_evidence = int(weights.loc[(p1 > 12) & (p2 <= 12)].sum())
    mdy_evidence = int(weights.loc[(p2 > 12) & (p1 <= 12)].sum())

    if mdy_evidence > dmy_evidence:
        parsed_u = pd.to_datetime(uniq_series, dayfirst=False, errors="coerce", format="mixed")
        ts_map = dict(zip(uniq_series.values, parsed_u.values))
        return pd.to_datetime(cleaned.map(ts_map), errors="coerce")

    if dmy_evidence > mdy_evidence:
        parsed_u = pd.to_datetime(uniq_series, dayfirst=True, errors="coerce", format="mixed")
        ts_map = dict(zip(uniq_series.values, parsed_u.values))
        return pd.to_datetime(cleaned.map(ts_map), errors="coerce")

    parsed_dmy_u = pd.to_datetime(uniq_series, dayfirst=True, errors="coerce", format="mixed")
    parsed_mdy_u = pd.to_datetime(uniq_series, dayfirst=False, errors="coerce", format="mixed")

    valid_dmy = int(weights.loc[parsed_dmy_u.notna()].sum())
    valid_mdy = int(weights.loc[parsed_mdy_u.notna()].sum())

    chosen_u = parsed_dmy_u
    if valid_mdy > valid_dmy:
        chosen_u = parsed_mdy_u
    elif valid_dmy > valid_mdy:
        chosen_u = parsed_dmy_u
    elif valid_dmy > 0:
        dmy_valid = parsed_dmy_u.dropna()
        mdy_valid = parsed_mdy_u.dropna()
        dmy_ym = int((dmy_valid.dt.year * 100 + dmy_valid.dt.month).nunique())
        mdy_ym = int((mdy_valid.dt.year * 100 + mdy_valid.dt.month).nunique())
        if mdy_ym < dmy_ym:
            chosen_u = parsed_mdy_u
        elif dmy_ym == mdy_ym:
            dmy_expanded = pd.Series(dmy_valid.repeat(weights.loc[dmy_valid.index].astype(int).values))
            mdy_expanded = pd.Series(mdy_valid.repeat(weights.loc[mdy_valid.index].astype(int).values))
            span_dmy = (dmy_expanded.quantile(0.95) - dmy_expanded.quantile(0.05)).days
            span_mdy = (mdy_expanded.quantile(0.95) - mdy_expanded.quantile(0.05)).days
            if span_mdy < span_dmy:
                chosen_u = parsed_mdy_u

    ts_map = dict(zip(uniq_series.values, chosen_u.values))
    return pd.to_datetime(cleaned.map(ts_map), errors="coerce")


def normalize_contracts_df(
    raw_df: pd.DataFrame,
    product_label: str,
    warnings: List[str],
) -> pd.DataFrame:
    """Chuẩn hóa DataFrame hợp đồng INT hoặc FPL theo quy tắc nghiệp vụ."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(columns=REQUIRED_CONTRACT_COLUMNS)

    df = raw_df.copy()
    df.columns = deduplicate_columns(list(df.columns))

    # Trim khoảng trắng cho các cột dạng object/string
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].fillna("").astype(str).str.strip()

    # Ánh xạ linh hoạt các cột quan trọng về tên chuẩn
    canonical_aliases: Dict[str, List[str]] = {
        "CN Quản lý": ["CN Quản lý", "CNQL", "CN Quan ly"],
        "CN Bán": ["CN Bán", "CN Ban", "Chi nhánh bán", "Chi nhánh"],
        "Phòng kinh doanh": ["Phòng kinh doanh", "Phòng KD", "PKD"],
        "Gói dịch vụ": ["Gói dịch vụ", "Gói cước", "Goi dich vu"],
        "Hợp đồng": ["Hợp đồng", "Số hợp đồng", "Mã hợp đồng", "Hop dong"],
        "Tình trạng": ["Tình trạng", "Trạng thái", "Tinh trang"],
        "Ngày tạo HĐ": ["Ngày tạo HĐ", "Ngày tạo", "Ngay tao HD"],
        "Ngày Online": ["Ngày Online", "Ngày kích hoạt", "Ngay Online"],
        "Ngày hủy dịch vụ": ["Ngày hủy dịch vụ", "Ngày hủy", "Ngày chấm dứt", "Ngay huy dich vu"],
        "Acc nhân viên bán": [
            "Acc nhân viên bán",
            "Acc bán",
            "Tên IBB\n(theo inside)",
            "Tên IBB (theo inside)",
            "Tên IBB theo inside",
            "Acc nhan vien ban",
        ],
        "Mã Nhân viên": ["Mã Nhân viên", "Mã NV", "Ma nhan vien"],
        "Tiền hòa mạng": ["Tiền hòa mạng", "Phí hòa mạng", "Tien hoa mang"],
        "Số tháng trả trước": ["Số tháng trả trước", "Tháng trả trước", "So thang tra truoc"],
        "Số tiền trả trước": ["Số tiền trả trước", "Tiền trả trước", "So tien tra truoc"],
        "Đối tượng KH": ["Đối tượng KH", "Doi tuong KH", "Đối tượng khách hàng", "Customer Type"],
    }

    missing_cols: List[str] = []
    # Data FPL không có 2 cột tiền hòa mạng / tiền trả trước trên Google Sheet thực tế
    optional_for_fpl = {"Tiền hòa mạng", "Số tiền trả trước"}
    optional_all = {"Đối tượng KH"}
    for canonical, aliases in canonical_aliases.items():
        if canonical not in df.columns:
            found = find_column(df, aliases)
            if found:
                df[canonical] = df[found]
            else:
                df[canonical] = ""
                if canonical not in optional_all and not (product_label == "FPL" and canonical in optional_for_fpl):
                    missing_cols.append(canonical)

    if missing_cols:
        warnings.append(
            f"Sheet {product_label} thiếu cột chuẩn ({', '.join(missing_cols)}); hệ thống đã tự điền giá trị rỗng để tránh lỗi."
        )

    # Loại bỏ dòng hoàn toàn trống (không có cả Hợp đồng lẫn Ngày tạo HĐ)
    non_empty_mask = (df["Hợp đồng"].astype(str).str.strip() != "") | (
        df["Ngày tạo HĐ"].astype(str).str.strip() != ""
    )
    df = df.loc[non_empty_mask].copy()

    # Loại bỏ dòng trùng mã hợp đồng (chỉ deduplicate khi có mã hợp đồng không rỗng)
    df["_contract_key"] = df["Hợp đồng"].astype(str).str.strip().str.upper()
    has_contract_id = df["_contract_key"] != ""
    before_dedup = len(df)
    dedup_with_id = df.loc[has_contract_id].drop_duplicates(subset=["_contract_key"], keep="last")
    without_id = df.loc[~has_contract_id]
    df = pd.concat([dedup_with_id, without_id], ignore_index=True)
    removed = before_dedup - len(df)
    if removed > 0:
        warnings.append(f"Đã loại bỏ {removed} dòng trùng mã hợp đồng ở dữ liệu {product_label}.")

    # Chuẩn hóa mã Chi nhánh & Phòng KD theo bảng tra cứu bộ ba duy nhất
    org_cache: Dict[Tuple[str, str, str], Tuple[str, str, Optional[int]]] = {}
    branch_list: List[str] = []
    pkd_list: List[str] = []
    room_list: List[Optional[int]] = []
    for pkd, cn_ban, cn_ql in zip(df["Phòng kinh doanh"], df["CN Bán"], df["CN Quản lý"]):
        key = (pkd, cn_ban, cn_ql)
        res = org_cache.get(key)
        if res is None:
            res = resolve_contract_org(pkd, cn_ban, cn_ql)
            org_cache[key] = res
        branch_list.append(res[0])
        pkd_list.append(res[1])
        room_list.append(res[2])

    df["branch_code"] = branch_list
    df["pkd_code"] = pkd_list
    df["pkd_room_no"] = room_list

    df["cnql_code"] = _map_unique(df["CN Quản lý"], normalize_code)
    df["package_name"] = df["Gói dịch vụ"].astype(str).str.strip().replace("", "Chưa phân loại")
    df["customer_type"] = (
        df["Đối tượng KH"]
        .astype(str)
        .str.strip()
        .replace({"": "Chưa xác định", "nan": "Chưa xác định", "None": "Chưa xác định"})
    )

    # Chuẩn hóa ngày (dd/mm/yyyy)
    df["created_dt"] = parse_vn_date_series(df["Ngày tạo HĐ"])
    df["online_dt"] = parse_vn_date_series(df["Ngày Online"])
    df["cancel_dt"] = parse_vn_date_series(df["Ngày hủy dịch vụ"])

    # Quy tắc phân loại tình trạng hợp đồng:
    # - HĐ đã online: có giá trị hợp lệ ở cột "Ngày Online"
    # - HĐ bình thường: cột "Tình trạng" = bình thường
    # - HĐ đã chấm dứt: cột "Tình trạng" chứa chấm dứt/hủy/thanh lý/ngưng HOẶC có "Ngày hủy dịch vụ"
    status_norm = _map_unique(df["Tình trạng"], normalize_key)
    df["is_online"] = df["online_dt"].notna() | (
        df["Ngày Online"].astype(str).str.strip().isin(["", "nan", "None", "-"]) == False
    )
    df["is_normal"] = status_norm.isin(["binh thuong", "normal", "hoat dong binh thuong"])
    df["is_terminated"] = (
        df["cancel_dt"].notna()
        | status_norm.str.contains(r"cham dut|huy|thanh ly|ngung|da huy", regex=True, na=False)
    )

    # Quy tắc trả trước / trả sau: dựa vào cột "Số tháng trả trước", ô trống = 1 tháng
    def _parse_prepaid_months(val: Any) -> int:
        num = parse_vietnamese_number(val)
        if num <= 1:
            return 1
        return int(round(num))

    df["prepaid_months"] = _map_unique(df["Số tháng trả trước"], _parse_prepaid_months)
    df["is_prepaid"] = df["prepaid_months"] > 1

    # Quy tắc doanh thu: ép kiểu tiền VNĐ (tự quy đổi đơn vị nghìn đồng x 1.000đ cho Tiền hòa mạng & Tiền trả trước)
    df["install_fee"] = _map_unique(df["Tiền hòa mạng"], parse_vnd_amount)
    df["prepaid_amount"] = _map_unique(df["Số tiền trả trước"], parse_vnd_amount)
    df["total_revenue"] = df["install_fee"] + df["prepaid_amount"]

    # Chuẩn hóa khóa nhân viên bán hàng để khớp với sheet chi nhánh ("Tên IBB theo inside")
    df["saleman_raw"] = df["Acc nhân viên bán"].astype(str).str.strip()
    empty_acc = df["saleman_raw"] == ""
    df.loc[empty_acc, "saleman_raw"] = df.loc[empty_acc, "Mã Nhân viên"].astype(str).str.strip()
    df.loc[df["saleman_raw"] == "", "saleman_raw"] = "Chưa xác định"
    df["saleman_key"] = _map_unique(df["saleman_raw"], normalize_key)
    df["emp_code_key"] = _map_unique(df["Mã Nhân viên"], normalize_key)

    return df


def normalize_province_map(raw_df: pd.DataFrame) -> Dict[str, str]:
    """Chuẩn hóa bảng mã tỉnh (gid=269859099) thành dict {MÃ_TỈNH: Tên tỉnh}."""
    if raw_df is None or raw_df.empty:
        return {}
    df = raw_df.copy()
    df.columns = deduplicate_columns(list(df.columns))

    code_col = find_column(df, ["Mã CNQL", "Mã tỉnh", "Ký hiệu", "CN Quản lý", "Mã", "Code"])
    name_col = find_column(df, ["Tên tỉnh", "Tỉnh", "Tỉnh/Thành phố", "Tỉnh thành", "Name"])

    if not code_col or not name_col:
        if len(df.columns) >= 2:
            code_col = df.columns[0]
            name_col = df.columns[1]
        else:
            return {}

    mapping: Dict[str, str] = {}
    # Nếu tab Mã Tỉnh không có dòng tiêu đề (dòng đầu là dữ liệu như ['AGA', 'An Giang']), giữ lại cặp đầu tiên
    if (
        len(df.columns) >= 2
        and re.match(r"^[A-Z]{2,5}$", normalize_code(code_col))
        and normalize_key(code_col) not in {"ma", "code", "ky hieu", "ma tinh"}
    ):
        mapping[normalize_code(code_col)] = str(name_col).strip()

    for code, name in zip(df[code_col], df[name_col]):
        c = normalize_code(code)
        n = str(name).strip() if name is not None and not (isinstance(name, float) and pd.isna(name)) else ""
        if c and n:
            mapping[c] = n
    return mapping


def _is_summary_row_label(value: Any) -> bool:
    """Nhận diện các dòng Tổng / Tổng cộng / Total trong bảng Google Sheets để bỏ qua khi cộng dồn."""
    key = normalize_key(value)
    if not key:
        return False
    if key in {"tong", "tong cong", "tong chi nhanh", "total", "subtotal", "cong", "grand total"}:
        return True
    return key.startswith("tong ") or key.startswith("total ") or key.startswith("subtotal ")


def normalize_plan_summary(raw_df: pd.DataFrame) -> pd.DataFrame:
    """Chuẩn hóa bảng Tổng hợp kế hoạch của các Chi nhánh và Phòng KD (gid=171964806).

    Quy tắc chuẩn:
    - Số kế hoạch Phòng Kinh Doanh lấy ưu tiên theo cột G (index 6) của sheet gid=171964806.
    - Nếu là DataFrame gọn (< 7 cột, VD dữ liệu test), tự động tìm theo tên cột Kế hoạch INT.
    - Bỏ qua các dòng tiêu đề phụ / dòng tổng cộng chi nhánh để tránh cộng trùng.
    """
    empty_cols = ["branch_code", "pkd_code", "plan_int", "plan_fpl"]
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(columns=empty_cols)

    df = raw_df.copy()
    df.columns = deduplicate_columns(list(df.columns))

    branch_col = find_column(df, ["Chi nhánh", "CN Bán", "CN", "Branch"])
    pkd_col = find_column(df, ["Phòng Kinh Doanh", "Phòng KD", "PKD", "Mã phòng"])

    # Quy tắc cột G (cột thứ 7, index 6) trên sheet gid=171964806
    col_g = df.columns[6] if len(df.columns) >= 7 else None
    if col_g and col_g not in {branch_col, pkd_col}:
        int_col: Optional[str] = col_g
    else:
        int_col = find_column(df, ["Kế hoạch INT", "KH INT", "Kế hoạch", "Chỉ tiêu", "INT", "Plan INT"])

    fpl_exclude = [c for c in (branch_col, pkd_col, int_col) if c]
    fpl_col = find_column(df, ["Kế hoạch FPL", "KH FPL", "Plan FPL", "FPL"], exclude=fpl_exclude)

    has_non_empty_pkd = bool(
        pkd_col and df[pkd_col].astype(str).str.strip().ne("").any()
    )

    rows: List[Dict[str, Any]] = []
    last_branch = ""
    for _, row in df.iterrows():
        raw_branch = str(row[branch_col]).strip() if branch_col and row[branch_col] is not None else ""
        raw_pkd = str(row[pkd_col]).strip() if pkd_col and row[pkd_col] is not None else ""

        if raw_branch and not _is_summary_row_label(raw_branch):
            last_branch = raw_branch

        # Bỏ qua dòng tổng cộng hoặc dòng trống
        if _is_summary_row_label(raw_branch) or _is_summary_row_label(raw_pkd):
            continue
        if not raw_branch and not raw_pkd:
            continue
        # Nếu bảng có cột Phòng KD nhưng dòng này bỏ trống Phòng KD (thường là dòng tổng chi nhánh) -> bỏ qua
        if has_non_empty_pkd and not raw_pkd:
            continue

        branch_code, pkd_code, _ = parse_branch_and_pkd(raw_pkd, raw_branch or last_branch)
        plan_int = int(round(parse_vietnamese_number(row[int_col]))) if int_col else 0
        plan_fpl = int(round(parse_vietnamese_number(row[fpl_col]))) if fpl_col else 0

        rows.append(
            {
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "plan_int": max(0, plan_int),
                "plan_fpl": max(0, plan_fpl),
            }
        )

    if not rows:
        return pd.DataFrame(columns=empty_cols)

    out = pd.DataFrame(rows)
    return out.groupby(["branch_code", "pkd_code"], as_index=False)[["plan_int", "plan_fpl"]].sum()


def normalize_saleman_plan(raw_df: pd.DataFrame, default_branch: str = "") -> pd.DataFrame:
    """Chuẩn hóa danh sách kế hoạch nhân viên từ các sheet chi nhánh (SG01, SG02, ...).

    Tên saleman lấy theo cột 'Tên IBB\\n(theo inside)' (hỗ trợ cả có/không xuống dòng và ngoặc đơn).
    """
    empty_cols = [
        "branch_code",
        "pkd_code",
        "saleman_name",
        "saleman_key",
        "acc_key",
        "emp_code_key",
        "seniority",
        "plan_int",
        "plan_fpl",
    ]
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(columns=empty_cols)

    df = raw_df.copy()
    df.columns = deduplicate_columns(list(df.columns))

    name_col = find_column(
        df,
        [
            "Tên IBB\n(theo inside)",
            "Tên IBB (theo inside)",
            "Tên IBB(theo inside)",
            "Tên IBB theo inside",
            "Tên IBB",
            "Tên saleman",
            "Họ tên",
            "Nhân viên",
        ],
    )
    if not name_col:
        return pd.DataFrame(columns=empty_cols)

    branch_col = find_column(
        df,
        ["Đơn vị\n(theo PS)", "Đơn vị (theo PS)", "Đơn vị", "Chi nhánh", "CN Bán", "CN"],
        exclude=[name_col],
    )
    pkd_excludes = [c for c in (name_col, branch_col) if c]
    pkd_col = find_column(
        df,
        ["Phòng\n(theo PS)", "Phòng (theo PS)", "Phòng KD", "Phòng kinh doanh", "PKD", "Phòng", "Team"],
        exclude=pkd_excludes,
    )
    acc_col = find_column(df, ["Acc nhân viên bán", "Acc", "Account"], exclude=[name_col])
    emp_col = find_column(df, ["Mã Nhân viên", "Mã NV", "Code"], exclude=[name_col])
    sen_col = find_column(df, ["Thâm niên", "Tham nien"], exclude=[name_col])
    int_col = find_column(df, ["Kế hoạch INT", "KH INT", "INT"], exclude=[name_col])
    fpl_col = find_column(df, ["Kế hoạch FPL", "KH FPL", "FPL"], exclude=[name_col])

    rows: List[Dict[str, Any]] = []
    last_branch = default_branch
    name_header_key = normalize_key(name_col)

    for _, row in df.iterrows():
        raw_name = str(row[name_col]).strip() if row[name_col] is not None else ""
        if (
            not raw_name
            or _is_summary_row_label(raw_name)
            or normalize_key(raw_name) in {"nan", "none", name_header_key}
        ):
            continue

        raw_branch = str(row[branch_col]).strip() if branch_col and row[branch_col] is not None else ""
        if raw_branch and not _is_summary_row_label(raw_branch):
            last_branch = raw_branch

        raw_pkd = str(row[pkd_col]).strip() if pkd_col and row[pkd_col] is not None else ""
        branch_code, pkd_code, _ = parse_branch_and_pkd(raw_pkd, raw_branch or last_branch or default_branch)

        raw_acc = str(row[acc_col]).strip() if acc_col and row[acc_col] is not None else ""
        raw_emp = str(row[emp_col]).strip() if emp_col and row[emp_col] is not None else ""
        raw_sen = str(row[sen_col]).strip() if sen_col and row[sen_col] is not None else "—"
        if raw_sen in {"", "nan", "None"}:
            raw_sen = "—"

        rows.append(
            {
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "saleman_name": raw_name,
                "saleman_key": normalize_key(raw_name),
                "acc_key": normalize_key(raw_acc),
                "emp_code_key": normalize_key(raw_emp),
                "seniority": raw_sen,
                "plan_int": max(0, int(round(parse_vietnamese_number(row[int_col])))) if int_col else 0,
                "plan_fpl": max(0, int(round(parse_vietnamese_number(row[fpl_col])))) if fpl_col else 0,
            }
        )

    if not rows:
        return pd.DataFrame(columns=empty_cols)

    return pd.DataFrame(rows)


_HEADER_KEYWORDS = (
    "chi nhanh",
    "phong kinh doanh",
    "phong kd",
    "pkd",
    "ke hoach",
    "ten ibb",
    "tham nien",
    "hop dong",
    "ngay tao",
    "cn quan ly",
    "cn ban",
    "ma tinh",
    "ten tinh",
    "goi dich vu",
    "tinh trang",
    "tien hoa mang",
    "acc nhan vien",
    "so thang tra truoc",
    "so tien tra truoc",
)


def rows_to_dataframe(values: List[List[Any]]) -> pd.DataFrame:
    """Chuyển dữ liệu thô dạng 2D (từ gspread hoặc csv.reader) thành DataFrame chuẩn header.

    Tự động dò dòng tiêu đề trong 15 dòng đầu dựa theo từ khóa cột nghiệp vụ
    để tránh nhận nhầm các dòng tiêu đề báo cáo phía trên.
    """
    if not values:
        return pd.DataFrame()

    header_idx = 0
    best_score = -1
    for idx, row in enumerate(values[:15]):
        norm_cells = [normalize_key(c) for c in row if str(c).strip()]
        if not norm_cells:
            continue
        score = sum(
            1
            for cell in norm_cells
            if any(kw in cell for kw in _HEADER_KEYWORDS)
        )
        if score > best_score:
            best_score = score
            header_idx = idx

    if best_score < 2:
        for idx, row in enumerate(values[:15]):
            if sum(1 for cell in row if str(cell).strip()) >= 2:
                header_idx = idx
                break

    data_start = header_idx + 1
    raw_headers = list(values[header_idx])
    # Hỗ trợ tiêu đề 2 dòng gộp ô (VD: gid=171964806 có dòng 1: Chi nhánh | Phòng Kinh Doanh | ... | Kế hoạch Tháng 12, dòng 2: '' | '' | ... | Kế hoạch INT | Kế hoạch FPL)
    if header_idx + 1 < len(values):
        sub_row = values[header_idx + 1]
        sub_first_two_empty = (
            len(sub_row) >= 2
            and not str(sub_row[0]).strip()
            and not str(sub_row[1]).strip()
            and str(raw_headers[0]).strip() != ""
        )
        sub_has_keywords = any(
            any(kw in normalize_key(c) for kw in _HEADER_KEYWORDS)
            for c in sub_row
            if str(c).strip()
        )
        if sub_first_two_empty and sub_has_keywords:
            width_merge = max(len(raw_headers), len(sub_row))
            merged: List[str] = []
            for i in range(width_merge):
                top_v = str(raw_headers[i]).strip() if i < len(raw_headers) and raw_headers[i] is not None else ""
                sub_v = str(sub_row[i]).strip() if i < len(sub_row) and sub_row[i] is not None else ""
                merged.append(sub_v or top_v)
            raw_headers = merged
            data_start = header_idx + 2

    headers = deduplicate_columns(raw_headers)
    data_rows = values[data_start:]
    if not data_rows:
        return pd.DataFrame(columns=headers)

    width = len(headers)
    padded = [
        (["" if c is None else str(c) for c in r] + [""] * width)[:width]
        for r in data_rows
    ]
    return pd.DataFrame(padded, columns=headers)


_MONTH_COLS_2026 = [f"T{m}" for m in range(1, 13)]


def parse_2026_number(value: Any) -> Optional[int]:
    """Parse số liệu trên các sheet Kết Quả / Kế hoạch / CNQL 2026.

    Google Sheet đặt locale vi_VN nên số nhập theo dạng Mỹ (2,506; 1,42; 10,8)
    bị hiểu dấu phẩy là thập phân; cần nhân 1.000 khi có phần thập phân để khôi phục
    đúng số nguyên (VD: '1,42' -> 1420, '2,506' -> 2506, '193' -> 193, '-' -> None).
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        if fval != int(fval):
            return int(round(fval * 1000.0))
        return int(fval)

    text = str(value).strip()
    if not text or text in {"-", "--", "—", "N/A", "nan", "None", "#N/A"}:
        return None
    text = text.replace(" ", "")

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # 1.234,56 -> số VN thật
            text = text.replace(".", "").replace(",", ".")
            return int(round(float(text)))
        # 1,234.56 -> US
        text = text.replace(",", "")
        return int(round(float(text)))

    if "," in text:
        after = text.split(",", 1)[1]
        if 1 <= len(after) <= 3:
            return int(round(float(text.replace(",", ".")) * 1000.0))
        return int(round(float(text.replace(",", ""))))

    if "." in text:
        after = text.split(".", 1)[1]
        if 1 <= len(after) <= 3:
            return int(round(float(text) * 1000.0))
        return int(round(float(text.replace(".", ""))))

    try:
        return int(round(float(text)))
    except ValueError:
        return None


def parse_multi_section_2026_sheet(rows: List[List[Any]]) -> Dict[str, Dict[str, Any]]:
    """Đọc các bảng xếp dọc (Gross/Rời mạng/Net/Camera) trong gid=495710582, 476746333, 102241602."""
    sections: Dict[str, Dict[str, Any]] = {}
    if not rows:
        return sections

    idx = 0
    total_rows = len(rows)
    while idx < total_rows:
        row = rows[idx]
        first_cell = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
        # Tìm hàng tiêu đề cột: 'Chi nhánh' | 'T1' .. 'T12'
        if normalize_key(first_cell) == "chi nhanh" and len(row) >= 13:
            # Tên bảng thường nằm ở dòng ngay phía trên (cột B hoặc ô khác rỗng đầu tiên)
            section_title = ""
            if idx > 0:
                prev_row = rows[idx - 1]
                for cell in prev_row:
                    txt = str(cell).strip() if cell is not None else ""
                    if txt:
                        section_title = txt
                        break
            if not section_title:
                section_title = f"Section_{idx}"

            # Ánh xạ cột T1..T12 -> chỉ số cột
            col_map: Dict[str, int] = {}
            for col_i, h in enumerate(row):
                h_norm = str(h).strip().upper() if h is not None else ""
                if re.match(r"^T([1-9]|1[0-2])$", h_norm):
                    col_map[h_norm] = col_i

            parsed_branches: List[Dict[str, Any]] = []
            parsed_total: Optional[Dict[str, Any]] = None

            r_idx = idx + 1
            while r_idx < total_rows:
                d_row = rows[r_idx]
                b_raw = str(d_row[0]).strip() if len(d_row) > 0 and d_row[0] is not None else ""
                if not b_raw:
                    break
                b_norm = normalize_key(b_raw)
                if b_norm == "chi nhanh":
                    break

                months: Dict[str, Optional[int]] = {}
                for m_name in _MONTH_COLS_2026:
                    c_i = col_map.get(m_name)
                    raw_val = d_row[c_i] if c_i is not None and c_i < len(d_row) else None
                    months[m_name] = parse_2026_number(raw_val)

                y_sum = sum(v for v in months.values() if v is not None)
                entry = {
                    "branch_display": b_raw,
                    "branch_code": normalize_branch_code(b_raw),
                    "months": months,
                    "y2026": y_sum,
                }
                if b_raw.strip().upper() == "HCM":
                    parsed_total = entry
                else:
                    parsed_branches.append(entry)
                r_idx += 1

            sec_key = normalize_key(section_title)
            sections[sec_key] = {
                "title": section_title,
                "rows": parsed_branches,
                "total": parsed_total,
            }
            idx = r_idx
            continue
        idx += 1

    return sections


class GoogleSheetsLoader:
    """Trình đọc dữ liệu Google Sheets hỗ trợ Service Account, CSV public và Demo."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def load(self) -> LoadedDataset:
        """Tải và chuẩn hóa toàn bộ dữ liệu theo chế độ cấu hình trong .env."""
        mode = self.settings.data_source_mode.strip().lower()
        warnings: List[str] = []

        if mode == "demo":
            return self._load_demo(warnings=warnings)

        try:
            if mode == "service_account":
                return self._load_via_service_account(warnings=warnings)
            if mode == "csv_public":
                return self._load_via_public_csv(warnings=warnings)
            raise ValueError(
                f"DATA_SOURCE_MODE='{mode}' không hợp lệ. Chỉ chấp nhận: service_account, csv_public, demo."
            )
        except Exception as exc:
            friendly_msg = self._build_friendly_error(mode, exc)
            if self.settings.fallback_to_demo_on_error:
                warnings.append(f"{friendly_msg} Hệ thống tạm thời hiển thị dữ liệu mẫu (DEMO).")
                dataset = self._load_demo(warnings=warnings)
                dataset.error_message = friendly_msg
                return dataset
            # Trả về dataset rỗng kèm thông báo lỗi thân thiện — không làm sập trang
            return LoadedDataset(
                plan_summary=pd.DataFrame(columns=["branch_code", "pkd_code", "plan_int", "plan_fpl"]),
                saleman_plan=pd.DataFrame(
                    columns=[
                        "branch_code", "pkd_code", "saleman_name", "saleman_key",
                        "acc_key", "emp_code_key", "seniority", "plan_int", "plan_fpl",
                    ]
                ),
                sales_int=pd.DataFrame(columns=REQUIRED_CONTRACT_COLUMNS),
                sales_fpl=pd.DataFrame(columns=REQUIRED_CONTRACT_COLUMNS),
                province_map={},
                mode=mode,
                is_demo=False,
                spreadsheet_id=self.settings.google_spreadsheet_id,
                warnings=warnings,
                error_message=friendly_msg,
            )

    def _build_friendly_error(self, mode: str, exc: Exception) -> str:
        """Chuyển lỗi kỹ thuật sang thông báo tiếng Việt rõ ràng hướng dẫn người dùng xử lý."""
        detail = str(exc)
        if mode == "service_account":
            if "No such file" in detail or "không tồn tại" in detail:
                return (
                    f"Không tìm thấy file khóa Service Account ({self.settings.google_service_account_file}). "
                    "Hãy kiểm tra lại đường dẫn GOOGLE_SERVICE_ACCOUNT_FILE trong file .env."
                )
            if "403" in detail or "PERMISSION_DENIED" in detail or "SpreadsheetNotFound" in detail:
                return (
                    "Service Account chưa được cấp quyền xem Google Sheet. "
                    "Hãy mở Google Sheet -> Chia sẻ -> thêm email Service Account với quyền Người xem (Viewer)."
                )
            return f"Lỗi kết nối Google Sheets qua Service Account: {detail}"

        if mode == "csv_public":
            if "đăng nhập" in detail.lower() or "html" in detail.lower():
                return (
                    "Google Sheet đang ở chế độ riêng tư (yêu cầu đăng nhập Google). "
                    "Hãy bật chia sẻ 'Bất kỳ ai có đường liên kết đều có thể xem' hoặc chuyển sang chế độ service_account."
                )
            return f"Không thể tải CSV từ Google Sheets: {detail}"

        return f"Lỗi đọc dữ liệu: {detail}"

    def _apply_staged_overlay(
        self,
        raw_df: pd.DataFrame,
        product: str,
        warnings: List[str],
    ) -> pd.DataFrame:
        """Nếu có bản upload tạm local (chưa ghi được lên Google Sheets), tự gộp & lọc trùng giữ mới nhất."""
        from app.services.sheets_uploader import load_staged_raw_df, merge_and_deduplicate_contracts

        staged_df = load_staged_raw_df(product)  # type: ignore[arg-type]
        if staged_df is None or staged_df.empty:
            return raw_df
        merged, _ = merge_and_deduplicate_contracts(raw_df, staged_df)
        warnings.append(
            f"Đang áp dụng dữ liệu Data {product} đã upload & lọc trùng tại máy (chưa ghi trực tiếp lên Google Sheets)."
        )
        return merged

    def _load_demo(self, warnings: List[str]) -> LoadedDataset:
        raw = generate_demo_raw_tables()
        raw_int = self._apply_staged_overlay(raw["sales_int"], "INT", warnings)
        raw_fpl = self._apply_staged_overlay(raw["sales_fpl"], "FPL", warnings)
        demo_branches = ["HCM-1", "HCM-2", "HCM-3", "HCM-4"]
        demo_res_rows: List[List[Any]] = []
        demo_plan_rows: List[List[Any]] = []
        demo_cnql_rows: List[List[Any]] = []
        headers = ["Chi nhánh"] + _MONTH_COLS_2026 + ["Y2026"]

        for sec_idx, title in enumerate(
            [
                "Gross Internet (CN bán)",
                "Rời mạng Internet (CNQL)",
                "Net Internet (CN bán)",
                "Camera (thiết bị) theo CN bán",
            ]
        ):
            demo_res_rows.extend([["", title], headers])
            demo_plan_rows.extend([["", title], headers])
            for b_i, b_name in enumerate(demo_branches):
                if title.startswith("Rời mạng") and b_name == "HCM-TCDT":
                    continue
                base_plan = (1200 - b_i * 150) if sec_idx != 1 else (600 - b_i * 60)
                plans = [base_plan + ((m * 17) % 80) for m in range(1, 13)]
                actuals = [int(round(p * (1.06 if (b_i + m) % 2 == 0 else 0.92))) for m, p in enumerate(plans[:11], start=1)] + ["-"]
                demo_plan_rows.append([b_name] + [str(v) for v in plans] + [str(sum(plans))])
                demo_res_rows.append([b_name] + [str(v) for v in actuals] + [str(sum(x for x in actuals[:-1] if isinstance(x, int)))])

        for title in [
            "Gross Internet CNQL",
            "Gross FPT Play theo Hợp đồng CNQL",
            "Camera (thiết bị) CNQL",
        ]:
            demo_cnql_rows.extend([["", title], headers])
            for b_i, b_name in enumerate(demo_branches):
                vals = [900 - b_i * 110 + (m * 11) for m in range(1, 12)] + ["-"]
                demo_cnql_rows.append([b_name] + [str(v) for v in vals] + [str(sum(x for x in vals[:-1] if isinstance(x, int)))])

        return LoadedDataset(
            plan_summary=normalize_plan_summary(raw["plan_summary"]),
            saleman_plan=normalize_saleman_plan(raw["saleman_plan"]),
            sales_int=normalize_contracts_df(raw_int, "INT", warnings),
            sales_fpl=normalize_contracts_df(raw_fpl, "FPL", warnings),
            province_map=normalize_province_map(raw["province_map"]),
            mode="demo",
            is_demo=True,
            spreadsheet_id=self.settings.google_spreadsheet_id,
            warnings=warnings,
            cn_result_2026=parse_multi_section_2026_sheet(demo_res_rows),
            cn_plan_2026=parse_multi_section_2026_sheet(demo_plan_rows),
            cnql_pttb_2026=parse_multi_section_2026_sheet(demo_cnql_rows),
        )

    def _load_via_service_account(self, warnings: List[str]) -> LoadedDataset:
        """Kết nối trực tiếp Google Sheets bằng gspread + Service Account."""
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets.readonly",
            "https://www.googleapis.com/auth/drive.readonly",
        ]

        if self.settings.google_service_account_json.strip():
            info = json.loads(self.settings.google_service_account_json)
            creds = Credentials.from_service_account_info(info, scopes=scopes)
        else:
            sa_path = Path(self.settings.google_service_account_file)
            if not sa_path.exists():
                raise FileNotFoundError(f"File khóa Service Account không tồn tại: {sa_path}")
            creds = Credentials.from_service_account_file(str(sa_path), scopes=scopes)

        client = gspread.authorize(creds)
        spreadsheet = client.open_by_key(self.settings.google_spreadsheet_id)
        worksheets = spreadsheet.worksheets()
        by_gid = {str(ws.id): ws for ws in worksheets}
        by_title = {ws.title.strip().upper(): ws for ws in worksheets}

        def _ws_to_df(ws: Any) -> pd.DataFrame:
            return rows_to_dataframe(ws.get_all_values())

        def _read_by_gid(gid: str, label: str) -> pd.DataFrame:
            ws = by_gid.get(str(gid))
            if ws is None:
                warnings.append(f"Không tìm thấy tab {label} (gid={gid}) trong Google Sheet.")
                return pd.DataFrame()
            return _ws_to_df(ws)

        raw_plan = _read_by_gid(self.settings.gid_plan_summary, "Tổng hợp kế hoạch")
        raw_int = _read_by_gid(self.settings.gid_sales_int, "Kết quả bán hàng INT")
        raw_fpl = _read_by_gid(self.settings.gid_sales_fpl, "Kết quả bán hàng FPL")
        raw_prov = _read_by_gid(self.settings.gid_province_map, "Bảng mã tỉnh")

        def _read_sections_by_gid(gid: str, label: str) -> Dict[str, Dict[str, Any]]:
            ws = by_gid.get(str(gid))
            if ws is None:
                warnings.append(f"Không tìm thấy tab {label} (gid={gid}) trong Google Sheet.")
                return {}
            return parse_multi_section_2026_sheet(ws.get_all_values())

        cn_result_2026 = _read_sections_by_gid(self.settings.gid_cn_result, "Kết Quả CN Bán 2026")
        cn_plan_2026 = _read_sections_by_gid(self.settings.gid_cn_plan, "Kế hoạch CN 2026")
        cnql_pttb_2026 = _read_sections_by_gid(self.settings.gid_cnql_pttb, "PTTB theo CNQL 2026")

        # Đọc toàn bộ các sheet chi nhánh (SG01, SG02..., TCDT/TCĐT, hoặc HCM_01...)
        saleman_frames: List[pd.DataFrame] = []
        target_branches = {normalize_code(b) for b in self.settings.branch_sheet_list}
        for title_upper, ws in by_title.items():
            title_norm = normalize_code(title_upper)
            if title_norm in target_branches or re.match(r"^(SG\d{2}|HCM_\d{2}|TCDT)$", title_norm):
                raw_branch_df = _ws_to_df(ws)
                norm_sm = normalize_saleman_plan(raw_branch_df, default_branch=title_norm)
                if not norm_sm.empty:
                    saleman_frames.append(norm_sm)

        if not saleman_frames:
            warnings.append("Chưa đọc được dữ liệu kế hoạch nhân viên từ các tab chi nhánh.")
            saleman_plan_df = normalize_saleman_plan(pd.DataFrame())
        else:
            saleman_plan_df = pd.concat(saleman_frames, ignore_index=True)

        raw_int = self._apply_staged_overlay(raw_int, "INT", warnings)
        raw_fpl = self._apply_staged_overlay(raw_fpl, "FPL", warnings)

        return LoadedDataset(
            plan_summary=normalize_plan_summary(raw_plan),
            saleman_plan=saleman_plan_df,
            sales_int=normalize_contracts_df(raw_int, "INT", warnings),
            sales_fpl=normalize_contracts_df(raw_fpl, "FPL", warnings),
            province_map=normalize_province_map(raw_prov),
            mode="service_account",
            is_demo=False,
            spreadsheet_id=self.settings.google_spreadsheet_id,
            warnings=warnings,
            cn_result_2026=cn_result_2026,
            cn_plan_2026=cn_plan_2026,
            cnql_pttb_2026=cnql_pttb_2026,
        )

    def _load_via_public_csv(self, warnings: List[str]) -> LoadedDataset:
        """Đọc song song toàn bộ các tab qua URL export CSV công khai dùng connection pool keep-alive."""
        base_url = (
            f"https://docs.google.com/spreadsheets/d/"
            f"{self.settings.google_spreadsheet_id}/export?format=csv&gid="
        )
        limits = httpx.Limits(max_connections=12, max_keepalive_connections=12)

        with httpx.Client(follow_redirects=True, timeout=30.0, limits=limits) as client:
            def _fetch_csv_rows(gid: str, label: str) -> List[List[str]]:
                url = f"{base_url}{gid}"
                resp = client.get(url)
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "").lower()
                sample_head = resp.text[:300].lower()
                if "text/html" in content_type or "<html" in sample_head or "accounts.google.com" in str(resp.url):
                    raise PermissionError(
                        f"Tab '{label}' (gid={gid}) trả về trang HTML đăng nhập thay vì CSV."
                    )
                return list(csv.reader(io.StringIO(resp.text)))

            def _fetch_csv(gid: str, label: str) -> pd.DataFrame:
                return rows_to_dataframe(_fetch_csv_rows(gid, label))

            branch_gids = dict(self.settings.branch_sheet_gid_map)
            # Nếu .env chưa khai báo BRANCH_SHEET_GIDS, tự động dò gid các tab chi nhánh từ trang htmlview
            if not branch_gids:
                try:
                    html_url = f"https://docs.google.com/spreadsheets/d/{self.settings.google_spreadsheet_id}/htmlview"
                    r_html = client.get(html_url)
                    if r_html.status_code == 200:
                        discovered = re.findall(
                            r'items\.push\(\{name:\s*"([^"]+)",\s*pageUrl:\s*"[^"]*gid=(\d+)"',
                            r_html.text,
                        )
                        target_branches = {normalize_code(b) for b in self.settings.branch_sheet_list}
                        for raw_name, tab_gid in discovered:
                            code_norm = normalize_branch_code(raw_name)
                            if code_norm in target_branches or re.match(r"^(SG\d{2}|HCM_\d{2}|TCDT)$", code_norm):
                                branch_gids[code_norm] = tab_gid
                except Exception:
                    pass

            # Tải song song toàn bộ sheet chính, sheet 2026 và các sheet chi nhánh
            with ThreadPoolExecutor(max_workers=8) as pool:
                fut_plan = pool.submit(_fetch_csv, self.settings.gid_plan_summary, "Tổng hợp kế hoạch")
                fut_int = pool.submit(_fetch_csv, self.settings.gid_sales_int, "Kết quả bán hàng INT")
                fut_fpl = pool.submit(_fetch_csv, self.settings.gid_sales_fpl, "Kết quả bán hàng FPL")
                fut_prov = pool.submit(_fetch_csv, self.settings.gid_province_map, "Bảng mã tỉnh")
                fut_cn_res = pool.submit(_fetch_csv_rows, self.settings.gid_cn_result, "Kết Quả CN Bán 2026")
                fut_cn_plan = pool.submit(_fetch_csv_rows, self.settings.gid_cn_plan, "Kế hoạch CN 2026")
                fut_cnql = pool.submit(_fetch_csv_rows, self.settings.gid_cnql_pttb, "PTTB theo CNQL 2026")
                branch_futures = [
                    (branch_code, gid, pool.submit(_fetch_csv, gid, f"Chi nhánh {branch_code}"))
                    for branch_code, gid in branch_gids.items()
                ]

                raw_plan = fut_plan.result()
                raw_int = fut_int.result()
                raw_fpl = fut_fpl.result()
                raw_prov = fut_prov.result()

                def _resolve_sections_future(fut: Any, gid: str, label: str) -> Dict[str, Dict[str, Any]]:
                    try:
                        return parse_multi_section_2026_sheet(fut.result())
                    except Exception as exc:
                        warnings.append(f"Không đọc được tab '{label}' (gid={gid}): {exc}")
                        return {}

                cn_result_2026 = _resolve_sections_future(fut_cn_res, self.settings.gid_cn_result, "Kết Quả CN Bán 2026")
                cn_plan_2026 = _resolve_sections_future(fut_cn_plan, self.settings.gid_cn_plan, "Kế hoạch CN 2026")
                cnql_pttb_2026 = _resolve_sections_future(fut_cnql, self.settings.gid_cnql_pttb, "PTTB theo CNQL 2026")

                saleman_frames: List[pd.DataFrame] = []
                for branch_code, gid, fut in branch_futures:
                    try:
                        raw_sm = fut.result()
                        norm_sm = normalize_saleman_plan(raw_sm, default_branch=branch_code)
                        if not norm_sm.empty:
                            saleman_frames.append(norm_sm)
                    except Exception as exc:
                        warnings.append(f"Không đọc được tab chi nhánh {branch_code} (gid={gid}): {exc}")

        if not branch_gids:
            warnings.append(
                "Chế độ csv_public chưa cấu hình BRANCH_SHEET_GIDS trong .env nên kế hoạch từng saleman sẽ là 0 "
                "(hoặc chuyển sang service_account để tự động đọc tất cả tab chi nhánh)."
            )

        saleman_plan_df = (
            pd.concat(saleman_frames, ignore_index=True)
            if saleman_frames
            else normalize_saleman_plan(pd.DataFrame())
        )

        raw_int = self._apply_staged_overlay(raw_int, "INT", warnings)
        raw_fpl = self._apply_staged_overlay(raw_fpl, "FPL", warnings)

        # Chuẩn hóa song song INT & FPL trên các nhân CPU khả dụng
        int_warnings: List[str] = []
        fpl_warnings: List[str] = []
        with ThreadPoolExecutor(max_workers=2) as norm_pool:
            fut_norm_int = norm_pool.submit(normalize_contracts_df, raw_int, "INT", int_warnings)
            fut_norm_fpl = norm_pool.submit(normalize_contracts_df, raw_fpl, "FPL", fpl_warnings)
            sales_int_df = fut_norm_int.result()
            sales_fpl_df = fut_norm_fpl.result()
        warnings.extend(int_warnings)
        warnings.extend(fpl_warnings)

        return LoadedDataset(
            plan_summary=normalize_plan_summary(raw_plan),
            saleman_plan=saleman_plan_df,
            sales_int=sales_int_df,
            sales_fpl=sales_fpl_df,
            province_map=normalize_province_map(raw_prov),
            mode="csv_public",
            is_demo=False,
            spreadsheet_id=self.settings.google_spreadsheet_id,
            warnings=warnings,
            cn_result_2026=cn_result_2026,
            cn_plan_2026=cn_plan_2026,
            cnql_pttb_2026=cnql_pttb_2026,
        )
