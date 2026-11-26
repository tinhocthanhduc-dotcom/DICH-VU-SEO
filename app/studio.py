"""Xưởng ảnh và Thư viện: làm ảnh ngoài bài, theo từng khách, duyệt một lần rồi dùng lại.

Quy trình một phiếu (Đợt A: máy làm hết phần lặp lại, xem studio_auto.py):
1. Chọn khách, nguồn (sản phẩm / bài trên web, bài trong app, chủ đề tự do) và chỗ đăng → app chọn mẫu, cỡ.
2. Máy tự làm: tìm ảnh hợp trong Thư viện, ghép thử ngay; AI trên Z2 soạn chữ, chọn ảnh hoặc nhờ Codex vẽ;
   ảnh AI vẽ thì AI soát lại, lỗi thì tự vẽ lại (tối đa 2 lượt).
3. Người xem ảnh: được thì bấm một nút (khách nội bộ: Duyệt và đưa lên web), chưa được thì đổi ảnh, sửa chữ,
   đổi mẫu / cỡ (cỡ có sẵn theo chỗ đăng hoặc tùy chỉnh) hoặc bảo AI làm lại.
4. Khách ngoài: Nhóm duyệt → gửi khách một link gộp nhiều phiếu. Khách duyệt thì ảnh vào Thư viện (Sẵn dùng).
"""
import json
import hashlib
import re
import secrets
from collections import Counter
from datetime import date, datetime, timezone

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session, object_session

from . import audit, markdown, permissions
from .clients import get_client, plain
from .content import get_item, wordpress_for
from .errors import BusinessError
from .images import (NO_TEXT, RETIRED, TEMPLATES, _clean, _design, _load, _remove, _save, check_text, custom_size, path_of,
                     save_photo, size_dims, size_name)
from .image_render import render
from .image_specs import parse_specs, specs_from_product
from .models import (MEDIA_PURPOSES, MEDIA_SOURCES, MEDIA_STATUSES, WEB_SLOTS, BrandProfile, ContentItem, MediaAsset,
                     ContentImage, MediaProject, MediaReview, User)

