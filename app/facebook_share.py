"""Chia sẻ tay + gợi ý quảng cáo cho bài Facebook (anh Tuấn 12/12/2026).

- Facebook đã khóa API đăng vào nhóm và trang cá nhân, nên app KHÔNG tự đăng giả lập: mỗi bài đã lên Page có nút
  "Chép nội dung + link" để anh / nhân viên dán tay vào nhóm, trang cá nhân.
- Quảng cáo: app chỉ GỢI Ý bài nên chạy quảng cáo theo tương tác đã đọc về, kèm kế hoạch gợi ý. App không gọi API
  quảng cáo, không tạo chiến dịch, không chi tiền.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ContentItem, Publication

AD_DAYS = 30        # chỉ xét bài đăng trong 30 ngày (bài cũ quá thì nội dung có thể đã lỗi thời)
AD_MIN_SCORE = 5    # dưới mức này là chưa đủ tín hiệu để gợi ý
AD_TOP = 3


def share_text(item: ContentItem | None, pub: Publication) -> str:
    """Nội dung bài + link bài trên Page, để dán vào nhóm / trang cá nhân."""
    from .facebook import message_of
    body = message_of(item).strip() if item is not None else ""
    link = pub.url or ""
    return "\n\n".join(x for x in (body, f"Xem bài trên Page: {link}" if link else "") if x)


def share_texts(session: Session, pubs: list[Publication]) -> dict[int, str]:
    ids = {p.content_id for p in pubs if p.content_id}
    items = {i.id: i for i in session.scalars(select(ContentItem).where(ContentItem.id.in_(ids)))} if ids else {}
    return {p.id: share_text(items.get(p.content_id), p) for p in pubs
            if p.status == "DA_DANG" and (p.url or p.content_id)}


def score(m: dict) -> float:
    """Điểm tương tác: chia sẻ và bình luận nặng hơn cảm xúc (người thật quan tâm), lượt bấm tính thêm."""
    m = m or {}
    return (int(m.get("reactions") or 0) + 3 * int(m.get("comments") or 0) + 5 * int(m.get("shares") or 0)
            + 2 * int(m.get("clicks") or 0))


def ad_suggestions(session: Session, client_id: int, now: datetime | None = None) -> list[dict]:
    """Bài app đăng trong AD_DAYS ngày, xếp theo điểm tương tác; chỉ lấy bài đủ tín hiệu (>= AD_MIN_SCORE)."""
    now = now or datetime.now(timezone.utc)
    pubs = session.scalars(select(Publication).where(
        Publication.client_id == client_id, Publication.channel == "FACEBOOK", Publication.status == "DA_DANG",
        Publication.at >= now - timedelta(days=AD_DAYS))).all()
    rows = []
    for p in pubs:
        s = score(p.metrics)
        if s < AD_MIN_SCORE:
            continue
        m = p.metrics or {}
        reach = int(m.get("reach") or 0)
        rate = s / reach if reach else None
        why = []
        if int(m.get("shares") or 0):
            why.append(f"{m['shares']} lượt chia sẻ")
        if int(m.get("comments") or 0):
            why.append(f"{m['comments']} bình luận")
        if int(m.get("clicks") or 0):
            why.append(f"{m['clicks']} lượt bấm")
        if rate is not None:
            why.append(f"tương tác {rate * 100:.1f}% số người thấy")
        item = session.get(ContentItem, p.content_id) if p.content_id else None
        rows.append({"pub": p, "item": item, "score": s, "rate": rate, "why": ", ".join(why) or "nhiều cảm xúc"})
    rows.sort(key=lambda r: (r["rate"] or 0, r["score"]), reverse=True)
    return rows[:AD_TOP]
