"""Gửi hàng việc chờ của app sang ONE thành Việc (anh Tuấn chốt 11/12/2026: ONE là bộ não, app phòng ban thực thi).

- Mỗi 10 phút (đi nhờ lượt n8n hỏi hộp thư /n8n/hop-thu) và khi bấm tay, app gửi sang ONE TOÀN BỘ danh sách việc đang
  chờ người của khách nối ONE (khách erp_client_code): đúng hàng "Cần anh quyết" ở trang Điều hành.
- ONE mở Việc cho việc mới (cần chủ quyết → giao chủ, còn lại → nhân viên marketing ít việc nhất), giữ Việc của việc
  còn chờ, và tự đóng Việc khi việc không còn trong danh sách (đã duyệt/đăng/bỏ trong app). Thao tác thật vẫn bấm
  trong app: Việc bên ONE có nút "Mở việc này trong app".
- Chỉ gửi: mã việc, loại, tiêu đề, đường dẫn trong app, hạn, có cần chủ không. Không gửi nội dung bài, bình luận,
  đánh giá hay khách hỏi (khách hỏi là số liệu, không gửi thành việc). Bình luận hỏi giá ONE đã nhận thành khách hỏi
  (one_inquiries) cũng không gửi thành việc chờ nữa.
- Duyệt trên ONE (ADR-0009 chỗ 7, 20/12/2026): bài nháp anh duyệt nhanh được thì gửi kèm actions ["approve"]; anh bấm
  "Duyệt ngay trên ONE", lượt kế tiếp app nhận quyết định (/ext/v1/task-decisions/take), chạy đúng hàm của nút Duyệt
  trên thẻ (ops_center.quick_approve_post, dưới tên Chủ) rồi báo ONE làm được hay không. ONE cũ chưa có đường này
  (404) thì không gửi actions.
- Khóa: ONE_FEED_KEY (khóa app tạo ở ONE › Thiết lập › App kết nối, quyền "Gửi việc chờ").
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, google_posts, ops_center, one_sync
from .config import get_settings
from .errors import BusinessError
from .models import Client, User

log = logging.getLogger(__name__)
VN = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_ITEMS = 300          # ONE nhận tối đa 300 việc một lượt
OWNER_KINDS = {"KE_HOACH", "NHAP_CD", "CO_HOI"}  # kế hoạch, ngân sách, mở chiến dịch: chủ quyết
SKIP_KINDS = {"KHACH_HOI"}                        # xem và xử lý trong app
APPROVE_KINDS = {"BAI", "GOOGLE"}                 # duyệt được ngay trên ONE (ADR-0009 chỗ 7; bài Google 24/12/2026)
DECISION_ERRORS = {"LOW_SEO": "low_seo", "NOT_FOUND": "not_found", "FORBIDDEN": "not_allowed"}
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


def items(session: Session, client: Client, now: datetime, actions: bool = False) -> tuple[list[dict], bool]:
    """(việc chờ gửi ONE, danh sách có đủ không). Lấy dư một việc (MAX_ITEMS + 1): hàng chờ chạm mức đó thì có thể
    còn việc chưa lấy, nên báo ONE chưa đủ. Tính trên hàng chờ TRƯỚC khi bỏ khách hỏi (review #184 L1 lần 2)."""
    out = []
    cards = ops_center.queue(session, [client], now, None, limit=MAX_ITEMS + 1)
    complete = len(cards) <= MAX_ITEMS
    from . import one_inquiries
    as_inquiries = one_inquiries.sent_ids(session)  # bình luận hỏi giá ONE đã nhận thành khách hỏi (12/12/2026)
    for q in cards:
        if q.kind in SKIP_KINDS or (q.kind == "BINH_LUAN" and one_inquiries.item_id(q.id) in as_inquiries):
            continue
        path = (q.url or "").strip()
        if not path.startswith("/") or path.startswith("//") or any(ch.isspace() or ch == "\\" for ch in path):
            path = "/"
        due = _due(q, now)
        row = {"id": f"{q.kind}:{q.id}", "kind": q.kind, "title": (q.title or q.kind)[:500], "path": path[:300],
               "due_at": due.astimezone(timezone.utc).isoformat() if due else None,
               "owner_needed": bool(q.need_owner) or q.kind in OWNER_KINDS}
        if actions and q.kind in APPROVE_KINDS and q.quick_ok and (
                q.kind != "GOOGLE" or (q.gbp_ready and not google_posts.safety_rules.PRICE_GAP.search(q.text or ""))):
            row["actions"] = ["approve"]
        out.append(row)
    return out[:MAX_ITEMS], complete and len(out) <= MAX_ITEMS


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.one_feed_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.one_feed_key}"})


