"""App tự đọc đánh giá Google mới và tự đăng câu trả lời anh duyệt (anh Tuấn 30/12/2026: app chạy đủ chức năng khi ONE tắt).

- Mỗi giờ (đi nhờ lượt đồng bộ, không cần ONE hay app quản lý): mỗi khách đã nối Google Business, đánh giá chưa trả lời trong
  LOOKBACK gần nhất thành một dòng ReviewReply, máy AI soạn câu trả lời như đánh giá dán tay.
- Người có quyền duyệt bấm "Duyệt và đăng lên Google" thì app mới đăng, đúng chữ đang thấy. Không có chỗ nào tự đăng.
- Đã có câu trả lời khác trên Google (trả lời tay, hoặc duyệt ở ONE trước) thì không ghi đè, chỉ ghi nhận.
- Khách sửa đánh giá khi chưa trả lời thì soạn lại theo chữ mới.
- Không lưu tên, ảnh người đánh giá; che số điện thoại, email trong nội dung.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, outbox, permissions
from . import google_business as gbp
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .models import Client, GoogleBusinessConnection, ReviewReply, SyncState, User
from .one_reviews import LOCATION, to_item

log = logging.getLogger(__name__)
LOOKBACK = timedelta(days=30)      # đánh giá cũ hơn không đưa về: lần nối đầu khỏi ngập
FAIL_NOTICE = timedelta(hours=24)  # hỏng quá 1 ngày mới nhắn, mỗi ngày một lần
_PHONE = re.compile(r"(?:\+?84|0)(?:[\s.\-]?\d){8,10}")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
OPEN = ("CHO_MAY", "DANG_SOAN", "CHO_DUYET", "LOI")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clean(comment: str | None) -> str:
    """Bỏ phần Google tự dịch, che số điện thoại / email."""
    text = comment or ""
    if "(Original)" in text:
        text = text.split("(Original)", 1)[1]
    text = text.split("(Translated by Google)", 1)[0]
    return _EMAIL.sub("[email]", _PHONE.sub("[số điện thoại]", text)).strip()


def _key(client_id: int) -> str:
    return f"google:danh-gia:{client_id}"


def state(session: Session, client_id: int) -> dict:
    """{"luc": lần đọc được gần nhất, "loi": lỗi lượt cuối, "hong_tu": bắt đầu hỏng}; {} khi chưa đọc lần nào."""
    st = session.get(SyncState, _key(client_id))
    return dict(st.value or {}) if st else {}


def _save(session: Session, client_id: int, value: dict) -> None:
    st = session.get(SyncState, _key(client_id))
    if st is None:
        session.add(SyncState(key=_key(client_id), value=value))
    else:
        st.value = value


def _same(r: ReviewReply, stars: int, text: str) -> bool:
    return r.stars == stars and r.review_text.split() == text.split()


def _store(session: Session, client: Client, path: str, raw: list[dict], now: datetime) -> int:
    rows = list(session.scalars(select(ReviewReply).where(ReviewReply.client_id == client.id).order_by(ReviewReply.id).with_for_update()
                                .execution_options(populate_existing=True)))
    known = {r.google_review_id: r for r in rows if r.google_review_id}
    pasted = [r for r in rows if not r.google_review_id and r.review_text]
    new = 0
    for one in raw:
        item = to_item(one, path)
        if item is None:
            continue
        text, stars, r = clean(item["comment"]), item["rating"], known.get(item["id"])
        try:
            at = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            continue
        if r is None:  # anh đã dán đánh giá này trước đó: gắn mã Google vào, không tạo dòng thứ hai
            r = next((p for p in pasted if not p.google_review_id and _same(p, stars, text)), None)
            if r is not None:
                r.google_review_id, r.google_location, r.reviewed_at = item["id"], path, at
                known[item["id"]] = r
        if r is None:
            if item["replied"] or now - at > LOOKBACK:
                continue
            r = ReviewReply(client_id=client.id, stars=stars, review_text=text, created_by="Google", status="CHO_MAY",
                            google_review_id=item["id"], google_location=path, reviewed_at=at)
            session.add(r)
            known[item["id"]] = r
            new += 1
            continue
        if item["replied"]:
            if r.status in OPEN or r.status == "BO_QUA":
                r.reply, r.status, r.done_at, r.post_error = one["reviewReply"]["comment"].strip(), "DA_DANG", now, ""
        elif r.status in OPEN and not _same(r, stars, text):
            r.stars, r.review_text, r.status, r.ai_tries, r.ai_error, r.post_error = stars, text, "CHO_MAY", 0, "", ""
    return new


def pull(session: Session, client: Client, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    """Đọc đánh giá của một khách. Trả số đánh giá mới cần trả lời. Google lỗi thì ghi lại và báo GoogleError."""
    now = now or _now()
    conn = gbp.ready(session, client.id)
    if conn is None:
        return 0
    path = gbp.location_path(conn)
    if not LOCATION.fullmatch(path):
        return 0
    before = state(session, client.id)
    try:
        api = gbp.Api(http)
        raw = gbp.list_reviews(api, gbp.access_token(conn, api), path)
    except gbp.GoogleError as e:
        since = before.get("hong_tu") or now.isoformat()
        _save(session, client.id, {**before, "loi": e.message[:300], "hong_tu": since})
        if now - datetime.fromisoformat(since) >= FAIL_NOTICE:
            outbox.add(session, "GOOGLE_LOI", {"loi": e.message, "duong_dan": f"/khach-hang/{client.id}/danh-gia"}, client.id,
                       f"google-danh-gia:{client.id}:{now:%Y%m%d}")
        session.commit()
        raise
    new = _store(session, client, path, raw, now)
    _save(session, client.id, {"luc": now.isoformat()})
    if new:
        audit.log(session, None, "review.google_pull", client.id, new=new)
    session.commit()
    return new


def run(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    """Lượt mỗi giờ, mọi khách đang làm đã nối Google. Một khách lỗi không chặn khách khác."""
    ids = session.scalars(select(Client.id).join(GoogleBusinessConnection, GoogleBusinessConnection.client_id == Client.id)
                          .where(GoogleBusinessConnection.status == "SAN_SANG", Client.status == "ACTIVE").order_by(Client.id)).all()
    new = 0
    for cid in ids:
        try:
            new += pull(session, session.get(Client, cid), http, now)
        except gbp.GoogleError as e:
            log.info("google_reviews: khách %s chưa đọc được đánh giá: %s", cid, e.kind)
        except Exception:  # noqa: BLE001
            session.rollback()
            log.exception("google_reviews: khách %s", cid)
    return new


def pull_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> str:
    client = get_client(session, user, client_id)
    if gbp.ready(session, client.id) is None:
        raise BusinessError("GBP_NOT_READY", "Chưa nối Google Business cho khách này: vào trang Kết nối Google Business trước.")
    n = pull(session, client, http)
    return f"Có {n} đánh giá mới, máy đang soạn câu trả lời." if n else "Không có đánh giá mới cần trả lời."


def _still_same(session: Session, r: ReviewReply, raw: dict, path: str) -> None:
    """Khách vừa sửa đánh giá (5 sao thành 1 sao) sau lượt đọc gần nhất: không đăng câu soạn cho bản cũ, cho máy soạn lại."""
    item = to_item(raw, path)
    if item is None:
        session.commit()  # giữ chữ người duyệt vừa sửa
        raise BusinessError("GBP_REVIEW", "Google chưa trả đủ thông tin đánh giá này nên app chưa đăng. Thử lại sau ít phút.")
    stars, text = item["rating"], clean(item["comment"])
    if _same(r, stars, text):
        return
    r.stars, r.review_text, r.reply, r.status, r.ai_tries, r.ai_error, r.post_error = stars, text, "", "CHO_MAY", 0, "", ""
    session.commit()
    raise BusinessError("REVIEW_CHANGED", f"Khách vừa sửa đánh giá này (giờ là {stars} sao) nên app chưa đăng câu cũ. "
                                          "Máy đang soạn lại, tải lại trang sau ít phút.")


def approve(session: Session, user: User, reply_id: int, text: str, http: httpx.Client | None = None) -> str:
    """Người duyệt bấm nút: đăng đúng chữ đang thấy lên Google. Bấm lại khi mạng lỗi là an toàn (cùng một câu trả lời)."""
    r = session.scalar(select(ReviewReply).where(ReviewReply.id == reply_id).with_for_update()
                       .execution_options(populate_existing=True))
    if r is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy đánh giá này.", status=404)
    get_client(session, user, r.client_id)
    permissions.require_approve(session, user)
    text = (text or "").strip()
    if not r.google_review_id:
        raise BusinessError("NOT_GOOGLE", "Đánh giá này dán tay: chép câu trả lời lên Google rồi bấm \"Đã đăng lên Google\".")
    if r.status == "DA_DANG":
        raise BusinessError("ALREADY_DONE", "Đánh giá này đã trả lời trên Google rồi.")
    if r.status not in ("CHO_DUYET", "LOI"):
        raise BusinessError("BAD_STATUS", "Đánh giá vừa đổi hoặc máy đang soạn lại, tải lại trang rồi xem câu mới.")
    if not text:
        raise BusinessError("EMPTY", "Câu trả lời đang trống.")
    if len(text) > 3000:
        raise BusinessError("TOO_LONG", "Câu trả lời dài quá 3.000 ký tự.")
    if get_settings().is_staging:
        raise BusinessError("STAGING", "Bản thử không đăng lên Google.")
    conn = gbp.ready(session, r.client_id)
    if conn is None:
        raise BusinessError("GBP_NOT_READY", "Google Business chưa sẵn sàng: vào trang Kết nối Google Business nối lại, "
                                             "hoặc chép tay rồi bấm \"Đã đăng lên Google\".")
    path = gbp.location_path(conn)
    if path != r.google_location:
        raise BusinessError("LOCATION", "Địa điểm Google đang nối khác địa điểm của đánh giá này nên app không đăng.")
    r.reply = text
    try:
        api = gbp.Api(http)
        token = gbp.access_token(conn, api)
        raw = gbp.get_review(api, token, path, r.google_review_id)
        now_reply = gbp.reply_of(raw)
        if not now_reply:
            _still_same(session, r, raw, path)
            gbp.put_reply(api, token, path, r.google_review_id, text)
    except gbp.GoogleError as e:
        r.post_error = e.message[:500]
        session.commit()
        raise BusinessError("GBP_POST", f"Chưa đăng được lên Google: {e.message}") from None
    r.status, r.done_at, r.post_error = "DA_DANG", _now(), ""
    if now_reply and now_reply.split() != text.split():
        r.reply = now_reply
        audit.log(session, user.id, "review.google_already", r.client_id, reply_id=r.id)
        session.commit()
        return "Đánh giá này đã có câu trả lời khác trên Google nên app không ghi đè. Muốn sửa thì sửa thẳng trên Google."
    audit.log(session, user.id, "review.google_post", r.client_id, reply_id=r.id, stars=r.stars)
    session.commit()
    return "Đã đăng câu trả lời lên Google."
