"""Trang "Việc hôm nay": gom mọi việc đang chờ người làm của các khách mình được xem, để mở app là biết cần làm gì.

Chỉ đọc, không đổi dữ liệu. Biên tập chỉ thấy khách được giao; bước chỉ Chủ làm được thì ghi rõ.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import reports
from .clients import _visible
from .models import (WRITERS, Client, ContentEvent, ContentItem, ImageJob, MediaProject, User,
                     WorkerHeartbeat)

REMIND_AFTER_DAYS = 3        # khách chưa duyệt quá số ngày này thì nhắc
SOON_DAYS = 7                # bài có ngày đăng trong 7 ngày tới
WORKER_LATE_MINUTES = 15     # máy trên Z2 hỏi việc 5 phút/lần; quá 15 phút không thấy là có vấn đề
CONTRACT_SOON_DAYS = 30
DONE = {"APPROVED", "ON_WEB_DRAFT", "PUBLISHED"}


@dataclass
class Waiting:
    item: ContentItem
    since: datetime | None
    days: int
    review_url: str
    reminder: str


@dataclass
class Machine:
    code: str
    name: str
    seen_at: datetime | None
    queued: int
    running: int
    late: bool


@dataclass
class Today:
    to_review: list[ContentItem] = field(default_factory=list)       # Có nháp: chờ Chủ duyệt
    to_send: list[ContentItem] = field(default_factory=list)         # Nhóm đã duyệt: chờ gửi khách
    waiting: list[Waiting] = field(default_factory=list)             # Chờ khách duyệt
    changes: list[ContentItem] = field(default_factory=list)         # Khách yêu cầu sửa
    to_publish: list[ContentItem] = field(default_factory=list)      # Đã duyệt: chờ lên web / đăng
    overdue: list[ContentItem] = field(default_factory=list)         # quá ngày đăng mà chưa duyệt xong
    soon: list[ContentItem] = field(default_factory=list)            # sắp tới ngày đăng, chưa duyệt xong
    ai_failed: list[ContentItem] = field(default_factory=list)
    image_failed: list[ImageJob] = field(default_factory=list)
    media_waiting: list[tuple[Client, str, int]] = field(default_factory=list)  # (khách, bước, số phiếu)
    machines: list[Machine] = field(default_factory=list)
    contracts: list[Client] = field(default_factory=list)            # hợp đồng sắp hết hạn
    dup_held: list[ContentItem] = field(default_factory=list)        # có thể trùng nên không tự viết
    reports_due: list[Client] = field(default_factory=list)          # báo cáo tháng trước chưa gửi khách
    optimize: list[tuple[Client, int]] = field(default_factory=list)  # (khách, số gợi ý tối ưu từ Google)

    @property
    def remind_count(self) -> int:
        return sum(1 for w in self.waiting if w.days >= REMIND_AFTER_DAYS)

    @property
    def total(self) -> int:
        """Số việc cần người làm (không tính danh sách sắp tới hạn để tham khảo)."""
        return (len(self.to_review) + len(self.to_send) + self.remind_count + len(self.changes)
                + len(self.to_publish) + len(self.overdue) + len(self.ai_failed) + len(self.image_failed)
                + len(self.dup_held) + len(self.reports_due) + sum(1 for m in self.machines if m.late))


def reminder_text(item: ContentItem, url: str) -> str:
    who = (item.client.contact_name or "").strip()
    greet = f"Chào anh/chị {who}," if who else "Chào anh/chị,"
    return (f"{greet} bên em gửi lại bài \"{item.title}\" đang chờ anh/chị duyệt: {url}\n"
            "Anh/chị xem giúp em, bấm Duyệt hoặc ghi chỗ cần sửa ngay trên trang đó nhé. Cảm ơn anh/chị!")


def build(session: Session, user: User, base_url: str, today: date | None = None,
          now: datetime | None = None) -> Today:
    today = today or date.today()
    now = now or datetime.now(timezone.utc)
    clients = list(session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)))
    ids = [c.id for c in clients]
    out = Today()
    if not ids:
        return out
    out.reports_due = reports.unsent_last_month(session, clients, today)

    items = list(session.scalars(select(ContentItem).where(ContentItem.client_id.in_(ids),
                                                           ContentItem.status.notin_(("PUBLISHED", "DROPPED")))
                                 .order_by(ContentItem.planned_date.nulls_last(), ContentItem.id)))
    sent_at = dict(session.execute(
        select(ContentEvent.content_id, func.max(ContentEvent.at))
        .where(ContentEvent.content_id.in_([i.id for i in items if i.status == "CLIENT_REVIEW"] or [0]),
               ContentEvent.action == "Gửi khách duyệt")
        .group_by(ContentEvent.content_id)).all())

    for i in items:
        if i.status == "DRAFT" and i.ai_status is None:
            out.to_review.append(i)
        elif i.status == "TEAM_OK":
            out.to_send.append(i)
        elif i.status == "CLIENT_REVIEW":
            since = sent_at.get(i.id) or i.updated_at
            days = max(0, (now - since).days) if since else 0
            url = f"{base_url}/duyet/{i.review_token}" if i.review_token else ""
            out.waiting.append(Waiting(i, since, days, url, reminder_text(i, url) if url else ""))
        elif i.status == "CHANGES" and i.ai_status is None:
            out.changes.append(i)
        elif i.status == "APPROVED" or (i.status == "ON_WEB_DRAFT" and not (i.planned_date and i.planned_date >= today)):
            out.to_publish.append(i)  # bài đã hẹn ngày trên web thì WordPress tự đăng, không cần nhắc
        if i.status == "IDEA" and i.dup_note and i.ai_status is None:
            out.dup_held.append(i)
        if i.ai_status == "FAILED":
            out.ai_failed.append(i)
        if i.planned_date and i.status not in DONE:
            if i.planned_date < today:
                out.overdue.append(i)
            elif i.planned_date <= today + timedelta(days=SOON_DAYS):
                out.soon.append(i)
    out.waiting.sort(key=lambda w: -w.days)

    # Chỉ báo việc vẽ lỗi khi bài / phiếu còn sửa được (Vẽ lại được). Bài đã duyệt, đã đăng, đã bỏ thì không vẽ
    # lại được nữa nên thôi báo (25/12/2026: anh duyệt rồi mà "Máy vẽ lỗi" vẫn nằm ở Sức khỏe hệ thống).
    from .content import EDITABLE as ITEM_EDITABLE
    from .studio import EDITABLE as PROJECT_EDITABLE
    out.image_failed = list(session.scalars(
        select(ImageJob).outerjoin(ContentItem, ContentItem.id == ImageJob.content_id)
        .outerjoin(MediaProject, MediaProject.id == ImageJob.project_id)
        .where(ImageJob.status == "FAILED",
               func.coalesce(ContentItem.client_id, MediaProject.client_id).in_(ids),
               (ContentItem.status.in_(ITEM_EDITABLE) | MediaProject.status.in_(PROJECT_EDITABLE)))
        .order_by(ImageJob.id)))

    by_client = {c.id: c for c in clients}
    for cid, status, n in session.execute(
            select(MediaProject.client_id, MediaProject.status, func.count())
            .where(MediaProject.client_id.in_(ids), MediaProject.status.in_(("TEAM_OK", "CLIENT_REVIEW", "CHANGES")))
            .group_by(MediaProject.client_id, MediaProject.status)
            .order_by(MediaProject.client_id, MediaProject.status)).all():
        out.media_waiting.append((by_client[cid], status, n))

    from .opportunities import counts as opp_counts
    oc = opp_counts(session, ids)
    out.optimize = [(c, oc[c.id]) for c in clients if oc.get(c.id)]
    out.machines = machines(session, now)
    out.contracts = [c for c in clients if c.contract_end and c.status == "ACTIVE"
                     and c.contract_end <= today + timedelta(days=CONTRACT_SOON_DAYS)]
    return out


def machines(session: Session, now: datetime) -> list[Machine]:
    """Tình trạng máy Codex / Claude trên Z2: lần cuối hỏi việc và số việc đang chờ (toàn hệ thống)."""
    writer = func.coalesce(ContentItem.ai_writer, Client.ai_writer)
    counts = {(w, s): n for w, s, n in session.execute(
        select(writer, ContentItem.ai_status, func.count()).join(Client, Client.id == ContentItem.client_id)
        .where(ContentItem.ai_status.in_(("QUEUED", "RUNNING"))).group_by(writer, ContentItem.ai_status)).all()}
    images = {s: n for s, n in session.execute(
        select(ImageJob.status, func.count()).where(ImageJob.status.in_(("QUEUED", "RUNNING")))
        .group_by(ImageJob.status)).all()}
    used = set(session.scalars(select(Client.ai_writer).where(Client.status != "ENDED").distinct()))
    out = []
    for code, name in WRITERS.items():
        names = [f"{code.lower()}-z2"] + (["codex-anh-z2"] if code == "CODEX" else [])  # Codex nhận cả việc vẽ ảnh
        seen = session.scalar(select(func.max(WorkerHeartbeat.seen_at)).where(WorkerHeartbeat.name.in_(names)))
        queued = counts.get((code, "QUEUED"), 0) + (images.get("QUEUED", 0) if code == "CODEX" else 0)
        running = counts.get((code, "RUNNING"), 0) + (images.get("RUNNING", 0) if code == "CODEX" else 0)
        if not (seen or queued or running or code in used):
            continue
        stale = seen is None or now - seen > timedelta(minutes=WORKER_LATE_MINUTES)
        # Có việc chờ mà máy không hỏi việc, hoặc máy từng chạy cho khách đang dùng nay im lặng: báo động.
        late = stale and (queued > 0 or (seen is not None and code in used))
        out.append(Machine(code, name, seen, queued, running, late))
    return out
