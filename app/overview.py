"""Trang tổng quan một khách: thiếu thiết lập gì, bài nào đang chờ ai, tháng này còn thiếu mấy bài.

Chỉ đọc, không đổi dữ liệu. Mỗi dòng có link tới đúng chỗ cần làm, để người mới không phải tự ghép quy trình từ menu.
"""
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import google_api, reports
from .models import CHANNELS, Client, ContentEvent, ContentItem, Keyword, User, WebConnection
from .web_publish import today_vn


def short_error(text: str, limit: int = 220) -> str:
    """Lỗi web có khi kèm cả trang HTML: bỏ thẻ, lấy tiêu đề trang lỗi nếu có, cắt ngắn."""
    import html as _html
    import re as _re
    t = text or ""
    title = _re.search(r"(?is)<title>(.*?)(</title>|$)", t)
    head = t[:t.find("<")] if "<" in t else t
    if title and title.group(1).strip():
        t = head.rstrip(" :(") + " (trang lỗi: " + title.group(1).strip()[:80] + ")"
    t = " ".join(_html.unescape(_re.sub(r"<[^>]*>?", " ", t)).split())
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0] + "…"


def _when(dt) -> str:
    if not dt:
        return ""
    from zoneinfo import ZoneInfo
    return " lúc " + dt.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M ngày %d/%m")


@dataclass
class Step:
    label: str
    done: bool
    detail: str
    url: str
    action: str
    required: bool = True


@dataclass
class Group:
    label: str
    items: list[tuple[ContentItem, str]] = field(default_factory=list)   # (bài, việc tiếp theo)
    who: str = ""       # ai đang phải làm: "anh", "khách", "máy"
    url: str = ""       # khi không phải danh sách bài (ví dụ phiếu ảnh)
    count: int = 0

    @property
    def n(self) -> int:
        return self.count or len(self.items)


@dataclass
class Month:
    first: date
    target: int            # số bài web nên có trong tháng theo "số bài mỗi tuần"
    planned: int           # bài web đã xếp ngày trong tháng
    published: int         # đã đăng (hoặc đã hẹn ngày trên web)
    report_due: bool       # báo cáo tháng trước chưa gửi khách

    @property
    def missing(self) -> int:
        return max(0, self.target - self.planned)


@dataclass
class Overview:
    setup: list[Step]
    groups: list[Group]
    month: Month

    @property
    def setup_missing(self) -> list[Step]:
        return [s for s in self.setup if s.required and not s.done]

    @property
    def waiting_total(self) -> int:
        return sum(g.n for g in self.groups)


def sent_dates(session: Session, items: list[ContentItem]) -> dict[int, datetime]:
    """Ngày gửi khách duyệt gần nhất của các bài đang chờ khách."""
    ids = [i.id for i in items if i.status == "CLIENT_REVIEW"]
    if not ids:
        return {}
    return dict(session.execute(
        select(ContentEvent.content_id, func.max(ContentEvent.at))
        .where(ContentEvent.content_id.in_(ids), ContentEvent.action == "Gửi khách duyệt")
        .group_by(ContentEvent.content_id)).all())


def _d(value) -> str:
    return value.strftime("%d/%m") if value else ""


def next_step(item: ContentItem, today: date, sent_at: datetime | None = None) -> str:
    """Một câu nói rõ bài đang chờ ai và cần làm gì tiếp, dùng ở Lịch và trang tổng quan."""
    s, ai = item.status, item.ai_status
    if ai in ("QUEUED", "RUNNING"):
        return "Máy trên Z2 đang viết, chưa cần làm gì"
    if ai == "FAILED":
        return "Máy viết bị lỗi: mở bài xem lỗi rồi bấm viết lại"
    if s == "IDEA":
        if item.dup_note:
            return "Có thể trùng bài cũ: anh xem rồi đổi chủ đề hoặc ghi góc viết mới"
        return "Chưa có bài: bấm Viết bài"
    if s == "DRAFT":
        if item.dup_note:
            return "Có thể trùng bài khác: anh mở bài so lại, chỉ giữ một bài"
        if item.client.package == "NOI_BO":
            return "Anh đọc bài, ổn thì bấm Duyệt và đăng"
        return "Anh đọc bài, ổn thì bấm Nhóm duyệt"
    if s == "CHANGES":
        return "Khách yêu cầu sửa: sửa theo ý khách rồi duyệt lại"
    if s == "TEAM_OK":
        return "Gửi link cho khách duyệt (hoặc ghi nhận khách đã duyệt)"
    if s == "CLIENT_REVIEW":
        when = sent_at or item.updated_at
        return f"Đang chờ khách duyệt từ {_d(when)}" if when else "Đang chờ khách duyệt"
    if s == "APPROVED":
        if item.channel == "WEB":
            return "Đã duyệt: bấm Đăng lên web"
        return f"Đã duyệt: chép bài đăng lên {CHANNELS[item.channel]} rồi đánh dấu đã đăng"
    if s == "ON_WEB_DRAFT":
        if item.planned_date and item.planned_date > today:
            return f"Đã hẹn, web tự đăng 8:00 ngày {_d(item.planned_date)}"
        return "Đã lên web nhưng chưa công khai: mở bài kiểm tra"
    if s == "PUBLISHED":
        return "Xong"
    return ""


