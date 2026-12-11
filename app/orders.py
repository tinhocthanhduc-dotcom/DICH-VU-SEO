"""Growth OS Đợt 3 (D3-8): báo giá / đơn (tầng 3 của phễu) và quy thuộc 4 mức.

Tới khi phiếu ERP xong, đơn vào bằng nhập tay hoặc dán CSV; sau đó ERP đẩy sang (source_system = ERP).
- KHÔNG lưu giá vốn, KHÔNG lưu SĐT / tên khách: ô khách chỉ được băm (HMAC) để biết mua lại.
- Mỗi đơn một dòng quy thuộc (PRD 11.3): A mã chiến dịch trên đơn hoặc khách hỏi khách tự đọc mã; B khách hỏi được
  nhân viên gắn chiến dịch; C chỉ biết kênh (không gán chiến dịch); D chưa rõ.
- Đếm (PRD 11.4): một đơn một lần; báo giá đã thành đơn thì không đếm báo giá; hủy thì loại; hoàn thì trừ phần hoàn.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .leads import match_campaign
from .models import (COUNTED_STATUSES, LEAD_CHANNELS, ORDER_KINDS, ORDER_STATUSES, Attribution, Campaign, ErpOrder, Lead,
                     User)

_VN = timezone(timedelta(hours=7))
WAIT_DAYS = 14   # hết cửa sổ rồi chờ thêm 14 ngày (đơn hủy/hoàn, dữ liệu đến muộn) mới coi là đủ
WINDOWS = (7, 30)
MARKET_SYSTEMS = ("SHOPEE", "TIKTOK")   # đơn đọc từ sàn (app/marketplace.py): bản sao, đơn ERP / nhập tay thắng
COST_WORDS = re.compile(r"gia.?von|cost|cogs|von", re.I)
CSV_COLS = ["ma", "loai", "trang_thai", "ngay", "doanh_thu", "hoan", "nguon", "ma_cd", "ma_khach_hoi", "ma_don_web",
            "thay_bao_gia", "khach"]


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _money(raw: str) -> int:
    digits = re.sub(r"[^\d]", "", raw or "")
    return int(digits) if digits else 0


def _day(raw: str) -> date:
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    raise _bad(f"Ngày không đọc được: {raw!r} (ghi 2027-01-20 hoặc 20/01/2027).")


def customer_hash(client_id: int, raw: str) -> str:
    """Băm khách (SĐT hoặc mã khách ERP) để biết mua lại mà không giữ SĐT. Trống thì trống."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    digits = re.sub(r"\D", "", raw)
    key = digits[-9:] if len(digits) >= 9 else raw.upper()
    return hmac.new(get_settings().secret_key.encode(), f"{client_id}:{key}".encode(), hashlib.sha256).hexdigest()


def list_orders(session: Session, user: User, client_id: int, limit: int | None = 50) -> list[ErpOrder]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(ErpOrder).where(ErpOrder.client_id == client.id)
                                .order_by(ErpOrder.order_date.desc(), ErpOrder.id.desc()).limit(limit)))


