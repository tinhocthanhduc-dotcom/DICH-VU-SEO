"""Đưa số liệu Search Console trở lại thành việc: bài nào nên sửa để lên top, có thêm khách.

- scan(): lấy 28 ngày gần nhất (trừ 2 ngày Search Console chậm), tìm 3 loại cơ hội rồi lưu vào seo_opportunities:
  SAT_TOP  từ khóa đang ở vị trí 8–20 với nhiều lượt hiện: bổ sung bài thường lên trang 1 nhanh hơn viết bài mới.
  IT_BAM   đã ở top 5, hiện nhiều mà rất ít người bấm: tiêu đề / mô tả chưa hấp dẫn.
  KHONG_HIEN bài app đăng hơn 30 ngày mà Google gần như không cho hiện.
  Chỉ đọc Google, không tốn tiền. n8n gọi sáng Thứ 2 cùng lúc lập lịch; trang Tổng quan có nút quét ngay.
- create_update(): người bấm "Tạo bài cập nhật" thì thành một bài trong Lịch, gắn với bài cũ trên web. Máy viết lại
  dựa trên bài cũ, vẫn qua duyệt như mọi bài; duyệt xong thì thay nội dung bài cũ (giữ đường dẫn), không tạo bài mới.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, content
from .clients import get_client, plain
from .errors import BusinessError
from .google_api import Google
from .models import Client, ContentEvent, ContentItem, Keyword, SeoOpportunity, User, WebConnection, WebItem
from .update_guard import problem
from .web_publish import today_vn

DAYS = 28
DELAY = 2                   # Search Console chậm khoảng 2 ngày
NEAR_MIN, NEAR_MAX = 8, 20  # vị trí "sát trang 1"
NEAR_IMPRESSIONS = 20       # ít hơn thì vị trí trung bình chưa đáng tin
CTR_TOP = 5                 # đã ở top 5...
CTR_IMPRESSIONS = 100       # ...hiện từ 100 lần...
CTR_LOW = 0.02              # ...mà dưới 2% người bấm
QUIET_DAYS = 30             # bài app đăng quá số ngày này...
QUIET_IMPRESSIONS = 10      # ...mà hiện dưới chừng này lần trong 28 ngày
MAX_SHOWN = 10
SOURCE_CHARS = 8000         # chữ bài cũ gửi máy viết


def _norm(url: str) -> str:
    return (url or "").strip().lower().split("#")[0].split("?")[0].rstrip("/").replace("://www.", "://")


@dataclass
class Found:
    kind: str
    page: str
    query: str
    clicks: int
    impressions: int
    ctr: float
    position: float


def find(rows: list[dict], page_rows: list[dict], app_pages: dict[str, date], today: date) -> list[Found]:
    """Từ số liệu Search Console tìm cơ hội. rows: theo (từ khóa, trang); page_rows: theo trang;
    app_pages: link bài app đã đăng → ngày đăng. Mỗi trang lấy một từ khóa đáng làm nhất cho mỗi loại."""
    best: dict[tuple[str, str], Found] = {}
    for r in rows:
        query, page = r["keys"][0], r["keys"][1]
        imp, pos, ctr = int(r.get("impressions", 0)), float(r.get("position", 0)), float(r.get("ctr", 0))
        kind = None
        if NEAR_MIN <= pos <= NEAR_MAX and imp >= NEAR_IMPRESSIONS:
            kind = "SAT_TOP"
        elif pos <= CTR_TOP and imp >= CTR_IMPRESSIONS and ctr < CTR_LOW:
            kind = "IT_BAM"
        if kind is None:
            continue
        f = Found(kind, page, query, int(r.get("clicks", 0)), imp, ctr, pos)
        key = (kind, _norm(page))
        if key not in best or f.impressions > best[key].impressions:
            best[key] = f
    out = list(best.values())
    shown = {_norm(r["keys"][0]): int(r.get("impressions", 0)) for r in page_rows}
    for link, published in app_pages.items():
        if (today - published).days >= QUIET_DAYS and shown.get(_norm(link), 0) < QUIET_IMPRESSIONS:
            out.append(Found("KHONG_HIEN", link, "", 0, shown.get(_norm(link), 0), 0, 0))
    return out


def _app_pages(session: Session, client_id: int) -> dict[str, date]:
    """Link các bài web app đã đăng và ngày đăng (lấy từ sự kiện "Đăng lên web")."""
    rows = session.execute(
        select(ContentEvent.note, func.min(ContentEvent.at)).join(ContentItem, ContentItem.id == ContentEvent.content_id)
        .where(ContentItem.client_id == client_id, ContentItem.status == "PUBLISHED", ContentItem.channel == "WEB",
               (ContentEvent.action == "Đăng lên web") | ContentEvent.action.like("Hẹn đăng%"),
               ContentEvent.note.like("http%"))
        .group_by(ContentEvent.note)).all()
    return {note: at.date() for note, at in rows}


def scan(session: Session, client: Client, google: Google | None = None, today: date | None = None) -> int:
    """Quét một khách, trả về số việc mới. Lỗi Google thì ghi vào client.gsc_scan_error (không ném ra)."""
    if not client.gsc_site:
        return 0
    today = today or today_vn()
    end = today - timedelta(days=DELAY)
    start = end - timedelta(days=DAYS - 1)
    try:
        g = google or Google.from_db(session)
        rows = g.gsc_query(client.gsc_site, start.isoformat(), end.isoformat(), ["query", "page"], limit=5000)
        page_rows = g.gsc_query(client.gsc_site, start.isoformat(), end.isoformat(), ["page"], limit=1000)
    except BusinessError as e:
        client.gsc_scan_error, client.gsc_scanned_at = e.message, func.now()
        session.commit()
        return 0
    from . import seo_score
    seo_score.apply_gsc(session, client, rows, page_rows, end.isoformat())
    client.gsc_scanned_at = datetime.now(timezone.utc)
    seo_score.rescore(session, client)
    found = find(rows, page_rows, _app_pages(session, client.id), today)

    web = {_norm(w.link): w for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id,
                                                                            WebItem.kind.in_(("post", "page"))))}
    have = {(o.kind, _norm(o.page)): o for o in session.scalars(
        select(SeoOpportunity).where(SeoOpportunity.client_id == client.id))}
    seen, new = set(), 0
    for f in found:
        key = (f.kind, _norm(f.page))
        seen.add(key)
        w = web.get(_norm(f.page))
        o = have.get(key)
        if o is None:
            o = SeoOpportunity(client_id=client.id, kind=f.kind, page=f.page[:1000])
            session.add(o)
            new += 1
        elif o.status != "NEW":
            continue  # đã làm hoặc đã bỏ qua: không nhắc lại
        o.query, o.clicks, o.impressions = f.query[:300], f.clicks, f.impressions
        o.ctr, o.position = round(f.ctr, 4), round(f.position, 1)
        o.title = (w.title if w else "")[:500]
        # chỉ bài viết thường mới thành bài cập nhật được: trang chủ, trang, sản phẩm thì sửa tay trong wp-admin
        o.wp_ref = f"{w.kind}:{w.wp_id}" if w and w.kind == "post" and not problem(w.kind, w.link, w.content) else ""
    for key, o in have.items():
        if o.status == "NEW" and key not in seen:
            session.delete(o)  # số liệu mới không còn thấy: bỏ gợi ý cũ
    client.gsc_scan_error, client.gsc_scanned_at = "", func.now()
    session.commit()
    return new


def scan_all(session: Session, today: date | None = None) -> dict[str, int]:
    """n8n gọi hằng tuần: quét mọi khách đang phục vụ có Search Console."""
    out = {}
    for c in session.scalars(select(Client).where(Client.status == "ACTIVE", Client.gsc_site != "").order_by(Client.code)):
        out[c.code] = scan(session, c, today=today)
    return out


def scan_now(session: Session, user: User, client_id: int, google: Google | None = None) -> int:
    client = get_client(session, user, client_id)
    if not user.can_review:
        raise BusinessError("FORBIDDEN", "Chỉ Chủ hoặc Người duyệt mới quét được.", status=403)
    if not client.gsc_site:
        raise BusinessError("NO_GSC", "Khách chưa nhập Search Console. Vào Báo cáo để nhập địa chỉ Search Console.")
    n = scan(session, client, google)
    if client.gsc_scan_error:
        raise BusinessError("GSC_ERROR", client.gsc_scan_error)
    return n


def listing(session: Session, client_id: int, limit: int = MAX_SHOWN) -> list[SeoOpportunity]:
    order = {"SAT_TOP": 0, "IT_BAM": 1, "KHONG_HIEN": 2}
    rows = list(session.scalars(select(SeoOpportunity).where(SeoOpportunity.client_id == client_id,
                                                             SeoOpportunity.status == "NEW")))
    rows.sort(key=lambda o: (order.get(o.kind, 9), -o.impressions))
    return rows[:limit]


def counts(session: Session, client_ids: list[int]) -> dict[int, int]:
    if not client_ids:
        return {}
    return dict(session.execute(select(SeoOpportunity.client_id, func.count())
                                .where(SeoOpportunity.client_id.in_(client_ids), SeoOpportunity.status == "NEW")
                                .group_by(SeoOpportunity.client_id)).all())


def advice(o: SeoOpportunity) -> str:
    """Câu nói vì sao nên làm, hiện cạnh gợi ý và gửi cho máy viết."""
    if o.kind == "SAT_TOP":
        return (f"Từ khóa \"{o.query}\" đang ở vị trí {o.position:g}, hiện {o.impressions} lần trong 28 ngày nhưng chưa "
                f"lên trang 1. Bổ sung bài cho đầy đủ hơn về đúng ý này thường lên trang 1 nhanh hơn viết bài mới.")
    if o.kind == "IT_BAM":
        return (f"Từ khóa \"{o.query}\" đã ở vị trí {o.position:g}, hiện {o.impressions} lần mà chỉ {o.ctr * 100:.1f}% "
                f"người bấm. Viết lại tiêu đề và mô tả cho rõ lợi ích, đúng ý người tìm.")
    return (f"Bài đăng hơn {QUIET_DAYS} ngày mà Google chỉ cho hiện {o.impressions} lần trong 28 ngày. Viết lại cho đúng "
            f"một từ khóa người hay tìm, đầy đủ hơn, thêm liên kết từ bài khác tới bài này.")


def _keyword_for(session: Session, client_id: int, query: str) -> int | None:
    if not query:
        return None
    key = plain(query)
    kw = session.scalar(select(Keyword).where(Keyword.client_id == client_id, Keyword.keyword_plain == key))
    if kw is None:
        kw = Keyword(client_id=client_id, keyword=query[:200], keyword_plain=key, source="SEARCH_CONSOLE", status="CHOSEN")
        session.add(kw)
        session.flush()
    elif kw.status != "CHOSEN":
        kw.status = "CHOSEN"
    return kw.id


def create_update(session: Session, user: User, opp_id: int, http=None) -> ContentItem:
    """Biến một gợi ý thành bài cập nhật trong Lịch (ngày hôm nay), máy viết lại dựa trên bài cũ."""
    o = session.get(SeoOpportunity, opp_id)
    if o is None:
        raise BusinessError("NOT_FOUND", "Không thấy gợi ý này.", status=404)
    client = get_client(session, user, o.client_id)
    if o.status != "NEW":
        raise BusinessError("DONE", "Gợi ý này đã xử lý rồi.")
    if not o.wp_ref:
        raise BusinessError("NOT_ON_WEB", "Trang này không có trong danh sách bài trên web của app (có thể là trang chủ, "
                            "danh mục hoặc sản phẩm). Vào tab Bài trên web bấm Lấy lại, hoặc sửa tay trong wp-admin.")
    if session.get(WebConnection, client.id) is None:
        raise BusinessError("NO_CONNECTION", "Cần kết nối web để thay nội dung bài cũ. Vào Kết nối web để nhập.")
    kind, wp_id = o.wp_ref.split(":")
    w = session.scalar(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == kind,
                                             WebItem.wp_id == int(wp_id)))
    bad = problem(kind, w.link if w else o.page, w.content if w else "")
    if bad:
        raise BusinessError("NOT_UPDATABLE", bad)
    other = pending_update(session, client.id, o.wp_ref)
    if other is not None:
        raise BusinessError("UPDATE_PENDING", f"Bài cũ này đã có bản sửa đang chờ (bài #{other.id} \"{other.title}\"). "
                            "Mở bài đó duyệt hoặc xóa trước khi tạo bản sửa mới.")
    wp = content.wordpress_for(session, client.id, http)
    source = wp.post_text(kind, int(wp_id))
    note = advice(o) + f" Bài cũ: {o.page}"
    item = content.create_item(session, user, client.id, o.title or o.query or o.page, "WEB", today_vn().isoformat(),
                               keyword_id=_keyword_for(session, client.id, o.query), request_note=note,
                               update_ref=o.wp_ref, update_source=source[:SOURCE_CHARS])
    o.status, o.content_id = "DONE", item.id
    if client.team_on:  # vào Đội AI như bài sửa: soát chéo rồi tự đăng theo cấu hình (trần 3 bài sửa/ngày)
        from . import team
        team.adopt_update(session, client, item, advice(o))
    audit.log(session, user.id, "opportunity.update", client.id, opportunity_id=o.id, content_id=item.id)
    session.commit()
    return item


def pending_update(session: Session, client_id: int, wp_ref: str, exclude: int | None = None) -> ContentItem | None:
    """Bản sửa khác cho cùng bài cũ trên web chưa đăng xong (nháp, đã duyệt chờ đăng...)."""
    if not wp_ref:
        return None
    q = select(ContentItem).where(ContentItem.client_id == client_id, ContentItem.update_ref == wp_ref,
                                  ContentItem.status != "PUBLISHED")
    if exclude is not None:
        q = q.where(ContentItem.id != exclude)
    return session.scalars(q.order_by(ContentItem.id).limit(1)).first()


def skip(session: Session, user: User, opp_id: int) -> SeoOpportunity:
    o = session.get(SeoOpportunity, opp_id)
    if o is None:
        raise BusinessError("NOT_FOUND", "Không thấy gợi ý này.", status=404)
    get_client(session, user, o.client_id)
    o.status = "SKIPPED"
    session.commit()
    return o