def _owner(session: Session) -> User | None:
    return session.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id))


def _apply(session: Session, owner: User, d: dict) -> tuple[bool, str | None]:
    """Làm một quyết định ONE gửi; trả (làm được, mã lỗi cho ONE)."""
    kind, _, ref = str(d.get("item_id") or "").partition(":")
    if d.get("action") != "approve" or kind not in APPROVE_KINDS or not ref.isdigit():
        return False, "not_allowed"
    try:
        msg = (google_posts.approve if kind == "GOOGLE" else ops_center.quick_approve_post)(session, owner, int(ref))
        session.commit()
    except BusinessError as e:
        session.rollback()
        return False, DECISION_ERRORS.get(e.code, "state")
    audit.log(session, owner.id, "one.decision", None, item=d["item_id"], ket_qua=msg[:200])
    session.commit()
    return True, None


def decisions(session: Session, http: httpx.Client) -> int | None:
    """Nhận và làm các quyết định anh bấm trên ONE. Trả số đã làm; None khi ONE chưa có đường này (bản cũ)."""
    try:
        r = http.post("/ext/v1/task-decisions/take", json={})
    except httpx.HTTPError as e:
        raise BusinessError("ONE_UNREACHABLE", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    if r.status_code == 404:
        return None
    if r.status_code in ERRORS:
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code}.", status=502)
    try:
        taken = [d for d in r.json()["items"] if isinstance(d, dict) and isinstance(d.get("id"), str)]
    except (ValueError, KeyError, TypeError):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502) from None
    owner = _owner(session) if taken else None
    done = 0
    for d in taken:
        ok, error = _apply(session, owner, d) if owner is not None else (False, "state")
        body = {"ok": True} if ok else {"ok": False, "error": error}
        try:
            http.post(f"/ext/v1/task-decisions/{d['id']}/result", json=body)
        except httpx.HTTPError:
            log.warning("one_tasks: chưa báo được kết quả quyết định %s, ONE đưa lại sau 30 phút", d["id"])
        done += ok
    return done


def run(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """Gửi một lượt. Trả số đếm ONE trả về {opened, kept, closed, open} (+ duyet: số quyết định ONE đã làm)."""
    if not enabled():
        return {}
    code = get_settings().erp_client_code
    client = session.scalar(select(Client).where(Client.code == code))
    if client is None:
        return {}
    now = now or datetime.now(timezone.utc)
    own = http is None
    http = http or _client()
    try:  # quyết định anh bấm trên ONE làm trước, để hàng chờ gửi đi đã bỏ bài vừa duyệt
        done = decisions(session, http)
    except BusinessError as e:  # lượt gửi việc vẫn chạy (và tự báo lỗi nếu ONE không nhận); quyết định chờ lượt sau
        log.warning("one_tasks: chưa nhận được quyết định từ ONE: %s", e.message)
        session.rollback()
        done = None
    try:  # review #184 L1: lỗi của chính app khi lập danh sách không làm hỏng lượt hộp thư Zalo / đồng bộ ERP
        with session.begin_nested():
            listed, complete = items(session, client, now, actions=done is not None)
    except Exception as e:  # noqa: BLE001
        if own:
            http.close()
        log.exception("one_tasks: lập danh sách việc chờ lỗi")
        raise BusinessError("ONE_TASKS_ERROR", f"App lỗi khi lập danh sách việc chờ ({type(e).__name__}).",
                            status=500) from None
    # Review #184 L2: quá 300 việc thì gửi 300 việc đầu, báo ONE danh sách chưa đủ để ONE không đóng nhầm Việc.
    payload = {"items": listed, "complete": complete}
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
    return counts | ({"duyet": done} if done else {})


def summary(counts: dict) -> str:
    if not counts:
        return ""
    done = f" Đã làm {counts['duyet']} việc anh duyệt trên ONE." if counts.get("duyet") else ""
    return (f"Việc gửi ONE: đang mở {counts['open']} (mới {counts['opened']}, "
            f"đã xong trong app {counts['closed']}).{done}")