def _apply(session: Session, client_id: int, row: dict, by: str, source_system: str) -> ErpOrder:
    ext = (row.get("ma") or "").strip()[:40]
    if not ext:
        raise _bad("Thiếu mã báo giá / đơn.")
    kind = (row.get("loai") or "DON").strip().upper()
    kind = {"BG": "BAO_GIA", "BAOGIA": "BAO_GIA", "BAO GIA": "BAO_GIA", "DONHANG": "DON"}.get(kind, kind)
    if kind not in ORDER_KINDS:
        raise _bad(f"{ext}: loại phải là BAO_GIA hoặc DON.")
    status = (row.get("trang_thai") or "XAC_NHAN").strip().upper()
    if status not in ORDER_STATUSES:
        raise _bad(f"{ext}: trạng thái phải là XAC_NHAN, HUY hoặc HOAN.")
    source = (row.get("nguon") or "").strip().upper()
    if source and source not in LEAD_CHANNELS:
        raise _bad(f"{ext}: nguồn {source!r} không có trong danh sách kênh.")
    net, refunded = _money(row.get("doanh_thu", "")), _money(row.get("hoan", ""))
    if refunded > net:
        raise _bad(f"{ext}: tiền hoàn lớn hơn doanh thu.")
    web_ref = (row.get("ma_don_web") or "").strip()[:60]
    o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client_id, ErpOrder.ext_id == ext))
    if web_ref:
        drop_market_twin(session, client_id, web_ref, o)
        twin = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client_id, ErpOrder.web_order_ref == web_ref))
        if twin is not None and (o is None or twin.id != o.id):
            raise _bad(f"{ext}: đơn web/sàn {web_ref} đã có ở {twin.ext_id} (một đơn chỉ tính một lần).")
    if o is None:
        o = ErpOrder(client_id=client_id, ext_id=ext)
        session.add(o)
    o.kind, o.status, o.order_date = kind, status, _day(row.get("ngay", ""))
    o.net_revenue, o.refunded, o.source = net, refunded if status == "HOAN" else 0, source
    o.campaign_code = re.sub(r"[^A-Z0-9-]", "", (row.get("ma_cd") or "").upper())[:24]
    o.lead_code = (row.get("ma_khach_hoi") or "").strip().upper()[:16]
    o.web_order_ref, o.replaces_quote = web_ref, (row.get("thay_bao_gia") or "").strip()[:40]
    if row.get("khach"):
        o.customer_hash = customer_hash(client_id, row["khach"])
    o.source_system, o.by, o.updated_at = source_system, by[:120], datetime.now(timezone.utc)
    session.flush()
    attribute(session, o)
    return o


def drop_market_twin(session: Session, client_id: int, web_ref: str, keep: ErpOrder | None) -> bool:
    """Đơn ERP / nhập tay mang mã đơn sàn mà bản sao đọc từ sàn đã có: bỏ bản sao (đơn ERP thắng, không đếm đôi)."""
    if not web_ref:
        return False
    twins = session.scalars(select(ErpOrder).where(ErpOrder.client_id == client_id,
                                                   ErpOrder.web_order_ref == re.sub(r"\s+", "", web_ref).upper(),
                                                   ErpOrder.source_system.in_(MARKET_SYSTEMS))).all()
    dropped = False
    for t in twins:
        if keep is None or t.id != keep.id:
            session.delete(t)
            dropped = True
    if dropped:
        session.flush()
    return dropped


def save(session: Session, user: User, client_id: int, form: dict) -> ErpOrder:
    client = get_client(session, user, client_id)
    o = _apply(session, client.id, form, user.full_name, "TAY")
    audit.log(session, user.id, "order.save", client.id, order_id=o.id, kind=o.kind)
    session.commit()
    return o


def import_csv(session: Session, user: User, client_id: int, text: str) -> int:
    """Dán CSV (dòng đầu là tên cột). Có cột giá vốn thì từ chối cả tệp. Lỗi dòng nào thì không ghi dòng nào."""
    client = get_client(session, user, client_id)
    reader = csv.DictReader(io.StringIO((text or "").strip()))
    cols = [c.strip().lower() for c in (reader.fieldnames or [])]
    if not cols or "ma" not in cols:
        raise _bad("Dòng đầu phải là tên cột, có cột 'ma'. Mẫu: " + ",".join(CSV_COLS))
    if any(COST_WORDS.search(c) for c in cols):
        raise _bad("Tệp có cột giá vốn: app không nhận giá vốn. Xóa cột đó rồi dán lại.")
    n = 0
    for i, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        try:
            _apply(session, client.id, row, user.full_name, "CSV")
        except BusinessError as e:
            session.rollback()
            raise _bad(f"Dòng {i}: {e.message}") from None
        n += 1
    audit.log(session, user.id, "order.import", client.id, rows=n)
    session.commit()
    return n


