"""Bộ ảnh sản phẩm chỉ làm cho máy in (anh Tuấn chốt 29/12/2026).

Máy tự xếp việc Bộ ảnh (Đội AI mỗi tuần, nháp chiến dịch từ Cơ hội bán) chỉ chọn sản phẩm là máy in; mực, linh kiện,
vật tư và loại khác không tự làm bộ ảnh nữa. Phiếu Bộ ảnh Đội AI đang mở của sản phẩm không phải máy in thì máy bỏ
phiếu (ghi lý do) và dừng việc AI/vẽ đang chờ của bộ đó. Anh vẫn bấm tay "Làm bộ ảnh" được cho sản phẩm bất kỳ, ảnh từ
cổng tải cũng giữ như cũ.

Nhận biết máy in: theo danh mục sản phẩm trên web (web_items.categories, tên bắt đầu "Máy in", "Máy đa năng",
"Máy laser"). Chưa có danh mục (chưa đồng bộ lại web) thì đoán theo tên; không chắc thì coi như chưa biết và không bỏ.
"""
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .models import ProductSheet, TeamTask, WebItem

REASON = "Anh chỉ làm bộ ảnh cho máy in (29/12/2026): sản phẩm này không phải máy in nên máy không làm bộ ảnh."
ACTOR = "Máy (chỉ máy in)"
PRINTER = ("may in", "may da nang", "may laser")
NOT_PRINTER = ("hop muc", "muc ", "trong ", "drum", "ruy bang", "bang muc", "gat ", "truc ", "bao lua", "rulo",
               "giay", "chuot", "ban phim", "man hinh", "o cung", "cable", "cap ", "linh kien", "bo nguon", "bo vo",
               "cum say", "formatter", "hop quang", "may scan", "bo ecu", "chip", "bot muc", "vat tu", "film", "phim")


def norm(text: str) -> str:
    t = (text or "").replace("đ", "d").replace("Đ", "D")
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()
    return " ".join(t.split()) + " "


def is_printer(w: WebItem | None) -> bool | None:
    """True = máy in, False = không phải, None = chưa biết."""
    if w is None:
        return None
    cats = [norm(c) for c in (getattr(w, "categories", None) or []) if c]
    if cats:
        return any(c.startswith(PRINTER) for c in cats)
    title = norm(w.title)
    if title.startswith(PRINTER):
        return True
    if title.startswith(NOT_PRINTER):
        return False
    return None


def web_item(session: Session, sheet: ProductSheet) -> WebItem | None:
    if not (sheet.product_ref or "").isdigit():
        return None
    return session.scalar(select(WebItem).where(WebItem.client_id == sheet.client_id, WebItem.kind == "product",
                                                WebItem.wp_id == int(sheet.product_ref)))


def paused(sheet: ProductSheet) -> bool:
    return bool((sheet.extra or {}).get("paused"))


def stop_sheet(session: Session, sheet: ProductSheet) -> int:
    """Dừng việc máy đang chờ của bộ: bỏ việc AI đang xếp hàng và việc vẽ chưa chạy (phiếu ảnh giữ nguyên). Không commit."""
    from .product_sets import _log, set_projects
    sheet.extra = {**(sheet.extra or {}), "paused": REASON}
    n = 0
    for p in set_projects(session, sheet).values():
        if p.status == "DONE":
            continue
        if p.ai_status == "QUEUED":
            p.ai_task = p.ai_status = ""
            n += 1
        for j in [j for j in p.image_jobs if j.status == "QUEUED"]:
            p.image_jobs.remove(j)
            n += 1
    _log(sheet, ACTOR, REASON)
    return n


def stop_others(session: Session) -> int:
    """Lượt mỗi giờ: phiếu Bộ ảnh Đội AI còn mở mà sản phẩm không phải máy in → bỏ phiếu + dừng việc chờ. Có commit."""
    from .team import FINAL
    done = 0
    for t in session.scalars(select(TeamTask).where(TeamTask.kind == "BO_ANH", TeamTask.status.not_in(FINAL))).all():
        kind, _, rid = (t.ref or "").partition(":")
        sheet = session.get(ProductSheet, int(rid)) if kind == "sheet" and rid.isdigit() else None
        if sheet is None or is_printer(web_item(session, sheet)) is not False:
            continue
        jobs = stop_sheet(session, sheet)
        t.status, t.note, t.done_at = "BO", REASON, datetime.now(timezone.utc)
        audit.log(session, None, "product_set.not_printer", sheet.client_id, sheet_id=sheet.id, task_id=t.id,
                  viec_dung=jobs)
        session.commit()
        done += 1
    return done

