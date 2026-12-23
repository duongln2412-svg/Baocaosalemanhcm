"""Bộ nhớ đệm (TTL cache 5 phút) cho dữ liệu Google Sheets."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Generic, Optional, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Cache an toàn đa luồng với single-flight (chống tải trùng) và làm mới nền (SWR)."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self._ttl_seconds = max(1, ttl_seconds)
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._value: Optional[T] = None
        self._expires_at: float = 0.0
        self._loaded_at: Optional[datetime] = None
        self._is_loading: bool = False
        self._last_error: Optional[BaseException] = None

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    @property
    def loaded_at(self) -> Optional[datetime]:
        with self._lock:
            return self._loaded_at

    def _run_load(self, loader: Callable[[], T]) -> T:
        """Thực thi loader an toàn bên ngoài lock chính và đánh thức các luồng đang chờ."""
        try:
            fresh_value = loader()
        except BaseException as exc:
            with self._lock:
                self._is_loading = False
                self._last_error = exc
                self._cond.notify_all()
            raise

        with self._lock:
            self._value = fresh_value
            self._expires_at = time.monotonic() + self._ttl_seconds
            self._loaded_at = datetime.now(timezone.utc)
            self._is_loading = False
            self._last_error = None
            self._cond.notify_all()
            return self._value

    def _trigger_background_refresh(self, loader: Callable[[], T]) -> None:
        """Làm mới dữ liệu ở luồng nền khi cache hết hạn (SWR) trên máy chủ thường trực."""
        def _bg() -> None:
            try:
                self._run_load(loader)
            except Exception:
                # Giữ nguyên bản cache cũ nếu lần tải nền tạm thời gặp lỗi mạng
                pass

        t = threading.Thread(target=_bg, daemon=True)
        t.start()

    def get_or_load(self, loader: Callable[[], T], force_refresh: bool = False) -> T:
        """Lấy dữ liệu từ cache hoặc đồng bộ tải 1 lần duy nhất cho mọi request đồng thời."""
        now = time.monotonic()
        is_serverless = bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
        with self._lock:
            if not force_refresh and self._value is not None:
                if now < self._expires_at:
                    return self._value
                # Stale-While-Revalidate: trả ngay dữ liệu cũ (<5ms) và âm thầm làm mới ở nền
                if not is_serverless:
                    if not self._is_loading:
                        self._is_loading = True
                        self._trigger_background_refresh(loader)
                    return self._value

            # Single-flight: nếu luồng khác đang tải, chờ kết quả đó thay vì gọi Google Sheets lần 2
            if self._is_loading:
                while self._is_loading:
                    self._cond.wait()
                if self._last_error is None and self._value is not None:
                    return self._value
                if self._last_error is not None:
                    raise self._last_error

            self._is_loading = True
            self._last_error = None

        return self._run_load(loader)

    def invalidate(self) -> None:
        """Xóa cache ngay lập tức để lần gọi tiếp theo tải lại dữ liệu mới."""
        with self._lock:
            self._value = None
            self._expires_at = 0.0
            self._loaded_at = None
