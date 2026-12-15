"""Bài viết thường (type=normal) trên Zalo OA từ Lịch nội dung (việc #9, anh Tuấn chốt 15/12/2026).

Kênh nội dung Zalo OA (bài viết, video, broadcast) đặt ở app Marketing, dùng chung kết nối OA của app/video_zalo.py
(PR #201): cùng client, token, khóa chống trùng, thử lại 3 lần. App quản lý chỉ giữ ZNS và tin cá nhân.

Luồng:
  1. Soạn: bài kênh "Zalo OA" trong Lịch, thường soạn từ bài web đã có (draft_from_web): rút gọn, ảnh bìa, link về web.
  2. Anh (Chủ / Người duyệt) bấm duyệt từng bài. CHỈ người bấm duyệt mới cho đăng: lúc người duyệt bấm, app ghi dấu
     "zalo:duyet:<bộ xuất bản>"; máy tự duyệt (Đội AI, chiến dịch) không có dấu này nên bài không tự lên OA.
  3. Đăng: article/create type=normal → article/verify tới khi có id → getdetail lấy link_view → ghi "Đã đăng ở đâu".
     Có ngày dự kiến thì đăng lúc giờ đăng (giống Facebook) ngày đó, quá 2 ngày thì không tự đăng; Zalo chưa xử lý xong
     thì lượt mỗi giờ đi tiếp.
  4. Không ghi giá trong bài Zalo OA: bài có giá / chỗ trống [điền giá] bị chặn ngay lúc duyệt và lúc đăng.
Trang "Bài viết OA": đọc danh sách bài trên OA (article/getslice), ẩn / hiện bài (getdetail rồi article/update).
Bản thử (staging) không đăng, không ẩn / hiện.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PIL import Image
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit, bundles, facebook, markdown, permissions, publications
from . import video_zalo as vzl
from .autopublish_policy import _PRICE, _PRICE_GAP
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .images import path_of
from .models import Action, ContentEvent, ContentItem, SyncState, User, WebItem, ZaloOaArticle

KIND = "ZALO_ARTICLE"
OK_KIND = "ZALO_DUYET"
UPDATE_URL = f"{vzl.OPEN}/article/update"
LIST_URL = f"{vzl.OPEN}/article/getslice"
AUTO_TRIES = vzl.AUTO_TRIES
PER_RUN = 3
WATCH_DAYS = 3
LATE_DAYS = 2              # ngày dự kiến đã qua quá 2 ngày thì không tự đăng (giống video)
WAIT_STEPS = 6             # bấm "Đăng ngay": chờ tối đa 6 × 5 giây cho Zalo xử lý
SYNC_EVERY = timedelta(hours=12)
SYNC_MAX = 500
COVER_MAX = 1024 * 1024    # Zalo nhận ảnh tối đa 1 MB
BY = "Tự đăng (app)"
PREFIX = re.compile(r"^\s*(chia sẻ|giới thiệu)\s*:\s*", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _event(item: ContentItem, actor: str, action: str, note: str = "") -> None:
    item.events.append(ContentEvent(actor=actor[:120], action=action[:200], note=note or ""))


def ready(session: Session, client_id: int) -> bool:
    return vzl.ready(vzl.connection(session, client_id))


# ---------- Nội dung ----------

def title_of(item: ContentItem) -> str:
    t = re.sub(r"\s+", " ", PREFIX.sub("", item.title or "")).strip() or "Bài viết"
    return t if len(t) <= 150 else t[:149].rstrip() + "…"


def description_of(item: ContentItem) -> str:
    t = " ".join((item.meta_description or "").split()) or " ".join(markdown.to_text(item.body or "").split())
    t = t or title_of(item)
    return t if len(t) <= 300 else t[:299].rstrip() + "…"


def author_of(session: Session, item: ContentItem) -> str:
    conn = vzl.connection(session, item.client_id)
    t = (conn.oa_name if conn and conn.oa_name else item.client.name) or "Biên tập"
    return t[:50]


def body_html(item: ContentItem) -> str:
    """Nội dung bài dạng HTML Zalo nhận: bỏ ảnh / chỗ gợi ý ảnh (ảnh bìa riêng), cuối bài có link về bài web."""
    html = markdown.to_html(item.body or "", img_src=lambda _id: None)
    link = (item.target_url or "").strip()
    if link.startswith("https://") and link.rstrip("/") not in html:
        safe = link.replace('"', "%22").replace("<", "%3C").replace(">", "%3E")
        html += f'\n<p>Xem đầy đủ trên web: <a href="{safe}">{safe}</a></p>'
    return html


# Thêm các cách viết giá mà luật chung chưa bắt (việc #9 chỉ cho Zalo OA): 1.200.000₫, Giá 1.500.000, 1tr5, 2,5 tr,
# 350.000 d. Số nghìn có dấu chấm/phẩy (1.200.000) coi là giá; số model máy in (LBP2900, 6030) không có dấu phân cách.
# Số nghìn (1.000, 20.000) theo sau là đơn vị đếm thì không phải giá; số từ 1.000.000 trở lên luôn coi là giá.
_UNIT = r"(?!\s*(?:trang|bản|tờ|lượt|người|khách|doanh nghiệp|công ty|giờ|km|ml|gam|kg|sản phẩm|mẫu|đơn|%)(?!\w))"
_ZL_PRICE = re.compile(r"₫"
                       r"|\d\s*(?:tr|triệu)\d*(?!\w)"                                     # 1tr5, 2,5 tr, 2.5 triệu
                       r"|(?<!báo )\bgiá\s*(?:chỉ|từ|bán|thuê|:|là|còn)?\s*\d"             # Giá 1.500.000
                       r"|\b(?:phí|thuê|chỉ|còn|giảm|trọn gói|chỉ từ)\s+(?:\w+\s+){0,2}\d{1,3}[.,]\d{3}"  # Phí nạp mực 80.000
                       r"|(?<![\w.,])\d{1,3}(?:[.,]\d{3}){2,}(?![.,]?\d)"                  # 1.200.000 (luôn là giá)
                       r"|(?<![\w.,])\d{1,3}[.,]\d{3}(?![.,]?\d)" + _UNIT                  # 350.000 (trừ 1.000 trang)
                       + r"|(?<![\w.,])\d{1,3}(?:[.,]\d{3})+\s*d\b", re.I)


def problem(item: ContentItem) -> str:
    """Lý do chưa đăng được lên Zalo OA (trống = ổn). Không ghi giá trong bài Zalo OA (việc #9)."""
    if not (item.body or "").strip():
        return "Bài chưa có nội dung."
    text = "\n".join([item.title or "", item.meta_description or "", item.body or ""])
    if _PRICE_GAP.search(text) or _PRICE.search(text) or _ZL_PRICE.search(text):
        return ("Bài Zalo OA không ghi giá (anh chốt 15/12/2026). Bỏ con số giá / chỗ [điền giá] trong bài, mời khách "
                "bấm link xem trên web hoặc nhắn OA để báo giá.")
    return ""


def require_ok(session: Session, item: ContentItem) -> None:
    """Gọi trước khi duyệt bài Zalo OA: bài có giá thì chặn ngay, bài giữ nguyên bước cũ."""
    if item.channel == "ZALO":
        bad = problem(item)
        if bad:
            raise BusinessError("ZL_BAD_POST", bad)


# ---------- Ảnh bìa công khai (Zalo đòi link ảnh) ----------

def cover_rel(item: ContentItem) -> str:
    return f"kh{item.client_id}/zalo-bia/bai-{item.id}.jpg"


def cover_sig(item_id: int) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"zalo-bai-bia:{item_id}".encode(), hashlib.sha256).hexdigest()[:24]


