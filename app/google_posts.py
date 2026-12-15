"""Đăng bài Google Business qua API (15/12/2026, Google đã duyệt Business Profile API; anh chọn bài Google duyệt ở app).

Thay bước chép tay: trên thẻ "Bài Google Maps" anh bấm "Duyệt & đăng lên Google" → app duyệt bài (nếu còn nháp), đăng
đúng bộ đã duyệt bằng localPosts (bài "Thông tin cập nhật", nút Gọi ngay hoặc Tìm hiểu thêm khi bài có link) rồi ghi
Đã đăng (level 1 = app đăng qua API). Chống bấm hai lần theo bộ đã duyệt (bundles). Chưa kết nối Google thì vẫn dùng
"Đã đăng lên Google" (chép tay) như cũ. Không có đường máy tự đăng bài Google: luôn có người bấm.
"""
from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, bundles, content, permissions, publications, zalo_article
from . import google_business as gbp
from .errors import BusinessError
from .models import Action, User

MAX_SUMMARY = 1500
PLACEHOLDER = "[điền giá]"
# Lần gọi Google không rõ kết quả (mất mạng, hết giờ chờ, Google 5xx): Google có thể đã tạo bài. localPosts.create
# không chống trùng nên KHÔNG cho bấm đăng qua API lại; anh kiểm tra Google rồi bấm "Đã đăng lên Google".
NO_IMAGE = ("Bài Google cần một ảnh mà máy không tìm được ảnh hợp. Mở bài, chọn ảnh ở khung \"Ảnh bài Google\" (ảnh "
            "Thư viện hoặc tải ảnh lên) rồi bấm đăng lại.")
UNSURE = "CHUA_RO:"
UNSURE_MSG = ("Chưa rõ Google đã nhận bài chưa ({why}). Không đăng lại tự động để tránh bài trùng: mở Google Maps xem "
              "hồ sơ. Có bài rồi thì bấm \"Đã đăng lên Google\"; chưa có thì chép tay lên Google rồi bấm nút đó.")


def post(session: Session, user: User, item_id: int, http: httpx.Client | None = None) -> str:
    item = content.get_item(session, user, item_id)
    if item.channel != "GOOGLE":
        raise BusinessError("NOT_FOUND", "Không phải bài Google Business.", status=404)
    permissions.require_approve(session, user, f"content:{item.id}")
    conn = gbp.ready(session, item.client_id)
    if conn is None:
        raise BusinessError("GBP_NOT_READY", "Chưa kết nối Google Business (trang Kết nối Google Business chưa \"Sẵn "
                                             "sàng\"). Chép tay rồi bấm \"Đã đăng lên Google\".", status=409)
    body = (item.body or "").strip()
    if not body or len(body) > MAX_SUMMARY:
        raise BusinessError("GBP_LENGTH", f"Bài Google phải có nội dung và dưới {MAX_SUMMARY} ký tự: mở bài sửa.")
    if PLACEHOLDER in body:
        raise BusinessError("GBP_PRICE", "Bài còn chỗ trống \"[điền giá]\": mở bài điền giá (hoặc bỏ dòng giá) rồi đăng.")
    # Anh Tuấn 15/12/2026: bài Google phải có hình. Cùng cách chọn ảnh bìa bài Zalo OA (ảnh anh chọn → ảnh đăng kèm →
    # ảnh máy tự chọn như Facebook); chưa có ảnh thì chặn trước khi duyệt.
    if zalo_article.cover_choice(session, item) is None:
        raise BusinessError("NO_IMAGE", NO_IMAGE)
    if item.status == "DRAFT":
        if item.client.package != "NOI_BO":
            raise BusinessError("NOT_INTERNAL", "Bài của khách ngoài: duyệt ở trang bài (Nhóm duyệt rồi khách duyệt).")
        content.approve_and_publish(session, user, item_id, post_social=False, manual=True)
        item = content.get_item(session, user, item_id)
    if item.status != "APPROVED":
        raise BusinessError("BAD_STATUS", "Bài chưa ở trạng thái đã duyệt.", status=409)
    b = bundles.require_unchanged(session, item, user.full_name)
    key = f"publish:bundle:{b.id}:GOOGLE:api"
    prev = session.scalar(select(Action).where(Action.business_key == key))
    if prev is not None and prev.status == "LOI" and prev.error.startswith(UNSURE):
        raise BusinessError("GBP_UNSURE", UNSURE_MSG.format(why=prev.error[len(UNSURE):].strip()[:200]), status=409)
    if bundles.start(session, item.client_id, key, "GBP_POST") is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã đăng lên Google theo đúng bản đã duyệt rồi.")
    api = gbp.Api(http)
    try:
        photo_note = zalo_article.make_cover(session, item, http)  # ảnh ≤1 MB ở link công khai có chữ ký
        token = gbp.access_token(conn, api)  # lỗi ở bước này: chưa gửi bài, cho bấm lại
    except BusinessError as e:  # GoogleError (đổi mã) hoặc lỗi lấy ảnh: chưa gửi bài, cho bấm lại
        bundles.fail(session, key, e.message)
        session.commit()
        if isinstance(e, gbp.GoogleError):
            raise BusinessError("GBP_POST", f"Google chưa nhận bài: {e.message}", status=409) from None
        raise
    try:
        res = gbp.create_post(api, token, gbp.location_path(conn), body, item.target_url or "",
                              zalo_article.cover_url(item))
    except gbp.GoogleError as e:
        if e.unsure:
            bundles.fail(session, key, f"{UNSURE} {e.message}")
            audit.log(session, user.id, "gbp.post_unsure", item.client_id, content_id=item.id)
            session.commit()
            raise BusinessError("GBP_UNSURE", UNSURE_MSG.format(why=e.message[:200]), status=409) from None
        bundles.fail(session, key, e.message)
        session.commit()
        raise BusinessError("GBP_POST", f"Google chưa nhận bài: {e.message}", status=409) from None
    item = content.get_item(session, user, item_id)
    item.status = "PUBLISHED"
    name = str(res.get("name") or "")[:60]
    link = str(res.get("searchUrl") or "")
    content._event(item, user.full_name, "Đăng lên Google Business qua API", f"{name} · ảnh: {photo_note}")
    publications.for_content(session, item, "DA_DANG", user.full_name, link if link.startswith("https://") else "",
                             level=1, ext_id=name, bundle_hash=b.hash)
    bundles.finish(session, key, {"by": user.full_name, "post": name})
    audit.log(session, user.id, "gbp.post", item.client_id, content_id=item.id, post=name)
    session.commit()
    return f"Đã đăng \"{item.title}\" lên Google Business."
