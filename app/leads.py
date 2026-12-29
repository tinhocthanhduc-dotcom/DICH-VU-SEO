"""Growth OS Đợt 3 (D3-4): khách hỏi được ghi nhận (tầng 2 của phễu).

- Nhân viên ghi khi tiếp nhận một nhu cầu mua thật (gọi, Zalo, báo giá web, tin sàn) bằng form nhanh trên điện thoại.
- KHÔNG lưu số điện thoại, tên khách: ô nhu cầu có SĐT thì app chặn.
- Chỉ gắn chiến dịch khi có bằng chứng: khách đọc mã giới thiệu / mã chiến dịch (khớp chiến dịch của khách, còn trong
  thời gian chạy + 30 ngày), hoặc nhân viên chọn chiến dịch (ghi bằng chứng "Nhân viên xác định").
- Nguồn chính sau này là app quản lý (khi phiếu ERP xong); lúc đó Growth OS chỉ đọc (source_system = ERP).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .models import LEAD_CHANNELS, LEAD_STATUSES, AuditLog, Campaign, Lead, Product, User

_VN = timezone(timedelta(hours=7))
_PHONE = re.compile(r"(?:\+?84|0)(?:[\s.\-]?\d){8,10}")
GRACE_DAYS = 30  # khách đọc mã sau khi chiến dịch kết thúc vẫn tính trong 30 ngày


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def recent(session: Session, user: User, client_id: int, limit: int | None = 30) -> list[Lead]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(Lead).where(Lead.client_id == client.id)
                                .order_by(Lead.at.desc(), Lead.id.desc()).limit(limit)))


def get_lead(session: Session, user: User, lead_id: int) -> Lead:
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy khách hỏi.", status=404)
    get_client(session, user, lead.client_id)
    return lead


def match_campaign(session: Session, client_id: int, heard: str, at: datetime) -> tuple[Campaign | None, str]:
    """Mã khách đọc → chiến dịch + loại bằng chứng. Không khớp hoặc ngoài thời gian thì không gắn."""
    heard = re.sub(r"[^A-Z0-9-]", "", (heard or "").upper())
    if not heard:
        return None, ""
    c = session.scalar(select(Campaign).where(Campaign.client_id == client_id,
                                              or_(Campaign.ref_code == heard, Campaign.code == heard)))
    if c is None or c.status == "NHAP":
        return None, ""
    day = at.astimezone(_VN).date()
    if not c.start_date <= day <= c.end_date + timedelta(days=GRACE_DAYS):
        return None, ""
    return c, ("MA_CD" if c.code == heard else "MA_GIOI_THIEU")


def _next_code(session: Session, client_id: int, at: datetime) -> str:
    """Số lớn nhất đã dùng trong tháng + 1. Không đếm số dòng: gộp hai dòng trùng (one_sync.merge) làm mất bớt dòng, đếm thì ra số đã có.
    Số của dòng đã gộp (còn trong nhật ký) cũng tính, để một mã không chỉ hai khách."""
    prefix = f"L-{at.astimezone(_VN):%y%m}-"
    merged = AuditLog.detail["gop_tu"].astext
    used = [*session.scalars(select(Lead.code).where(Lead.client_id == client_id, Lead.code.like(prefix + "%"))),
            *session.scalars(select(merged).where(AuditLog.client_id == client_id, AuditLog.action == "lead.merge",
                                                  merged.like(prefix + "%")))]
    return f"{prefix}{max((int(n) for c in used if (n := c.removeprefix(prefix)).isdigit()), default=0) + 1:04d}"


def add(session: Session, client_id: int, at: datetime, code_at: datetime | None = None, **values) -> Lead:
    """Thêm một khách hỏi với số kế tiếp. Người khác vừa lấy mất số đó thì thử số sau; việc đang làm dở trong phiên vẫn còn."""
    session.flush()
    for _ in range(3):
        lead = Lead(client_id=client_id, code=_next_code(session, client_id, code_at or at), at=at, **values)
        try:
            with session.begin_nested():
                session.add(lead)
            return lead
        except IntegrityError:
            continue
    raise BusinessError("BUSY", "Chưa ghi được, bấm lại.")


def record(session: Session, user: User, client_id: int, form: dict, now: datetime | None = None) -> Lead:
    client = get_client(session, user, client_id)
    channel = (form.get("channel") or "").strip()
    if channel not in LEAD_CHANNELS:
        raise _bad("Chọn khách hỏi qua kênh nào.")
    need = " ".join((form.get("need") or "").split())[:500]
    if _PHONE.search(need):
        raise _bad("Không ghi số điện thoại khách vào đây (app không lưu SĐT). Chỉ ghi khách cần gì.")
    at = now or datetime.now(timezone.utc)
    pid = (form.get("product_id") or "").strip()
    product = session.get(Product, int(pid)) if pid.isdigit() else None
    if product is not None and product.client_id != client.id:
        product = None
    heard = (form.get("code_heard") or "").strip().upper()[:24]
    campaign, evidence = match_campaign(session, client.id, heard, at)
    cid = (form.get("campaign_id") or "").strip()
    if campaign is None and cid.isdigit():  # nhân viên tự chọn chiến dịch (biết khách đến từ bài nào)
        c = session.get(Campaign, int(cid))
        if c is not None and c.client_id == client.id and c.status != "NHAP":
            campaign, evidence = c, "NHAN_VIEN"
    lead = add(session, client.id, at, channel=channel, product_id=product.id if product else None,
               campaign_id=campaign.id if campaign else None, evidence=evidence, code_heard=heard, need=need,
               taken_by=user.full_name)
    from . import one_sync  # tránh vòng import
    one_sync.merge_recorded(session, user, lead)
    audit.log(session, user.id, "lead.create", client.id, lead_id=lead.id, campaign_id=lead.campaign_id)
    session.commit()
    return lead


# ---------- Ghi cuộc gọi hotline: 3 chạm (lộ trình kênh 2027, T1 Google Business) ----------
# Chạm 1 mở màn, chạm 2 chọn khách biết mình qua đâu, chạm 3 chọn khách cần gì là ghi xong. Kênh của khách hỏi là nơi
# khách biết mình (để báo cáo tính đúng nguồn), còn "gọi hotline" ghi ở đầu nhu cầu. Không hỏi SĐT, không hỏi tên.
CALL_SOURCES = {"MAPS": "Google Maps", "WEB": "Web / Google", "FACEBOOK": "Facebook", "KHACH_CU": "Khách cũ",
                "GIOI_THIEU": "Được giới thiệu", "DIEN_THOAI": "Không rõ / không hỏi"}
CALL_NEEDS = {"MUC": "Mực, vật tư", "SUA": "Sửa máy, bảo trì", "MAY": "Mua máy in", "KHAC": "Việc khác"}
CALL_PREFIX = "Gọi hotline"


def record_call(session: Session, user: User, client_id: int, form: dict, now: datetime | None = None) -> Lead:
    source = (form.get("source") or "").strip()
    if source not in CALL_SOURCES:
        raise _bad("Chọn khách biết mình qua đâu (bấm một ô ở bước 1).")
    kind = (form.get("kind") or "").strip()
    if kind not in CALL_NEEDS:
        raise _bad("Chọn khách cần gì.")
    extra = " ".join((form.get("need") or "").split())
    need = f"{CALL_PREFIX} · {CALL_NEEDS[kind]}" + (f" · {extra}" if extra else "")
    return record(session, user, client_id, {"channel": source, "need": need,
                                             "code_heard": form.get("code_heard") or ""}, now=now)


def home_client_id(session: Session, user: User) -> int | None:
    """Khách mặc định cho nút "Ghi cuộc gọi" ở Điều hành: khách nội bộ (Thành Đức), không có thì khách duy nhất."""
    from .clients import list_clients
    rows = [c for c in list_clients(session, user) if c.status != "ENDED"]
    inner = [c for c in rows if c.package == "NOI_BO"]
    if inner:
        return inner[0].id
    return rows[0].id if len(rows) == 1 else None


def set_status(session: Session, user: User, lead_id: int, status: str, quote: str = "", order: str = "") -> Lead:
    lead = get_lead(session, user, lead_id)
    if status not in LEAD_STATUSES:
        raise _bad("Trạng thái không hợp lệ.")
    lead.status = status
    if quote.strip():
        lead.erp_quote_id = quote.strip()[:40]
    if order.strip():
        lead.erp_order_id = order.strip()[:40]
    from . import orders  # tránh vòng import: orders dùng match_campaign ở đây
    session.flush()
    orders.reattribute(session, lead.client_id, [lead.erp_quote_id, lead.erp_order_id])
    audit.log(session, user.id, "lead.status", lead.client_id, lead_id=lead.id, status=status)
    session.commit()
    return lead
