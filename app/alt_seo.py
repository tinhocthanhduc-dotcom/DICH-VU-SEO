"""Alt ảnh chuẩn SEO, máy tự làm (anh Tuấn chốt 08/11/2026: không cần trang, không cần duyệt).

- Lúc app đưa ảnh lên web: tên file theo chữ mô tả (vd. nap-muc-may-in-binh-tan-12.jpg thay cho KH001-thuvien12.jpg),
  alt và tiêu đề ảnh theo tên bài / từ khóa (seo_filename, featured_alt).
- Ảnh đang có trên web khách: máy AI trên Z2 (scripts/may_ai.py) hỏi việc ở cổng /ai/alt. Mỗi ngày app quét lại thư
  viện ảnh WordPress của từng khách đang phục vụ có kết nối web, đánh dấu ảnh thiếu alt hoặc alt xấu (tên file, quá
  ngắn, quá dài) và ghi lại ảnh nằm ở bài / sản phẩm nào. Máy nhìn từng ảnh rồi viết alt; app ghi thẳng lên web: alt
  của ảnh trong thư viện WordPress, tiêu đề ảnh nếu đang là tên file, và alt của thẻ <img> đang trống trong nội dung
  bài / mô tả sản phẩm. Alt đang đạt thì không đụng. Mỗi lần ghi lưu alt cũ (image_alts.applied) để hoàn tác (undo).
"""
import base64
import html
import io
import json
import re
from datetime import datetime, timedelta, timezone

from PIL import Image
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import audit
from .clients import plain
from .errors import BusinessError
from .models import Client, ContentItem, ImageAlt, Keyword, WebItem

MAX_ALT = 125           # trình đọc màn hình và Google đọc tốt nhất dưới mức này
MIN_ALT = 8
MAX_SLUG = 60
MAX_SCAN_PAGES = 50     # tối đa 50 × 100 ảnh mỗi lần quét
SCAN_HOURS = 24         # mỗi khách quét lại thư viện ảnh web một lần mỗi ngày
MAX_TRIES = 3           # AI viết hỏng / ghi lỗi quá chừng này lần thì thôi ảnh đó
STUCK_MINUTES = 20
AI_SIDE = 768           # ảnh gửi AI xem: cạnh dài tối đa

_JUNK = re.compile(r"^(img|dsc|dscn|dcim|pxl|image|images|anh|hinh|screenshot|screen shot|photo|pic|picture|untitled"
                   r"|z\d+|zalo|fb|ảnh|hình|unnamed|download|capture|cover|banner|logo)?[\s_\-.]*[\d\s_\-.]*"
                   r"(jpe?g|png|webp|gif)?$", re.I)
