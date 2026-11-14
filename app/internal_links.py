"""Liên kết nội bộ: gợi ý link cho máy viết, kiểm tra bài nháp, và tìm bài cũ trên web chưa có link.

- candidates(): bài/trang/sản phẩm trên web gần chủ đề, gửi kèm cho máy viết để chèn 2–4 link.
- check_body(): bài web trong app có link nội bộ chưa, có link nào trỏ tới trang không có trên web không.
- overview(): mỗi bài/trang/sản phẩm trên web có bao nhiêu link nội bộ đi ra, bao nhiêu bài khác trỏ tới,
  kèm gợi ý nên nối với bài nào. "Mồ côi" là chưa bài nào trỏ tới: Google khó tìm và ít coi trọng.
"""
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import web_index
from .clients import get_client
from .models import Client, User, WebConnection, WebItem

MIN_LINKS = 2          # bài web nên có ít nhất 2 link nội bộ
PROMPT_CANDIDATES = 8  # số trang gợi ý gửi cho máy viết
_MD_LINK = re.compile(r"\[([^\]]+)\]\(((?:https?://|/)[^)\s]+)\)")


def _host(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def norm(url: str, host: str) -> str:
    """Đưa link về dạng so sánh được: 'tenmien.vn/duong-dan' (bỏ http, www, ?..., #..., dấu / cuối)."""
    url = (url or "").strip()
    if url.startswith("/") and not url.startswith("//"):
        url = f"https://{host}{url}"
    parts = urlsplit(url)
    h = (parts.hostname or "").lower()
    h = h[4:] if h.startswith("www.") else h
    return f"{h}{parts.path.rstrip('/')}".lower()


def site_host(session: Session, client: Client) -> str:
    conn = session.get(WebConnection, client.id)
    for url in ((conn.wp_url if conn else ""), client.website or ""):
        if _host(url):
            return _host(url)
    first = session.scalar(select(WebItem.link).where(WebItem.client_id == client.id, WebItem.link != "").limit(1))
    return _host(first or "")


def is_internal(url: str, host: str) -> bool:
    return bool(host) and (url.startswith("/") and not url.startswith("//") or _host(url) == host)


# ---------- Cho máy viết ----------

def candidates(session: Session, client_id: int, title: str) -> list[web_index.Match]:
    return [m for m in web_index.similar(session, client_id, title, min_score=0.1, limit=PROMPT_CANDIDATES,
                                         web_only=True) if m.link.startswith("http")]


# ---------- Kiểm tra bài trong app ----------

def body_links(body: str) -> list[tuple[str, str]]:
    return _MD_LINK.findall(body or "")


def check_body(session: Session, client: Client, body: str) -> list[tuple[str, str]]:
    host = site_host(session, client)
    if not host:
        return []
    links = [(t, u) for t, u in body_links(body) if is_internal(u, host)]
    out = []
    n = len(links)
    out.append(("ok" if n >= MIN_LINKS else "warn",
                f"{n} liên kết nội bộ" + ("" if n >= MIN_LINKS else f", nên có {MIN_LINKS}–4 link sang bài/sản phẩm liên quan")))
    known = {norm(w.link, host) for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id))}
    if known:
        bad = [u for _, u in links if norm(u, host) not in known and norm(u, host) != host]
        if bad:
            out.append(("warn", "Link không thấy trên web (kiểm tra lại, có thể máy tự bịa): " + ", ".join(bad[:3])))
    return out


# ---------- Tổng quan link trên web ----------

@dataclass
class Row:
    item: WebItem
    out: int                                  # số link nội bộ đi ra (tới trang khác trên web)
    inbound: list[WebItem] = field(default_factory=list)   # bài nào đang trỏ tới
    suggest: list[web_index.Match] = field(default_factory=list)  # nên nối với

    @property
    def orphan(self) -> bool:
        return not self.inbound


def graph(items: list[WebItem], host: str) -> list[Row]:
    """Mỗi bài: bao nhiêu link nội bộ đi ra (tới trang có trên web), bài nào trỏ tới. Không gợi ý, không đọc DB."""
    by_url = {norm(w.link, host): w for w in items if w.link}
    rows = {w.id: Row(w, 0) for w in items}
    for w in items:
        own = norm(w.link, host)
        targets = {norm(u, host) for u in (w.out_links or []) if is_internal(u, host)} - {own}
        rows[w.id].out = sum(1 for t in targets if t in by_url)
        for t in targets:
            if t in by_url:
                rows[by_url[t].id].inbound.append(w)
    return list(rows.values())


def overview(session: Session, user: User, client_id: int) -> tuple[Client, str, list[Row]]:
    client = get_client(session, user, client_id)
    host = site_host(session, client)
    items = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id)
                                 .order_by(WebItem.kind, WebItem.modified_at.desc().nulls_last(), WebItem.id)))
    out = graph(items, host)
    corpus = web_index.Corpus(session, client.id, web_only=True)  # đọc một lần cho cả trang
    for r in out:
        if r.out == 0 or r.orphan:
            r.suggest = [m for m in corpus.similar(r.item.title, min_score=0.1, limit=4)
                         if m.link != r.item.link][:3]
    # Bài viết và trang lên trước sản phẩm; trong mỗi loại, bài thiếu link lên đầu.
    order = {"post": 0, "page": 1, "product": 2}
    out.sort(key=lambda r: (order.get(r.item.kind, 3), not (r.out == 0 and r.orphan), not r.orphan, r.out))
    return client, host, out
