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

from . import audit, safety_rules
from .models import AutopublishPolicy, Client, ContentItem, User

DEFAULT = {"tu_dang": 0, "tu_dang_moi": 0, "tu_dang_mxh": 0, "tu_dang_oa": 0, "tu_dang_google": 0,
           "cho_sua": 24, "cho_moi": 24, "diem_moi": 75}
MIN_SCORE = 75  # Đợt 2 tự đăng hoàn toàn (17/11/2026): bài mới tự đăng phải từ 75 điểm SEO dù chính sách ghi thấp hơn
# Luật chữ (giá, bảo hành, thông số) nằm ở app/safety_rules.py (bộ luật an toàn dùng chung, 29/12/2026).
_PRICE, _PRICE_GAP, _WARRANTY, _SPEC = safety_rules.PRICE, safety_rules.PRICE_GAP, safety_rules.WARRANTY, safety_rules.SPEC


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




_TEXT_RULES = ("DIEN_GIA", "GIA", "BAO_HANH")


def text_finding(text: str, old: str = "") -> safety_rules.Finding | None:
    """Luật đầu tiên bài dính (giá, bảo hành, thông số) kèm đúng câu bị bắt; None = không dính."""
    text = text or ""
    f = safety_rules.first(text, rules=_TEXT_RULES)
    if f is not None:
        return f
    hits = spec_hits(text, old)
    if not hits:
        return None
    for m in _SPEC.finditer(text):
        if " ".join(m.group(0).split()) == hits[0]:
            return safety_rules.Finding("THONG_SO", safety_rules.LABELS["THONG_SO"], hits[0],
                                        safety_rules.sentence(text, m.start(), m.end()))
    return safety_rules.Finding("THONG_SO", safety_rules.LABELS["THONG_SO"], hits[0], hits[0])


def text_reason(text: str, old: str = "") -> str:
    f = text_finding(text, old)
    return f.label if f is not None else ""


def _never(session: Session, ref: str) -> tuple[str, str]:
    """(lý do luôn phải chờ anh duyệt tay, câu bị bắt nếu là luật chữ). Lý do trống = được tự đăng theo chính sách."""
    kind, _, rid = ref.partition(":")
    if kind == "content":
        item = session.get(ContentItem, int(rid))
        if item is None:
            return "không thấy bài", ""
        text = "\n".join([item.title or "", item.meta_description or "", item.body or ""])
        if item.product_ref:
            # Bài giới thiệu sản phẩm (anh chốt 17/11/2026): giá / bảo hành luôn duyệt tay; thông số tự qua khi AI đối
            # chiếu khớp hết với trang sản phẩm trên web (app/spec_verify.py).
            f = safety_rules.first(text, rules=("DIEN_GIA", "GIA"))
            if f is not None:
                return f.label, f.quote
            for v, lb in item.specs or []:
                if _PRICE.search(f"{v} {lb}"):
                    return safety_rules.LABELS["GIA"], f"{lb}: {v}"[:safety_rules.QUOTE_MAX]
            f = safety_rules.first(text, rules=("BAO_HANH",))
            if f is not None:
                return f.label, f.quote
            from .spec_verify import problems
            bad = problems(session, item)
            return (("thông số chưa khớp trang sản phẩm trên web: " + "; ".join(bad)) if bad else ""), ""
        from .product_post import PURPOSES
        if item.specs or item.purpose in PURPOSES:  # SUA_DIEM_THAP (bài sửa điểm thấp) không phải bài sản phẩm (07/12/2026)
            return "bài giới thiệu sản phẩm (có thông số / giá)", ""
        f = text_finding(text, (item.update_source or "") if item.update_ref else "")
        return (f.label, f.quote) if f is not None else ("", "")
    if kind == "media":
        from .models import MediaProject
        p = session.get(MediaProject, int(rid))
        if p is None:
            return "không thấy phiếu ảnh", ""
        if p.template == "THONG_SO" or getattr(p, "specs", None):
            return "ảnh có thông số sản phẩm", ""
        f = text_finding("\n".join([p.tag or "", p.headline or "", p.subline or ""]))
        return (f.label, f.quote) if f is not None else ("", "")
    return "", ""


def never_reason(session: Session, ref: str) -> str:
    """Trống: được phép tự đăng theo chính sách. Có chữ: lý do phiếu này luôn phải chờ anh duyệt tay."""
    return _never(session, ref)[0]


def never_quote(session: Session, ref: str) -> str:
    """Đúng câu trong bài làm phiếu phải chờ duyệt tay (giá, bảo hành, thông số); trống nếu lý do không nằm ở một câu."""
    return _never(session, ref)[1]
