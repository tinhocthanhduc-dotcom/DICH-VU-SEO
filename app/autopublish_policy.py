"""Growth OS Đợt 4 (D4-3): chính sách tự đăng có phiên bản + loại nội dung KHÔNG BAO GIỜ tự đăng.

Chính sách (anh Tuấn chốt 14/11/2026, xác nhận 16/11): tắt mặc định; bài sửa / ảnh đại diện / link nội bộ tự đăng sau
24 giờ chờ duyệt, bài web mới sau 48 giờ khi đạt soát chéo và đủ điểm SEO; Zalo báo trước, có nút Hoãn. Chỉ khách Nội bộ.

Mỗi lần đổi cài đặt là một phiên bản mới (không sửa phiên bản cũ). Phiếu được báo trước theo phiên bản nào thì chỉ tự
đăng khi phiên bản đó còn đang áp; đổi chính sách sau khi báo thì phải báo lại (SAD 7.3).

Không bao giờ tự đăng (luôn chờ anh duyệt tay), dù chính sách bật:
- bài / ảnh có giá tiền, có bảo hành, có thông số sản phẩm (bài giới thiệu sản phẩm, ảnh mẫu Thông số, số + đơn vị đo).
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from . import audit
from .models import AutopublishPolicy, Client, ContentItem, User

DEFAULT = {"tu_dang": 0, "tu_dang_moi": 0, "tu_dang_mxh": 0, "tu_dang_oa": 0, "tu_dang_google": 0,
           "cho_sua": 24, "cho_moi": 24, "diem_moi": 75}
MIN_SCORE = 75  # Đợt 2 tự đăng hoàn toàn (17/11/2026): bài mới tự đăng phải từ 75 điểm SEO dù chính sách ghi thấp hơn
_PRICE = re.compile(r"\d[\d.,]*\s*(đ\b|đồng|vnđ|vnd|nghìn|ngàn|triệu)|(?<![\d.,])\d{2,}\s*k\b"
                    r"|\bgiá\s*(bán|chỉ|từ|:)\s*(là\s*|:\s*)?\d", re.I)
# "giá từ / giá:" chỉ tính là giá khi ngay sau là con số: "nhận báo giá từ Thành Đức qua Zalo" không phải giá (22/11/2026).
# 27/12/2026: "giá bán / giá chỉ" cũng vậy: "hỏi giá bán hiện tại", "xác nhận giá bán" không phải giá.
_WARRANTY = re.compile(r"bảo\s*hành", re.I)
# Chữ "thông số" đứng một mình (vd. "tem thông số") không còn tính là thông số: chỉ số + đơn vị đo (09/12/2026).
_SPEC = re.compile(r"\b\d[\d.,]*\s*(trang|tờ|ppm|dpi|mah|gb|mb|inch|watt|kg|mm|ml|gram|g)\b|\bdpi\b|\bppm\b", re.I)


def current(session: Session, client_id: int) -> AutopublishPolicy | None:
    return session.scalar(select(AutopublishPolicy).where(AutopublishPolicy.client_id == client_id)
                          .order_by(AutopublishPolicy.version.desc()).limit(1))


def values(client: Client) -> dict[str, int]:
    """Cài đặt đang áp, dạng cũ {tu_dang, cho_sua, cho_moi, diem_moi} + version (0 = chưa từng lưu: mặc định, tắt)."""
    session = object_session(client)
    p = current(session, client.id) if session is not None else None
    if p is None:
        return {**DEFAULT, "version": 0}
    return {"tu_dang": int(p.enabled and client.package == "NOI_BO"), "tu_dang_moi": int(p.new_posts),
            "tu_dang_mxh": int(p.social), "tu_dang_oa": int(p.social_oa), "tu_dang_google": int(p.social_google),
            "cho_sua": p.wait_edit_h,
            "cho_moi": p.wait_new_h, "diem_moi": p.min_score, "version": p.version}


def save(session: Session, user: User | None, client: Client, enabled: bool, wait_edit_h: int, wait_new_h: int,
         min_score: int, new_posts: bool = True, social: bool | None = None, social_oa: bool | None = None,
         social_google: bool | None = None) -> AutopublishPolicy:
    """Thêm phiên bản mới nếu có gì đổi (không commit). Khách ngoài không bật được tự đăng. Ô kênh để None = giữ như cũ."""
    enabled = bool(enabled) and client.package == "NOI_BO"
    cur = current(session, client.id)
    new_posts = bool(new_posts)
    channels = {}
    for col, given in (("social", social), ("social_oa", social_oa), ("social_google", social_google)):
        channels[col] = bool(cur is not None and getattr(cur, col)) if given is None else bool(given)
    if cur is not None and (cur.enabled, cur.wait_edit_h, cur.wait_new_h, cur.min_score, cur.new_posts) == \
            (enabled, wait_edit_h, wait_new_h, min_score, new_posts) \
            and all(getattr(cur, col) == on for col, on in channels.items()):
        return cur
    p = AutopublishPolicy(client_id=client.id, version=(cur.version if cur else 0) + 1, enabled=enabled,
                          wait_edit_h=wait_edit_h, wait_new_h=wait_new_h, min_score=min_score,
                          new_posts=new_posts, **channels, created_by=user.id if user else None)
    session.add(p)
    session.flush()
    audit.log(session, user.id if user else None, "autopublish.policy", client.id, version=p.version, enabled=enabled,
              wait_edit_h=wait_edit_h, wait_new_h=wait_new_h, min_score=min_score, new_posts=new_posts, **channels)
    return p


def _flat(s: str) -> str:
    return re.sub(r"[\s.,]", "", (s or "").lower())


def spec_hits(text: str, old: str = "") -> list[str]:
    """Số + đơn vị đo trong bài. Bài sửa (old = chữ bài cũ trên web): chỉ tính số MỚI thêm vào, số bài cũ đang có trên
    web thì không chặn nữa (anh Tuấn 09/12/2026)."""
    seen, out = _flat(old), []
    for m in _SPEC.finditer(text or ""):
        s = " ".join(m.group(0).split())
        if _flat(s) not in seen and s not in out:
            out.append(s)
    return out


_PRICE_GAP = re.compile(r"\[\s*điền giá\s*\]", re.I)  # chỗ trống AI để lại khi chưa có giá thật (11/12/2026)


def text_reason(text: str, old: str = "") -> str:
    if _PRICE_GAP.search(text or ""):
        return "còn chỗ trống [điền giá]"
    if _PRICE.search(text or ""):
        return "có giá tiền"
    if _WARRANTY.search(text or ""):
        return "có nội dung bảo hành"
    if spec_hits(text, old):
        return "có thông số sản phẩm"
    return ""


def never_reason(session: Session, ref: str) -> str:
    """Trống: được phép tự đăng theo chính sách. Có chữ: lý do phiếu này luôn phải chờ anh duyệt tay."""
    kind, _, rid = ref.partition(":")
    if kind == "content":
        item = session.get(ContentItem, int(rid))
        if item is None:
            return "không thấy bài"
        text = " ".join([item.title or "", item.meta_description or "", item.body or ""])
        if item.product_ref:
            # Bài giới thiệu sản phẩm (anh chốt 17/11/2026): giá / bảo hành luôn duyệt tay; thông số tự qua khi AI đối
            # chiếu khớp hết với trang sản phẩm trên web (app/spec_verify.py).
            if _PRICE_GAP.search(text):
                return "còn chỗ trống [điền giá]"
            if _PRICE.search(text) or any(_PRICE.search(f"{v} {lb}") for v, lb in item.specs or []):
                return "có giá tiền"
            if _WARRANTY.search(text):
                return "có nội dung bảo hành"
            from .spec_verify import problems
            bad = problems(session, item)
            return ("thông số chưa khớp trang sản phẩm trên web: " + "; ".join(bad)) if bad else ""
        from .product_post import PURPOSES
        if item.specs or item.purpose in PURPOSES:  # SUA_DIEM_THAP (bài sửa điểm thấp) không phải bài sản phẩm (07/12/2026)
            return "bài giới thiệu sản phẩm (có thông số / giá)"
        return text_reason(text, (item.update_source or "") if item.update_ref else "")
    if kind == "media":
        from .models import MediaProject
        p = session.get(MediaProject, int(rid))
        if p is None:
            return "không thấy phiếu ảnh"
        if p.template == "THONG_SO" or getattr(p, "specs", None):
            return "ảnh có thông số sản phẩm"
        return text_reason(" ".join([p.tag or "", p.headline or "", p.subline or ""]))
    return ""
