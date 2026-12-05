"""Dịch vụ upload, lọc trùng (giữ chi tiết mới nhất) và đồng bộ Data INT / Data FPL lên Google Sheets.

Quy tắc đồng bộ:
- Data INT -> đồng bộ vào tab gid=1845055220 (GOOGLE_SPREADSHEET_ID)
- Data FPL -> đồng bộ vào tab gid=754259086 (GOOGLE_SPREADSHEET_ID)
- Lọc trùng theo mã Hợp đồng (trim + UPPERCASE):
  * Trong cùng file upload: giữ dòng có mốc cập nhật mới nhất (Ngày hủy dịch vụ / Ngày Online / Ngày bán / Ngày tạo HĐ; nếu bằng nhau lấy dòng sau cùng).
  * Giữa dữ liệu cũ trên Google Sheets và dữ liệu mới upload: dữ liệu mới upload luôn ghi đè để giữ chi tiết mới nhất, giữ nguyên vị trí dòng cũ và nối thêm HĐ mới ở cuối, đánh lại STT 1..N.
- Nếu có Google Service Account JSON (quyền Chỉnh sửa / Editor): ghi trực tiếp lên Google Sheets.
- Nếu chưa cấu hình Service Account hoặc chỉ có quyền Xem (Viewer): lưu bản đã gộp & lọc trùng tại data/staged_{product}.csv để Dashboard hiển thị ngay dữ liệu mới nhất, đồng thời thông báo hướng dẫn cấp quyền Editor để ghi trực tiếp lên Google Sheets.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import openpyxl
import pandas as pd

from app.config import Settings
from app.models.schemas import ProductType
from app.services.sheets_loader import (
    deduplicate_columns,
    find_column,
    normalize_key,
    parse_vn_date_series,
    rows_to_dataframe,
)

BASE_DIR = Path(__file__).resolve().parent.parent.parent
# Trên Vercel Serverless, thư mục mã nguồn chỉ đọc -> dùng /tmp cho dữ liệu tạm
STAGED_DIR = (
    Path(tempfile.gettempdir()) / "baocaosaleman_data"
    if os.environ.get("VERCEL")
    else BASE_DIR / "data"
)


def get_staged_path(product: ProductType) -> Path:
    """Trả về đường dẫn file lưu tạm đã gộp/lọc trùng cho INT hoặc FPL."""
    return STAGED_DIR / f"staged_{product.lower()}.csv"


def get_staged_products() -> List[str]:
    """Liệt kê các sản phẩm hiện đang có dữ liệu upload tạm local."""
    result: List[str] = []
    for prod in ("INT", "FPL"):
        if get_staged_path(prod).exists():
            result.append(prod)
    return result


def load_staged_raw_df(product: ProductType) -> Optional[pd.DataFrame]:
    """Đọc DataFrame thô từ file staged local (nếu có)."""
    path = get_staged_path(product)
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8-sig")
    parsed_rows = list(csv.reader(io.StringIO(text)))
    if not parsed_rows:
        return None
    return rows_to_dataframe(parsed_rows)


def clear_staged_contracts(product: ProductType) -> bool:
    """Xóa file staged local của sản phẩm (INT hoặc FPL)."""
    path = get_staged_path(product)
    if path.exists():
        path.unlink()
        return True
    return False


def get_staged_csv_bytes(product: ProductType) -> Optional[bytes]:
    """Đọc nội dung CSV UTF-8 BOM của file staged để người dùng tải xuống."""
    path = get_staged_path(product)
    if not path.exists():
        return None
    return path.read_bytes()


def _format_cell_value(val: Any) -> str:
    """Chuẩn hóa giá trị ô đọc từ Excel/CSV thành chuỗi sạch, giữ định dạng ngày M/D/YYYY như Google Sheets."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    if isinstance(val, datetime):
        return f"{val.month}/{val.day}/{val.year}"
    if isinstance(val, date):
        return f"{val.month}/{val.day}/{val.year}"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val)
    text = str(val).strip()
    if text in {"nan", "None", "NaT"}:
        return ""
    # Nếu pandas/Excel chuỗi hóa datetime dạng '2026-12-03 00:00:00' -> chuyển sang '12/3/2026'
    if len(text) == 19 and text.endswith(" 00:00:00") and text[4] == "-" and text[7] == "-":
        try:
            dt = datetime.strptime(text[:10], "%Y-%m-%d")
            return f"{dt.month}/{dt.day}/{dt.year}"
        except ValueError:
            pass
    return text


