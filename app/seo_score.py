"""Điểm SEO từng bài trên web (thang 100), để biết bài cũ nào nên sửa trước.

Chấm 6 nhóm, mỗi tiêu chí có điểm tối đa. Tiêu chí nào chưa đủ dữ liệu để chấm (web không có Yoast, chưa nối Search
Console, chưa rõ từ khóa chính...) thì bỏ khỏi thang chứ không trừ điểm; điểm cuối quy về 100.

  Nội dung 30   độ dài, số mục H2, phần hỏi đáp, danh sách/bảng
  On-page  25   tiêu đề Google, mô tả Google, từ khóa ở tiêu đề, từ khóa ở đầu bài/mục, đường dẫn gọn
  Ảnh      10   ảnh đại diện, ảnh trong bài, alt
  Link     15   link nội bộ đi ra, bài khác trỏ tới
  Google   10   hiện / vị trí / có người bấm trong 28 ngày (Search Console)
  Riêng     5   không tranh từ khóa với bài khác của mình (ăn thịt từ khóa)
  Độ mới    5   sửa trong 12 tháng

- rescore(): chấm lại mọi bài của một khách từ dữ liệu đã lưu, không gọi mạng. Gọi sau "Lấy bài từ web" và sau quét
  Search Console.
- apply_gsc(): từ số liệu Search Console (đã lấy trong opportunities.scan) ghi lượt hiện / bấm / vị trí theo trang, và
  tìm từ khóa mà 2 trang trở lên của mình cùng được Google cho hiện (ăn thịt từ khóa).
- score_draft(): chấm bài nháp trong app theo cùng thang (phần nào chỉ có khi đã lên web thì bỏ qua).
"""
import html as html_lib
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import internal_links, web_index
from .clients import plain
from .models import Client, ContentItem, Keyword, WebItem

GOOD, FAIR = 80, 50                 # từ 80 là tốt, dưới 50 là cần sửa gấp
CONFLICT_MIN_IMPR = 10              # mỗi trang phải được hiện từ 10 lần cho từ khóa đó mới tính là đang tranh
CONFLICT_MAX_POS = 50
QUERIES_KEPT = 30                   # mỗi trang giữ 30 từ khóa Google cho hiện nhiều nhất (để biết từ khóa nào đã có bài)
DUP_TITLE = web_index.DUP_SCORE     # hai bài viết giống tiêu đề từ mức này coi là trùng chủ đề

# Độ dài (chữ) đạt đủ / đạt một nửa, theo loại.
LENGTH = {"post": (1000, 600), "page": (500, 250), "product": (300, 120), "product_cat": (300, 120)}

_H = re.compile(r"<h([1-6])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_ALT = re.compile(r"""\balt\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)\b.*?</\1\s*>", re.I | re.S)
_FAQ = ("cau hoi", "hoi dap", "faq", "thac mac")


def _text(raw: str) -> str:
    return " ".join(html_lib.unescape(_TAGS.sub(" ", _SCRIPT.sub(" ", raw or ""))).split())


def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", plain(s or ""))


def has_keyword(kw: str, text: str) -> bool:
    """Từ khóa có trong đoạn chữ không: đủ mọi chữ của từ khóa (bỏ dấu), không cần đúng thứ tự.
    Từ khóa dài từ 6 chữ được thiếu 1 chữ."""
    need = _tokens(kw)
    if not need:
        return False
    have = set(_tokens(text))
    missing = sum(1 for w in need if w not in have)
    return missing == 0 or (len(need) >= 6 and missing == 1)


@dataclass
class Facts:
    """Những gì đọc được từ thân bài."""
    words: int
    h2: int
    headings: list[str]
    faq: bool
    lists: bool
    images: int
    no_alt: int
    lead: str   # khoảng 100 chữ đầu bài


def analyze(raw: str) -> Facts:
    text = _text(raw)
    heads = [(int(lv), _text(t)) for lv, t in _H.findall(raw or "")]
    imgs = _IMG_TAG.findall(raw or "")
    no_alt = 0
    for tag in imgs:
        m = _ALT.search(tag)
        if not m or not m.group(2).strip():
            no_alt += 1
    words = re.findall(r"\w+", text)
    return Facts(words=len(words), h2=sum(1 for lv, _ in heads if lv == 2),
                 headings=[t for lv, t in heads if lv in (2, 3)],
                 faq=any("?" in t or any(k in plain(t) for k in _FAQ) for lv, t in heads if lv in (2, 3)),
                 lists=bool(re.search(r"<(ul|ol|table)\b", raw or "", re.I)),
                 images=len(imgs), no_alt=no_alt, lead=" ".join(words[:100]))


