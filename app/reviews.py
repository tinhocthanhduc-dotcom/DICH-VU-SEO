"""Đánh giá Google của khách: link xin đánh giá, mã QR in cho thợ, tin Zalo mẫu, ghi số sao theo ngày.

Không gọi API Google (Business Profile API cần xin duyệt). Số đánh giá do người ghi tay, báo cáo tháng đọc lại.
Tin mẫu không "lọc" khách (không chỉ mời khách hài lòng) để đúng chính sách đánh giá của Google.
"""
import base64
import io
import re
from datetime import date, datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import segno
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .models import Client, ReviewSnapshot, User

VN = ZoneInfo("Asia/Ho_Chi_Minh")
REVIEW_HOSTS = ("g.page", "search.google.com", "www.google.com", "google.com", "maps.app.goo.gl", "goo.gl",
                "maps.google.com", "www.google.com.vn", "google.com.vn")


def clean_link(raw: str) -> str:
    link = (raw or "").strip()
    if not link:
        return ""
    if not re.match(r"^https?://", link, re.I):
        link = "https://" + link
    u = urlparse(link)
    if u.scheme.lower() != "https" or (u.hostname or "").lower() not in REVIEW_HOSTS or len(link) > 300 or " " in link:
        raise BusinessError("BAD_LINK", "Link đánh giá phải là link Google, dạng https://g.page/r/.../review "
                                        "(lấy ở Hồ sơ doanh nghiệp → Xin đánh giá).")
    return link


def save_link(session: Session, user: User, client_id: int, raw: str) -> Client:
    client = get_client(session, user, client_id)
    client.review_link = clean_link(raw)
    audit.log(session, user.id, "review.link", client.id, link=client.review_link)
    session.commit()
    return client


def _number(raw: str, kind: type, label: str):
    try:
        return kind(str(raw).strip().replace(",", "."))
    except ValueError:
        raise BusinessError("BAD_NUMBER", f"{label} chưa đúng.") from None


def add_snapshot(session: Session, user: User, client_id: int, rating: str, count: str, taken_on: str = "",
                 note: str = "") -> ReviewSnapshot:
    """Ghi số sao + số đánh giá của một ngày; ghi lại cùng ngày thì sửa dòng cũ."""
    client = get_client(session, user, client_id)
    r, c = _number(rating, float, "Số sao"), _number(count, int, "Số đánh giá")
    if not 1 <= r <= 5:
        raise BusinessError("BAD_NUMBER", "Số sao phải từ 1 đến 5, ví dụ 4,7.")
    if not 0 <= c <= 1_000_000:
        raise BusinessError("BAD_NUMBER", "Số đánh giá phải là số không âm.")
    try:
        day = date.fromisoformat(taken_on) if taken_on else datetime.now(VN).date()
    except ValueError:
        raise BusinessError("BAD_DATE", "Ngày ghi chưa đúng.") from None
    if day > datetime.now(VN).date():
        raise BusinessError("BAD_DATE", "Không ghi số cho ngày chưa tới.")
    snap = session.scalar(select(ReviewSnapshot).where(ReviewSnapshot.client_id == client.id,
                                                       ReviewSnapshot.taken_on == day))
    if snap is None:
        snap = ReviewSnapshot(client_id=client.id, taken_on=day)
        session.add(snap)
    snap.rating, snap.count, snap.note = round(r, 1), c, (note or "").strip()[:300]
    snap.created_by = user.full_name
    audit.log(session, user.id, "review.snapshot", client.id, day=day.isoformat(), rating=snap.rating, count=c)
    session.commit()
    return snap


def delete_snapshot(session: Session, user: User, snap_id: int) -> int:
    snap = session.get(ReviewSnapshot, snap_id)
    if snap is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy dòng này.", status=404)
    client = get_client(session, user, snap.client_id)
    session.delete(snap)
    audit.log(session, user.id, "review.snapshot_delete", client.id, day=snap.taken_on.isoformat())
    session.commit()
    return client.id


def snapshots(session: Session, client_id: int, limit: int = 24) -> list[ReviewSnapshot]:
    return list(session.scalars(select(ReviewSnapshot).where(ReviewSnapshot.client_id == client_id)
                                .order_by(ReviewSnapshot.taken_on.desc()).limit(limit)))


def _latest(session: Session, client_id: int, before: date) -> ReviewSnapshot | None:
    """Dòng gần nhất có ngày < before."""
    return session.scalar(select(ReviewSnapshot).where(ReviewSnapshot.client_id == client_id,
                                                       ReviewSnapshot.taken_on < before)
                          .order_by(ReviewSnapshot.taken_on.desc()).limit(1))


def month_summary(session: Session, client_id: int, start: date, end: date) -> dict | None:
    """Số đánh giá cuối kỳ [start, end] so với trước kỳ. None nếu kỳ này chưa ghi số nào."""
    from datetime import timedelta
    cur = _latest(session, client_id, end + timedelta(days=1))
    if cur is None or cur.taken_on < start:
        return None
    prev = _latest(session, client_id, start)
    return {"rating": cur.rating, "count": cur.count, "on": cur.taken_on.isoformat(),
            "prev_rating": prev.rating if prev else None, "prev_count": prev.count if prev else None,
            "new": cur.count - prev.count if prev else None}


def qr_png(link: str, scale: int = 10) -> bytes:
    buf = io.BytesIO()
    segno.make(link, error="m").save(buf, kind="png", scale=scale, border=2)
    return buf.getvalue()


def qr_data_uri(link: str, scale: int = 10) -> str:
    return "data:image/png;base64," + base64.b64encode(qr_png(link, scale)).decode()


def display_name(client: Client) -> str:
    brand = client.brand
    return (brand.short_name if brand and brand.short_name else client.name).strip()


def messages(client: Client) -> list[dict]:
    """Tin Zalo mẫu để nhân viên chép gửi khách (người gửi tự đọc lại trước khi gửi)."""
    ten, link = display_name(client), client.review_link
    return [
        {"title": "Sau khi sửa máy / bảo trì xong",
         "text": f"Dạ {ten} cảm ơn anh/chị đã tin tưởng dịch vụ hôm nay. Anh/chị giúp {ten} 1 phút chia sẻ cảm nhận "
                 f"trên Google tại đây nhé: {link}\nMáy có gì chưa ổn anh/chị cứ nhắn Zalo này, kỹ thuật hỗ trợ ngay ạ."},
        {"title": "Sau khi giao hàng / nạp mực",
         "text": f"Dạ {ten} đã giao hàng xong, cảm ơn anh/chị đã ủng hộ. Nếu tiện, anh/chị để lại vài dòng đánh giá "
                 f"trên Google giúp {ten} nhé: {link}\nGóp ý của anh/chị giúp bên em phục vụ tốt hơn ạ."},
        {"title": "Khách quen lâu năm",
         "text": f"Dạ {ten} cảm ơn anh/chị đã đồng hành với bên em thời gian qua. Anh/chị có thể dành 1 phút viết "
                 f"đánh giá trên Google giúp {ten} được không ạ? Link đây: {link}\nBên em cảm ơn anh/chị nhiều!"},
    ]
