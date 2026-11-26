"""Sản phẩm từ ảnh Đợt 3 (25/11/2026): tự làm Bộ 5 ảnh từ ảnh anh vừa chụp ở cổng tải, rồi đưa lên album trang sản phẩm.

Áp dụng cho phiếu "Web đã có" (BO_SUNG) và phiếu "Đã lên web" (DA_DANG, trang máy vừa tự đăng ở Đợt 2):

1. Bắt đầu (LAM_ANH): mở Bộ ảnh của trang sản phẩm đó (Xưởng ảnh › Bộ ảnh), dùng ảnh vừa chụp làm ảnh gốc ô 01, 02, 03
   (ảnh 01 tách nền trắng như thường), tự xác nhận thông số lấy nguyên từ trang web để ghép ảnh 03 và giao Codex soạn ảnh 04
   (giống nháp chiến dịch tự chạy, anh chốt 17/11). Ảnh 05 tự lấy hộp mực trên web nếu tìm được.
2. Theo dõi: máy ghép xong thì tự duyệt và đưa các ảnh đã duyệt lên trang (ảnh 01 làm ảnh đại diện, ảnh cũ để sau, Hoàn
   tác được ở trang Bộ ảnh). Quá 24 giờ mà còn ảnh máy chưa làm xong (vd. Codex chưa soạn ảnh 04) thì đưa phần đã xong.
3. Xong (CO_ANH): hộp thư ra nhắn anh một tin kèm link trang và link Bộ ảnh.

Không ghi giá, bảo hành lên ảnh (các mẫu bộ ảnh vốn không có ô giá). Chạy cùng lượt n8n mỗi giờ (/n8n/dong-bo-erp).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, outbox
from .errors import BusinessError
from .models import ProductIntake, ProductSheet, User, WebConnection, WebItem

ACTOR = "Máy (sản phẩm từ ảnh)"
START_PER_RUN = 3          # mỗi lượt mở tối đa chừng này bộ ảnh (ghép ảnh, tách nền tốn CPU Z2)
GIVE_UP = timedelta(hours=24)
WEB_REFRESH = timedelta(minutes=50)   # lượt n8n mỗi giờ: trang vừa đăng thì lấy lại danh sách web


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _owner(session: Session) -> User | None:
    return session.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id))


def _web_item(session: Session, row: ProductIntake) -> WebItem | None:
    from .product_intake import web_item_of
    if row.web_item_id:
        w = session.get(WebItem, row.web_item_id)
        if w is not None:
            return w
    return web_item_of(session, row.product) if row.product else None


def _photos(session: Session, row: ProductIntake) -> list[str]:
    from .product_intake import photos
    return [a.file for a in photos(session, row) if a.kind == "GOC" and a.file]


def sheet_of(session: Session, row: ProductIntake) -> ProductSheet | None:
    w = _web_item(session, row)
    if w is None:
        return None
    return session.scalar(select(ProductSheet).where(ProductSheet.client_id == row.client_id,
                                                     ProductSheet.product_ref == str(w.wp_id)))


def _refresh_web(session: Session, client_id: int, http=None) -> bool:
    """Trang vừa đăng chưa có trong danh sách web của app: lấy lại danh sách (tối đa 1 lần/giờ mỗi khách)."""
    from . import web_index
    from .models import Client
    client = session.get(Client, client_id)
    if client is None or session.get(WebConnection, client_id) is None:
        return False
    if client.web_synced_at and _now() - client.web_synced_at < WEB_REFRESH:
        return False
    try:
        web_index.sync_client(session, None, client_id, http=http, client=client)
    except BusinessError:
        session.rollback()
        return False
    return True


def start(session: Session, owner: User, row: ProductIntake, http=None) -> str:
    """Mở bộ ảnh với ảnh vừa chụp. Trả "" nếu đã mở, còn không lý do (để lượt sau thử lại). Commit."""
    from . import auto_campaigns, product_sets
    from .team import product_dict
    w = _web_item(session, row)
    if w is None and row.status == "DA_DANG" and _refresh_web(session, row.client_id, http):
        w = _web_item(session, row)
    if w is None:
        row.note = "Chờ app lấy trang sản phẩm mới từ web về (đồng bộ web) rồi mới làm bộ ảnh."
        session.commit()
        return row.note
    if session.get(WebConnection, row.client_id) is None:
        row.note = "Khách chưa nối web, chưa đưa bộ ảnh lên được."
        session.commit()
        return row.note
    files = _photos(session, row)
    if not files:
        row.status, row.note = "BO_QUA", "Đợt này không còn ảnh nào để làm bộ ảnh."
        session.commit()
        return row.note
    product = {**product_dict(w), "image": ""}   # ảnh gốc là ảnh vừa chụp, không tải ảnh đại diện cũ trên web
    try:
        old = session.scalar(select(ProductSheet.batch).where(ProductSheet.client_id == row.client_id,
                                                              ProductSheet.product_ref == str(w.wp_id)))
        sheet = product_sets.create_set(session, owner, row.client_id, product, http)
        photos = {"01": files[0], "02": files[1] if len(files) > 1 else files[0], "03": files[0]}
        sheet.photo = files[0]
        extra = {**(sheet.extra or {}), "photos": photos, "intake": row.id}
        if sheet.batch != old:
            extra["web"] = {}   # bộ mới: lần đưa lên web trước (nếu có) không chặn lần này
        sheet.extra = extra
        product_sets._log(sheet, ACTOR, f"Dùng {len(files)} ảnh chụp ở cổng tải làm ảnh gốc ô 01–03")
        for slot, p in product_sets.set_projects(session, sheet).items():
            if slot in ("01", "02", "03") and p.status != "DONE":
                product_sets._sync(p, sheet)
                product_sets._render(session, p, ACTOR)
        session.commit()
        sheet = product_sets.create_set(session, owner, row.client_id, product, http)  # thêm ô 01/02 vừa đủ ảnh
        auto_campaigns.confirm_web_specs(session, owner, sheet.id)
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        row = session.get(ProductIntake, row.id)
        row.note = f"Chưa làm được bộ ảnh: {e.message}"[:300]
        session.commit()
        return row.note
    row = session.get(ProductIntake, row.id)
    row.status, row.web_item_id, row.photos_at = "LAM_ANH", w.id, _now()
    row.note = "Đang làm bộ ảnh từ ảnh vừa chụp (tách nền, khung, thông số). Xong máy tự duyệt và đưa lên album."
    audit.log(session, None, "intake.photos_start", row.client_id, intake_id=row.id, sheet_id=sheet.id)
    session.commit()
    return ""


def _publish_done(session: Session, owner: User, sheet: ProductSheet, http=None) -> str:
    """Quá hạn chờ: đưa lên web các ảnh đã xong (bỏ qua ảnh máy chưa làm được)."""
    from . import product_sets, studio
    for p in product_sets.set_projects(session, sheet).values():
        try:
            if p.status == "DRAFT" and studio.ready_to_send(p):
                studio.team_approve(session, owner, p.id)
            if p.status in ("TEAM_OK", "CLIENT_REVIEW"):
                studio.approve_on_behalf(session, owner, p.id, "Tự duyệt (sản phẩm từ ảnh)")
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
    product_sets.publish(session, owner, sheet.id, http=http)
    return "Đưa lên web các ảnh đã xong (ảnh còn lại máy chưa làm được sau 24 giờ)."


def follow(session: Session, owner: User, row: ProductIntake, http=None) -> None:
    """Máy ghép xong thì tự duyệt và đưa lên album. Commit."""
    from . import auto_campaigns, product_sets
    sheet = sheet_of(session, row)
    if sheet is None:
        row.status, row.note = "BO_SUNG", "Không thấy bộ ảnh, làm lại từ đầu ở lượt sau."
        session.commit()
        return
    note, pending = auto_campaigns._images_part(session, owner, {"sheet_id": sheet.id}, http)
    row = session.get(ProductIntake, row.id)
    sheet = session.get(ProductSheet, sheet.id)
    if pending and row.photos_at and _now() - row.photos_at > GIVE_UP:
        try:
            note = _publish_done(session, owner, sheet, http)
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            row = session.get(ProductIntake, row.id)
            note = f"Bộ ảnh chưa lên web: {e.message}"
        sheet = session.get(ProductSheet, sheet.id)
    elif pending:
        return
    web = product_sets.web_state(sheet)
    if web.get("new"):
        w = _web_item(session, row)
        row.status = "CO_ANH"
        row.note = f"Đã đưa {len(web['new'])} ảnh lên album trang sản phẩm (ảnh 01 làm ảnh đại diện)."
        outbox.add(session, "SP_BO_ANH", {"ma": row.product.ext_code if row.product else "", "so_anh": len(web["new"]),
                                          "link": w.link if w else "", "duong_dan": f"/xuong-anh/bo/{sheet.id}"},
                   client_id=row.client_id, dedupe_key=f"sp-bo-anh:{row.id}:{sheet.batch}")
        audit.log(session, None, "intake.photos_done", row.client_id, intake_id=row.id, sheet_id=sheet.id)
    elif note:
        row.note = note[:300]
    session.commit()


def run(session: Session, http=None, client_id: int | None = None) -> dict:
    """Mở bộ ảnh cho phiếu mới và theo dõi phiếu đang làm. Không có tài khoản Chủ thì không làm gì."""
    owner = _owner(session)
    if owner is None:
        return {"mo": 0, "theo_doi": 0}
    opened = followed = 0
    q = select(ProductIntake).where(ProductIntake.status.in_(("BO_SUNG", "DA_DANG")),
                                    ProductIntake.product_id.isnot(None))
    if client_id:
        q = q.where(ProductIntake.client_id == client_id)
    for row in session.scalars(q.order_by(ProductIntake.id).limit(50)).all():
        if opened >= START_PER_RUN:
            break
        opened += start(session, owner, row, http) == ""
    q = select(ProductIntake).where(ProductIntake.status == "LAM_ANH")
    if client_id:
        q = q.where(ProductIntake.client_id == client_id)
    for row in session.scalars(q.order_by(ProductIntake.id)).all():
        follow(session, owner, row, http)
        followed += 1
    return {"mo": opened, "theo_doi": followed}
