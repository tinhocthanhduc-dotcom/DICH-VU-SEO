"""Quy tắc chung: mọi bài đăng ở mọi kênh phải có ảnh minh họa SÁT nội dung (anh Tuấn 15/12/2026).

"Sau này đặt quy tắc cho tất cả bài đăng phải có ảnh minh họa sát nội dung, app tự tìm ảnh hợp, nếu không có ảnh phù
hợp thì nhờ Codex tạo." Trước đây mỗi kênh tự chọn ảnh và chặn đăng khi không có ảnh (Facebook 22/11, Zalo OA bài viết
15/12, Google Business 15/12). Nay một quy tắc cho bài web, Facebook, Zalo OA, Google Business:

1. Ảnh người chọn tay luôn đứng trước (ô ảnh đại diện / ảnh bìa, ảnh đăng kèm của bài).
2. App tự tìm ảnh khớp nội dung: ảnh Thư viện chèn trong bài, ảnh sản phẩm, ảnh chụp thật khớp tiêu đề + từ khóa,
   ảnh bài web bài này dẫn tới, ảnh bài web cùng từ khóa, ảnh gốc Thư viện khớp tiêu đề. Mọi ảnh Thư viện máy tự lấy
   phải qua kiểm độ sát (inline_images.fits): không nhắc hãng / model khác bài, không "Không đăng", không đời cũ.
3. Không có ảnh đủ sát: KHÔNG đăng chữ trơn, không lấy ảnh chung chung; app nhờ vẽ ảnh minh họa theo tiêu đề + nội
   dung bài (Codex, hoặc Gemini với ảnh đại diện web / ảnh Facebook), chỉ vẽ máy đời mới. Vẽ xong thì:
   - người đã bấm duyệt / đăng: app tự duyệt và đăng tiếp như người đó vừa bấm (khách nội bộ);
   - Đội AI tự đăng: lượt sau thấy bài đã có ảnh thì đăng theo lịch như thường.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .errors import BusinessError
from .models import ContentItem, ImageJob, User

# Kênh có quy tắc ảnh (bài web: bài mới; bài cập nhật / trang sản phẩm giữ ảnh đang có trên web)
CHANNELS = ("WEB", "FACEBOOK", "ZALO", "GOOGLE")
# Ghi chú việc vẽ (cũng là dấu nhận biết để vẽ xong thì đăng tiếp)
DRAW_NOTE = ("Ảnh minh họa sát nội dung bài (bài đăng nào cũng phải có ảnh): vẽ đúng thiết bị, đúng tình huống, đúng "
             "khu vực bài nói tới, không vẽ cảnh chung chung.")
# Khổ ảnh vẽ theo kênh: Facebook vuông có chữ tiêu đề; Zalo OA ảnh bìa ngang; Google ảnh không chữ (Google không ưa chữ)
_SPEC = {"WEB": ("MEO", "NGANG"), "FACEBOOK": ("MEO", "VUONG"), "ZALO": ("GIU_NGUYEN", "NGANG"),
         "GOOGLE": ("GIU_NGUYEN", "GBP")}
AUTO_ACTORS = ("Tự động", "Đội AI", "Trưởng nhóm AI")
DRAWING = ("Bài chưa có ảnh sát nội dung nên app đã nhờ vẽ ảnh minh họa theo nội dung bài. Vẽ xong (thường vài phút) "
           "app tự duyệt và đăng tiếp, không cần bấm lại. Muốn dùng ảnh khác thì chọn ảnh ở khung ảnh trên trang bài.")
WAITING = ("Bài đang chờ vẽ ảnh minh họa sát nội dung. Vẽ xong app tự đăng tiếp; muốn dùng ảnh khác thì chọn ảnh ở "
           "khung ảnh trên trang bài.")
NO_DRAW = ("Bài chưa có ảnh sát nội dung và app không nhờ vẽ được ({why}). Chọn ảnh ở khung ảnh trên trang bài (ảnh "
           "Thư viện hoặc tải ảnh lên) rồi bấm lại.")


def applies(item: ContentItem) -> bool:
    """Bài này phải có ảnh mới đăng: Facebook, Zalo OA, Google Business; bài web mới (không phải bài cập nhật bài cũ,
    không phải bài giới thiệu sản phẩm, vì những bài đó giữ ảnh đang có trên web)."""
    if item.channel not in CHANNELS:
        return False
    if item.channel == "WEB":
        return not (item.update_ref or item.purpose == "CAP_NHAT" or item.product_ref)
    return True


def auto_posts(session: Session, item: ContentItem, post_social: bool) -> bool:
    """Duyệt xong app đăng thẳng lên kênh (đã nối web / Page / OA): phải có ảnh trước. Kênh chưa nối thì người chép
    tay, tự gắn ảnh khi đăng; lượt mỗi giờ của kênh vẫn không đăng bài thiếu ảnh."""
    if not applies(item):
        return False
    if item.channel == "WEB":
        from .models import WebConnection
        return session.get(WebConnection, item.client_id) is not None
    if item.channel == "FACEBOOK":
        from . import facebook
        return post_social and facebook.ready(facebook.connection(session, item.client_id))
    if item.channel == "ZALO":
        from . import zalo_article
        return post_social and zalo_article.ready(session, item.client_id)
    return False  # Google: kiểm ở nút "Duyệt & đăng lên Google" (google_posts.post)


def about(session: Session, item: ContentItem) -> str:
    """Bài nói về gì (để so ảnh): tiêu đề (bỏ "Chia sẻ:") + từ khóa."""
    title = item.title or ""
    if title.lower().startswith("chia sẻ:"):
        title = title.split(":", 1)[1]
    if item.keyword_id:
        from .models import Keyword
        kw = session.get(Keyword, item.keyword_id)
        if kw is not None and kw.keyword.lower() not in title.lower():
            title = f"{title} {kw.keyword}"
    return " ".join(title.split())


def choose(session: Session, item: ContentItem) -> dict | None:
    """Ảnh sẽ đăng cùng bài: {kind: anh|thu-vien|file|url, id, ref, chosen, note, preview}, None = chưa có ảnh sát.
    Thứ tự: ảnh người chọn (ô ảnh đại diện) → ảnh đăng kèm của bài → ảnh máy tự tìm (facebook.photo_source)."""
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
        im = list(item.images)[0]
        if item.channel == "WEB":
            im = next((i for i in item.images if i.size == "NGANG"), im)
        return {"kind": "anh", "id": im.id, "ref": im.file, "chosen": False, "note": "ảnh đăng kèm đầu tiên",
                "preview": f"/anh/{im.id}"}
    from .facebook import photo_source
    src = photo_source(session, item)
    if src is None:
        return None
    kind, ref, note = src
    aid = None
    if kind == "file":  # ảnh Thư viện: tìm mã theo đường dẫn tệp (không đoán từ chữ) để hiện xem trước
        aid = session.scalar(select(MediaAsset.id).where(MediaAsset.client_id == item.client_id,
                                                         MediaAsset.file == ref).limit(1))
    preview = f"/media/{aid}" if aid else (ref if kind == "url" else "")
    return {"kind": kind, "id": aid, "ref": ref, "chosen": False, "note": f"máy tự chọn: {note}", "preview": preview}


def has_image(session: Session, item: ContentItem) -> bool:
    if item.channel == "WEB":
        from . import markdown
        from .inline_images import featured
        if featured(session, item) is not None or markdown.image_refs(item.body or ""):
            return True
    return choose(session, item) is not None


def drawing(item: ContentItem) -> ImageJob | None:
    """Việc vẽ ảnh của cả bài (không phải ảnh giữa bài) đang chờ / đang vẽ."""
    return next((j for j in item.image_jobs if j.status in ("QUEUED", "RUNNING") and not j.slot), None)


def queue_draw(session: Session, item: ContentItem, actor: str) -> tuple[ImageJob | None, str]:
    """Nhờ vẽ ảnh minh họa sát nội dung cho bài chưa có ảnh. Trả (việc, "") hoặc (None, lý do không nhờ được).
    Không commit. Bài web dùng auto_featured (ảnh chụp thật hợp bài thì dùng ảnh thật trước)."""
    from .content import EDITABLE, _event
    job = drawing(item)
    if job is not None:
        return job, ""
    if item.status not in EDITABLE:
        return None, "bài đã duyệt, đưa về nháp rồi bấm lại"
    from .image_jobs import auto_featured
    from .images import TEMPLATES, _validate
    if item.channel == "WEB":
        n = len(item.images)
        job = auto_featured(item, session)
        if job is None:
            return None, "" if len(item.images) > n else "tiêu đề không dùng làm chữ trên ảnh được"
        job.note, job.created_by = DRAW_NOTE[:300], actor[:120]
        return job, ""
    template, size = _SPEC[item.channel]
    try:
        sizes, headline, subline, tag = _validate(item, template, [size], item.title, "", TEMPLATES[template][3])
    except BusinessError:  # chữ tiêu đề không ghép lên ảnh được (vd. có giá): vẽ ảnh không chữ
        try:
            template = "GIU_NGUYEN"
            sizes, headline, subline, tag = _validate(item, template, [size], item.title, "", "")
        except BusinessError as e:
            return None, e.message
    job = ImageJob(template=template, sizes=sizes, headline=headline, subline=subline, tag=tag,
                   show_phone=template == "MEO", note=DRAW_NOTE[:300], status="QUEUED", changed_at=func.now(),
                   created_by=actor[:120])
    item.image_jobs.append(job)
    _event(item, actor, "Bài chưa có ảnh sát nội dung: nhờ vẽ ảnh minh họa",
           "Vẽ xong app tự đăng tiếp" if actor not in AUTO_ACTORS else "Vẽ xong Đội AI đăng theo lịch")
    return job, ""


def require(session: Session, item: ContentItem, actor: str) -> None:
    """Gọi trước khi duyệt / đăng: bài phải có ảnh sát nội dung. Không có thì nhờ vẽ (commit việc vẽ) rồi chặn bước
    này bằng lỗi NO_IMAGE nói rõ app đang vẽ, vẽ xong tự đăng tiếp."""
    if not applies(item):
        return
    if has_image(session, item):
        job = drawing(item)
        if job is not None and job.status == "QUEUED" and is_ours(job):  # người đã chọn / thêm ảnh: thôi vẽ
            item.image_jobs.remove(job)
            session.delete(job)
        return
    job, why = queue_draw(session, item, actor)
    if job is None and not why:  # bài web: app vừa ghép ảnh chụp thật làm ảnh đại diện, đi tiếp
        session.flush()
        return
    if job is None:
        raise BusinessError("NO_IMAGE", NO_DRAW.format(why=why))
    fresh = job.id is None
    session.commit()
    raise BusinessError("NO_IMAGE", DRAWING if fresh else WAITING)


def is_ours(job: ImageJob) -> bool:
    return (job.note or "").startswith(DRAW_NOTE[:60])


def after_draw(session: Session, item: ContentItem, by: str) -> None:
    """Vẽ xong ảnh cho bài đang chờ ảnh: người đã bấm duyệt / đăng thì app đăng tiếp thay người đó (khách nội bộ).
    Đội AI thì thôi (lượt tự đăng sau thấy bài có ảnh). Lỗi thì ghi lịch sử, bài để nháp cho người duyệt tay."""
    from .content import _event, approve_and_publish
    if by in AUTO_ACTORS or item.client.package != "NOI_BO" or item.status not in ("DRAFT", "TEAM_OK"):
        return
    user = session.scalar(select(User).where(User.full_name == by, User.active).order_by(User.id).limit(1))
    if user is None:
        return
    try:
        if item.channel == "GOOGLE":
            from . import google_posts
            google_posts.approve(session, user, item.id)  # chưa tới ngày đăng thì hẹn, tới rồi thì đăng
        else:
            approve_and_publish(session, user, item.id, manual=True)
    except BusinessError as e:
        session.rollback()
        item = session.get(ContentItem, item.id)
        _event(item, "Tự động", "Vẽ ảnh xong nhưng chưa đăng tiếp được", e.message)
        session.commit()
