"""Tự tạo liên kết nội bộ giữa các bài viết (Đợt 4 kế hoạch nội dung).

- refresh(): không gọi mạng. Với mỗi bài đích, tìm trong các bài khác một cụm chữ đang có sẵn nói đúng chủ đề bài đích
  (từ khóa chính, từ khóa Google cho bài đích hiện, phần đầu tiêu đề) mà bài đó chưa link tới. Bài mồ côi / ít bài
  trỏ tới được ưu tiên, nên bài mới đăng tự có đề xuất 2–3 bài cũ trỏ về. Mỗi bài đích tối đa 3 đề xuất, mỗi bài nguồn
  tối đa 3 link mới. Không viết thêm chữ, chỉ biến cụm chữ có sẵn thành link.
- apply(): người duyệt tick rồi bấm (chỉ Chủ). Mỗi bài nguồn: lấy bản gốc trên web, chèn link, ghi lại; lưu đúng thẻ
  <a> đã chèn để hoàn tác.
- undo(): gỡ đúng các link app đã chèn ở một bài (giữ nguyên mọi chỗ khác, kể cả chỗ người sửa sau đó).

Lọc đề xuất vô nghĩa (anh Tuấn 10/12/2026: cụm "năm 2026" trỏ sang bài tử vi "Bính Ngọ"): chỉ đề xuất khi bài nguồn và
bài đích cùng mảng (máy in - mực / máy tính - thu mua thanh lý / camera), cụm chữ đủ cụ thể (bỏ "cách xử lý", "năm 2026",
"lấy giấy"...), cụm chữ khớp chủ đề bài đích, không dẫn sang bài chính sách / lạc ngành, không nối 2 bài cùng từ khóa
chính (đang tranh nhau, để Bài trùng xử lý), và cụm chữ là từ khóa chính của bài khác thì chỉ dẫn về bài đó.

Link do plugin web tự thêm lúc hiển thị (bài → danh mục/sản phẩm cùng mã máy) không nằm trong nội dung bài nên không
đụng tới.
"""
import html as html_lib
import re
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, content, internal_links, seo_score, web_index
from .clients import get_client
from .errors import BusinessError
from .models import Client, LinkBatch, LinkSuggestion, User, WebItem

PER_TARGET = 3          # mỗi bài đích tối đa 3 đề xuất đang chờ
PER_SOURCE = 3          # mỗi bài nguồn tối đa 3 link mới
ENOUGH_INBOUND = 3      # bài đã có từ 3 bài trỏ tới thì không cần thêm
MIN_WORDS, MAX_WORDS = 2, 8
APPLY_MAX = 30          # mỗi lần bấm tối đa 30 link

_SEG = re.compile(r"(<!--.*?-->|<[^>]*>)", re.S)
_SKIP_TAGS = {"a", "h1", "h2", "h3", "h4", "h5", "h6", "script", "style", "figcaption", "button", "code", "pre"}
_TAG = re.compile(r"<\s*(/?)\s*([a-zA-Z0-9]+)")


# Mảng chủ đề của Thành Đức (chữ đã bỏ dấu). Bài không thuộc mảng nào (tử vi, AI, chính sách...) không nhận/không cho link.
TOPICS = {
    "may_in": r"may in|muc|toner|drum|cum say|rulo|ruy bang|dau phun|ket giay|photocopy|may photo|scan|canon|brother|"
              r"epson|ricoh|xerox|kyocera|lexmark|pantum|samsung|hp|laserjet|lbp|ban in|driver|crg|cartridge",
    "may_tinh": r"may tinh|laptop|ram|o cung|ssd|card man hinh|man hinh|vga|cpu|mainboard|ups|quan net|phong net|"
                r"phong may|linh kien|thanh ly|thu mua|do dien tu|pc",
    "camera": r"camera|idmss|gdmss|dahua|kbvision|yoosee|hikvision|dau ghi|cham cong",
}
_TOPIC_RE = {k: re.compile(r"\b(?:" + v + r")\b") for k, v in TOPICS.items()}
# Chữ chung chung: cụm chữ chỉ gồm những chữ này (vd "cách xử lý", "năm 2026", "lấy giấy", "mua máy in") không làm link.
GENERIC = set("""cach xu ly khac phuc loi nam con lay giay mua ban hinh anh huong dan gi bi nao sao vi may in
               cho nen can kiem tra cac nhung mot hai ba so tai nha noi ngay gia bao re""".split())
_YEAR = re.compile(r"^(19|20)\d\d$")


