"""Growth OS Đợt 2 (D2-4, D2-5): bộ xuất bản + hành động nghiệp vụ chống đăng trùng.

Bộ xuất bản = ảnh chụp đúng những gì người duyệt đã duyệt: tiêu đề, nội dung, mô tả, ảnh, ảnh đại diện, ngày đăng, kênh,
tài khoản web, link đích, bài cũ được thay, dữ liệu sản phẩm (giá, phiên bản dữ liệu, phiên bản hồ sơ đã xác nhận).
Trước mọi tác động ra ngoài (đăng web, ghi đã đăng tay) app tính lại mã băm; khác bộ đã duyệt thì dừng, phải duyệt lại.

Hành động (actions) có khóa nghiệp vụ vĩnh viễn, vd. "publish:bundle:12:WEB". Đã XONG thì bấm lại, tải lại trang hay máy
tự đăng chạy lại đều không đăng lần hai. Lỗi thì cho làm lại; đang làm dở quá STALE_MINUTES (máy chết giữa chừng) cũng
cho làm lại, vì đăng web theo wp_post_id đã có nên lần sau chỉ cập nhật đúng bài đó.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .errors import BusinessError
from .models import Action, ContentItem, Product, ProductBrief, PublishBundle, WebConnection, WebItem

STALE_MINUTES = 10
LABELS = {"title": "tiêu đề", "body": "nội dung", "meta": "mô tả", "planned_date": "ngày đăng", "images": "ảnh",
          "featured_ref": "ảnh đại diện", "account": "tài khoản web", "product": "giá / dữ liệu sản phẩm",
          "channel": "kênh", "target_url": "link đích", "update_ref": "bài cũ được thay"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _product(session: Session, item: ContentItem) -> dict | None:
    """Sản phẩm của bài (bài giới thiệu / theo sản phẩm): khớp qua trang sản phẩm trên web mà bài gắn vào."""
    if not item.product_ref or not str(item.product_ref).isdigit():
        return None
    w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "product",
                                             WebItem.wp_id == int(item.product_ref)))
    p = session.scalar(select(Product).where(Product.client_id == item.client_id, Product.web_item_id == w.id)) \
        if w is not None else None
    if p is None:
        return None
    brief = session.scalar(select(ProductBrief).where(ProductBrief.product_id == p.id, ProductBrief.status == "DA_KIEM")
                           .order_by(ProductBrief.version.desc()).limit(1))
    return {"id": p.id, "code": p.ext_code, "source": p.source, "data_version": p.data_version,
            "sale_price": p.sale_price, "brief_version": brief.version if brief else None}


def snapshot(session: Session, item: ContentItem) -> dict:
    account = ""
    if item.channel == "WEB":
        conn = session.get(WebConnection, item.client_id)
        account = f"{conn.wp_url}|{conn.wp_user}" if conn else ""
    return {
        "v": 1, "content_id": item.id, "channel": item.channel, "title": item.title, "body": _sha(item.body or ""),
        "meta": item.meta_description or "", "planned_date": item.planned_date.isoformat() if item.planned_date else "",
        "update_ref": item.update_ref or "", "target_url": item.target_url or "", "featured_ref": item.featured_ref or "",
        "images": sorted([img.id, img.file, img.template, img.size] for img in item.images),
        "account": account, "product": _product(session, item),
    }


def digest(snap: dict) -> str:
    return _sha(json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str))


def current(session: Session, item: ContentItem) -> PublishBundle | None:
    return session.scalar(select(PublishBundle).where(PublishBundle.content_id == item.id,
                                                      PublishBundle.status == "DA_DUYET")
                          .order_by(PublishBundle.id.desc()).limit(1))


def approve(session: Session, item: ContentItem, actor: str) -> PublishBundle:
    """Gọi đúng lúc bài chuyển sang Đã duyệt: chụp bộ xuất bản, bộ cũ hết hiệu lực. Người gọi commit."""
    session.execute(update(PublishBundle).where(PublishBundle.content_id == item.id, PublishBundle.status == "DA_DUYET")
                    .values(status="HET_HIEU_LUC"))
    snap = snapshot(session, item)
    b = PublishBundle(client_id=item.client_id, content_id=item.id, channel=item.channel, hash=digest(snap),
                      snapshot=snap, approved_by=actor[:120])
    session.add(b)
    session.flush()
    return b


def changed(session: Session, item: ContentItem, b: PublishBundle) -> list[str]:
    now = snapshot(session, item)
    if digest(now) == b.hash:
        return []
    if not b.snapshot.get("account"):  # duyệt lúc khách chưa kết nối web: kết nối sau đó (tài khoản duy nhất) không tính là đổi
        now["account"] = ""
    return [LABELS.get(k, k) for k in sorted(set(now) | set(b.snapshot)) if now.get(k) != b.snapshot.get(k)]


def require_unchanged(session: Session, item: ContentItem, actor: str) -> PublishBundle:
    """Bộ đã duyệt còn đúng không. Bài duyệt trước khi có tính năng này: chụp bộ ngay lúc đăng (ghi rõ người)."""
    b = current(session, item)
    if b is None:
        return approve(session, item, f"{actor} (bài duyệt trước khi có bộ xuất bản)")
    diff = changed(session, item, b)
    if diff:
        raise BusinessError("BUNDLE_CHANGED", f"Bài đã đổi sau khi duyệt ({', '.join(diff)}) nên chưa đăng. "
                            "Bấm \"Đưa về nháp để sửa\", xem lại rồi duyệt lại.")
    return b


def mismatch_note(session: Session, item: ContentItem) -> str:
    """Câu cảnh báo cho trang bài (rỗng nếu không lệch)."""
    b = current(session, item)
    if b is None:
        return ""
    diff = changed(session, item, b)
    return f"Bài đã đổi sau khi duyệt ({', '.join(diff)}): phải duyệt lại mới đăng được." if diff else ""


# ---------- Hành động nghiệp vụ ----------

def start(session: Session, client_id: int, key: str, kind: str) -> Action | None:
    """Giành quyền làm hành động `key`. None nếu đã XONG trước đó. Đang có người làm (chưa quá STALE_MINUTES) thì báo
    IN_PROGRESS. Lỗi lần trước hoặc làm dở quá lâu thì cho làm lại. Commit ngay để lần bấm song song thấy."""
    new_id = session.scalar(insert(Action).values(client_id=client_id, business_key=key, kind=kind)
                            .on_conflict_do_nothing(index_elements=["business_key"]).returning(Action.id))
    if new_id is not None:
        session.commit()
        return session.get(Action, new_id)
    a = session.scalar(select(Action).where(Action.business_key == key).with_for_update())
    session.refresh(a)
    now = datetime.now(timezone.utc)
    if a.status == "XONG":
        session.commit()
        return None
    if a.status == "DANG_LAM" and a.updated_at > now - timedelta(minutes=STALE_MINUTES):
        session.commit()
        raise BusinessError("IN_PROGRESS", "Bài này đang được đăng (vừa bấm). Chờ vài phút rồi tải lại trang.")
    a.tries += 1
    a.status, a.error, a.updated_at = "DANG_LAM", "", now
    session.commit()
    return a


def finish(session: Session, key: str, result: dict) -> None:
    """Đánh dấu XONG (không commit, đi cùng giao dịch ghi kết quả của bài)."""
    a = session.scalar(select(Action).where(Action.business_key == key))
    a.status, a.result, a.done_at = "XONG", result, datetime.now(timezone.utc)
    a.updated_at = a.done_at


def fail(session: Session, key: str, error: str) -> None:
    a = session.scalar(select(Action).where(Action.business_key == key))
    if a is not None and a.status != "XONG":
        a.status, a.error, a.updated_at = "LOI", error[:2000], datetime.now(timezone.utc)