def cover_url(item: ContentItem) -> str:
    return f"{get_settings().public_url.rstrip('/')}/cong-khai/zalo-bai-bia/{item.id}/{cover_sig(item.id)}.jpg"


def cover_path(session: Session, item_id: int, sig: str) -> Path | None:
    if not hmac.compare_digest(cover_sig(item_id), sig or ""):
        return None
    item = session.get(ContentItem, item_id)
    if item is None:
        return None
    p = path_of(cover_rel(item))
    return p if p.exists() else None


def _small_jpeg(raw: bytes) -> bytes:
    """Ảnh bìa ≤1 MB: JPEG, cạnh dài tối đa 1280, giảm chất lượng tới khi vừa."""
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:  # noqa: BLE001
        raise BusinessError("NO_IMAGE", "Ảnh bìa bài Zalo OA không đọc được. Đổi ảnh đăng kèm rồi duyệt lại.") from None
    img = img.convert("RGB")
    for side in (1280, 1080, 800):
        img.thumbnail((side, side))
        for q in (85, 75, 65):
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=q, optimize=True)
            if buf.tell() <= COVER_MAX:
                return buf.getvalue()
    raise BusinessError("NO_IMAGE", "Ảnh bìa quá lớn cho Zalo (tối đa 1 MB). Đổi ảnh đăng kèm rồi duyệt lại.")


