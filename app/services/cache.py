"""Bộ nhớ đệm (TTL cache 5 phút) cho dữ liệu Google Sheets."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Callable, Generic, Optional, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Cache an toàn đa luồng với thời gian sống (TTL) và hỗ trợ làm mới ngay lập tức."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self._ttl_seconds = max(1, ttl_seconds)
        self._lock = threading.RLock()
        self._value: Optional[T] = None
        self._expires_at: float = 0.0
        self._loaded_at: Optional[datetime] = None

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    @property
    def loaded_at(self) -> Optional[datetime]:
        with self._lock:
            return self._loaded_at

    def get_or_load(self, loader: Callable[[], T], force_refresh: bool = False) -> T:
        """Lấy dữ liệu từ cache nếu còn hạn; ngược lại gọi loader để tải mới."""
        now = time.monotonic()
        with self._lock:
            if not force_refresh and self._value is not None and now < self._expires_at:
                return self._value

        # Tải dữ liệu bên ngoài lock để không chặn các request khác khi đang đọc mạng
        fresh_value = loader()

        with self._lock:
            self._value = fresh_value
            self._expires_at = time.monotonic() + self._ttl_seconds
            self._loaded_at = datetime.now(timezone.utc)
            return self._value

    def invalidate(self) -> None:
        """Xóa cache ngay lập tức để lần gọi tiếp theo tải lại dữ liệu mới."""
        with self._lock:
            self._value = None
            self._expires_at = 0.0
            self._loaded_at = None
