"""Ảnh trong nội dung bài web và chọn ảnh đại diện.

Ảnh chèn vào bài là một dòng riêng ![chữ mô tả](thu-vien:<mã>) trỏ tới ảnh trong Thư viện của khách (ảnh thành phẩm
đã duyệt hoặc tư liệu gốc; ảnh tải lên ở trang bài cũng vào Thư viện dạng tư liệu gốc). Máy viết có thể để dòng
[ẢNH: mô tả] ở chỗ nên có ảnh; app dùng các chỗ đó làm gợi ý vị trí. Chèn, bỏ ảnh hay đổi ảnh đại diện đều là sửa bài:
bài nhóm đã duyệt quay về Có nháp, bài đang chờ khách hoặc đã duyệt thì phải "Đưa về nháp" trước.
Lúc đăng, app tải từng ảnh lên thư viện ảnh WordPress (mỗi ảnh một lần) rồi thay bằng link ảnh trên web.
"""
import io
import re

from PIL import Image
from sqlalchemy.orm import Session

from . import markdown
from .clients import plain
from .content import EDITABLE, get_item
from .errors import BusinessError
from .models import ContentImage, ContentItem, MediaAsset, User

AUTO = "goi-y"
MAX_SIDE = 1600  # ảnh trong bài lên web: cạnh dài tối đa, đủ nét mà không nặng trang


# ---------- Vị trí chèn ----------

def _headings(lines: list[str]) -> list[tuple[int, str]]:
    return [(i, m.group(1).strip("# ")) for i, x in enumerate(lines) if (m := re.match(r"^#{1,4}\s+(.*)$", x.strip()))]


def _slots(lines: list[str]) -> list[tuple[int, str]]:
    return [(i, m.group(1).strip()) for i, x in enumerate(lines) if (m := markdown.SLOT_LINE.match(x.strip()))]


def _intro_end(lines: list[str]) -> int | None:
    """Dòng trống ngay sau đoạn mở đầu (đoạn chữ đầu tiên trước tiêu đề phụ đầu tiên)."""
    for i, x in enumerate(lines):
        t = x.strip()
        if not t:
            continue
        if re.match(r"^#{1,4}\s", t):
            return None
        j = i
        while j < len(lines) and lines[j].strip():
            j += 1
        return j
    return None


def positions(body: str) -> list[tuple[str, str]]:
    """Các chỗ chèn được: [(mã, tên hiện cho người chọn)]."""
    lines = (body or "").split("\n")
    out = [(AUTO, "Để app gợi ý chỗ hợp nhất")]
    out += [(f"o{n}", f"Chỗ máy viết gợi ý {n + 1}: {d[:70]}") for n, (_, d) in enumerate(_slots(lines))]
    out.append(("dau", "Đầu bài"))
    if _intro_end(lines) is not None:
        out.append(("mo-dau", "Sau đoạn mở đầu"))
    out += [(f"h{n}", f"Trước mục: {t[:70]}") for n, (_, t) in enumerate(_headings(lines))]
    out.append(("cuoi", "Cuối bài"))
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", plain(text or "")) if len(w) > 2}


def suggest(body: str, about: str) -> str:
    """Gợi ý chỗ chèn (không dùng AI trả phí): ưu tiên chỗ máy viết đã đánh dấu, rồi tới mục có chữ gần với mô tả ảnh."""
    lines = (body or "").split("\n")
    want = _words(about)

    def best(rows, prefix):
        scored = [(len(want & _words(t)), -n) for n, (_, t) in enumerate(rows)]
        score, neg = max(scored)
        return score, f"{prefix}{-neg}"

    slots = _slots(lines)
    if slots:
        return best(slots, "o")[1]
    heads = _headings(lines)
    if heads:
        score, key = best(heads, "h")
        if score > 0:
            return key
        if len(heads) >= 2:
            return "h1"  # đọc hết mục đầu rồi mới gặp ảnh
    return "mo-dau" if _intro_end(lines) is not None else "cuoi"


