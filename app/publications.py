"""Growth OS Đợt 3 (D3-3): lượt đăng tách khỏi trạng thái duyệt bài.

Mỗi lần nội dung ra một kênh (app đăng web, người đăng tay rồi bấm Đã đăng / dán link tin sàn) ghi một dòng
`publications`: kênh, mức (1 = app đăng qua API, 3 = người đăng tay), trạng thái, link. Bài có thể có nhiều lượt đăng.
Hàm ở đây không commit: đi cùng giao dịch của việc đăng.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ContentItem, Listing, Publication

_URL = re.compile(r"https?://\S+")


def for_content(session: Session, item: ContentItem, status: str, by: str, url: str = "", level: int = 3,
                ext_id: str = "", bundle_hash: str = "") -> Publication:
    p = Publication(client_id=item.client_id, content_id=item.id, channel=item.channel, level=level, status=status,
                    url=(url or "")[:500], ext_id=str(ext_id or "")[:60], by=(by or "")[:120],
                    bundle_hash=bundle_hash or "")
    session.add(p)
    return p


def for_listing(session: Session, li: Listing, by: str) -> Publication:
    p = Publication(client_id=li.client_id, listing_id=li.id, channel=li.channel, level=3, status="DA_DANG",
                    url=li.link[:500], by=(by or "")[:120], bundle_hash=li.hash)
    session.add(p)
    return p


def url_in(text: str) -> str:
    m = _URL.search(text or "")
    return m.group(0).rstrip(").,;") if m else ""


def of_content(session: Session, item: ContentItem) -> list[Publication]:
    return list(session.scalars(select(Publication).where(Publication.content_id == item.id)
                                .order_by(Publication.id.desc())))