def _c(group: str, name: str, got: float, top: int, note: str) -> dict:
    return {"group": group, "name": name, "got": round(got, 1), "max": top, "note": note}


def criteria(kind: str, title: str, facts: Facts, *, seo_title: str | None = None, meta: str | None = None,
             keyword: str = "", slug: str | None = None, featured: bool | None = None, out_links: int | None = None,
             inbound: int | None = None, gsc: dict | None = None, conflicts: list[str] | None = None,
             age_days: int | None = None) -> list[dict]:
    """Danh sách tiêu chí đã chấm. Tham số None = không đủ dữ liệu, bỏ tiêu chí đó."""
    out: list[dict] = []
    full, half = LENGTH.get(kind, LENGTH["post"])
    w = facts.words
    out.append(_c("Nội dung", "Độ dài", 15 if w >= full else 8 if w >= half else 3 if w >= half // 2 else 0, 15,
                  f"{w} chữ" + ("" if w >= full else f", nên từ {full} chữ")))
    need_h2 = 1 if kind == "product" else 3
    out.append(_c("Nội dung", "Chia mục (H2)", 8 if facts.h2 >= need_h2 else 4 if facts.h2 else 0, 8,
                  f"{facts.h2} mục H2" + ("" if facts.h2 >= need_h2 else f", nên từ {need_h2} mục")))
    if kind == "post":
        out.append(_c("Nội dung", "Phần hỏi đáp", 4 if facts.faq else 0, 4,
                      "Có mục câu hỏi thường gặp" if facts.faq else "Chưa có mục câu hỏi thường gặp"))
    out.append(_c("Nội dung", "Danh sách / bảng", 3 if facts.lists else 0, 3,
                  "Có gạch đầu dòng hoặc bảng" if facts.lists else "Toàn đoạn văn, nên có gạch đầu dòng hoặc bảng"))

    t = (seo_title if seo_title else title) or ""
    n = len(t)
    out.append(_c("On-page", "Tiêu đề Google", 5 if 30 <= n <= 70 else 2, 5,
                  f"{n} ký tự" + ("" if 30 <= n <= 70 else " (nên 30–70)")))
    if meta is not None:
        m = len(meta)
        out.append(_c("On-page", "Mô tả Google", 6 if 120 <= m <= 165 else 3 if m else 0, 6,
                      "Chưa có mô tả Google (Yoast)" if not m else f"{m} ký tự" + ("" if 120 <= m <= 165 else " (nên 120–165)")))
    if keyword:
        ok = has_keyword(keyword, title) or has_keyword(keyword, seo_title or "")
        out.append(_c("On-page", "Từ khóa ở tiêu đề", 6 if ok else 0, 6,
                      f"“{keyword}” " + ("có trong tiêu đề" if ok else "chưa có trong tiêu đề")))
        lead = has_keyword(keyword, facts.lead)
        head = any(has_keyword(keyword, h) for h in facts.headings)
        out.append(_c("On-page", "Từ khóa đầu bài / mục", (2 if lead else 0) + (2 if head else 0), 4,
                      ("Có ở đoạn đầu" if lead else "Chưa có ở đoạn đầu") + ", "
                      + ("có ở tiêu đề mục" if head else "chưa có ở tiêu đề mục")))
    if slug is not None:
        parts = [p for p in slug.split("-") if p]
        ok = 0 < len(parts) <= 8 and len(slug) <= 75 and not re.fullmatch(r"[\d-]*", slug) and "%" not in slug
        out.append(_c("On-page", "Đường dẫn gọn", 4 if ok else 1, 4,
                      f"/{slug[:60]}{'…' if len(slug) > 60 else ''}/" + ("" if ok else " nên ngắn, không dấu, không số lạ")))
    if conflicts is not None:
        out.append(_c("On-page", "Không tranh từ khóa", 0 if conflicts else 5, 5,
                      "Tranh với: " + "; ".join(conflicts[:3]) if conflicts else "Không tranh với bài nào của mình"))

    if featured is not None:
        out.append(_c("Ảnh", "Ảnh đại diện", 4 if featured else 0, 4, "Có" if featured else "Chưa có ảnh đại diện"))
    out.append(_c("Ảnh", "Ảnh trong bài", 3 if facts.images else 0, 3,
                  f"{facts.images} ảnh" if facts.images else "Chưa có ảnh trong bài"))
    if facts.images:
        out.append(_c("Ảnh", "Alt ảnh", 3 if not facts.no_alt else 1, 3,
                      "Đủ alt" if not facts.no_alt else f"{facts.no_alt} ảnh thiếu alt"))

    if out_links is not None and kind != "product":
        need = internal_links.MIN_LINKS
        out.append(_c("Link nội bộ", "Link đi ra", 7 if out_links >= need else 4 if out_links else 0, 7,
                      f"{out_links} link tới bài khác" + ("" if out_links >= need else f", nên từ {need}")))
    if inbound is not None:
        out.append(_c("Link nội bộ", "Bài khác trỏ tới", 8 if inbound >= 3 else 5 if inbound else 0, 8,
                      f"{inbound} bài trỏ tới" if inbound else "Mồ côi: chưa bài nào trỏ tới"))

    if gsc is not None:
        impr, clicks, pos = int(gsc.get("impr") or 0), int(gsc.get("clicks") or 0), float(gsc.get("pos") or 0)
        if not impr:
            got, note = 0, "Google gần như chưa cho hiện trong 28 ngày"
        else:
            got = 10 if pos <= 10 and clicks else 8 if pos <= 10 else 5 if pos <= 20 else 2
            note = f"Hiện {impr} lần, {clicks} lượt bấm, vị trí TB {pos:.1f}"
        out.append(_c("Google", "Hiệu quả 28 ngày", got, 10, note))

    if age_days is not None and kind != "product":
        out.append(_c("Độ mới", "Cập nhật gần đây", 5 if age_days <= 365 else 2 if age_days <= 730 else 0, 5,
                      f"Sửa lần cuối {age_days} ngày trước" if age_days > 60 else "Mới sửa"))
    return out


