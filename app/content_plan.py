"""Kế hoạch nội dung không trùng bài cũ (Đợt 2): biết từ khóa nào web đã có bài, chủ đề nào còn trống.

- Coverage: một từ khóa đã có bài chưa. "Trên web" khi Google đang cho một trang của mình hiện cho đúng từ khóa đó
  (số liệu Search Console đã lưu), hoặc tiêu đề bài trên web giống từ 60% (cùng cách quét trùng). "Trong app" khi đã có
  bài chưa đăng giống chủ đề. Từ khóa đã có bài trên web thì nên SỬA bài cũ cho tốt hơn chứ không viết bài mới
  (viết thêm là hai bài tự tranh nhau một từ khóa).
- Topics: xếp bài trên web vào bảng dịch vụ × khu vực để thấy ô còn trống. Dịch vụ lấy từ hồ sơ thương hiệu (mỗi dòng
  một dịch vụ), khu vực lấy từ danh sách khu vực (khu vực đứng đầu được ưu tiên).
- update_candidates(): bài cũ nên sửa tuần này (bài đang giữ từ khóa đã chọn, rồi bài điểm thấp ở khu vực ưu tiên).
- create_update_from_web(): tạo bài cập nhật trong Lịch từ bài đã lưu, không cần gọi web. Vẫn qua duyệt như mọi bài;
  duyệt xong thay nội dung bài cũ, giữ đường dẫn.
"""
import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import content, seo_score, web_index
from .clients import plain
from .models import Client, ContentItem, Keyword, User, WebConnection, WebItem

UPDATABLE = ("post", "page")    # thay được nội dung qua WordPress
UPDATE_GAP_DAYS = 90            # bài vừa sửa trong 90 ngày thì chưa đề xuất sửa lại
SOURCE_CHARS = 8000
OTHER = "Khác"


# ---------- Dịch vụ × khu vực ----------

def _tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", plain(s or "")) if w not in web_index.STOP]


@dataclass
class Topics:
    services: list[tuple[str, list[str]]]   # (tên dịch vụ, chữ riêng để nhận ra)
    areas: list[str]

    @classmethod
    def of(cls, client: Client) -> "Topics":
        brand = client.brand
        names = []
        for line in (brand.services if brand else "").splitlines():
            name = re.split(r"[:(\-–,.;]", line.strip(" -•*\t"), maxsplit=1)[0].strip()
            if name and name not in names:
                names.append(name[:60])
        # Chữ có ở nhiều dịch vụ (vd. "máy", "in") không dùng để phân biệt: lấy chữ riêng đầu tiên của mỗi dịch vụ.
        toks = {n: _tokens(n) for n in names}
        common = {w for w in {w for t in toks.values() for w in t}
                  if sum(1 for t in toks.values() if w in t) > max(1, len(names) // 2)}
        services = []
        for n in names:
            own = [w for w in toks[n] if w not in common] or toks[n]
            if own:
                services.append((n, own[:1]))
        return cls(services, list(brand.areas or []) if brand else [])

    def service_of(self, text: str) -> str:
        toks = set(_tokens(text))
        for name, core in self.services:
            if all(w in toks for w in core):
                return name
        return OTHER

    def area_of(self, text: str) -> str:
        t = plain(text)
        for a in self.areas:
            if plain(a) and plain(a) in t:
                return a
        return ""

    def area_rank(self, area: str) -> int:
        return self.areas.index(area) if area in self.areas else len(self.areas)


def _label(w: WebItem) -> str:
    return f"{w.title} {w.slug.replace('-', ' ')}"


def matrix(topics: Topics, items: list[WebItem]) -> dict[tuple[str, str], list[WebItem]]:
    """Bài viết trên web theo ô (dịch vụ, khu vực). Khu vực "" là bài chung, không nhắm quận nào."""
    out: dict[tuple[str, str], list[WebItem]] = {}
    for w in items:
        if w.kind == "post":
            out.setdefault((topics.service_of(_label(w)), topics.area_of(_label(w))), []).append(w)
    return out


# ---------- Từ khóa đã có bài chưa ----------

@dataclass
class Cover:
    where: str = ""            # "WEB", "APP" hoặc "" (chưa có bài)
    web: WebItem | None = None
    app: ContentItem | None = None
    how: str = ""

    @property
    def action(self) -> str:
        if self.where == "WEB":
            return "Sửa bài cũ" if self.web and self.web.kind in UPDATABLE else "Đã có trang"
        return "Đã có trong lịch" if self.where == "APP" else "Viết mới"


class Coverage:
    def __init__(self, session: Session, client: Client):
        self.web = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id)))
        self.app = list(session.scalars(select(ContentItem).where(
            ContentItem.client_id == client.id, ContentItem.channel == "WEB", ContentItem.status.notin_(("PUBLISHED", "DROPPED")),
            ContentItem.update_ref == "")))
        self.by_query: dict[str, tuple[float, WebItem]] = {}
        for w in self.web:
            for q, _imp, pos in (w.gsc or {}).get("queries", []):
                key = plain(q)
                if key not in self.by_query or pos < self.by_query[key][0]:
                    self.by_query[key] = (pos, w)
        self._web_words = [web_index.words(_label(w)) for w in self.web]
        self._app_words = [web_index.words(i.title) for i in self.app]
        self._weight = seo_score.weights(self._web_words + self._app_words)

    def _best(self, mine: set[str], groups: list[set[str]]) -> tuple[float, int]:
        best, at = 0.0, -1
        for i, ws in enumerate(groups):
            common = ws & mine
            if not common:
                continue
            s = sum(self._weight(w) for w in common) / sum(self._weight(w) for w in ws | mine)
            if s > best:
                best, at = s, i
        return best, at

    def match(self, text: str) -> Cover:
        hit = self.by_query.get(plain(text))
        if hit:
            return Cover("WEB", web=hit[1], how=f"Google đang cho bài này hiện với đúng từ khóa (vị trí {hit[0]:g})")
        for w in self.web:  # tiêu đề bài đã chứa đủ chữ của từ khóa
            if seo_score.has_keyword(text, _label(w)):
                return Cover("WEB", web=w, how="Tiêu đề bài đã có đủ từ khóa")
        for it in self.app:
            if seo_score.has_keyword(text, it.title):
                return Cover("APP", app=it, how="Tiêu đề bài đã có đủ từ khóa")
        mine = web_index.words(text)
        if not mine:
            return Cover()
        s, i = self._best(mine, self._web_words)
        if s >= web_index.DUP_SCORE:
            return Cover("WEB", web=self.web[i], how=f"Trùng chủ đề {round(s * 100)}%")
        s, i = self._best(mine, self._app_words)
        if s >= web_index.DUP_SCORE:
            return Cover("APP", app=self.app[i], how=f"Trùng chủ đề {round(s * 100)}%")
        return Cover()