def _plain(text: str) -> str:
    return " ".join(web_index._WORD.findall(_strip(text)))


def _strip(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def topics(w: WebItem) -> set[str]:
    """Mảng chủ đề của bài theo tiêu đề + từ khóa chính (không theo thân bài: bài nào cũng nhắc vài chữ lạc)."""
    t = _plain(f"{w.title} {w.main_keyword}")
    return {k for k, r in _TOPIC_RE.items() if r.search(t)}


def specific(anchor: str) -> list[str]:
    """Chữ cụ thể của cụm chữ (bỏ chữ chung chung, chữ nối, năm)."""
    return [x for x in _plain(anchor).split() if x not in GENERIC and x not in web_index.STOP and not _YEAR.match(x)]


def why_not(src: WebItem, tgt: WebItem, anchor: str, owner: dict[str, int] | None = None) -> str:
    """Vì sao không nên đề xuất link này; rỗng là được."""
    st, tt = topics(src), topics(tgt)
    if not tt:
        return "bài đích lạc ngành hoặc trang chính sách"
    if not st & tt:
        return "2 bài khác mảng"
    words = specific(anchor)
    if len(words) < 2:
        return "cụm chữ chung chung"
    about = _plain(f"{tgt.title} {tgt.main_keyword} {tgt.slug}")
    hit = [x for x in words if x in about]
    if any(any(c.isdigit() for c in x) and x not in about for x in words) or len(hit) * 5 < len(words) * 3:
        return "cụm chữ không khớp chủ đề bài đích"
    sk, tk = _plain(src.main_keyword), _plain(tgt.main_keyword)
    if sk and sk == tk:
        return "2 bài cùng từ khóa chính (đang tranh nhau)"
    own = (owner or {}).get(_plain(anchor))
    if own is not None and own != tgt.id and _plain(tgt.main_keyword) != _plain(anchor):
        return "cụm chữ là từ khóa chính của bài khác"
    return ""


def _owners(items: list[WebItem]) -> dict[str, int]:
    """Từ khóa chính → bài (bài đầu tiên có từ khóa đó)."""
    out: dict[str, int] = {}
    for w in sorted(items, key=lambda w: w.id):
        k = _plain(w.main_keyword)
        if k:
            out.setdefault(k, w.id)
    return out


@lru_cache(maxsize=2048)
def _pattern(anchor: str) -> re.Pattern:
    words = [re.escape(w) for w in anchor.split()]
    return re.compile(r"(?<![\w])" + r"\s+".join(words) + r"(?![\w])", re.I)


def find_anchor(raw: str, anchor: str) -> tuple[int, int] | None:
    """Vị trí cụm chữ trong HTML, chỉ tính chữ thường của bài: bỏ qua trong thẻ, trong link có sẵn, trong tiêu đề mục."""
    pat = _pattern(anchor)
    depth: dict[str, int] = {}
    pos = 0
    for part in _SEG.split(raw or ""):
        if part.startswith("<"):
            m = _TAG.match(part)
            if m and not part.startswith("<!--") and not part.rstrip().endswith("/>"):
                name = m.group(2).lower()
                if name in _SKIP_TAGS:
                    depth[name] = max(0, depth.get(name, 0) + (-1 if m.group(1) else 1))
        elif part and not any(depth.values()):
            hit = pat.search(part)
            if hit:
                return pos + hit.start(), pos + hit.end()
        pos += len(part)
    return None


def insert_link(raw: str, anchor: str, url: str) -> tuple[str, str] | None:
    """Biến lần xuất hiện đầu tiên của cụm chữ thành link. Trả về (HTML mới, thẻ đã chèn) hoặc None nếu không thấy."""
    at = find_anchor(raw, anchor)
    if at is None:
        return None
    text = raw[at[0]:at[1]]
    tag = f'<a href="{html_lib.escape(url, quote=True)}">{text}</a>'
    return raw[:at[0]] + tag + raw[at[1]:], tag


def _context(raw: str, anchor: str) -> str:
    text = seo_score._text(raw)
    m = _pattern(anchor).search(text)
    if not m:
        return ""
    start = max(text.rfind(".", 0, m.start()) + 1, m.start() - 110)
    end = text.find(".", m.end())
    end = min(end + 1 if end != -1 else len(text), m.end() + 110)
    return text[start:end].strip()


def anchors_for(w: WebItem) -> list[str]:
    """Cụm chữ nói đúng chủ đề bài đích, dài trước: từ khóa chính, từ khóa Google, phần đầu tiêu đề."""
    out: list[str] = []
    cands = [w.main_keyword] + [q for q, _imp, _pos in (w.gsc or {}).get("queries", [])[:5]]
    cands.append(re.split(r"[:|–\-(,?!]", w.title or "", maxsplit=1)[0])
    for a in cands:
        a = " ".join((a or "").split()).strip(" .")
        n = len(a.split())
        if MIN_WORDS <= n <= MAX_WORDS and len(web_index.words(a)) >= 2 and a.lower() not in (x.lower() for x in out):
            out.append(a)
    return sorted(out, key=lambda a: -len(a.split()))


def refresh(session: Session, client: Client) -> int:
    """Tìm đề xuất mới, bỏ đề xuất không còn đúng. Trả về số đề xuất đang chờ."""
    items = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == "post"))]
    host = internal_links.site_host(session, client)
    rows = {r.item.id: r for r in internal_links.graph(items, host)}
    links_to = {w.id: {internal_links.norm(u, host) for u in (w.out_links or []) if internal_links.is_internal(u, host)}
                for w in items}
    by_id = {w.id: w for w in items}
    plain = {w.id: " ".join((w.content or "").lower().split()) for w in items}
    have = list(session.scalars(select(LinkSuggestion).where(LinkSuggestion.client_id == client.id)))
    taken = {(s.source_id, s.target_id) for s in have}  # bỏ qua / hoàn tác rồi thì không đề xuất lại
    owner = _owners(items)
    per_target: dict[int, int] = {}
    per_source: dict[int, int] = {}
    for s in have:
        if s.status != "NEW":
            continue
        src, tgt = by_id.get(s.source_id), by_id.get(s.target_id)
        if (src is None or tgt is None or internal_links.norm(tgt.link, host) in links_to[src.id]
                or find_anchor(src.content, s.anchor) is None or why_not(src, tgt, s.anchor, owner)):
            session.delete(s)  # đã có link (người tự chèn), bài đã đổi chữ, hoặc đề xuất vô nghĩa (lọc 10/12/2026)
            taken.discard((s.source_id, s.target_id))
            continue
        per_target[tgt.id] = per_target.get(tgt.id, 0) + 1
        per_source[src.id] = per_source.get(src.id, 0) + 1

    targets = sorted(items, key=lambda w: (len(rows[w.id].inbound), w.score if w.score is not None else 100, w.id))
    for t in targets:
        if len(rows[t.id].inbound) >= ENOUGH_INBOUND:
            break
        anchors = anchors_for(t)
        if not anchors or not topics(t):
            continue
        t_url = internal_links.norm(t.link, host)
        for src in sorted(items, key=lambda w: (rows[w.id].out, w.id)):
            if per_target.get(t.id, 0) >= PER_TARGET:
                break
            if (src.id == t.id or per_source.get(src.id, 0) >= PER_SOURCE or (src.id, t.id) in taken
                    or t_url in links_to[src.id]):
                continue
            for a in anchors:
                if why_not(src, t, a, owner):
                    continue
                # lọc nhanh bằng chữ thường trước, chỉ dò HTML khi bài có cụm chữ (hàng trăm bài × bài làm chậm trang)
                if " ".join(a.lower().split()) in plain[src.id] and find_anchor(src.content, a) is not None:
                    session.add(LinkSuggestion(client_id=client.id, source_id=src.id, target_id=t.id, anchor=a,
                                               context=_context(src.content, a)[:500], target_link=t.link))
                    taken.add((src.id, t.id))
                    per_target[t.id] = per_target.get(t.id, 0) + 1
                    per_source[src.id] = per_source.get(src.id, 0) + 1
                    break
    session.flush()
    return sum(per_target.values())


