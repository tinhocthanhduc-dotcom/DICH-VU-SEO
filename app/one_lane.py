"""Làn bài ONE giao, tách khỏi phần tự động của app (anh Tuấn 29/12/2026: 2 app chạy độc lập, ONE chỉ giao thêm việc).

Bài của app luôn được ưu tiên. Bài ONE giao (ContentItem.one_plan_id) trùng kênh, trùng ngày với bài app thì dời sang ngày
trống gần nhất cùng tuần; không còn ngày trống, hoặc tuần đó app đã dùng hết suất Facebook, thì chuyển "Đã bỏ" kèm lý do
(Lấy lại được ở Lịch nội dung) và lượt đồng bộ báo ONE. Bài ONE anh đã duyệt hoặc đã đăng thì không đụng tới.
Bài mới nhận còn phải trong trần riêng mỗi tuần của làn (one_giao). Bài web không xét trùng ngày: mỗi ngày nhiều bài web là bình thường, trùng chủ đề đã có dup_note lo.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import one_giao
from .content import DROPPABLE, _event, drop
from .errors import BusinessError
from .models import CHANNELS, ContentItem, User

LANE_CHANNELS = ("FACEBOOK", "ZALO", "GOOGLE")
ACTOR = "Làn ONE giao"
LOG = logging.getLogger("one_lane")


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _days(session: Session, item: ContentItem) -> tuple[set[date], set[date]]:
    """(ngày có bài app, ngày có bất kỳ bài nào) cùng kênh trong tuần của bài, không tính chính nó và bài đã bỏ."""
    week = monday(item.planned_date)
    rows = session.execute(select(ContentItem.planned_date, ContentItem.one_plan_id).where(
        ContentItem.client_id == item.client_id, ContentItem.channel == item.channel, ContentItem.id != item.id,
        ContentItem.status != "DROPPED", ContentItem.planned_date >= week,
        ContentItem.planned_date < week + timedelta(days=7))).all()
    return {d for d, one in rows if one is None}, {d for d, _ in rows}


def admit(session: Session, user: User, item: ContentItem, today: date) -> str:
    """Bài ONE vừa nhận: xét trần riêng của làn (one_giao.over_cap) rồi xếp chỗ sau bài app (settle). Trả lý do nếu phải bỏ."""
    why = one_giao.over_cap(session, item) if item.status in DROPPABLE else ""
    if why:
        return _give_up(session, user, item, why, one_giao.OVER_CAP)
    return settle(session, user, item, today)


def settle(session: Session, user: User, item: ContentItem, today: date) -> str:
    """Xếp một bài ONE chưa ai quyết vào chỗ trống sau bài app. Trả lý do nếu phải bỏ, "" khi giữ được (có thể đã dời)."""
    from . import team_base
    if not item.one_plan_id or item.channel not in LANE_CHANNELS or item.status not in DROPPABLE \
            or item.planned_date is None or item.planned_date < today:
        return ""
    name, week = CHANNELS[item.channel], monday(item.planned_date)
    if item.channel == "FACEBOOK" and team_base.fb_one_room(session, item.client, week, skip_id=item.id) <= 0:
        return _give_up(session, user, item, f"Tuần {week:%d/%m} đã đủ {team_base.fb_cap(item.client)} bài Facebook, "
                                             "bài của app được xếp trước.")
    own, busy = _days(session, item)
    if item.planned_date not in own:
        return ""
    free = [d for d in (week + timedelta(days=k) for k in range(7)) if d >= today and d not in busy]
    if not free:
        return _give_up(session, user, item, f"Ngày {item.planned_date:%d/%m} app đã có bài {name}, tuần đó không còn ngày trống.")
    old = item.planned_date
    item.planned_date = min(free, key=lambda d: (abs((d - old).days), d))
    _event(item, ACTOR, "Dời ngày bài ONE giao",
           f"Ngày {old:%d/%m} app đã có bài {name}: dời sang {item.planned_date:%d/%m}.")
    session.commit()
    return ""


def _give_up(session: Session, user: User, item: ContentItem, why: str, reason: str = one_giao.APP_TAKEN) -> str:
    item.one_reason = reason
    try:
        drop(session, user, item.id, why)
    except BusinessError as e:
        session.rollback()
        LOG.warning("Bài ONE giao #%s chưa bỏ được, còn nằm trùng ngày: %s", item.id, e.code)
        return ""
    return why


def decided(session: Session, client_id: int, channel: str, day: date) -> bool:
    """Ngày đó đã có bài ONE giao mà anh đã duyệt hoặc đã đăng."""
    return session.scalar(select(ContentItem.id).where(
        ContentItem.client_id == client_id, ContentItem.channel == channel, ContentItem.planned_date == day,
        ContentItem.one_plan_id.is_not(None), ContentItem.status.not_in((*DROPPABLE, "DROPPED"))).limit(1)) is not None


def give_way(session: Session, user: User, client_id: int, channel: str, day: date, today: date) -> None:
    """App vừa xếp bài của mình vào ngày này: bài ONE cùng kênh, cùng ngày chưa ai quyết thì nhường chỗ."""
    for item in session.scalars(select(ContentItem).where(
            ContentItem.client_id == client_id, ContentItem.channel == channel, ContentItem.planned_date == day,
            ContentItem.one_plan_id.is_not(None), ContentItem.status.in_(DROPPABLE)).order_by(ContentItem.id)).all():
        settle(session, user, item, today)