def cover_choice(session: Session, item: ContentItem) -> dict | None:
    """Ảnh bìa bài Zalo OA sẽ dùng (anh Tuấn 15/12: "chọn ảnh bài đăng ở đâu" → khung Ảnh bìa Zalo trên trang bài).
    Thứ tự: ảnh người chọn (ô ảnh đại diện featured_ref: ảnh đăng kèm "anh:<mã>" / Thư viện "thu-vien:<mã>") → ảnh đăng
    kèm đầu tiên → ảnh máy tự chọn như bài Facebook. Trả {kind: anh|thu-vien|file|url, id, ref, chosen, note, preview}
    hoặc None nếu không có ảnh nào."""
    from .models import MediaAsset
    ref = item.featured_ref or ""
    if ref.startswith("thu-vien:") and ref[9:].isdigit():
        a = session.get(MediaAsset, int(ref[9:]))
        if a is not None and a.client_id == item.client_id and a.status == "READY" and a.kind in ("GOC", "ANH") \
                and a.file:
            return {"kind": "thu-vien", "id": a.id, "ref": a.file, "chosen": True,
                    "note": f"ảnh Thư viện #{a.id} anh/chị chọn", "preview": f"/media/{a.id}"}
    if ref.startswith("anh:") and ref[4:].isdigit():
        im = next((i for i in item.images if i.id == int(ref[4:])), None)
        if im is not None:
            return {"kind": "anh", "id": im.id, "ref": im.file, "chosen": True, "note": "ảnh đăng kèm anh/chị chọn",
                    "preview": f"/anh/{im.id}"}
    if item.images:
        im = item.images[0]
        return {"kind": "anh", "id": im.id, "ref": im.file, "chosen": False, "note": "ảnh đăng kèm đầu tiên",
                "preview": f"/anh/{im.id}"}
    src = facebook.photo_source(session, item)
    if src is None:
        return None
    kind, ref, note = src
    aid = None
    if kind == "file":  # ảnh Thư viện: tìm mã theo đường dẫn tệp (không đoán từ chữ) để hiện xem trước
        from .models import MediaAsset
        aid = session.scalar(select(MediaAsset.id).where(MediaAsset.client_id == item.client_id,
                                                         MediaAsset.file == ref).limit(1))
    preview = f"/media/{aid}" if aid else (ref if kind == "url" else "")
    return {"kind": kind, "id": aid, "ref": ref, "chosen": False, "note": f"máy tự chọn: {note}", "preview": preview}


def make_cover(session: Session, item: ContentItem, http: httpx.Client | None = None) -> str:
    """Lấy ảnh bìa theo cover_choice, lưu bản ≤1 MB cho Zalo tải. Trả nguồn ảnh (ghi vào lịch sử bài)."""
    c = cover_choice(session, item)
    if c is None:
        raise BusinessError("NO_IMAGE", "Bài Zalo OA cần ảnh bìa mà máy không tìm được ảnh hợp. Chọn ảnh ở khung "
                                        "\"Ảnh bìa Zalo\" trên trang bài rồi duyệt lại.")
    if c["kind"] == "url":
        from .content import wordpress_for
        raw = wordpress_for(session, item.client_id, http).fetch_image(c["ref"])
    else:
        try:
            raw = path_of(c["ref"]).read_bytes()
        except OSError:
            raise BusinessError("NO_IMAGE", f"Không mở được {c['note']} trên máy chủ. Chọn ảnh bìa khác rồi duyệt "
                                            "lại.") from None
    p = path_of(cover_rel(item))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_small_jpeg(raw))
    return c["note"]


# ---------- Dấu "người duyệt bấm" ----------

def ok_key(b) -> str:
    return f"zalo:duyet:{b.id}"


def key(b) -> str:
    return f"publish:bundle:{b.id}:ZALO"


def mark_human(session: Session, user: User, item: ContentItem) -> None:
    """Người duyệt vừa bấm duyệt bài Zalo OA (không phải máy): ghi dấu cho đúng bộ xuất bản vừa duyệt. Người gọi commit."""
    b = bundles.current(session, item)
    if b is None:
        return
    session.execute(insert(Action).values(client_id=item.client_id, business_key=ok_key(b), kind=OK_KIND, status="XONG",
                                          result={"by": user.full_name[:120]}, done_at=_now())
                    .on_conflict_do_nothing(index_elements=["business_key"]))


def human_ok(session: Session, item: ContentItem) -> bool:
    b = bundles.current(session, item)
    return b is not None and session.scalar(select(Action.id).where(Action.business_key == ok_key(b),
                                                                    Action.status == "XONG")) is not None


def action(session: Session, item: ContentItem) -> Action | None:
    b = bundles.current(session, item)
    return session.scalar(select(Action).where(Action.business_key == key(b))) if b is not None else None


# ---------- Khi nào đăng ----------

def when(item: ContentItem, now: datetime | None = None) -> datetime | None:
    """Lúc đăng (giờ đăng Facebook của khách, ngày dự kiến). None = đăng ngay."""
    now = now or _now()
    if item.planned_date is None:
        return None
    at = datetime(item.planned_date.year, item.planned_date.month, item.planned_date.day, *facebook.post_time(item.client),
                  tzinfo=facebook.VN)
    return at if at > now else None


def too_late(item: ContentItem, now: datetime | None = None) -> bool:
    if item.planned_date is None:
        return False
    return item.planned_date < ((now or _now()).astimezone(facebook.VN).date() - timedelta(days=LATE_DAYS))


def describe(item: ContentItem) -> str:
    at = when(item)
    return f"tự lên Zalo OA lúc {at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at else "lên Zalo OA ngay"


