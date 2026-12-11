"""Gửi hàng việc chờ của app sang ONE thành Việc (anh Tuấn chốt 11/12/2026: ONE là bộ não, app phòng ban thực thi).

- Mỗi 10 phút (đi nhờ lượt n8n hỏi hộp thư /n8n/hop-thu) và khi bấm tay, app gửi sang ONE TOÀN BỘ danh sách việc đang
  chờ người của khách nối ONE (khách erp_client_code): đúng hàng "Cần anh quyết" ở trang Điều hành.
- ONE mở Việc cho việc mới (cần chủ quyết → giao chủ, còn lại → nhân viên marketing ít việc nhất), giữ Việc của việc
  còn chờ, và tự đóng Việc khi việc không còn trong danh sách (đã duyệt/đăng/bỏ trong app). Thao tác thật vẫn bấm
  trong app: Việc bên ONE có nút "Mở việc này trong app".
- Chỉ gửi: mã việc, loại, tiêu đề, đường dẫn trong app, hạn, có cần chủ không. Không gửi nội dung bài, bình luận,
  đánh giá hay khách hỏi (khách hỏi đã ghi ở ONE nên không gửi lại).
- Khóa: ONE_FEED_KEY (khóa app tạo ở ONE › Thiết lập › App kết nối, quyền "Gửi việc chờ").
"""
from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, ops_center, one_sync
from .config import get_settings
from .errors import BusinessError
from .models import Client

VN = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_ITEMS = 300          # ONE nhận tối đa 300 việc một lượt
OWNER_KINDS = {"KE_HOACH", "NHAP_CD", "CO_HOI"}  # kế hoạch, ngân sách, mở chiến dịch: chủ quyết
SKIP_KINDS = {"KHACH_HOI"}                        # khách hỏi ghi ở ONE rồi
PLANNED_AT = time(17, 0)  # bài có ngày đăng trong lịch: hạn 17:00 hôm đó
ERRORS = {401: "Khóa ONE không có quyền gửi việc. Tạo khóa app ở ONE › Thiết lập › App kết nối (chọn cả 2 quyền), "
               "dán vào deploy/.env (ONE_FEED_KEY).",
          422: "ONE từ chối danh sách việc (dữ liệu không hợp lệ).",
          429: "ONE báo gọi quá nhiều lần, lượt sau gửi tiếp."}


def enabled() -> bool:
    return one_sync.enabled()


def _due(q: ops_center.QueueCard, now: datetime) -> datetime | None:
    """Hạn gửi ONE: lúc việc sẽ tự đăng; bài có ngày trong lịch thì 17:00 hôm đó; còn lại để ONE mặc định 24 giờ."""
    if q.auto_due is not None and q.auto_due > now:
        return q.auto_due
    if q.planned is not None:
        at = datetime.combine(q.planned, PLANNED_AT, tzinfo=VN)
        if at > now:
            return at
    return None


def items(session: Session, client: Client, now: datetime) -> list[dict]:
    out = []
    for q in ops_center.queue(session, [client], now, None, limit=MAX_ITEMS):
        if q.kind in SKIP_KINDS:
            continue
        path = (q.url or "").strip()
        if not path.startswith("/") or path.startswith("//") or any(ch.isspace() or ch == "\\" for ch in path):
            path = "/"
        due = _due(q, now)
        out.append({"id": f"{q.kind}:{q.id}", "kind": q.kind, "title": (q.title or q.kind)[:500], "path": path[:300],
                    "due_at": due.astimezone(timezone.utc).isoformat() if due else None,
                    "owner_needed": bool(q.need_owner) or q.kind in OWNER_KINDS})
    return out[:MAX_ITEMS]


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.one_feed_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.one_feed_key}"})


def run(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """Gửi một lượt. Trả số đếm ONE trả về {opened, kept, closed, open}."""
    if not enabled():
        return {}
    code = get_settings().erp_client_code
    client = session.scalar(select(Client).where(Client.code == code))
    if client is None:
        return {}
    now = now or datetime.now(timezone.utc)
    payload = {"items": items(session, client, now)}
    own = http is None
    http = http or _client()
    try:
        try:
            r = http.post("/ext/v1/tasks/sync", json=payload)
        except httpx.HTTPError as e:
            raise BusinessError("ONE_UNREACHABLE", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    finally:
        if own:
            http.close()
    if r.status_code in ERRORS:
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code}.", status=502)
    try:
        body = r.json()
        counts = {k: int(body[k]) for k in ("opened", "kept", "closed", "open")}
    except (ValueError, KeyError, TypeError):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502) from None
    audit.log(session, None, "one.tasks", client.id, **counts)
    session.commit()
    return counts


def summary(counts: dict) -> str:
    if not counts:
        return ""
    return (f"Việc gửi ONE: đang mở {counts['open']} (mới {counts['opened']}, "
            f"đã xong trong app {counts['closed']}).")