_EXT = re.compile(r"\.(jpe?g|png|webp|gif|avif)\b", re.I)
_SIZE = re.compile(r"-(\d+x\d+|scaled|rotated|e\d{10,})(?=\.[a-z]+$)", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_ALT = re.compile(r"""\salt\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_WPID = re.compile(r"\bwp-image-(\d+)\b")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- Tên file, alt lúc app đưa ảnh lên web ----------

def slug(text: str, limit: int = MAX_SLUG) -> str:
    """'Nạp mực máy in Bình Tân' -> 'nap-muc-may-in-binh-tan' (cắt ở ranh giới chữ)."""
    s = re.sub(r"[^a-z0-9]+", "-", plain(text or "")).strip("-")
    if len(s) > limit:
        s = s[:limit].rsplit("-", 1)[0]
    return s


def seo_filename(text: str, suffix: str | int, ext: str = "jpg", fallback: str = "anh") -> str:
    """Tên file ảnh có chữ mô tả: Google đọc cả tên file. Đuôi là mã ảnh để không trùng tên trên web."""
    return f"{slug(text) or slug(fallback) or 'anh'}-{suffix}.{ext}"


def clean_alt(text: str) -> str:
    """Một dòng, bỏ ngoặc kép / dấu đầu dòng, không chứa ký tự làm hỏng Markdown, tối đa MAX_ALT ký tự."""
    t = " ".join(str(text or "").replace("[", " ").replace("]", " ").split()).strip(" \"'“”-–•*.")
    t = re.sub(r"^(alt|hình ảnh|hình|ảnh)\s*[:：-]\s*", "", t, flags=re.I).strip(" \"'“”-–•*.")
    if len(t) > MAX_ALT:
        t = t[:MAX_ALT].rsplit(" ", 1)[0].rstrip(",;:–-")
    return t


def keyword_of(item: ContentItem) -> str:
    return item.keyword.keyword if item.keyword else ""


def with_keyword(base: str, keyword: str) -> str:
    """Thêm từ khóa chính vào cuối alt nếu chưa có và còn chỗ. Không nhồi: chỉ một lần."""
    base = clean_alt(base)
    if not keyword or plain(keyword) in plain(base):
        return base
    if not base:
        return clean_alt(keyword)
    joined = f"{base} – {keyword}"
    return joined if len(joined) <= MAX_ALT else base


def featured_alt(item: ContentItem, description: str = "") -> str:
    """Ảnh đại diện bài: tả ảnh nếu có, kèm từ khóa chính; không có mô tả thì dùng tên bài."""
    return with_keyword(description or item.title, keyword_of(item))


# ---------- Đánh giá alt đang có ----------

def problem_of(alt: str, file_name: str = "") -> str:
    """Trống là đạt. THIEU: không có alt; TEN_FILE: alt là tên file / mã máy ảnh; NGAN; DAI."""
    a = " ".join((alt or "").split())
    if not a:
        return "THIEU"
    stem = re.sub(r"\.[a-z0-9]+$", "", (file_name or "").lower())
    if _JUNK.match(a) or _EXT.search(a) or (stem and slug(a) == slug(stem)) or "_" in a:
        return "TEN_FILE"
    if len(a) < MIN_ALT or len(a.split()) < 2:
        return "NGAN"
    if len(a) > 180:
        return "DAI"
    return ""


def _title_ok(title: str, file_name: str) -> bool:
    return not problem_of(html.unescape(title or "").replace("-", " ").replace("_", " "), file_name)


def norm_url(url: str) -> str:
    """So ảnh theo đường dẫn, bỏ tên miền, cỡ thu nhỏ (-300x200), -scaled."""
    u = html.unescape(url or "").split("?")[0].split("#")[0]
    u = re.sub(r"^https?://[^/]+", "", u)
    return _SIZE.sub("", u).lower()


# ---------- Quét ảnh trên web ----------

SLOT_ORDER = {"FEATURED": 0, "GALLERY": 1, "INLINE": 2, "PARENT": 3}
KIND_ORDER = {"product": 0, "post": 1, "page": 2}


def _usage(session: Session, client_id: int) -> dict[str, list[dict]]:
    """Đường dẫn ảnh -> các bài / sản phẩm đang dùng ảnh (theo dữ liệu "Lấy bài từ web")."""
    out: dict[str, list[dict]] = {}
    for w in session.scalars(select(WebItem).where(WebItem.client_id == client_id)):
        slots = [("FEATURED", w.featured_image)] + [("GALLERY", u) for u in w.gallery or []] + \
                [("INLINE", u) for u in w.body_images or []]
        for slot, u in slots:
            if u:
                out.setdefault(norm_url(u), []).append({"kind": w.kind, "wp_id": int(w.wp_id), "title": w.title,
                                                         "slot": slot, "link": w.link})
    return out


def _sort_used(used: list[dict]) -> list[dict]:
    seen, out = set(), []
    for u in sorted(used, key=lambda x: (SLOT_ORDER.get(x["slot"], 9), KIND_ORDER.get(x["kind"], 9))):
        key = (u["kind"], u["wp_id"], u["slot"])
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out[:20]


def _media_rows(wp) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, MAX_SCAN_PAGES + 1):
        try:
            batch = wp._call("GET", "wp/v2/media", params={"media_type": "image", "per_page": 100, "page": page,
                                                           "_fields": "id,source_url,alt_text,title,post,media_details"})
        except BusinessError:
            if page == 1:
                raise
            break
        if not isinstance(batch, list):
            raise BusinessError("WEB_ERROR", "Web không trả về danh sách ảnh (wp/v2/media).")
        rows += batch
        if len(batch) < 100:
            break
    return rows


def scan(session: Session, client: Client, http=None) -> dict:
    """Đọc toàn bộ ảnh trong thư viện WordPress của khách, ghi alt hiện tại và chỗ dùng ảnh."""
    from .content import wordpress_for
    from .web_index import sync_if_stale
    sync_if_stale(session, client, http)
    wp = wordpress_for(session, client.id, http)
    client.alt_scanned_at = _now()
    try:
        media = _media_rows(wp)
    except BusinessError:
        session.commit()  # web lỗi: hẹn ngày mai quét lại, không hỏi liên tục
        raise
    usage = _usage(session, client.id)
    by_wp = {w.wp_id: w for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id,
                                                                       WebItem.kind != "product_cat"))}  # mã danh mục khác bảng bài
    have = {r.wp_media_id: r for r in session.scalars(select(ImageAlt).where(ImageAlt.client_id == client.id))}
    now, keep, counts = _now(), set(), {"tong": 0, "can_sua": 0}
    for m in media:
        mid = int(m.get("id") or 0)
        if not mid or mid in keep:
            continue
        keep.add(mid)
        src = str(m.get("source_url") or "")[:1000]
        file_name = src.rsplit("/", 1)[-1][:300]
        title = m.get("title") or {}
        title = html.unescape(str(title.get("raw") or title.get("rendered") or "") if isinstance(title, dict)
                              else str(title))[:500]
        alt = html.unescape(str(m.get("alt_text") or ""))[:500]
        used = list(usage.get(norm_url(src), []))
        parent = by_wp.get(int(m.get("post") or 0))
        if parent is not None and not any(u["wp_id"] == parent.wp_id for u in used):
            used.append({"kind": parent.kind, "wp_id": int(parent.wp_id), "title": parent.title, "slot": "PARENT",
                         "link": parent.link})
        r = have.get(mid)
        if r is None:
            r = ImageAlt(client_id=client.id, wp_media_id=mid, ai_tries=0)
            session.add(r)
        r.src, r.file_name, r.wp_title, r.alt, r.used_in = src, file_name, title, alt, _sort_used(used)
        r.problem, r.seen_at = problem_of(alt, file_name), now
        if not r.problem:
            r.status = "DA_SUA" if r.applied and r.applied.get("alt") == alt else "OK"
        elif r.status not in ("CAN_SUA", "BO_QUA"):
            r.status, r.ai_tries, r.ai_status = "CAN_SUA", 0, None  # alt bị xóa / sửa hỏng trên web sau lần trước: làm lại
        counts["tong"] += 1
        counts["can_sua"] += r.status == "CAN_SUA"
    gone = [i for i in have if i not in keep]
    if gone:
        session.execute(delete(ImageAlt).where(ImageAlt.client_id == client.id, ImageAlt.wp_media_id.in_(gone)))
    audit.log(session, None, "alt.scan", client.id, **counts)
    session.commit()
    return counts


# ---------- Lời dặn máy AI ----------

def _keywords(session: Session, client_id: int, limit: int = 12) -> list[str]:
    rows = session.scalars(select(Keyword.keyword).where(Keyword.client_id == client_id, Keyword.status == "CHOSEN")
                           .order_by(Keyword.id).limit(limit)).all()
    return list(rows)


def alt_prompt(session: Session, r: ImageAlt, file_name: str) -> str:
    c = r.client
    where = "; ".join(f"{u['title']} ({ {'FEATURED': 'ảnh đại diện', 'GALLERY': 'album', 'INLINE': 'trong bài', 'PARENT': 'tải lên cho'}.get(u['slot'], '')})"
                      for u in (r.used_in or [])[:5]) or "chưa rõ (ảnh trong thư viện, chưa thấy bài nào dùng)"
    kws = ", ".join(_keywords(session, r.client_id)) or "không có"
    brand = c.brand
    forbidden = f" Khách cấm nhắc: {brand.forbidden.strip()}." if brand and brand.forbidden.strip() else ""
    return "\n".join([
        f"Bạn viết thuộc tính alt (chữ mô tả ảnh) chuẩn SEO cho một ảnh trên website của {c.name}"
        + (f" ({c.industry})" if c.industry else "") + ".",
        f"Xem kỹ file ảnh trong thư mục hiện tại: {file_name}",
        f"Ảnh đang nằm ở: {where}.",
        f"Từ khóa khách đang nhắm: {kws}.",
        "Yêu cầu: tiếng Việt có dấu, một câu 5–15 chữ, tối đa 125 ký tự, tả đúng thứ nhìn thấy trong ảnh (máy, linh"
        " kiện, người đang làm gì, ở đâu). Nếu hợp với ảnh thì lồng tự nhiên tên sản phẩm hoặc một từ khóa ở trên,"
        " không nhồi nhiều từ khóa. Không mở đầu bằng \"Hình ảnh\" hay \"Ảnh\". Không ghi giá, không hứa thời gian."
        + forbidden,
        'Trả về đúng một dòng JSON: {"alt": "chữ mô tả ảnh"}',
    ])




# ---------- Máy trên Z2 tự làm ----------

def writer_of(client: Client) -> str:
    return (client.ai_writer or "CODEX").lower()


def _due_clients(session: Session, may: str) -> list[Client]:
    """Khách đang phục vụ, có kết nối web (ghi được), quét lần cuối quá SCAN_HOURS."""
    from .models import WebConnection
    old = _now() - timedelta(hours=SCAN_HOURS)
    rows = session.scalars(select(Client).join(WebConnection, WebConnection.client_id == Client.id)
                           .where(Client.status == "ACTIVE",
                                  (Client.alt_scanned_at.is_(None)) | (Client.alt_scanned_at < old))
                           .order_by(Client.alt_scanned_at.nulls_first(), Client.id)).all()
    return [c for c in rows if writer_of(c) == may]


def _ai_picture(session: Session, r: ImageAlt, http=None) -> str:
    from .content import wordpress_for
    data = wordpress_for(session, r.client_id, http).fetch_image(r.src)
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:
        raise BusinessError("BAD_IMAGE", "Không đọc được file ảnh trên web.")
    im = im.convert("RGB")
    im.thumbnail((AI_SIDE, AI_SIDE))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _give_up(r: ImageAlt, reason: str) -> None:
    r.ai_tries = (r.ai_tries or 0) + 1
    r.ai_status = "FAILED" if r.ai_tries >= MAX_TRIES else None
    r.ai_error, r.ai_changed_at = reason[:500], _now()


def take(session: Session, may: str, limit: int = 2, http=None) -> list[dict]:
    """Máy trên Z2 hỏi việc viết alt. Tới hạn thì quét lại web một khách (mỗi lần hỏi tối đa một khách), rồi giao
    tối đa `limit` ảnh cần sửa, ảnh đang dùng trong bài / sản phẩm trước. Mỗi việc kèm ảnh (base64) và lời dặn."""
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    due = _due_clients(session, may)
    if due:
        try:
            scan(session, due[0], http)
        except BusinessError:
            session.rollback()
    stuck = _now() - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(ImageAlt).where(ImageAlt.ai_status == "RUNNING", ImageAlt.ai_changed_at < stuck)
                    .values(ai_status=None))
    rows = session.scalars(select(ImageAlt).join(Client, Client.id == ImageAlt.client_id)
                           .where(ImageAlt.status == "CAN_SUA", ImageAlt.ai_status.is_(None), Client.status == "ACTIVE")
                           .order_by(func.jsonb_array_length(ImageAlt.used_in) == 0, ImageAlt.wp_media_id.desc())
                           .with_for_update(of=ImageAlt, skip_locked=True).limit(50)).all()
    from . import ai_gate
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for r in rows:
        if writer_of(r.client) != may or r.client_id in blocked:
            continue
        try:
            pic = _ai_picture(session, r, http)
        except BusinessError as e:
            _give_up(r, e.message)
            continue
        if not ai_gate.admit(session, r.client, "ALT", r.id):
            blocked.add(r.client_id)
            continue
        name = f"alt-{r.id}.jpg"
        out.append({"id": r.id, "loai": "ALT", "ten": f"{r.client.code} · Alt ảnh · {r.file_name}",
                    "anh_base64": pic, "ten_file": name, "lenh": alt_prompt(session, r, name)})
        r.ai_status, r.ai_changed_at = "RUNNING", func.now()
        if len(out) >= limit:
            break
    session.commit()
    return out


def _running(session: Session, row_id: int) -> ImageAlt:
    r = session.get(ImageAlt, row_id)
    if r is None or r.ai_status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Ảnh này không còn chờ máy (quét lại hoặc đã có người sửa).", status=409)
    return r


def submit(session: Session, row_id: int, answer: str, http=None) -> dict:
    """Máy gửi alt: hợp lệ thì app ghi thẳng lên web (không chờ duyệt)."""
    r = _running(session, row_id)
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    alt = ""
    if m:
        try:
            alt = clean_alt(str(json.loads(m.group(0)).get("alt", "")))
        except (ValueError, AttributeError):
            alt = ""
    if not alt or problem_of(alt, r.file_name):
        _give_up(r, "AI trả về alt không dùng được")
        session.commit()
        return {"ok": False, "ly_do": r.ai_error}
    r.suggested = alt
    from .content import wordpress_for
    try:
        _apply_one(session, wordpress_for(session, r.client_id, http), r, alt)
    except BusinessError as e:
        session.rollback()
        r = session.get(ImageAlt, row_id)
        _give_up(r, f"Không ghi được lên web: {e.message}")
        session.commit()
        return {"ok": False, "ly_do": r.ai_error}
    session.commit()
    return {"ok": True, "alt": alt}


def fail(session: Session, row_id: int, reason: str) -> None:
    r = _running(session, row_id)
    _give_up(r, reason or "máy báo lỗi")
    session.commit()


# ---------- Ghi lên web ----------

def set_inline_alt(content: str, media_id: int, src: str, new_alt: str, only_if) -> tuple[str, list[str]]:
    """Đặt alt cho các thẻ <img> của đúng ảnh này (class wp-image-<mã> hoặc cùng đường dẫn) khi only_if(alt cũ).

    Trả về nội dung mới và danh sách alt cũ đã thay."""
    want = norm_url(src)
    old: list[str] = []

    def fix(m):
        tag = m.group(0)
        wid = _WPID.search(tag)
        s = _SRC.search(tag)
        if not ((wid and int(wid.group(1)) == int(media_id)) or (s and norm_url(s.group(1)) == want)):
            return tag
        a = _ALT.search(tag)
        cur = html.unescape(a.group(2)) if a else ""
        if not only_if(cur):
            return tag
        old.append(cur)
        attr = f' alt="{html.escape(new_alt, quote=True)}"'
        return tag[:a.start()] + attr + tag[a.end():] if a else re.sub(r"^<img\b", "<img" + attr, tag, count=1,
                                                                        flags=re.I)

    return _IMG.sub(fix, content or ""), old


def _content_path(kind: str, wp_id: int) -> tuple[str, str, str]:
    """(đường REST, phương thức ghi, trường nội dung)."""
    if kind == "product":
        return f"wc/v3/products/{int(wp_id)}", "PUT", "description"
    return f"wp/v2/{'pages' if kind == 'page' else 'posts'}/{int(wp_id)}", "POST", "content"


def _read_content(wp, kind: str, wp_id: int) -> str:
    path, _, field = _content_path(kind, wp_id)
    v = wp._call("GET", path, params={"context": "edit"}).get(field)
    return (v.get("raw") or "") if isinstance(v, dict) else str(v or "")


def _write_content(wp, kind: str, wp_id: int, text: str) -> None:
    path, method, field = _content_path(kind, wp_id)
    wp._call(method, path, json={field: text})


def _apply_one(session: Session, wp, r: ImageAlt, alt: str) -> None:
    cur = wp._call("GET", f"wp/v2/media/{int(r.wp_media_id)}", params={"context": "edit"})
    old_alt = html.unescape(str(cur.get("alt_text") or ""))
    if not problem_of(old_alt, r.file_name):  # ai đó vừa sửa tay trên web, alt đã đạt: để nguyên
        r.alt, r.problem, r.status, r.ai_status = old_alt, "", "OK", None
        return
    t = cur.get("title") or {}
    old_title = str(t.get("raw") or t.get("rendered") or "") if isinstance(t, dict) else str(t)
    payload = {"alt_text": alt}
    if not _title_ok(old_title, r.file_name):
        payload["title"] = alt  # tiêu đề ảnh đang là tên file: đổi luôn cho có nghĩa
    wp._call("POST", f"wp/v2/media/{int(r.wp_media_id)}", json=payload)
    inline = []
    for u in r.used_in or []:
        if u["slot"] != "INLINE" or any(x["kind"] == u["kind"] and x["wp_id"] == u["wp_id"] for x in inline):
            continue
        try:
            text = _read_content(wp, u["kind"], u["wp_id"])
            new, olds = set_inline_alt(text, r.wp_media_id, r.src, alt, lambda a: bool(problem_of(a, r.file_name)))
            if olds:
                _write_content(wp, u["kind"], u["wp_id"], new)
                inline.append({"kind": u["kind"], "wp_id": u["wp_id"], "old": olds[0]})
        except BusinessError:
            continue  # bài không sửa được (không có quyền / đã xóa): alt trong thư viện vẫn đã ghi
    r.applied = {"alt": alt, "old_alt": old_alt, "old_title": old_title if "title" in payload else None,
                 "inline": inline, "at": _now().isoformat(), "by": writer_of(r.client)}
    r.alt, r.problem, r.status, r.ai_status, r.ai_error = alt, "", "DA_SUA", None, ""
    audit.log(session, None, "alt.apply", r.client_id, media=r.wp_media_id, old=old_alt, new=alt, inline=len(inline))


def undo(session: Session, row_id: int, http=None) -> ImageAlt:
    """Trả alt cũ cho một ảnh máy đã sửa (dùng khi cần, vd. từ shell: python -m scripts.hoan_tac_alt <mã>)."""
    r = session.get(ImageAlt, row_id)
    if r is None or r.status != "DA_SUA" or not r.applied:
        raise BusinessError("NOT_APPLIED", "Ảnh này chưa được máy ghi alt nên không có gì để hoàn tác.")
    from .content import wordpress_for
    wp = wordpress_for(session, r.client_id, http)
    a = r.applied
    payload = {"alt_text": a.get("old_alt", "")}
    if a.get("old_title") is not None:
        payload["title"] = a["old_title"]
    wp._call("POST", f"wp/v2/media/{int(r.wp_media_id)}", json=payload)
    for x in a.get("inline") or []:
        try:
            text = _read_content(wp, x["kind"], x["wp_id"])
            new, olds = set_inline_alt(text, r.wp_media_id, r.src, x.get("old", ""), lambda cur: cur == a["alt"])
            if olds:
                _write_content(wp, x["kind"], x["wp_id"], new)
        except BusinessError:
            continue
    r.alt = a.get("old_alt", "")
    r.problem = problem_of(r.alt, r.file_name)
    r.status, r.applied, r.ai_status, r.ai_tries = "BO_QUA", None, None, MAX_TRIES  # không tự sửa lại ảnh này nữa
    audit.log(session, None, "alt.undo", r.client_id, media=r.wp_media_id, back_to=r.alt)
    session.commit()
    return r
