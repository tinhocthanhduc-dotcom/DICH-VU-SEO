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

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .models import LEAD_CHANNELS, LEAD_STATUSES, Campaign, Lead, Product, User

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
    prefix = f"L-{at.astimezone(_VN):%y%m}-"
    n = session.scalar(select(func.count()).select_from(Lead).where(Lead.client_id == client_id,
                                                                    Lead.code.like(prefix + "%"))) or 0
    return f"{prefix}{n + 1:04d}"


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
    for _ in range(3):
        lead = Lead(client_id=client.id, code=_next_code(session, client.id, at), at=at, channel=channel,
                    product_id=product.id if product else None, campaign_id=campaign.id if campaign else None,
                    evidence=evidence, code_heard=heard, need=need, taken_by=user.full_name)
        session.add(lead)
        try:
            session.flush()
            break
        except IntegrityError:  # hai người ghi cùng lúc trùng số: thử số kế tiếp
            session.rollback()
    else:
        raise BusinessError("BUSY", "Chưa ghi được, bấm lại.")
    audit.log(session, user.id, "lead.create", client.id, lead_id=lead.id, campaign_id=lead.campaign_id)
    session.commit()
    return lead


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