def _setup(session: Session, client: Client) -> list[Step]:
    cid = client.id
    brand = client.brand
    base = f"/khach-hang/{cid}"
    steps = []

    brand_ok = bool(brand and brand.description.strip() and brand.services.strip() and brand.areas)
    lacking = []
    if brand:
        lacking = [name for name, v in (("giới thiệu", brand.description.strip()), ("dịch vụ chính", brand.services.strip()),
                                        ("khu vực", brand.areas)) if not v]
    steps.append(Step("Hồ sơ thương hiệu", brand_ok,
                      "Máy viết và làm ảnh đọc từ đây." if brand_ok else
                      ("Còn thiếu: " + ", ".join(lacking) + "." if lacking else "Chưa điền.") + " Thiếu thì AI viết sai giọng, sai dịch vụ.",
                      f"{base}/thuong-hieu", "Điền hồ sơ"))

    conn = session.get(WebConnection, cid)
    if conn and client.web_sync_error:
        steps.append(Step("Kết nối WordPress", False,
                          f"Đã nhập nhưng lần lấy bài{_when(client.web_synced_at)} bị lỗi: {short_error(client.web_sync_error)} "
                          "Web chạy lại bình thường thì bấm Kiểm tra kết nối (hoặc Lấy bài từ web) để xóa cảnh báo này.",
                          f"{base}/ket-noi", "Kiểm tra kết nối"))
    else:
        steps.append(Step("Kết nối WordPress", bool(conn),
                          f"Đã nối {conn.wp_url}." if conn else "Chưa nối thì không đăng thẳng lên web được, phải chép tay.",
                          f"{base}/ket-noi", "Nhập kết nối"))

    chosen = session.scalar(select(func.count()).select_from(Keyword)
                            .where(Keyword.client_id == cid, Keyword.status == "CHOSEN")) or 0
    steps.append(Step("Từ khóa đã chọn", chosen > 0,
                      f"{chosen} từ khóa Đã chọn để lên lịch bài." if chosen else
                      "Chưa chọn từ khóa nào: lấy gợi ý rồi bấm Chọn những từ muốn lên top.",
                      f"{base}/tu-khoa", "Chọn từ khóa"))

    steps.append(Step("Tự lập lịch hằng tuần", client.weekly_posts > 0,
                      f"{client.weekly_posts} bài web mỗi tuần, sáng Thứ 2 máy xếp bài cho tuần sau." if client.weekly_posts
                      else "Đang tắt: phải tự thêm bài vào lịch.",
                      f"{base}/sua", "Bật tự lập lịch", required=False))

    has_key = google_api.load_key(session) is not None
    google_ok = bool(has_key and (client.gsc_site or client.ga4_property))
    if not has_key:
        detail, url = "App chưa có khóa Google, cài một lần cho mọi khách.", "/cai-dat/google"
    elif google_ok:
        detail, url = "Đã có nguồn số liệu cho báo cáo tháng.", f"{base}/bao-cao"
    else:
        detail, url = "Chưa nhập Search Console / GA4 của khách: báo cáo tháng sẽ trống.", f"{base}/bao-cao"
    steps.append(Step("Số liệu Google", google_ok, detail, url, "Nối Google", required=False))

    logo_ok = bool(brand and brand.logo_file)
    steps.append(Step("Logo đóng lên ảnh", logo_ok,
                      "Đã có logo cho Xưởng ảnh." if logo_ok else "Chưa tải logo: ảnh làm ra sẽ không có logo.",
                      f"{base}/thuong-hieu", "Tải logo", required=False))
    return steps


