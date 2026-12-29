"""Bài viết, trang, sản phẩm có sẵn trên web khách và quét trùng chủ đề trước khi viết.

- sync_client(): lấy về từ WordPress (REST API). Có kết nối web thì dùng mật khẩu ứng dụng, không có thì đọc công khai
  theo địa chỉ website của khách. Lưu kèm ảnh đại diện, ảnh album sản phẩm, ảnh trong nội dung.
- similar(): so chủ đề với bài trên web và bài trong app. Chữ chung của cả ngành (nạp, mực, máy in, quận...) nặng nhẹ
  theo độ hiếm trong chính dữ liệu của khách, nên "nạp mực Brother" và "nạp mực Canon" không bị coi là trùng.
"""
import html
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .image_specs import html_lines, specs_from_product
from .models import WEB_KINDS, Client, ContentItem, User, WebConnection, WebItem
from .web_publish import WordPress, decrypt

DUP_SCORE = 0.6       # từ mức này coi là có thể trùng: không tự viết, chờ người xem
RELATED_SCORE = 0.2   # từ mức này coi là bài liên quan: gửi cho máy viết để tránh lặp ý, dẫn link
STALE_HOURS = 24      # tạo bài mới mà dữ liệu web cũ hơn chừng này thì tự lấy lại
MAX_PAGES = 60        # tối đa 60 trang × 50 bài mỗi loại

_TAGS = re.compile(r"<[^>]+>")
_IMG = re.compile(r"""<img[^>]+?src=["']([^"']+)["']""", re.I)
_HREF = re.compile(r"""<a\s[^>]*?href=["']([^"'#][^"']*)["']""", re.I)
_WORD = re.compile(r"[a-z0-9]+")
STOP = set("""tai o cho va cua voi la cac nhung mot nhu the nao gi khi de duoc co khong bi va hay hoac tu den ve
           tren duoi trong ngoai nay do thi ma nen se dang da rat qua nhat hon cung chi moi uy tin gia re tot
           nhanh chong chuyen nghiep dich vu tphcm hcm tp ho chi minh sai gon quan phuong huyen""".split())


def _text(raw) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", str(raw or ""))).split())


def _rendered(v) -> str:
    return v.get("rendered", "") if isinstance(v, dict) else str(v or "")


def _imgs(raw: str) -> list[str]:
    seen, out = set(), []
    for u in _IMG.findall(raw or ""):
        u = html.unescape(u)
        if u.startswith("http") and u not in seen:
            seen.add(u)
            out.append(u[:1000])
    return out[:40]


def _hrefs(raw: str) -> list[str]:
    seen, out = set(), []
    for u in _HREF.findall(raw or ""):
        u = html.unescape(u).strip()
        if u.startswith(("http", "/")) and u not in seen:
            seen.add(u)
            out.append(u[:500])
    return out[:200]


def _when(raw) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ---------- Lấy về từ WordPress ----------

def _wordpress(session: Session, client: Client, http=None) -> WordPress:
    conn = session.get(WebConnection, client.id)
    if conn is not None:
        return WordPress(conn.wp_url, conn.wp_user, decrypt(conn.wp_password_enc), client=http)
    site = (client.website or "").strip()
    if not site.startswith(("http://", "https://")):
        raise BusinessError("NO_WEBSITE", "Khách chưa có kết nối web hoặc địa chỉ website để lấy bài.")
    wp = WordPress(site, "", "", client=http)
    wp.headers.pop("Authorization", None)  # đọc công khai
    return wp


PER_PAGE = 50     # web khách thường ở hosting chung: 100 bài kèm nội dung + ảnh một lần dễ làm MySQL quá tải
PAGE_PAUSE = 0.3  # nghỉ giữa hai trang cho web thở


