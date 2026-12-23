"""Tầng tính toán nghiệp vụ Báo cáo Kinh doanh (PTTB, Tỉ lệ, Trạng thái, HCM/Tỉnh, Trả trước, Doanh thu).

Toàn bộ công thức nghiệp vụ tập trung tại module này để dễ bảo trì và kiểm thử đơn vị.
"""

from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date, timedelta
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.models.schemas import (
    DashboardMeta,
    DashboardPayload,
    DataSourceStatus,
    DateBasisType,
    KPISummary,
    ProductType,
)
from app.services.sheets_loader import (
    ECOM_PREPAID_PKD,
    EXCLUDED_SALEMAN_PKDS,
    LoadedDataset,
    ROOM_DOI_ECOM,
    ROOM_DVKH,
    ROOM_KXD,
    ROOM_KY_THUAT,
    ROOM_PREPAID,
    format_pkd_label,
    normalize_code,
    normalize_key,
)


def _safe_pct(numerator: float, denominator: float) -> float:
    """Tính phần trăm làm tròn 1 chữ số thập phân, tránh chia cho 0."""
    if not denominator or denominator <= 0:
        return 0.0
    return round((float(numerator) / float(denominator)) * 100.0, 1)


def _shift_prev_month(d: date) -> date:
    """Lùi ngày về đúng ngày tương ứng của tháng trước (xử lý an toàn ngày cuối tháng)."""
    year = d.year
    month = d.month - 1
    if month == 0:
        year -= 1
        month = 12
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def _calc_mom_pct(current: float, previous: float) -> Optional[float]:
    """Tính % tăng/giảm so với cùng kỳ tháng trước; trả None nếu cùng kỳ = 0."""
    if not previous or previous <= 0:
        return None
    return round(((float(current) - float(previous)) / float(previous)) * 100.0, 1)


def _calc_pct_point_diff(current_pct: float, previous_pct: Optional[float]) -> Optional[float]:
    """Tính chênh lệch điểm % (kỳ này - cùng kỳ); trả None nếu cùng kỳ không có dữ liệu."""
    if previous_pct is None:
        return None
    return round(float(current_pct) - float(previous_pct), 1)


_EMPTY_ENRICHED_COLS = [
    "branch_code", "pkd_code", "cnql_code", "package_name", "customer_type", "created_date_str",
    "is_online", "is_normal", "is_terminated", "prepaid_months", "is_prepaid",
    "install_fee", "prepaid_amount", "total_revenue", "saleman_raw",
    "saleman_key", "emp_code_key", "is_hcm", "province_code", "province_name",
]


def _filter_and_enrich_contracts(
    raw_contracts: Optional[pd.DataFrame],
    selected_branches: List[str],
    d_from: date,
    d_to: date,
    province_map: Dict[str, str],
    date_basis: DateBasisType = "created",
) -> pd.DataFrame:
    """Lọc hợp đồng theo chi nhánh & mốc thời gian (vectorized Timestamp trước khi copy) rồi gắn nhãn HCM/Tỉnh."""
    dt_col = "online_dt" if date_basis == "online" else "created_dt"
    if raw_contracts is not None and not raw_contracts.empty and dt_col in raw_contracts.columns:
        ts_from = pd.Timestamp(d_from)
        ts_to_excl = pd.Timestamp(d_to + timedelta(days=1))
        s_dt = raw_contracts[dt_col]
        mask = s_dt.notna() & (s_dt >= ts_from) & (s_dt < ts_to_excl)
        if selected_branches:
            mask = mask & raw_contracts["branch_code"].isin(selected_branches)
        df = raw_contracts.loc[mask].copy()
    else:
        df = pd.DataFrame()

    if not df.empty:
        df["created_date_str"] = df[dt_col].dt.strftime("%Y-%m-%d")
        contract_keys = df["_contract_key"].tolist() if "_contract_key" in df.columns else [""] * len(df)
        prov_cache: Dict[Tuple[str, str], Tuple[bool, str, str]] = {}
        is_hcm_list: List[bool] = []
        pcode_list: List[str] = []
        pname_list: List[str] = []
        for code, ck in zip(df["cnql_code"], contract_keys):
            ck_prefix = str(ck).strip()[:4] if ck else ""
            c_key = (str(code), ck_prefix)
            info = prov_cache.get(c_key)
            if info is None:
                info = _resolve_province_info(code, province_map, contract_code=ck_prefix)
                prov_cache[c_key] = info
            is_hcm_list.append(info[0])
            pcode_list.append(info[1])
            pname_list.append(info[2])
        df["is_hcm"] = is_hcm_list
        df["province_code"] = pcode_list
        df["province_name"] = pname_list
        return df

    return pd.DataFrame(columns=_EMPTY_ENRICHED_COLS)


def get_available_branches(dataset: LoadedDataset) -> List[str]:
    """Lấy danh sách tất cả chi nhánh hiện có trong dữ liệu kế hoạch và hợp đồng (có memo hóa trên dataset)."""
    cached = getattr(dataset, "_cached_branches", None)
    if cached is not None:
        return cached
    branches = set()
    for df in (dataset.plan_summary, dataset.saleman_plan, dataset.sales_int, dataset.sales_fpl):
        if df is not None and not df.empty and "branch_code" in df.columns:
            branches.update(
                b for b in df["branch_code"].dropna().astype(str).unique().tolist() if b and b != "KHÁC"
            )
    # Sắp xếp tự nhiên: SG01..SG16 rồi TCDT rồi các mã khác
    def _sort_key(code: str) -> Tuple[int, str]:
        if code.startswith("SG"):
            return (0, code.zfill(6))
        if code.startswith("HCM_"):
            return (1, code.zfill(8))
        if code == "TCDT":
            return (2, code)
        return (3, code)

    result = sorted(branches, key=_sort_key)
    dataset._cached_branches = result
    return result


def get_date_bounds(dataset: LoadedDataset) -> Tuple[Optional[date], Optional[date]]:
    """Tìm mốc ngày tạo HĐ nhỏ nhất và lớn nhất trên cả INT và FPL (có memo hóa trên dataset)."""
    cached = getattr(dataset, "_cached_date_bounds", None)
    if cached is not None:
        return cached
    mins: List[date] = []
    maxs: List[date] = []
    for df in (dataset.sales_int, dataset.sales_fpl):
        if df is not None and not df.empty and "created_dt" in df.columns:
            valid = df["created_dt"].dropna()
            if not valid.empty:
                mins.append(valid.min().date())
                maxs.append(valid.max().date())
    result = (min(mins), max(maxs)) if mins else (None, None)
    dataset._cached_date_bounds = result
    return result


def build_status(dataset: LoadedDataset, cache_ttl_seconds: int = 300) -> DataSourceStatus:
    """Tạo đối tượng trạng thái kết nối dữ liệu trả về cho giao diện."""
    from app.services.sheets_uploader import get_staged_products

    return DataSourceStatus(
        mode=dataset.mode,
        is_demo=dataset.is_demo,
        spreadsheet_id=dataset.spreadsheet_id,
        last_loaded_at=dataset.loaded_at,
        cache_ttl_seconds=cache_ttl_seconds,
        warnings=list(dataset.warnings),
        error_message=dataset.error_message,
        record_counts={
            "plan_pkd": int(len(dataset.plan_summary)),
            "salemen": int(len(dataset.saleman_plan)),
            "contracts_int": int(len(dataset.sales_int)),
            "contracts_fpl": int(len(dataset.sales_fpl)),
            "provinces": int(len(dataset.province_map)),
        },
        staged_products=get_staged_products(),
    )


def build_meta(dataset: LoadedDataset, cache_ttl_seconds: int = 300) -> DashboardMeta:
    """Xây dựng siêu dữ liệu (danh sách chi nhánh, mốc ngày mặc định) cho bộ lọc."""
    min_dt, max_dt = get_date_bounds(dataset)
    today = date.today()
    if max_dt:
        default_to = max_dt
        month_start = date(max_dt.year, max_dt.month, 1)
        default_from = max(min_dt, month_start) if min_dt else month_start
    else:
        default_to = today
        default_from = date(today.year, today.month, 1)

    return DashboardMeta(
        branches=get_available_branches(dataset),
        min_date=min_dt.isoformat() if min_dt else None,
        max_date=max_dt.isoformat() if max_dt else None,
        default_date_from=default_from.isoformat(),
        default_date_to=default_to.isoformat(),
        status=build_status(dataset, cache_ttl_seconds=cache_ttl_seconds),
    )


_CNQL_FALLBACK_NAMES: Dict[str, str] = {
    "AGG": "An Giang",
    "BDG": "Bình Dương",
    "BDH": "Bình Định",
    "BGC": "Bắc Giang",
    "BLU": "Bạc Liêu",
    "BNH": "Bắc Ninh",
    "BPC": "Bình Phước",
    "BTE": "Bến Tre",
    "BTN": "Bình Thuận",
    "CBG": "Cao Bằng",
    "CMU": "Cà Mau",
    "CTO": "Cần Thơ",
    "DBN": "Điện Biên",
    "DKG": "Đắk Nông",
    "DLK": "Đắk Lắk",
    "DNG": "Đà Nẵng",
    "DNI": "Đồng Nai",
    "DTP": "Đồng Tháp",
    "GLI": "Gia Lai",
    "HBH": "Hòa Bình",
    "HDG": "Hải Dương",
    "HGG": "Hà Giang",
    "HNM": "Hà Nam",
    "HNI": "Hà Nội",
    "HPG": "Hải Phòng",
    "HTH": "Hà Tĩnh",
    "HUE": "Thừa Thiên Huế",
    "HUG": "Hậu Giang",
    "HYN": "Hưng Yên",
    "KGG": "Kiên Giang",
    "KHA": "Khánh Hòa",
    "KTM": "Kon Tum",
    "LAN": "Long An",
    "LCI": "Lào Cai",
    "LDG": "Lâm Đồng",
    "LSN": "Lạng Sơn",
    "NAN": "Nghệ An",
    "NBH": "Ninh Bình",
    "NDH": "Nam Định",
    "NTN": "Ninh Thuận",
    "PTO": "Phú Thọ",
    "PYN": "Phú Yên",
    "QBH": "Quảng Bình",
    "QNH": "Quảng Ninh",
    "QNM": "Quảng Nam",
    "QNI": "Quảng Ngãi",
    "QTI": "Quảng Trị",
    "SLA": "Sơn La",
    "STG": "Sóc Trăng",
    "TBH": "Thái Bình",
    "TGG": "Tiền Giang",
    "THA": "Thanh Hóa",
    "TNH": "Tây Ninh",
    "TNI": "Tây Ninh",
    "TNN": "Thái Nguyên",
    "TQG": "Tuyên Quang",
    "TVH": "Trà Vinh",
    "VLG": "Vĩnh Long",
    "VPC": "Vĩnh Phúc",
    "VTU": "Bà Rịa - Vũng Tàu",
    "YBI": "Yên Bái",
}