def _groups(session: Session, user: User, client: Client, today: date) -> list[Group]:
    items = list(session.scalars(select(ContentItem).where(ContentItem.client_id == client.id,
                                                           ContentItem.status.notin_(("PUBLISHED", "DROPPED")))
                                 .order_by(ContentItem.planned_date.nulls_last(), ContentItem.id)))
    sent = sent_dates(session, items)
    order = [
        ("late", "Quá ngày đăng mà chưa duyệt xong", "anh"),
        ("failed", "Máy viết bị lỗi", "anh"),
        ("review", "Chờ anh đọc và duyệt", "anh"),
        ("changes", "Khách yêu cầu sửa", "anh"),
        ("send", "Đã duyệt nội bộ, chờ gửi khách", "anh"),
        ("publish", "Đã duyệt, chờ đăng", "anh"),
        ("dup", "Có thể trùng bài cũ, chưa tự viết", "anh"),
        ("client", "Đang chờ khách duyệt", "khách"),
        ("writing", "Máy đang viết", "máy"),
        ("scheduled", "Đã hẹn ngày, web tự đăng", "máy"),
    ]
    groups = {k: Group(label, who=who) for k, label, who in order}
    for i in items:
        step = next_step(i, today, sent.get(i.id))
        if i.ai_status in ("QUEUED", "RUNNING"):
            key = "writing"
        elif i.ai_status == "FAILED":
            key = "failed"
        elif i.status == "ON_WEB_DRAFT" and i.planned_date and i.planned_date > today:
            key = "scheduled"
        elif i.status in ("APPROVED", "ON_WEB_DRAFT"):
            key = "publish"
        elif i.planned_date and i.planned_date < today:
            key = "late"
        else:
            key = {"DRAFT": "review", "CHANGES": "changes", "TEAM_OK": "send", "CLIENT_REVIEW": "client"}.get(i.status)
            if key is None:
                key = "dup" if i.status == "IDEA" and i.dup_note else None
        if key:
            groups[key].items.append((i, step))
    out = [groups[k] for k, _, _ in order if groups[k].items]

    from .studio import list_projects, ready_to_send
    from .studio_auto import busy
    media = sum(1 for p in list_projects(session, user, client.id, "DRAFT") if ready_to_send(p) and not busy(p))
    if media:
        out.append(Group("Ảnh trong Xưởng chờ anh duyệt", who="anh", count=media,
                         url=f"/xuong-anh?khach={client.id}&trang_thai=DRAFT"))
    return out


def _month(session: Session, client: Client, today: date) -> Month:
    first = today.replace(day=1)
    days = monthrange(first.year, first.month)[1]
    last = first.replace(day=days)
    target = round(client.weekly_posts * days / 7)
    rows = session.execute(select(ContentItem.status, func.count()).where(
        ContentItem.client_id == client.id, ContentItem.channel == "WEB",
        ContentItem.planned_date.between(first, last)).group_by(ContentItem.status)).all()
    counts = dict(rows)
    planned = sum(counts.values())
    published = counts.get("PUBLISHED", 0) + counts.get("ON_WEB_DRAFT", 0)
    due = bool(reports.unsent_last_month(session, [client], today))
    return Month(first, target, planned, published, due)


def build(session: Session, user: User, client: Client, today: date | None = None) -> Overview:
    today = today or today_vn()
    return Overview(_setup(session, client), _groups(session, user, client, today), _month(session, client, today))


def warnings(session: Session, client: Client) -> list[tuple[str, str, str]]:
    """Báo sớm ở trang Lịch, trước khi tạo việc: thiết lập nào còn thiếu sẽ làm hỏng bài sắp viết. [(câu, link, nút)]."""
    steps = {s.label: s for s in _setup(session, client)}
    out = []
    brand = steps["Hồ sơ thương hiệu"]
    if not brand.done:
        what = "Máy tự viết đang bật" if client.auto_write else "Khi bấm Viết bài"
        out.append((f"{what} nhưng hồ sơ thương hiệu chưa đủ: bài viết ra sẽ chung chung, dễ sai dịch vụ và khu vực. "
                    + brand.detail.split(" Thiếu thì")[0], brand.url, brand.action))
    if client.weekly_posts and not steps["Từ khóa đã chọn"].done:
        out.append(("Tự lập lịch đang bật nhưng chưa có từ khóa Đã chọn: sáng Thứ 2 máy sẽ không xếp được bài nào.",
                    steps["Từ khóa đã chọn"].url, steps["Từ khóa đã chọn"].action))
    web = steps["Kết nối WordPress"]
    if not web.done:
        head = ("Web của khách vừa bị lỗi khi app vào lấy bài: đăng bài có thể không được. " if client.web_sync_error else
                "Kết nối web chưa dùng được: bài web duyệt xong sẽ không tự lên web. ")
        out.append((head + web.detail, web.url, web.action))
    return out
