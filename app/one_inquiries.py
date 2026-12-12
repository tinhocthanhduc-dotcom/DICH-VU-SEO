"""Gửi khách hỏi mới ở kênh app nối sang ONE (anh Tuấn duyệt 12/12/2026, ONE-127).

- App nối nhiều kênh hơn ONE. Khách hỏi phát sinh ở kênh của app phải thành khách hỏi trong ONE để ONE mở Việc trả lời
  5 phút (giao nhân viên bán hàng) và tính KPI đủ mọi kênh; không ai ghi hai lần.
- Kênh gửi hiện có: bình luận Facebook máy xếp loại "Hỏi giá" (7 ngày gần nhất). Bình luận thường máy đã tự trả lời,
  khiếu nại là việc của anh, nên không gửi. Cuộc gọi, form web/landing đã ghi thẳng ở ONE nên không gửi lại.
- Mỗi 10 phút (lượt n8n hỏi hộp thư) và mỗi giờ / nút Đồng bộ, app gửi lại cả danh sách; ONE chống trùng theo mã của
  app ("FB_BL:<id>"). Bình luận đã được trả lời trong app thì gửi kèm lúc trả lời: ONE chuyển khách hỏi sang "đã trả lời".
- Chỉ gửi: mã, nguồn, lúc khách hỏi, nội dung bình luận (ONE che SĐT/email), lúc trả lời. Không gửi tên người bình luận.
- Bình luận ONE đã nhận thành khách hỏi thì không gửi thêm thành "việc chờ" (one_tasks), để một người hỏi chỉ có một Việc.
- Khóa: ONE_FEED_KEY, cần quyền "Gửi khách hỏi mới" (ONE › Thiết lập › App kết nối › Đổi quyền).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, one_sync
from .config import get_settings
from .errors import BusinessError
from .models import Client, FacebookComment, SyncState

log = logging.getLogger(__name__)
DAYS = 7            # ONE nhận lúc trả lời của khách hỏi trong 7 ngày; khách hỏi mới chỉ nhận trong 48 giờ
MAX_ITEMS = 100     # ONE nhận tối đa 100 khách hỏi một lượt
KINDS = ("HOI_GIA",)
STATE = "one:inquiries_out"
KEEP = 1000         # số mã đã gửi giữ lại để biết bình luận nào ONE đã nhận
ERRORS = {401: "Khóa ONE chưa có quyền gửi khách hỏi. Vào ONE › Thiết lập › App kết nối › Đổi quyền, bật "
               "\"Gửi khách hỏi mới của kênh app nối\" (khóa giữ nguyên).",
          422: "ONE từ chối danh sách khách hỏi (dữ liệu không hợp lệ).",
          429: "ONE báo gọi quá nhiều lần, lượt sau gửi tiếp."}


def enabled() -> bool:
    return one_sync.enabled()


def item_id(comment_id: int) -> str:
    return f"FB_BL:{comment_id}"


def items(session: Session, client: Client, now: datetime) -> list[dict]:
    """Bình luận hỏi giá 7 ngày gần nhất, mới nhất trước, tối đa MAX_ITEMS."""
    at = func.coalesce(FacebookComment.commented_at, FacebookComment.created_at)
    rows = session.scalars(select(FacebookComment).where(
        FacebookComment.client_id == client.id, FacebookComment.kind.in_(KINDS), at >= now - timedelta(days=DAYS))
        .order_by(at.desc(), FacebookComment.id.desc()).limit(MAX_ITEMS))
    out = []
    for r in rows:
        asked = r.commented_at or r.created_at
        replied = r.replied_at if r.status == "DA_TRA_LOI" else None
        out.append({"id": item_id(r.id), "source": "facebook", "detail": "Bình luận Facebook",
                    "received_at": asked.astimezone(timezone.utc).isoformat(),
                    "need": " ".join((r.message or "").split())[:1000] or "Bình luận hỏi giá (không có chữ)",
                    "replied_at": replied.astimezone(timezone.utc).isoformat() if replied else None})
    return out


def sent_ids(session: Session) -> set[str]:
    """Mã các bình luận ONE đã nhận thành khách hỏi (one_tasks bỏ qua các bình luận này)."""
    st = session.get(SyncState, STATE)
    return set((st.value or {}).get("sent", [])) if st is not None else set()


def _remember(session: Session, listed: list[dict], skipped: dict, now: datetime) -> None:
    """Ghi nhớ mã ONE đã nhận. ONE không trả từng mã bị bỏ qua, nên chỉ ghi khi lượt không bỏ qua gì
    (bỏ qua vì quá cũ thì vẫn ghi: bình luận đó không bao giờ thành khách hỏi, để nó là việc chờ như cũ thì hơn)."""
    if skipped and set(skipped) - {"old"}:
        return
    st = session.get(SyncState, STATE)
    if st is None:
        st = SyncState(key=STATE, value={})
        session.add(st)
    old = [x for x in (st.value or {}).get("sent", []) if isinstance(x, str)]
    fresh = [i["id"] for i in listed]
    if skipped.get("old"):
        cutoff = now - timedelta(hours=48)
        fresh = [i["id"] for i in listed if datetime.fromisoformat(i["received_at"]) >= cutoff]
    merged = list(dict.fromkeys(fresh + old))[:KEEP]
    st.value = {**(st.value or {}), "sent": merged, "at": datetime.now(timezone.utc).isoformat()}


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.one_feed_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.one_feed_key}"})


def run(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """Gửi một lượt. Trả số đếm ONE trả về {created, replied, known, skipped}."""
    if not enabled():
        return {}
    client = session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))
    if client is None:
        return {}
    now = now or datetime.now(timezone.utc)
    listed = items(session, client, now)
    if not listed:
        return {"created": 0, "replied": 0, "known": 0, "skipped": {}}
    own = http is None
    http = http or _client()
    try:
        try:
            r = http.post("/ext/v1/inquiries", json={"items": listed})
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
        counts = {k: int(body[k]) for k in ("created", "replied", "known")}
        skipped = {str(k): int(v) for k, v in dict(body.get("skipped") or {}).items()}
    except (ValueError, KeyError, TypeError):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được.", status=502) from None
    _remember(session, listed, skipped, now)
    audit.log(session, None, "one.inquiries_out", client.id, **counts, skipped=sum(skipped.values()))
    session.commit()
    return counts | {"skipped": skipped}


def summary(counts: dict) -> str:
    if not counts:
        return ""
    msg = f"Khách hỏi gửi ONE: mới {counts['created']}, đã trả lời {counts['replied']}."
    if counts.get("skipped", {}).get("hourly_cap"):
        msg += " Quá 30 khách hỏi/giờ, lượt sau gửi tiếp."
    return msg