EDITABLE = {"DRAFT", "TEAM_OK", "CHANGES"}
HEADLINE_SOFT = 70   # chữ lớn dài hơn thì vẫn ghép được nhưng nhỏ, khó đọc trên điện thoại
MIN_PHOTO = 800      # cạnh ngắn ảnh gốc nhỏ hơn thì ảnh ghép bị mờ
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(p: MediaProject, actor: str, action: str, note: str = "") -> None:
    p.history = [{"at": _now(), "actor": actor, "action": action, "note": note}] + list(p.history or [])


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def _first_sentence(text: str, limit: int = 110) -> str:
    text = " ".join(markdown.to_text(re.sub(r"<[^>]+>", " ", text or "")).split())
    if not text:
        return ""
    first = _SENTENCE.split(text)[0]
    if len(first) > limit:
        first = first[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return first


def _default_tag(template: str, title: str) -> str:
    from .studio_auto import _is_offer
    return "Ưu đãi" if _is_offer(title) and template not in NO_TEXT else TEMPLATES[template][3]


def _default_template(source_type: str, title: str, purpose: str = "FACEBOOK") -> str:
    from .studio_auto import default_template
    return default_template(source_type, title, purpose)


# ---------- Bước 1–2: tạo phiếu ----------

def get_project(session: Session, user: User, project_id: int) -> MediaProject:
    p = session.get(MediaProject, project_id)
    if p is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy phiếu làm ảnh.", status=404)
    get_client(session, user, p.client_id)  # kiểm tra quyền xem khách
    return p


def _new(client_id: int, actor: str, source_type: str, title: str, text: str = "", ref: str = "", url: str = "",
         purpose: str = "FACEBOOK") -> MediaProject:
    if source_type not in MEDIA_SOURCES:
        raise BusinessError("BAD_SOURCE", "Chọn nguồn nội dung.")
    title = " ".join((title or "").split())[:300]
    if not title:
        raise BusinessError("TITLE_REQUIRED", "Cần tên sản phẩm hoặc chủ đề.")
    purpose = purpose if purpose in MEDIA_PURPOSES else "FACEBOOK"
    template = _default_template(source_type, title, purpose)
    p = MediaProject(client_id=client_id, source_type=source_type, source_ref=(ref or "")[:60], source_title=title,
                     source_text=(text or "").strip()[:5000], source_url=(url or "")[:500], purpose=purpose,
                     template=template, sizes=list(MEDIA_PURPOSES[purpose][1]), tag=_default_tag(template, title),
                     show_phone=True, status="DRAFT", history=[], created_by=actor, qc={}, ai_tries=0)
    _log(p, actor, f"Tạo phiếu từ {MEDIA_SOURCES[source_type].lower()}")
    return p


def create_project(session: Session, user: User, client_id: int, source_type: str, title: str = "", text: str = "",
                   content_id: int | None = None, purpose: str = "FACEBOOK", auto: bool = True) -> MediaProject:
    """Tạo phiếu rồi để máy tự làm (auto): chọn ảnh, ghép thử, giao AI soạn chữ. auto=False: chỉ tạo phiếu trống."""
    client = get_client(session, user, client_id)
    ref = ""
    if source_type == "BAI_VIET":
        if not content_id:
            raise BusinessError("CONTENT_REQUIRED", "Chọn bài viết làm nguồn.")
        item = get_item(session, user, content_id)
        if item.client_id != client.id:
            raise BusinessError("NOT_FOUND", "Bài này không thuộc khách đã chọn.", status=404)
        title, text, ref = item.title, item.meta_description + "\n\n" + item.body, str(item.id)
    elif source_type in ("SAN_PHAM", "BAI_WEB"):
        raise BusinessError("USE_WEB", "Sản phẩm và bài trên web chọn ở danh sách lấy từ web khách.")
    p = _new(client.id, user.full_name, source_type, title, text, ref, purpose=purpose)
    p.headline, p.subline = suggestions(p, client)[0]
    session.add(p)
    if auto:
        from .studio_auto import autoplan
        autoplan(session, p)
    session.commit()
    return p


def products(session: Session, user: User, client_id: int, search: str = "", http=None) -> list[dict]:
    client = get_client(session, user, client_id)
    return wordpress_for(session, client.id, http).products(search)


def create_from_products(session: Session, user: User, client_id: int, chosen: list[dict], purpose: str = "FACEBOOK",
                         http=None, auto: bool = True) -> list[MediaProject]:
    """Làm hàng loạt: mỗi sản phẩm một phiếu, cùng mẫu và cỡ; ảnh sản phẩm tải về làm tư liệu gốc, máy tự làm tiếp."""
    client = get_client(session, user, client_id)
    if not chosen:
        raise BusinessError("NOTHING_CHOSEN", "Chọn ít nhất một sản phẩm.")
    if len(chosen) > 30:
        raise BusinessError("TOO_MANY", "Mỗi lượt tối đa 30 sản phẩm.")
    wp = None
    made = []
    for row in chosen:
        p = _new(client.id, user.full_name, "SAN_PHAM", row.get("name", ""), row.get("text", ""), row.get("id", ""),
                 row.get("url", ""), purpose)
        p.headline, p.subline = suggestions(p, client)[0]
        p.specs = parse_specs(row.get("specs", ""))
        image_url = (row.get("image") or "").strip()
        if image_url:
            try:
                wp = wp or wordpress_for(session, client.id, http)
                p.photo1 = save_photo(client.id, wp.fetch_image(image_url), "ảnh sản phẩm")
                session.add(MediaAsset(client_id=client.id, kind="GOC", file=p.photo1, headline=p.source_title,
                                       description=f"Ảnh sản phẩm {p.source_title} (từ web)",
                                       tags=["Sản phẩm", p.source_title[:80]], status="READY",
                                       created_by=user.full_name))
            except BusinessError as e:
                _log(p, user.full_name, "Không tải được ảnh sản phẩm", e.message)
        session.add(p)
        if auto:
            from .studio_auto import autoplan
            autoplan(session, p)
        made.append(p)
    session.commit()
    return made


# ---------- Bước 3: chữ ----------

def suggestions(p: MediaProject, client=None) -> list[tuple[str, str]]:
    """3 phương án chữ lớn + dòng phụ, lấy từ nguồn và hồ sơ thương hiệu. Không gọi AI, không tốn lượt."""
    client = client or p.client
    brand = client.brand or BrandProfile()
    title = p.source_title
    short = title if len(title) <= HEADLINE_SOFT else title[:HEADLINE_SOFT].rsplit(" ", 1)[0]
    first = _first_sentence(p.source_text)
    point = next((ln.strip(" -•\t") for ln in (brand.selling_points or "").splitlines() if ln.strip(" -•\t")), "")
    areas = ", ".join((brand.areas or [])[:3])
    options = [
        (short, first),
        (short, point),
        (short, f"Phục vụ {areas}" if areas else client.name),
    ]
    out: list[tuple[str, str]] = []
    for h, s in options:
        h, s = _clean(h, 200), _clean(s, 300)
        if h and (h, s) not in out:
            out.append((h, s))
    return out[:3] or [(short, "")]


# ---------- Bước 4–5: ảnh gốc, ghép thử ----------

def _need_editable(p: MediaProject) -> None:
    if p.status not in EDITABLE:
        raise BusinessError("LOCKED", f"Phiếu đang ở bước \"{MEDIA_STATUSES[p.status]}\". "
                                      "Đưa về đang làm rồi mới sửa." if p.status != "DONE" else
                                      "Phiếu đã vào thư viện. Bấm \"Làm bản mới từ phiếu này\" để sửa.")


def _drop_previews(session: Session, p: MediaProject) -> None:
    for a in [a for a in p.assets if a.status == "DRAFT" and a.kind == "ANH"]:
        p.assets.remove(a)
        session.delete(a)
        _remove(a.file)


def _back_to_draft(session: Session, p: MediaProject, actor: str, action: str) -> None:
    if p.status == "TEAM_OK":
        p.status = "DRAFT"
        action += " (phiếu quay về Đang làm)"
    _drop_previews(session, p)
    _log(p, actor, action)


def _raw_asset(session: Session, client_id: int, asset_id: int) -> MediaAsset:
    a = session.get(MediaAsset, asset_id)
    if a is None or a.client_id != client_id or a.status == "DRAFT":
        raise BusinessError("NOT_FOUND", "Không thấy ảnh trong thư viện của khách này.", status=404)
    return a


def _same_file(a: str, b: str) -> bool:
    try:
        pa, pb = path_of(a), path_of(b)
        return pa.stat().st_size == pb.stat().st_size and pa.read_bytes() == pb.read_bytes()
    except (OSError, BusinessError):
        return False


def save_raw(session: Session, client_id: int, actor: str, data: bytes, label: str, title: str = "",
             reuse: bool = False) -> MediaAsset:
    """Lưu ảnh gốc vào Thư viện. `reuse`: ảnh y hệt đã có (vd. bấm "Làm lại ảnh này" nhiều lần) thì dùng lại."""
    rel = save_photo(client_id, data, label)
    if reuse:
        with session.no_autoflush:
            olds = session.scalars(select(MediaAsset).where(
                MediaAsset.client_id == client_id, MediaAsset.kind == "GOC", MediaAsset.status == "READY",
                MediaAsset.parent_id.is_(None)).order_by(MediaAsset.id.desc()).limit(300)).all()
        for old in olds:
            if _same_file(old.file, rel):
                _remove(rel)
                return old
    a = MediaAsset(client_id=client_id, kind="GOC", file=rel, headline=title[:200],
                   description=(title or "Ảnh chụp tải lên")[:500], tags=[], status="READY", created_by=actor)
    session.add(a)
    return a


def update_project(session: Session, user: User, project_id: int, form: dict[str, str],
                   photo1: bytes | None = None, photo2: bytes | None = None) -> MediaProject:
    """Lưu bước 2–4: mục đích, mẫu, cỡ, chữ, ảnh gốc. Sửa gì thì bản ghép thử cũ bị bỏ để không duyệt nhầm."""
    p = get_project(session, user, project_id)
    _need_editable(p)
    template = p.template if p.set_slot else form.get("template", p.template)  # ảnh trong bộ: mẫu cố định theo ô
    if template not in TEMPLATES:
        raise BusinessError("BAD_TEMPLATE", "Chọn mẫu ảnh.")
    if template in RETIRED and template != p.template:
        raise BusinessError("BAD_TEMPLATE", f"Mẫu \"{TEMPLATES[template][0]}\" đã bỏ, chọn mẫu khác.")
    sizes = [s for s in dict.fromkeys(form.get("sizes", p.sizes) or []) if size_dims(s)]
    if str(form.get("custom_w", "")).strip() or str(form.get("custom_h", "")).strip():
        sizes = list(dict.fromkeys(sizes + [custom_size(form.get("custom_w", ""), form.get("custom_h", ""))]))
    if not sizes:
        raise BusinessError("BAD_SIZE", "Chọn ít nhất một cỡ ảnh.")
    if len(sizes) > 6:
        raise BusinessError("BAD_SIZE", "Mỗi phiếu tối đa 6 cỡ ảnh.")
    headline = _clean(form.get("headline", p.headline), 200)
    subline, tag = _clean(form.get("subline", p.subline), 300), _clean(form.get("tag", p.tag), 60)
    if not headline and template not in NO_TEXT:
        raise BusinessError("HEADLINE_REQUIRED", "Cần dòng chữ lớn (tên sản phẩm, tên lỗi hoặc tiêu đề).")
    if template not in NO_TEXT:  # mẫu không in chữ lên ảnh (ảnh 01 nền trắng): tên dài có "2.6k" cũng không sao
        check_text(p, headline, subline, tag)
    if "specs" in form:
        specs = parse_specs(str(form.get("specs", "")))
        check_text(p, *(v for row in specs for v in row))
        p.specs = specs
    elif template == "THONG_SO" and not p.specs:  # vừa đổi sang mẫu thông số: thử đọc "Nhãn: giá trị" trong mô tả
        p.specs = specs_from_product([], p.source_text)
    if "maker" in form:
        p.maker = _clean(form.get("maker", ""), 40)
    if "frame" in form:  # khung Sửa nhanh: chuỗi JSON từ màn phiếu, trống = bỏ chỉnh tay
        from .image_frame import clean_frame
        try:
            raw = json.loads(str(form.get("frame") or "{}"))
        except ValueError:
            raise BusinessError("BAD_FRAME", "Không đọc được chỉnh sửa ảnh, thử lại.")
        p.frame = clean_frame(raw) if raw else {}
    purpose = form.get("purpose", p.purpose)
    p.purpose = purpose if purpose in MEDIA_PURPOSES else p.purpose
    p.template, p.sizes, p.headline, p.subline, p.tag = template, sizes, headline, subline, tag
    old_photo = p.photo1
    p.show_phone = form.get("show_phone", "1" if p.show_phone else "") == "1"
    for slot, data in (("photo1", photo1), ("photo2", photo2)):
        pick = form.get(f"{slot}_asset", "")
        if data:
            setattr(p, slot, save_raw(session, p.client_id, user.full_name, data, "ảnh gốc", p.source_title).file)
        elif pick == "none":
            setattr(p, slot, "")
        elif pick.isdigit():
            setattr(p, slot, _raw_asset(session, p.client_id, int(pick)).file)
    if p.photo1 != old_photo:
        p.qc = {}
        if p.set_slot:
            from .product_sets import remember_photo
            remember_photo(session, p)
        if "frame" not in form:
            p.frame = {}  # đổi ảnh thì bỏ chỉnh tay của ảnh cũ
    _back_to_draft(session, p, user.full_name, "Sửa chữ / ảnh")
    session.commit()
    return p


def set_purpose(session: Session, user: User, project_id: int, purpose: str) -> MediaProject:
    """Bấm một chỗ đăng (ảnh đại diện, banner, story…): đổi cỡ và mẫu theo gợi ý rồi ghép lại ngay."""
    from .studio_auto import _try_render, apply_purpose
    p = get_project(session, user, project_id)
    _need_editable(p)
    if p.set_slot:
        raise BusinessError("SET_FIXED", "Ảnh trong bộ ảnh sản phẩm giữ cỡ 1080×1080 và mẫu theo ô, không đổi chỗ đăng.")
    apply_purpose(p, purpose)
    _back_to_draft(session, p, user.full_name, f"Đổi chỗ đăng: {MEDIA_PURPOSES[purpose][0]}")
    _try_render(session, p, user.full_name)
    session.commit()
    return p


def render_preview(session: Session, p: MediaProject, actor: str) -> list[MediaAsset]:
    """Ghép ảnh ở mọi cỡ đã chọn (bản thử, chưa vào thư viện)."""
    _need_editable(p)
    need = TEMPLATES[p.template][2]
    if need >= 1 and not p.photo1 or need >= 2 and not p.photo2:
        raise BusinessError("PHOTO_REQUIRED", f"Mẫu \"{TEMPLATES[p.template][0]}\" cần {need} ảnh chụp.")
    if not p.headline and p.template not in NO_TEXT:
        raise BusinessError("HEADLINE_REQUIRED", "Cần dòng chữ lớn.")
    if p.set_slot == "03" and not p.specs:
        raise BusinessError("NO_SPECS", "Ảnh 03 chưa có thông số: vào trang bộ ảnh, tick \"Đã xác nhận\" các dòng thông số "
                                        "rồi bấm lưu, máy tự ghép lại.")
    if p.template not in NO_TEXT:
        check_text(p, p.headline, p.subline, p.tag)
    _drop_previews(session, p)
    _cut_later(p)
    made = []
    for size in p.sizes:
        out = render(_design(p, p.template, size, p.headline, p.subline, p.tag, p.show_phone, p.photo1, p.photo2,
                             p.background if p.template in ("SP_NEN", "THONG_SO") else ""))
        a = MediaAsset(client_id=p.client_id, kind="ANH", template=p.template, size=size,
                       file=_save(out, p.client_id, "anh", "PNG" if p.set_slot else "JPEG"), headline=p.headline,
                       status="DRAFT", created_by=actor)
        p.assets.append(a)
        made.append(a)
    _log(p, actor, f"Ghép thử {len(made)} cỡ")
    return made


def _cut_later(p: MediaProject) -> None:
    """Mẫu sản phẩm mà ảnh chưa tách nền: tách ở nền sau (mô hình mất vài giây), xong tự ghép lại phiếu."""
    from . import cutout
    from .images import CUT_TEMPLATES
    from .images import keep_original
    if p.template not in CUT_TEMPLATES or not cutout.slow() or cutout.state(p.photo1) != "new" \
            or keep_original(p.template, p.photo1):
        return
    pid, rel = p.id, p.photo1

    def start(*_):
        if cutout.state(rel) == "new":
            cutout.warm(rel, lambda: _rerender_after_cut(pid, rel))
    session = object_session(p)
    if session is None:
        start()
    else:  # chờ phiếu lưu xong mới tách, kẻo bản ghép lại chạy trước bản ghép thử của chính lượt này
        event.listen(session, "after_commit", start, once=True)


def _rerender_after_cut(project_id: int, rel: str) -> None:
    from .db import new_session
    with new_session() as session:
        p = session.get(MediaProject, project_id)
        if p is None or p.status != "DRAFT" or p.photo1 != rel:
            return
        try:
            render_preview(session, p, "Máy")
            _log(p, "Máy", "Tách nền ảnh sản phẩm xong, ghép lại")
            session.commit()
        except BusinessError:
            session.rollback()


def preview(session: Session, user: User, project_id: int) -> MediaProject:
    p = get_project(session, user, project_id)
    render_preview(session, p, user.full_name)
    session.commit()
    return p


def previews(p: MediaProject) -> list[MediaAsset]:
    return [a for a in p.assets if a.kind == "ANH"]


# ---------- Bước 6: máy tự kiểm ----------

def checks(p: MediaProject) -> list[tuple[str, str]]:
    from .studio_auto import checks_for
    return checks_for(p)


def ready_to_send(p: MediaProject) -> bool:
    done = {a.size for a in previews(p)}
    return bool(done) and not set(p.sizes) - done


# ---------- Duyệt ----------

def team_approve(session: Session, user: User, project_id: int) -> MediaProject:
    p = get_project(session, user, project_id)
    permissions.require_approve(session, user, f"media:{p.id}")
    if p.status != "DRAFT":
        raise BusinessError("BAD_STEP", f"Phiếu đang ở bước \"{MEDIA_STATUSES[p.status]}\".")
    if not ready_to_send(p):
        raise BusinessError("NO_PREVIEW", "Ghép thử đủ các cỡ đã chọn rồi mới duyệt.")
    p.status = "TEAM_OK"
    _log(p, user.full_name, "Nhóm duyệt")
    session.commit()
    return p


def send_to_client(session: Session, user: User, client_id: int, project_ids: list[int]) -> MediaReview:
    """Gộp các phiếu Nhóm đã duyệt của một khách vào một link duyệt."""
    client = get_client(session, user, client_id)
    permissions.require_approve(session, user, "")
    rows = session.scalars(select(MediaProject).where(MediaProject.client_id == client.id,
                                                      MediaProject.id.in_(project_ids or [0]),
                                                      MediaProject.status == "TEAM_OK")).all()
    if not rows:
        raise BusinessError("NOTHING_CHOSEN", "Chọn ít nhất một phiếu đã được nhóm duyệt.")
    review = MediaReview(client_id=client.id, token=secrets.token_urlsafe(24), created_by=user.full_name)
    session.add(review)
    for p in rows:
        p.status, p.review, p.client_feedback = "CLIENT_REVIEW", review, ""
        _log(p, user.full_name, "Gửi khách duyệt (link gộp)")
    audit.log(session, user.id, "media.send_review", client.id, projects=[p.id for p in rows])
    session.commit()
    return review


def _finish(p: MediaProject, actor: str, action: str, note: str = "") -> None:
    """Duyệt xong: bản ghép thử thành ảnh Sẵn dùng trong Thư viện, có nhãn và câu mô tả để tìm, để AI chọn."""
    p.status = "DONE"
    tags = [MEDIA_SOURCES[p.source_type], TEMPLATES[p.template][0], p.source_title[:80]]
    desc = _clean(f"{p.headline}. {p.subline}" if p.subline else p.headline, 500)
    for a in previews(p):
        if a.status == "DRAFT":
            a.status, a.description = "READY", desc
            a.tags = tags + [size_name(a.size)]
    _log(p, actor, action, note)


def approve_on_behalf(session: Session, user: User, project_id: int, note: str) -> MediaProject:
    p = get_project(session, user, project_id)
    permissions.require_approve(session, user, f"media:{p.id}")
    if p.status not in ("TEAM_OK", "CLIENT_REVIEW"):
        raise BusinessError("BAD_STEP", "Nhóm duyệt trước rồi mới ghi nhận khách duyệt.")
    note = (note or "").strip()
    if not note and p.client.package != "NOI_BO":
        raise BusinessError("NOTE_REQUIRED", "Ghi rõ khách duyệt bằng cách nào, ví dụ: \"Anh Nam duyệt qua Zalo 10/12\".")
    _finish(p, user.full_name, "Ghi nhận khách đã duyệt, ảnh vào thư viện", note or "Khách nội bộ")
    session.commit()
    return p


def back_to_draft(session: Session, user: User, project_id: int) -> MediaProject:
    p = get_project(session, user, project_id)
    if p.status not in ("TEAM_OK", "CLIENT_REVIEW", "CHANGES"):
        raise BusinessError("BAD_STEP", "Phiếu không ở bước đưa về được.")
    p.status, p.review = "DRAFT", None
    _log(p, user.full_name, "Đưa về đang làm")
    session.commit()
    return p


def review_by_token(session: Session, token: str) -> MediaReview:
    r = session.scalar(select(MediaReview).where(MediaReview.token == token)) if token else None
    if r is None:
        raise BusinessError("NOT_FOUND", "Đường link duyệt không còn hiệu lực. Liên hệ người gửi để lấy link mới.",
                            status=404)
    return r


def client_decide(session: Session, token: str, project_id: int, approve: bool, name: str,
                  feedback: str) -> MediaProject:
    review = review_by_token(session, token)
    p = next((x for x in review.projects if x.id == project_id), None)
    if p is None or p.status != "CLIENT_REVIEW":
        raise BusinessError("BAD_STEP", "Ảnh này không còn chờ duyệt.")
    name = " ".join((name or "").split())[:120] or "Khách"
    feedback = (feedback or "").strip()
    if approve:
        _finish(p, f"{name} (khách)", "Khách duyệt qua link, ảnh vào thư viện", feedback)
    else:
        if not feedback:
            raise BusinessError("FEEDBACK_REQUIRED", "Anh/chị ghi giúp cần sửa chỗ nào.")
        p.status, p.client_feedback = "CHANGES", feedback
        _log(p, f"{name} (khách)", "Khách yêu cầu sửa", feedback)
    session.commit()
    return p


def duplicate(session: Session, user: User, project_id: int) -> MediaProject:
    """Làm bản mới từ phiếu cũ (đổi chữ, thêm cỡ): ảnh đã duyệt giữ nguyên trong thư viện."""
    src = get_project(session, user, project_id)
    p = MediaProject(client_id=src.client_id, source_type=src.source_type, source_ref=src.source_ref,
                     source_title=src.source_title, source_text=src.source_text, source_url=src.source_url,
                     purpose=src.purpose, template=src.template, sizes=list(src.sizes), tag=src.tag,
                     headline=src.headline, subline=src.subline, show_phone=src.show_phone, photo1=src.photo1,
                     specs=list(src.specs or []), maker=src.maker, frame=dict(src.frame or {}),
                     photo2=src.photo2, background=src.background, status="DRAFT", history=[], qc={}, ai_tries=0,
                     created_by=user.full_name)
    _log(p, user.full_name, f"Làm bản mới từ phiếu #{src.id}")
    session.add(p)
    session.commit()
    return p


def delete_project(session: Session, user: User, project_id: int) -> int:
    p = get_project(session, user, project_id)
    if p.status == "DONE":
        raise BusinessError("LOCKED", "Phiếu đã vào thư viện. Muốn bỏ ảnh thì bấm Ngừng dùng trong Thư viện.")
    client_id = p.client_id
    _drop_previews(session, p)
    session.delete(p)
    session.commit()
    return client_id


def list_projects(session: Session, user: User, client_id: int | None = None, status: str = "") -> list[MediaProject]:
    from .clients import list_clients
    ids = [c.id for c in list_clients(session, user)]
    if client_id:
        ids = [i for i in ids if i == client_id]
    stmt = select(MediaProject).where(MediaProject.client_id.in_(ids or [0]))
    if status:
        stmt = stmt.where(MediaProject.status == status)
    return session.scalars(stmt.order_by(MediaProject.updated_at.desc(), MediaProject.id.desc()).limit(300)).all()


# ---------- Thư viện ----------

def library(session: Session, user: User, client_id: int, kind: str = "ANH", q: str = "",
            show_retired: bool = False) -> list[MediaAsset]:
    client = get_client(session, user, client_id)
    statuses = MediaAsset.status.in_(["READY", "RETIRED"] if show_retired else ["READY"])
    if kind == "VID":  # video đang nén hoặc nén lỗi cũng hiện để biết
        statuses = statuses | ((MediaAsset.status == "DRAFT") & (MediaAsset.proc != ""))
    stmt = select(MediaAsset).where(MediaAsset.client_id == client.id, MediaAsset.kind == kind, statuses)
    rows = session.scalars(stmt.order_by(MediaAsset.id.desc()).limit(500)).all()
    if q.strip():
        needle = plain(q.strip())
        rows = [a for a in rows if needle in plain(" ".join([a.headline, a.description, *a.tags]))]
    return rows


def raw_choices(session: Session, client_id: int, limit: int = 60) -> list[MediaAsset]:
    """Ảnh chọn được làm ảnh gốc: tư liệu gốc và thành phẩm đã duyệt trong Thư viện của khách."""
    return session.scalars(select(MediaAsset).where(MediaAsset.client_id == client_id,
                                                    MediaAsset.kind.in_(["GOC", "ANH"]),
                                                    MediaAsset.status == "READY")
                           .order_by(MediaAsset.id.desc()).limit(limit)).all()


PICK_LIMIT = 600


def _head_tail(rel: str) -> bytes:
    try:
        with open(path_of(rel), "rb") as f:
            head = f.read(8192)
            f.seek(max(f.seek(0, 2) - 8192, 0))
            return hashlib.sha1(head + f.read(8192)).digest()
    except (OSError, BusinessError):
        return rel.encode()


def pick_choices(session: Session, client_id: int, kind: str = "", item_id: str = "",
                 name: str = "") -> list[dict]:
    """Ảnh cho hộp chọn Thư viện ở trang ảnh trên web.

    Bỏ ảnh trùng (cùng một file ảnh lưu nhiều lần: cùng dung lượng và cùng đầu, đuôi file), ảnh của chính sản phẩm / bài này
    lên đầu: ảnh từ phiếu làm cho nó, hoặc tên nó có trong tiêu đề, mô tả ảnh. Mỗi dòng {a, same, dups, size}.
    """
    rows = session.scalars(select(MediaAsset).where(MediaAsset.client_id == client_id,
                                                    MediaAsset.kind.in_(["GOC", "ANH"]),
                                                    MediaAsset.status == "READY")
                           .order_by(MediaAsset.id.desc()).limit(PICK_LIMIT)).all()
    mine = set()
    if item_id:
        mine = set(session.scalars(select(MediaProject.id).where(
            MediaProject.client_id == client_id,
            ((MediaProject.target_kind == kind) & (MediaProject.target_id == str(item_id)))
            | ((MediaProject.source_ref == str(item_id))
               & (MediaProject.source_type == ("SAN_PHAM" if kind == "PRODUCT" else "BAI_WEB"))))))
    needle = plain(name or "").strip()
    out, seen = [], {}
    for a in rows:
        try:
            nbytes = path_of(a.file).stat().st_size
        except (OSError, BusinessError):
            continue  # file ảnh không còn trên máy chủ
        same = bool(a.project_id in mine or (needle and len(needle) >= 6
                                             and needle in plain(f"{a.headline} {a.description}")))
        out.append({"a": a, "same": same, "dups": 0, "key": nbytes})
    sizes = Counter(r["key"] for r in out)
    for r in out:  # cùng dung lượng: so thêm đầu + đuôi file cho chắc (chỉ đọc 16 KB mỗi ảnh)
        if sizes[r["key"]] > 1:
            r["key"] = (r["key"], _head_tail(r["a"].file))
    out.sort(key=lambda r: (not r["same"], -r["a"].id))
    kept = []
    for r in out:
        first = seen.get(r["key"])
        if first is not None:
            first["dups"] += 1
            first["same"] = first["same"] or r["same"]
            continue
        seen[r["key"]] = r
        kept.append(r)
    kept.sort(key=lambda r: (not r["same"], -r["a"].id))
    return kept


def get_asset(session: Session, user: User, asset_id: int) -> MediaAsset:
    a = session.get(MediaAsset, asset_id)
    if a is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy ảnh.", status=404)
    get_client(session, user, a.client_id)
    return a


def update_asset(session: Session, user: User, asset_id: int, description: str, tags: str,
                 expires_on: str = "") -> MediaAsset:
    a = get_asset(session, user, asset_id)
    if a.status == "DRAFT":
        raise BusinessError("LOCKED", "Ảnh thử chưa duyệt, sửa ở phiếu làm ảnh.")
    a.description = _clean(description, 500)
    a.tags = [t[:80] for t in dict.fromkeys(x.strip() for x in re.split(r"[,\n]", tags or "")) if t][:20]
    try:
        a.expires_on = date.fromisoformat(expires_on.strip()) if (expires_on or "").strip() else None
    except ValueError:
        raise BusinessError("BAD_DATE", "Sai định dạng ngày hết hạn.")
    session.commit()
    return a


def set_asset_status(session: Session, user: User, asset_id: int, active: bool) -> MediaAsset:
    a = get_asset(session, user, asset_id)
    if a.status == "DRAFT":
        raise BusinessError("LOCKED", "Ảnh thử chưa duyệt.")
    a.status = "READY" if active else "RETIRED"
    session.commit()
    return a


LIB_BULK = {"NGUNG": "Ngừng dùng", "DUNG_LAI": "Dùng lại", "XOA": "Xóa hẳn"}
LIB_BULK_MAX = 200


def _lib_assets(session: Session, user: User, client_id: int, ids: list[int]) -> list[MediaAsset]:
    client = get_client(session, user, client_id)
    ids = list(dict.fromkeys(i for i in ids if i))[:LIB_BULK_MAX]
    if not ids:
        raise BusinessError("NO_PICK", "Chưa chọn ảnh nào.")
    # Video nén lỗi (còn ở bản thử) vẫn chọn được để xóa.
    return session.scalars(select(MediaAsset).where(MediaAsset.client_id == client.id, MediaAsset.id.in_(ids),
                                                    (MediaAsset.status != "DRAFT") | (MediaAsset.proc == "LOI"))
                           .order_by(MediaAsset.id.desc())).all()


def assets_in_use(session: Session, client_id: int, assets: list[MediaAsset]) -> dict[int, str]:
    """Ảnh nào đang được dùng (không xóa hẳn được) và vì sao: đã lên web, nằm trong bài, làm ảnh gốc của phiếu…"""
    out: dict[int, str] = {}
    files = {a.file for a in assets}
    refs: set[int] = set()
    for body, featured in session.execute(select(ContentItem.body, ContentItem.featured_ref)
                                          .where(ContentItem.client_id == client_id)):
        refs.update(int(x) for x in re.findall(r"thu-vien:(\d+)", f"{body or ''} {featured or ''}"))
    used_files = set()
    for row in session.execute(select(MediaProject.photo1, MediaProject.photo2, MediaProject.background)
                               .where(MediaProject.client_id == client_id)):
        used_files.update(f for f in row if f in files)
    pending = {p.id for p in session.scalars(select(MediaProject).where(
        MediaProject.client_id == client_id, MediaProject.target_kind != "",
        MediaProject.id.in_([a.project_id for a in assets if a.project_id])))
        if not p.replaced}
    for a in assets:
        if a.id in refs:
            out[a.id] = "đang nằm trong bài viết"
        elif a.wp_media_id or (a.used_count or 0) > 0:
            out[a.id] = "đã đăng lên web"
        elif a.content_image_id:
            out[a.id] = "là ảnh của một bài"
        elif a.file in used_files:
            out[a.id] = "là ảnh gốc của phiếu làm ảnh"
        elif a.project_id in pending:
            out[a.id] = "chờ thay lên web"
    return out


def library_bulk(session: Session, user: User, client_id: int, action: str, ids: list[int]) -> tuple[int, list[str]]:
    """Chọn nhiều ảnh trong Thư viện: Ngừng dùng / Dùng lại / Xóa hẳn (chỉ Chủ).

    Xóa hẳn chỉ xóa ảnh không còn dùng ở đâu; ảnh đang dùng thì chuyển sang Ngừng dùng và báo lại lý do.
    Trả (số ảnh đã làm, danh sách ghi chú ảnh bỏ qua / chỉ ngừng dùng)."""
    if action not in LIB_BULK:
        raise BusinessError("BAD_ACTION", "Không rõ thao tác.")
    rows = _lib_assets(session, user, client_id, ids)
    picked = [a.id for a in rows]
    notes: list[str] = []
    done = 0
    if action in ("NGUNG", "DUNG_LAI"):
        for a in rows:
            if a.proc:  # video nén lỗi: chỉ xóa được
                continue
            a.status = "RETIRED" if action == "NGUNG" else "READY"
            done += 1
    else:
        _owner(user)
        busy = assets_in_use(session, client_id, rows)
        for a in rows:
            if a.id in busy:
                a.status = "RETIRED"
                notes.append(f"#{a.id} {busy[a.id]} (đã chuyển Ngừng dùng)")
                continue
            rel = a.file
            for child in session.scalars(select(MediaAsset).where(MediaAsset.parent_id == a.id)):
                child.parent_id = None
            session.delete(a)
            session.flush()
            if not file_in_use(session, rel) and not session.scalar(
                    select(func.count()).select_from(ContentImage).where(ContentImage.file == rel)):
                if a.kind == "VID":
                    from .field_media import remove_files
                    remove_files(rel)
                else:
                    _remove(rel)
                    _remove(rel.rsplit(".", 1)[0] + "-nho.jpg")
            done += 1
    audit.log(session, user.id, "media.library_bulk", client_id, thao_tac=action, ids=picked,
              done=done, notes=notes[:20])
    session.commit()
    return done, notes


def zip_assets(session: Session, user: User, client_id: int, ids: list[int]) -> tuple[bytes, int]:
    """Gói các ảnh tải về được (ảnh gốc, ảnh đã duyệt) thành một file zip."""
    import io
    import zipfile
    rows = [a for a in _lib_assets(session, user, client_id, ids) if can_download(a)]
    if not rows:
        raise BusinessError("NOT_APPROVED", "Không có ảnh nào tải về được trong các ảnh đã chọn.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for a in rows:
            try:
                z.write(path_of(a.file), download_name(a))
            except (OSError, BusinessError):
                continue
    return buf.getvalue(), len(rows)


def upload_raw(session: Session, user: User, client_id: int, files: list[bytes], title: str = "") -> int:
    client = get_client(session, user, client_id)
    if not files:
        raise BusinessError("NO_FILE", "Chưa chọn ảnh.")
    for i, data in enumerate(files[:20], 1):
        save_raw(session, client.id, user.full_name, data, f"ảnh {i}", _clean(title, 200))
    session.commit()
    return min(len(files), 20)


def can_download(a: MediaAsset) -> bool:
    if a.kind == "VID":
        return a.status in ("READY", "RETIRED") and not a.proc
    if a.kind == "GOC" and a.parent_id:  # ảnh đã sửa tay (có thể thêm chữ): phải qua phiếu duyệt mới tải về đăng
        return False
    return a.kind == "GOC" or a.status in ("READY", "RETIRED")


def download_name(a: MediaAsset) -> str:
    if a.kind == "VID":
        return f"{a.client.code}-video{a.id}.mp4"
    return f"{a.client.code}-thuvien{a.id}" + (f"-{a.size.lower()}" if a.size else "") + ".jpg"


def file_in_use(session: Session, rel: str) -> bool:
    """File ảnh còn nằm trong Thư viện thì không xóa khi bài xóa ảnh của nó."""
    return bool(rel) and bool(session.scalar(select(func.count()).select_from(MediaAsset).where(
        MediaAsset.file == rel, MediaAsset.status != "DRAFT")))


def from_content(session: Session, item: ContentItem) -> None:
    """Bài được khách duyệt: ảnh đăng kèm của bài cũng vào Thư viện để dùng lại."""
    for im in item.images:
        if session.scalar(select(MediaAsset.id).where(MediaAsset.content_image_id == im.id)):
            continue
        session.add(MediaAsset(client_id=item.client_id, kind="ANH", content_image_id=im.id, template=im.template,
                               size=im.size, file=im.file, headline=im.headline,
                               description=_clean(f"{im.headline}. {im.subline}" if im.subline else im.headline, 500),
                               tags=[f"Từ bài: {item.title[:70]}", TEMPLATES.get(im.template, ("",))[0],
                                     size_name(im.size)],
                               status="READY", wp_media_id=im.wp_media_id, created_by=im.created_by))


# ---------- Ảnh đang có trên web: xem trực quan, làm lại, thay lên đúng chỗ ----------

WEB_KINDS = {"PRODUCT": "Sản phẩm", "POST": "Bài viết"}


def web_posts(session: Session, user: User, client_id: int, search: str = "", http=None) -> list[dict]:
    client = get_client(session, user, client_id)
    return wordpress_for(session, client.id, http).posts(search)


def web_item(session: Session, user: User, client_id: int, kind: str, item_id: str, http=None) -> dict:
    """Một sản phẩm / bài trên web với mọi ảnh của nó, kèm phiếu đã làm cho từng ảnh."""
    client = get_client(session, user, client_id)
    if kind not in WEB_KINDS or not str(item_id).isdigit():
        raise BusinessError("NOT_FOUND", "Không rõ sản phẩm hay bài nào.", status=404)
    wp = wordpress_for(session, client.id, http)
    data = wp.product_images(item_id) if kind == "PRODUCT" else wp.post_images(item_id)
    made = session.scalars(select(MediaProject).where(MediaProject.client_id == client.id,
                                                      MediaProject.target_kind == kind,
                                                      MediaProject.target_id == str(item_id))
                           .order_by(MediaProject.id.desc())).all()
    for im in data["images"]:
        im["projects"] = [p for p in made if p.target_slot == im["slot"] and p.target_src == im["src"]]
    data["adding"] = {slot: [p for p in made if p.target_slot == slot and not p.target_src and not p.replaced]
                      for slot in WEB_SLOTS}
    data["can_add"] = {slot: can_add(kind, slot, data["images"]) for slot in WEB_SLOTS}
    data["kind"] = kind
    return data


def remove_gallery_image(session: Session, user: User, client_id: int, item_id: str, media_id: int, http=None) -> int:
    """Gỡ một ảnh khỏi album sản phẩm trên web. Chỉ album (ảnh đại diện thì dùng Thay), chỉ Chủ hoặc Người duyệt.
    Ảnh gỡ ra vẫn còn trong thư viện ảnh của web. Trả số ảnh album còn lại."""
    client = get_client(session, user, client_id)
    permissions.require_approve(session, user)
    if not str(item_id).isdigit() or not media_id:
        raise BusinessError("NOT_FOUND", "Không rõ ảnh nào.", status=404)
    wp = wordpress_for(session, client.id, http)
    ids = wp.product_image_ids(item_id)
    if media_id not in ids:
        raise BusinessError("WEB_CHANGED", "Ảnh này không còn trong sản phẩm (ai đó đã sửa trên web). Tải lại trang.")
    if ids[0] == media_id:
        raise BusinessError("CANNOT_REMOVE", "Đây là ảnh đại diện: dùng Thay bằng ảnh khác, không gỡ được.")
    keep = [i for i in ids if i != media_id]
    wp.set_product_images(item_id, keep)
    audit.log(session, user.id, "web.gallery_remove", client.id, item_id=str(item_id), media_id=int(media_id))
    session.commit()
    return len(keep) - 1


def move_gallery_image(session: Session, user: User, client_id: int, item_id: str, media_id: int, step: int,
                       http=None) -> None:
    """Đổi chỗ một ảnh album sản phẩm trên web sang trái (-1) / phải (+1). Ảnh đại diện (ảnh đầu) giữ nguyên."""
    client = get_client(session, user, client_id)
    permissions.require_approve(session, user)
    if not str(item_id).isdigit() or not media_id or step not in (-1, 1):
        raise BusinessError("NOT_FOUND", "Không rõ ảnh nào.", status=404)
    wp = wordpress_for(session, client.id, http)
    ids = wp.product_image_ids(item_id)
    if media_id not in ids[1:]:
        raise BusinessError("WEB_CHANGED", "Ảnh này không còn trong album (ai đó đã sửa trên web). Tải lại trang.")
    i = ids.index(media_id)
    j = i + step
    if j < 1 or j >= len(ids):
        return
    ids[i], ids[j] = ids[j], ids[i]
    wp.set_product_images(item_id, ids)
    audit.log(session, user.id, "web.gallery_move", client.id, item_id=str(item_id), media_id=int(media_id), step=step)
    session.commit()


WEB_MODES = ("LAM_LAI", "THAY", "THEM")


def can_add(kind: str, slot: str, images: list[dict]) -> bool:
    """Mục nào thêm được ảnh: ảnh đại diện khi đang trống; album sản phẩm thì luôn thêm được."""
    if slot == "FEATURED":
        return not any(im["slot"] == "FEATURED" for im in images)
    return kind == "PRODUCT" and slot == "GALLERY" and any(im["slot"] == "FEATURED" for im in images)


def create_from_web(session: Session, user: User, client_id: int, kind: str, item_id: str, slot: str = "",
                    src: str = "", http=None, mode: str = "LAM_LAI", photo: bytes | None = None,
                    asset_id: int | None = None, ai: bool = False, note: str = "", template: str = "",
                    batch: str = "", data: dict | None = None) -> MediaProject:
    """Tạo phiếu từ sản phẩm / bài trên web.

    - LAM_LAI (có `slot` + `src`): làm lại đúng ảnh đó theo khung thương hiệu (tải ảnh cũ về làm ảnh gốc).
    - THAY (có `slot` + `src`): thay ảnh cũ bằng ảnh khác: tải lên từ máy, chọn từ Thư viện, hoặc nhờ AI vẽ.
    - THEM (có `slot`, không `src`): thêm ảnh cho mục đang thiếu (ảnh đại diện) hoặc thêm vào album sản phẩm.
    Cả ba đều duyệt 2 lớp (nhóm rồi khách) rồi mới đưa lên web, hoàn tác được.
    Không có `slot`: làm ảnh mới (đăng mạng xã hội) theo nội dung bài, không đụng web.
    `template` đổi mẫu mặc định, `batch` là mã lô khi làm hàng loạt, `data` là web_item() đã lấy sẵn.
    """
    mode = mode if mode in WEB_MODES else "LAM_LAI"
    data = data or web_item(session, user, client_id, kind, item_id, http)
    source_type = "SAN_PHAM" if kind == "PRODUCT" else "BAI_WEB"
    target = None
    if slot and mode == "THEM":
        if slot not in WEB_SLOTS or not can_add(kind, slot, data["images"]):
            raise BusinessError("CANNOT_ADD", f"Không thêm được {WEB_SLOTS.get(slot, 'ảnh').lower()} ở đây "
                                              "(đã có ảnh thì bấm \"Thay bằng ảnh khác\"). Tải lại trang ảnh.")
        target = {"src": "", "media_id": None}
    elif slot:
        target = next((im for im in data["images"] if im["slot"] == slot and im["src"] == src), None)
        if target is None:
            raise BusinessError("WEB_CHANGED", "Ảnh này không còn trên web. Tải lại trang ảnh rồi chọn lại.")
    p = _new(client_id, user.full_name, source_type, data["name"], data["text"], str(item_id), data["url"],
             ("WEB" if kind == "POST" else "SAN_PHAM") if slot else "FACEBOOK")
    p.headline, p.subline = suggestions(p, get_client(session, user, client_id))[0]
    p.specs = [list(x) for x in data.get("specs") or []][:8]
    p.batch = batch[:30]
    if target:
        p.target_kind, p.target_id, p.target_slot = kind, str(item_id), slot
        p.target_src, p.target_media_id = target["src"][:1000], target.get("media_id")
        p.sizes = ["VUONG"] if kind == "PRODUCT" else ["NGANG"]
        p.tag = ""
        what = f"{WEB_SLOTS[slot].lower()} của {WEB_KINDS[kind].lower()} trên web"
        if mode == "LAM_LAI":
            p.template = "MEO" if (kind, slot) == ("POST", "FEATURED") else "GIU_NGUYEN"
            try:
                wp = wordpress_for(session, client_id, http)
                p.photo1 = save_raw(session, client_id, user.full_name, wp.fetch_image(target["src"]), "ảnh trên web",
                                    f"{WEB_SLOTS[slot]} của {data['name']}"[:200], reuse=True).file
            except BusinessError as e:
                _log(p, user.full_name, "Không tải được ảnh cũ trên web", e.message)
            _log(p, user.full_name, f"Làm lại {what}")
            if template in TEMPLATES and template not in RETIRED:
                p.template = template
            if not batch:
                session.add(p)
                from .studio_auto import autoplan
                autoplan(session, p)
        else:
            p.template = template if template in TEMPLATES and template not in RETIRED else "GIU_NGUYEN"
            _log(p, user.full_name, ("Thay " if mode == "THAY" else "Thêm ") + what)
            if photo:
                p.photo1 = save_raw(session, client_id, user.full_name, photo, "ảnh tải lên",
                                    f"{WEB_SLOTS[slot]} của {data['name']}"[:200]).file
            elif asset_id:
                p.photo1 = _raw_asset(session, client_id, asset_id).file
            session.add(p)
            session.flush()
            if p.photo1:
                render_preview(session, p, user.full_name)
            elif ai:
                session.commit()
                from .image_jobs import queue_project
                queue_project(session, user, p.id, note)
                return p
    session.add(p)
    if not target:  # làm ảnh mạng xã hội từ bài / sản phẩm trên web: máy tự làm như phiếu thường
        from .studio_auto import autoplan
        autoplan(session, p)
    session.commit()
    return p


def _replacement(p: MediaProject) -> MediaAsset:
    ready = [a for a in previews(p) if a.status in ("READY", "RETIRED")]
    for size in p.sizes:
        hit = next((a for a in ready if a.size == size), None)
        if hit:
            return hit
    raise BusinessError("NO_ASSET", "Phiếu chưa có ảnh đã duyệt để thay.")


def replace_on_web(session: Session, user: User, project_id: int, http=None) -> MediaProject:
    """Thay ảnh cũ trên web bằng ảnh đã duyệt. Chỉ tài khoản Chủ, chỉ sau khi khách duyệt, ghi lại ảnh cũ để hoàn tác."""
    p = get_project(session, user, project_id)
    permissions.require_approve(session, user, f"media:{p.id}")
    if not p.target_kind:
        raise BusinessError("NO_TARGET", "Phiếu này không làm lại ảnh trên web.")
    if p.status != "DONE":
        raise BusinessError("NOT_APPROVED", "Ảnh chưa được khách duyệt, chưa thay lên web được.")
    if p.replaced:
        raise BusinessError("ALREADY", "Ảnh đã được thay lên web rồi.")
    a = _replacement(p)
    from .images import path_of
    wp = wordpress_for(session, p.client_id, http)
    from .alt_seo import clean_alt, seo_filename
    alt = clean_alt(a.description or p.source_title)
    new = wp.upload_media(path_of(a.file).read_bytes(), seo_filename(alt, f"tv{a.id}", fallback=p.source_title), alt)
    if p.target_src:
        wp.replace_image(p.target_kind, p.target_id, p.target_slot, p.target_src, p.target_media_id, new)
    else:
        wp.add_image(p.target_kind, p.target_id, p.target_slot, new)
    a.wp_media_id = new["id"]
    p.replaced = {"media_id": new["id"], "src": new["src"], "asset_id": a.id, "at": _now(), "by": user.full_name}
    _log(p, user.full_name, f"{'Thay' if p.target_src else 'Thêm'} {WEB_SLOTS[p.target_slot].lower()} trên web",
         new["src"])
    audit.log(session, user.id, "media.replace_web", p.client_id, project_id=p.id, kind=p.target_kind,
              item=p.target_id, slot=p.target_slot, old=p.target_src, new=new["src"])
    session.commit()
    return p


def undo_replace(session: Session, user: User, project_id: int, http=None) -> MediaProject:
    p = get_project(session, user, project_id)
    permissions.require_approve(session, user, f"media:{p.id}")
    if not p.replaced:
        raise BusinessError("NOT_REPLACED", "Ảnh chưa được thay lên web.")
    if not p.target_src:  # phiếu thêm ảnh: hoàn tác là gỡ ảnh mới ra (ảnh vẫn nằm trong thư viện WordPress)
        wordpress_for(session, p.client_id, http).remove_image(p.target_kind, p.target_id, p.target_slot,
                                                               p.replaced["media_id"])
        _log(p, user.full_name, "Hoàn tác: gỡ ảnh đã thêm khỏi web", p.replaced["src"])
        audit.log(session, user.id, "media.undo_replace", p.client_id, project_id=p.id)
        p.replaced = {}
        session.commit()
        return p
    if not p.target_media_id and p.target_slot != "INLINE":
        raise BusinessError("NO_OLD", "Không có mã ảnh cũ để đặt lại, sửa tay trong wp-admin.")
    wp = wordpress_for(session, p.client_id, http)
    wp.replace_image(p.target_kind, p.target_id, p.target_slot, p.replaced["src"], p.replaced["media_id"],
                     {"id": p.target_media_id or 0, "src": p.target_src})
    _log(p, user.full_name, "Hoàn tác: đặt lại ảnh cũ trên web", p.target_src)
    audit.log(session, user.id, "media.undo_replace", p.client_id, project_id=p.id)
    p.replaced = {}
    session.commit()
    return p


# ---------- Làm hàng loạt ảnh đại diện cho bài / sản phẩm trên web ----------

BATCH_MAX = 20    # mỗi lô tối đa chừng này bài: tạo phiếu cần gọi web khách từng bài, để lâu quá trình duyệt dễ nghẽn
QUEUE_MAX = 40    # hàng chờ AI vẽ trên Z2 (mọi khách) quá chừng này thì không nhận lô mới: Codex vẽ ~1–2 ảnh mỗi lượt
BATCH_SOURCES = {"AI": "AI vẽ ảnh mới trên Z2", "LAM_LAI": "Làm lại ảnh đại diện đang có"}
BATCH_TEMPLATES = {"AI": ("", "GIU_NGUYEN", "MEO"), "LAM_LAI": ("", "MEO", "SAN_PHAM", "GIU_NGUYEN")}
_WEB_KIND = {"post": "POST", "product": "PRODUCT", "POST": "POST", "PRODUCT": "PRODUCT"}


def new_batch() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M") + "-" + secrets.token_hex(2)


def queue_size(session: Session) -> int:
    from .models import ImageJob
    return session.scalar(select(func.count()).select_from(ImageJob)
                          .where(ImageJob.status.in_(["QUEUED", "RUNNING"]))) or 0


def _open_featured(data: dict) -> MediaProject | None:
    """Phiếu ảnh đại diện còn dang dở của bài (chưa duyệt xong, hoặc duyệt rồi mà chưa đưa lên web)."""
    made = [p for im in data["images"] if im["slot"] == "FEATURED" for p in im["projects"]]
    made += data["adding"]["FEATURED"]
    return next((p for p in made if p.status != "DONE" or not p.replaced), None)


def create_batch_from_web(session: Session, user: User, client_id: int, picks: list[tuple[str, str]], source: str,
                          template: str = "", note: str = "", http=None) -> tuple[str, list[MediaProject], list[str]]:
    """Tick nhiều bài / sản phẩm, bấm một lần: mỗi bài một phiếu ảnh đại diện, cùng một mã lô.

    - AI: bài chưa có ảnh đại diện thì phiếu Thêm, có rồi thì phiếu Thay; AI trên Z2 vẽ lần lượt, vẽ xong tự ghép thử.
    - LAM_LAI: tải ảnh đại diện đang có về, ghép lại theo mẫu và ghép thử luôn (bài chưa có ảnh thì bỏ qua).
    Bài đang có phiếu ảnh đại diện dở dang thì bỏ qua để không làm trùng. Trả về (mã lô, phiếu đã tạo, lý do bỏ qua).
    """
    client = get_client(session, user, client_id)
    if source not in BATCH_SOURCES:
        raise BusinessError("BAD_SOURCE", "Chọn nguồn ảnh: AI vẽ mới hoặc làm lại ảnh đang có.")
    if template not in BATCH_TEMPLATES[source]:
        raise BusinessError("BAD_TEMPLATE", "Mẫu này không dùng được với nguồn ảnh đã chọn.")
    picks = list(dict.fromkeys((_WEB_KIND.get(k, ""), str(i)) for k, i in picks))
    picks = [(k, i) for k, i in picks if k and i.isdigit()]
    if not picks:
        raise BusinessError("NOTHING_CHOSEN", "Tick chọn ít nhất một bài viết hoặc sản phẩm.")
    if len(picks) > BATCH_MAX:
        raise BusinessError("TOO_MANY", f"Mỗi lô tối đa {BATCH_MAX} bài để Z2 không bị nghẽn. Bỏ bớt rồi làm lô sau.")
    if source == "AI" and queue_size(session) + len(picks) > QUEUE_MAX:
        raise BusinessError("QUEUE_FULL", f"Hàng chờ AI vẽ đang có {queue_size(session)} việc (tối đa {QUEUE_MAX}). "
                                          "Đợi Z2 vẽ bớt rồi làm lô tiếp, hoặc chọn ít bài hơn.")
    batch, made, skipped = new_batch(), [], []
    for kind, item_id in picks:
        name = f"{WEB_KINDS[kind]} #{item_id}"
        try:
            data = web_item(session, user, client.id, kind, item_id, http)
            name = data["name"] or name
            busy = _open_featured(data)
            if busy is not None:
                skipped.append(f"{name}: đã có phiếu #{busy.id} đang làm")
                continue
            featured = next((im for im in data["images"] if im["slot"] == "FEATURED"), None)
            if source == "LAM_LAI":
                if featured is None:
                    skipped.append(f"{name}: chưa có ảnh đại diện để làm lại")
                    continue
                p = create_from_web(session, user, client.id, kind, item_id, "FEATURED", featured["src"], http,
                                    "LAM_LAI", template=template, batch=batch, data=data)
                if p.photo1:
                    try:
                        render_preview(session, p, user.full_name)
                        session.commit()
                    except BusinessError as e:  # phiếu vẫn giữ, mở ra sửa chữ / ảnh rồi ghép lại
                        session.rollback()
                        _log(p, user.full_name, "Chưa ghép thử được", e.message)
                        session.commit()
            else:
                p = create_from_web(session, user, client.id, kind, item_id, "FEATURED",
                                    featured["src"] if featured else "", http, "THAY" if featured else "THEM",
                                    ai=True, note=note, template=template or "GIU_NGUYEN", batch=batch, data=data)
            made.append(p)
        except BusinessError as e:
            if e.status == 403 and e.code != permissions.NEED_OWNER:
                raise
            session.rollback()
            skipped.append(f"{name}: {e.message}")
    if made:
        audit.log(session, user.id, "media.batch_web", client.id, batch=batch, source=source,
                  projects=[p.id for p in made])
        session.commit()
    return batch, made, skipped


def picks_missing_featured(session: Session, user: User, client_id: int, kind: str = "") -> tuple[list, int]:
    """"Chọn tất cả bài thiếu ảnh đại diện": lấy BATCH_MAX bài đầu theo danh sách Bài trên web, kèm tổng số còn thiếu."""
    from .models import WebItem
    client = get_client(session, user, client_id)
    kinds = [kind] if kind in ("post", "product") else ["post", "product"]
    rows = session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind.in_(kinds),
                                                 WebItem.featured_image == "")
                           .order_by(WebItem.kind, WebItem.modified_at.desc().nulls_last(), WebItem.id)).all()
    return [(r.kind, str(r.wp_id)) for r in rows[:BATCH_MAX]], len(rows)