def _pages(wp: WordPress, path: str, params: dict) -> list[dict]:
    """Đọc hết các trang danh sách. Chỉ dừng êm khi web báo đã quá trang cuối (lỗi 400); web lỗi thật (500, mất kết nối
    database...) thì báo lỗi luôn, không trả về danh sách thiếu (danh sách thiếu sẽ làm app tưởng bài đã bị xóa)."""
    import time
    rows: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        if page > 1 and PAGE_PAUSE:
            time.sleep(PAGE_PAUSE)
        try:
            batch = wp._call("GET", path, params={**params, "per_page": PER_PAGE, "page": page})
        except BusinessError as e:
            if page > 1 and getattr(e, "web_status", 0) == 400:
                break  # quá trang cuối WordPress trả lỗi 400
            raise
        if not isinstance(batch, list):
            raise BusinessError("WEB_ERROR", f"Web không trả về danh sách ({path}).")
        rows += batch
        if len(batch) < PER_PAGE:
            break
    return rows


def _from_wp(kind: str, p: dict) -> dict:
    media = (p.get("_embedded") or {}).get("wp:featuredmedia") or []
    featured = media[0].get("source_url", "") if media and isinstance(media[0], dict) else ""
    content = _rendered(p.get("content"))
    return {"kind": kind, "wp_id": int(p["id"]), "title": _text(_rendered(p.get("title")))[:500] or f"#{p['id']}",
            "slug": str(p.get("slug", ""))[:300], "link": str(p.get("link", ""))[:1000],
            "excerpt": _text(_rendered(p.get("excerpt")))[:1000], "featured_image": str(featured)[:1000],
            "gallery": [], "body_images": _imgs(content), "out_links": _hrefs(content), "content": content,
            "seo": _yoast(p), "modified_at": _when(p.get("modified_gmt") or p.get("modified"))}


def _yoast(p: dict) -> dict:
    """Tiêu đề và mô tả Google do Yoast in ra. Web không cài Yoast thì {} (không chấm mục mô tả)."""
    y = p.get("yoast_head_json")
    if not isinstance(y, dict):
        return {}
    return {"title": html.unescape(str(y.get("title") or ""))[:300],
            "description": html.unescape(str(y.get("description") or ""))[:500]}


def _from_store(p: dict) -> dict:
    srcs = [str(i.get("src", ""))[:1000] for i in (p.get("images") or []) if isinstance(i, dict) and i.get("src")]
    desc = str(p.get("description") or "") + str(p.get("short_description") or "")
    return {"kind": "product", "wp_id": int(p["id"]), "title": _text(p.get("name"))[:500] or f"#{p['id']}",
            "slug": str(p.get("slug", ""))[:300], "link": str(p.get("permalink", ""))[:1000],
            "excerpt": _text(p.get("short_description") or p.get("description"))[:1000],
            "featured_image": srcs[0] if srcs else "", "gallery": srcs[1:], "body_images": _imgs(desc),
            "out_links": _hrefs(desc), "content": desc, "seo": {},
            "sku": str(p.get("sku") or "").strip()[:100],
            "categories": [_text(c.get("name"))[:120] for c in (p.get("categories") or [])
                           if isinstance(c, dict) and c.get("name")][:20],
            "specs": specs_from_product(p.get("attributes") or [], html_lines(
                f"{p.get('short_description') or ''}\n{p.get('description') or ''}")),
            "modified_at": None}


def _from_cat(c: dict) -> dict:
    """Danh mục sản phẩm WooCommerce: phần mô tả danh mục cũng là nội dung Google đọc, dễ trùng với bài viết."""
    desc = str(c.get("description") or "")
    return {"kind": "product_cat", "wp_id": int(c["id"]), "title": _text(c.get("name"))[:500] or f"#{c['id']}",
            "slug": str(c.get("slug", ""))[:300], "link": str(c.get("link", ""))[:1000],
            "excerpt": _text(desc)[:1000], "featured_image": "", "gallery": [], "body_images": _imgs(desc),
            "out_links": _hrefs(desc), "content": desc, "seo": _yoast(c), "modified_at": None}