def parse_uploaded_file(file_bytes: bytes, filename: str) -> pd.DataFrame:
    """Đọc file upload (.xlsx, .xls, .csv) thành DataFrame thô giữ nguyên cấu trúc cột."""
    if not file_bytes:
        raise ValueError("File tải lên bị rỗng.")

    ext = Path(filename or "").suffix.lower()
    if ext == ".xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        try:
            ws = wb.active
            raw_rows = [
                [_format_cell_value(cell) for cell in row]
                for row in ws.iter_rows(values_only=True)
            ]
        finally:
            wb.close()
        df = rows_to_dataframe(raw_rows)
    elif ext == ".xls":
        raw_df = pd.read_excel(io.BytesIO(file_bytes), dtype=object, header=None)
        raw_rows = [
            [_format_cell_value(cell) for cell in row]
            for row in raw_df.values.tolist()
        ]
        df = rows_to_dataframe(raw_rows)
    elif ext == ".csv":
        decoded = None
        for enc in ("utf-8-sig", "utf-8", "cp1258", "latin1"):
            try:
                decoded = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            raise ValueError("Không thể giải mã bảng mã ký tự của file CSV.")
        raw_rows = list(csv.reader(io.StringIO(decoded)))
        df = rows_to_dataframe(raw_rows)
    else:
        raise ValueError("Chỉ hỗ trợ định dạng file Excel (.xlsx, .xls) hoặc CSV (.csv).")

    if df.empty:
        raise ValueError(f"File '{filename}' không có dòng dữ liệu hợp đồng nào.")

    contract_col = find_column(df, ["Hợp đồng", "Số hợp đồng", "Mã hợp đồng", "Hop dong"])
    if not contract_col:
        raise ValueError(
            f"File '{filename}' thiếu cột 'Hợp đồng' để nhận diện và lọc trùng. "
            "Vui lòng kiểm tra lại dòng tiêu đề của file."
        )

    return df


def _build_occurrence_keys(columns: List[str]) -> List[Tuple[str, int]]:
    """Tạo khóa (tên chuẩn hóa, thứ tự xuất hiện) để ánh xạ chính xác cả cột trùng tên (VD: Loại dịch vụ)."""
    counts: Dict[str, int] = {}
    keys: List[Tuple[str, int]] = []
    for col in columns:
        # Bỏ hậu tố _2, _3 do deduplicate_columns thêm vào khi so khớp
        base = col
        if "_" in col and col.rsplit("_", 1)[1].isdigit():
            base = col.rsplit("_", 1)[0]
        norm = normalize_key(base)
        counts[norm] = counts.get(norm, 0) + 1
        keys.append((norm, counts[norm]))
    return keys


def _align_uploaded_to_target(
    target_columns: List[str],
    uploaded_df: pd.DataFrame,
) -> Tuple[List[str], pd.DataFrame]:
    """Căn chỉnh cột của file upload khớp đúng thứ tự cột trên Google Sheet đích."""
    if not target_columns:
        return list(uploaded_df.columns), uploaded_df.copy()

    target_keys = _build_occurrence_keys(target_columns)
    upload_cols = list(uploaded_df.columns)
    upload_keys = _build_occurrence_keys(upload_cols)

    upload_by_occ: Dict[Tuple[str, int], str] = {
        occ_key: col for occ_key, col in zip(upload_keys, upload_cols)
    }
    upload_by_first: Dict[str, str] = {}
    for (norm, _), col in zip(upload_keys, upload_cols):
        upload_by_first.setdefault(norm, col)

    aligned_data: Dict[str, pd.Series] = {}
    for tgt_col, occ_key in zip(target_columns, target_keys):
        src_col = upload_by_occ.get(occ_key)
        if not src_col and occ_key[1] == 1:
            src_col = upload_by_first.get(occ_key[0])
        if src_col and src_col in uploaded_df.columns:
            aligned_data[tgt_col] = uploaded_df[src_col].map(_format_cell_value)
        else:
            aligned_data[tgt_col] = pd.Series([""] * len(uploaded_df), index=uploaded_df.index)

    return target_columns, pd.DataFrame(aligned_data, index=uploaded_df.index)