def due(session: Session, item: ContentItem, now: datetime | None = None) -> bool:
    if item.channel != "ZALO" or item.status != "APPROVED" or too_late(item, now) or when(item, now) is not None:
        return False
    if not human_ok(session, item) or problem(item):
        return False
    b = bundles.current(session, item)
    if b is None or bundles.changed(session, item, b):
        return False  # sửa sau khi duyệt: chờ duyệt lại (trang bài báo), không thử mỗi giờ
    a = action(session, item)
    return a is None or (a.status == "LOI" and a.tries < AUTO_TRIES)


def state(session: Session, item: ContentItem) -> dict:
    """Cho trang bài: đã nối chưa, đang xử lý, lỗi lần trước, hẹn lúc nào."""
    a = action(session, item) if item.channel == "ZALO" else None
    res = (a.result or {}) if a is not None else {}
    out = {"noi": ready(session, item.client_id), "xu_ly": a is not None and a.status == "XONG" and res.get("buoc") == "BAI",
           "link": res.get("link", "") if res.get("buoc") == "XONG" else "",
           "loi": a.error if a is not None and a.status == "LOI" else "", "tries": a.tries if a is not None else 0,
           "nguoi": human_ok(session, item) if item.status == "APPROVED" else False, "hen": "", "qua_han": False}
    if item.status == "APPROVED" and not out["xu_ly"]:
        if too_late(item):
            out["qua_han"] = True
        else:
            at = when(item)
            out["hen"] = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at else "ngay"
    return out


# ---------- Đăng ----------

def _record(session: Session, item: ContentItem, art: str, link: str, by: str, bundle_hash: str) -> None:
    row = session.scalar(select(ZaloOaArticle).where(ZaloOaArticle.client_id == item.client_id,
                                                     ZaloOaArticle.zl_id == art))
    if row is None:
        row = ZaloOaArticle(client_id=item.client_id, zl_id=art)
        session.add(row)
    row.kind, row.title, row.status, row.link = "normal", title_of(item)[:300], "show", link[:500]
    row.content_id, row.created_on = item.id, row.created_on or _now()
    _event(item, by, "Đăng lên Zalo OA", link)
    if item.status != "ON_WEB_DRAFT":
        return  # bài đã đổi bước trong lúc Zalo xử lý: chỉ ghi lịch sử, không đè trạng thái / không đếm trùng
    item.status = "PUBLISHED"
    publications.for_content(session, item, "DA_DANG", by, link, level=1, ext_id=art, bundle_hash=bundle_hash)
    audit.log(session, None, "content.push_zalo", item.client_id, content_id=item.id, bai_id=art)


def advance(session: Session, api: vzl.Api, token: str, a: Action) -> bool:
    """Hỏi Zalo bài vừa tạo đã xong chưa. True nếu có thay đổi."""
    res = dict(a.result or {})
    if res.get("buoc") != "BAI":
        return False
    d = api.post(vzl.VERIFY_URL, token, {"token": res.get("bai_token", "")})
    art = str(d.get("id") or d.get("article_id") or "")
    if not art:
        if str(d.get("status") or "").lower() == "failed":
            a.status, a.error, a.updated_at = "LOI", ("Zalo không nhận bài: " + str(d.get("error_message") or ""))[:2000], _now()
            a.tries = AUTO_TRIES  # Zalo từ chối nội dung: không tự đăng lại, chờ người xem
            item = session.get(ContentItem, int(res.get("content_id") or 0))
            if item is not None and item.status == "ON_WEB_DRAFT":
                item.status = "APPROVED"
                _event(item, BY, "Zalo không nhận bài", a.error)
            return True
        return False
    try:
        link = str(api.get(vzl.DETAIL_URL, token, params={"id": art}).get("link_view") or "")
    except vzl.ZaloError:
        link = ""
    item = session.get(ContentItem, int(res.get("content_id") or 0))
    if item is None:
        return False
    conn = vzl.connection(session, item.client_id)
    link = _https(link) or (f"https://zalo.me/{conn.oa_id}" if conn and conn.oa_id else "https://oa.zalo.me")
    _record(session, item, art, link, res.get("by", BY), res.get("hash", ""))
    res.update({"buoc": "XONG", "bai_id": art, "link": link[:500]})
    a.result, a.updated_at = res, _now()
    return True