# ---------- Bài cũ nên sửa ----------

@dataclass
class UpdateCandidate:
    web: WebItem
    keyword: Keyword | None = None
    reason: str = ""


def _recently_updated(session: Session, client_id: int, today: date) -> set[str]:
    """Bài cũ đang có bài cập nhật chưa xong, hoặc vừa sửa trong 90 ngày."""
    since = datetime.combine(today - timedelta(days=UPDATE_GAP_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    rows = session.execute(select(ContentItem.update_ref, ContentItem.status, ContentItem.created_at).where(
        ContentItem.client_id == client_id, ContentItem.update_ref != ""))
    return {ref for ref, status, created in rows if status != "PUBLISHED" or created >= since}


def _guard(w: WebItem) -> str:
    from .update_guard import problem
    return problem(w.kind, w.link, w.content)


def update_candidates(session: Session, client: Client, cov: Coverage, keywords: list[Keyword],
                      today: date) -> list[UpdateCandidate]:
    """Thứ tự: bài đang giữ từ khóa đã chọn (ý mua trước, điểm thấp trước), rồi bài điểm dưới 50 ở khu vực ưu tiên."""
    busy = _recently_updated(session, client.id, today)
    topics = Topics.of(client)
    out: list[UpdateCandidate] = []
    seen: set[str] = set(busy)
    held = []
    for kw in keywords:
        c = cov.match(kw.keyword)
        if c.where == "WEB" and c.web.kind == "post" and not _guard(c.web):
            held.append((intent(kw.keyword), c.web.score if c.web.score is not None else 100, kw.id, c.web, kw, c.how))
    for _i, _score, _kid, w, kw, how in sorted(held, key=lambda x: x[:3]):
        ref = f"{w.kind}:{w.wp_id}"
        if ref not in seen:
            seen.add(ref)
            out.append(UpdateCandidate(w, kw, f"Từ khóa “{kw.keyword}” đã có bài này ({how.lower()})"))
    weak = [w for w in cov.web if w.kind == "post" and w.score is not None and w.score < seo_score.FAIR]
    weak.sort(key=lambda w: (topics.area_rank(topics.area_of(_label(w))), w.score, w.id))
    for w in weak:
        ref = f"{w.kind}:{w.wp_id}"
        if ref not in seen:
            seen.add(ref)
            out.append(UpdateCandidate(w, None, f"Điểm SEO {w.score}/100"))
    return out


def _source(raw: str) -> str:
    raw = re.sub(r"(?i)<\s*(br|/p|/h[1-6]|/li)\s*/?>", "\n", raw or "")
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def update_note(w: WebItem, reason: str = "") -> str:
    fixes = "; ".join(f"{c['name']}: {c['note']}" for c in seo_score.issues(w.score_detail or [], limit=6))
    parts = [f"Chuẩn SEO bài cũ (điểm hiện tại {w.score}/100)." if w.score is not None else "Chuẩn SEO bài cũ."]
    if reason:
        parts.append(reason + ".")
    if fixes:
        parts.append("Cần sửa: " + fixes + ".")
    parts.append("Giữ ý chính và thông tin đúng của bài cũ, viết đầy đủ hơn, giữ đường dẫn. Bài cũ: " + w.link)
    return " ".join(parts)


def create_update_from_web(session: Session, user: User, client: Client, w: WebItem, keyword_id: int | None = None,
                           reason: str = "", planned: date | None = None) -> ContentItem:
    """Bài cập nhật trong Lịch cho một bài cũ trên web, dựa trên nội dung đã lấy về (không gọi web)."""
    from .errors import BusinessError
    from .update_guard import problem
    bad = problem(w.kind, w.link, w.content)
    if bad:
        raise BusinessError("NOT_UPDATABLE", bad)
    if session.get(WebConnection, client.id) is None:
        raise BusinessError("NO_CONNECTION", "Cần kết nối web để thay nội dung bài cũ. Vào Kết nối web để nhập.")
    return content.create_item(session, user, client.id, w.title, "WEB", planned.isoformat() if planned else "",
                               keyword_id=keyword_id, request_note=update_note(w, reason),
                               update_ref=f"{w.kind}:{w.wp_id}", update_source=_source(w.content)[:SOURCE_CHARS])


def _by_link(session: Session, client_id: int, key: str) -> WebItem | None:
    return next((w for w in session.scalars(select(WebItem).where(WebItem.client_id == client_id))
                 if w.link.split("#")[0].split("?")[0].rstrip("/").lower() == key), None)


def create_update_from_url(session: Session, user: User, client: Client, url: str, http=None) -> ContentItem:
    """Dán link một trang có sẵn trên web (bài viết, trang, danh mục sản phẩm): app tạo bài cập nhật trỏ vào trang đó,
    lấy tên theo trang và cho máy viết dựa trên nội dung cũ. Trang đã có bài cập nhật đang làm thì mở bài đó."""
    from .errors import BusinessError
    url = (url or "").strip()
    key = url.split("#")[0].split("?")[0].rstrip("/").lower()
    if not key.startswith("http"):
        raise BusinessError("BAD_URL", "Dán đầy đủ link trang trên web, vd https://thanhduc.vn/may-a3-cu/.")
    w = _by_link(session, client.id, key)
    if w is None:  # trang mới đăng hoặc chưa lấy về: lấy lại danh sách từ web một lần
        web_index.sync_client(session, user, client.id, http=http, client=client)
        w = _by_link(session, client.id, key)
    if w is None:
        raise BusinessError("NOT_ON_WEB", "Không thấy trang này trong Bài trên web (đã lấy lại từ web). Kiểm tra link "
                            "đúng trang đang đăng; trang lọc, trang tìm kiếm thì không thay được.")
    ref = f"{w.kind}:{w.wp_id}"
    busy = session.scalar(select(ContentItem).where(ContentItem.client_id == client.id, ContentItem.update_ref == ref,
                                                    ContentItem.status != "PUBLISHED").order_by(ContentItem.id.desc()))
    if busy is not None:
        return busy
    item = create_update_from_web(session, user, client, w, None, "Anh dán link trang để viết lại")
    title = re.sub(r"\s+[–|-]\s+(Tin Học )?Thành Đức.*$", "", item.title, flags=re.I)[:300]
    if title and title != item.title:
        item.title = title
        session.commit()
    return item


# ---------- Ý định tìm kiếm (anh Tuấn 11/12/2026: ưu tiên từ khóa có ý mua) ----------

# Lượt bấm chủ yếu đến từ khách tìm driver, lỗi máy in: đọc xong đi, ít ra đơn. Từ khóa có ý mua (giá, mua/bán, máy cũ,
# nạp mực, sửa tận nơi...) xếp viết trước; từ khóa hỏi cách làm, driver, mã lỗi xếp sau cùng.
BUY_WORDS = ("gia", "mua", "ban", "cu", "thanh ly", "nap muc", "do muc", "bom muc", "sua", "bao tri", "thay",
             "dich vu", "cho thue", "thue may", "hop muc", "muc in", "linh kien", "drum", "tan noi", "gan day",
             "uy tin", "re", "chinh hang", "bao gia", "dai ly", "cua hang", "o dau")
# Chữ chắc chắn là tìm hiểu (thắng cả chữ ý mua: "tải driver máy in cũ" vẫn là tìm driver).
HOW_WORDS = ("driver", "download", "tai driver", "cai dat", "cai driver", "reset", "la gi", "cach", "huong dan",
             "tai sao", "vi sao", "nguyen nhan")
# Chữ tìm hiểu yếu: thua chữ ý mua ("sửa lỗi máy in" là muốn thuê sửa).
INFO_WORDS = ("loi", "bao loi", "ma loi", "error", "khong nhan", "khong in", "ket giay")
BUY, MIXED, INFO = 0, 1, 2
INTENT_LABEL = {BUY: "Ý mua", MIXED: "", INFO: "Tìm hiểu"}


def _has(k: str, words: tuple[str, ...]) -> bool:
    return any(f" {w} " in k for w in words)


def intent(keyword: str) -> int:
    """0 = có ý mua, 2 = tìm hiểu (driver, lỗi, cách làm), 1 = chưa rõ."""
    k = " " + " ".join(re.findall(r"[a-z0-9]+", plain(keyword or ""))) + " "
    if _has(k, HOW_WORDS):
        return INFO
    if _has(k, BUY_WORDS):
        return BUY
    return INFO if _has(k, INFO_WORDS) else MIXED


# ---------- Tổng quan kế hoạch ----------

@dataclass
class Plan:
    topics: Topics
    cells: dict[tuple[str, str], list[WebItem]]
    new: list[tuple[Keyword, str, str]] = field(default_factory=list)          # (từ khóa, dịch vụ, khu vực)
    updates: list[UpdateCandidate] = field(default_factory=list)
    in_app: list[tuple[Keyword, Cover]] = field(default_factory=list)
    has_page: list[tuple[Keyword, Cover]] = field(default_factory=list)


def chosen_unused(session: Session, client: Client) -> list[Keyword]:
    used = select(ContentItem.keyword_id).where(ContentItem.client_id == client.id, ContentItem.keyword_id.is_not(None))
    return list(session.scalars(select(Keyword).where(Keyword.client_id == client.id, Keyword.status == "CHOSEN",
                                                      Keyword.id.not_in(used)).order_by(Keyword.id)))


def build(session: Session, client: Client, today: date) -> Plan:
    """Từ khóa Đã chọn chia 3 phần: viết mới (ý mua trước, rồi khu vực ưu tiên, rồi ô trống), sửa bài cũ, đã có trong
    lịch."""
    topics = Topics.of(client)
    cov = Coverage(session, client)
    plan = Plan(topics, matrix(topics, cov.web))
    keywords = chosen_unused(session, client)
    fresh = []
    for kw in keywords:
        c = cov.match(kw.keyword)
        if c.where == "APP":
            plan.in_app.append((kw, c))
        elif c.where == "WEB" and c.web.kind not in UPDATABLE:
            plan.has_page.append((kw, c))
        elif c.where == "":
            svc = topics.service_of(kw.keyword)
            area = kw.area or topics.area_of(kw.keyword)
            fresh.append((intent(kw.keyword), topics.area_rank(area), len(plan.cells.get((svc, area), [])), kw.id,
                          kw, svc, area))
    plan.new = [(kw, svc, area) for *_k, kw, svc, area in sorted(fresh, key=lambda x: x[:4])]
    plan.updates = update_candidates(session, client, cov, keywords, today)
    return plan


def updates_per_week(weekly_posts: int) -> int:
    """Trong số bài mỗi tuần, bao nhiêu bài là sửa bài cũ: 2–4 bài thì 1, từ 5 bài thì 2."""
    return 0 if weekly_posts < 2 else 1 if weekly_posts < 5 else 2
