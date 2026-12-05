/**
 * Google Apps Script Web App — Đồng bộ tự động Data INT (gid=1845055220)
 * và Data FPL (gid=754259086) từ Dashboard Báo cáo Kinh doanh vào Google Sheets.
 *
 * CÁCH CÀI ĐẶT (chỉ làm 1 lần, mất ~30 giây, không cần Google Cloud):
 * 1. Mở Google Sheet -> Tiện ích mở rộng (Extensions) -> Apps Script.
 * 2. Xóa code mặc định, dán toàn bộ nội dung file này vào rồi bấm Lưu (Ctrl+S).
 * 3. Bấm "Triển khai" (Deploy) -> "Triển khai mới" (New deployment).
 *    - Chọn loại (Select type): Ứng dụng web (Web app)
 *    - Thực thi dưới dạng (Execute as): Tôi (Me)
 *    - Người có quyền truy cập (Who has access): Bất kỳ ai (Anyone)
 * 4. Bấm "Triển khai" (Deploy) -> Cấp quyền -> Copy URL Web App (dạng https://script.google.com/macros/s/.../exec)
 * 5. Gán URL đó vào biến GOOGLE_APPS_SCRIPT_URL trong file .env (local) và trên Vercel Environment Variables.
 */

// (Tùy chọn) Đặt mã bảo mật nếu muốn khớp với GOOGLE_APPS_SCRIPT_SECRET trong .env / Vercel.
// Để rỗng "" nếu không dùng secret riêng.
var SECRET_TOKEN = "";

function doPost(e) {
  try {
    var payload = JSON.parse(e.postData.contents);

    if (SECRET_TOKEN && payload.secret !== SECRET_TOKEN) {
      return jsonResponse({ ok: false, error: "Sai SECRET_TOKEN xác thực." });
    }

    var targetGid = Number(payload.gid);
    var rows = payload.rows || [];
    var mode = payload.mode || "replace";
    var startRow = Number(payload.start_row || 1);

    if (!targetGid || !rows.length) {
      return jsonResponse({ ok: false, error: "Thiếu gid hoặc dữ liệu rows rỗng." });
    }

    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sheet = null;
    var sheets = ss.getSheets();
    for (var i = 0; i < sheets.length; i++) {
      if (sheets[i].getSheetId() === targetGid) {
        sheet = sheets[i];
        break;
      }
    }

    if (!sheet) {
      return jsonResponse({ ok: false, error: "Không tìm thấy tab có gid=" + targetGid });
    }

    var numRows = rows.length;
    var numCols = rows[0].length;

    if (mode === "replace") {
      sheet.clearContents();
      startRow = 1;
    }

    // Đảm bảo đủ số dòng / số cột trước khi ghi lô dữ liệu
    if (sheet.getMaxRows() < startRow + numRows - 1) {
      sheet.insertRowsAfter(sheet.getMaxRows(), startRow + numRows - 1 - sheet.getMaxRows());
    }
    if (sheet.getMaxColumns() < numCols) {
      sheet.insertColumnsAfter(sheet.getMaxColumns(), numCols - sheet.getMaxColumns());
    }

    sheet.getRange(startRow, 1, numRows, numCols).setValues(rows);
    SpreadsheetApp.flush();

    return jsonResponse({
      ok: true,
      gid: String(targetGid),
      sheet_name: sheet.getName(),
      mode: mode,
      start_row: startRow,
      written_rows: numRows,
      written_cols: numCols
    });
  } catch (err) {
    return jsonResponse({ ok: false, error: String(err) });
  }
}

function doGet() {
  return jsonResponse({ ok: true, message: "Báo cáo Kinh doanh Sheets Sync Webhook đang hoạt động." });
}

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