def _resolve_province_info(
    cnql_code: str,
    province_map: Dict[str, str],
    contract_code: str = "",
) -> Tuple[bool, str, str]:
    """Phân loại bán HCM hay bán tỉnh theo cột 'CN Quản lý'.

    Quy tắc:
    - Nếu CN Quản lý bắt đầu bằng 'HCM_' -> Bán HCM
    - Ngược lại -> Bán tỉnh, quy đổi mã sang tên tỉnh bằng bảng mã tỉnh (gid=269859099)
      (hỗ trợ khớp trực tiếp CNQL, tách hậu tố '_01', tiền tố 3 ký tự mã Hợp đồng, và fallback CNQL chuẩn).
    """
    code = normalize_code(cnql_code)
    if code.startswith("HCM_"):
        return True, code, "TP. Hồ Chí Minh"
    if not code:
        return False, "KHÁC", "Chưa xác định"

    base_code = code.split("_", 1)[0]
    contract_prefix = normalize_code(contract_code)[:3]

    name = (
        province_map.get(code)
        or province_map.get(base_code)
        or (province_map.get(contract_prefix) if contract_prefix else None)
        or _CNQL_FALLBACK_NAMES.get(base_code)
        or code
    )
    return False, base_code, name


def _build_date_columns(
    df: pd.DataFrame,
    date_from: date,
    date_to: date,
) -> List[str]:
    """Tạo danh sách cột ngày (YYYY-MM-DD) để hiển thị PTTB theo từng ngày.

    Nếu khoảng chọn <= 35 ngày: hiển thị đầy đủ mọi ngày liên tục.
    Nếu > 35 ngày: chỉ hiển thị những ngày có phát sinh hợp đồng để bảng gọn, dễ đọc.
    """
    span = (date_to - date_from).days + 1
    if 0 < span <= 35:
        return [(date_from + timedelta(days=i)).isoformat() for i in range(span)]
    if df.empty or "created_date_str" not in df.columns:
        return []
    return sorted(d for d in df["created_date_str"].dropna().unique().tolist() if d)


