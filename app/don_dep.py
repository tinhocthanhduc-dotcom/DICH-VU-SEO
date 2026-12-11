"""Dọn 15 phút (anh Tuấn chốt 11/12/2026): MỘT màn hình gom mọi việc đang chờ anh, mỗi việc xong bằng 1–2 chạm.

Sáng Thứ 2 Zalo nhắc anh mở màn này (lượt nhắc việc 8:00), để bài không bị kẹt hằng tuần.

Gồm hai phần:
1. "Cần anh quyết": đúng hàng chờ của trang Điều hành (ops_center.queue + việc sắp tự đăng), cùng thẻ, cùng nút.
2. "Hàng tồn": việc đứng yên mà trang Điều hành không có nút xử lý, gom theo nhóm:
   bài đã duyệt chưa lên web, bài Google Maps cũ, ý tưởng nghi trùng, phiếu Đội AI kẹt, đề xuất link nội bộ,
   đề xuất Trợ lý phân tích, tin sàn đã duyệt chờ đăng tay, sản phẩm từ ảnh cần anh xem.

Mọi nút gọi đúng hàm nghiệp vụ đã có (kiểm quyền, kiểm trạng thái như trang gốc); màn này không có đường tắt mới.
"Bỏ" không xóa gì: bài về "Đã bỏ" (Lấy lại được), phiếu về "Đã bỏ", đề xuất về "Bỏ qua". Mỗi lần bấm ghi nhật ký
`don.*` để đếm "tuần này đã dọn". Không hiện giá vốn, số điện thoại, tên khách mua.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, content, team
from .clients import _visible
from .errors import BusinessError
from .models import (AuditLog, Client, ContentItem, LinkSuggestion, Listing, ProductIntake, Recommendation, TeamTask,
                     User)
from .web_publish import today_vn

VN = ZoneInfo("Asia/Ho_Chi_Minh")
URL = "/dieu-hanh/don-15-phut"
GROUP_SHOW = 15          # mỗi nhóm hiện tối đa 15 việc (cũ nhất trước); còn lại ghi "còn N việc"
APPROVED_STALE_DAYS = 1  # bài đã duyệt quá 1 ngày mà chưa lên web là kẹt (bình thường duyệt xong lên ngay)
GOOGLE_OLD_DAYS = 14     # bài Google cũ hơn không còn ở hàng chờ Điều hành (ops_center.GOOGLE_FRESH_DAYS)
TASK_STALE_DAYS = 7      # phiếu Đội AI đang làm / lỗi quá 7 ngày
LINK_OLD_DAYS = 30       # đề xuất link nội bộ quá 30 ngày: có nút bỏ qua cả nhóm
SECONDS_PER_ITEM = 30    # ước lượng thời gian: ~30 giây một việc
MONDAY_HOUR = 12         # nhắc Thứ 2: chỉ lượt nhắc buổi sáng (8:00), không nhắc lại lượt 16:00


@dataclass
class Btn:
    label: str
    action: str = ""      # POST {URL}/{kind}/{id}/{action}
    url: str = ""         # hoặc mở trang
    secondary: bool = False
    owner_only: bool = False


@dataclass
class Item:
    kind: str             # bai / phieu / tro-ly / link / tin-san / sp-anh
    id: int
    client: Client
    title: str
    why: str
    since: datetime | None
    url: str
    buttons: list[Btn] = field(default_factory=list)

    @property
    def anchor(self) -> str:
        return f"d-{self.kind}-{self.id}"


@dataclass
class Group:
    key: str
    title: str
    hint: str
    items: list[Item] = field(default_factory=list)
    total: int = 0
    bulk: str = ""        # nhãn nút "bỏ cả nhóm" (trống = không có)
    bulk_n: int = 0       # số việc nút bỏ cả nhóm sẽ xử lý
    summary: bool = False  # mỗi dòng là một khách gom nhiều việc (link nội bộ): không có "còn N việc"

    @property
    def more(self) -> int:
        return 0 if self.summary else max(0, self.total - len(self.items))


@dataclass
class Don:
    queue: list = field(default_factory=list)      # ops_center.QueueCard: Cần anh quyết
    soon: list = field(default_factory=list)       # sẽ tự đăng trong 24 giờ (anh Hoãn kịp)
    groups: list[Group] = field(default_factory=list)
    done_week: int = 0                             # số việc đã dọn tuần này (nhật ký don.*)

    @property
    def stale(self) -> int:
        return sum(g.total for g in self.groups)

    @property
    def total(self) -> int:
        return len(self.queue) + len(self.soon) + self.stale

    @property
    def minutes(self) -> int:
        return max(1, round(self.total * SECONDS_PER_ITEM / 60)) if self.total else 0


def _clients(session: Session, user: User) -> list[Client]:
    return list(session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)))


def _vn_day(dt: datetime | None) -> str:
    return dt.astimezone(VN).strftime("%d/%m") if dt else ""


# ---------- Các nhóm hàng tồn ----------

def _approved(session: Session, ids: list[int], by_id: dict, now: datetime, today: date) -> Group:
    g = Group("da-duyet", "Đã duyệt nhưng chưa lên web / chưa đăng",
              "Bài đã bấm duyệt mà quá 1 ngày vẫn chưa lên. Bài web: bấm Đưa lên web. Bài đăng tay: chép đăng rồi bấm "
              "Đã đăng. Không dùng nữa thì Bỏ (lấy lại được).")
    cond = (ContentItem.client_id.in_(ids), ContentItem.channel != "GOOGLE",
            ((ContentItem.status == "APPROVED") & (ContentItem.updated_at < now - timedelta(days=APPROVED_STALE_DAYS)))
            | ((ContentItem.status == "ON_WEB_DRAFT") & (ContentItem.planned_date < today)))
    g.total = session.scalar(select(func.count()).select_from(ContentItem).where(*cond)) or 0
    for i in session.scalars(select(ContentItem).where(*cond).order_by(ContentItem.updated_at).limit(GROUP_SHOW)):
        btns = []
        if i.status == "APPROVED" and i.channel == "WEB" and not (i.purpose == "CAP_NHAT" and not i.update_ref):
            btns.append(Btn("Đưa lên web", "dang-web"))
        elif i.status == "APPROVED":
            btns.append(Btn("Đã đăng tay", "da-dang"))
        btns.append(Btn("Mở bài", url=f"/bai/{i.id}", secondary=True))
        if i.status == "APPROVED":  # bài đã lên web (nháp / hẹn giờ trên WordPress) thì không bỏ ở đây
            btns.append(Btn("Bỏ", "bo", secondary=True))
        why = ("Đã lên web dạng nháp/hẹn ngày nhưng quá ngày đăng" if i.status == "ON_WEB_DRAFT"
               else f"Đã duyệt từ {_vn_day(i.updated_at)}, chưa lên")
        g.items.append(Item("bai", i.id, by_id[i.client_id], i.title, why, i.updated_at, f"/bai/{i.id}", btns))
    return g


def _google_old_cond(ids: list[int], today: date):
    return (ContentItem.client_id.in_(ids), ContentItem.channel == "GOOGLE",
            ContentItem.status.in_(("DRAFT", "APPROVED")), ContentItem.ai_status.is_(None),
            func.coalesce(ContentItem.planned_date, func.date(ContentItem.created_at))
            < today - timedelta(days=GOOGLE_OLD_DAYS))


def _google(session: Session, ids: list[int], by_id: dict, today: date) -> Group:
    g = Group("google-cu", "Bài Google Maps cũ chưa đăng",
              f"Bài viết cho Google Maps quá {GOOGLE_OLD_DAYS} ngày chưa ai đăng, đã hết thời sự. Đã chép lên Google "
              "rồi thì bấm Đã đăng, không thì Bỏ.", bulk="Bỏ hết bài Google cũ")
    cond = _google_old_cond(ids, today)
    g.total = g.bulk_n = session.scalar(select(func.count()).select_from(ContentItem).where(*cond)) or 0
    for i in session.scalars(select(ContentItem).where(*cond).order_by(ContentItem.id).limit(GROUP_SHOW)):
        day = i.planned_date.strftime("%d/%m") if i.planned_date else _vn_day(i.created_at)
        g.items.append(Item("bai", i.id, by_id[i.client_id], i.title, f"Soạn cho ngày {day}", i.updated_at,
                            f"/bai/{i.id}", [Btn("Đã đăng lên Google", "da-dang-google"), Btn("Bỏ", "bo", secondary=True)]))
    return g


def _dup_cond(ids: list[int]):
    return (ContentItem.client_id.in_(ids), ContentItem.status == "IDEA", ContentItem.dup_note != "",
            ContentItem.ai_status.is_(None))


def _dups(session: Session, ids: list[int], by_id: dict) -> Group:
    g = Group("nghi-trung", "Ý tưởng nghi trùng, máy chưa viết",
              "Máy thấy chủ đề có thể trùng bài đã có nên chưa viết. Trùng thật thì Bỏ; khác hướng thì Vẫn viết.",
              bulk="Bỏ hết ý tưởng nghi trùng")
    cond = _dup_cond(ids)
    g.total = g.bulk_n = session.scalar(select(func.count()).select_from(ContentItem).where(*cond)) or 0
    for i in session.scalars(select(ContentItem).where(*cond).order_by(ContentItem.id).limit(GROUP_SHOW)):
        note = " ".join(i.dup_note.split())
        g.items.append(Item("bai", i.id, by_id[i.client_id], i.title, "Có thể trùng: " + note[:200], i.created_at,
                            f"/bai/{i.id}", [Btn("Bỏ", "bo"), Btn("Vẫn viết", "viet", secondary=True)]))
    return g


def _tasks(session: Session, ids: list[int], by_id: dict, now: datetime) -> Group:
    g = Group("phieu-ket", "Phiếu Đội AI kẹt lâu",
              f"Phiếu máy đang làm hoặc lỗi quá {TASK_STALE_DAYS} ngày. Mở xem; không cần nữa thì Bỏ phiếu.")
    cond = (TeamTask.client_id.in_(ids), TeamTask.status.in_(("GIAO", "LOI")), TeamTask.kind != "VIEC_CD",
            TeamTask.created_at < now - timedelta(days=TASK_STALE_DAYS))
    g.total = session.scalar(select(func.count()).select_from(TeamTask).where(*cond)) or 0
    from .models import TEAM_KINDS, TEAM_STATUSES
    for t in session.scalars(select(TeamTask).where(*cond).order_by(TeamTask.created_at).limit(GROUP_SHOW)):
        url = team.link(t) or f"/doi-ai?khach={t.client_id}"
        why = f"{TEAM_KINDS.get(t.kind, (None, t.kind))[1]} · {TEAM_STATUSES.get(t.status, t.status)} từ {_vn_day(t.created_at)}"
        if t.note:
            why += ": " + " ".join(t.note.split())[:160]
        g.items.append(Item("phieu", t.id, by_id[t.client_id], t.title, why, t.created_at, url,
                            [Btn("Mở", url=url), Btn("Bỏ phiếu", "bo", secondary=True)]))
    return g


def _links(session: Session, clients: list[Client], now: datetime) -> Group:
    g = Group("link", "Đề xuất link nội bộ chờ duyệt",
              f"Link gợi ý chèn giữa các bài trên web. Mở trang Liên kết nội bộ tick rồi chèn; đề xuất quá {LINK_OLD_DAYS} "
              "ngày thì bỏ qua cả loạt.", bulk=f"Bỏ qua đề xuất quá {LINK_OLD_DAYS} ngày", summary=True)
    old = now - timedelta(days=LINK_OLD_DAYS)
    for c in clients:
        rows = session.execute(select(func.count(), func.min(LinkSuggestion.created_at),
                                      func.count().filter(LinkSuggestion.created_at < old))
                               .where(LinkSuggestion.client_id == c.id, LinkSuggestion.status == "NEW")).one()
        n, first, n_old = rows
        if not n:
            continue
        g.total += n
        g.bulk_n += n_old or 0
        url = f"/khach-hang/{c.id}/lien-ket"
        g.items.append(Item("link", c.id, c, f"{n} đề xuất link nội bộ", f"Cũ nhất từ {_vn_day(first)}"
                            + (f", {n_old} đề xuất quá {LINK_OLD_DAYS} ngày" if n_old else ""), first, url,
                            [Btn("Mở để chèn", url=url)]))
    if not g.bulk_n:
        g.bulk = ""
    return g


def _recs(session: Session, ids: list[int], by_id: dict) -> Group:
    g = Group("tro-ly", "Đề xuất của Trợ lý phân tích",
              "Đề xuất tuần (sáng Thứ 2). Làm rồi bấm Đã làm, không hợp thì Bỏ qua (14 ngày không đề xuất lại).")
    cond = (Recommendation.client_id.in_(ids), Recommendation.status == "MOI")
    g.total = session.scalar(select(func.count()).select_from(Recommendation).where(*cond)) or 0
    for r in session.scalars(select(Recommendation).where(*cond).order_by(Recommendation.found_at).limit(GROUP_SHOW)):
        btns = [Btn("Đã làm", "da-lam"), Btn("Bỏ qua", "bo-qua", secondary=True)]
        if r.link and r.action == "MO":
            btns.insert(0, Btn("Mở", url=r.link, secondary=True))
        g.items.append(Item("tro-ly", r.id, by_id[r.client_id], r.title, " ".join((r.reason or "").split())[:200],
                            r.found_at, f"/khach-hang/{r.client_id}/tro-ly", btns))
    return g


def _listings(session: Session, ids: list[int], by_id: dict) -> Group:
    g = Group("tin-san", "Tin sàn đã duyệt, chờ đăng tay",
              "Tin Shopee / TikTok Shop đã duyệt: tải gói ảnh + chữ, đăng trên sàn rồi dán link vào tin.")
    cond = (Listing.client_id.in_(ids), Listing.status == "DA_DUYET")
    g.total = session.scalar(select(func.count()).select_from(Listing).where(*cond)) or 0
    from .models import LISTING_CHANNELS
    for li in session.scalars(select(Listing).where(*cond).order_by(Listing.approved_at.nulls_last()).limit(GROUP_SHOW)):
        url = f"/tin-san/{li.id}"
        g.items.append(Item("tin-san", li.id, by_id[li.client_id], li.title or "Tin sàn",
                            f"{LISTING_CHANNELS.get(li.channel, li.channel)} · duyệt {_vn_day(li.approved_at)}",
                            li.approved_at, url, [Btn("Mở tin, đăng tay", url=url)]))
    return g


def _intakes(session: Session, ids: list[int], by_id: dict) -> Group:
    from .models import INTAKE_STATUSES
    g = Group("sp-anh", "Sản phẩm từ ảnh cần anh xem",
              "Ảnh sản phẩm từ cổng tải: chọn đúng mã hàng, hoặc xem vì sao chưa tự đăng.")
    cond = (ProductIntake.client_id.in_(ids), ProductIntake.status.in_(("CAN_CHON", "CAN_XEM")))
    g.total = session.scalar(select(func.count()).select_from(ProductIntake).where(*cond)) or 0
    for p in session.scalars(select(ProductIntake).where(*cond).order_by(ProductIntake.created_at).limit(GROUP_SHOW)):
        url = f"/khach-hang/{p.client_id}/san-pham-tu-anh"
        why = INTAKE_STATUSES.get(p.status, p.status) + (f": {p.note}" if p.note else "")
        g.items.append(Item("sp-anh", p.id, by_id[p.client_id], p.title or p.model_text or f"Đợt ảnh {p.id}", why,
                            p.created_at, url, [Btn("Mở", url=url)]))
    return g


def groups(session: Session, clients: list[Client], now: datetime) -> list[Group]:
    if not clients:
        return []
    ids = [c.id for c in clients]
    by_id = {c.id: c for c in clients}
    today = today_vn()
    out = [_approved(session, ids, by_id, now, today), _google(session, ids, by_id, today), _dups(session, ids, by_id),
           _tasks(session, ids, by_id, now), _recs(session, ids, by_id), _links(session, clients, now),
           _listings(session, ids, by_id), _intakes(session, ids, by_id)]
    return [g for g in out if g.total]


def done_this_week(session: Session, clients: list[Client], now: datetime) -> int:
    today = now.astimezone(VN).date()
    monday = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time(), VN)
    return session.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.client_id.in_([c.id for c in clients] or [0]), AuditLog.action.like("don.%"),
        AuditLog.at >= monday)) or 0


def build(session: Session, user: User, now: datetime | None = None) -> Don:
    from . import ops_center
    now = now or datetime.now(timezone.utc)
    clients = _clients(session, user)
    out = Don()
    if not clients:
        return out
    team.refresh(session, [c.id for c in clients])
    done = {c.id: team._done_today(session, c.id, now) for c in clients}
    out.queue, out.soon = ops_center.split_auto(ops_center.queue(session, clients, now, user), now, done)
    out.groups = groups(session, clients, now)
    out.done_week = done_this_week(session, clients, now)
    return out


def count(session: Session, user: User, now: datetime | None = None) -> int:
    """Tổng số việc trên màn Dọn 15 phút (dùng cho tin Zalo Thứ 2 và nút trên trang Điều hành)."""
    return build(session, user, now).total


# ---------- Nút trên màn Dọn ----------

def _need_reviewer(user: User) -> None:
    if not user.can_review:
        raise BusinessError("FORBIDDEN", "Dọn hàng chờ là việc của Chủ hoặc Người duyệt.", status=403)


def _drop(session: Session, user: User, item: ContentItem, reason: str) -> None:
    """Bỏ bài: bài đã duyệt nhưng chưa ra ngoài thì đưa về nháp trước (đúng luồng trang bài), rồi Bỏ (lấy lại được)."""
    if item.status == "APPROVED":
        content.back_to_draft(session, user, item.id)
    content.drop(session, user, item.id, reason)


def act(session: Session, user: User, kind: str, item_id: int, action: str) -> str:
    """Một chạm trên màn Dọn. Trả câu báo kết quả; lỗi nghiệp vụ ném BusinessError như trang gốc."""
    _need_reviewer(user)
    if kind == "bai":
        item = content.get_item(session, user, item_id)
        cid, title = item.client_id, item.title
        if action == "dang-web":
            content.push_to_web(session, user, item_id)
            msg = f"Đã đưa \"{title}\" lên web."
        elif action == "da-dang":
            content.mark_published(session, user, item_id, "Dọn 15 phút: đã đăng tay")
            msg = f"Đã ghi đã đăng \"{title}\"."
        elif action == "da-dang-google":
            if item.channel != "GOOGLE":
                raise BusinessError("NOT_FOUND", "Không phải bài Google Business.", status=404)
            if item.status == "DRAFT":
                if item.client.package != "NOI_BO":
                    raise BusinessError("NOT_INTERNAL", "Bài của khách ngoài: duyệt ở trang bài (Nhóm duyệt rồi khách duyệt).")
                content.approve_and_publish(session, user, item_id, post_social=False, manual=True)
            content.mark_published(session, user, item_id, "Đăng tay lên Google Business")
            msg = f"Đã ghi đã đăng \"{title}\" lên Google."
        elif action == "bo":
            _drop(session, user, item, "Dọn 15 phút")
            msg = f"Đã bỏ \"{title}\" (lấy lại được ở trang bài)."
        elif action == "viet":
            content.queue_ai(session, user, item_id)
            msg = f"Đã gửi máy viết \"{title}\"."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    elif kind == "phieu" and action == "bo":
        t = team.skip(session, user, item_id)
        cid, msg = t.client_id, f"Đã bỏ phiếu \"{t.title}\"."
    elif kind == "tro-ly" and action in ("da-lam", "bo-qua"):
        from . import analyst
        r = session.get(Recommendation, item_id)
        if r is None:
            raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
        r = analyst.decide(session, user, r.client_id, item_id, "DA_LAM" if action == "da-lam" else "BO_QUA")
        cid, msg = r.client_id, ("Đã ghi Đã làm." if action == "da-lam" else "Đã bỏ qua đề xuất.")
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    audit.log(session, user.id, f"don.{kind}.{action}", cid, ref_id=item_id)
    session.commit()
    return msg


def bulk(session: Session, user: User, key: str, now: datetime | None = None) -> str:
    """Bỏ cả nhóm (chỉ nhóm rủi ro thấp: bài Google cũ, ý tưởng nghi trùng, đề xuất link quá 30 ngày). Chỉ Chủ."""
    _need_reviewer(user)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bỏ cả nhóm một lần.", status=403)
    now = now or datetime.now(timezone.utc)
    clients = _clients(session, user)
    ids = [c.id for c in clients] or [0]
    n = 0
    if key in ("google-cu", "nghi-trung"):
        cond = _google_old_cond(ids, today_vn()) if key == "google-cu" else _dup_cond(ids)
        why = "Dọn 15 phút: bỏ hết bài Google cũ" if key == "google-cu" else "Dọn 15 phút: bỏ hết ý tưởng nghi trùng"
        for i in session.scalars(select(ContentItem).where(*cond).order_by(ContentItem.id)).all():
            _drop(session, user, i, why)
            audit.log(session, user.id, f"don.bai.bo", i.client_id, ref_id=i.id, nhom=key)
            n += 1
        session.commit()
        what = "bài Google cũ" if key == "google-cu" else "ý tưởng nghi trùng"
        return f"Đã bỏ {n} {what} (lấy lại được ở trang từng bài)."
    if key == "link":
        from . import link_suggest
        old = now - timedelta(days=LINK_OLD_DAYS)
        for c in clients:
            rows = list(session.scalars(select(LinkSuggestion.id).where(
                LinkSuggestion.client_id == c.id, LinkSuggestion.status == "NEW", LinkSuggestion.created_at < old)))
            if rows:
                k = link_suggest.skip(session, user, c.id, rows)
                audit.log(session, user.id, "don.link.bo-qua", c.id, so=k)
                n += k
        session.commit()
        return f"Đã bỏ qua {n} đề xuất link quá {LINK_OLD_DAYS} ngày."
    raise BusinessError("NOT_FOUND", "Không có nhóm này.", status=404)


# ---------- Tin Zalo sáng Thứ 2 ----------

def monday_line(session: Session, owner: User, base: str, now: datetime) -> str:
    """Lượt nhắc việc sáng Thứ 2 (8:00): một dòng mời anh mở màn Dọn 15 phút. Ngày khác / buổi chiều / không có việc: rỗng."""
    local = now.astimezone(VN)
    if local.weekday() != 0 or local.hour >= MONDAY_HOUR:
        return ""
    d = build(session, owner, now)
    if not d.total:
        return ""
    return (f"Thứ 2 dọn 15 phút: {d.total} việc đang chờ anh (khoảng {d.minutes} phút), "
            f"mỗi việc 1–2 chạm: {base}{URL}")
