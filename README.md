# Dashboard Báo cáo Kinh doanh (Python FastAPI + Google Sheets)

Web dashboard theo dõi **PTTB**, **Tỉ lệ hoàn thành kế hoạch**, **Phân loại tình trạng hợp đồng**, **Cơ cấu bán HCM / bán Tỉnh**, **Trả trước / Trả sau**, **Doanh thu** và **Cơ cấu Gói dịch vụ** cho cả **INT** và **FPL**, đọc dữ liệu trực tiếp từ Google Sheets với cache 5 phút và giao diện sáng hiện đại phong cách Aceternity UI.

---

## 1. Cấu trúc thư mục

```text
BOT Báo cáo Saleman/
├── app/
│   ├── main.py                  # Điểm khởi chạy FastAPI
│   ├── config.py                # Đọc cấu hình từ .env (không hard-code khóa)
│   ├── models/
│   │   └── schemas.py           # Pydantic schemas cho API & giao diện
│   ├── routers/
│   │   ├── pages.py             # Route render HTML (Jinja2)
│   │   └── api.py               # REST API (/api/meta, /api/dashboard, /api/refresh, /api/export/*)
│   └── services/
│       ├── cache.py             # Bộ nhớ đệm TTL 5 phút + làm mới tức thì
│       ├── sheets_loader.py     # Đọc Google Sheets (Service Account / CSV / Demo) & chuẩn hóa dữ liệu
│       ├── demo_data.py         # Dữ liệu mẫu đúng 100% cấu trúc 39 cột hợp đồng
│       ├── analytics.py         # Tầng tính toán nghiệp vụ (4 bảng PKD + 5 bảng Saleman + Biểu đồ)
│       └── exporter.py          # Xuất Excel (.xlsx định dạng đẹp) & CSV (UTF-8 BOM)
├── templates/
│   ├── base.html                # Tailwind config (biến màu xanh dương đậm / cam / xanh lá), Font Be Vietnam Pro
│   ├── index.html               # Khung giao diện chính
│   └── partials/                # sidebar, filter_bar, kpi_cards, tab_pkd, tab_saleman
├── static/
│   ├── css/custom.css           # Aceternity UI spotlight, sticky table header/footer, animations
│   └── js/dashboard.js          # Alpine.js state, sort, search, pagination, Chart.js
├── scripts/
│   └── verify_sheets.py         # Script kiểm tra kết nối & in bảng kiểm chứng dữ liệu
├── tests/
│   └── test_analytics.py        # Unit tests cho quy tắc nghiệp vụ
├── .env.example                 # Mẫu biến môi trường
├── requirements.txt             # Thư viện Python
├── run.bat                      # File chạy nhanh 1-click trên Windows (tự cài .venv & mở trình duyệt)
├── vercel.json                  # Cấu hình chạy FastAPI (app/main.py) trên Vercel
├── .vercelignore                # Loại trừ file cục bộ khi deploy Vercel
└── README.md
```

---

## 2. Hướng dẫn cài đặt môi trường Python