def total(detail: list[dict]) -> int:
    top = sum(c["max"] for c in detail)
    return round(100 * sum(c["got"] for c in detail) / top) if top else 0


def issues(detail: list[dict], limit: int = 3) -> list[dict]:
    """Tiêu chí mất nhiều điểm nhất, để biết sửa gì trước."""
    lost = [c for c in detail if c["got"] < c["max"]]
    return sorted(lost, key=lambda c: c["got"] - c["max"])[:limit]


def level(score: int | None) -> str:
    if score is None:
        return ""
    return "tot" if score >= GOOD else "kha" if score >= FAIR else "kem"


# ---------- Chấm cả web của một khách ----------

def _app_keywords(session: Session, client_id: int) -> dict[str, str]:
    """Bài app đã đăng → từ khóa đã chọn khi viết: {"post:123": "nạp mực bình tân"}."""
    out: dict[str, str] = {}
    rows = session.execute(select(ContentItem.wp_post_id, ContentItem.update_ref, Keyword.keyword)
                           .join(Keyword, Keyword.id == ContentItem.keyword_id)
                           .where(ContentItem.client_id == client_id, ContentItem.channel == "WEB"))
    for wp_id, ref, kw in rows:
        if ref:
            out[ref] = kw
        elif wp_id:
            out[f"post:{wp_id}"] = kw
    return out


def weights(groups: list[set[str]]):
    n = len(groups) + 1
    df: dict[str, int] = {}
    for ws in groups:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    return lambda w: (math.log((n + 1) / (df.get(w, 0) + 1)) + 1) ** 2


def dup_pairs(items: list[WebItem]) -> list[tuple[float, WebItem, WebItem]]:
    """Bài viết có tiêu đề gần như cùng chủ đề (cách tính giống quét trùng trước khi viết)."""
    posts = [w for w in items if w.kind == "post"]
    words = [web_index.words(w.title + " " + w.slug.replace("-", " ")) for w in posts]
    weight = weights(words)
    out = []
    for i in range(len(posts)):
        for j in range(i + 1, len(posts)):
            common = words[i] & words[j]
            if not common:
                continue
            s = sum(weight(w) for w in common) / sum(weight(w) for w in words[i] | words[j])
            if s >= DUP_TITLE:
                out.append((round(s, 2), posts[i], posts[j]))
    out.sort(key=lambda x: -x[0])
    return out