def _build_province_breakdown(
    sub_df: pd.DataFrame,
    province_map: Dict[str, str],
) -> Tuple[int, int, Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Tính số lượng bán HCM, bán tỉnh, TOP tỉnh và danh sách đầy đủ các tỉnh."""
    if sub_df.empty:
        return 0, 0, None, []

    hcm_count = int(sub_df["is_hcm"].sum())
    prov_df = sub_df.loc[~sub_df["is_hcm"]]
    prov_count = int(len(prov_df))

    if prov_df.empty:
        return hcm_count, 0, None, []

    counter: Counter[Tuple[str, str]] = Counter()
    for code, name in zip(prov_df["province_code"], prov_df["province_name"]):
        counter[(code, name)] += 1

    all_provinces = [
        {"code": code, "name": name, "count": cnt}
        for (code, name), cnt in counter.most_common()
    ]
    top_province = all_provinces[0] if all_provinces else None
    return hcm_count, prov_count, top_province, all_provinces


def _extract_saleman_aliases(key_text: str) -> List[str]:
    """Sinh các khóa khớp bổ sung (tên đầy đủ, phần trước '@', phần trong ngoặc '(...)')."""
    k = str(key_text).strip()
    if not k:
        return []
    aliases = [k]
    if "@" in k:
        aliases.append(k.split("@", 1)[0].strip())
    for inside in re.findall(r"\(([^)]+)\)", k):
        cleaned = inside.strip()
        if cleaned:
            aliases.append(cleaned)
    before_paren = re.sub(r"\([^)]*\)", "", k).strip()
    if before_paren and before_paren != k:
        aliases.append(before_paren)
    return aliases


def _match_salemen_contracts(
    contracts: pd.DataFrame,
    saleman_plan: pd.DataFrame,
    plan_col: str,
    prev_contracts: Optional[pd.DataFrame] = None,
) -> Tuple[pd.DataFrame, Dict[str, Dict[str, Any]], pd.DataFrame]:
    """Khớp hợp đồng kỳ hiện tại và cùng kỳ tháng trước với danh sách nhân viên trong sheet chi nhánh."""
    roster: Dict[str, Dict[str, Any]] = {}
    branch_key_index: Dict[Tuple[str, str], str] = {}
    key_index: Dict[str, str] = {}

    if saleman_plan is not None and not saleman_plan.empty:
        for idx, b_code, pkd_code, s_name, sen, plan_val, s_key, a_key, e_key in zip(
            saleman_plan.index,
            saleman_plan["branch_code"],
            saleman_plan["pkd_code"],
            saleman_plan["saleman_name"],
            saleman_plan["seniority"],
            saleman_plan[plan_col],
            saleman_plan["saleman_key"],
            saleman_plan["acc_key"],
            saleman_plan["emp_code_key"],
        ):
            sid = f"PLAN_{idx}"
            b_str = str(b_code)
            info = {
                "saleman_id": sid,
                "branch_code": b_str,
                "pkd_code": pkd_code,
                "saleman_name": s_name,
                "seniority": sen or "—",
                "plan": int(plan_val or 0),
            }
            roster[sid] = info

            for raw_k in (s_key, a_key, e_key):
                for alias in _extract_saleman_aliases(str(raw_k)):
                    branch_key_index.setdefault((b_str, alias), sid)
                    key_index.setdefault(alias, sid)

    sid_memo: Dict[Tuple[str, str, str, str, str, bool], Optional[str]] = {}

    def _resolve_sid(
        row_branch: str,
        row_pkd: str,
        s_key: str,
        e_key: str,
        raw_name: str,
        allow_create_adhoc: bool,
    ) -> Optional[str]:
        memo_key = (row_branch, row_pkd, s_key, e_key, raw_name, allow_create_adhoc)
        if memo_key in sid_memo:
            return sid_memo[memo_key]

        cands = _extract_saleman_aliases(s_key) + _extract_saleman_aliases(e_key)
        for cand in cands:
            sid = branch_key_index.get((row_branch, cand))
            if sid:
                sid_memo[memo_key] = sid
                return sid
        for cand in cands:
            sid = key_index.get(cand)
            if sid:
                sid_memo[memo_key] = sid
                return sid

        clean_raw = raw_name.strip() or "Chưa xác định"
        adhoc_sid = f"ADHOC_{row_branch}_{row_pkd}_{normalize_key(clean_raw)}"
        if adhoc_sid in roster:
            sid_memo[memo_key] = adhoc_sid
            return adhoc_sid
        if allow_create_adhoc:
            roster[adhoc_sid] = {
                "saleman_id": adhoc_sid,
                "branch_code": row_branch,
                "pkd_code": row_pkd,
                "saleman_name": clean_raw,
                "seniority": "—",
                "plan": 0,
            }
            sid_memo[memo_key] = adhoc_sid
            return adhoc_sid
        sid_memo[memo_key] = None
        return None

    if contracts.empty:
        enriched = contracts.assign(matched_saleman_id=pd.Series(dtype=str))
    else:
        matched_ids = [
            _resolve_sid(
                str(b).strip(),
                str(p),
                str(sk).strip(),
                str(ek).strip(),
                str(sr).strip() or "Chưa xác định",
                True,
            ) or ""
            for b, p, sk, ek, sr in zip(
                contracts["branch_code"],
                contracts["pkd_code"],
                contracts["saleman_key"],
                contracts["emp_code_key"],
                contracts["saleman_raw"],
            )
        ]
        enriched = contracts.copy()
        enriched["matched_saleman_id"] = matched_ids

    if prev_contracts is None or prev_contracts.empty:
        prev_base = prev_contracts if prev_contracts is not None else contracts.iloc[0:0]
        prev_enriched = prev_base.assign(matched_saleman_id=pd.Series(dtype=str))
    else:
        prev_ids = [
            _resolve_sid(
                str(b).strip(),
                str(p),
                str(sk).strip(),
                str(ek).strip(),
                str(sr).strip() or "Chưa xác định",
                False,
            ) or ""
            for b, p, sk, ek, sr in zip(
                prev_contracts["branch_code"],
                prev_contracts["pkd_code"],
                prev_contracts["saleman_key"],
                prev_contracts["emp_code_key"],
                prev_contracts["saleman_raw"],
            )
        ]
        prev_enriched = prev_contracts.copy()
        prev_enriched["matched_saleman_id"] = prev_ids

    return enriched, roster, prev_enriched


def build_dashboard_payload(
    dataset: LoadedDataset,
    product: ProductType = "INT",
    branches: Optional[List[str]] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    cache_ttl_seconds: int = 300,
    date_basis: DateBasisType = "created",
) -> DashboardPayload:
    """Tính toán toàn bộ KPI, 4 bảng Tab Phòng KD, 5 bảng Tab Saleman và dữ liệu biểu đồ."""
    meta = build_meta(dataset, cache_ttl_seconds=cache_ttl_seconds)
    eff_from = date_from or date.fromisoformat(meta.default_date_from)
    eff_to = date_to or date.fromisoformat(meta.default_date_to)
    if eff_from > eff_to:
        eff_from, eff_to = eff_to, eff_from

    selected_branches = [normalize_code(b) for b in (branches or []) if normalize_code(b)]
    plan_col = "plan_int" if product == "INT" else "plan_fpl"
    raw_contracts = dataset.sales_int if product == "INT" else dataset.sales_fpl

    # 1. Lọc bảng kế hoạch theo chi nhánh
    plan_pkd_df = dataset.plan_summary.copy()
    saleman_plan_df = dataset.saleman_plan.copy()
    if selected_branches:
        if not plan_pkd_df.empty:
            plan_pkd_df = plan_pkd_df.loc[plan_pkd_df["branch_code"].isin(selected_branches)].copy()
        if not saleman_plan_df.empty:
            saleman_plan_df = saleman_plan_df.loc[saleman_plan_df["branch_code"].isin(selected_branches)].copy()

    # Nếu sheet Tổng hợp kế hoạch (gid=171964806) chưa có dữ liệu nhưng sheet chi nhánh có, tổng hợp từ saleman_plan
    if plan_pkd_df.empty and not saleman_plan_df.empty:
        plan_pkd_df = (
            saleman_plan_df.groupby(["branch_code", "pkd_code"], as_index=False)[["plan_int", "plan_fpl"]].sum()
        )
    elif (
        not plan_pkd_df.empty
        and not saleman_plan_df.empty
        and int(plan_pkd_df["plan_fpl"].sum()) == 0
        and int(saleman_plan_df["plan_fpl"].sum()) > 0
    ):
        # Trường hợp gid=171964806 cột G chỉ chứa kế hoạch INT, tự bổ sung kế hoạch FPL theo từng PKD từ sheet chi nhánh
        fpl_by_pkd = (
            saleman_plan_df.groupby(["branch_code", "pkd_code"], as_index=False)["plan_fpl"]
            .sum()
            .rename(columns={"plan_fpl": "_sm_plan_fpl"})
        )
        plan_pkd_df = plan_pkd_df.merge(fpl_by_pkd, on=["branch_code", "pkd_code"], how="outer")
        plan_pkd_df["plan_int"] = plan_pkd_df["plan_int"].fillna(0).astype(int)
        plan_pkd_df["plan_fpl"] = plan_pkd_df["_sm_plan_fpl"].fillna(0).astype(int)
        plan_pkd_df = plan_pkd_df.drop(columns=["_sm_plan_fpl"])

    # 2. Lọc hợp đồng theo chi nhánh và mốc thời gian (Ngày tạo HĐ / Ngày online) cho kỳ hiện tại & cùng kỳ tháng trước
    prev_from = _shift_prev_month(eff_from)
    prev_to = _shift_prev_month(eff_to)
    df = _filter_and_enrich_contracts(
        raw_contracts, selected_branches, eff_from, eff_to, dataset.province_map, date_basis=date_basis
    )
    prev_df = _filter_and_enrich_contracts(
        raw_contracts, selected_branches, prev_from, prev_to, dataset.province_map, date_basis=date_basis
    )

    date_columns = _build_date_columns(df, eff_from, eff_to)
    prepaid_columns = sorted({int(m) for m in df["prepaid_months"].dropna().tolist()}) if not df.empty else [1]
    if 1 not in prepaid_columns:
        prepaid_columns = [1] + prepaid_columns

    package_columns: List[str] = []
    if not df.empty:
        package_columns = df["package_name"].value_counts().index.tolist()

    # 3. Xây dựng bản đồ kế hoạch theo (branch_code, pkd_code)
    # Riêng kế hoạch 'Ecom + Dịch thuật + Prepaid' đang gom chung trên sheet -> cộng vào tổng chi nhánh,
    # không hiển thị tỉ lệ hoàn thành kế hoạch cho 5 phòng đã tách (DVKH, Kỹ Thuật, Đội Ecom, Prepaid, KXD).
    pkd_plan_map: Dict[Tuple[str, str], int] = {}
    hidden_combined_branch_plan: Dict[str, int] = {}
    if not plan_pkd_df.empty:
        for b_val, p_val, plan_val_raw in zip(
            plan_pkd_df["branch_code"], plan_pkd_df["pkd_code"], plan_pkd_df[plan_col]
        ):
            b_str = str(b_val)
            p_str = str(p_val)
            p_amt = int(plan_val_raw or 0)
            if p_str in EXCLUDED_SALEMAN_PKDS:
                hidden_combined_branch_plan[b_str] = hidden_combined_branch_plan.get(b_str, 0) + p_amt
            else:
                key = (b_str, p_str)
                pkd_plan_map[key] = pkd_plan_map.get(key, 0) + p_amt

    all_pkd_keys = set(pkd_plan_map.keys())
    if not df.empty:
        for b, p in zip(df["branch_code"], df["pkd_code"]):
            all_pkd_keys.add((str(b), str(p)))
    if not prev_df.empty:
        for b, p in zip(prev_df["branch_code"], prev_df["pkd_code"]):
            all_pkd_keys.add((str(b), str(p)))

    _split_order = {
        ROOM_DVKH: 1,
        ROOM_KY_THUAT: 2,
        ROOM_DOI_ECOM: 3,
        ROOM_PREPAID: 4,
        ROOM_KXD: 5,
    }

    def _pkd_sort_key(item: Tuple[str, str]) -> Tuple[int, str, int, str]:
        b, p = item
        b_rank = (0, b.zfill(6)) if b.startswith("SG") else ((1, b) if b == "TCDT" else (2, b))
        return (b_rank[0], b_rank[1], _split_order.get(p, 0), p)

    sorted_pkd_keys = sorted(all_pkd_keys, key=_pkd_sort_key)

    # Nhóm hợp đồng theo (branch_code, pkd_code) cho cả kỳ hiện tại & cùng kỳ tháng trước
    pkd_groups: Dict[Tuple[str, str], pd.DataFrame] = {}
    if not df.empty:
        for key, grp in df.groupby(["branch_code", "pkd_code"]):
            pkd_groups[(str(key[0]), str(key[1]))] = grp

    prev_pkd_groups: Dict[Tuple[str, str], pd.DataFrame] = {}
    if not prev_df.empty:
        for key, grp in prev_df.groupby(["branch_code", "pkd_code"]):
            prev_pkd_groups[(str(key[0]), str(key[1]))] = grp

    # =========================================================================
    # TAB 1: TỔNG HỢP PHÒNG KINH DOANH (4 TABLE)
    # =========================================================================
    pkd_t1_rows: List[Dict[str, Any]] = []
    pkd_t2_rows: List[Dict[str, Any]] = []
    pkd_t3_rows: List[Dict[str, Any]] = []
    pkd_t4_rows: List[Dict[str, Any]] = []

    branch_agg: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "plan": 0,
            "total_pttb": 0,
            "prev_total_pttb": 0,
            "online_count": 0,
            "normal_count": 0,
            "terminated_count": 0,
            "daily": {d: 0 for d in date_columns},
            "hcm_count": 0,
            "province_count": 0,
            "prev_province_count": 0,
            "province_counter": Counter(),
            "months": {str(m): 0 for m in prepaid_columns},
            "prev_postpaid_count": 0,
            "install_fee": 0.0,
            "prepaid_amount": 0.0,
            "total_revenue": 0.0,
            "prev_total_revenue": 0.0,
        }
    )

    for branch_code, pkd_code in sorted_pkd_keys:
        grp = pkd_groups.get((branch_code, pkd_code), df.iloc[0:0])
        prev_grp = prev_pkd_groups.get((branch_code, pkd_code), prev_df.iloc[0:0])
        is_split_room = pkd_code in EXCLUDED_SALEMAN_PKDS
        plan_val = 0 if is_split_room else pkd_plan_map.get((branch_code, pkd_code), 0)
        total_pttb = int(len(grp))
        prev_total_pttb = int(len(prev_grp))
        online_cnt = int(grp["is_online"].sum()) if total_pttb else 0
        normal_cnt = int(grp["is_normal"].sum()) if total_pttb else 0
        term_cnt = int(grp["is_terminated"].sum()) if total_pttb else 0
        comp_rate = None if is_split_room else _safe_pct(normal_cnt, plan_val)

        daily_counts = {d: 0 for d in date_columns}
        if total_pttb:
            vc = grp["created_date_str"].value_counts()
            for d_str, cnt in vc.items():
                if d_str in daily_counts:
                    daily_counts[d_str] = int(cnt)

        pkd_label = format_pkd_label(pkd_code)

        # Table 1 row (5 phòng tách từ Ecom + Dịch thuật + Prepaid không hiển thị kế hoạch / tỉ lệ HT)
        pkd_t1_rows.append(
            {
                "row_type": "detail",
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "pkd_label": pkd_label,
                "plan": None if is_split_room else plan_val,
                "total_pttb": total_pttb,
                "prev_total_pttb": prev_total_pttb,
                "pttb_mom_diff": total_pttb - prev_total_pttb,
                "pttb_mom_pct": _calc_mom_pct(total_pttb, prev_total_pttb),
                "completion_rate": comp_rate,
                "online_count": online_cnt,
                "normal_count": normal_cnt,
                "terminated_count": term_cnt,
                "daily": daily_counts,
            }
        )

        # Cập nhật tổng cộng theo chi nhánh
        b_item = branch_agg[branch_code]
        b_item["plan"] += plan_val
        b_item["total_pttb"] += total_pttb
        b_item["prev_total_pttb"] += prev_total_pttb
        b_item["online_count"] += online_cnt
        b_item["normal_count"] += normal_cnt
        b_item["terminated_count"] += term_cnt
        for d_str, cnt in daily_counts.items():
            b_item["daily"][d_str] += cnt

        # Table 2: HCM vs Tỉnh (+ % Tỉnh cùng kỳ)
        hcm_cnt, prov_cnt, top_prov, all_provs = _build_province_breakdown(grp, dataset.province_map)
        prev_prov_cnt = int((~prev_grp["is_hcm"]).sum()) if prev_total_pttb else 0
        prov_pct = _safe_pct(prov_cnt, total_pttb)
        prev_prov_pct = _safe_pct(prev_prov_cnt, prev_total_pttb) if prev_total_pttb else None

        b_item["hcm_count"] += hcm_cnt
        b_item["province_count"] += prov_cnt
        b_item["prev_province_count"] += prev_prov_cnt
        for p_item in all_provs:
            b_item["province_counter"][(p_item["code"], p_item["name"])] += p_item["count"]
        pkd_t2_rows.append(
            {
                "row_type": "detail",
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "pkd_label": pkd_label,
                "total_pttb": total_pttb,
                "hcm_count": hcm_cnt,
                "hcm_pct": _safe_pct(hcm_cnt, total_pttb),
                "province_count": prov_cnt,
                "province_pct": prov_pct,
                "prev_province_count": prev_prov_cnt,
                "prev_province_pct": prev_prov_pct,
                "province_pct_mom_diff": _calc_pct_point_diff(prov_pct, prev_prov_pct),
                "top_province": top_prov,
                "all_provinces": all_provs,
            }
        )

        # Table 3: Trả trước / Trả sau (+ % Trả sau cùng kỳ)
        months_map = {str(m): 0 for m in prepaid_columns}
        if total_pttb:
            m_vc = grp["prepaid_months"].value_counts()
            for m_val, cnt in m_vc.items():
                key_m = str(int(m_val))
                if key_m in months_map:
                    months_map[key_m] = int(cnt)
                    b_item["months"][key_m] += int(cnt)
        postpaid_cnt = months_map.get("1", 0)
        prepaid_cnt = total_pttb - postpaid_cnt
        postpaid_pct = _safe_pct(postpaid_cnt, total_pttb)
        prev_postpaid_cnt = int((prev_grp["prepaid_months"] == 1).sum()) if prev_total_pttb else 0
        prev_postpaid_pct = _safe_pct(prev_postpaid_cnt, prev_total_pttb) if prev_total_pttb else None
        b_item["prev_postpaid_count"] += prev_postpaid_cnt

        pkd_t3_rows.append(
            {
                "row_type": "detail",
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "pkd_label": pkd_label,
                "total_pttb": total_pttb,
                "months": months_map,
                "postpaid_count": postpaid_cnt,
                "prepaid_count": prepaid_cnt,
                "prepaid_pct": _safe_pct(prepaid_cnt, total_pttb),
                "postpaid_pct": postpaid_pct,
                "prev_postpaid_count": prev_postpaid_cnt,
                "prev_postpaid_pct": prev_postpaid_pct,
                "postpaid_pct_mom_diff": _calc_pct_point_diff(postpaid_pct, prev_postpaid_pct),
            }
        )

        # Table 4: Doanh thu (+ Tổng doanh thu cùng kỳ)
        inst_fee = float(grp["install_fee"].sum()) if total_pttb else 0.0
        prep_amt = float(grp["prepaid_amount"].sum()) if total_pttb else 0.0
        tot_rev = inst_fee + prep_amt
        avg_rev = round(tot_rev / total_pttb, 0) if total_pttb else 0.0
        prev_rev = (
            float(prev_grp["install_fee"].sum()) + float(prev_grp["prepaid_amount"].sum())
            if prev_total_pttb
            else 0.0
        )

        b_item["install_fee"] += inst_fee
        b_item["prepaid_amount"] += prep_amt
        b_item["total_revenue"] += tot_rev
        b_item["prev_total_revenue"] += prev_rev
        pkd_t4_rows.append(
            {
                "row_type": "detail",
                "branch_code": branch_code,
                "pkd_code": pkd_code,
                "pkd_label": pkd_label,
                "total_pttb": total_pttb,
                "install_fee": round(inst_fee, 0),
                "prepaid_amount": round(prep_amt, 0),
                "total_revenue": round(tot_rev, 0),
                "avg_revenue": avg_rev,
                "prev_total_revenue": round(prev_rev, 0),
                "revenue_mom_diff": round(tot_rev - prev_rev, 0),
                "revenue_mom_pct": _calc_mom_pct(tot_rev, prev_rev),
            }
        )

    # Cộng phần kế hoạch gom chung của 'Ecom + Dịch thuật + Prepaid' vào đúng tổng chi nhánh & tổng toàn HCM
    for b_str, extra_plan in hidden_combined_branch_plan.items():
        branch_agg[b_str]["plan"] += extra_plan

    # Tạo danh sách dòng tổng cộng theo chi nhánh cho cả 4 bảng PKD
    pkd_t1_branch_subtotals: Dict[str, Dict[str, Any]] = {}
    pkd_t2_branch_subtotals: Dict[str, Dict[str, Any]] = {}
    pkd_t3_branch_subtotals: Dict[str, Dict[str, Any]] = {}
    pkd_t4_branch_subtotals: Dict[str, Dict[str, Any]] = {}
    for b_code, agg in branch_agg.items():
        b_total = agg["total_pttb"]
        b_prev_total = agg["prev_total_pttb"]
        pkd_t1_branch_subtotals[b_code] = {
            "row_type": "subtotal",
            "branch_code": b_code,
            "pkd_code": f"Tổng {b_code}",
            "pkd_label": f"Tổng chi nhánh {b_code}",
            "plan": agg["plan"],
            "total_pttb": b_total,
            "prev_total_pttb": b_prev_total,
            "pttb_mom_diff": b_total - b_prev_total,
            "pttb_mom_pct": _calc_mom_pct(b_total, b_prev_total),
            "completion_rate": _safe_pct(agg["normal_count"], agg["plan"]),
            "online_count": agg["online_count"],
            "normal_count": agg["normal_count"],
            "terminated_count": agg["terminated_count"],
            "daily": agg["daily"],
        }
        b_all_provs = [
            {"code": code, "name": name, "count": cnt}
            for (code, name), cnt in agg["province_counter"].most_common()
        ]
        b_prov_pct = _safe_pct(agg["province_count"], b_total)
        b_prev_prov_pct = _safe_pct(agg["prev_province_count"], b_prev_total) if b_prev_total else None
        pkd_t2_branch_subtotals[b_code] = {
            "row_type": "subtotal",
            "branch_code": b_code,
            "pkd_code": f"Tổng {b_code}",
            "pkd_label": f"Tổng chi nhánh {b_code}",
            "total_pttb": b_total,
            "hcm_count": agg["hcm_count"],
            "hcm_pct": _safe_pct(agg["hcm_count"], b_total),
            "province_count": agg["province_count"],
            "province_pct": b_prov_pct,
            "prev_province_count": agg["prev_province_count"],
            "prev_province_pct": b_prev_prov_pct,
            "province_pct_mom_diff": _calc_pct_point_diff(b_prov_pct, b_prev_prov_pct),
            "top_province": b_all_provs[0] if b_all_provs else None,
            "all_provinces": b_all_provs,
        }
        b_postpaid = agg["months"].get("1", 0)
        b_prepaid = b_total - b_postpaid
        b_postpaid_pct = _safe_pct(b_postpaid, b_total)
        b_prev_postpaid_pct = _safe_pct(agg["prev_postpaid_count"], b_prev_total) if b_prev_total else None
        pkd_t3_branch_subtotals[b_code] = {
            "row_type": "subtotal",
            "branch_code": b_code,
            "pkd_code": f"Tổng {b_code}",
            "pkd_label": f"Tổng chi nhánh {b_code}",
            "total_pttb": b_total,
            "months": dict(agg["months"]),
            "postpaid_count": b_postpaid,
            "prepaid_count": b_prepaid,
            "prepaid_pct": _safe_pct(b_prepaid, b_total),
            "postpaid_pct": b_postpaid_pct,
            "prev_postpaid_count": agg["prev_postpaid_count"],
            "prev_postpaid_pct": b_prev_postpaid_pct,
            "postpaid_pct_mom_diff": _calc_pct_point_diff(b_postpaid_pct, b_prev_postpaid_pct),
        }
        b_rev = agg["total_revenue"]
        b_prev_rev = agg["prev_total_revenue"]
        pkd_t4_branch_subtotals[b_code] = {
            "row_type": "subtotal",
            "branch_code": b_code,
            "pkd_code": f"Tổng {b_code}",
            "pkd_label": f"Tổng chi nhánh {b_code}",
            "total_pttb": b_total,
            "install_fee": round(agg["install_fee"], 0),
            "prepaid_amount": round(agg["prepaid_amount"], 0),
            "total_revenue": round(b_rev, 0),
            "avg_revenue": round(b_rev / b_total, 0) if b_total else 0.0,
            "prev_total_revenue": round(b_prev_rev, 0),
            "revenue_mom_diff": round(b_rev - b_prev_rev, 0),
            "revenue_mom_pct": _calc_mom_pct(b_rev, b_prev_rev),
        }

    # Tổng toàn bộ Tab 1 (kỳ hiện tại & cùng kỳ tháng trước)
    grand_plan = sum(agg["plan"] for agg in branch_agg.values())
    grand_pttb = int(len(df))
    prev_grand_pttb = int(len(prev_df))
    grand_online = int(df["is_online"].sum()) if grand_pttb else 0
    grand_normal = int(df["is_normal"].sum()) if grand_pttb else 0
    grand_term = int(df["is_terminated"].sum()) if grand_pttb else 0
    grand_hcm, grand_prov, grand_top_prov, grand_all_provs = _build_province_breakdown(df, dataset.province_map)
    prev_grand_prov = int((~prev_df["is_hcm"]).sum()) if prev_grand_pttb else 0
    grand_prov_pct = _safe_pct(grand_prov, grand_pttb)
    prev_grand_prov_pct = _safe_pct(prev_grand_prov, prev_grand_pttb) if prev_grand_pttb else None

    grand_daily = {d: 0 for d in date_columns}
    if grand_pttb:
        for d_str, cnt in df["created_date_str"].value_counts().items():
            if d_str in grand_daily:
                grand_daily[d_str] = int(cnt)

    grand_months = {str(m): 0 for m in prepaid_columns}
    if grand_pttb:
        for m_val, cnt in df["prepaid_months"].value_counts().items():
            km = str(int(m_val))
            if km in grand_months:
                grand_months[km] = int(cnt)
    grand_postpaid = grand_months.get("1", 0)
    grand_prepaid = grand_pttb - grand_postpaid
    grand_postpaid_pct = _safe_pct(grand_postpaid, grand_pttb)
    prev_grand_postpaid = int((prev_df["prepaid_months"] == 1).sum()) if prev_grand_pttb else 0
    prev_grand_postpaid_pct = _safe_pct(prev_grand_postpaid, prev_grand_pttb) if prev_grand_pttb else None

    grand_install = float(df["install_fee"].sum()) if grand_pttb else 0.0
    grand_prepaid_amt = float(df["prepaid_amount"].sum()) if grand_pttb else 0.0
    grand_revenue = grand_install + grand_prepaid_amt
    prev_grand_revenue = (
        float(prev_df["install_fee"].sum()) + float(prev_df["prepaid_amount"].sum())
        if prev_grand_pttb
        else 0.0
    )

    pkd_tables = {
        "table1": {
            "rows": pkd_t1_rows,
            "branch_subtotals": pkd_t1_branch_subtotals,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": f"{len(pkd_t1_rows)} Phòng KD",
                "plan": grand_plan,
                "total_pttb": grand_pttb,
                "prev_total_pttb": prev_grand_pttb,
                "pttb_mom_diff": grand_pttb - prev_grand_pttb,
                "pttb_mom_pct": _calc_mom_pct(grand_pttb, prev_grand_pttb),
                "completion_rate": _safe_pct(grand_normal, grand_plan),
                "online_count": grand_online,
                "normal_count": grand_normal,
                "terminated_count": grand_term,
                "daily": grand_daily,
            },
        },
        "table2": {
            "rows": pkd_t2_rows,
            "branch_subtotals": pkd_t2_branch_subtotals,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": f"{len(pkd_t2_rows)} Phòng KD",
                "total_pttb": grand_pttb,
                "hcm_count": grand_hcm,
                "hcm_pct": _safe_pct(grand_hcm, grand_pttb),
                "province_count": grand_prov,
                "province_pct": grand_prov_pct,
                "prev_province_count": prev_grand_prov,
                "prev_province_pct": prev_grand_prov_pct,
                "province_pct_mom_diff": _calc_pct_point_diff(grand_prov_pct, prev_grand_prov_pct),
                "top_province": grand_top_prov,
                "all_provinces": grand_all_provs,
            },
        },
        "table3": {
            "rows": pkd_t3_rows,
            "branch_subtotals": pkd_t3_branch_subtotals,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": f"{len(pkd_t3_rows)} Phòng KD",
                "total_pttb": grand_pttb,
                "months": grand_months,
                "postpaid_count": grand_postpaid,
                "prepaid_count": grand_prepaid,
                "prepaid_pct": _safe_pct(grand_prepaid, grand_pttb),
                "postpaid_pct": grand_postpaid_pct,
                "prev_postpaid_count": prev_grand_postpaid,
                "prev_postpaid_pct": prev_grand_postpaid_pct,
                "postpaid_pct_mom_diff": _calc_pct_point_diff(grand_postpaid_pct, prev_grand_postpaid_pct),
            },
        },
        "table4": {
            "rows": pkd_t4_rows,
            "branch_subtotals": pkd_t4_branch_subtotals,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": f"{len(pkd_t4_rows)} Phòng KD",
                "total_pttb": grand_pttb,
                "install_fee": round(grand_install, 0),
                "prepaid_amount": round(grand_prepaid_amt, 0),
                "total_revenue": round(grand_revenue, 0),
                "avg_revenue": round(grand_revenue / grand_pttb, 0) if grand_pttb else 0.0,
                "prev_total_revenue": round(prev_grand_revenue, 0),
                "revenue_mom_diff": round(grand_revenue - prev_grand_revenue, 0),
                "revenue_mom_pct": _calc_mom_pct(grand_revenue, prev_grand_revenue),
            },
        },
    }

    # =========================================================================
    # TAB 2: CHI TIẾT SALEMAN (5 TABLE) — Tổng hợp 1 pass thay vì cắt sub-DataFrame 500+ lần
    # =========================================================================
    sm_df, roster, prev_sm_df = _match_salemen_contracts(df, saleman_plan_df, plan_col, prev_contracts=prev_df)

    sm_curr_agg: Dict[str, Dict[str, Any]] = {}
    if not sm_df.empty:
        for (
            sid,
            is_onl,
            is_nor,
            is_trm,
            d_str,
            is_hcm,
            p_code,
            p_name,
            prep_m,
            inst_v,
            prep_v,
            pkg_n,
        ) in zip(
            sm_df["matched_saleman_id"],
            sm_df["is_online"],
            sm_df["is_normal"],
            sm_df["is_terminated"],
            sm_df["created_date_str"],
            sm_df["is_hcm"],
            sm_df["province_code"],
            sm_df["province_name"],
            sm_df["prepaid_months"],
            sm_df["install_fee"],
            sm_df["prepaid_amount"],
            sm_df["package_name"],
        ):
            sid_s = str(sid)
            bucket = sm_curr_agg.get(sid_s)
            if bucket is None:
                bucket = {
                    "count": 0,
                    "online": 0,
                    "normal": 0,
                    "terminated": 0,
                    "daily": Counter(),
                    "hcm": 0,
                    "provinces": Counter(),
                    "prepaid": Counter(),
                    "install_fee": 0.0,
                    "prepaid_amount": 0.0,
                    "packages": Counter(),
                }
                sm_curr_agg[sid_s] = bucket
            bucket["count"] += 1
            if is_onl:
                bucket["online"] += 1
            if is_nor:
                bucket["normal"] += 1
            if is_trm:
                bucket["terminated"] += 1
            if d_str:
                bucket["daily"][d_str] += 1
            if is_hcm:
                bucket["hcm"] += 1
            else:
                bucket["provinces"][(p_code, p_name)] += 1
            bucket["prepaid"][str(int(prep_m))] += 1
            bucket["install_fee"] += float(inst_v)
            bucket["prepaid_amount"] += float(prep_v)
            bucket["packages"][pkg_n] += 1

    sm_prev_agg: Dict[str, Dict[str, Any]] = {}
    if not prev_sm_df.empty:
        for sid, is_hcm, prep_m, inst_v, prep_v in zip(
            prev_sm_df["matched_saleman_id"],
            prev_sm_df["is_hcm"],
            prev_sm_df["prepaid_months"],
            prev_sm_df["install_fee"],
            prev_sm_df["prepaid_amount"],
        ):
            sid_s = str(sid)
            if not sid_s:
                continue
            bucket = sm_prev_agg.get(sid_s)
            if bucket is None:
                bucket = {"count": 0, "prov": 0, "postpaid": 0, "revenue": 0.0}
                sm_prev_agg[sid_s] = bucket
            bucket["count"] += 1
            if not is_hcm:
                bucket["prov"] += 1
            if int(prep_m) == 1:
                bucket["postpaid"] += 1
            bucket["revenue"] += float(inst_v) + float(prep_v)

    sorted_roster = [
        sm
        for sm in sorted(
            roster.values(),
            key=lambda x: (x["branch_code"], x["pkd_code"], x["saleman_name"]),
        )
        if sm["pkd_code"] not in EXCLUDED_SALEMAN_PKDS
    ]
    kept_saleman_ids = {sm["saleman_id"] for sm in sorted_roster}
    sm_filtered_df = (
        sm_df.loc[sm_df["matched_saleman_id"].isin(kept_saleman_ids)].copy()
        if not sm_df.empty
        else sm_df
    )
    prev_sm_filtered_df = (
        prev_sm_df.loc[prev_sm_df["matched_saleman_id"].isin(kept_saleman_ids)].copy()
        if not prev_sm_df.empty
        else prev_sm_df
    )

    sm_t1_rows: List[Dict[str, Any]] = []
    sm_t2_rows: List[Dict[str, Any]] = []
    sm_t3_rows: List[Dict[str, Any]] = []
    sm_t4_rows: List[Dict[str, Any]] = []
    sm_t5_rows: List[Dict[str, Any]] = []

    sm_grand_packages = {pkg: 0 for pkg in package_columns}
    sm_plan_total = 0

    for sm in sorted_roster:
        sid = sm["saleman_id"]
        c_agg = sm_curr_agg.get(sid)
        p_agg = sm_prev_agg.get(sid)

        plan_val = int(sm["plan"])
        sm_plan_total += plan_val
        total_pttb = int(c_agg["count"]) if c_agg else 0
        prev_total_pttb = int(p_agg["count"]) if p_agg else 0
        online_cnt = int(c_agg["online"]) if c_agg else 0
        normal_cnt = int(c_agg["normal"]) if c_agg else 0
        term_cnt = int(c_agg["terminated"]) if c_agg else 0
        comp_rate = _safe_pct(normal_cnt, plan_val)

        daily_counts = {d: (c_agg["daily"].get(d, 0) if c_agg else 0) for d in date_columns}

        # Table 1: PTTB từng saleman (+ So sánh cùng kỳ)
        sm_t1_rows.append(
            {
                "branch_code": sm["branch_code"],
                "pkd_code": sm["pkd_code"],
                "saleman_name": sm["saleman_name"],
                "seniority": sm["seniority"],
                "plan": plan_val,
                "total_pttb": total_pttb,
                "prev_total_pttb": prev_total_pttb,
                "pttb_mom_diff": total_pttb - prev_total_pttb,
                "pttb_mom_pct": _calc_mom_pct(total_pttb, prev_total_pttb),
                "completion_rate": comp_rate,
                "online_count": online_cnt,
                "normal_count": normal_cnt,
                "terminated_count": term_cnt,
                "daily": daily_counts,
            }
        )

        # Table 2: Bán HCM vs Bán tỉnh (+ % Tỉnh cùng kỳ)
        hcm_cnt = int(c_agg["hcm"]) if c_agg else 0
        all_provs = (
            [{"code": code, "name": name, "count": cnt} for (code, name), cnt in c_agg["provinces"].most_common()]
            if c_agg
            else []
        )
        prov_cnt = sum(p["count"] for p in all_provs)
        top_prov = all_provs[0] if all_provs else None
        prov_pct = _safe_pct(prov_cnt, total_pttb)
        prev_prov_cnt = int(p_agg["prov"]) if p_agg else 0
        prev_prov_pct = _safe_pct(prev_prov_cnt, prev_total_pttb) if prev_total_pttb else None
        sm_t2_rows.append(
            {
                "branch_code": sm["branch_code"],
                "pkd_code": sm["pkd_code"],
                "saleman_name": sm["saleman_name"],
                "total_pttb": total_pttb,
                "hcm_count": hcm_cnt,
                "hcm_pct": _safe_pct(hcm_cnt, total_pttb),
                "province_count": prov_cnt,
                "province_pct": prov_pct,
                "prev_province_count": prev_prov_cnt,
                "prev_province_pct": prev_prov_pct,
                "province_pct_mom_diff": _calc_pct_point_diff(prov_pct, prev_prov_pct),
                "top_province": top_prov,
                "all_provinces": all_provs,
            }
        )

        # Table 3: Trả trước / Trả sau (+ % Trả sau cùng kỳ)
        months_map = {str(m): (c_agg["prepaid"].get(str(m), 0) if c_agg else 0) for m in prepaid_columns}
        postpaid_cnt = months_map.get("1", 0)
        prepaid_cnt = total_pttb - postpaid_cnt
        postpaid_pct = _safe_pct(postpaid_cnt, total_pttb)
        prev_postpaid_cnt = int(p_agg["postpaid"]) if p_agg else 0
        prev_postpaid_pct = _safe_pct(prev_postpaid_cnt, prev_total_pttb) if prev_total_pttb else None
        sm_t3_rows.append(
            {
                "branch_code": sm["branch_code"],
                "pkd_code": sm["pkd_code"],
                "saleman_name": sm["saleman_name"],
                "total_pttb": total_pttb,
                "months": months_map,
                "postpaid_count": postpaid_cnt,
                "prepaid_count": prepaid_cnt,
                "prepaid_pct": _safe_pct(prepaid_cnt, total_pttb),
                "postpaid_pct": postpaid_pct,
                "prev_postpaid_count": prev_postpaid_cnt,
                "prev_postpaid_pct": prev_postpaid_pct,
                "postpaid_pct_mom_diff": _calc_pct_point_diff(postpaid_pct, prev_postpaid_pct),
            }
        )

        # Table 4: Doanh thu (+ Tổng doanh thu cùng kỳ)
        inst_fee = float(c_agg["install_fee"]) if c_agg else 0.0
        prep_amt = float(c_agg["prepaid_amount"]) if c_agg else 0.0
        tot_rev = inst_fee + prep_amt
        prev_rev = float(p_agg["revenue"]) if p_agg else 0.0
        sm_t4_rows.append(
            {
                "branch_code": sm["branch_code"],
                "pkd_code": sm["pkd_code"],
                "saleman_name": sm["saleman_name"],
                "total_pttb": total_pttb,
                "install_fee": round(inst_fee, 0),
                "prepaid_amount": round(prep_amt, 0),
                "total_revenue": round(tot_rev, 0),
                "avg_revenue": round(tot_rev / total_pttb, 0) if total_pttb else 0.0,
                "prev_total_revenue": round(prev_rev, 0),
                "revenue_mom_diff": round(tot_rev - prev_rev, 0),
                "revenue_mom_pct": _calc_mom_pct(tot_rev, prev_rev),
            }
        )

        # Table 5: Theo gói dịch vụ
        pkg_map = {pkg: 0 for pkg in package_columns}
        if c_agg:
            for pkg_name, cnt in c_agg["packages"].items():
                if pkg_name in pkg_map:
                    c_int = int(cnt)
                    pkg_map[pkg_name] = c_int
                    sm_grand_packages[pkg_name] += c_int
        sm_t5_rows.append(
            {
                "branch_code": sm["branch_code"],
                "pkd_code": sm["pkd_code"],
                "saleman_name": sm["saleman_name"],
                "packages": pkg_map,
                "total_pttb": total_pttb,
            }
        )

    # Tổng cộng riêng cho Tab 2 Saleman (đã loại bỏ phòng Ecom + Dịch thuật + Prepaid)
    sm_pttb = int(len(sm_filtered_df))
    prev_sm_pttb = int(len(prev_sm_filtered_df))
    sm_online = int(sm_filtered_df["is_online"].sum()) if sm_pttb else 0
    sm_normal = int(sm_filtered_df["is_normal"].sum()) if sm_pttb else 0
    sm_term = int(sm_filtered_df["is_terminated"].sum()) if sm_pttb else 0
    sm_hcm, sm_prov, sm_top_prov, sm_all_provs = _build_province_breakdown(sm_filtered_df, dataset.province_map)
    prev_sm_prov = int((~prev_sm_filtered_df["is_hcm"]).sum()) if prev_sm_pttb else 0
    sm_prov_pct = _safe_pct(sm_prov, sm_pttb)
    prev_sm_prov_pct = _safe_pct(prev_sm_prov, prev_sm_pttb) if prev_sm_pttb else None

    sm_daily = {d: 0 for d in date_columns}
    if sm_pttb:
        for d_str, cnt in sm_filtered_df["created_date_str"].value_counts().items():
            if d_str in sm_daily:
                sm_daily[d_str] = int(cnt)

    sm_months = {str(m): 0 for m in prepaid_columns}
    if sm_pttb:
        for m_val, cnt in sm_filtered_df["prepaid_months"].value_counts().items():
            km = str(int(m_val))
            if km in sm_months:
                sm_months[km] = int(cnt)
    sm_postpaid = sm_months.get("1", 0)
    sm_prepaid = sm_pttb - sm_postpaid
    sm_postpaid_pct = _safe_pct(sm_postpaid, sm_pttb)
    prev_sm_postpaid = int((prev_sm_filtered_df["prepaid_months"] == 1).sum()) if prev_sm_pttb else 0
    prev_sm_postpaid_pct = _safe_pct(prev_sm_postpaid, prev_sm_pttb) if prev_sm_pttb else None

    sm_install = float(sm_filtered_df["install_fee"].sum()) if sm_pttb else 0.0
    sm_prepaid_amt = float(sm_filtered_df["prepaid_amount"].sum()) if sm_pttb else 0.0
    sm_revenue = sm_install + sm_prepaid_amt
    prev_sm_revenue = (
        float(prev_sm_filtered_df["install_fee"].sum()) + float(prev_sm_filtered_df["prepaid_amount"].sum())
        if prev_sm_pttb
        else 0.0
    )

    saleman_tables = {
        "table1": {
            "rows": sm_t1_rows,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": "",
                "saleman_name": f"{len(sm_t1_rows)} Saleman",
                "seniority": "",
                "plan": sm_plan_total,
                "total_pttb": sm_pttb,
                "prev_total_pttb": prev_sm_pttb,
                "pttb_mom_diff": sm_pttb - prev_sm_pttb,
                "pttb_mom_pct": _calc_mom_pct(sm_pttb, prev_sm_pttb),
                "completion_rate": _safe_pct(sm_normal, sm_plan_total),
                "online_count": sm_online,
                "normal_count": sm_normal,
                "terminated_count": sm_term,
                "daily": sm_daily,
            },
        },
        "table2": {
            "rows": sm_t2_rows,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": "",
                "saleman_name": f"{len(sm_t2_rows)} Saleman",
                "total_pttb": sm_pttb,
                "hcm_count": sm_hcm,
                "hcm_pct": _safe_pct(sm_hcm, sm_pttb),
                "province_count": sm_prov,
                "province_pct": sm_prov_pct,
                "prev_province_count": prev_sm_prov,
                "prev_province_pct": prev_sm_prov_pct,
                "province_pct_mom_diff": _calc_pct_point_diff(sm_prov_pct, prev_sm_prov_pct),
                "top_province": sm_top_prov,
                "all_provinces": sm_all_provs,
            },
        },
        "table3": {
            "rows": sm_t3_rows,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": "",
                "saleman_name": f"{len(sm_t3_rows)} Saleman",
                "total_pttb": sm_pttb,
                "months": sm_months,
                "postpaid_count": sm_postpaid,
                "prepaid_count": sm_prepaid,
                "prepaid_pct": _safe_pct(sm_prepaid, sm_pttb),
                "postpaid_pct": sm_postpaid_pct,
                "prev_postpaid_count": prev_sm_postpaid,
                "prev_postpaid_pct": prev_sm_postpaid_pct,
                "postpaid_pct_mom_diff": _calc_pct_point_diff(sm_postpaid_pct, prev_sm_postpaid_pct),
            },
        },
        "table4": {
            "rows": sm_t4_rows,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": "",
                "saleman_name": f"{len(sm_t4_rows)} Saleman",
                "total_pttb": sm_pttb,
                "install_fee": round(sm_install, 0),
                "prepaid_amount": round(sm_prepaid_amt, 0),
                "total_revenue": round(sm_revenue, 0),
                "avg_revenue": round(sm_revenue / sm_pttb, 0) if sm_pttb else 0.0,
                "prev_total_revenue": round(prev_sm_revenue, 0),
                "revenue_mom_diff": round(sm_revenue - prev_sm_revenue, 0),
                "revenue_mom_pct": _calc_mom_pct(sm_revenue, prev_sm_revenue),
            },
        },
        "table5": {
            "rows": sm_t5_rows,
            "totals": {
                "branch_code": "TỔNG CỘNG",
                "pkd_code": "",
                "saleman_name": f"{len(sm_t5_rows)} Saleman",
                "packages": sm_grand_packages,
                "total_pttb": sm_pttb,
            },
        },
    }

    # =========================================================================
    # DỮ LIỆU BIỂU ĐỒ (Chart.js)
    # =========================================================================
    sorted_branch_keys = sorted(branch_agg.keys())
    daily_online = {d: 0 for d in date_columns}
    daily_normal = {d: 0 for d in date_columns}
    if grand_pttb:
        for d_str, cnt in df.loc[df["is_online"], "created_date_str"].value_counts().items():
            if d_str in daily_online:
                daily_online[d_str] = int(cnt)
        for d_str, cnt in df.loc[df["is_normal"], "created_date_str"].value_counts().items():
            if d_str in daily_normal:
                daily_normal[d_str] = int(cnt)

    top_salemen = sorted(sm_t1_rows, key=lambda r: (r["total_pttb"], r["normal_count"]), reverse=True)[:10]

    customer_type_labels: List[str] = []
    customer_type_values: List[int] = []
    if grand_pttb and "customer_type" in df.columns:
        ct_vc = df["customer_type"].fillna("Chưa xác định").astype(str).str.strip().replace("", "Chưa xác định").value_counts()
        customer_type_labels = [str(k) for k in ct_vc.index.tolist()]
        customer_type_values = [int(v) for v in ct_vc.values.tolist()]

    charts = {
        "branch_bar": {
            "labels": sorted_branch_keys,
            "pttb": [branch_agg[b]["total_pttb"] for b in sorted_branch_keys],
            "normal": [branch_agg[b]["normal_count"] for b in sorted_branch_keys],
            "plan": [branch_agg[b]["plan"] for b in sorted_branch_keys],
        },
        "daily_line": {
            "labels": [f"{d[8:10]}/{d[5:7]}" for d in date_columns],
            "pttb": [grand_daily[d] for d in date_columns],
            "online": [daily_online[d] for d in date_columns],
            "normal": [daily_normal[d] for d in date_columns],
        },
        "hcm_province_pie": {
            "labels": ["Bán khu vực HCM", "Bán Tỉnh"],
            "values": [grand_hcm, grand_prov],
            "top_provinces": grand_all_provs[:8],
        },
        "contract_status_pie": {
            "labels": ["HĐ đã online", "HĐ bình thường", "HĐ đã chấm dứt"],
            "values": [grand_online, grand_normal, grand_term],
        },
        "customer_type_pie": {
            "labels": customer_type_labels,
            "values": customer_type_values,
        },
        "top_salemen_bar": {
            "labels": [r["saleman_name"] for r in top_salemen],
            "pttb": [r["total_pttb"] for r in top_salemen],
            "normal": [r["normal_count"] for r in top_salemen],
            "plan": [r["plan"] for r in top_salemen],
        },
    }

    kpi = KPISummary(
        total_pttb=grand_pttb,
        total_plan=grand_plan,
        completion_rate=_safe_pct(grand_normal, grand_plan),
        online_count=grand_online,
        normal_count=grand_normal,
        terminated_count=grand_term,
        hcm_total=grand_hcm,
        hcm_ratio=_safe_pct(grand_hcm, grand_pttb),
        province_total=grand_prov,
        total_revenue=round(grand_revenue, 0),
        prev_total_pttb=prev_grand_pttb,
        pttb_mom_diff=grand_pttb - prev_grand_pttb,
        pttb_mom_pct=_calc_mom_pct(grand_pttb, prev_grand_pttb),
    )

    return DashboardPayload(
        product=product,
        date_basis=date_basis,
        date_from=eff_from.isoformat(),
        date_to=eff_to.isoformat(),
        prev_date_from=prev_from.isoformat(),
        prev_date_to=prev_to.isoformat(),
        selected_branches=selected_branches,
        date_columns=date_columns,
        prepaid_columns=prepaid_columns,
        package_columns=package_columns,
        kpi=kpi,
        pkd_tables=pkd_tables,
        saleman_tables=saleman_tables,
        charts=charts,
        cn2026=build_cn2026_payload(dataset, selected_branches, product=product),
        status=build_status(dataset, cache_ttl_seconds=cache_ttl_seconds),
    )


def _branch_sort_num(branch_code: str, branch_display: str) -> Tuple[int, str]:
    """Tạo khóa sắp xếp tự nhiên cho chi nhánh (SG01..SG16)."""
    m = re.search(r"(\d+)$", branch_display or branch_code or "")
    if m:
        return (int(m.group(1)), branch_code)
    return (999, branch_code)


def _build_single_cn2026_table(
    table_key: str,
    title: str,
    result_section: Optional[Dict[str, Any]],
    plan_section: Optional[Dict[str, Any]],
    selected_branches: Optional[List[str]],
    is_inverse: bool = False,
) -> Dict[str, Any]:
    """Xây dựng dữ liệu bảng Kết quả vs Kế hoạch 2026 và xếp hạng chi nhánh."""
    res_rows = (result_section or {}).get("rows") or []
    plan_rows = (plan_section or {}).get("rows") or []

    # Xác định tháng có số liệu thực hiện mới nhất (mặc định tối đa 1..12)
    ytd_month = 0
    for m in range(12, 0, -1):
        mk = f"T{m}"
        if any((r.get("months") or {}).get(mk) is not None for r in res_rows):
            ytd_month = m
            break

    res_by_code = {str(r.get("branch_code", "")).upper(): r for r in res_rows if r.get("branch_code")}
    plan_by_code = {str(r.get("branch_code", "")).upper(): r for r in plan_rows if r.get("branch_code")}

    ordered_codes: List[str] = []
    seen_codes = set()
    for r in res_rows:
        code = str(r.get("branch_code", "")).upper()
        if code and code not in seen_codes:
            seen_codes.add(code)
            ordered_codes.append(code)
    for r in plan_rows:
        code = str(r.get("branch_code", "")).upper()
        if code and code not in seen_codes:
            seen_codes.add(code)
            ordered_codes.append(code)

    selected_set = {normalize_code(b) for b in (selected_branches or []) if b}
    if selected_set:
        ordered_codes = [c for c in ordered_codes if c in selected_set]

    table_rows: List[Dict[str, Any]] = []
    total_act_months = {f"T{m}": 0 for m in range(1, 13)}
    total_act_has_val = {f"T{m}": False for m in range(1, 13)}
    total_plan_months = {f"T{m}": 0 for m in range(1, 13)}
    total_plan_has_val = {f"T{m}": False for m in range(1, 13)}

    for code in ordered_codes:
        r_row = res_by_code.get(code) or {}
        p_row = plan_by_code.get(code) or {}
        branch_display = str(r_row.get("branch_display") or p_row.get("branch_display") or code)
        r_months = r_row.get("months") or {}
        p_months = p_row.get("months") or {}

        months_detail: Dict[str, Dict[str, Any]] = {}
        ytd_actual = 0
        ytd_plan = 0
        year_plan = 0

        for m in range(1, 13):
            mk = f"T{m}"
            act = r_months.get(mk)
            pln = p_months.get(mk)
            rate = round((float(act) / float(pln)) * 100.0, 1) if (act is not None and pln is not None and pln > 0) else None
            months_detail[mk] = {
                "actual": int(act) if act is not None else None,
                "plan": int(pln) if pln is not None else None,
                "rate": rate,
            }
            if act is not None:
                total_act_months[mk] += int(act)
                total_act_has_val[mk] = True
            if pln is not None:
                total_plan_months[mk] += int(pln)
                total_plan_has_val[mk] = True
                year_plan += int(pln)
            if m <= ytd_month:
                if act is not None:
                    ytd_actual += int(act)
                if pln is not None:
                    ytd_plan += int(pln)

        ytd_rate = (
            round((float(ytd_actual) / float(ytd_plan)) * 100.0, 1)
            if (ytd_month > 0 and ytd_plan > 0)
            else None
        )
        year_progress_rate = (
            round((float(ytd_actual) / float(year_plan)) * 100.0, 1)
            if (ytd_month > 0 and year_plan > 0)
            else None
        )

        table_rows.append(
            {
                "branch_code": code,
                "branch_display": branch_display,
                "months": months_detail,
                "ytd_actual": ytd_actual,
                "ytd_plan": ytd_plan,
                "ytd_rate": ytd_rate,
                "year_plan": year_plan,
                "year_progress_rate": year_progress_rate,
                "rank": None,
            }
        )

    # Xếp hạng theo tỉ lệ hoàn thành lũy kế đến tháng hiện tại
    rankable = [r for r in table_rows if r["ytd_rate"] is not None]
    if is_inverse:
        rankable.sort(key=lambda r: (float(r["ytd_rate"]), float(r["ytd_actual"]), _branch_sort_num(r["branch_code"], r["branch_display"])))
    else:
        rankable.sort(
            key=lambda r: (-float(r["ytd_rate"]), -float(r["ytd_actual"]), _branch_sort_num(r["branch_code"], r["branch_display"]))
        )
    for idx, row in enumerate(rankable, start=1):
        row["rank"] = idx

    # Sắp xếp mặc định bảng theo thứ tự Hạng (các đơn vị không có kế hoạch xuống cuối)
    table_rows.sort(
        key=lambda r: (
            r["rank"] if r["rank"] is not None else 9999,
            _branch_sort_num(r["branch_code"], r["branch_display"]),
        )
    )

    total_months_detail: Dict[str, Dict[str, Any]] = {}
    tot_ytd_act = 0
    tot_ytd_plan = 0
    tot_year_plan = 0
    for m in range(1, 13):
        mk = f"T{m}"
        act = total_act_months[mk] if total_act_has_val[mk] else None
        pln = total_plan_months[mk] if total_plan_has_val[mk] else None
        rate = round((float(act) / float(pln)) * 100.0, 1) if (act is not None and pln is not None and pln > 0) else None
        total_months_detail[mk] = {"actual": act, "plan": pln, "rate": rate}
        if pln is not None:
            tot_year_plan += pln
        if m <= ytd_month:
            if act is not None:
                tot_ytd_act += act
            if pln is not None:
                tot_ytd_plan += pln

    tot_ytd_rate = (
        round((float(tot_ytd_act) / float(tot_ytd_plan)) * 100.0, 1)
        if (ytd_month > 0 and tot_ytd_plan > 0)
        else None
    )
    tot_year_progress = (
        round((float(tot_ytd_act) / float(tot_year_plan)) * 100.0, 1)
        if (ytd_month > 0 and tot_year_plan > 0)
        else None
    )

    return {
        "key": table_key,
        "title": title,
        "is_inverse": is_inverse,
        "ytd_month": ytd_month,
        "rows": table_rows,
        "totals": {
            "branch_code": "TỔNG HCM",
            "branch_display": "HCM",
            "months": total_months_detail,
            "ytd_actual": tot_ytd_act,
            "ytd_plan": tot_ytd_plan,
            "ytd_rate": tot_ytd_rate,
            "year_plan": tot_year_plan,
            "year_progress_rate": tot_year_progress,
        },
    }


def build_cn2026_payload(
    dataset: LoadedDataset,
    selected_branches: Optional[List[str]] = None,
    product: ProductType = "INT",
) -> Dict[str, Any]:
    """Tổng hợp toàn bộ dữ liệu cho Tab Kết Quả CN 2026 theo sản phẩm INT hoặc FPL."""
    results = dataset.cn_result_2026 or {}
    plans = dataset.cn_plan_2026 or {}
    cnql = dataset.cnql_pttb_2026 or {}

    if str(product).upper() == "FPL":
        table_specs = [
            ("table1", "Bảng 1 – Kết Quả Gross FPT Play theo Hợp đồng (CN bán)", "Gross FPT Play theo Hợp đồng (CN bán)", False),
            ("table2", "Bảng 2 – Kết Quả Rời mạng FPT Play theo Hợp đồng (CNQL)", "Rời mạng FPT Play theo Hợp đồng (CNQL)", True),
            ("table3", "Bảng 3 – Kết Quả Net FPT Play theo Hợp đồng (CN bán)", "Net FPT Play theo Hợp đồng (CN bán)", False),
        ]
    else:
        table_specs = [
            ("table1", "Bảng 1 – Kết Quả Gross Internet (CN Bán)", "Gross Internet (CN bán)", False),
            ("table2", "Bảng 2 – Kết Quả Rời mạng Internet (CNQL)", "Rời mạng Internet (CNQL)", True),
            ("table3", "Bảng 3 – Kết Quả Net Internet (CN Bán)", "Net Internet (CN bán)", False),
            ("table4", "Bảng 4 – Kết Quả Camera (thiết bị) theo CN bán", "Camera (thiết bị) theo CN bán", False),
        ]

    payload: Dict[str, Any] = {"product": str(product).upper()}
    max_ytd_month = 0
    for key, title, sec_name, is_inverse in table_specs:
        sec_key = normalize_key(sec_name)
        tbl = _build_single_cn2026_table(
            table_key=key,
            title=title,
            result_section=results.get(sec_key),
            plan_section=plans.get(sec_key),
            selected_branches=selected_branches,
            is_inverse=is_inverse,
        )
        max_ytd_month = max(max_ytd_month, int(tbl.get("ytd_month") or 0))
        payload[key] = tbl

    payload["ytd_month"] = max_ytd_month
    if str(product).upper() == "FPL":
        payload["table4"] = None
        payload["table5_chart"] = None
        return payload

    # Table 5: Biểu đồ PTTB theo CNQL (sheet gid=102241602)
    sec_int = cnql.get(normalize_key("Gross Internet CNQL")) or {}
    sec_fpl = cnql.get(normalize_key("Gross FPT Play theo Hợp đồng CNQL")) or {}
    sec_cam = cnql.get(normalize_key("Camera (thiết bị) CNQL")) or {}

    int_rows = sec_int.get("rows") or []
    fpl_rows = sec_fpl.get("rows") or []
    cam_rows = sec_cam.get("rows") or []

    cnql_month = 0
    for rows in (int_rows, fpl_rows, cam_rows):
        for m in range(12, 0, -1):
            mk = f"T{m}"
            if any((r.get("months") or {}).get(mk) is not None for r in rows):
                cnql_month = max(cnql_month, m)
                break

    int_by_code = {str(r.get("branch_code", "")).upper(): r for r in int_rows if r.get("branch_code")}
    fpl_by_code = {str(r.get("branch_code", "")).upper(): r for r in fpl_rows if r.get("branch_code")}
    cam_by_code = {str(r.get("branch_code", "")).upper(): r for r in cam_rows if r.get("branch_code")}

    ordered_cnql_codes: List[str] = []
    seen_cnql = set()
    for rows in (int_rows, fpl_rows, cam_rows):
        for r in rows:
            code = str(r.get("branch_code", "")).upper()
            if code and code not in seen_cnql:
                seen_cnql.add(code)
                ordered_cnql_codes.append(code)

    selected_set = {normalize_code(b) for b in (selected_branches or []) if b}
    if selected_set:
        ordered_cnql_codes = [c for c in ordered_cnql_codes if c in selected_set]

    cnql_summary_rows: List[Dict[str, Any]] = []
    for code in ordered_cnql_codes:
        ri = int_by_code.get(code) or {}
        rf = fpl_by_code.get(code) or {}
        rc = cam_by_code.get(code) or {}
        branch_display = str(ri.get("branch_display") or rf.get("branch_display") or rc.get("branch_display") or code)

        by_month: Dict[str, Dict[str, int]] = {}
        ytd_int = 0
        ytd_fpl = 0
        ytd_cam = 0
        for m in range(1, 13):
            mk = f"T{m}"
            vi = (ri.get("months") or {}).get(mk)
            vf = (rf.get("months") or {}).get(mk)
            vc = (rc.get("months") or {}).get(mk)
            by_month[mk] = {
                "gross_internet": int(vi) if vi is not None else 0,
                "gross_fpt_play": int(vf) if vf is not None else 0,
                "camera": int(vc) if vc is not None else 0,
            }
            if m <= cnql_month:
                ytd_int += by_month[mk]["gross_internet"]
                ytd_fpl += by_month[mk]["gross_fpt_play"]
                ytd_cam += by_month[mk]["camera"]

        cnql_summary_rows.append(
            {
                "branch_code": code,
                "branch_display": branch_display,
                "ytd_gross_internet": ytd_int,
                "ytd_gross_fpt_play": ytd_fpl,
                "ytd_camera": ytd_cam,
                "by_month": by_month,
            }
        )

    # Sắp xếp chi nhánh giảm dần theo Gross Internet CNQL lũy kế
    cnql_summary_rows.sort(
        key=lambda r: (-int(r["ytd_gross_internet"]), _branch_sort_num(r["branch_code"], r["branch_display"]))
    )

    periods = ["Y2026"] + [f"T{m}" for m in range(1, cnql_month + 1)]
    series_by_period: Dict[str, Dict[str, List[int]]] = {
        "Y2026": {
            "gross_internet": [int(r["ytd_gross_internet"]) for r in cnql_summary_rows],
            "gross_fpt_play": [int(r["ytd_gross_fpt_play"]) for r in cnql_summary_rows],
            "camera": [int(r["ytd_camera"]) for r in cnql_summary_rows],
        }
    }
    for m in range(1, cnql_month + 1):
        mk = f"T{m}"
        series_by_period[mk] = {
            "gross_internet": [int(r["by_month"][mk]["gross_internet"]) for r in cnql_summary_rows],
            "gross_fpt_play": [int(r["by_month"][mk]["gross_fpt_play"]) for r in cnql_summary_rows],
            "camera": [int(r["by_month"][mk]["camera"]) for r in cnql_summary_rows],
        }

    cnql_totals = {
        "branch_code": "TỔNG HCM",
        "branch_display": "HCM",
        "ytd_gross_internet": sum(r["ytd_gross_internet"] for r in cnql_summary_rows),
        "ytd_gross_fpt_play": sum(r["ytd_gross_fpt_play"] for r in cnql_summary_rows),
        "ytd_camera": sum(r["ytd_camera"] for r in cnql_summary_rows),
    }

    payload["ytd_month"] = max_ytd_month
    payload["table5_chart"] = {
        "ytd_month": cnql_month,
        "labels": [r["branch_display"] for r in cnql_summary_rows],
        "branch_codes": [r["branch_code"] for r in cnql_summary_rows],
        "periods": periods,
        "series_by_period": series_by_period,
        "rows": cnql_summary_rows,
        "totals": cnql_totals,
    }
    return payload