def _insert_at(body: str, key: str, line: str) -> str:
    lines = (body or "").split("\n")
    if key.startswith("o") and key[1:].isdigit():
        slots = _slots(lines)
        n = int(key[1:])
        if n >= len(slots):
            raise BusinessError("BAD_POSITION", "Chỗ gợi ý này không còn trong bài, chọn lại vị trí.")
        lines[slots[n][0]] = line  # thay đúng dòng [ẢNH: ...]
        return "\n".join(lines)
    if key == "dau":
        at = 0
    elif key == "mo-dau" and _intro_end(lines) is not None:
        at = _intro_end(lines)
    elif key.startswith("h") and key[1:].isdigit() and int(key[1:]) < len(_headings(lines)):
        at = _headings(lines)[int(key[1:])][0]
    elif key == "cuoi":
        at = len(lines)
    else:
        raise BusinessError("BAD_POSITION", "Chọn vị trí chèn ảnh.")
    lines[at:at] = ["", line, ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---------- Chèn, bỏ ảnh, chọn ảnh đại diện ----------

def _clean_alt(text: str) -> str:
    return " ".join(re.sub(r"[\[\]()]", " ", text or "").split())[:200]


def _editable(item: ContentItem) -> None:
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới sửa ảnh.")


def _changed(item: ContentItem, actor: str, action: str) -> None:
    from .images import _back_to_draft
    _back_to_draft(item, actor, action)


def _asset(session: Session, item: ContentItem, asset_id: int | None) -> MediaAsset:
    a = session.get(MediaAsset, asset_id) if asset_id else None
    if a is None or a.client_id != item.client_id or a.status != "READY" or a.kind not in ("ANH", "GOC"):
        raise BusinessError("NOT_FOUND", "Không thấy ảnh này trong Thư viện của khách (hoặc ảnh chưa duyệt / ngừng dùng).")
    return a


def _picked(session: Session, user: User, item: ContentItem, asset_id: int | None, upload: bytes | None,
            alt: str) -> MediaAsset:
    if upload:
        from .studio import save_raw
        a = save_raw(session, item.client_id, user.full_name, upload, "ảnh", _clean_alt(alt) or item.title)
        a.tags = [f"Tải lên ở bài: {item.title[:60]}"]
        session.flush()
        return a
    if not asset_id:
        raise BusinessError("NO_IMAGE", "Chọn một ảnh trong Thư viện hoặc tải ảnh lên.")
    return _asset(session, item, asset_id)


def insert(session: Session, user: User, item_id: int, asset_id: int | None = None, upload: bytes | None = None,
           alt: str = "", position: str = AUTO) -> ContentItem:
    """Chèn một ảnh vào giữa bài, có chữ mô tả (alt) để Google hiểu ảnh."""
    item = get_item(session, user, item_id)
    _editable(item)
    if item.channel != "WEB":
        raise BusinessError("NOT_WEB", "Chỉ bài web mới chèn ảnh vào giữa bài. Bài mạng xã hội dùng mục Ảnh đăng kèm.")
    if not (item.body or "").strip():
        raise BusinessError("BODY_REQUIRED", "Bài chưa có nội dung. Chờ máy viết xong rồi chèn ảnh.")
    if position != AUTO and position not in dict(positions(item.body)):
        raise BusinessError("BAD_POSITION", "Chọn vị trí chèn ảnh.")
    a = _picked(session, user, item, asset_id, upload, alt)
    alt = _clean_alt(alt) or _clean_alt(a.description or a.headline)
    if not alt:
        raise BusinessError("ALT_REQUIRED", "Cần chữ mô tả ảnh (alt), ví dụ: \"Thợ thay trục từ máy in Brother tại văn phòng\".")
    if position == AUTO:
        position = suggest(item.body, " ".join([alt, a.description, *a.tags]))
    where = dict(positions(item.body)).get(position, "")
    item.body = _insert_at(item.body, position, f"![{alt}](thu-vien:{a.id})")
    _changed(item, user.full_name, f"Chèn ảnh vào bài ({where.split(':')[0].lower()})")
    session.commit()
    return item


# ---------- Tự chèn ảnh Thư viện vào chỗ máy viết gợi ý ----------

# Chữ chung chung, có mặt ở gần như mọi mô tả: không tính khi so ảnh với chỗ gợi ý.
_COMMON = {"anh", "hinh", "minh", "hoa", "dang", "cua", "cho", "voi", "tai", "cac", "nhung", "mot", "nay", "kia",
           "duoc", "trong", "ngoai", "hien", "the", "khi", "thanh", "duc"}
_OWN_TAGS = ("Từ bài:", "Tải lên ở bài:")  # thẻ theo tên bài cũ: không nói ảnh có gì


def _key_words(text: str) -> set[str]:
    return _words(text) - _COMMON


def _asset_words(a: MediaAsset) -> set[str]:
    tags = [t for t in (a.tags or []) if not str(t).startswith(_OWN_TAGS)]
    return _key_words(" ".join([a.description or "", a.headline or "", *tags]))


# Ảnh do máy vẽ cũng lưu vào Thư viện dạng tư liệu gốc (GOC): nhận ra bằng người tạo / thẻ / tên ảnh.
AI_ACTORS = ("Codex", "Gemini")
AI_MARKS = ("AI vẽ", "Ảnh từ chat ChatGPT", "Ảnh nền Codex vẽ", "Ảnh giữa bài:")


def is_real_photo(a: MediaAsset) -> bool:
    """Ảnh chụp thật (tư liệu gốc chưa sửa), không phải ảnh ghép / AI vẽ / ảnh lấy từ chat ChatGPT."""
    if a.kind != "GOC" or a.parent_id or a.project_id:
        return False
    if (a.created_by or "").startswith(AI_ACTORS):
        return False
    text = " ".join([a.headline or "", *[str(t) for t in a.tags or []]])
    return not any(m in text for m in AI_MARKS)


def match_slot(about: str, assets: list[MediaAsset]) -> MediaAsset | None:
    """Ảnh Thư viện khớp nhất với một chỗ [ẢNH: mô tả]: phải chung ít nhất 2 chữ và khoảng 40% chữ của mô tả,
    không thì để trống cho người chọn (thà thiếu ảnh còn hơn ảnh sai nội dung). Khớp ngang nhau thì ưu tiên ảnh
    chụp thật (anh Tuấn 18/11/2026: Đội AI ưu tiên ảnh thật). Ảnh AI gắn thẻ "Không đăng" thì không chọn."""
    from .media_tagging import postable
    want = _key_words(about)
    if len(want) < 2:
        return None
    need = max(2, round(len(want) * 0.4))
    best, best_score = None, 0.0
    for a in assets:
        if not postable(a):
            continue
        hit = len(want & _asset_words(a))
        score = hit + (0.5 if is_real_photo(a) else 0)
        if hit >= need and score > best_score:
            best, best_score = a, score
    return best


def _brands(text: str) -> set[str]:
    from .image_specs import MAKERS, plain
    low = plain(text or "")
    return {m.lower() for m in MAKERS if re.search(rf"(?<![a-z0-9]){re.escape(plain(m))}(?![a-z0-9])", low)}


def fits(context: str, a: MediaAsset, body: str = "") -> bool:
    """Ảnh không nói tới hãng / model khác với bài (09/12/2026: soát chéo chê nhiều ảnh Thư viện sai hãng, sai máy,
    vd. ảnh Brother chèn vào bài HP). Ảnh nhắc hãng không có trong tiêu đề bài / chỗ gợi ý, hoặc mã model không có cả
    trong bài, thì không tự chèn. Ảnh ghi "đời cũ" / "ố vàng" chỉ dùng khi bài cũng nói vậy (anh Tuấn 12/12/2026)."""
    from .product_post import model_codes, same_model
    tags = [t for t in (a.tags or []) if not str(t).startswith(_OWN_TAGS)]
    text = " ".join([a.description or "", a.headline or "", *tags])
    if _brands(text) - _brands(context):
        return False
    from .image_jobs import OLD_WORDS
    low = text.lower()
    if any(w in low for w in OLD_WORDS) and not any(w in context.lower() for w in OLD_WORDS):
        return False  # ảnh máy đời cũ (12/12/2026): chỉ dùng khi bài nói đúng máy đời cũ
    codes = model_codes(text)
    return not codes or bool(same_model(codes, model_codes(f"{context} {body}")))


def real_photo_for(session: Session, item: ContentItem, about: str = "") -> MediaAsset | None:
    """Ảnh chụp thật trong Thư viện hợp với cả bài (ảnh đại diện bài web, ảnh bài Facebook), anh Tuấn 10/12/2026:
    "ảnh tạo ra đúng kiểu AI" nên có ảnh thật thì dùng ảnh thật trước, chỉ vẽ khi không có.
    So theo tiêu đề + từ khóa bài; không lấy ảnh nhắc hãng / model khác, ảnh "Không đăng", ảnh soát chéo đã chê,
    và ảnh đã chèn trong bài (ảnh đại diện nên khác ảnh trong bài)."""
    from .studio import raw_choices
    from .stuck_fix import banned
    about = about or item.title or ""
    if item.keyword is not None and item.keyword.keyword not in about:
        about = f"{about} {item.keyword.keyword}"
    used = {aid for aid, _ in markdown.image_refs(item.body or "")} | banned(item)
    pool = [a for a in raw_choices(session, item.client_id, limit=400)
            if a.id not in used and a.file and is_real_photo(a) and fits(about, a, item.body or "")]
    return match_slot(about, pool)


def auto_fill(session: Session, item: ContentItem) -> int:
    """Thay các dòng [ẢNH: mô tả] bằng ảnh Thư viện khớp (mỗi ảnh dùng một lần trong bài). Không lưu, không đổi bước
    duyệt: người gọi tự ghi lịch sử và commit. Trả về số ảnh đã chèn; chỗ không có ảnh khớp thì giữ nguyên."""
    if item.channel != "WEB" or not (item.body or "").strip():
        return 0
    lines = item.body.split("\n")
    slots = _slots(lines)
    if not slots:
        return 0
    from .studio import raw_choices
    from .stuck_fix import banned
    used = {aid for aid, _ in markdown.image_refs(item.body)} | banned(item)  # ảnh soát chéo đã chê: không chèn lại
    pool = [a for a in raw_choices(session, item.client_id, limit=400) if a.id not in used]
    n = 0
    for i, about in slots:
        context = f"{item.title or ''} {about}"
        a = match_slot(about, [x for x in pool if fits(context, x, item.body)])
        if a is None:
            continue
        alt = _clean_alt(a.description or a.headline) or _clean_alt(about)
        lines[i] = f"![{alt}](thu-vien:{a.id})"
        pool.remove(a)
        n += 1
    if n:
        item.body = "\n".join(lines)
    return n


def fill_now(session: Session, user: User, item_id: int) -> int:
    """Nút "Tự chèn ảnh Thư viện vào chỗ gợi ý" (vd. Thư viện vừa có thêm ảnh sau khi máy viết xong)."""
    item = get_item(session, user, item_id)
    _editable(item)
    n = auto_fill(session, item)
    if not n:
        raise BusinessError("NO_MATCH", "Chưa có ảnh nào trong Thư viện khớp với các chỗ gợi ý. Chọn ảnh tay ở dưới "
                                        "hoặc tạo phiếu Xưởng ảnh từ bài này.")
    _changed(item, user.full_name, f"Tự chèn {n} ảnh Thư viện vào chỗ gợi ý")
    session.commit()
    return n


def redraw(session: Session, user: User, item_id: int, asset_id: int) -> ContentItem:
    """Nút "Vẽ lại ảnh này" (anh Tuấn 12/12/2026, bài 151 có ảnh máy in đời cũ): dòng ảnh trong bài trở lại thành chỗ
    [ẢNH: mô tả] và nhờ máy vẽ ảnh mới theo lời dặn hiện tại. Vẽ xong ảnh mới thay đúng chỗ đó; ảnh cũ vẫn ở Thư viện."""
    from sqlalchemy import func

    from .models import ImageJob
    item = get_item(session, user, item_id)
    _editable(item)
    if item.channel != "WEB":
        raise BusinessError("NOT_WEB", "Chỉ ảnh giữa bài web mới vẽ lại ở đây.")
    lines = (item.body or "").split("\n")
    at = next((i for i, x in enumerate(lines)
               if (m := markdown.IMG_LINE.match(x.strip())) and int(m.group(2)) == asset_id), None)
    if at is None:
        raise BusinessError("NOT_FOUND", "Ảnh này không còn trong bài.")
    a = session.get(MediaAsset, asset_id)
    alt = markdown.IMG_LINE.match(lines[at].strip()).group(1)
    about = " ".join(_clean_alt(alt or (a.description if a else "") or item.title).split())[:300]
    if any(j.slot == about and j.status in ("QUEUED", "RUNNING") for j in item.image_jobs):
        raise BusinessError("ALREADY_QUEUED", "Ảnh này đang chờ vẽ lại rồi.")
    lines[at] = f"[ẢNH: {about}]"
    item.body = "\n".join(lines)
    item.image_jobs.append(ImageJob(template="GIU_NGUYEN", sizes=["NGANG"], headline=about[:200], subline="", tag="",
                                    show_phone=False, note=f"Ảnh minh họa giữa bài cho đoạn: {about}"[:300], slot=about,
                                    status="QUEUED", changed_at=func.now(), created_by=user.full_name[:120]))
    _changed(item, user.full_name, f"Nhờ vẽ lại ảnh giữa bài: {about[:80]}")
    session.commit()
    return item


def remove(session: Session, user: User, item_id: int, asset_id: int) -> ContentItem:
    item = get_item(session, user, item_id)
    _editable(item)
    lines = [x for x in (item.body or "").split("\n")
             if not ((m := markdown.IMG_LINE.match(x.strip())) and int(m.group(2)) == asset_id)]
    item.body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    _changed(item, user.full_name, "Bỏ ảnh khỏi bài")
    session.commit()
    return item


def set_featured(session: Session, user: User, item_id: int, ref: str = "", asset_id: int | None = None,
                 upload: bytes | None = None, alt: str = "") -> ContentItem:
    """Chọn ảnh đại diện: một ảnh đăng kèm (ref "anh:<mã>"), một ảnh Thư viện (asset_id), ảnh tải lên, hoặc
    ref rỗng để app tự chọn như cũ (ảnh đăng kèm cỡ ngang)."""
    item = get_item(session, user, item_id)
    _editable(item)
    if upload or asset_id:
        a = _picked(session, user, item, asset_id, upload, alt)
        ref, what = f"thu-vien:{a.id}", "ảnh Thư viện"
    elif ref.startswith("anh:") and ref[4:].isdigit():
        im = session.get(ContentImage, int(ref[4:]))
        if im is None or im.content_id != item.id:
            raise BusinessError("NOT_FOUND", "Không thấy ảnh đăng kèm này.")
        what = "ảnh đăng kèm"
    elif not ref:
        what = "app tự chọn"
    else:
        raise BusinessError("NO_IMAGE", "Chọn ảnh làm ảnh đại diện.")
    item.featured_ref = ref
    _changed(item, user.full_name, f"Đổi ảnh đại diện ({what})")
    session.commit()
    return item


def featured(session: Session, item: ContentItem) -> tuple[str, int, bool] | None:
    """Ảnh sẽ làm ảnh đại diện khi đăng: (loại "anh" | "thu-vien", mã, người chọn?). None nếu bài chưa có ảnh nào."""
    ref = item.featured_ref or ""
    if ref.startswith("thu-vien:"):
        a = session.get(MediaAsset, int(ref[9:]))
        if a is not None and a.client_id == item.client_id and a.status != "DRAFT":
            return "thu-vien", a.id, True
    if ref.startswith("anh:"):
        im = next((i for i in item.images if i.id == int(ref[4:])), None)
        if im is not None:
            return "anh", im.id, True
    if item.images:
        im = next((i for i in item.images if i.size == "NGANG"), item.images[0])
        return "anh", im.id, False
    return None


# ---------- Trang bài ----------

def panel(session: Session, item: ContentItem) -> dict:
    from .studio import raw_choices
    refs = markdown.image_refs(item.body)
    assets = {a.id: a for a in session.query(MediaAsset).filter(MediaAsset.id.in_([r[0] for r in refs]))} if refs else {}
    return {
        "positions": positions(item.body),
        "choices": raw_choices(session, item.client_id),
        "in_body": [(aid, alt, assets.get(aid)) for aid, alt in refs],
        "featured": featured(session, item),
        "slots": len(markdown.image_slots(item.body)),
    }


def body_asset_ok(session: Session, item: ContentItem, asset_id: int) -> MediaAsset | None:
    """Ảnh được xem qua link duyệt của khách: chỉ ảnh đang nằm trong bài hoặc là ảnh đại diện của bài."""
    if asset_id not in [r[0] for r in markdown.image_refs(item.body)] and item.featured_ref != f"thu-vien:{asset_id}":
        return None
    a = session.get(MediaAsset, asset_id)
    return a if a is not None and a.client_id == item.client_id else None


# ---------- Lúc đăng lên WordPress ----------

def _web_copy(rel: str) -> tuple[bytes, str, str]:
    """Bản nhẹ để đưa lên web: cạnh dài tối đa MAX_SIDE; ảnh có nền trong suốt giữ PNG, còn lại JPEG."""
    from .images import path_of
    img = Image.open(path_of(rel))
    img.load()
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    buf = io.BytesIO()
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img.convert("RGBA").save(buf, "PNG", optimize=True)
        return buf.getvalue(), "image/png", "png"
    img.convert("RGB").save(buf, "JPEG", quality=85, optimize=True, progressive=True)
    return buf.getvalue(), "image/jpeg", "jpg"


def _upload_asset(wp, item: ContentItem, a: MediaAsset, alt: str) -> dict:
    """Tên file theo alt (Google đọc cả tên file), alt trống thì lấy mô tả ảnh kèm từ khóa bài."""
    from .alt_seo import featured_alt, seo_filename
    data, ctype, ext = _web_copy(a.file)
    alt = _clean_alt(alt) or featured_alt(item, a.description)
    media = wp.upload_media(data, seo_filename(alt, a.id, ext, item.title), alt, ctype)
    a.wp_media_id = media["id"]
    a.used_count = (a.used_count or 0) + 1
    return media


def web_html(session: Session, wp, item: ContentItem) -> str:
    """HTML bài để đăng: ảnh trong bài đổi thành ảnh trên web khách, chỗ gợi ý chưa có ảnh thì bỏ."""
    alts = dict(markdown.image_refs(item.body))
    cache: dict[int, str] = {}

    def src(asset_id: int) -> str | None:
        if asset_id in cache:
            return cache[asset_id]
        a = session.get(MediaAsset, asset_id)
        if a is None or a.client_id != item.client_id or a.status == "DRAFT":
            cache[asset_id] = ""
            return None
        url = wp.media_url(a.wp_media_id) if a.wp_media_id else ""
        if not url:
            url = _upload_asset(wp, item, a, alts.get(asset_id, ""))["src"]
        cache[asset_id] = url
        return url or None

    return markdown.to_html(item.body, img_src=src)


def featured_media(session: Session, wp, item: ContentItem) -> int | None:
    """Mã ảnh đại diện trên WordPress (tải lên nếu chưa có)."""
    from .alt_seo import featured_alt, seo_filename
    pick = featured(session, item)
    if pick is None:
        return None
    kind, pid, _ = pick
    if kind == "thu-vien":
        a = session.get(MediaAsset, pid)
        if a.wp_media_id is None:
            _upload_asset(wp, item, a, featured_alt(item, a.description))
        return a.wp_media_id
    from .images import path_of
    img = next(i for i in item.images if i.id == pid)
    if img.wp_media_id is None:
        alt = featured_alt(item)  # ảnh đại diện: tên bài kèm từ khóa (chữ in trên ảnh thường là câu quảng cáo)
        img.wp_media_id = wp.upload_image(path_of(img.file).read_bytes(), seo_filename(alt, f"a{img.id}"), alt)
    return img.wp_media_id