def _compute_recency_timestamps(df: pd.DataFrame) -> pd.Series:
    """Tính mốc thời gian mới nhất của từng dòng hợp đồng để giữ bản ghi mới nhất khi trùng."""
    if df.empty:
        return pd.Series(dtype="int64")

    date_candidates = [
        "Ngày hủy dịch vụ",
        "Ngày Online",
        "Ngày Active",
        "Ngày bán",
        "Ngày tạo HĐ",
    ]
    max_ts = pd.Series([0] * len(df), index=df.index, dtype="int64")
    for cand in date_candidates:
        col = find_column(df, [cand])
        if col and col in df.columns:
            parsed = parse_vn_date_series(df[col])
            # Chuyển Timestamp hợp lệ thành ordinal giây, NaT thành 0
            ts = parsed.map(lambda x: int(x.timestamp()) if pd.notna(x) else 0)
            max_ts = max_ts.combine(ts, max)
    return max_ts


def merge_and_deduplicate_contracts(
    existing_df: pd.DataFrame,
    uploaded_df: pd.DataFrame,
) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Gộp dữ liệu cũ + dữ liệu mới upload, lọc trùng theo mã Hợp đồng và giữ chi tiết mới nhất.

    Quy tắc:
    1) Loại bỏ dòng trống hoàn toàn.
    2) Trong nội bộ file upload: nếu trùng mã Hợp đồng, giữ bản có ngày cập nhật mới nhất (hòa nhau giữ dòng sau).
    3) Giữa dữ liệu cũ và file upload: nếu trùng mã Hợp đồng, bản trong file upload luôn thay thế bản cũ
       để đảm bảo giữ chi tiết mới nhất (giữ nguyên vị trí dòng cũ trên sheet).
    4) Các hợp đồng mới hoàn toàn được nối thêm ở cuối và tự động đánh lại STT (nếu có cột STT).
    """
    has_existing = existing_df is not None and not existing_df.empty
    if has_existing:
        base_cols = deduplicate_columns(list(existing_df.columns))
        base_df = existing_df.copy()
        base_df.columns = base_cols
        for col in base_cols:
            base_df[col] = base_df[col].map(_format_cell_value)
    else:
        base_cols = deduplicate_columns(list(uploaded_df.columns))
        base_df = pd.DataFrame(columns=base_cols)

    up_df_raw = uploaded_df.copy()
    up_df_raw.columns = deduplicate_columns(list(up_df_raw.columns))
    target_cols, up_aligned = _align_uploaded_to_target(base_cols, up_df_raw)

    contract_col = find_column(up_aligned, ["Hợp đồng", "Số hợp đồng", "Mã hợp đồng", "Hop dong"])
    if not contract_col:
        raise ValueError("Không tìm thấy cột 'Hợp đồng' sau khi chuẩn hóa cột.")

    # Lọc bỏ dòng trống trong file upload
    non_empty_up = up_aligned.apply(lambda r: any(str(v).strip() != "" for v in r), axis=1)
    up_aligned = up_aligned.loc[non_empty_up].reset_index(drop=True)
    uploaded_rows_count = int(len(up_aligned))

    # Lọc trùng trong nội bộ file upload: giữ dòng có mốc thời gian mới nhất, hòa thì giữ dòng sau cùng
    up_aligned["_ckey"] = up_aligned[contract_col].astype(str).str.strip().str.upper()
    up_aligned["_ts"] = _compute_recency_timestamps(up_aligned)
    up_aligned["_ord"] = range(len(up_aligned))

    up_with_id = up_aligned.loc[up_aligned["_ckey"] != ""].copy()
    up_without_id = up_aligned.loc[up_aligned["_ckey"] == ""].copy()

    # Sắp xếp theo (_ts, _ord) tăng dần rồi keep='last' để giữ chi tiết mới nhất
    up_with_id_sorted = up_with_id.sort_values(by=["_ts", "_ord"], ascending=[True, True])
    up_dedup_with_id = up_with_id_sorted.drop_duplicates(subset=["_ckey"], keep="last")
    # Khôi phục thứ tự gốc của file upload cho các dòng giữ lại
    up_dedup_with_id = up_dedup_with_id.sort_values(by=["_ord"], ascending=[True])

    internal_dups = int(len(up_with_id) - len(up_dedup_with_id))
    uploaded_unique_count = int(len(up_dedup_with_id) + len(up_without_id))

    # Map mã HĐ mới upload -> dict giá trị dòng mới nhất
    uploaded_by_key: Dict[str, Dict[str, str]] = {}
    for _, row in up_dedup_with_id.iterrows():
        uploaded_by_key[row["_ckey"]] = {col: row[col] for col in target_cols}

    # Xử lý dữ liệu cũ trên sheet (lọc trùng nội bộ nếu sheet cũ từng có trùng)
    final_rows: List[Dict[str, str]] = []
    seen_existing_keys: Dict[str, int] = {}
    updated_existing_count = 0

    if not base_df.empty:
        non_empty_base = base_df.apply(lambda r: any(str(v).strip() != "" for v in r), axis=1)
        base_clean = base_df.loc[non_empty_base].reset_index(drop=True)
        for _, row in base_clean.iterrows():
            ckey = str(row[contract_col]).strip().upper()
            row_dict = {col: row[col] for col in target_cols}
            if ckey:
                if ckey in seen_existing_keys:
                    # Sheet cũ có dòng trùng -> thay bằng bản sau cùng của sheet cũ
                    final_rows[seen_existing_keys[ckey]] = row_dict
                else:
                    seen_existing_keys[ckey] = len(final_rows)
                    final_rows.append(row_dict)
            else:
                final_rows.append(row_dict)

    # Ghi đè dòng trùng bằng chi tiết mới nhất từ file upload, và nối thêm HĐ mới
    newly_added_count = 0
    for ckey, new_row_dict in uploaded_by_key.items():
        if ckey in seen_existing_keys:
            idx = seen_existing_keys[ckey]
            # Giữ chi tiết mới nhất từ bản upload (nếu ô nào bản upload rỗng nhưng bản cũ có?
            # Quy tắc nghiệp vụ: bản mới nhất có thể cập nhật trạng thái/ngày online/hủy -> ghi đè toàn dòng mới nhất)
            final_rows[idx] = new_row_dict
            updated_existing_count += 1
        else:
            seen_existing_keys[ckey] = len(final_rows)
            final_rows.append(new_row_dict)
            newly_added_count += 1

    # Nối thêm các dòng không có mã hợp đồng (nếu có)
    for _, row in up_without_id.iterrows():
        final_rows.append({col: row[col] for col in target_cols})
        newly_added_count += 1

    merged_df = pd.DataFrame(final_rows, columns=target_cols)

    # Đánh lại cột STT (1..N) nếu tồn tại
    stt_col = find_column(merged_df, ["STT"])
    if stt_col and stt_col in merged_df.columns and not merged_df.empty:
        merged_df[stt_col] = [str(i) for i in range(1, len(merged_df) + 1)]

    stats = {
        "uploaded_rows": uploaded_rows_count,
        "uploaded_unique": uploaded_unique_count,
        "internal_duplicates_removed": internal_dups,
        "updated_existing": updated_existing_count,
        "newly_added": newly_added_count,
        "total_after_merge": int(len(merged_df)),
    }
    return merged_df, stats


def _restore_original_headers(columns: List[str]) -> List[str]:
    """Chuyển tên cột nội bộ (VD: 'Loại dịch vụ_2') về đúng tiêu đề gốc khi ghi lên Google Sheets."""
    restored: List[str] = []
    for col in columns:
        if col.startswith("Unnamed_"):
            restored.append("")
        elif "_" in col and col.rsplit("_", 1)[1].isdigit():
            restored.append(col.rsplit("_", 1)[0])
        else:
            restored.append(col)
    return restored


def _has_service_account(settings: Settings) -> bool:
    if settings.google_service_account_json.strip():
        return True
    return Path(settings.google_service_account_file).exists()


def _has_apps_script(settings: Settings) -> bool:
    return bool((settings.google_apps_script_url or "").strip())


def _sync_rows_via_apps_script(
    settings: Settings,
    target_gid: str,
    out_values: List[List[str]],
    chunk_size: int = 1500,
) -> Dict[str, Any]:
    """Đồng bộ toàn bộ bảng lên Google Sheets thông qua Google Apps Script Web App (chia lô)."""
    url = (settings.google_apps_script_url or "").strip()
    if not url:
        raise ValueError("Chưa cấu hình GOOGLE_APPS_SCRIPT_URL.")
    if not out_values:
        raise ValueError("Không có dữ liệu để đồng bộ lên Google Sheets.")

    secret = (settings.google_apps_script_secret or "").strip()
    total_written = 0
    sheet_name = ""

    with httpx.Client(follow_redirects=True, timeout=90.0) as client:
        for start in range(0, len(out_values), chunk_size):
            chunk = out_values[start : start + chunk_size]
            mode = "replace" if start == 0 else "append"
            payload = {
                "gid": str(target_gid),
                "mode": mode,
                "start_row": start + 1,
                "rows": chunk,
                "secret": secret,
            }
            resp = client.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            try:
                data = resp.json()
            except Exception as exc:
                snippet = resp.text[:200].replace("\n", " ")
                raise RuntimeError(
                    f"Apps Script trả về dữ liệu không phải JSON (hãy kiểm tra quyền 'Anyone' khi Deploy): {snippet}"
                ) from exc

            if not isinstance(data, dict) or not data.get("ok"):
                err_msg = data.get("error") if isinstance(data, dict) else str(data)
                raise RuntimeError(f"Apps Script báo lỗi đồng bộ gid={target_gid}: {err_msg}")

            total_written += int(data.get("written_rows", len(chunk)))
            sheet_name = str(data.get("sheet_name") or sheet_name)

    return {
        "written_rows": total_written,
        "sheet_name": sheet_name,
    }


def _write_df_to_google_sheets(
    settings: Settings,
    target_gid: str,
    merged_df: pd.DataFrame,
    existing_ws: Any = None,
) -> Tuple[bool, str, Optional[str]]:
    """Ghi DataFrame đã lọc trùng lên Google Sheets qua Service Account hoặc Apps Script Webhook.

    Trả về (synced_to_sheets, storage, error_message).
    """
    out_headers = _restore_original_headers(list(merged_df.columns))
    out_values = [out_headers] + [
        [_format_cell_value(v) for v in row]
        for row in merged_df.values.tolist()
    ]

    last_error: Optional[str] = None

    # Cách 1: Google Service Account (nếu có)
    if existing_ws is not None or _has_service_account(settings):
        try:
            ws = existing_ws or _open_gspread_worksheet(settings, target_gid)
            ws.clear()
            ws.resize(rows=max(len(out_values), 1), cols=max(len(out_headers), 1))
            batch_size = 2000
            for start in range(0, len(out_values), batch_size):
                chunk = out_values[start : start + batch_size]
                ws.update(
                    range_name=f"A{start + 1}",
                    values=chunk,
                    value_input_option="USER_ENTERED",
                )
            return True, "google_sheets", None
        except Exception as exc:
            last_error = str(exc)

    # Cách 2: Google Apps Script Web App (không cần Google Cloud Service Account)
    if _has_apps_script(settings):
        try:
            _sync_rows_via_apps_script(settings, target_gid, out_values)
            return True, "google_sheets_apps_script", None
        except Exception as exc:
            last_error = str(exc)

    return False, "local_staged", last_error


def sync_staged_to_sheets(settings: Settings, product: ProductType) -> Dict[str, Any]:
    """Đẩy ngay bản dữ liệu đã lọc trùng (staged CSV) lên Google Sheets (gid INT / FPL)."""
    target_gid = settings.gid_sales_int if product == "INT" else settings.gid_sales_fpl
    staged_df = load_staged_raw_df(product)
    if staged_df is None or staged_df.empty:
        raise ValueError(f"Hiện không có dữ liệu tạm (staged) nào cho Data {product} cần đồng bộ.")

    synced, storage, err = _write_df_to_google_sheets(settings, target_gid, staged_df)
    total_rows = int(len(staged_df))
    if not synced:
        if not _has_service_account(settings) and not _has_apps_script(settings):
            raise PermissionError(
                "Google Sheets không cho phép ghi ẩn danh dù đã mở quyền link Editor. "
                "Vui lòng cài Google Apps Script Web App (scripts/google_apps_script_sync.gs -> biến GOOGLE_APPS_SCRIPT_URL) "
                "hoặc cung cấp file khóa Google Service Account (credentials/service_account.json)."
            )
        raise RuntimeError(f"Không thể đồng bộ lên Google Sheets (gid={target_gid}): {err}")

    clear_staged_contracts(product)
    return {
        "product": product,
        "target_gid": target_gid,
        "filename": f"staged_{product.lower()}.csv",
        "synced_to_sheets": True,
        "storage": storage,
        "message": (
            f"Đã đồng bộ thành công toàn bộ {total_rows} HĐ đã lọc trùng của Data {product} "
            f"lên Google Sheets (gid={target_gid})."
        ),
        "uploaded_rows": total_rows,
        "uploaded_unique": total_rows,
        "internal_duplicates_removed": 0,
        "updated_existing": 0,
        "newly_added": 0,
        "total_after_merge": total_rows,
    }


def _open_gspread_worksheet(settings: Settings, gid: str) -> Any:
    """Mở worksheet Google Sheets với quyền đọc/ghi bằng Service Account."""
    import gspread
    from google.oauth2.service_account import Credentials

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    if settings.google_service_account_json.strip():
        info = json.loads(settings.google_service_account_json)
        creds = Credentials.from_service_account_info(info, scopes=scopes)
    else:
        sa_path = Path(settings.google_service_account_file)
        if not sa_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file Service Account: {sa_path}")
        creds = Credentials.from_service_account_file(str(sa_path), scopes=scopes)

    client = gspread.authorize(creds)
    spreadsheet = client.open_by_key(settings.google_spreadsheet_id)
    for ws in spreadsheet.worksheets():
        if str(ws.id) == str(gid):
            return ws
    raise ValueError(f"Không tìm thấy tab có gid={gid} trong Google Sheet.")


def _fetch_public_csv_df(settings: Settings, gid: str) -> pd.DataFrame:
    """Đọc dữ liệu hiện tại của tab trên Google Sheets qua link CSV công khai."""
    url = (
        f"https://docs.google.com/spreadsheets/d/"
        f"{settings.google_spreadsheet_id}/export?format=csv&gid={gid}"
    )
    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        resp = client.get(url)
    resp.raise_for_status()
    content_type = resp.headers.get("content-type", "").lower()
    if "text/html" in content_type or "<html" in resp.text[:300].lower():
        raise PermissionError(f"Tab gid={gid} đang ở chế độ riêng tư, không tải được CSV công khai.")
    return rows_to_dataframe(list(csv.reader(io.StringIO(resp.text))))


def _save_staged_csv(product: ProductType, merged_df: pd.DataFrame) -> Path:
    """Lưu bảng đã gộp & lọc trùng vào data/staged_{product}.csv (UTF-8 BOM)."""
    STAGED_DIR.mkdir(parents=True, exist_ok=True)
    path = get_staged_path(product)
    headers = _restore_original_headers(list(merged_df.columns))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in merged_df.values.tolist():
        writer.writerow([_format_cell_value(v) for v in row])
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))
    return path


def sync_contracts_upload(
    settings: Settings,
    product: ProductType,
    file_bytes: bytes,
    filename: str,
) -> Dict[str, Any]:
    """Xử lý upload file Data INT / Data FPL, lọc trùng giữ mới nhất và đồng bộ vào Google Sheets.

    Trả về dict chi tiết thống kê và trạng thái đồng bộ Google Sheets.
    """
    target_gid = settings.gid_sales_int if product == "INT" else settings.gid_sales_fpl
    uploaded_df = parse_uploaded_file(file_bytes, filename)

    # 1. Lấy dữ liệu hiện tại từ Google Sheets (ưu tiên Service Account nếu có, hoặc CSV công khai)
    existing_df = pd.DataFrame()
    ws = None
    sheets_write_error: Optional[str] = None

    if _has_service_account(settings):
        try:
            ws = _open_gspread_worksheet(settings, target_gid)
            existing_df = rows_to_dataframe(ws.get_all_values())
        except Exception as exc:
            sheets_write_error = str(exc)

    if existing_df.empty and settings.data_source_mode.strip().lower() != "demo":
        try:
            existing_df = _fetch_public_csv_df(settings, target_gid)
        except Exception as exc:
            if not sheets_write_error:
                sheets_write_error = str(exc)

    # Nếu đang có bản staged trước đó ở local thì gộp vào existing trước khi gộp file mới
    prev_staged = load_staged_raw_df(product)
    if prev_staged is not None and not prev_staged.empty:
        existing_df, _ = merge_and_deduplicate_contracts(existing_df, prev_staged)

    # 2. Gộp & lọc trùng giữ chi tiết dữ liệu mới nhất
    merged_df, stats = merge_and_deduplicate_contracts(existing_df, uploaded_df)

    # 3. Đồng bộ ghi ngược lên Google Sheets (Service Account hoặc Apps Script Web App)
    synced_to_sheets, storage, write_err = _write_df_to_google_sheets(
        settings=settings,
        target_gid=target_gid,
        merged_df=merged_df,
        existing_ws=ws,
    )
    if write_err:
        sheets_write_error = write_err

    if synced_to_sheets:
        clear_staged_contracts(product)
        message = (
            f"Đã đồng bộ trực tiếp lên Google Sheets (gid={target_gid}): "
            f"thêm mới {stats['newly_added']} HĐ, cập nhật {stats['updated_existing']} HĐ trùng (giữ bản mới nhất), "
            f"lọc {stats['internal_duplicates_removed']} dòng trùng trong file. "
            f"Tổng sau đồng bộ: {stats['total_after_merge']} HĐ."
        )
    else:
        _save_staged_csv(product, merged_df)
        if not _has_service_account(settings) and not _has_apps_script(settings):
            reason = (
                "Google Sheets không cho ghi ẩn danh dù đã mở link Editor. "
                "Cần cấu hình GOOGLE_APPS_SCRIPT_URL (cài 30 giây từ scripts/google_apps_script_sync.gs) "
                "hoặc file khóa Google Service Account (credentials/service_account.json)."
            )
        else:
            reason = (
                f"Không ghi trực tiếp được lên Google Sheets ({sheets_write_error}). "
                "Hãy kiểm tra lại cấu hình GOOGLE_APPS_SCRIPT_URL hoặc quyền Editor của Service Account."
            )
        message = (
            f"Đã lọc trùng và cập nhật ngay lên Dashboard (thêm mới {stats['newly_added']} HĐ, "
            f"cập nhật {stats['updated_existing']} HĐ trùng, tổng {stats['total_after_merge']} HĐ). "
            f"Lưu ý đồng bộ gid={target_gid}: {reason}"
        )

    return {
        "product": product,
        "target_gid": target_gid,
        "filename": filename,
        "synced_to_sheets": synced_to_sheets,
        "storage": storage,
        "message": message,
        **stats,
    }