> Yêu cầu **Python 3.11+** (nếu máy chưa có Python, cài nhanh trên Windows PowerShell bằng `winget install -e --id Python.Python.3.12` hoặc tải tại https://www.python.org/downloads/ và nhớ tick **Add python.exe to PATH**).

```powershell
# 1. Tạo môi trường ảo
python -m venv .venv

# 2. Kích hoạt môi trường ảo (Windows PowerShell)
.\.venv\Scripts\Activate.ps1

# 3. Cài đặt thư viện
pip install -r requirements.txt
```

---

## 3. Hướng dẫn xác minh & kết nối Google Sheets

> **Lưu ý quan trọng:** File Google Sheet của bạn (`1qK31VCybXnwsKCAx_YCMKiqq1oUb8Bj_`) hiện đang ở chế độ **riêng tư** (yêu cầu đăng nhập tài khoản Google). Để ứng dụng Python đọc dữ liệu trực tiếp và an toàn, hãy chọn **Cách 1 (Khuyên dùng — Service Account)** hoặc **Cách 2 (Chia sẻ link CSV công khai)**.

### Cách 1 (Khuyên dùng): Tạo Google Service Account & chia sẻ quyền đọc

1. Truy cập **Google Cloud Console**: https://console.cloud.google.com/
2. Tạo một Project mới (ví dụ: `bao-cao-kinh-doanh`).
3. Vào **APIs & Services → Library**, tìm và bấm **Enable** cho 2 API:
   - **Google Sheets API**
   - **Google Drive API**
4. Vào **IAM & Admin → Service Accounts → Create Service Account**:
   - Đặt tên (VD: `sales-dashboard-reader`) → bấm **Create and Continue** → **Done**.
5. Bấm vào Service Account vừa tạo → tab **Keys** → **Add Key → Create new key** → chọn **JSON** → tải file `.json` về máy.
6. Lưu file JSON vào thư mục `credentials/service_account.json` trong dự án (thư mục `credentials/` đã được thêm vào `.gitignore` để không bao giờ bị lộ lên Git).
7. Mở file `credentials/service_account.json`, sao chép dòng `"client_email"` (dạng `xxx@yyy.iam.gserviceaccount.com`).
8. Mở Google Sheet nguồn:
   `https://docs.google.com/spreadsheets/d/1qK31VCybXnwsKCAx_YCMKiqq1oUb8Bj_/edit`
   - Bấm nút **Chia sẻ (Share)** ở góc trên bên phải.
   - Dán địa chỉ `client_email` vào và chọn quyền **Người chỉnh sửa (Editor)** (nếu muốn dùng tính năng **Upload & Đồng bộ trực tiếp** Data INT / Data FPL lên Google Sheets) hoặc **Người xem (Viewer)** (nếu chỉ đọc) → bấm **Gửi (Send)**.
9. Cập nhật file `.env`:
   ```env
   DATA_SOURCE_MODE=service_account
   GOOGLE_SPREADSHEET_ID=1qK31VCybXnwsKCAx_YCMKiqq1oUb8Bj_
   GOOGLE_SERVICE_ACCOUNT_FILE=./credentials/service_account.json
   ```

### Cách 2: Đọc nhanh qua link export CSV công khai

1. Trên Google Sheet, bấm **Chia sẻ (Share)** → Quyền truy cập chung: chọn **Bất kỳ ai có đường liên kết** với vai trò **Người xem (Viewer)**.
2. Trong file `.env`, đặt:
   ```env
   DATA_SOURCE_MODE=csv_public
   GOOGLE_SPREADSHEET_ID=1qK31VCybXnwsKCAx_YCMKiqq1oUb8Bj_
   # Điền thêm gid của từng tab chi nhánh để lấy kế hoạch từng Saleman:
   BRANCH_SHEET_GIDS={"SG01":"<gid_SG01>","SG02":"<gid_SG02>"}
   ```

### Cách 3: Chạy thử ngay với dữ liệu mẫu (DEMO)

Mặc định file `.env` được thiết lập `DATA_SOURCE_MODE=demo` để bạn mở và kiểm thử toàn bộ giao diện, biểu đồ, lọc, phân trang và xuất Excel ngay cả khi chưa cấu hình khóa Google.

---

## 4. Kiểm tra kết nối & Chạy ứng dụng

### Bước 1: Kiểm tra đọc & chuẩn hóa dữ liệu
```powershell
python scripts/verify_sheets.py
```

### Bước 2: Chạy bộ kiểm thử nghiệp vụ (Unit Tests)
```powershell
pytest -v
```

### Bước 3: Khởi chạy Web Dashboard

**Cách nhanh (Windows):** Nhấn đúp trực tiếp vào file `run.bat` trong thư mục dự án. File sẽ tự động:
- Tạo file `.env` từ `.env.example` (nếu chưa có).
- Tạo môi trường ảo `.venv` và cài đặt thư viện trong `requirements.txt` ở lần chạy đầu tiên.
- Khởi động server FastAPI và tự mở trình duyệt tại **http://127.0.0.1:8000** (theo cấu hình `APP_HOST`/`APP_PORT` trong `.env`).

**Hoặc chạy thủ công bằng dòng lệnh:**
```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Sau đó mở trình duyệt truy cập: **http://127.0.0.1:8000**

---

## 5. Tóm tắt quy tắc nghiệp vụ đã cài đặt

- **PTTB**: Số lượng hợp đồng phát triển thuê bao mới tính theo cột `Ngày tạo HĐ` (mọi tình trạng).
- **Phân loại tình trạng**:
  - `HĐ đã online`: Có giá trị ở cột `Ngày Online`.
  - `HĐ bình thường`: Cột `Tình trạng` = `Bình thường`.
  - `HĐ đã chấm dứt`: Cột `Tình trạng` là hủy/chấm dứt và/hoặc có giá trị ở cột `Ngày hủy dịch vụ`.
- **Tỉ lệ hoàn thành**: `HĐ bình thường / Số kế hoạch` (INT hoặc FPL theo sản phẩm đang chọn). Progress bar tự đổi màu: **Xanh lá (≥100%)**, **Cam (70–99%)**, **Đỏ nhạt (<70%)**.
- **Bán HCM / Bán Tỉnh**: Theo cột `CN Quản lý` — bắt đầu bằng `HCM_` là bán HCM; còn lại là bán Tỉnh và quy đổi tên tỉnh từ tab `gid=269859099`.
- **Trả trước / Trả sau**: Theo cột `Số tháng trả trước` — ô trống quy đổi thành `1 tháng` (trả sau / kỳ 1 tháng), tự động nhóm theo các mức tháng thực tế có trong dữ liệu.
- **Doanh thu**: Tổng `Tiền hòa mạng` + tổng `Số tiền trả trước`, kèm doanh thu bình quân/HĐ định dạng VNĐ.
- **Chuẩn hóa dữ liệu**: Trim khoảng trắng, đồng nhất chữ hoa mã chi nhánh/PKD, parse ngày `dd/mm/yyyy` & `m/d/yyyy`, ép kiểu số tiền tệ, xử lý cột trùng tên (`Loại dịch vụ`), loại bỏ dòng trùng mã hợp đồng.

---

## 6. Triển khai lên Vercel

Dự án đã cấu hình sẵn [app/main.py](app/main.py), [vercel.json](vercel.json) và [.vercelignore](.vercelignore):

1. Truy cập **https://vercel.com/new** và chọn **Import** repository GitHub `Baocaosalemanhcm`.
2. Giữ nguyên Framework Preset mặc định (**Other / FastAPI**), bấm **Deploy** — Dashboard sẽ tự động chạy ở chế độ `csv_public` kết nối dữ liệu thật từ Google Sheets.
3. *(Phân quyền Admin & Upload dữ liệu trên Vercel)*: Vào **Project Settings → Environment Variables** để tùy chỉnh:
   - `ADMIN_USERNAME` (mặc định `admin`) và `ADMIN_PASSWORD` (mặc định `Admin@2026` — nên đổi sang mật khẩu mạnh của bạn)
   - `SESSION_SECRET` (chuỗi ngẫu nhiên bí mật để ký cookie phiên Admin)
   - *(Tùy chọn để Upload ghi thẳng lên Google Sheets)*: `DATA_SOURCE_MODE=service_account` và `GOOGLE_SERVICE_ACCOUNT_JSON` (nội dung 1 dòng JSON của Service Account có quyền **Editor**).