def stage(p: MediaProject) -> tuple[str, str]:
    """Bước hiện tại của phiếu để xem tiến độ lô: (mã, chữ). Việc AI vẽ đứng trước bước duyệt."""
    jobs = {j.status for j in p.image_jobs}
    if "RUNNING" in jobs:
        return "RUNNING", "AI đang vẽ"
    if "QUEUED" in jobs:
        return "QUEUED", "Chờ AI vẽ"
    if "FAILED" in jobs:
        return "FAILED", "AI vẽ lỗi"
    if p.replaced:
        return "ON_WEB", "Đã lên web"
    if p.status == "DRAFT" and not previews(p):
        return "NO_PREVIEW", "Chưa có ảnh"
    return p.status, MEDIA_STATUSES[p.status]


BATCH_STAGES = {"QUEUED": "Chờ AI vẽ", "RUNNING": "AI đang vẽ", "FAILED": "AI vẽ lỗi", "NO_PREVIEW": "Chưa có ảnh",
                **MEDIA_STATUSES, "ON_WEB": "Đã lên web"}


def batch_progress(rows: list[MediaProject]) -> dict:
    counts: dict[str, int] = {}
    for p in rows:
        k = stage(p)[0]
        counts[k] = counts.get(k, 0) + 1
    done = counts.get("ON_WEB", 0)
    return {"total": len(rows), "counts": {k: counts[k] for k in BATCH_STAGES if k in counts},
            "pending": counts.get("QUEUED", 0) + counts.get("RUNNING", 0), "done": done,
            "percent": round(100 * done / len(rows)) if rows else 0}