def publish(session: Session, user: User, item_id: int, http: httpx.Client | None = None, actor: str = "",
            wait: int = 0) -> ContentItem:
    """Bài Zalo OA đã duyệt (người bấm duyệt) lên OA: tạo bài, chờ Zalo xử lý tối đa `wait` lượt hỏi."""
    from .content import get_item
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    if item.channel != "ZALO":
        raise BusinessError("NOT_ZALO", "Chỉ bài kênh Zalo OA mới đăng lên OA.")
    if item.status != "APPROVED":
        raise BusinessError("BAD_STEP", "Bài phải ở bước Đã duyệt mới đăng lên Zalo OA.")
    bad = problem(item)
    if bad:
        raise BusinessError("ZL_BAD_POST", bad)
    if not human_ok(session, item):
        raise BusinessError("NEED_HUMAN", "Bài Zalo OA phải do Chủ / Người duyệt bấm duyệt (máy duyệt không đăng). "
                                          "Bấm \"Đưa về nháp để sửa\" rồi duyệt lại.")
    if not ready(session, item.client_id):
        raise BusinessError("NO_ZALO", "Khách chưa nối Zalo OA. Vào thẻ Zalo OA của khách để kết nối, hoặc chép bài đăng tay.")
    if get_settings().is_staging:
        raise BusinessError("ZL_STAGING", "Bản thử không đăng bài lên Zalo OA (chỉ bản thật mới đăng).")
    b = bundles.require_unchanged(session, item, user.full_name)
    k = key(b)
    if bundles.start(session, item.client_id, k, KIND) is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã lên Zalo OA theo đúng bản đã duyệt rồi, không đăng lần hai.")
    item = get_item(session, user, item_id)
    by = actor or user.full_name
    api = vzl.Api(http)
    unsure = False  # đã gửi lệnh tạo bài mà không biết Zalo có tạo chưa (mạng đứt / không trả mã)
    try:
        note = make_cover(session, item, http)
        token = vzl.access_token(session, api, vzl.connection(session, item.client_id))
        body = {"type": "normal", "title": title_of(item), "author": author_of(session, item),
                "description": description_of(item),
                "cover": {"cover_type": "photo", "photo_url": cover_url(item), "status": "show"},
                "body": [{"type": "text", "content": body_html(item)}], "status": "show", "comment": "show"}
        try:
            created = api.post(vzl.CREATE_URL, token, body)
        except vzl.ZaloError as e:
            # Zalo trả mã lỗi rõ (lỗi -xxx) = chưa tạo bài, tự thử lại được. Mạng đứt / lỗi máy chủ (5xx) = không biết.
            unsure = e.kind == "NET" or (e.kind == "OTHER" and not re.search(r"lỗi -\d+", e.message))
            raise
        if not created.get("token"):
            unsure = True
            raise vzl.ZaloError("OTHER", "Zalo không trả mã bài viết vừa tạo. Mở OA kiểm tra trước khi bấm lại.")
    except Exception as e:  # noqa: BLE001  lỗi lạ (ghi ảnh, đọc ảnh) cũng phải ghi LOI, không để kẹt "đang làm"
        session.rollback()
        if not isinstance(e, BusinessError):
            unsure = False
            e = BusinessError("ZL_FAIL", f"Lỗi khi chuẩn bị bài Zalo OA ({type(e).__name__}). Thử lại sau.")
        item = get_item(session, user, item_id)
        _event(item, by, "Lỗi đăng Zalo OA", e.message)
        if isinstance(e, vzl.ZaloError):
            vzl._broken(vzl.connection(session, item.client_id), e)
        bundles.fail(session, k, e.message)
        if unsure:
            # Đã gửi lệnh tạo bài: có thể bài đã lên OA. Không tự thử lại, chờ người xem OA rồi bấm Đăng ngay.
            a = session.scalar(select(Action).where(Action.business_key == k))
            if a is not None:
                a.tries = AUTO_TRIES
            _event(item, by, "Không tự đăng lại: mở OA kiểm tra bài đã lên chưa trước khi bấm Đăng ngay")
        session.commit()
        raise e from None
    bundles.finish(session, k, {"buoc": "BAI", "bai_token": str(created["token"]), "content_id": item.id, "by": by,
                                "hash": b.hash})
    item.status = "ON_WEB_DRAFT"
    _event(item, by, "Gửi bài lên Zalo OA, Zalo đang xử lý", f"Ảnh bìa: {note}")
    session.commit()
    a = session.scalar(select(Action).where(Action.business_key == k))
    for _ in range(wait):
        vzl._sleep(vzl.WAIT_SEC)
        try:
            advance(session, api, token, a)
            session.commit()
        except Exception:  # noqa: BLE001  bài đã gửi: lượt mỗi giờ hỏi tiếp
            session.rollback()
            break
        if (a.result or {}).get("buoc") == "XONG" or a.status == "LOI":
            break
    return session.get(ContentItem, item_id)


def publish_now(session: Session, user: User, item_id: int, http: httpx.Client | None = None) -> str:
    """Nút "Đăng lên Zalo OA ngay" (Chủ / Người duyệt), bỏ qua giờ hẹn. Người bấm nút này là người duyệt đăng (kể cả bài
    máy duyệt hoặc khách ngoài duyệt qua link). Lỗi lần trước thì cho làm lại."""
    from .content import get_item
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    if item.channel == "ZALO" and item.status == "APPROVED" and not problem(item):
        mark_human(session, user, item)
        session.commit()
    a = action(session, item)
    if a is not None and a.status == "LOI":
        a.tries = 0
        session.commit()
    item = publish(session, user, item_id, http=http, wait=WAIT_STEPS)
    if item.status == "PUBLISHED":
        return "Đã đăng bài lên Zalo OA."
    st = state(session, item)
    if st["loi"]:
        raise BusinessError("ZL_FAIL", st["loi"])
    return "Đã gửi bài lên Zalo. Zalo còn đang xử lý, app tự ghi link trong lượt kiểm tới (tối đa 1 giờ)."


