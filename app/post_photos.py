"""Cập nhật ảnh mô tả cho bài viết từ cổng tải (04/12/2026, anh Tuấn).

Anh chụp ảnh thật (thợ đang làm, trước/sau khi sửa, tại văn phòng khách...), tải lên cổng tải 8025 hoặc trang Tải nhanh
trong app, tick "Cập nhật ảnh mô tả cho bài viết". Tải xong đợt, máy:

1. Khớp đợt ảnh với bài viết đang có trên web (Bài trên web) theo model máy, dịch vụ, khu vực và chữ mô tả. Chỉ lấy bài
   khớp rõ (tối đa 3 bài); không có bài nào khớp thì báo lại trên trang tải, không tự viết bài mới.
2. Mỗi bài khớp thành một bài cập nhật (dùng lại content_plan.create_update_from_web như sửa bài điểm thấp, gộp bài
   trùng): máy viết GIỮ NỘI DUNG bài cũ, chèn ảnh thật đúng đoạn ảnh minh họa, alt có từ khóa; ensure() sau khi viết
   bảo đảm đủ ảnh (máy quên thì app tự đặt ở chỗ hợp nhất) và bỏ ảnh đã bị gắn thẻ "Không đăng".
3. Phiếu BAI_SUA của Đội AI: soát chéo, Zalo báo trước + nút Hoãn, tự đăng theo mức anh đã chọn (bài sửa 24h).
   Bài đang có bài cập nhật chưa đăng thì thêm ảnh vào đúng bài đó, không tạo bài thứ hai.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, markdown, web_index
from .clients import get_client, plain
from .errors import BusinessError
from .models import ContentItem, MediaAsset, User, WebConnection, WebItem
from .product_intake import _codes
from .product_post import same_model

PHOTOS_HEAD = "ẢNH THẬT CẦN CHÈN VÀO BÀI"
ACTOR = "Ảnh từ cổng tải"
MAX_POSTS = 3          # mỗi đợt ảnh vào tối đa 3 bài (trần tự đăng bài sửa cũng là 3 bài/ngày)
MAX_PHOTOS = 6         # mỗi bài chèn tối đa 6 ảnh của đợt
MAX_ASSETS = 40
RECENT = timedelta(hours=6)   # chỉ nhận ảnh chính người này vừa tải lên
MIN_SCORE = 5
_REF = re.compile(r"thu-vien:(\d+)")
# Chữ chung của ngành, không giúp chọn bài
_GENERIC = web_index.STOP | {"may", "in", "muc", "hop", "anh", "chup", "that", "khach", "hang", "van", "phong", "cua",
                             "thanh", "duc", "tin", "hoc", "thay", "lam", "sau", "truoc", "khi", "giao", "lap", "dat"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _flat(text: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+", plain(text or ""))) + " "


def _has(phrase: str, text_flat: str) -> bool:
    p = _flat(phrase)
    return len(p.strip()) > 0 and p in text_flat


# ---------- Đọc đợt ảnh ----------

def batch_assets(session: Session, user: User, client_id: int, ids: list[int]) -> list[MediaAsset]:
    """Ảnh của đợt: đúng khách, ảnh chụp thật (không video), chính người này vừa tải lên."""
    ids = [i for i in dict.fromkeys(ids) if i > 0][:MAX_ASSETS]
    if not ids:
        return []
    since = _now() - RECENT
    rows = session.scalars(select(MediaAsset).where(MediaAsset.id.in_(ids), MediaAsset.client_id == client_id,
                                                    MediaAsset.kind == "GOC", MediaAsset.status == "READY",
                                                    MediaAsset.created_by == user.full_name,
                                                    MediaAsset.created_at >= since)).all()
    order = {i: n for n, i in enumerate(ids)}
    return sorted(rows, key=lambda a: order[a.id])


def parse_ids(raw: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", raw or "")[:MAX_ASSETS] if len(x) <= 9]


def _about(assets: list[MediaAsset], model_text: str, title: str) -> dict:
    """Những gì đợt ảnh nói: model, dịch vụ, khu vực, chữ mô tả."""
    from .field_media import DISTRICTS, SCENES, SERVICES
    tags = [str(t) for a in assets for t in (a.tags or [])]
    text = " ".join([model_text or "", title or "", *[a.headline or "" for a in assets],
                     *[a.description or "" for a in assets]])
    services = [s for s in SERVICES if s in tags or _has(s, _flat(text))]
    areas = [d for d in DISTRICTS if d in tags or _has(d, _flat(text))]
    free = " ".join([model_text or "", title or "", *[t for t in tags if t not in SCENES + SERVICES + DISTRICTS]])
    words = web_index.words(" ".join([free, *[a.description or "" for a in assets]])) - _GENERIC
    words = {w for w in words if len(w) > 2 and not w.isdigit()}
    return {"codes": _codes(free), "services": services, "areas": areas, "words": words}


# ---------- Khớp bài ----------

def score(w: WebItem, about: dict) -> tuple[int, list[str]]:
    """Điểm khớp một bài với đợt ảnh và lý do. Có model mà bài không nhắc đúng model thì 0 (ảnh máy khác)."""
    title = _flat(w.title)
    body = _flat(web_index._text(w.content))
    pts, why = 0, []
    if about["codes"]:
        in_title = same_model(about["codes"], _codes(w.title))
        in_body = in_title or same_model(about["codes"], _codes(web_index._text(w.content)))
        if not in_body:
            return 0, []
        pts += 6 if in_title else 3
        why.append(f"model {(in_title or in_body).upper()}")
    for kind, items in (("dịch vụ", about["services"]), ("khu vực", about["areas"])):
        hit = [s for s in items if _has(s, title)]
        if hit:
            pts += 3
            why.append(f"{kind} {hit[0]}")
        elif any(_has(s, body) for s in items):
            pts += 1
    common = about["words"] & web_index.words(w.title)
    if common:
        pts += min(3, len(common))
    return pts, why


def related(session: Session, client_id: int, about: dict) -> list[tuple[WebItem, int, list[str]]]:
    """Bài viết trên web khớp rõ với đợt ảnh, điểm cao trước, tối đa MAX_POSTS. Chỉ bài viết (không trang, không
    trang chủ, không bài đã ẩn): giống luật chọn bài của Đội AI."""
    from .update_guard import problem
    if not (about["codes"] or about["services"] or about["areas"] or about["words"]):
        return []
    rows = []
    for w in session.scalars(select(WebItem).where(WebItem.client_id == client_id, WebItem.kind == "post")):
        if problem(w.kind, w.link, w.content):
            continue
        pts, why = score(w, about)
        if pts >= MIN_SCORE:
            rows.append((w, pts, why))
    if not rows:
        return []
    rows.sort(key=lambda r: (-r[1], r[0].id))
    best = rows[0][1]
    return [r for r in rows if r[1] * 2 >= best][:MAX_POSTS]


# ---------- Giao bài ----------

def _photo_lines(assets: list[MediaAsset]) -> list[str]:
    out = []
    for a in assets[:MAX_PHOTOS]:
        what = " ".join((a.description or a.headline or "Ảnh chụp thật").split())[:200]
        tags = ", ".join(t for t in (a.tags or []) if not str(t).startswith(("Từ bài:", "Tải lên ở bài:")))[:200]
        out.append(f"- thu-vien:{a.id}: {what}" + (f" (thẻ: {tags})" if tags else ""))
    return out


def note_for(w: WebItem, assets: list[MediaAsset]) -> str:
    return "\n".join([
        "Cập nhật ảnh mô tả cho bài: thêm ảnh chụp thật của Thành Đức. GIỮ NGUYÊN nội dung, ý chính, tiêu đề phụ và thứ "
        "tự các mục của bài cũ; chỉ sửa câu chữ tối thiểu cho khớp ảnh, không viết bài mới, không cắt ý.",
        f"{PHOTOS_HEAD} (mỗi ảnh đúng một lần, một dòng riêng ![mô tả ảnh có từ khóa của bài](thu-vien:MÃ), đặt ngay "
        "dưới tiêu đề phụ hoặc đoạn mà ảnh minh họa đúng nhất; không thêm dòng [ẢNH: ...] nào khác):",
        *_photo_lines(assets),
        f"Bài cũ: {w.link}",
    ])


def _busy(session: Session, client_id: int, w: WebItem) -> ContentItem | None:
    return session.scalar(select(ContentItem).where(ContentItem.client_id == client_id,
                                                    ContentItem.update_ref == f"{w.kind}:{w.wp_id}",
                                                    ContentItem.status != "PUBLISHED").order_by(ContentItem.id.desc()))


def _add_to(session: Session, item: ContentItem, assets: list[MediaAsset], by: str) -> str:
    """Bài đang có bài cập nhật chưa đăng: thêm ảnh vào chính bài đó."""
    from .content import EDITABLE, _event
    if item.status not in EDITABLE or item.ai_status == "RUNNING":
        return f"\"{item.title[:80]}\" đang chờ duyệt/đăng bản sửa khác, lần sau mới thêm ảnh"
    have = {aid for aid, _ in markdown.image_refs(item.body or "")} | {int(x) for x in _REF.findall(item.request_note)}
    new = [a for a in assets if a.id not in have][:MAX_PHOTOS]
    if not new:
        return f"\"{item.title[:80]}\" đã có các ảnh này"
    lines = _photo_lines(new)
    if PHOTOS_HEAD in item.request_note:
        head, _, tail = item.request_note.partition("\nBài cũ: ")
        item.request_note = head + "\n" + "\n".join(lines) + (("\nBài cũ: " + tail) if tail else "")
    else:
        old = item.request_note.rsplit("Bài cũ: ", 1)
        link = old[1].strip() if len(old) == 2 else ""
        item.request_note = (old[0].rstrip() + "\n" + f"{PHOTOS_HEAD} (mỗi ảnh đúng một lần, một dòng riêng "
                             "![mô tả ảnh có từ khóa của bài](thu-vien:MÃ), đặt đúng đoạn ảnh minh họa):\n"
                             + "\n".join(lines) + (f"\nBài cũ: {link}" if link else ""))
    if (item.body or "").strip() and item.ai_status is None:
        from .cross_check import queue as queue_cross_check
        from .images import _back_to_draft
        n = ensure(session, item)
        _back_to_draft(item, by, f"Thêm {n} ảnh chụp thật từ cổng tải vào bài")
        queue_cross_check(item)  # bài đổi thì soát chéo lại trước khi tự đăng
    else:
        _event(item, by, f"Thêm {len(new)} ảnh chụp thật từ cổng tải (máy viết sẽ chèn)")
    return f"thêm {len(new)} ảnh vào bài đang sửa \"{item.title[:80]}\""


def finish(session: Session, user: User, client_id: int, asset_ids: list[int], model_text: str = "",
           title: str = "") -> dict:
    """Trang tải báo xong một đợt có tick "Cập nhật ảnh mô tả cho bài viết". Trả {"bai": [...], "tin": câu báo}."""
    from . import content_plan
    from .content import _event
    from .team import _queue_write, _task, plan_week_of
    from .web_publish import today_vn
    client = get_client(session, user, client_id)
    assets = batch_assets(session, user, client.id, asset_ids)
    if not assets:
        return {"bai": [], "tin": "Đợt này không có ảnh chụp (video không chèn vào bài) nên chưa cập nhật bài nào."}
    if session.get(WebConnection, client.id) is None:
        return {"bai": [], "tin": "Khách chưa kết nối web nên app chưa thay ảnh vào bài được."}
    about = _about(assets, model_text, title)
    if not (about["codes"] or about["services"] or about["areas"] or about["words"]):
        return {"bai": [], "tin": "Chưa đủ thông tin để tìm bài: chọn Dịch vụ, Khu vực hoặc gõ model máy rồi tải đợt sau."}
    hits = related(session, client.id, about)
    if not hits:
        return {"bai": [], "tin": "Chưa có bài viết nào trên web khớp đợt ảnh này (theo model, dịch vụ, khu vực). Ảnh "
                                  "vẫn nằm trong Thư viện, bài mới viết sau sẽ tự dùng. App không tự tạo bài mới."}
    today = today_vn()
    done, notes = [], []
    for w, pts, why in hits:
        busy = _busy(session, client.id, w)
        if busy is not None:
            notes.append(_add_to(session, busy, assets, ACTOR))
            done.append({"id": busy.id, "bai": w.title[:120], "link": w.link})
            continue
        try:
            item = content_plan.create_update_from_web(session, user, client, w, None, "", today)
        except BusinessError as e:
            notes.append(f"\"{w.title[:80]}\": {e.message}")
            continue
        item.request_note = note_for(w, assets)
        _queue_write(item)
        _event(item, ACTOR, "Cập nhật ảnh mô tả cho bài",
               f"{user.full_name} tải {len(assets)} ảnh, khớp bài theo " + (", ".join(why) or "chữ mô tả") + ".")
        _task(session, client, plan_week_of(today), "BAI_SUA", f"content:{item.id}", item.title,
              f"Thêm {min(len(assets), MAX_PHOTOS)} ảnh chụp thật vào bài (khớp " + (", ".join(why) or "chữ mô tả")
              + ").", "Bài có ảnh thật đúng nội dung; theo dõi thời gian đọc và lượt gọi từ bài.", today,
              data={"nguon": "anh_cong_tai", "anh": [a.id for a in assets[:MAX_PHOTOS]]})
        done.append({"id": item.id, "bai": w.title[:120], "link": w.link})
    audit.log(session, user.id, "content.photo_update", client.id, assets=[a.id for a in assets],
              content_ids=[d["id"] for d in done])
    session.commit()
    if not done:
        return {"bai": [], "tin": "Không cập nhật được bài nào: " + "; ".join(notes)}
    names = "; ".join(f"\"{d['bai'][:70]}\"" for d in done)
    tin = (f"Đã giao {len(done)} bài thêm ảnh: {names}. Máy viết chèn ảnh xong, app nhắn Zalo trước rồi tự đăng "
           "theo mức tự đăng bài sửa (anh bấm Hoãn được).")
    extra = [n for n in notes if not n.startswith("thêm ")]
    if extra:
        tin += " Lưu ý: " + "; ".join(extra) + "."
    return {"bai": done, "tin": tin}


# ---------- Sau khi máy viết xong ----------

def listed(item: ContentItem) -> list[int]:
    """Mã ảnh đã giao cho bài (trong yêu cầu thêm), theo thứ tự."""
    if PHOTOS_HEAD not in (item.request_note or ""):
        return []
    tail = item.request_note.split(PHOTOS_HEAD, 1)[1]
    return list(dict.fromkeys(int(x) for x in _REF.findall(tail)))


def ensure(session: Session, item: ContentItem) -> int:
    """Bài có ảnh giao từ cổng tải: ảnh nào máy viết quên thì app tự đặt ở chỗ hợp nhất; ảnh bị gắn thẻ "Không đăng"
    (AI soi thấy giấy tờ, mặt khách...) thì bỏ khỏi bài. Không commit. Trả về số ảnh app tự đặt thêm."""
    from .inline_images import _clean_alt, _insert_at, suggest
    from .media_tagging import postable
    ids = listed(item)
    if not ids or item.channel != "WEB" or not (item.body or "").strip():
        return 0
    assets = {a.id: a for a in session.scalars(select(MediaAsset).where(MediaAsset.id.in_(ids),
                                                                         MediaAsset.client_id == item.client_id))}
    bad = {i for i in ids if i not in assets or not postable(assets[i])}
    if bad:
        lines = [x for x in item.body.split("\n")
                 if not ((m := markdown.IMG_LINE.match(x.strip())) and int(m.group(2)) in bad)]
        item.body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    have = {aid for aid, _ in markdown.image_refs(item.body)}
    n = 0
    for i in ids:
        if i in have or i in bad:
            continue
        a = assets[i]
        alt = _clean_alt(a.description or a.headline) or _clean_alt(item.title)
        # chỗ máy viết để [ẢNH: ...] mà chưa có ảnh: dùng chỗ đó trước
        key = suggest(item.body, " ".join([alt, *(a.tags or [])]))
        item.body = _insert_at(item.body, key, f"![{alt}](thu-vien:{a.id})")
        have.add(i)
        n += 1
    return n


# ---------- Trang tải báo xong một đợt ----------

def batch_finish(session: Session, user: User, client_id: int, form) -> dict:
    """Dùng chung cho cổng tải 8025 và trang Tải nhanh trong app: chạy phần sản phẩm (nếu có tick) rồi phần bài viết
    (nếu có tick). Trả {"trang_thai", "tin"} của phần sản phẩm và {"tin_bai", "bai"} của phần bài viết."""
    from . import product_intake
    out: dict = {}
    intake = str(form.get("intake", "") or "")[:40]
    model_text, title = str(form.get("product", "") or ""), str(form.get("title", "") or "")
    if intake:
        out = product_intake.finish(session, user, client_id, intake, model_text, title)
    if str(form.get("posts", "") or "") == "1":
        r = finish(session, user, client_id, parse_ids(str(form.get("asset_ids", "") or "")), model_text, title)
        out["tin_bai"], out["bai"] = r["tin"], r["bai"]
    return out