def rescore(session: Session, client: Client, now: datetime | None = None) -> int:
    """Chấm lại mọi bài/trang/sản phẩm của khách. Không gọi mạng. Trả về số bài đã chấm."""
    now = now or datetime.now(timezone.utc)
    items = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id)))
    if not items:
        return 0
    host = internal_links.site_host(session, client)
    links = {r.item.id: r for r in internal_links.graph(items, host)}
    kws = _app_keywords(session, client.id)
    has_gsc = bool(client.gsc_site and client.gsc_scanned_at)
    dups: dict[int, list[str]] = {}
    for _, a, b in dup_pairs(items):
        dups.setdefault(a.id, []).append(f"“{b.title}” (trùng chủ đề)")
        dups.setdefault(b.id, []).append(f"“{a.title}” (trùng chủ đề)")
    for w in items:
        keyword = kws.get(f"{w.kind}:{w.wp_id}") or (w.gsc or {}).get("query", "")
        conflicts = [f"“{c.get('other_title') or c.get('other')}” cùng từ khóa “{c.get('query')}”"
                     for c in (w.conflicts or [])] + dups.get(w.id, [])
        r = links[w.id]
        seo = w.seo or {}
        detail = criteria(
            w.kind, w.title, analyze(w.content),
            seo_title=seo.get("title") or None,
            meta=seo.get("description", "") if seo else None,
            keyword=keyword, slug=w.slug or None,
            featured=bool(w.featured_image),
            out_links=r.out, inbound=len(r.inbound) if w.kind == "post" else None,  # trang, sản phẩm: link nằm ở menu/danh mục
            gsc=(w.gsc or {}) if has_gsc else None,
            conflicts=conflicts if w.kind != "page" else None,
            age_days=(now - w.modified_at).days if w.modified_at else None)
        w.main_keyword, w.score_detail, w.score = keyword[:300], detail, total(detail)
    session.flush()
    return len(items)


def apply_gsc(session: Session, client: Client, rows: list[dict], page_rows: list[dict], day: str) -> None:
    """Ghi số liệu Search Console theo trang và bài tranh từ khóa. rows: theo (từ khóa, trang); page_rows: theo trang."""
    host = internal_links.site_host(session, client)
    items = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id)))
    by_url = {internal_links.norm(w.link, host): w for w in items if w.link}
    pages = {internal_links.norm(r["keys"][0], host): r for r in page_rows}
    top: dict[str, tuple[int, str]] = {}
    queries: dict[str, list[list]] = {}
    by_query: dict[str, dict[str, dict]] = {}
    for r in rows:
        query, url = r["keys"][0], internal_links.norm(r["keys"][1], host)
        imp = int(r.get("impressions", 0))
        if url in by_url and imp > top.get(url, (-1, ""))[0]:
            top[url] = (imp, query)
        if url in by_url and imp:
            queries.setdefault(url, []).append([query[:200], imp, round(float(r.get("position", 0)), 1)])
        if url in by_url and imp >= CONFLICT_MIN_IMPR and float(r.get("position", 99)) <= CONFLICT_MAX_POS:
            by_query.setdefault(query, {})[url] = r
    conflicts: dict[str, list[dict]] = {}
    for query, urls in by_query.items():
        if len(urls) < 2:
            continue
        for url, r in urls.items():
            for other, o in urls.items():
                if other != url:
                    conflicts.setdefault(url, []).append({
                        "query": query[:300], "other": by_url[other].link, "other_title": by_url[other].title[:300],
                        "impr": int(r.get("impressions", 0)), "pos": round(float(r.get("position", 0)), 1),
                        "other_pos": round(float(o.get("position", 0)), 1)})
    for url, w in by_url.items():
        p = pages.get(url)
        w.gsc = {"at": day, "impr": int(p.get("impressions", 0)) if p else 0, "clicks": int(p.get("clicks", 0)) if p else 0,
                 "pos": round(float(p.get("position", 0)), 1) if p else 0, "query": top.get(url, (0, ""))[1][:300],
                 "queries": sorted(queries.get(url, []), key=lambda q: -q[1])[:QUERIES_KEPT]}
        w.conflicts = sorted(conflicts.get(url, []), key=lambda c: -c["impr"])[:5]
    session.flush()


# ---------- Bài nháp trong app ----------

def score_draft(item: ContentItem) -> tuple[int, list[dict]] | None:
    """Điểm dự kiến của bài web trong app, cùng thang với bài trên web (bỏ phần chỉ có khi đã đăng)."""
    if item.channel != "WEB" or not item.body:
        return None
    from . import markdown
    from sqlalchemy.orm import object_session
    raw = markdown.to_html(item.body, img_src=lambda i: f"/media/{i}")
    out_links = None
    session = object_session(item)
    if session is not None:
        host = internal_links.site_host(session, item.client)
        if host:
            out_links = len({internal_links.norm(u, host) for _, u in internal_links.body_links(item.body)
                             if internal_links.is_internal(u, host)})
    detail = criteria("post", item.title, analyze(raw), meta=item.meta_description or "",
                      keyword=item.keyword.keyword if item.keyword else "", out_links=out_links)
    return total(detail), detail