def fetch_all(wp: WordPress) -> dict[str, list[dict]]:
    """Bài viết, trang, sản phẩm, danh mục sản phẩm đang đăng. Loại nào web không có (vd. không cài WooCommerce) thì bỏ qua."""
    out: dict[str, list[dict]] = {}
    common = {"_embed": "wp:featuredmedia", "status": "publish"}
    out["post"] = [_from_wp("post", p) for p in _pages(wp, "wp/v2/posts", common)]
    try:
        out["page"] = [_from_wp("page", p) for p in _pages(wp, "wp/v2/pages", common)]
    except BusinessError:
        pass
    try:
        out["product"] = [_from_store(p) for p in _pages(wp, "wc/store/v1/products", {})]
    except BusinessError:
        try:
            out["product"] = [_from_wp("product", p) for p in _pages(wp, "wp/v2/product", common)]
        except BusinessError:
            pass
    try:  # danh mục có sản phẩm (bỏ "Chưa phân loại")
        out["product_cat"] = [_from_cat(c) for c in _pages(wp, "wp/v2/product_cat", {"hide_empty": "true"})
                              if c.get("slug") not in ("uncategorized", "chua-phan-loai")]
    except BusinessError:
        pass
    return out


def sync_client(session: Session, user: User | None, client_id: int, http=None, client: Client | None = None) -> dict:
    """Lấy lại toàn bộ bài/trang/sản phẩm của khách. Trả về số lượng theo loại."""
    client = client or get_client(session, user, client_id)
    try:
        found = fetch_all(_wordpress(session, client, http))
    except BusinessError as e:
        client.web_synced_at, client.web_sync_error = datetime.now(timezone.utc), e.message[:500]
        session.commit()
        raise
    now = datetime.now(timezone.utc)
    for kind, rows in found.items():
        have = {w.wp_id: w for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id,
                                                                           WebItem.kind == kind))}
        keep = set()
        for r in rows:
            keep.add(r["wp_id"])
            w = have.get(r["wp_id"]) or WebItem(client_id=client.id, kind=kind, wp_id=r["wp_id"])
            for k, v in r.items():
                setattr(w, k, v)
            w.fetched_at = now
            session.add(w)
        gone = [i for i in have if i not in keep]
        if gone:
            session.execute(delete(WebItem).where(WebItem.client_id == client.id, WebItem.kind == kind,
                                                  WebItem.wp_id.in_(gone)))
    from .content import mark_live_from_web
    mark_live_from_web(session, client.id, {r["wp_id"] for r in found.get("post", [])})
    client.web_synced_at, client.web_sync_error = now, ""
    session.flush()
    from .link_suggest import refresh as refresh_links
    from .seo_score import rescore
    rescore(session, client)
    refresh_links(session, client)
    counts = {k: len(v) for k, v in found.items()}
    if user is not None:
        audit.log(session, user.id, "web.sync", client.id, **counts)
    session.commit()
    return counts


def sync_if_stale(session: Session, client: Client, http=None) -> None:
    """Trước khi quét trùng: dữ liệu web cũ quá 24 giờ thì lấy lại. Lỗi mạng thì bỏ qua, dùng dữ liệu đang có."""
    if not (session.get(WebConnection, client.id) or (client.website or "").startswith("http")):
        return
    if client.web_synced_at and client.web_synced_at > datetime.now(timezone.utc) - timedelta(hours=STALE_HOURS):
        return
    try:
        sync_client(session, None, client.id, http=http, client=client)
    except BusinessError:
        pass


def items(session: Session, user: User, client_id: int, kind: str = "") -> tuple[Client, list[WebItem]]:
    client = get_client(session, user, client_id)
    q = select(WebItem).where(WebItem.client_id == client.id)
    if kind in WEB_KINDS:
        q = q.where(WebItem.kind == kind)
    return client, list(session.scalars(q.order_by(WebItem.kind, WebItem.modified_at.desc().nulls_last(), WebItem.id)))