def after_approve(session: Session, user: User, item: ContentItem, http: httpx.Client | None = None,
                  now: datetime | None = None) -> ContentItem:
    """Gọi ngay sau khi NGƯỜI duyệt bấm duyệt bài Zalo OA: ghi dấu người duyệt; OA đã nối và tới giờ thì đăng luôn.
    Lỗi đăng không làm hỏng bước duyệt (bài vẫn Đã duyệt, lịch sử ghi lỗi, lượt mỗi giờ thử lại)."""
    if item.channel != "ZALO" or item.status != "APPROVED":
        return item
    mark_human(session, user, item)
    session.commit()
    if not ready(session, item.client_id) or not due(session, item, now):
        return item
    try:
        return publish(session, user, item.id, http=http, wait=2)
    except Exception:  # noqa: BLE001  lỗi đã ghi vào lịch sử bài; bước duyệt vẫn giữ
        session.rollback()
        return session.get(ContentItem, item.id)


# ---------- Lượt mỗi giờ ----------

def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """(1) bài đã gửi, Zalo đang xử lý → hỏi tiếp; (2) bài người đã duyệt, tới giờ → đăng; (3) 12 giờ đọc lại danh sách bài OA."""
    now = now or _now()
    done = {"dang": 0, "loi": 0, "buoc": 0, "dong_bo": 0}
    for a in session.scalars(select(Action).where(Action.kind == KIND, Action.status == "DANG_LAM",
                                                  Action.updated_at < now - timedelta(minutes=bundles.STALE_MINUTES))).all():
        # máy chết giữa lúc đăng: không biết bài đã lên OA chưa → báo lỗi, không tự đăng lại
        a.status, a.tries, a.updated_at = "LOI", AUTO_TRIES, now
        a.error = "Lần đăng trước bị ngắt giữa chừng. Mở OA kiểm tra bài đã lên chưa rồi mới bấm Đăng ngay."
        session.commit()
    for a in session.scalars(select(Action).where(Action.kind == KIND, Action.status == "XONG",
                                                  Action.done_at < now - timedelta(days=WATCH_DAYS))).all():
        res = dict(a.result or {})
        if res.get("buoc") != "BAI":
            continue  # quá hạn chờ Zalo: trả bài về Đã duyệt, ghi lỗi, không tự đăng lại (có thể bài đã lên OA)
        a.status, a.tries, a.updated_at = "LOI", AUTO_TRIES, now
        a.error = f"Zalo xử lý quá {WATCH_DAYS} ngày chưa xong. Mở OA kiểm tra bài đã lên chưa rồi mới bấm Đăng ngay."
        item = session.get(ContentItem, int(res.get("content_id") or 0))
        if item is not None and item.status == "ON_WEB_DRAFT":
            item.status = "APPROVED"
            _event(item, BY, "Zalo xử lý quá lâu, chưa có link", a.error)
        session.commit()
    owner = facebook._owner_user(session)
    if owner is None:
        return done
    conns = {c.client_id: c for c in session.scalars(select(vzl.ZaloOaConnection)).all() if vzl.ready(c)}
    if not conns:
        return done
    api, tokens = vzl.Api(http), {}

    def tok(cid: int) -> str:
        if cid not in tokens:
            tokens[cid] = vzl.access_token(session, api, conns[cid])
        return tokens[cid]

    busy = session.scalars(select(Action).where(Action.kind == KIND, Action.status == "XONG",
                                                Action.client_id.in_(list(conns)),
                                                Action.done_at >= now - timedelta(days=WATCH_DAYS))).all()
    for a in busy:
        if (a.result or {}).get("buoc") != "BAI" or not vzl.ready(vzl.connection(session, a.client_id)):
            continue
        try:
            if advance(session, api, tok(a.client_id), a):
                done["buoc"] += 1
            session.commit()
        except vzl.ZaloError as e:
            session.rollback()
            vzl._broken(vzl.connection(session, a.client_id), e)
            session.commit()
        except Exception:  # noqa: BLE001  một bài lỗi lạ không chặn cả lượt
            session.rollback()
    ids = session.scalars(select(ContentItem.id).where(ContentItem.channel == "ZALO", ContentItem.status == "APPROVED",
                                                       ContentItem.client_id.in_(list(conns)))
                          .order_by(ContentItem.planned_date.nulls_last(), ContentItem.id)).all()
    for cid in ids:
        if done["dang"] + done["loi"] >= PER_RUN:
            break
        item = session.get(ContentItem, cid)
        if not ready(session, item.client_id) or not due(session, item, now):
            continue
        try:
            publish(session, owner, cid, http=http, actor=BY, wait=1)  # Zalo thường xong sau vài giây
            done["dang"] += 1
        except BusinessError:
            session.rollback()
            done["loi"] += 1
    for cid in conns:
        if not vzl.ready(vzl.connection(session, cid)):
            continue
        last = last_sync(session, cid)
        if last is not None and last > now - SYNC_EVERY:
            continue
        try:
            done["dong_bo"] += _sync(session, api, tok(cid), cid, now)
            session.commit()
        except vzl.ZaloError as e:
            session.rollback()
            vzl._broken(vzl.connection(session, cid), e)
            session.commit()
    return done


