"""Dịch vụ đếm 'Số lượt đang xem' (realtime heartbeat) và 'Số lượt đã xem' trang.

Cơ chế lưu trữ:
- Nếu có cấu hình Upstash Redis / Vercel KV (UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN
  hoặc KV_REST_API_URL + KV_REST_API_TOKEN): lưu tập trung qua Redis REST API (đồng bộ giữa
  mọi serverless instance trên Vercel và bền vững sau cold start).
- Nếu chưa cấu hình Redis: tự động dùng file JSON local (data/page_views.json trên máy local
  hoặc /tmp/baocaosaleman_data/page_views.json trên Vercel) kết hợp khóa luồng (thread-safe).
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

from app.config import Settings

BASE_DIR = Path(__file__).resolve().parent.parent.parent
STATS_DIR = (
    Path(tempfile.gettempdir()) / "baocaosaleman_data"
    if os.environ.get("VERCEL")
    else BASE_DIR / "data"
)
DEFAULT_STATS_FILE = STATS_DIR / "page_views.json"

ACTIVE_TTL_SECONDS = 60
REDIS_KEY_ACTIVE = "baocaosaleman:active_viewers"
REDIS_KEY_TOTAL = "baocaosaleman:total_views"


class PageViewTracker:
    """Theo dõi số phiên đang xem trang (active viewers) và tổng lượt đã xem (total views)."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        stats_file: Optional[Path] = None,
        active_ttl_seconds: int = ACTIVE_TTL_SECONDS,
    ) -> None:
        self._settings = settings
        self._stats_file = stats_file or DEFAULT_STATS_FILE
        self._active_ttl_seconds = max(15, int(active_ttl_seconds))
        self._lock = threading.Lock()
        self._total_views: int = 0
        self._active_sessions: Dict[str, float] = {}
        self._loaded_from_disk: bool = False

    def _get_redis_credentials(self) -> tuple[str, str]:
        """Lấy URL & Token Upstash Redis / Vercel KV nếu được cấu hình."""
        url = ""
        token = ""
        if self._settings is not None:
            url = (self._settings.upstash_redis_rest_url or "").strip()
            token = (self._settings.upstash_redis_rest_token or "").strip()
        if not url:
            url = (
                os.environ.get("UPSTASH_REDIS_REST_URL")
                or os.environ.get("KV_REST_API_URL")
                or ""
            ).strip()
        if not token:
            token = (
                os.environ.get("UPSTASH_REDIS_REST_TOKEN")
                or os.environ.get("KV_REST_API_TOKEN")
                or ""
            ).strip()
        return url.rstrip("/"), token

    def _run_redis_pipeline(self, commands: list[list[Any]]) -> Optional[list[Any]]:
        """Thực thi pipeline lệnh Redis qua Upstash/Vercel KV REST API."""
        url, token = self._get_redis_credentials()
        if not url or not token:
            return None
        try:
            with httpx.Client(timeout=3.0) as client:
                resp = client.post(
                    f"{url}/pipeline",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json=commands,
                )
                resp.raise_for_status()
                payload = resp.json()
                if isinstance(payload, list):
                    return [item.get("result") if isinstance(item, dict) else None for item in payload]
        except Exception:
            return None
        return None

    def _ensure_loaded_locked(self) -> None:
        """Nạp dữ liệu đã lưu từ file JSON local (gọi bên trong self._lock)."""
        if self._loaded_from_disk:
            return
        self._loaded_from_disk = True
        if not self._stats_file.exists():
            return
        try:
            raw = json.loads(self._stats_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._total_views = max(0, int(raw.get("total_views", 0)))
                sessions = raw.get("active_sessions", {})
                if isinstance(sessions, dict):
                    self._active_sessions = {
                        str(k): float(v)
                        for k, v in sessions.items()
                        if str(k).strip()
                    }
        except Exception:
            # Nếu file cũ bị lỗi định dạng thì khởi tạo sạch
            self._total_views = 0
            self._active_sessions = {}

    def _prune_expired_locked(self, now: float) -> None:
        """Loại bỏ các phiên quá hạn không gửi heartbeat (gọi bên trong self._lock)."""
        cutoff = now - self._active_ttl_seconds
        expired = [vid for vid, ts in self._active_sessions.items() if ts < cutoff]
        for vid in expired:
            self._active_sessions.pop(vid, None)

    def _save_locked(self) -> None:
        """Ghi nguyên tử (atomic write) ra file JSON local (gọi bên trong self._lock)."""
        try:
            self._stats_file.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "total_views": self._total_views,
                "active_sessions": self._active_sessions,
            }
            tmp_path = self._stats_file.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(self._stats_file)
        except Exception:
            # Không làm gián đoạn trang nếu hệ thống tệp tạm thời không ghi được
            pass

    @staticmethod
    def _clean_visitor_id(visitor_id: str) -> str:
        return (visitor_id or "").strip()[:128]

    def record_heartbeat(
        self,
        visitor_id: str,
        is_new_visit: bool = False,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Ghi nhận phiên đang xem trang và tăng tổng lượt đã xem nếu là lượt mở trang mới."""
        vid = self._clean_visitor_id(visitor_id)
        ts = float(now if now is not None else time.time())
        cutoff = ts - self._active_ttl_seconds

        # Ưu tiên Redis REST nếu đã cấu hình (đồng bộ đa instance trên Vercel)
        commands: list[list[Any]] = []
        if vid:
            commands.append(["ZADD", REDIS_KEY_ACTIVE, str(ts), vid])
        commands.append(["ZREMRANGEBYSCORE", REDIS_KEY_ACTIVE, "-inf", str(cutoff)])
        commands.append(["ZCARD", REDIS_KEY_ACTIVE])
        commands.append(["INCR", REDIS_KEY_TOTAL] if is_new_visit else ["GET", REDIS_KEY_TOTAL])

        redis_results = self._run_redis_pipeline(commands)
        if redis_results is not None and len(redis_results) >= 2:
            active_count = max(0, int(redis_results[-2] or 0))
            total_count = max(0, int(redis_results[-1] or 0))
            if active_count == 0 and vid:
                active_count = 1
            return {
                "active_viewers": active_count,
                "total_views": max(total_count, active_count),
                "storage": "redis",
            }

        # Fallback: lưu cục bộ (file JSON + bộ nhớ thread-safe)
        with self._lock:
            self._ensure_loaded_locked()
            self._prune_expired_locked(ts)
            if vid:
                self._active_sessions[vid] = ts
            if is_new_visit:
                self._total_views += 1
            elif self._total_views == 0 and self._active_sessions:
                self._total_views = len(self._active_sessions)
            self._save_locked()
            return {
                "active_viewers": len(self._active_sessions),
                "total_views": self._total_views,
                "storage": "local",
            }

    def record_leave(
        self,
        visitor_id: str,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Gỡ phiên khỏi danh sách đang xem khi người dùng đóng tab / rời trang."""
        vid = self._clean_visitor_id(visitor_id)
        ts = float(now if now is not None else time.time())
        cutoff = ts - self._active_ttl_seconds

        commands: list[list[Any]] = []
        if vid:
            commands.append(["ZREM", REDIS_KEY_ACTIVE, vid])
        commands.append(["ZREMRANGEBYSCORE", REDIS_KEY_ACTIVE, "-inf", str(cutoff)])
        commands.append(["ZCARD", REDIS_KEY_ACTIVE])
        commands.append(["GET", REDIS_KEY_TOTAL])

        redis_results = self._run_redis_pipeline(commands)
        if redis_results is not None and len(redis_results) >= 2:
            active_count = max(0, int(redis_results[-2] or 0))
            total_count = max(0, int(redis_results[-1] or 0))
            return {
                "active_viewers": active_count,
                "total_views": total_count,
                "storage": "redis",
            }

        with self._lock:
            self._ensure_loaded_locked()
            self._prune_expired_locked(ts)
            if vid:
                self._active_sessions.pop(vid, None)
            self._save_locked()
            return {
                "active_viewers": len(self._active_sessions),
                "total_views": self._total_views,
                "storage": "local",
            }

    def get_stats(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Trả về thống kê hiện tại (không tăng tổng lượt xem)."""
        ts = float(now if now is not None else time.time())
        cutoff = ts - self._active_ttl_seconds

        redis_results = self._run_redis_pipeline(
            [
                ["ZREMRANGEBYSCORE", REDIS_KEY_ACTIVE, "-inf", str(cutoff)],
                ["ZCARD", REDIS_KEY_ACTIVE],
                ["GET", REDIS_KEY_TOTAL],
            ]
        )
        if redis_results is not None and len(redis_results) >= 2:
            return {
                "active_viewers": max(0, int(redis_results[-2] or 0)),
                "total_views": max(0, int(redis_results[-1] or 0)),
                "storage": "redis",
            }

        with self._lock:
            self._ensure_loaded_locked()
            self._prune_expired_locked(ts)
            return {
                "active_viewers": len(self._active_sessions),
                "total_views": self._total_views,
                "storage": "local",
            }

    def reset_for_tests(self) -> None:
        """Đặt lại bộ đếm trong môi trường kiểm thử."""
        with self._lock:
            self._total_views = 0
            self._active_sessions = {}
            self._loaded_from_disk = True
            if self._stats_file.exists():
                try:
                    self._stats_file.unlink()
                except Exception:
                    pass


_tracker_singleton: Optional[PageViewTracker] = None
_tracker_lock = threading.Lock()


def get_page_view_tracker(settings: Optional[Settings] = None) -> PageViewTracker:
    """Trả về singleton PageViewTracker dùng chung cho toàn bộ ứng dụng."""
    global _tracker_singleton
    with _tracker_lock:
        if _tracker_singleton is None:
            if settings is None:
                from app.config import get_settings

                settings = get_settings()
            _tracker_singleton = PageViewTracker(settings=settings)
        return _tracker_singleton
