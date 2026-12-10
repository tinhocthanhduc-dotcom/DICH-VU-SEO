"""Sản phẩm từ ảnh (25/11/2026, Đợt 1 của "chụp sản phẩm → tự đăng lên web").

Anh chụp sản phẩm, tải lên cổng tải (8025 hoặc trang Tải nhanh trong app), chọn Cảnh gì = Sản phẩm, tick
"Tạo trang sản phẩm trên web" và gõ model. Mỗi đợt tải như vậy thành một phiếu (product_intakes):

1. Trong lúc tải: mỗi ảnh xong thì gắn vào phiếu của đợt (trạng thái TAI).
2. Tải xong đợt (trang gọi /dot-xong, hoặc quá 30 phút không thêm ảnh thì tự chốt): máy khớp chữ model ra đúng một
   mã hàng TD trong danh sách Sản phẩm (đồng bộ từ app quản lý).
   - Khớp chắc một mã, web chưa có sản phẩm đó → MOI: gửi sang màn Đăng web của app quản lý (Đợt 2,
     app/intake_publish.py), máy bên đó soạn, Zalo báo anh, 4 giờ sau tự đăng.
   - Khớp chắc một mã, web đã có (đã ghép trang, hoặc ô SKU trên web = mã TD) → BO_SUNG: không tạo trùng, máy tự làm
     Bộ 5 ảnh từ ảnh vừa chụp và đưa lên album (Đợt 3, app/intake_photos.py).
   - Không chắc (không có mã nào, hoặc nhiều mã ngang nhau) → CAN_CHON: Zalo nhắn anh link chọn mã. Không đoán.
3. Anh chọn mã (hoặc Bỏ qua) trên tab Bán hàng › Sản phẩm từ ảnh của khách.

Phiếu không ghi giá, không ghi bảo hành (anh chọn phương án A 25/11: tự đăng không giá).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import audit, outbox
from .clients import get_client, plain
from .errors import BusinessError
from .models import MediaAsset, OutboxEvent, Product, ProductIntake, User, WebItem
from .product_post import model_codes, same_model

BATCH = re.compile(r"^[0-9a-f]{32}$")
_TD = re.compile(r"\bTD[\s-]?(\d{3,5})\b", re.I)
_WORD = re.compile(r"[a-z]{3,}")
# Chữ chung trong tên hàng, không giúp phân biệt sản phẩm
_STOP = {"may", "muc", "hop", "cho", "chinh", "hang", "tuong", "thich", "laser", "laserjet", "printer", "trang", "den",
         "mau", "the", "and", "loai", "moi", "cu", "chiec", "bo", "cai"}
IDLE = timedelta(minutes=30)       # đợt tải dở quá lâu (đóng trang giữa chừng) thì tự chốt
MAX_CANDIDATES = 6
PAGE = "/khach-hang/{cid}/san-pham-tu-anh"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def page_of(client_id: int) -> str:
    return PAGE.format(cid=client_id)


# ---------- Trong lúc tải ----------

def attach(session: Session, client_id: int, batch: str, asset: MediaAsset, model_text: str, title: str,
           by: str) -> ProductIntake | None:
    """Gắn một ảnh vừa lưu vào phiếu của đợt (tạo phiếu nếu chưa có). Video không dùng làm ảnh sản phẩm.
    Không commit: lưu cùng ảnh."""
    if not batch:
        return None
    if not BATCH.match(batch):
        raise BusinessError("BAD_UPLOAD", "Mã đợt tải không hợp lệ, tải lại trang rồi thử lại.")
    row = session.scalar(select(ProductIntake).where(ProductIntake.client_id == client_id,
                                                     ProductIntake.batch == batch).with_for_update())
    if row is None:
        row = ProductIntake(client_id=client_id, batch=batch, asset_ids=[], created_by=by[:120])
        session.add(row)
    elif row.status != "TAI":
        return row   # đợt đã chốt: ảnh vẫn vào Thư viện, không đổi phiếu
    row.model_text = " ".join((model_text or "").split())[:200] or row.model_text
    row.title = " ".join((title or "").split())[:200] or row.title
    if asset.kind == "GOC" and asset.id not in (row.asset_ids or []):
        row.asset_ids = [*(row.asset_ids or []), asset.id]
    row.updated_at = _now()
    return row


# ---------- Khớp mã hàng ----------

def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(plain(text or "")) if w not in _STOP}


_SHORT = re.compile(r"\b\d{2}[a-z]\b")


def _codes(text: str) -> set[str]:
    """Mã model như product_post.model_codes, thêm mã mực ngắn kiểu 12A, 85A, 78A (hay gặp ở hộp mực)."""
    flat = plain(text or "").replace("/", " ").replace("-", " ")
    return model_codes(text) | set(_SHORT.findall(flat))


def _brief(p: Product) -> dict:
    return {"id": p.id, "ext_code": p.ext_code, "name": p.name[:160]}


def match(session: Session, client_id: int, text: str) -> tuple[Product | None, list[Product], str]:
    """(mã chắc chắn, các mã có thể, lý do khi không chắc). Không đoán: nhiều mã ngang điểm thì trả không chắc."""
    text = text or ""
    rows = session.scalars(select(Product).where(Product.client_id == client_id, Product.active.is_(True))).all()
    m = _TD.search(text)
    if m:
        want = f"TD-{m.group(1)}".upper()
        hit = [p for p in rows if p.ext_code.upper().replace(" ", "") in (want, want.replace("-", ""))]
        if len(hit) == 1:
            return hit[0], hit, ""
        return None, [], f"Không thấy mã {want} trong danh sách Sản phẩm (đang bán)."
    codes = _codes(text)
    if not codes:
        return None, [], "Chữ đã gõ không có số model (vd. 107a, 85A, LBP2900)."
    words = _words(text)
    scored = []
    for p in rows:
        pc = _codes(f"{p.name} {p.model}")
        common = codes & pc
        if not same_model(codes, pc):
            continue
        scored.append((len(common) * 10 + len(words & _words(f"{p.name} {p.brand}")), p))
    if not scored:
        return None, [], f"Không có mã hàng nào mang model {', '.join(sorted(codes)).upper()}."
    scored.sort(key=lambda x: (-x[0], x[1].ext_code))
    best = scored[0][0]
    top = [p for s, p in scored if s == best]
    if len(top) == 1:
        return top[0], [p for _, p in scored[:MAX_CANDIDATES]], ""
    return None, [p for _, p in scored[:MAX_CANDIDATES]], (f"{len(top)} mã hàng cùng model, máy không đoán. "
                                                            "Gõ thêm hãng hoặc mã TD lần sau sẽ tự khớp.")


def web_item_of(session: Session, p: Product) -> WebItem | None:
    """Trang sản phẩm đang có trên web của mã này: đã ghép, hoặc ô SKU trên web đúng mã TD."""
    if p.web_item_id:
        w = session.get(WebItem, p.web_item_id)
        if w is not None:
            return w
    hit = session.scalars(select(WebItem).where(WebItem.client_id == p.client_id, WebItem.kind == "product",
                                                func.upper(WebItem.sku) == p.ext_code.upper())).all()
    return hit[0] if len(hit) == 1 else None


def _route(session: Session, row: ProductIntake, p: Product, by: str) -> None:
    row.product_id = p.id
    row.candidates = []
    w = web_item_of(session, p)
    row.web_item_id = w.id if w else None
    row.status = "BO_SUNG" if w else "MOI"
    row.note = (f"Web đã có \"{w.title[:120]}\": không tạo trang trùng, chỉ làm bộ ảnh." if w
                else f"Web chưa có {p.ext_code}: chờ tạo trang sản phẩm.")
    row.decided_by = by[:120]
    # làm lại sau khi đã bỏ: quên việc Đăng web cũ để gửi việc mới, nhắn Zalo lại trước khi hẹn tự đăng
    row.ext_job, row.ext_state, row.ext_link = "", "", ""
    row.sent_at = row.notified_at = row.photos_at = None


def _ask(session: Session, row: ProductIntake, candidates: list[Product], why: str) -> None:
    row.status = "CAN_CHON"
    row.product_id = None
    row.web_item_id = None
    row.candidates = [_brief(p) for p in candidates]
    row.note = why[:300]
    outbox.add(session, "SP_CHON_MA", {"model": row.model_text or row.title or "(chưa gõ model)", "ly_do": why[:160],
                                       "duong_dan": page_of(row.client_id) + f"#p{row.id}"},
               client_id=row.client_id, dedupe_key=f"sp-chon-ma:{row.id}")


def settle(session: Session, row: ProductIntake, by: str = "Máy") -> ProductIntake:
    """Chốt một đợt: khớp mã rồi chia nhánh. Không commit."""
    if row.status != "TAI":
        return row
    if not row.asset_ids:
        row.status = "BO_QUA"
        row.note = "Đợt này không có ảnh nào (chỉ video hoặc tải lỗi)."
        return row
    text = f"{row.model_text} {row.title}".strip()
    p, cands, why = match(session, row.client_id, text)
    if p is None and _TD.search(text):  # mã TD vừa tạo bên app quản lý, chưa tới lượt đồng bộ: hỏi ngay rồi khớp lại
        try:
            from . import erp_sync
            if erp_sync.refresh_products(session, get_client_row(session, row.client_id)):
                p, cands, why = match(session, row.client_id, text)
        except Exception:  # noqa: BLE001  (app quản lý tắt, lỗi mạng: vẫn hỏi anh như cũ)
            pass
    if p is not None:
        _route(session, row, p, by)
    else:
        _ask(session, row, cands, why)
    audit.log(session, None, "intake.settle", row.client_id, intake_id=row.id, status=row.status,
              product_id=row.product_id)
    return row


def finish(session: Session, user: User, client_id: int, batch: str, model_text: str = "", title: str = "") -> dict:
    """Trang tải báo xong một đợt. Trả câu báo ngắn cho trang tải."""
    client = get_client(session, user, client_id)
    if not BATCH.match(batch or ""):
        raise BusinessError("BAD_UPLOAD", "Mã đợt tải không hợp lệ, tải lại trang rồi thử lại.")
    row = session.scalar(select(ProductIntake).where(ProductIntake.client_id == client.id,
                                                     ProductIntake.batch == batch).with_for_update())
    if row is None:
        return {"trang_thai": "", "tin": "Đợt này chưa có ảnh nào tải xong nên chưa tạo phiếu sản phẩm."}
    if row.status == "TAI":
        row.model_text = " ".join((model_text or "").split())[:200] or row.model_text
        row.title = " ".join((title or "").split())[:200] or row.title
        settle(session, row, user.full_name)
    session.commit()
    if row.status == "MOI":  # gửi ngay sang Đăng web của app quản lý (Đợt 2), lỗi thì lượt mỗi giờ gửi lại
        from . import intake_publish
        intake_publish.run_quietly(session, client.id)
    if row.status == "CAN_CHON":  # nhắn Zalo ngay, khỏi chờ lượt n8n mỗi giờ; lỗi thì để hộp thư ra gửi sau
        try:
            from .config import get_settings
            from .zalo import flush_outbox
            flush_outbox(session, get_settings().public_url.rstrip("/"))
        except Exception:  # noqa: BLE001
            session.rollback()
    return {"trang_thai": row.status, "tin": message(row)}


def message(row: ProductIntake) -> str:
    code = row.product.ext_code if row.product else ""
    if row.status == "MOI":
        return f"Khớp {code}. Web chưa có sản phẩm này: đã đưa vào hàng chờ tạo trang."
    if row.status == "GUI":
        return (f"Khớp {code}. Đã gửi sang Đăng web, máy đang soạn (không giá). Soạn xong app nhắn Zalo, "
                "4 giờ sau tự đăng nếu anh không hoãn.")
    if row.status == "BO_SUNG":
        return f"Khớp {code}. Web đã có sản phẩm này: không tạo trùng, chỉ làm thêm bộ ảnh."
    if row.status == "CAN_CHON":
        return f"Chưa khớp chắc mã hàng ({row.note}) Đã nhắn Zalo để anh chọn mã."
    return row.note


def sweep(session: Session, client_id: int | None = None) -> int:
    """Đợt tải dở quá 30 phút (đóng trang trước khi báo xong) thì tự chốt. Commit."""
    q = select(ProductIntake).where(ProductIntake.status == "TAI", ProductIntake.updated_at < _now() - IDLE)
    if client_id:
        q = q.where(ProductIntake.client_id == client_id)
    rows = session.scalars(q.with_for_update(skip_locked=True)).all()
    for r in rows:
        settle(session, r)
    session.commit()
    return len(rows)


def get_client_row(session: Session, client_id: int):
    from .models import Client
    return session.get(Client, client_id)


def rematch(session: Session, client_id: int | None = None) -> int:
    """Sau mỗi lượt đồng bộ app quản lý: phiếu đang "Cần anh chọn mã" mà giờ khớp chắc được một mã (thường là mã TD
    vừa tạo) thì tự chuyển sang tạo trang / bổ sung ảnh, gửi luôn sang Đăng web. Vẫn không chắc thì để nguyên. Commit."""
    q = select(ProductIntake).where(ProductIntake.status == "CAN_CHON")
    if client_id:
        q = q.where(ProductIntake.client_id == client_id)
    n = 0
    for row in session.scalars(q.with_for_update(skip_locked=True)).all():
        if not row.asset_ids:
            continue
        p, _, _ = match(session, row.client_id, f"{row.model_text} {row.title}".strip())
        if p is not None:
            _route(session, row, p, "Máy (sau đồng bộ)")
            # tin Zalo hỏi chọn mã chưa gửi thì thôi gửi (đã tự khớp)
            session.execute(update(OutboxEvent).where(OutboxEvent.dedupe_key == f"sp-chon-ma:{row.id}",
                                                      OutboxEvent.status == "CHO").values(status="BO"))
            audit.log(session, None, "intake.rematch", row.client_id, intake_id=row.id, product_id=p.id,
                      status=row.status)
            n += 1
    session.commit()
    if n:
        from . import intake_publish
        intake_publish.run_quietly(session, client_id)
    return n


# ---------- Anh xem, chọn ----------

def _need_reviewer(user: User) -> None:
    if user.role not in ("owner", "approver"):
        raise BusinessError("FORBIDDEN", "Chỉ Chủ hoặc Người duyệt chọn mã hàng cho ảnh sản phẩm.", status=403)


def list_rows(session: Session, user: User, client_id: int, limit: int | None = 60) -> list[ProductIntake]:
    client = get_client(session, user, client_id)
    sweep(session, client.id)
    return list(session.scalars(select(ProductIntake).where(ProductIntake.client_id == client.id)
                                .order_by(ProductIntake.status != "CAN_CHON", ProductIntake.id.desc()).limit(limit)))


def get_row(session: Session, user: User, intake_id: int) -> ProductIntake:
    row = session.get(ProductIntake, intake_id)
    if row is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu sản phẩm này.", status=404)
    get_client(session, user, row.client_id)
    return row


def choose(session: Session, user: User, intake_id: int, product_id: int | None = None, code: str = "") -> ProductIntake:
    """Anh chọn mã (từ danh sách gợi ý, hoặc gõ mã TD). Đợt đã sang bước sau thì không đổi được ở đây."""
    _need_reviewer(user)
    row = get_row(session, user, intake_id)
    if row.status not in ("CAN_CHON", "BO_QUA"):
        raise BusinessError("DONE", "Phiếu này đã khớp mã rồi.")
    p = None
    if product_id:
        p = session.get(Product, product_id)
    elif code.strip():
        want = code.strip().upper().replace(" ", "")
        p = session.scalar(select(Product).where(Product.client_id == row.client_id,
                                                 func.upper(func.replace(Product.ext_code, " ", "")) == want))
    if p is None or p.client_id != row.client_id:
        raise BusinessError("NOT_FOUND", "Không thấy mã hàng này trong danh sách Sản phẩm của khách.")
    if not row.asset_ids:
        raise BusinessError("NO_PHOTO", "Đợt này không có ảnh nào nên không tạo trang được.")
    _route(session, row, p, user.full_name)
    audit.log(session, user.id, "intake.choose", row.client_id, intake_id=row.id, product_id=p.id, status=row.status)
    session.commit()
    if row.status == "MOI":
        from . import intake_publish
        intake_publish.run_quietly(session, row.client_id)
    return row


def skip(session: Session, user: User, intake_id: int) -> ProductIntake:
    _need_reviewer(user)
    row = get_row(session, user, intake_id)
    if row.status not in ("CAN_CHON", "MOI", "BO_SUNG"):
        raise BusinessError("DONE", "Phiếu này không bỏ qua được nữa.")
    row.status = "BO_QUA"
    row.note = f"{user.full_name} bỏ qua."
    audit.log(session, user.id, "intake.skip", row.client_id, intake_id=row.id)
    session.commit()
    return row


def photos(session: Session, row: ProductIntake) -> list[MediaAsset]:
    ids = [int(i) for i in (row.asset_ids or [])][:12]
    if not ids:
        return []
    found = {a.id: a for a in session.scalars(select(MediaAsset).where(MediaAsset.id.in_(ids),
                                                                       MediaAsset.client_id == row.client_id))}
    return [found[i] for i in ids if i in found]
