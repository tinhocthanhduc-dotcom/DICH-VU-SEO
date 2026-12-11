"""Tự lập lịch tuần: mỗi khách đặt số bài web mỗi tuần, máy rải bài vào tuần sau.

Nguồn bài, theo thứ tự:
 (1) bài web đã có trong app nhưng chưa có ngày đăng;
 (2) sửa bài cũ (từ 2 bài/tuần thì 1 bài, từ 5 bài/tuần thì 2 bài): bài trên web đang giữ từ khóa Đã chọn, rồi bài
     điểm SEO thấp ở khu vực ưu tiên. Cần kết nối web. Xem content_plan.update_candidates;
 (3) từ khóa "Đã chọn" CHƯA có bài trên web và trong app: khu vực đứng đầu hồ sơ thương hiệu trước (Thành Đức: Bình Tân),
     trong cùng khu vực thì chủ đề web còn ít bài trước. Từ khóa web đã có bài thì không viết bài mới (tránh hai bài
     tự tranh một từ khóa) mà để sửa bài cũ ở (2).
Ngày đăng rải đều Thứ 2 – Thứ 7, bỏ qua ngày đã có bài. Lập lịch không duyệt, không đăng: mọi bài vẫn chờ người bấm Duyệt.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import content, content_plan
from .clients import get_client
from .content import _event
from .models import ContentItem, User, WebConnection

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


FIX_PURPOSE = "SUA_DIEM_THAP"   # bài sửa thêm cho bài điểm SEO thấp (hạn mức "sua" của Đội AI)


def plan_week(session: Session, user: User, client_id: int, week_start: date) -> Planned:
    """Lấp lịch tuần bắt đầu `week_start` cho đủ số bài web mỗi tuần của khách. Chạy lại không tạo thừa."""
    client = get_client(session, user, client_id)
    out = Planned(client.code, client.name, week_start)
    n = client.weekly_posts or 0
    if n <= 0:
        return out
    week_end = week_start + timedelta(days=WEEK_DAYS)
    # Bài Đội AI sửa thêm cho bài điểm SEO thấp (team._fix_weak) có hạn mức riêng: không chiếm suất bài mỗi tuần.
    planned = [i for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.channel == "WEB",
        ContentItem.planned_date >= week_start, ContentItem.planned_date <= week_end,
        ContentItem.status != "DROPPED")) if i.purpose != FIX_PURPOSE]
    need = n - len(planned)
    if need <= 0:
        return out
    slots = _slots(week_start, n, {i.planned_date for i in planned})[:need]

    loose = list(session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.channel == "WEB", ContentItem.planned_date.is_(None),
        ContentItem.status.not_in(("PUBLISHED", "DROPPED"))).order_by(ContentItem.id)))
    for item, day in zip(loose, list(slots)):
        item.planned_date = day
        _event(item, "Tự lập lịch", f"Xếp vào ngày {day:%d/%m/%Y}")
        out.items.append(item)
        slots.remove(day)
    session.commit()

    plan = content_plan.build(session, client, week_start)
    if slots and session.get(WebConnection, client.id) is not None:
        done = sum(1 for i in planned if i.update_ref)
        for cand in plan.updates[:max(0, content_plan.updates_per_week(n) - done)]:
            if not slots:
                break
            day = slots.pop(len(slots) // 2)  # bài sửa nằm giữa tuần
            item = content_plan.create_update_from_web(session, user, client, cand.web,
                                                       cand.keyword.id if cand.keyword else None, cand.reason, day)
            _event(item, "Tự lập lịch", f"Sửa bài cũ, xếp vào ngày {day:%d/%m/%Y}")
            out.items.append(item)
        session.commit()

    for (kw, _svc, _area), day in zip(plan.new, list(slots)):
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