# ---------- Danh sách bài viết OA ----------

def _when(raw) -> datetime | None:
    try:
        n = int(raw or 0)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return datetime.fromtimestamp(n / 1000 if n > 10**11 else n, tz=timezone.utc)


def _https(raw) -> str:
    u = str(raw or "").strip()
    return u if u.lower().startswith("https://") and not re.search(r"[\s\"'<>]", u) else ""


def _int(raw) -> int:
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _sync(session: Session, api: vzl.Api, token: str, client_id: int, now: datetime | None = None) -> int:
    """Đọc bài thường + bài video trên OA (getslice, 50 bài một lần, tối đa 500 mỗi loại), ghi vào bảng. Trả số bài."""
    now = now or _now()
    rows = {r.zl_id: r for r in session.scalars(select(ZaloOaArticle).where(ZaloOaArticle.client_id == client_id))}
    n = 0
    for kind in ("normal", "video"):
        offset = 0
        while offset < SYNC_MAX:
            d = api.get(LIST_URL, token, params={"offset": offset, "limit": 50, "type": kind})
            medias = d.get("medias") or d.get("articles") or []
            for m in medias:
                art = str(m.get("id") or "")[:40]
                if not art:
                    continue
                r = rows.get(art)
                if r is None:
                    r = ZaloOaArticle(client_id=client_id, zl_id=art)
                    session.add(r)
                    rows[art] = r
                r.kind = kind
                r.title = str(m.get("title") or r.title or "")[:300]
                r.status = "hide" if str(m.get("status") or "").lower() == "hide" else "show"
                r.link = (_https(m.get("link_view")) or r.link or "")[:500]
                r.thumb = (_https(m.get("thumb")) or r.thumb or "")[:1000]
                r.views, r.shares = _int(m.get("total_view")), _int(m.get("total_share"))
                r.created_on = _when(m.get("create_date")) or r.created_on
                r.synced_at = now
                n += 1
            if len(medias) < 50:
                break
            offset += 50
    st = session.get(SyncState, f"zalo_oa:bai:{client_id}")
    if st is None:
        st = SyncState(key=f"zalo_oa:bai:{client_id}", value={})
        session.add(st)
    st.value = {"at": now.isoformat(), "n": n}
    return n


def sync_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> str:
    client = get_client(session, user, client_id)
    conn = vzl.connection(session, client.id)
    if not vzl.ready(conn):
        raise BusinessError("NO_ZALO", "Chưa nối Zalo OA. Vào thẻ Zalo OA để kết nối.")
    api = vzl.Api(http)
    try:
        n = _sync(session, api, vzl.access_token(session, api, conn), client.id)
    except vzl.ZaloError as e:
        session.rollback()
        vzl._broken(vzl.connection(session, client.id), e)
        session.commit()
        raise
    audit.log(session, user.id, "zalo_oa.sync", client.id, so_bai=n)
    session.commit()
    return f"Đã đọc {n} bài trên Zalo OA."


def articles(session: Session, user: User, client_id: int) -> list[ZaloOaArticle]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(ZaloOaArticle).where(ZaloOaArticle.client_id == client.id)
                                .order_by(ZaloOaArticle.created_on.desc().nulls_last(), ZaloOaArticle.id.desc())))


def last_sync(session: Session, client_id: int) -> datetime | None:
    st = session.get(SyncState, f"zalo_oa:bai:{client_id}")
    try:
        return datetime.fromisoformat(str((st.value or {}).get("at"))) if st is not None else None
    except ValueError:
        return None


_UPDATE_NORMAL = ("title", "author", "cover", "description", "body", "related_medias", "tracking_link", "comment")
_UPDATE_VIDEO = ("title", "description", "video_id", "avatar", "comment")