def batch_label(batch: str) -> str:
    """"202611081142-ab12" → "08/11 18:42" (giờ Việt Nam)."""
    try:
        at = datetime.strptime(batch[:12], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return batch
    from datetime import timedelta
    return (at + timedelta(hours=7)).strftime("%d/%m %H:%M")


def recent_batches(rows: list[MediaProject], limit: int = 5) -> list[dict]:
    """Các lô trong danh sách phiếu đang xem, lô mới trước, kèm tiến độ."""
    groups: dict[str, list[MediaProject]] = {}
    for p in rows:
        if p.batch:
            groups.setdefault(p.batch, []).append(p)
    out = [{"batch": b, "label": batch_label(b), "client": ps[0].client, **batch_progress(ps)}
           for b, ps in sorted(groups.items(), reverse=True)]
    return out[:limit]


BATCH_ACTIONS = {
    "approve_publish": "Duyệt và đưa lên web (khách nội bộ)",
    "team_ok": "Nhóm duyệt",
    "client_ok": "Ghi nhận khách đã duyệt",
    "replace": "Thay ảnh lên web",
    "undo": "Hoàn tác ảnh trên web",
    "redraw": "Nhờ AI vẽ lại",
}


def _redraw(session: Session, user: User, project_id: int, note: str) -> None:
    from .image_jobs import queue_project
    p = get_project(session, user, project_id)
    failed = [j for j in p.image_jobs if j.status == "FAILED"]
    if not failed and (previews(p) or p.template not in ("GIU_NGUYEN", "MEO", "UU_DAI")):
        raise BusinessError("NOT_FAILED", "phiếu không có việc AI vẽ lỗi")
    for j in failed:
        p.image_jobs.remove(j)
        session.delete(j)
    _drop_previews(session, p)
    session.flush()
    queue_project(session, user, project_id, note)


def batch_action(session: Session, user: User, action: str, project_ids: list[int], note: str = "",
                 http=None) -> tuple[int, list[str]]:
    """Làm một bước cho nhiều phiếu: phiếu nào không hợp bước đó thì bỏ qua, ghi lý do. Trả về (số làm được, lý do bỏ)."""
    if action not in BATCH_ACTIONS:
        raise BusinessError("BAD_ACTION", "Không rõ bước cần làm.")
    permissions.require_approve(session, user)
    ids = list(dict.fromkeys(i for i in project_ids if isinstance(i, int)))
    if not ids:
        raise BusinessError("NOTHING_CHOSEN", "Tick chọn ít nhất một phiếu.")
    if action == "redraw" and queue_size(session) + len(ids) > QUEUE_MAX:
        raise BusinessError("QUEUE_FULL", f"Hàng chờ AI vẽ đang có {queue_size(session)} việc (tối đa {QUEUE_MAX}). "
                                          "Đợi Z2 vẽ bớt rồi làm tiếp.")
    done, skipped = 0, []
    for pid in ids:
        try:
            if action == "approve_publish":
                from .studio_auto import approve_publish
                approve_publish(session, user, pid, http)
            elif action == "team_ok":
                team_approve(session, user, pid)
            elif action == "client_ok":
                approve_on_behalf(session, user, pid, note)
            elif action == "replace":
                replace_on_web(session, user, pid, http)
            elif action == "undo":
                undo_replace(session, user, pid, http)
            else:
                _redraw(session, user, pid, note)
            done += 1
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            skipped.append(f"#{pid}: {e.message}")
    return done, skipped