def highlight(s: LinkSuggestion) -> str:
    """Câu ngữ cảnh (đã thoát HTML) với cụm chữ sẽ thành link được tô đậm."""
    ctx = s.context or s.anchor
    m = _pattern(s.anchor).search(ctx)
    if not m:
        return html_lib.escape(ctx)
    return (html_lib.escape(ctx[:m.start()]) + '<b class="anchor">' + html_lib.escape(m.group(0)) + "</b>"
            + html_lib.escape(ctx[m.end():]))


def pending(session: Session, client_id: int) -> list[LinkSuggestion]:
    return list(session.scalars(select(LinkSuggestion).where(LinkSuggestion.client_id == client_id,
                                                             LinkSuggestion.status == "NEW")
                                .order_by(LinkSuggestion.target_id, LinkSuggestion.id)))


def batches(session: Session, client_id: int, limit: int = 20) -> list[LinkBatch]:
    return list(session.scalars(select(LinkBatch).where(LinkBatch.client_id == client_id)
                                .order_by(LinkBatch.id.desc()).limit(limit)))


def _owner(user: User) -> None:
    """Chèn / hoàn tác link nội bộ: Chủ hoặc Người duyệt (app/permissions.py)."""
    if not user.can_review:
        raise BusinessError("FORBIDDEN", "Chỉ Chủ hoặc Người duyệt mới duyệt chèn link lên web.", status=403)


