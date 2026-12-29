"""Bài Zalo OA và Google Business hằng ngày do app tự soạn (29/12/2026: app chạy đủ chức năng khi không có ONE).

Trước đây hai kênh này chỉ có bài khi ONE giao (riêng Google có thêm 1 bài thứ Bảy). Nay Đội AI tự lấp những ngày còn
trống: mỗi ngày tối đa một bài mỗi kênh, số bài mỗi tuần anh chỉnh ở trang Đội AI. Ngày đã có bài (của app, anh tạo tay
hay ONE giao) thì để yên, nên có ONE cũng không ra hai bài một ngày. Chỉ soạn cho kênh đã nối.

Nguồn: bài và sản phẩm đang có trên web khách, mỗi kênh không nhắc lại một đường dẫn trong REPEAT_DAYS ngày. Bài là phiếu
BAI_MXH bình thường: máy viết, qua đủ rào của kênh, tự đăng hay chờ duyệt theo ô bật ở trang Tự động.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from itertools import zip_longest

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from .content import _event
from .errors import BusinessError
from .models import CHANNELS, Client, ContentItem, TeamTask, WebItem
from .team_base import ACTOR, Run, _task

FLAG = "ngay"                 # TeamTask.data: phiếu bài hằng ngày, không ăn hạn mức "Bài mạng xã hội"
KEYS = {"ZALO": "oa_tuan", "GOOGLE": "google_tuan"}
LABELS = {"ZALO": "Bài Zalo OA mỗi tuần", "GOOGLE": "Bài Google mỗi tuần"}
PER_WEEK = 7                  # anh Tuấn 24/12/2026: "mỗi ngày đều phải có bài"
REPEAT_DAYS = 60
LEAD_DAYS = 2                 # tuần đang chạy: chừa giờ cho máy viết, báo Zalo trước và giờ chờ tự đăng
ORDER = (0, 2, 4, 6, 1, 3, 5)  # dưới 7 bài/tuần thì rải cách ngày


def per_week(client: Client, channel: str) -> int:
    raw = (client.team_quota or {}).get(KEYS[channel])
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= 7 else PER_WEEK


def from_form(form: dict) -> dict:
    out = {}
    for channel, key in KEYS.items():
        if key not in form:
            continue
        raw = str(form.get(key, "")).strip()
        if not raw.isdigit() or int(raw) > 7:
            raise BusinessError("BAD_QUOTA", f"{LABELS[channel]}: nhập số từ 0 đến 7.")
        out[key] = int(raw)
    return out


def connected(session: Session, client_id: int, channel: str) -> bool:
    from . import google_business, zalo_article
    ready = zalo_article.ready if channel == "ZALO" else google_business.ready
    return bool(ready(session, client_id))


def is_daily(t: TeamTask) -> bool:
    return bool((t.data or {}).get(FLAG))


def item_ids(session: Session, client_id: int) -> set[int]:
    """Bài hằng ngày app đã soạn: không tính là "đã chia sẻ" khi chọn nguồn cho bài Facebook."""
    return {int(t.ref.split(":")[1]) for t in session.scalars(select(TeamTask).where(
        TeamTask.client_id == client_id, TeamTask.kind == "BAI_MXH", TeamTask.ref.startswith("content:"))) if is_daily(t)}


def is_daily_item(item: ContentItem) -> bool:
    session = object_session(item)
    t = session.scalar(select(TeamTask).where(TeamTask.client_id == item.client_id, TeamTask.kind == "BAI_MXH",
                                              TeamTask.ref == f"content:{item.id}").limit(1)) if session is not None else None
    return t is not None and is_daily(t)


def free_days(session: Session, client: Client, channel: str, week: date, today: date) -> list[date]:
    """Những ngày cần soạn bài trong tuần: còn trống, chưa quá gấp, vừa đủ số bài mỗi tuần."""
    busy = set(session.scalars(select(ContentItem.planned_date).where(
        ContentItem.client_id == client.id, ContentItem.channel == channel, ContentItem.status != "DROPPED",
        ContentItem.planned_date >= week, ContentItem.planned_date < week + timedelta(days=7))))
    need = per_week(client, channel) - len(busy)
    days = [week + timedelta(days=k) for k in ORDER]
    return sorted([d for d in days if d not in busy and d >= today + timedelta(days=LEAD_DAYS)][:max(need, 0)])


def sources(session: Session, client: Client, channel: str, today: date) -> list[WebItem]:
    """Bài web và sản phẩm xen kẽ, chưa dùng ở kênh này trong REPEAT_DAYS ngày. Bài mới cập nhật trước, rồi tới trang
    có nhiều lượt hiện Google."""
    since = datetime.combine(today - timedelta(days=REPEAT_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    used = {u.rstrip("/") for u in session.scalars(select(ContentItem.target_url).where(
        ContentItem.client_id == client.id, ContentItem.channel == channel, ContentItem.target_url != "",
        ContentItem.created_at >= since))}
    fresh = datetime.combine(today - timedelta(days=30), datetime.min.time(), tzinfo=timezone.utc)
    rows = [w for w in session.scalars(select(WebItem).where(
        WebItem.client_id == client.id, WebItem.kind.in_(("post", "product")), WebItem.link.startswith("https://")))
            if w.link.rstrip("/") not in used]
    rows.sort(key=lambda w: (not (w.kind == "post" and w.modified_at and w.modified_at >= fresh),
                             -int((w.gsc or {}).get("impr") or 0), w.id))
    posts, products = ([w for w in rows if w.kind == k] for k in ("post", "product"))
    return [w for pair in zip_longest(posts, products) for w in pair if w is not None]


def _write(session: Session, run: Run, w: WebItem, channel: str, day: date) -> TeamTask | None:
    from .team_plan import _queue_write
    c, name = run.client, CHANNELS[channel]
    what = "sản phẩm đang bán" if w.kind == "product" else "bài viết"
    summary = " ".join((w.excerpt or (w.seo or {}).get("description", "")).split())[:600]
    note = f"Bài {name} giới thiệu {what} trên web, mời khách xem thêm: {w.link}"
    if summary:
        note += f"\nTóm tắt trên web: {summary}"
    note += ("\nChỉ nói đúng điều có trong tiêu đề và tóm tắt trên. Không tự nêu thông số, tình trạng còn hàng, bảo hành hay "
             "khuyến mãi.")
    note += "\nKhông ghi giá."
    if channel == "ZALO":
        note += " Cuối bài ghi đúng link trên, không tự thêm link khác."
    item = ContentItem(client_id=c.id, title=(w.title if w.kind == "product" else f"Chia sẻ: {w.title}")[:300],
                       channel=channel, planned_date=day, target_url=w.link, request_note=note)
    session.add(item)
    _event(item, ACTOR, f"Tạo bài {name} hằng ngày", w.link)
    session.flush()
    _queue_write(item)
    return _task(session, c, day - timedelta(days=day.weekday()), "BAI_MXH", f"content:{item.id}", item.title,
                 f"Ngày {day:%d/%m} chưa có bài {name}: app tự soạn cho đủ {per_week(c, channel)} bài/tuần.",
                 f"Trang {name} có bài đều; khách bấm xem trang trên web.", day, data={FLAG: channel})


def fill(session: Session, run: Run, today: date) -> None:
    """Lấp ngày trống của tuần đang chạy và tuần kế hoạch cho từng kênh đã nối."""
    c = run.client
    taken: set[int] = set()    # một trang không lên cả hai kênh trong cùng lượt soạn
    for channel in KEYS:
        if per_week(c, channel) == 0 or not connected(session, c.id, channel):
            continue
        days = [d for week in (run.week - timedelta(days=7), run.week)
                for d in free_days(session, c, channel, week, today)]
        rows = [w for w in sources(session, c, channel, today) if w.id not in taken]
        for day, w in zip(days, rows):
            t = _write(session, run, w, channel, day)
            if t is not None:
                taken.add(w.id)
                run.made.append(t)
        if len(rows) < len(days):
            run.notes.append(f"{CHANNELS[channel]}: thiếu {len(days) - len(rows)} bài vì mọi trang trên web đã dùng ở kênh "
                             f"này trong {REPEAT_DAYS} ngày qua.")
        session.commit()
