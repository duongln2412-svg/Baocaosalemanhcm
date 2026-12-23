"""Dịch vụ phân quyền Quản trị viên (Admin) và Người xem (Viewer).

Sử dụng cookie ký số HMAC-SHA256 không trạng thái (stateless) nên hoạt động ổn định
trên cả máy cục bộ lẫn môi trường Serverless (Vercel).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Optional

from fastapi import HTTPException, Request, status

from app.config import Settings, get_settings

ADMIN_COOKIE_NAME = "admin_session"
CN2026_COOKIE_NAME = "cn2026_session"
ADMIN_SESSION_TTL_SECONDS = 24 * 60 * 60  # 24 giờ


def _derive_signing_key(settings: Settings) -> bytes:
    """Lấy khóa bí mật ký cookie từ SESSION_SECRET hoặc suy xuất ổn định từ cấu hình Admin."""
    secret = settings.session_secret.strip()
    if secret:
        return hashlib.sha256(secret.encode("utf-8")).digest()
    seed = f"{settings.admin_username}:{settings.admin_password}:{settings.google_spreadsheet_id}:saleman-v1"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def verify_admin_credentials(settings: Settings, username: str, password: str) -> bool:
    """Kiểm tra tài khoản/mật khẩu Admin bằng so sánh hằng thời gian."""
    expected_user = settings.admin_username.strip()
    expected_pass = settings.admin_password
    if not expected_user or not expected_pass:
        return False
    user_ok = hmac.compare_digest(username.strip(), expected_user)
    pass_ok = hmac.compare_digest(password, expected_pass)
    return user_ok and pass_ok


def create_admin_session_token(
    settings: Settings,
    username: str,
    ttl_seconds: int = ADMIN_SESSION_TTL_SECONDS,
) -> str:
    """Tạo token phiên đăng nhập Admin có thời hạn và chữ ký HMAC-SHA256."""
    payload = {
        "u": username.strip(),
        "r": "admin",
        "exp": int(time.time()) + ttl_seconds,
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw_bytes).decode("ascii")
    sig = hmac.new(_derive_signing_key(settings), b64_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}"


def verify_admin_session_token(settings: Settings, token: Optional[str]) -> Optional[str]:
    """Xác thực chữ ký và hạn dùng của token Admin; trả về username nếu hợp lệ."""
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    b64_payload, provided_sig = parts
    expected_sig = hmac.new(
        _derive_signing_key(settings), b64_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None
    try:
        decoded = base64.urlsafe_b64decode(b64_payload.encode("ascii")).decode("utf-8")
        data = json.loads(decoded)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("r") != "admin":
        return None
    exp = int(data.get("exp", 0) or 0)
    if exp < int(time.time()):
        return None
    username = str(data.get("u", "")).strip()
    return username or None


def get_current_admin(request: Request, settings: Optional[Settings] = None) -> Optional[str]:
    """Đọc cookie admin_session từ request; trả về username nếu là Admin hợp lệ."""
    cfg = settings or get_settings()
    token = request.cookies.get(ADMIN_COOKIE_NAME)
    return verify_admin_session_token(cfg, token)


def require_admin(request: Request) -> str:
    """FastAPI dependency chặn mọi thao tác chỉnh sửa/upload nếu chưa đăng nhập Admin."""
    username = get_current_admin(request)
    if not username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản Quản trị viên (Admin) mới được phép chỉnh sửa và cập nhật dữ liệu.",
        )
    return username


def verify_cn2026_password(settings: Settings, password: str) -> bool:
    """Kiểm tra mật khẩu truy cập Tab Kết Quả CN 2026 bằng so sánh hằng thời gian."""
    expected = settings.cn2026_access_password
    if not expected:
        return False
    return hmac.compare_digest(password, expected)


def create_cn2026_session_token(
    settings: Settings,
    ttl_seconds: int = ADMIN_SESSION_TTL_SECONDS,
) -> str:
    """Tạo token phiên truy cập Tab Kết Quả CN 2026 có chữ ký HMAC-SHA256."""
    payload = {
        "r": "cn2026",
        "exp": int(time.time()) + ttl_seconds,
    }
    raw_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw_bytes).decode("ascii")
    sig = hmac.new(_derive_signing_key(settings), b64_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}"


def verify_cn2026_session_token(settings: Settings, token: Optional[str]) -> bool:
    """Xác thực chữ ký và hạn dùng token truy cập Tab Kết Quả CN 2026."""
    if not token or "." not in token:
        return False
    parts = token.split(".", 1)
    if len(parts) != 2:
        return False
    b64_payload, provided_sig = parts
    expected_sig = hmac.new(
        _derive_signing_key(settings), b64_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return False
    try:
        decoded = base64.urlsafe_b64decode(b64_payload.encode("ascii")).decode("utf-8")
        data = json.loads(decoded)
    except Exception:
        return False
    if not isinstance(data, dict) or data.get("r") != "cn2026":
        return False
    exp = int(data.get("exp", 0) or 0)
    return exp >= int(time.time())


def has_cn2026_access(request: Request, settings: Optional[Settings] = None) -> bool:
    """Kiểm tra cookie cn2026_session từ request; trả True nếu đã nhập đúng mật khẩu."""
    cfg = settings or get_settings()
    token = request.cookies.get(CN2026_COOKIE_NAME)
    return verify_cn2026_session_token(cfg, token)
