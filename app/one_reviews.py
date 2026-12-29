"""Đánh giá Google về ONE, trả lời anh duyệt ở ONE thì app đăng (anh Tuấn chọn 15/12/2026 13:51, ONE-160).

App giữ kết nối Google Business duy nhất (app/google_business.py, OAuth của anh). ONE là nơi quyết:
- Mỗi giờ (lượt đồng bộ ERP / nút Đồng bộ): đọc tối đa 200 đánh giá mới cập nhật của địa điểm đã chọn, gửi ONE
  (POST /ext/v1/reviews, quyền "Gửi đánh giá Google"). Chỉ gửi mã đánh giá, số sao, nội dung, thời gian, đã trả lời
  chưa; KHÔNG gửi tên/ảnh người đánh giá. ONE che SĐT/email trong nội dung.
- Mỗi 10 phút (hộp thư n8n) và mỗi giờ: nhận các câu trả lời anh đã duyệt ở ONE (POST /ext/v1/review-replies/take,
  quyền "Đăng lên Google câu trả lời đánh giá anh/chị đã duyệt"), đăng đúng chữ đó bằng updateReply của Google rồi
  báo ONE posted/failed. Câu chưa báo được (mạng lỗi) để nguyên: ONE giao lại sau 15 phút cùng mã; gửi lại cùng chữ
  chỉ ghi đè trên Google, không thành hai câu trả lời.
- Đánh giá đã có câu trả lời khác trên Google (người trả lời tay trong lúc chờ duyệt) thì KHÔNG ghi đè: báo ONE failed
  "already_replied" (29/12/2026, việc làm trong app được ưu tiên).
- App không tự viết, không tự đăng câu nào ONE không giao. Không lọc khách theo số sao (Google cấm review gating).
- Khóa: ONE_FEED_KEY (cùng khóa App kết nối), cần 2 quyền mới ở ONE › Thiết lập › App kết nối › Đổi quyền.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, one_sync
from . import google_business as gbp
from .config import get_settings
from .errors import BusinessError
from .models import AuditLog, Client

log = logging.getLogger(__name__)
STARS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}
REVIEW_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
LOCATION = re.compile(r"^accounts/[0-9]{1,30}/locations/[0-9]{1,30}$")
REPLY_STATES = ("PENDING", "APPROVED", "REJECTED")
MAX_COMMENT = 4000
MAX_TEXT = 4000
# Lỗi Google → mã báo ONE (ONE hiện cho anh). NET (mạng) và Google 5xx không báo: để ONE giao lại.
FAIL_CODES = {"QUOTA": "quota", "TOKEN": "auth", "DISABLED": "api_disabled", "NOT_FOUND": "not_found",
              "OTHER": "google_error"}
ERRORS = {401: "Khóa ONE chưa có quyền đánh giá Google. Vào ONE › Thiết lập › App kết nối › Đổi quyền, bật "
               "\"Gửi đánh giá Google\" và \"Đăng lên Google câu trả lời đánh giá\" (khóa giữ nguyên).",
          422: "ONE từ chối danh sách đánh giá (dữ liệu không hợp lệ).",
          429: "ONE báo gọi quá nhiều lần, lượt sau gửi tiếp."}


def enabled() -> bool:
    return one_sync.enabled()


FLOWING_HOURS = 6  # lượt gửi đánh giá chạy mỗi giờ; quá 6 giờ không gửi được coi là đứt


def flowing(session: Session, client: Client) -> bool:
    """Đánh giá Google của khách này đang chảy sang ONE: đã nối ONE, kết nối Google sẵn sàng và có lượt gửi thành công
    trong FLOWING_HOURS giờ qua. Chỉ để ghi chú trên trang Đánh giá: dán tay trong app luôn mở (anh Tuấn 29/12/2026, app
    chạy độc lập với ONE); trả lời hai lần thì post_replies tự chặn."""
    if not one_sync.linked(client) or gbp.ready(session, client.id) is None:
        return False
    since = datetime.now(timezone.utc) - timedelta(hours=FLOWING_HOURS)
    return session.scalar(select(AuditLog.id).where(AuditLog.client_id == client.id, AuditLog.action == "one.reviews_out",
                                                    AuditLog.at >= since).limit(1)) is not None


def _client_row(session: Session) -> Client | None:
    return session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))


def _one() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.one_feed_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.one_feed_key}"})


def _post(http: httpx.Client, path: str, body: dict | None = None) -> dict:
    try:
        r = http.post(path, json=body)
    except httpx.HTTPError as e:
        raise BusinessError("ONE_UNREACHABLE", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    if r.status_code in ERRORS:
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code}.", status=502)
    try:
        data = r.json()
    except ValueError:
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502) from None
    if not isinstance(data, dict):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502)
    return data


def to_item(raw: dict, path: str) -> dict | None:
    """Một đánh giá thô của Google → mục gửi ONE; None nếu thiếu mã / số sao / thời gian. Không có tên người đánh giá."""
    rid, stars, created = raw.get("reviewId"), STARS.get(raw.get("starRating")), raw.get("createTime")
    if not isinstance(rid, str) or not REVIEW_ID.fullmatch(rid) or stars is None or not isinstance(created, str):
        return None
    if raw.get("name") not in (None, f"{path}/reviews/{rid}"):
        return None
    comment = raw.get("comment")
    comment = comment.strip()[:MAX_COMMENT] if isinstance(comment, str) and comment.strip() else None
    reply = raw.get("reviewReply")
    replied = isinstance(reply, dict) and isinstance(reply.get("comment"), str) and bool(reply["comment"].strip())
    state = reply.get("reviewReplyState") if replied else None
    return {"id": rid, "location": path, "rating": stars, "comment": comment, "created_at": created,
            "replied": replied, "replied_at": reply.get("updateTime") if replied else None,
            "reply_state": state if state in REPLY_STATES else None}


def send_reviews(session: Session, http: httpx.Client | None = None, google: httpx.Client | None = None) -> dict:
    """Đọc đánh giá trên Google, gửi ONE. Trả số đếm ONE trả về; {} khi chưa nối ONE hoặc Google chưa sẵn sàng."""
    if not enabled():
        return {}
    client = _client_row(session)
    conn = gbp.ready(session, client.id) if client is not None else None
    if conn is None:
        return {}
    path = gbp.location_path(conn)
    if not LOCATION.fullmatch(path):
        return {}
    api = gbp.Api(google)
    try:
        raw = gbp.list_reviews(api, gbp.access_token(conn, api), path)
    except gbp.GoogleError as e:
        raise BusinessError("GBP_READ", f"Chưa đọc được đánh giá Google: {e.message}", status=502) from None
    items = [i for i in (to_item(r, path) for r in raw) if i is not None]
    own = http is None
    http = http or _one()
    try:
        body = _post(http, "/ext/v1/reviews", {"items": items})
    finally:
        if own:
            http.close()
    try:
        counts = {k: int(body[k]) for k in ("created", "updated", "skipped")}
    except (KeyError, TypeError, ValueError):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502) from None
    audit.log(session, None, "one.reviews_out", client.id, sent=len(items), **counts)
    session.commit()
    return counts


def post_replies(session: Session, http: httpx.Client | None = None, google: httpx.Client | None = None) -> dict:
    """Nhận câu trả lời anh đã duyệt ở ONE, đăng lên Google, báo ONE. Trả {posted, failed, later}."""
    out = {"posted": 0, "failed": 0, "later": 0}
    if not enabled():
        return {}
    client = _client_row(session)
    linked = gbp.connection(session, client.id) if client is not None else None
    if linked is None or not linked.oauth_client_id:
        return {}  # chưa từng nối Google: không hỏi ONE (câu đã duyệt nằm chờ ở ONE)
    own = http is None
    http = http or _one()
    try:
        items = _post(http, "/ext/v1/review-replies/take").get("items") or []
        if not items:
            return out
        conn = gbp.ready(session, client.id)
        api, token = gbp.Api(google), None
        for item in items:
            rid, text, loc = item.get("id"), item.get("text"), item.get("location")
            review = item.get("review_id")
            if not isinstance(rid, str) or not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT \
                    or not isinstance(review, str) or not REVIEW_ID.fullmatch(review):
                continue  # ONE luôn gửi đúng dạng; mục lạ thì để ONE giao lại, không đăng
            result, code = "failed", None
            if conn is None:
                code = "not_connected"
            elif loc != gbp.location_path(conn):
                code = "location_changed"
            else:
                try:
                    token = token or gbp.access_token(conn, api)
                    now = gbp.current_reply(api, token, loc, review)
                    if now and now.split() != text.split():
                        code = "already_replied"
                    else:
                        if not now:
                            gbp.put_reply(api, token, loc, review, text)
                        result = "posted"
                except gbp.GoogleError as e:
                    if e.unsure:
                        out["later"] += 1
                        continue  # mạng lỗi / Google 5xx: không báo, ONE giao lại sau 15 phút (đăng lại = ghi đè, an toàn)
                    code = FAIL_CODES.get(e.kind, "google_error")
            _post(http, f"/ext/v1/review-replies/{rid}/result",
                  {"result": result} | ({"error": code} if code else {}))
            out[result] += 1
    finally:
        if own:
            http.close()
    if out["posted"] or out["failed"]:
        audit.log(session, None, "one.review_replies", client.id, **out)
        session.commit()
    return out


def summary(sent: dict, replies: dict) -> str:
    parts = []
    if sent:
        parts.append(f"Đánh giá Google gửi ONE: mới {sent['created']}, cập nhật {sent['updated']}.")
    if replies and (replies.get("posted") or replies.get("failed")):
        parts.append(f"Trả lời đánh giá đã đăng {replies['posted']}, lỗi {replies['failed']}.")
    return " ".join(parts)
