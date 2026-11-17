"""Lãi đóng góp theo chiến dịch (PRD M9-4, 11.5; SAD profit_snapshots).

- App quản lý tính lãi từng đơn (POST /marketing/v1/contribution, khóa riêng "Growth OS · Lãi đóng góp"): doanh thu thuần,
  giá vốn lúc xuất kho, phí nội bộ → lãi trước marketing. App này chỉ CỘNG các số đó theo chiến dịch, nhân phần đơn được
  tính cho chiến dịch (attributions.share), rồi trừ chi phí chiến dịch (Chủ nhập + chi phí AI đã ghi).
- KHÔNG lưu giá vốn từng đơn, từng mã: chỉ giữ một dòng tổng mỗi (chiến dịch, cửa sổ 7/30 ngày) ở profit_snapshots.
- Chỉ tài khoản Chủ xem và sửa. Thiếu thành phần nào (phí sàn, phí thanh toán, đơn nhập tay, chưa nhập chi phí...) thì
  ghi "Lãi ước tính" và liệt kê phần thiếu.
- Đơn tính: mức A/B gắn chiến dịch, đơn bán đã chốt (không hủy), ngày đơn trong cửa sổ — đúng như bảng Kết quả theo cửa sổ.

Trợ lý phân tích đọc bằng summary(session, campaign) / ranking(session, client_id): số nguyên (đồng), khóa tiếng Việt
không dấu, không cần gọi app quản lý.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .errors import BusinessError
from .models import (COUNTED_STATUSES, AiRun, Attribution, Campaign, CampaignCost, Client, ErpOrder, ProfitSnapshot,
                     User)

_VN = timezone(timedelta(hours=7))
WINDOWS = (7, 30)
BATCH = 500                         # app quản lý nhận tối đa 500 đơn mỗi lần
REFRESH_EVERY = timedelta(hours=6)  # lượt đồng bộ ERP mỗi giờ chỉ tính lại chiến dịch có số cũ hơn 6 giờ
KEEP_AFTER_END = 30 + 14            # hết chiến dịch rồi còn tính tiếp 44 ngày (cửa sổ 30 ngày + chờ hủy/hoàn)
AI_KINDS = ("KE_HOACH_CD", "LANDING_CD")
LEVELS = ("A_TRUC_TIEP", "B_QUY_TAC")
MISSING = {"PHI_SAN": "phí sàn", "PHI_THANH_TOAN": "phí cổng thanh toán", "GIA_VON": "giá vốn của vài dòng hàng",
           "CHUA_GIAO": "đơn chưa giao", "DON_NHAP_TAY": "đơn nhập tay (không có trong app quản lý)",
           "KHONG_THAY": "đơn app quản lý không thấy", "CHUA_NHAP_CHI_PHI": "chi phí chiến dịch (chưa nhập khoản nào)"}
ERRORS = {401: "Khóa Lãi đóng góp sai hoặc đã thu hồi. Tạo lại khóa ở app quản lý rồi dán vào deploy/.env (ERP_COST_API_KEY).",
          403: "App quản lý từ chối: khóa không phải khóa Lãi đóng góp, hoặc gọi từ ngoài Z2.",
          423: "Giám đốc đang tạm dừng khóa Lãi đóng góp bên app quản lý."}


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới xem và sửa được lãi.", status=403)


def enabled(client: Client | None = None) -> bool:
    s = get_settings()
    ok = bool(s.erp_cost_api_key) and not s.is_staging
    return ok and (client is None or client.code == s.erp_client_code)


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.erp_api_url.rstrip("/"), timeout=60,
                        headers={"Authorization": f"Bearer {s.erp_cost_api_key}"})


def _today() -> date:
    return datetime.now(_VN).date()


# ---------- Chi phí chiến dịch ----------

def costs(session: Session, c: Campaign) -> list[CampaignCost]:
    return list(session.scalars(select(CampaignCost).where(CampaignCost.campaign_id == c.id)
                                .order_by(CampaignCost.spent_on, CampaignCost.id)))


def _money(raw: str) -> int:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if not digits:
        raise BusinessError("INVALID", "Số tiền phải là số đồng, vd. 500000.", status=400)
    value = int(digits)
    if value > 10_000_000_000:
        raise BusinessError("INVALID", "Số tiền quá lớn, kiểm tra lại.", status=400)
    return value


def add_cost(session: Session, user: User, c: Campaign, form: dict) -> CampaignCost:
    _owner(user)
    label = (form.get("label") or "").strip()[:200]
    if not label:
        raise BusinessError("INVALID", "Ghi khoản chi là gì (vd. Quảng cáo Facebook tuần 1).", status=400)
    try:
        spent = date.fromisoformat((form.get("spent_on") or "").strip()) if form.get("spent_on") else _today()
    except ValueError:
        raise BusinessError("INVALID", "Ngày chi dạng 2027-01-15.", status=400) from None
    row = CampaignCost(client_id=c.client_id, campaign_id=c.id, label=label, amount=_money(form.get("amount")),
                       spent_on=spent, created_by=user.full_name)
    session.add(row)
    session.flush()
    audit.log(session, user.id, "campaign.cost_add", c.client_id, campaign=c.code, amount=row.amount, label=label)
    session.commit()
    return row


def remove_cost(session: Session, user: User, c: Campaign, cost_id: int) -> None:
    _owner(user)
    row = session.get(CampaignCost, cost_id)
    if row is None or row.campaign_id != c.id:
        raise BusinessError("NOT_FOUND", "Không thấy khoản chi này.", status=404)
    audit.log(session, user.id, "campaign.cost_remove", c.client_id, campaign=c.code, amount=row.amount, label=row.label)
    session.delete(row)
    session.commit()


def _ai_cost(session: Session, c: Campaign, end: date) -> int:
    hi = datetime.combine(end, datetime.max.time(), _VN)
    return int(session.scalar(select(func.coalesce(func.sum(AiRun.cost_vnd), 0)).where(
        AiRun.client_id == c.client_id, AiRun.kind.in_(AI_KINDS), AiRun.ref_id == c.id, AiRun.created_at <= hi)) or 0)


# ---------- Tính ----------

def window(c: Campaign, days: int) -> tuple[date, date]:
    return c.start_date, c.start_date + timedelta(days=days - 1)


def _orders(session: Session, c: Campaign, start: date, end: date) -> list[tuple[ErpOrder, float]]:
    rows = session.execute(select(ErpOrder, Attribution.share).join(Attribution, Attribution.order_id == ErpOrder.id)
                           .where(Attribution.campaign_id == c.id, Attribution.level.in_(LEVELS),
                                  ErpOrder.client_id == c.client_id, ErpOrder.kind == "DON",
                                  ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= start,
                                  ErpOrder.order_date <= end)).all()
    return [(o, float(share if share is not None else 1.0)) for o, share in rows]


def _erp_id(o: ErpOrder) -> int | None:
    if o.source_system != "ERP" or not o.erp_key.startswith("DON:"):
        return None
    try:
        return int(o.erp_key[4:])
    except ValueError:
        return None


def _ask(http: httpx.Client, ids: list[int]) -> dict:
    """Gọi app quản lý, gộp kết quả từng đơn theo id. Không gửi chi phí (app này tự trừ)."""
    items, not_found, version = {}, [], ""
    for i in range(0, len(ids), BATCH):
        try:
            r = http.post("/marketing/v1/contribution", json={"order_ids": ids[i:i + BATCH], "marketing_cost": 0})
        except httpx.HTTPError as e:
            raise BusinessError("ERP_DOWN", f"Không gọi được app quản lý ({type(e).__name__}).", status=502) from None
        if r.status_code == 404:
            raise BusinessError("ERP_OLD", "App quản lý chưa có cổng tính lãi (/contribution). Cập nhật app quản lý trước.",
                                status=502)
        if r.status_code in ERRORS:
            raise BusinessError("ERP_REFUSED", ERRORS[r.status_code], status=502)
        if r.status_code != 200:
            raise BusinessError("ERP_ERROR", f"App quản lý trả lỗi {r.status_code} ở /contribution.", status=502)
        data = r.json()
        for it in data.get("items") or []:
            items[int(it["order_id"])] = it
        not_found += [int(x) for x in data.get("not_found") or []]
        version = str(data.get("calc_version") or version)[:40]
    return {"items": items, "not_found": not_found, "calc_version": version}


def compute(session: Session, c: Campaign, http: httpx.Client, today: date | None = None) -> list[ProfitSnapshot]:
    """Tính lại cả hai cửa sổ của một chiến dịch (một lần gọi app quản lý cho cửa sổ 30 ngày, cửa sổ 7 ngày lấy lại)."""
    today = today or _today()
    big_start, big_end = window(c, max(WINDOWS))
    rows = _orders(session, c, big_start, big_end)
    ids = sorted({i for o, _ in rows if (i := _erp_id(o)) is not None})
    got = _ask(http, ids) if ids else {"items": {}, "not_found": [], "calc_version": ""}
    all_costs = costs(session, c)
    now = datetime.now(timezone.utc)
    out = []
    for days in WINDOWS:
        start, end = window(c, days)
        mine = [(o, share) for o, share in rows if start <= o.order_date <= end]
        missing: set[str] = set()
        net = before = 0.0
        counted = 0
        for o, share in mine:
            i = _erp_id(o)
            if i is None:
                missing.add("DON_NHAP_TAY")
                continue
            it = got["items"].get(i)
            if it is None:
                missing.add("KHONG_THAY")
                continue
            counted += 1
            net += int(it.get("net_revenue") or 0) * share
            before += int(it.get("contribution_before_marketing") or 0) * share
            missing.update(m for m in it.get("missing") or [] if isinstance(m, str))
        spent = sum(x.amount for x in all_costs if x.spent_on <= end)
        if not all_costs:
            missing.add("CHUA_NHAP_CHI_PHI")
        ai = _ai_cost(session, c, end)
        if counted and not got["items"]:
            missing.add("KHONG_THAY")
        snap = session.scalar(select(ProfitSnapshot).where(ProfitSnapshot.campaign_id == c.id,
                                                           ProfitSnapshot.window_days == days))
        if snap is None:
            snap = ProfitSnapshot(client_id=c.client_id, campaign_id=c.id, window_days=days)
            session.add(snap)
        snap.window_start, snap.window_end, snap.orders = start, end, counted
        snap.net_revenue, snap.contribution_before_marketing = round(net), round(before)
        snap.marketing_cost, snap.ai_cost = spent, ai
        snap.contribution = round(before) - spent - ai
        snap.missing = sorted(missing)
        snap.is_estimate = bool(missing)
        snap.calc_version, snap.read_at = got["calc_version"], now
        out.append(snap)
    session.flush()
    return out


def due(session: Session, client: Client, today: date | None = None) -> list[Campaign]:
    """Chiến dịch cần số lãi: đã bắt đầu, đang chạy hoặc hết chưa quá 44 ngày."""
    today = today or _today()
    return list(session.scalars(select(Campaign).where(
        Campaign.client_id == client.id, Campaign.status.in_(("DANG_CHAY", "KET_THUC")), Campaign.start_date <= today,
        Campaign.end_date >= today - timedelta(days=KEEP_AFTER_END)).order_by(Campaign.id)))


def refresh(session: Session, user: User | None, c: Campaign, http: httpx.Client | None = None) -> list[ProfitSnapshot]:
    """Nút "Tính lãi ngay" (Chủ). Lỗi thì không ghi gì."""
    if user is not None:
        _owner(user)
    if not enabled(c.client):
        raise BusinessError("DISABLED", "Chưa có khóa Lãi đóng góp (ERP_COST_API_KEY trong deploy/.env), "
                            "hoặc khách này không nhận dữ liệu app quản lý.", status=400)
    own = http is None
    http = http or _client()
    try:
        snaps = compute(session, c, http)
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            http.close()
    audit.log(session, user.id if user else None, "campaign.profit", c.client_id, campaign=c.code,
              orders=snaps[-1].orders if snaps else 0)
    session.commit()
    return snaps


def refresh_due(session: Session, http: httpx.Client | None = None, force: bool = False) -> int:
    """Chạy sau lượt đồng bộ ERP (n8n mỗi giờ): tính lại chiến dịch có số cũ hơn 6 giờ. Trả số chiến dịch đã tính."""
    s = get_settings()
    client = session.scalar(select(Client).where(Client.code == s.erp_client_code))
    if client is None or not enabled(client):
        return 0
    cutoff = datetime.now(timezone.utc) - REFRESH_EVERY
    todo = []
    for c in due(session, client):
        last = session.scalar(select(func.min(ProfitSnapshot.read_at)).where(ProfitSnapshot.campaign_id == c.id))
        if force or last is None or last < cutoff:
            todo.append(c)
    if not todo:
        return 0
    own = http is None
    http = http or _client()
    try:
        for c in todo:
            compute(session, c, http)
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            http.close()
    session.commit()
    return len(todo)


def clear(session: Session, c: Campaign) -> None:
    session.execute(delete(ProfitSnapshot).where(ProfitSnapshot.campaign_id == c.id))


# ---------- Đọc (trang chiến dịch, Báo cáo, Trợ lý phân tích) ----------

def snapshots(session: Session, c: Campaign) -> list[ProfitSnapshot]:
    return list(session.scalars(select(ProfitSnapshot).where(ProfitSnapshot.campaign_id == c.id)
                                .order_by(ProfitSnapshot.window_days)))


def missing_text(codes: list[str]) -> str:
    return ", ".join(MISSING.get(m, m) for m in codes)


def _row(s: ProfitSnapshot) -> dict:
    return {"cua_so_ngay": s.window_days, "tu": s.window_start.isoformat(), "den": s.window_end.isoformat(),
            "so_don": s.orders, "doanh_thu_thuan": s.net_revenue, "lai_truoc_marketing": s.contribution_before_marketing,
            "chi_phi_chien_dich": s.marketing_cost, "chi_phi_ai": s.ai_cost, "lai_dong_gop": s.contribution,
            "uoc_tinh": s.is_estimate, "thieu": list(s.missing), "thieu_chu": missing_text(list(s.missing)),
            "tinh_luc": s.read_at.isoformat(), "phien_ban": s.calc_version}


def summary(session: Session, c: Campaign) -> dict:
    """Số lãi của một chiến dịch cho Trợ lý phân tích / báo cáo. {} khi chưa tính lần nào.
    Mọi tiền là đồng, chưa VAT. "lai_dong_gop" = lãi trước marketing − chi phí chiến dịch − chi phí AI."""
    snaps = snapshots(session, c)
    if not snaps:
        return {}
    return {"ma": c.code, "ten": c.name, "cua_so": {str(s.window_days): _row(s) for s in snaps}}


def ranking(session: Session, client_id: int, days: int = 30) -> list[dict]:
    """Chiến dịch của khách xếp theo lãi đóng góp (cửa sổ 30 ngày), cao nhất trước."""
    rows = session.execute(select(Campaign, ProfitSnapshot).join(ProfitSnapshot, ProfitSnapshot.campaign_id == Campaign.id)
                           .where(Campaign.client_id == client_id, ProfitSnapshot.window_days == days)
                           .order_by(ProfitSnapshot.contribution.desc())).all()
    return [{"campaign": c, "snap": s, **_row(s), "ma": c.code, "ten": c.name} for c, s in rows]
