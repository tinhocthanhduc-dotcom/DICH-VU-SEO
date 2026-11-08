"""Tự lập lịch tuần (Đợt 3 rút gọn quy trình): mỗi khách đặt số bài web mỗi tuần, máy rải bài vào tuần sau.

Nguồn bài, theo thứ tự: (1) bài web đã có trong app nhưng chưa có ngày đăng, (2) từ khóa "Đã chọn" chưa thành bài,
khu vực đứng đầu hồ sơ thương hiệu được ưu tiên (Thành Đức: Bình Tân trước). Ngày đăng rải đều Thứ 2 – Thứ 7
(3 bài: Thứ 2, Thứ 4, Thứ 6), bỏ qua ngày đã có bài. Bài mới tạo đi qua quét trùng và tự vào hàng chờ viết như bài
tạo tay. Lập lịch không duyệt, không đăng: mọi bài vẫn chờ người bấm Duyệt.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import content
from .clients import get_client
from .content import _event
from .models import ContentItem, Keyword, User

WEEK_DAYS = 6  # Thứ 2 đến Thứ 7


@dataclass
class Planned:
    client_code: str
    client_name: str
    week_start: date
    items: list[ContentItem] = field(default_factory=list)
    missing: int = 0  # thiếu chủ đề: hết từ khóa Đã chọn


def next_monday(today: date) -> date:
    return today + timedelta(days=7 - today.weekday())


def _slots(week_start: date, n: int, used: set[date]) -> list[date]:
    preferred = [week_start + timedelta(days=round(i * WEEK_DAYS / n)) for i in range(n)]
    others = [week_start + timedelta(days=i) for i in range(WEEK_DAYS)]
    out: list[date] = []
    for d in preferred + others:
        if d not in used and d not in out:
            out.append(d)
    return out


def _keywords(session: Session, client) -> list[Keyword]:
    used = select(ContentItem.keyword_id).where(ContentItem.client_id == client.id,
                                                ContentItem.keyword_id.is_not(None))
    rows = list(session.scalars(select(Keyword).where(Keyword.client_id == client.id, Keyword.status == "CHOSEN",
                                                      Keyword.id.not_in(used)).order_by(Keyword.id)))
    areas = list(client.brand.areas or []) if client.brand else []
    rank = {a: i for i, a in enumerate(areas)}
    return sorted(rows, key=lambda k: (rank.get(k.area, len(areas)), k.id))


def plan_week(session: Session, user: User, client_id: int, week_start: date) -> Planned:
    """Lấp lịch tuần bắt đầu `week_start` cho đủ số bài web mỗi tuần của khách. Chạy lại không tạo thừa."""
    client = get_client(session, user, client_id)
    out = Planned(client.code, client.name, week_start)
    n = client.weekly_posts or 0
    if n <= 0:
        return out
    week_end = week_start + timedelta(days=WEEK_DAYS)
    planned = list(session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.channel == "WEB",
        ContentItem.planned_date >= week_start, ContentItem.planned_date <= week_end)))
    need = n - len(planned)
    if need <= 0:
        return out
    slots = _slots(week_start, n, {i.planned_date for i in planned})[:need]

    loose = list(session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.channel == "WEB", ContentItem.planned_date.is_(None),
        ContentItem.status != "PUBLISHED").order_by(ContentItem.id)))
    for item, day in zip(loose, list(slots)):
        item.planned_date = day
        _event(item, "Tự lập lịch", f"Xếp vào ngày {day:%d/%m/%Y}")
        out.items.append(item)
        slots.remove(day)
    session.commit()

    for kw, day in zip(_keywords(session, client), list(slots)):
        title = kw.keyword[:1].upper() + kw.keyword[1:]
        item = content.create_item(session, user, client.id, title, "WEB", day.isoformat(), keyword_id=kw.id)
        out.items.append(item)
        slots.remove(day)
    out.missing = len(slots)
    return out


def plan_all(session: Session, owner: User, today: date) -> list[Planned]:
    """Mọi khách đang làm có bật tự lập lịch: lấp tuần sau."""
    from .models import Client
    week = next_monday(today)
    ids = list(session.scalars(select(Client.id).where(Client.status == "ACTIVE", Client.weekly_posts > 0)
                               .order_by(Client.code)))
    return [plan_week(session, owner, cid, week) for cid in ids]