# ---------- Quét trùng ----------

def words(text: str) -> set[str]:
    t = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return {w for w in _WORD.findall(t) if w not in STOP}


@dataclass
class Match:
    score: float
    where: str   # "Trên web · Bài viết" hoặc "Trong app · Có nháp"
    title: str
    link: str

    @property
    def is_dup(self) -> bool:
        return self.score >= DUP_SCORE


class Corpus:
    """Bộ chữ của bài trên web (và bài trong app) đọc MỘT lần, để so nhiều tiêu đề mà không đọc lại DB mỗi lần
    (trang Liên kết nội bộ so hàng trăm bài: đọc lại mỗi dòng làm trang chạy quá 100 giây, Cloudflare báo 524)."""

    def __init__(self, session: Session, client_id: int, exclude_item_id: int | None = None, web_only: bool = False):
        from .models import CONTENT_STATUSES
        self.rows: list[tuple[set[str], str, str, str]] = []
        for w in session.scalars(select(WebItem).where(WebItem.client_id == client_id)):
            self.rows.append((words(w.title + " " + w.slug.replace("-", " ")), f"Trên web · {WEB_KINDS[w.kind]}",
                              w.title, w.link))
        if not web_only:
            q = select(ContentItem).where(ContentItem.client_id == client_id, ContentItem.status != "DROPPED")
            if exclude_item_id:
                q = q.where(ContentItem.id != exclude_item_id)
            for it in session.scalars(q):
                self.rows.append((words(it.title), f"Trong app · {CONTENT_STATUSES[it.status]}", it.title,
                                  f"/bai/{it.id}"))
        self.df: dict[str, int] = {}
        for ws, *_ in self.rows:
            for w in ws:
                self.df[w] = self.df.get(w, 0) + 1
        self.n = len(self.rows) + 1
        self.index: dict[str, list[int]] = {}
        for k, (ws, *_r) in enumerate(self.rows):
            for w in ws:
                self.index.setdefault(w, []).append(k)
        self.total = [sum(self._w(w, 0) for w in ws) for ws, *_r in self.rows]

    def _w(self, w: str, extra: int) -> float:
        # bình phương: chữ hiếm (hãng, quận) nặng hẳn; `extra` = 1 khi chữ có trong tiêu đề đang so
        return (math.log((self.n + 1) / (self.df.get(w, 0) + extra + 1)) + 1) ** 2

    def similar(self, title: str, min_score: float = RELATED_SCORE, limit: int = 5) -> list[Match]:
        """Điểm = trọng số chữ chung / trọng số hợp hai bộ chữ (như cũ), cộng dồn theo chỉ mục chữ cho nhanh."""
        mine = words(title)
        if not mine or not self.rows:
            return []
        mine_total = sum(self._w(w, 1) for w in mine)
        shared: dict[int, float] = {}
        base: dict[int, float] = {}
        for w in mine:
            wm, wb = self._w(w, 1), self._w(w, 0)
            for k in self.index.get(w, ()):
                shared[k] = shared.get(k, 0.0) + wm
                base[k] = base.get(k, 0.0) + wb
        out = []
        for k in sorted(shared):
            score = shared[k] / (self.total[k] - base[k] + mine_total)
            if score >= min_score:
                _ws, where, t, link = self.rows[k]
                out.append(Match(round(score, 2), where, t, link))
        out.sort(key=lambda m: -m.score)
        return out[:limit]


def similar(session: Session, client_id: int, title: str, exclude_item_id: int | None = None,
            min_score: float = RELATED_SCORE, limit: int = 5, web_only: bool = False) -> list[Match]:
    if not words(title):
        return []
    return Corpus(session, client_id, exclude_item_id, web_only).similar(title, min_score, limit)