def _lead_for(session: Session, o: ErpOrder) -> Lead | None:
    conds = [Lead.erp_order_id == o.ext_id, Lead.erp_quote_id == o.ext_id]
    if o.lead_code:
        conds.append(Lead.code == o.lead_code)
    leads = session.scalars(select(Lead).where(Lead.client_id == o.client_id, or_(*conds))
                            .order_by(Lead.at.desc())).all()
    day_end = datetime.combine(o.order_date, time.max, _VN)
    before = [x for x in leads if x.at <= day_end]  # khách hỏi phải có trước đơn
    with_campaign = [x for x in before if x.campaign_id]
    return (with_campaign or before or [None])[0]


def _decide(session: Session, o: ErpOrder) -> dict:
    at = datetime.combine(o.order_date, time(12), _VN)
    if o.campaign_code:
        c, kind = match_campaign(session, o.client_id, o.campaign_code, at)
        if c is not None:
            return dict(campaign_id=c.id, level="A_TRUC_TIEP", rule="MA_TREN_DON",
                        evidence={"ma": o.campaign_code, "loai_ma": kind})
    lead = _lead_for(session, o)
    if lead is not None and lead.campaign_id:
        direct = lead.evidence in ("MA_CD", "MA_GIOI_THIEU")
        return dict(campaign_id=lead.campaign_id, level="A_TRUC_TIEP" if direct else "B_QUY_TAC",
                    rule="KHACH_HOI_CO_MA" if direct else f"KHACH_HOI_{lead.evidence or 'GAN'}",
                    evidence={"khach_hoi": lead.code, "bang_chung": lead.evidence}, channel=lead.channel)
    if o.kind == "DON" and o.replaces_quote:
        q = session.scalar(select(ErpOrder).where(ErpOrder.client_id == o.client_id, ErpOrder.ext_id == o.replaces_quote,
                                                  ErpOrder.kind == "BAO_GIA"))
        if q is not None and q.attribution is not None and q.attribution.campaign_id:
            a = q.attribution
            return dict(campaign_id=a.campaign_id, level=a.level, rule=f"TU_BAO_GIA:{a.rule}"[:40],
                        evidence={**a.evidence, "bao_gia": q.ext_id}, channel=a.channel)
    channel = o.source or (lead.channel if lead is not None else "")
    if channel:
        return dict(campaign_id=None, level="C_KENH", rule="CHI_BIET_KENH", evidence={"nguon": channel}, channel=channel)
    return dict(campaign_id=None, level="D_CHUA_RO", rule="", evidence={})


def attribute(session: Session, o: ErpOrder) -> Attribution:
    """Ghi (lại) quy thuộc của một đơn: luôn đúng một dòng, tỷ trọng 1."""
    d = _decide(session, o)
    a = o.attribution or Attribution(order_id=o.id)
    a.campaign_id, a.level, a.rule, a.evidence = d["campaign_id"], d["level"], d["rule"], d["evidence"]
    a.channel, a.share = d.get("channel") or o.source, 1.0
    o.attribution = a
    session.flush()
    if o.kind == "BAO_GIA":  # báo giá đổi thì đơn thay nó cũng tính lại
        for child in session.scalars(select(ErpOrder).where(ErpOrder.client_id == o.client_id,
                                                            ErpOrder.replaces_quote == o.ext_id, ErpOrder.kind == "DON")):
            attribute(session, child)
    return a


def reattribute(session: Session, client_id: int, ext_ids: list[str]) -> None:
    """Khách hỏi vừa ghi số báo giá / đơn: tính lại những đơn đó."""
    ext_ids = [x for x in ext_ids if x]
    if not ext_ids:
        return
    for o in session.scalars(select(ErpOrder).where(ErpOrder.client_id == client_id, ErpOrder.ext_id.in_(ext_ids))):
        attribute(session, o)