def skip(session: Session, user: User, client_id: int, ids: list[int]) -> int:
    get_client(session, user, client_id)
    n = 0
    for s in session.scalars(select(LinkSuggestion).where(LinkSuggestion.client_id == client_id,
                                                          LinkSuggestion.id.in_(ids), LinkSuggestion.status == "NEW")):
        s.status = "SKIPPED"
        n += 1
    session.commit()
    return n


def apply(session: Session, user: User, client_id: int, ids: list[int], http=None) -> tuple[int, int]:
    """Chèn các link đã tick lên web. Trả về (số link đã chèn, số link không chèn được vì bài đã đổi chữ)."""
    client = get_client(session, user, client_id)
    _owner(user)
    chosen = list(session.scalars(select(LinkSuggestion).where(
        LinkSuggestion.client_id == client.id, LinkSuggestion.id.in_(ids[:APPLY_MAX]), LinkSuggestion.status == "NEW")))
    if not chosen:
        raise BusinessError("NONE_SELECTED", "Chưa tick đề xuất nào.")
    wp = content.wordpress_for(session, client.id, http)
    groups: dict[int, list[LinkSuggestion]] = {}
    for s in chosen:
        groups.setdefault(s.source_id, []).append(s)
    done = missed = 0
    for source_id, sugs in groups.items():
        src = session.get(WebItem, source_id)
        raw = wp.post_raw(src.kind, src.wp_id)["content"]
        new_raw, inserted = raw, []
        for s in sugs:
            got = insert_link(new_raw, s.anchor, s.target_link)
            if got is None:
                s.status = "SKIPPED"
                missed += 1
                continue
            new_raw, tag = got
            s.inserted = tag
            inserted.append(s)
        if not inserted:
            continue
        wp.update_body(src.kind, src.wp_id, new_raw)
        batch = LinkBatch(client_id=client.id, source_ref=f"{src.kind}:{src.wp_id}", source_title=src.title[:500],
                          source_link=src.link[:1000], applied_by=user.full_name)
        session.add(batch)
        session.flush()
        for s in inserted:
            s.status, s.batch_id = "APPLIED", batch.id
            src.out_links = list(src.out_links or []) + [s.target_link]
        src.content = new_raw
        done += len(inserted)
        session.commit()  # mỗi bài ghi xong lưu ngay: bài sau lỗi mạng thì bài trước vẫn ghi nhận đúng
    if done:
        seo_score.rescore(session, client)
    audit.log(session, user.id, "links.apply", client.id, applied=done, missed=missed)
    session.commit()
    return done, missed


def undo(session: Session, user: User, batch_id: int, http=None) -> int:
    """Gỡ đúng các link app đã chèn trong một lần (giữ chữ, bỏ thẻ <a>)."""
    batch = session.get(LinkBatch, batch_id)
    if batch is None:
        raise BusinessError("NOT_FOUND", "Không thấy lần chèn link này.", status=404)
    client = get_client(session, user, batch.client_id)
    _owner(user)
    if batch.undone_at:
        raise BusinessError("ALREADY_UNDONE", "Lần chèn này đã hoàn tác rồi.")
    kind, wp_id = batch.source_ref.split(":")
    wp = content.wordpress_for(session, client.id, http)
    raw = wp.post_raw(kind, int(wp_id))["content"]
    n = 0
    for s in batch.links:
        if s.inserted and s.inserted in raw:
            text = re.sub(r"<[^>]+>", "", s.inserted)
            raw = raw.replace(s.inserted, text, 1)
            n += 1
        s.status = "UNDONE"
    if n:
        wp.update_body(kind, int(wp_id), raw)
    batch.undone_at = datetime.now(timezone.utc)
    src = session.scalar(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == kind,
                                               WebItem.wp_id == int(wp_id)))
    if src is not None:
        gone = {s.target_link for s in batch.links}
        src.out_links = [u for u in (src.out_links or []) if u not in gone]
        src.content = raw
        seo_score.rescore(session, client)
    audit.log(session, user.id, "links.undo", client.id, batch_id=batch.id, removed=n)
    session.commit()
    return n
