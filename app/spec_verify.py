"""AI tự duyệt thông số có kiểm chứng (anh Tuấn chốt 17/11/2026): đối chiếu bài giới thiệu sản phẩm với trang sản phẩm
trên web (thuộc tính WooCommerce đã đồng bộ ở web_items.specs).

App quản lý (ERP) không có trường thông số, nên nguồn kiểm chứng là trang sản phẩm thanhduc.vn, đúng nguồn anh vẫn nhìn
khi bấm "Đã kiểm thông số". Bài chỉ qua khi:
- sản phẩm còn trên web, có ít nhất MIN_WEB_SPECS thông số, và thông số trên web không đổi từ lúc tạo bài;
- mọi thông số bài dùng cho ảnh (item.specs) có đúng giá trị trên web;
- mọi con số kèm đơn vị trong tiêu đề, mô tả, bài và chữ trên ảnh đều tìm thấy trong thông số trên web;
- không có model lạ (product_post.wrong_models).
Giá và bảo hành KHÔNG thuộc phần này: vẫn luôn chờ anh duyệt tay (autopublish_policy.never_reason).
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import markdown
from .image_specs import plain, tidy_specs
from .models import ContentItem, WebItem

MIN_WEB_SPECS = 3
# Số + đơn vị đo (cùng loại với bộ nhận "có thông số" của luật tự đăng).
_NUM = re.compile(r"(?<![\w.,])(\d[\d.,]*)\s*(trang|tờ|to|ppm|dpi|mah|gb|mb|inch|watt|kg|mm|ml|gram|g)(?![\w])", re.I)


def _n(num: str) -> str:
    """1.200 / 1,200 / 1200 → 1200; 1,5 / 1.5 → 1.5 (dấu chấm/phẩy theo sau đúng 3 số là phân cách nghìn)."""
    s = num.strip(".,")
    s = re.sub(r"[.,](?=\d{3}(?!\d))", "", s)
    return s.replace(",", ".")


def _unit(u: str) -> str:
    u = plain(u).lower()
    return {"to": "tờ", "gram": "g"}.get(u, u)


def tokens(text: str) -> set[tuple[str, str]]:
    return {(_n(m.group(1)), _unit(m.group(2))) for m in _NUM.finditer(text or "")}


def web_item(session: Session, item: ContentItem) -> WebItem | None:
    kind, _, wp = (item.product_ref or "").partition(":")
    if kind != "product" or not wp.isdigit():
        return None
    return session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "product",
                                                WebItem.wp_id == int(wp)))


def _supported(tok: tuple[str, str], web_specs: list) -> bool:
    """Số + đơn vị có trên web: cùng một thông số chứa đúng con số đó và đơn vị đó (vd. "1200 x 1200 dpi")."""
    num, unit = tok
    for value, label in web_specs:
        text = f"{value} {label}"
        nums = {_n(x) for x in re.findall(r"\d[\d.,]*", text)}
        units = {_unit(m.group(2)) for m in _NUM.finditer(text)} | {_unit(w) for w in re.findall(r"[A-Za-zÀ-ỹ]+", text)}
        if num in nums and unit in units:
            return True
    return False


def problems(session: Session, item: ContentItem) -> list[str]:
    """Rỗng = thông số của bài khớp trang sản phẩm trên web. Có chữ = lý do cụ thể (số nào lệch)."""
    from .product_post import fingerprint, wrong_models
    w = web_item(session, item)
    if w is None:
        return ["không thấy sản phẩm trên web để đối chiếu"]
    raw = [[str(v), str(lb)] for v, lb in (w.specs or [])]
    if len(raw) < MIN_WEB_SPECS:
        # 27/12/2026: bài (thường là bài Facebook) không nêu thông số nào, không có số đo nào thì không có gì để đối
        # chiếu, trang web ít thông số không còn chặn; bài có nêu thông số thì vẫn cần web đủ thông số mới kiểm được.
        texts = [item.title or "", item.meta_description or "", markdown.to_text(item.body or "")]
        texts += [f"{getattr(im, 'headline', '')} {getattr(im, 'subline', '')} {getattr(im, 'tag', '')}" for im in item.images]
        if item.specs or any(tokens(t) for t in texts):
            return [f"trang sản phẩm trên web chỉ có {len(raw)} thông số (cần từ {MIN_WEB_SPECS})"]
        from .product_post import wrong_models
        bad = wrong_models(item)
        return ["model lạ: " + ", ".join(bad)] if bad else []
    fp = (item.product_data or {}).get("fp")
    if fp and fp != fingerprint(w):
        return ["thông số trên web đã đổi sau khi tạo bài"]
    web = raw + tidy_specs(raw, (item.product_data or {}).get("name") or w.title, item.maker or "")
    out: list[str] = []
    values = {plain(" ".join(str(v).split())).lower() for v, _ in web}
    for value, label in item.specs or []:
        if plain(" ".join(str(value).split())).lower() not in values:
            out.append(f"\"{value}\"" + (f" ({label})" if label else "") + " không có trên web")
    texts = [item.title or "", item.meta_description or "", markdown.to_text(item.body or "")]
    texts += [f"{v} {lb}" for v, lb in item.specs or []]
    texts += [f"{getattr(im, 'headline', '')} {getattr(im, 'subline', '')} {getattr(im, 'tag', '')}" for im in item.images]
    seen = set()
    for tok in sorted(set().union(*(tokens(t) for t in texts))):
        if tok not in seen and not _supported(tok, web):
            out.append(f"\"{tok[0]} {tok[1]}\" không có trong thông số trên web")
        seen.add(tok)
    bad = wrong_models(item)
    if bad:
        out.append("model lạ: " + ", ".join(bad))
    return out[:5]


def verified(session: Session, item: ContentItem) -> bool:
    return bool(item.product_ref) and not problems(session, item)