def counted_revenue(o: ErpOrder) -> int:
    if o.kind != "DON" or o.status not in COUNTED_STATUSES:
        return 0
    return o.net_revenue - o.refunded


def _state(today: date, end: date, orders: list[ErpOrder]) -> str:
    if today <= end:
        return "CHUA_DU"
    settle = end + timedelta(days=WAIT_DAYS)
    if today <= settle:
        return "TAM_TINH"
    if any(o.updated_at.astimezone(_VN).date() > settle for o in orders):
        return "DA_DIEU_CHINH"
    return "DU"


DATA_STATES = {"CHUA_DU": "Chưa đủ (đang trong cửa sổ)", "TAM_TINH": "Tạm tính (còn chờ hủy/hoàn, dữ liệu trễ)",
               "DU": "Đủ", "DA_DIEU_CHINH": "Đã điều chỉnh (có đơn đổi sau khi chốt)"}


def report(session: Session, c: Campaign, today: date | None = None) -> list[dict]:
    """Số của chiến dịch theo cửa sổ 7 / 30 ngày kể từ ngày bắt đầu."""
    today = today or datetime.now(_VN).date()
    rows = session.execute(select(ErpOrder, Attribution).join(Attribution, Attribution.order_id == ErpOrder.id)
                           .where(Attribution.campaign_id == c.id)).all()
    replaced = set(session.scalars(select(ErpOrder.replaces_quote).where(ErpOrder.client_id == c.client_id,
                                                                         ErpOrder.kind == "DON",
                                                                         ErpOrder.replaces_quote != "")))
    out = []
    for days in WINDOWS:
        start, end = c.start_date, c.start_date + timedelta(days=days - 1)
        lo, hi = datetime.combine(start, time.min, _VN), datetime.combine(end, time.max, _VN)
        leads = session.scalars(select(Lead).where(Lead.campaign_id == c.id, Lead.at >= lo, Lead.at <= hi)).all()
        inside = [(o, a) for o, a in rows if start <= o.order_date <= end]
        r = dict(days=days, start=start, end=end, state=_state(today, end, [o for o, _ in inside]), leads=len(leads),
                 quotes=sum(1 for o, _ in inside if o.kind == "BAO_GIA" and o.status in COUNTED_STATUSES and o.ext_id not in replaced))
        for lvl, key in (("A_TRUC_TIEP", "a"), ("B_QUY_TAC", "b")):
            mine = [o for o, a in inside if a.level == lvl and o.kind == "DON"]
            r[f"orders_{key}"] = sum(1 for o in mine if o.status in COUNTED_STATUSES)
            r[f"revenue_{key}"] = sum(counted_revenue(o) for o in mine)
        r["cancelled"] = sum(1 for o, _ in inside if o.kind == "DON" and o.status == "HUY")
        r["refunded"] = sum(o.refunded for o, _ in inside if o.kind == "DON" and o.status == "HOAN")
        out.append(r)
    return out


def channel_only(session: Session, client_id: int, start: date, end: date) -> dict[str, int]:
    """Đơn chỉ biết kênh (mức C) trong khoảng: ghi theo kênh, không gán chiến dịch nào."""
    rows = session.execute(select(Attribution.channel, ErpOrder).join(ErpOrder, Attribution.order_id == ErpOrder.id)
                           .where(ErpOrder.client_id == client_id, Attribution.level == "C_KENH", ErpOrder.kind == "DON",
                                  ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= start,
                                  ErpOrder.order_date <= end)).all()
    out: dict[str, int] = {}
    for ch, _ in rows:
        out[ch] = out.get(ch, 0) + 1
    return out




def attr_label(o: ErpOrder) -> str:
    from .models import ATTRIBUTION_LEVELS
    a = o.attribution
    if a is None:
        return "chưa quy thuộc"
    return ATTRIBUTION_LEVELS[a.level] + (f" → {a.campaign.code}" if a.campaign is not None else "")
