"""Growth OS Đợt 2: sản phẩm và hồ sơ sản phẩm.

- Nguồn ERP: dữ liệu từ app quản lý, chỉ đọc (khi phiếu ERP xong). Nguồn TAY: nhập tay để chạy pilot trước, luôn ghi rõ
  "nhập tay" ở mọi màn hình và báo cáo, không coi là đã tích hợp ERP.
- Không lưu giá vốn. Chỉ nhóm biên CAO/VỪA/THẤP/ÂM.
- Hồ sơ sản phẩm có phiên bản. Mỗi dòng thông tin có nhãn Đã kiểm (bắt buộc có nguồn) / Giả định / Chưa kiểm.
  Chỉ Chủ được xác nhận hồ sơ, và chỉ khi không còn dòng Chưa kiểm.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client, plain
from .errors import BusinessError
from .models import FACT_KINDS, MARGIN_BANDS, Product, ProductBrief, User, WebItem

CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{1,39}$")
MAX_FACTS = 30
DATA_FIELDS = ("name", "sale_price", "price_includes_vat", "stock_available", "margin_band", "active")


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _int(raw: str, label: str, allow_negative: bool = False) -> int | None:
    raw = (raw or "").strip().replace(".", "").replace(",", "").replace(" ", "").removesuffix("đ")
    if not raw:
        return None
    if not re.fullmatch(r"-?\d{1,12}", raw):
        raise _bad(f"{label} phải là số (vd. 1250000).")
    v = int(raw)
    if v < 0 and not allow_negative:
        raise _bad(f"{label} không được âm.")
    return v


def list_products(session: Session, user: User, client_id: int, q: str = "") -> list[Product]:
    client = get_client(session, user, client_id)
    stmt = select(Product).where(Product.client_id == client.id)
    rows = session.scalars(stmt.order_by(Product.active.desc(), Product.ext_code)).all()
    if q.strip():
        needle = plain(q.strip())
        rows = [p for p in rows if needle in plain(" ".join([p.ext_code, p.name, p.model, p.brand]))]
    return rows


def get_product(session: Session, user: User, product_id: int) -> Product:
    p = session.get(Product, product_id)
    if p is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy sản phẩm.", status=404)
    get_client(session, user, p.client_id)  # kiểm người dùng được giao khách này
    return p


def _values(form: dict) -> dict:
    code = (form.get("ext_code") or "").strip().upper()
    name = " ".join((form.get("name") or "").split())
    if not CODE_RE.match(code):
        raise _bad("Mã hàng chỉ gồm chữ không dấu, số, dấu gạch (vd. TD-0045).")
    if not name:
        raise _bad("Nhập tên sản phẩm.")
    band = (form.get("margin_band") or "").strip().upper() or None
    if band and band not in MARGIN_BANDS:
        raise _bad("Nhóm biên không hợp lệ.")
    vat = {"co": True, "khong": False}.get((form.get("price_includes_vat") or "").strip())
    return {
        "ext_code": code, "name": name[:300],
        "brand": (form.get("brand") or "").strip()[:60], "model": (form.get("model") or "").strip()[:120],
        "group_name": (form.get("group_name") or "").strip()[:120], "unit": (form.get("unit") or "").strip()[:30],
        "sale_price": _int(form.get("sale_price", ""), "Giá bán"), "price_includes_vat": vat,
        "stock_available": _int(form.get("stock_available", ""), "Tồn khả dụng", allow_negative=True),
        "margin_band": band, "active": (form.get("active", "1") or "") in ("1", "on"),
    }


def save_manual(session: Session, user: User, client_id: int, form: dict, product_id: int | None = None) -> Product:
    """Thêm / sửa sản phẩm nhập tay. Sản phẩm từ ERP chỉ sửa được hãng và model (phục vụ marketing)."""
    client = get_client(session, user, client_id)
    if product_id is None:
        v = _values(form)
        p = Product(client_id=client.id, source="TAY", created_by=user.full_name, synced_at=datetime.now(timezone.utc),
                    **v)
        session.add(p)
        action = "product.create"
    else:
        p = get_product(session, user, product_id)
        if p.client_id != client.id:
            raise BusinessError("NOT_FOUND", "Không tìm thấy sản phẩm.", status=404)
        if p.source == "ERP":
            p.brand = (form.get("brand") or "").strip()[:60]
            p.model = (form.get("model") or "").strip()[:120]
        else:
            v = _values(form)
            if any(getattr(p, k) != v[k] for k in DATA_FIELDS):
                p.data_version += 1
            for k, val in v.items():
                setattr(p, k, val)
            p.synced_at = datetime.now(timezone.utc)
        action = "product.update"
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise _bad(f"Mã {form.get('ext_code', '').strip().upper()} đã có trong danh sách sản phẩm của khách này.")
    if product_id is None:
        auto_match_web(session, p)
    audit.log(session, user.id, action, client.id, product_id=p.id, code=p.ext_code)
    session.commit()
    return p


def web_candidates(session: Session, p: Product, limit: int = 8) -> list[WebItem]:
    """Trang sản phẩm trên web có thể là sản phẩm này: trùng SKU trước, rồi tên có chứa model."""
    base = select(WebItem).where(WebItem.client_id == p.client_id, WebItem.kind == "product")
    exact = session.scalars(base.where(func.upper(WebItem.sku) == p.ext_code.upper())).all()
    if exact:
        return list(exact)
    if not p.model.strip():
        return []
    needle = p.model.strip()
    return list(session.scalars(base.where(or_(WebItem.title.ilike(f"%{needle}%"), WebItem.sku.ilike(f"%{needle}%")))
                                .order_by(WebItem.title).limit(limit)))


def auto_match_web(session: Session, p: Product) -> None:
    exact = session.scalars(select(WebItem).where(WebItem.client_id == p.client_id, WebItem.kind == "product",
                                                  func.upper(WebItem.sku) == p.ext_code.upper())).all()
    if len(exact) == 1:
        p.web_item_id = exact[0].id


def link_web(session: Session, user: User, product_id: int, web_item_id: int | None) -> Product:
    p = get_product(session, user, product_id)
    if web_item_id:
        w = session.get(WebItem, web_item_id)
        if w is None or w.client_id != p.client_id or w.kind != "product":
            raise _bad("Trang sản phẩm này không thuộc web của khách.")
        p.web_item_id = w.id
    else:
        p.web_item_id = None
    audit.log(session, user.id, "product.link_web", p.client_id, product_id=p.id, web_item_id=p.web_item_id)
    session.commit()
    return p


# ---------- Hồ sơ sản phẩm ----------

def briefs(session: Session, p: Product) -> list[ProductBrief]:
    return list(session.scalars(select(ProductBrief).where(ProductBrief.product_id == p.id)
                                .order_by(ProductBrief.version.desc())))


def latest_brief(session: Session, p: Product) -> ProductBrief | None:
    return session.scalar(select(ProductBrief).where(ProductBrief.product_id == p.id)
                          .order_by(ProductBrief.version.desc()).limit(1))


def parse_facts(form: dict) -> list[dict]:
    """Đọc các dòng fact_text_N / fact_kind_N / fact_source_N của form. Dòng trống bỏ qua."""
    facts = []
    idx = sorted({int(m.group(1)) for k in form if (m := re.fullmatch(r"fact_text_(\d{1,2})", k))})
    for i in idx:
        text = " ".join((form.get(f"fact_text_{i}") or "").split())
        if not text:
            continue
        kind = (form.get(f"fact_kind_{i}") or "CHUA_KIEM").strip()
        source = " ".join((form.get(f"fact_source_{i}") or "").split())
        if kind not in FACT_KINDS:
            raise _bad("Loại thông tin không hợp lệ.")
        if kind == "DA_KIEM" and not source:
            raise _bad(f"Dòng \"{text[:60]}\" ghi Đã kiểm thì phải có nguồn (trang hãng, hộp sản phẩm, quy định cửa hàng…).")
        facts.append({"text": text[:500], "kind": kind, "source": source[:300]})
    if len(facts) > MAX_FACTS:
        raise _bad(f"Tối đa {MAX_FACTS} dòng thông tin.")
    return facts


def _new_version(session: Session, user: User, p: Product, facts: list[dict], audience: str, messages: str) -> ProductBrief:
    last = latest_brief(session, p)
    b = ProductBrief(client_id=p.client_id, product_id=p.id, version=(last.version + 1) if last else 1,
                     facts=facts, audience=audience.strip()[:2000], messages=messages.strip()[:4000],
                     status="NHAP", made_by=user.full_name)
    session.add(b)
    session.flush()
    return b


def save_brief(session: Session, user: User, product_id: int, form: dict) -> ProductBrief:
    p = get_product(session, user, product_id)
    b = _new_version(session, user, p, parse_facts(form), form.get("audience", ""), form.get("messages", ""))
    audit.log(session, user.id, "product.brief_save", p.client_id, product_id=p.id, version=b.version)
    session.commit()
    return b


def draft_from_web(session: Session, user: User, product_id: int) -> ProductBrief:
    """Thêm thông số từ trang sản phẩm trên web vào hồ sơ (nhãn Chưa kiểm, nguồn = link trang), giữ dòng cũ."""
    p = get_product(session, user, product_id)
    w = p.web_item
    if w is None:
        raise _bad("Sản phẩm chưa ghép với trang trên web.")
    last = latest_brief(session, p)
    facts = list(last.facts) if last else []
    have = {plain(f["text"]) for f in facts}
    added = 0
    for row in w.specs or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        value, label = str(row[0]).strip(), str(row[1]).strip()
        text = f"{label}: {value}" if label else value
        if text and plain(text) not in have and len(facts) < MAX_FACTS:
            facts.append({"text": text[:500], "kind": "CHUA_KIEM", "source": w.link or "Trang sản phẩm trên web"})
            have.add(plain(text))
            added += 1
    if not added:
        raise _bad("Trang trên web không có thông số mới để thêm (hoặc chưa lấy bài từ web).")
    b = _new_version(session, user, p, facts, last.audience if last else "", last.messages if last else "")
    audit.log(session, user.id, "product.brief_from_web", p.client_id, product_id=p.id, version=b.version, added=added)
    session.commit()
    return b


def confirm_brief(session: Session, user: User, product_id: int) -> ProductBrief:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới xác nhận hồ sơ sản phẩm.", status=403)
    p = get_product(session, user, product_id)
    b = latest_brief(session, p)
    if b is None or not b.facts:
        raise _bad("Hồ sơ chưa có dòng thông tin nào.")
    pending = [f["text"] for f in b.facts if f["kind"] == "CHUA_KIEM"]
    if pending:
        raise _bad(f"Còn {len(pending)} dòng Chưa kiểm (vd. \"{pending[0][:60]}\"). Đổi thành Đã kiểm (có nguồn), "
                   "Giả định, hoặc xóa đi rồi mới xác nhận.")
    b.status, b.checked_by, b.checked_at = "DA_KIEM", user.full_name, datetime.now(timezone.utc)
    audit.log(session, user.id, "product.brief_confirm", p.client_id, product_id=p.id, version=b.version)
    session.commit()
    return b


def verified_facts(brief: ProductBrief | None) -> list[dict]:
    """Dòng dùng được cho nội dung nhắc thông số/giá/bảo hành: chỉ Đã kiểm, chỉ từ hồ sơ đã xác nhận."""
    if brief is None or brief.status != "DA_KIEM":
        return []
    return [f for f in brief.facts if f["kind"] == "DA_KIEM"]
