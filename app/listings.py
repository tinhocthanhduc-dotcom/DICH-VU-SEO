"""Growth OS Đợt 2 (D2-6): tin đăng Shopee / TikTok Shop, mức 3 = app soạn, người đăng tay, dán link.

- Tên, mã, giá lấy từ sản phẩm (nhập tay hoặc app quản lý); mô tả soạn từ dòng Đã kiểm của hồ sơ đã xác nhận.
- Ảnh: bộ ảnh sản phẩm 1080×1080 đã duyệt ở Xưởng ảnh (đúng tỉ lệ vuông sàn yêu cầu), tối đa 9 ảnh.
- Chủ duyệt → app chụp mã băm (tên, mô tả, giá, mã, phiên bản dữ liệu/hồ sơ, ảnh). Tải gói chỉ được khi còn khớp.
- Đăng tay xong dán link tin: khóa nghiệp vụ "listing:<id>:<băm>:tay" nên bấm lại không ghi hai lần.
- Không kéo API sàn (để GĐ4). Mô tả không được có số điện thoại / link / Zalo (sàn cấm dẫn khách ra ngoài).
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from urllib.parse import urlparse

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, bundles, publications
from .errors import BusinessError
from .images import path_of
from .models import LISTING_CHANNELS, Listing, Product, ProductSheet, User
from .products import get_product, latest_brief, verified_facts

# Giới hạn theo hướng dẫn người bán của sàn lúc làm (11/2026). Sàn đổi thì sửa ở đây.
LIMITS = {"SHOPEE": {"title": (10, 120), "desc": (100, 3000), "images": 9, "hosts": ("shopee.vn", "shp.ee")},
          "TIKTOK": {"title": (10, 255), "desc": (100, 10000), "images": 9, "hosts": ("tiktok.com",)}}
_PHONE = re.compile(r"(?:\+?84|0)(?:[\s.\-]?\d){8,10}")
_LINK = re.compile(r"(?:https?://|www\.)|\bzalo\b|\b[\w-]+\.(?:vn|com|net)\b", re.I)


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def get_listing(session: Session, user: User, listing_id: int) -> Listing:
    li = session.get(Listing, listing_id)
    if li is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy tin đăng sàn.", status=404)
    get_product(session, user, li.product_id)  # kiểm người dùng được giao khách này
    return li


def for_product(session: Session, p: Product) -> dict[str, Listing]:
    return {li.channel: li for li in session.scalars(select(Listing).where(Listing.product_id == p.id))}


def draft_text(session: Session, p: Product) -> tuple[str, str]:
    """Tên + mô tả gợi ý từ sản phẩm và dòng Đã kiểm của hồ sơ đã xác nhận (không dùng dòng Giả định / Chưa kiểm)."""
    title = " ".join(x for x in (p.name, p.ext_code if p.ext_code not in p.name else "") if x)
    brief = latest_brief(session, p)
    facts = verified_facts(brief)
    lines = [p.name, ""]
    if brief is not None and brief.status == "DA_KIEM" and brief.messages.strip():
        lines += [brief.messages.strip(), ""]
    if facts:
        lines += ["THÔNG SỐ"] + [f"- {f['text']}" for f in facts] + [""]
    lines += [f"Mã hàng: {p.ext_code}"]
    return title[:120], "\n".join(lines).strip()


def set_images(session: Session, p: Product) -> list:
    """Ảnh đã duyệt trong bộ ảnh sản phẩm (Xưởng ảnh) của trang web đã ghép với sản phẩm, theo thứ tự ô."""
    if p.web_item is None:
        return []
    from .product_sets import overview
    sheet = session.scalar(select(ProductSheet).where(ProductSheet.client_id == p.client_id,
                                                      ProductSheet.product_ref == str(p.web_item.wp_id))
                           .order_by(ProductSheet.id.desc()).limit(1))
    if sheet is None:
        return []
    return [r["asset"] for r in overview(session, sheet)
            if r["asset"] is not None and r["project"] is not None and r["project"].status == "DONE" and not r["stale"]]


def create(session: Session, user: User, product_id: int, channel: str) -> Listing:
    p = get_product(session, user, product_id)
    if channel not in LISTING_CHANNELS:
        raise _bad("Sàn không hợp lệ.")
    old = for_product(session, p).get(channel)
    if old is not None:
        return old
    title, desc = draft_text(session, p)
    li = Listing(client_id=p.client_id, product_id=p.id, channel=channel, title=title, description=desc,
                 created_by=user.full_name)
    session.add(li)
    session.flush()
    audit.log(session, user.id, "listing.create", p.client_id, listing_id=li.id, channel=channel)
    session.commit()
    return li


def _reset(li: Listing) -> None:
    li.status, li.hash, li.snapshot, li.approved_by, li.approved_at = "NHAP", "", {}, "", None


def save(session: Session, user: User, listing_id: int, title: str, description: str) -> Listing:
    li = get_listing(session, user, listing_id)
    title = " ".join((title or "").split())[:300]
    description = (description or "").replace("\r\n", "\n").strip()
    if (title, description) != (li.title, li.description):
        li.title, li.description = title, description
        _reset(li)  # đổi chữ thì phải duyệt lại (tin đã đăng: duyệt lại rồi ghi lại link sau khi sửa trên sàn)
        audit.log(session, user.id, "listing.save", li.client_id, listing_id=li.id)
    session.commit()
    return li


def redraft(session: Session, user: User, listing_id: int) -> Listing:
    li = get_listing(session, user, listing_id)
    li.title, li.description = draft_text(session, li.product)
    _reset(li)
    session.commit()
    return li


def problems(session: Session, li: Listing) -> list[str]:
    """Vì sao chưa duyệt được (rỗng là được)."""
    p, lim, out = li.product, LIMITS[li.channel], []
    lo, hi = lim["title"]
    if not lo <= len(li.title) <= hi:
        out.append(f"Tên tin {len(li.title)} ký tự, {LISTING_CHANNELS[li.channel]} cần {lo}–{hi}.")
    lo, hi = lim["desc"]
    if not lo <= len(li.description) <= hi:
        out.append(f"Mô tả {len(li.description)} ký tự, {LISTING_CHANNELS[li.channel]} cần {lo}–{hi}.")
    if _PHONE.search(li.description) or _LINK.search(li.description):
        out.append("Mô tả có số điện thoại, link hoặc Zalo: sàn cấm dẫn khách ra ngoài, xóa đi.")
    if not p.active:
        out.append("Sản phẩm đang ngừng bán.")
    if not p.sale_price:
        out.append("Sản phẩm chưa có giá bán.")
    brief = latest_brief(session, p)
    if brief is None or brief.status != "DA_KIEM":
        out.append("Hồ sơ sản phẩm chưa được Chủ xác nhận (tin sàn có thông số và giá nên phải từ hồ sơ đã kiểm).")
    if not set_images(session, p):
        out.append("Chưa có ảnh: làm và duyệt bộ ảnh sản phẩm ở Xưởng ảnh (ảnh vuông 1080, đúng cỡ sàn).")
    return out


def snapshot(session: Session, li: Listing) -> dict:
    p = li.product
    brief = latest_brief(session, p)
    imgs = set_images(session, p)[:LIMITS[li.channel]["images"]]
    return {"v": 1, "listing_id": li.id, "channel": li.channel, "title": li.title,
            "description": hashlib.sha256(li.description.encode("utf-8")).hexdigest(),
            "code": p.ext_code, "source": p.source, "price": p.sale_price, "price_vat": p.price_includes_vat,
            "data_version": p.data_version, "brief_version": brief.version if brief else None,
            "images": [[a.id, a.file] for a in imgs]}


def _digest(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def mismatch(session: Session, li: Listing) -> bool:
    return bool(li.hash) and _digest(snapshot(session, li)) != li.hash


def approve(session: Session, user: User, listing_id: int) -> Listing:
    li = get_listing(session, user, listing_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới duyệt tin đăng sàn.", status=403)
    if li.status == "DA_DANG" and not mismatch(session, li):
        raise _bad("Tin đã đăng đúng bản này rồi.")
    bad = problems(session, li)
    if bad:
        raise _bad("Chưa duyệt được: " + " ".join(bad))
    snap = snapshot(session, li)
    li.status, li.snapshot, li.hash = "DA_DUYET", snap, _digest(snap)
    li.approved_by, li.approved_at = user.full_name, datetime.now(timezone.utc)
    audit.log(session, user.id, "listing.approve", li.client_id, listing_id=li.id, hash=li.hash[:12])
    session.commit()
    return li


def _require_approved(session: Session, li: Listing) -> None:
    if li.status not in ("DA_DUYET", "DA_DANG") or not li.hash:
        raise _bad("Tin chưa được duyệt.")
    if mismatch(session, li):
        raise BusinessError("BUNDLE_CHANGED", "Giá, mã, hồ sơ hoặc ảnh của sản phẩm đã đổi sau khi duyệt tin. "
                                              "Xem lại rồi duyệt lại mới tải / ghi đăng được.", status=400)


def export_zip(session: Session, user: User, listing_id: int) -> tuple[bytes, str]:
    """Gói đăng tay: ảnh JPG đánh số theo thứ tự + tin-dang.txt (tên, mã, giá, mô tả, nguồn dữ liệu)."""
    li = get_listing(session, user, listing_id)
    _require_approved(session, li)
    p = li.product
    imgs = set_images(session, p)[:LIMITS[li.channel]["images"]]
    price = f"{p.sale_price:,}".replace(",", ".") + " đ" + {True: " (đã gồm VAT)", False: " (chưa gồm VAT)"}.get(
        p.price_includes_vat, "")
    src = "NHẬP TAY (chưa nối app quản lý)" if p.source == "TAY" else "App quản lý"
    txt = "\n".join([f"Sàn: {LISTING_CHANNELS[li.channel]}", f"Tên sản phẩm: {li.title}", f"Mã SKU: {p.ext_code}",
                     f"Giá bán: {price}", f"Nguồn giá và mã: {src}, phiên bản dữ liệu {p.data_version}",
                     f"Duyệt: {li.approved_by} lúc {li.approved_at:%d/%m/%Y %H:%M} UTC, mã {li.hash[:12]}", "",
                     "MÔ TẢ", li.description, "",
                     "Đăng xong: dán link tin vào app (Tin đăng sàn → Đã đăng)."])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("tin-dang.txt", txt)
        for i, a in enumerate(imgs, 1):
            with Image.open(path_of(a.file)) as im:
                out = io.BytesIO()
                im.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
            z.writestr(f"{i:02d}.jpg", out.getvalue())
    audit.log(session, user.id, "listing.export", li.client_id, listing_id=li.id)
    session.commit()
    slug = re.sub(r"[^a-z0-9]+", "-", p.ext_code.lower()).strip("-")
    return buf.getvalue(), f"{slug}-{li.channel.lower()}.zip"


def mark_posted(session: Session, user: User, listing_id: int, link: str) -> Listing:
    li = get_listing(session, user, listing_id)
    _require_approved(session, li)
    link = (link or "").strip()
    host = (urlparse(link).hostname or "").lower()
    if not link.startswith("https://") or not any(host == h or host.endswith("." + h) for h in LIMITS[li.channel]["hosts"]):
        raise _bad(f"Dán link tin trên {LISTING_CHANNELS[li.channel]} (bắt đầu bằng https://, tên miền "
                   f"{' hoặc '.join(LIMITS[li.channel]['hosts'])}).")
    key = f"listing:{li.id}:{li.hash[:16]}:tay"
    if bundles.start(session, li.client_id, key, "LISTING_POSTED") is None:
        raise _bad("Tin này đã được ghi đã đăng theo đúng bản đã duyệt rồi.")
    li = get_listing(session, user, listing_id)
    li.status, li.link, li.posted_by, li.posted_at = "DA_DANG", link[:500], user.full_name, datetime.now(timezone.utc)
    publications.for_listing(session, li, user.full_name)
    bundles.finish(session, key, {"link": link[:500], "by": user.full_name})
    audit.log(session, user.id, "listing.posted", li.client_id, listing_id=li.id)
    session.commit()
    return li