def set_visible(session: Session, user: User, client_id: int, row_id: int, show: bool,
                http: httpx.Client | None = None) -> str:
    """Ẩn / hiện một bài trên OA (Chủ / Người duyệt): đọc chi tiết bài rồi gửi lại nguyên nội dung với trạng thái mới."""
    client = get_client(session, user, client_id)
    permissions.require_approve(session, user, "")
    r = session.get(ZaloOaArticle, row_id)
    if r is None or r.client_id != client.id:
        raise BusinessError("NOT_FOUND", "Không thấy bài này. Bấm Đồng bộ từ OA rồi thử lại.", status=404)
    if get_settings().is_staging:
        raise BusinessError("ZL_STAGING", "Bản thử không ẩn / hiện bài trên Zalo OA.")
    conn = vzl.connection(session, client.id)
    if not vzl.ready(conn):
        raise BusinessError("NO_ZALO", "Chưa nối Zalo OA. Vào thẻ Zalo OA để kết nối.")
    api = vzl.Api(http)
    try:
        token = vzl.access_token(session, api, conn)
        d = api.get(vzl.DETAIL_URL, token, params={"id": r.zl_id})
        kind = "video" if str(d.get("type") or r.kind) == "video" else "normal"
        body = {"id": r.zl_id, "type": kind, "status": "show" if show else "hide"}
        for f in (_UPDATE_VIDEO if kind == "video" else _UPDATE_NORMAL):
            if d.get(f) not in (None, ""):
                body[f] = d[f]
        api.post(UPDATE_URL, token, body)
    except vzl.ZaloError as e:
        session.rollback()
        vzl._broken(vzl.connection(session, client.id), e)
        session.commit()
        raise
    r.status = "show" if show else "hide"
    audit.log(session, user.id, "zalo_oa.article_status", client.id, bai_id=r.zl_id, trang_thai=r.status)
    session.commit()
    return ("Đã hiện lại bài trên Zalo OA." if show else "Đã ẩn bài trên Zalo OA (bài vẫn còn, bấm Hiện để hiện lại).")


# ---------- Soạn từ bài web ----------

def web_sources(session: Session, user: User, client_id: int, limit: int = 15) -> list[WebItem]:
    """Bài trên web (mới cập nhật trước) chưa có bài Zalo OA dẫn về."""
    client = get_client(session, user, client_id)
    used = {u.rstrip("/") for u in session.scalars(select(ContentItem.target_url).where(
        ContentItem.client_id == client.id, ContentItem.channel == "ZALO", ContentItem.target_url != "",
        ContentItem.status != "DROPPED"))}
    rows = session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == "post",
                                                 WebItem.link != "")
                           .order_by(WebItem.modified_at.desc().nulls_last(), WebItem.id.desc()).limit(limit * 4))
    return [w for w in rows if _https(w.link) and w.link.rstrip("/") not in used][:limit]


def draft_from_web(session: Session, user: User, client_id: int, web_item_id: int, planned_date: str = "") -> ContentItem:
    """Tạo bài Zalo OA trong Lịch từ bài web đã có, nhờ máy trên Z2 viết bản rút gọn. Vẫn chờ người duyệt rồi mới đăng."""
    from .content import _parse_date
    client = get_client(session, user, client_id)
    w = session.get(WebItem, web_item_id)
    if w is None or w.client_id != client.id or not _https(w.link):
        raise BusinessError("NOT_FOUND", "Không thấy bài web này. Bấm Lấy lại danh sách bài trên web rồi thử lại.",
                            status=404)
    old = session.scalar(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.channel == "ZALO", ContentItem.status != "DROPPED",
        ContentItem.target_url.in_((w.link, w.link.rstrip("/"), w.link.rstrip("/") + "/"))).limit(1))
    if old is not None:
        raise BusinessError("ALREADY_DONE", f"Bài web này đã có bài Zalo OA (bài #{old.id}).")
    summary = " ".join((w.excerpt or (w.seo or {}).get("description", "")).split())[:600]
    note = ("Bài viết Zalo OA rút gọn từ bài trên web, mời khách bấm đọc bài đầy đủ: " + w.link
            + (f"\nTóm tắt bài web: {summary}" if summary else "")
            + "\nKhông ghi giá. Cuối bài ghi đúng link trên, không tự thêm link khác.")
    item = ContentItem(client_id=client.id, title=f"Chia sẻ: {w.title}"[:300], channel="ZALO",
                       planned_date=_parse_date(planned_date), target_url=w.link, request_note=note)
    session.add(item)
    _event(item, user.full_name, "Tạo bài Zalo OA từ bài web", w.link)
    item.ai_status, item.ai_changed_at = "QUEUED", _now()
    session.flush()
    audit.log(session, user.id, "content.zalo_from_web", client.id, content_id=item.id, web_item_id=w.id)
    session.commit()
    return item


def month_posts(session: Session, client_id: int, lo: datetime, hi: datetime) -> int:
    """Số bài lên Zalo OA trong tháng (cho ONE: metric oa_posts): bài viết (lượt đăng kênh Zalo OA) + bài video."""
    from sqlalchemy import func
    from .models import Publication, ShortVideo
    n = session.scalar(select(func.count()).select_from(Publication).where(
        Publication.client_id == client_id, Publication.channel == "ZALO", Publication.status == "DA_DANG",
        Publication.at >= lo, Publication.at < hi)) or 0
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client_id, ShortVideo.posts != [])):
        for p in v.posts or []:
            if p.get("kenh") != "ZALO":
                continue
            try:
                at = datetime.fromisoformat(str(p.get("at") or ""))
            except ValueError:
                continue
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            if lo <= at < hi:
                n += 1
    return int(n)
