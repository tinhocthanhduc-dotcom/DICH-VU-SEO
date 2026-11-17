"""Trợ lý phân tích (PRD M4-6, PR 2): chấm chiến dịch khi hết hạn.

1. Hết ngày kết thúc thì chiến dịch tự sang "Kết thúc" (Trưởng nhóm vốn đã ngừng giao việc sau ngày kết thúc,
   bước này chỉ cho khớp trạng thái). Bấm "Kết thúc chiến dịch" sớm cũng vậy.
2. Ngay lúc đó app ghi PHIẾU CHẤM TẠM; sau orders.WAIT_DAYS ngày (chờ đơn hủy/hoàn, dữ liệu trễ) chấm lại thành
   PHIẾU CHẤM CHỐT. Chấm bằng luật trên số đã có: % chỉ tiêu khách hỏi / đơn, khách hỏi theo kênh, việc Đội AI đã làm,
   lượt AI; doanh thu A/B và lãi đóng góp (khi app quản lý tính) chỉ tài khoản Chủ thấy.
3. Gợi ý một hướng: TIEP_TUC / SUA / DUNG. Chủ bấm chọn quyết định → "Đã đánh giá"; chọn Tiếp tục thì app tạo sẵn
   chiến dịch nối tiếp dạng NHÁP (cùng sản phẩm, mục tiêu, kênh, chỉ tiêu, thời lượng), kế hoạch vẫn phải duyệt.

Campaign.review = {state: TAM/CHOT, at, so: {...}, chu: {...} (chỉ Chủ), goi_y, ly_do, ly_do_chu, quyet_dinh,
                   ghi_chu, by, decided_at, noi_tiep}
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, campaigns, orders
from .errors import BusinessError
from .models import (COUNTED_STATUSES, LEAD_CHANNELS, AiRun, Attribution, Campaign, Client, ErpOrder, Lead, TeamTask,
                     User)
from .web_publish import today_vn

_VN = timezone(timedelta(hours=7))
CHOICES = {"TIEP_TUC": "Tiếp tục (tạo chiến dịch nối tiếp)", "SUA": "Sửa rồi chạy lại", "DUNG": "Dừng hẳn"}
STATES = {"TAM": "Chấm tạm (còn chờ đơn hủy/hoàn, dữ liệu trễ)", "CHOT": "Chấm chốt"}
GOOD, OK = 1.0, 0.5          # đạt ≥ 100% chỉ tiêu: Tiếp tục; ≥ 50%: Sửa; dưới: Dừng
NO_KPI_ORDERS = 3            # không có chỉ tiêu: ≥ 3 đơn A/B thì Tiếp tục
AI_KINDS = ("KE_HOACH_CD", "LANDING_CD")


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _lo(d: date) -> datetime:
    return datetime.combine(d, time.min, _VN)


def _hi(d: date) -> datetime:
    return datetime.combine(d, time.max, _VN)


def _profit(session: Session, c: Campaign) -> dict:
    """Lãi đóng góp (app/profit.py, do app quản lý tính) cửa sổ dài nhất có số. Chưa có thì {}."""
    try:
        from . import profit  # type: ignore[attr-defined]
    except ImportError:
        return {}
    try:
        s = profit.summary(session, c) or {}
    except Exception:  # số lãi lỗi không làm hỏng phiếu chấm
        return {}
    win = s.get("cua_so") or {}
    for key in sorted(win, key=lambda k: -int(k) if str(k).isdigit() else 0):
        if win[key]:
            return dict(win[key])
    return {}


def numbers(session: Session, c: Campaign) -> tuple[dict, dict]:
    """(số mọi thành viên xem được, số chỉ Chủ xem) trên toàn thời gian chiến dịch."""
    lo, hi = _lo(c.start_date), _hi(c.end_date)
    by_ch = dict(session.execute(select(Lead.channel, func.count()).where(
        Lead.campaign_id == c.id, Lead.at >= lo, Lead.at <= hi).group_by(Lead.channel)).all())
    rows = session.execute(select(ErpOrder, Attribution.level).join(Attribution, Attribution.order_id == ErpOrder.id)
                           .where(Attribution.campaign_id == c.id, Attribution.level.in_(("A_TRUC_TIEP", "B_QUY_TAC")),
                                  ErpOrder.kind == "DON", ErpOrder.order_date >= c.start_date,
                                  ErpOrder.order_date <= c.end_date)).all()
    counted = [o for o, _ in rows if o.status in COUNTED_STATUSES]
    tasks = dict(session.execute(select(TeamTask.status, func.count()).where(
        TeamTask.client_id == c.client_id, TeamTask.kind == "VIEC_CD", TeamTask.ref.like(f"cd:{c.id}:%"))
        .group_by(TeamTask.status)).all())
    ai = session.scalar(select(func.count()).select_from(AiRun).where(AiRun.kind.in_(AI_KINDS), AiRun.ref_id == c.id,
                                                                      AiRun.status == "DONE")) or 0
    kpi = {k: v for k, v in (c.kpi or {}).items() if k in ("khach_hoi", "don") and v}
    got = {"khach_hoi": sum(by_ch.values()), "don": len(counted)}
    pct = {k: round(got[k] / v, 3) for k, v in kpi.items()}
    so = {"ngay": (c.end_date - c.start_date).days + 1, "khach_hoi": got["khach_hoi"], "don": got["don"],
          "huy": sum(1 for o, _ in rows if o.status == "HUY"), "chi_tieu": kpi, "dat": pct,
          "kenh": {LEAD_CHANNELS.get(k, k): n for k, n in sorted(by_ch.items(), key=lambda x: -x[1])},
          "viec_xong": tasks.get("XONG", 0), "viec_tong": sum(n for s, n in tasks.items() if s != "BO"),
          "luot_ai": ai}
    chu = {"doanh_thu": sum(orders.counted_revenue(o) for o in counted)}
    p = _profit(session, c)
    if p:
        chu["lai"] = {k: p.get(k) for k in ("lai_dong_gop", "doanh_thu_thuan", "chi_phi_ai", "chi_phi_chien_dich",
                                             "uoc_tinh", "thieu_chu", "cua_so_ngay")}
    return so, chu


def suggest(so: dict, chu: dict) -> tuple[str, str, str]:
    """(gợi ý, lý do mọi người xem, lý do thêm cho Chủ)."""
    label = {"khach_hoi": "khách hỏi", "don": "đơn"}
    if so["dat"]:
        parts = [f"{label[k]} {so[k]}/{so['chi_tieu'][k]} ({v:.0%})" for k, v in so["dat"].items()]
        avg = sum(so["dat"].values()) / len(so["dat"])
        pick = "TIEP_TUC" if avg >= GOOD else "SUA" if avg >= OK else "DUNG"
        why = "Đạt " + ", ".join(parts) + "."
    else:
        pick = ("TIEP_TUC" if so["don"] >= NO_KPI_ORDERS else
                "SUA" if so["don"] or so["khach_hoi"] >= 3 else "DUNG")
        why = f"Không đặt chỉ tiêu. Có {so['khach_hoi']} khách hỏi, {so['don']} đơn gắn chiến dịch."
    if so["kenh"]:
        top = next(iter(so["kenh"].items()))
        why += f" Kênh ra khách nhiều nhất: {top[0]} ({top[1]})."
    if so["viec_tong"]:
        why += f" Đội AI làm xong {so['viec_xong']}/{so['viec_tong']} việc theo kế hoạch."
    owner = ""
    lai = chu.get("lai") or {}
    if lai.get("lai_dong_gop") is not None:
        money = f"{int(lai['lai_dong_gop']):,}".replace(",", ".") + "đ"
        owner = f"Lãi đóng góp {money}" + (" (ước tính)" if lai.get("uoc_tinh") else "") + "."
        if lai["lai_dong_gop"] < 0 and pick == "TIEP_TUC":
            pick, owner = "SUA", owner + " Đạt chỉ tiêu nhưng đang lỗ: nên sửa (giá, kênh) trước khi chạy tiếp."
        elif lai["lai_dong_gop"] < 0:
            owner += " Chiến dịch đang lỗ."
    hint = {"TIEP_TUC": "Gợi ý: chạy tiếp một đợt nữa, giữ kênh đang ra khách.",
            "SUA": "Gợi ý: sửa thông điệp hoặc dời bài sang kênh ra khách rồi chạy lại.",
            "DUNG": "Gợi ý: dừng, dồn sức cho sản phẩm hoặc kênh khác."}[pick]
    return pick, f"{why} {hint}", owner


def grade(session: Session, c: Campaign, today: date | None = None) -> dict:
    """Ghi (hoặc chấm lại) phiếu chấm cho chiến dịch đã kết thúc. Đã có quyết định thì không đổi phiếu nữa."""
    today = today or today_vn()
    rv = dict(c.review or {})
    if rv.get("quyet_dinh"):
        return rv
    if rv.get("state") == "CHOT":
        return rv
    closed = date.fromisoformat(rv["dong"]) if rv.get("dong") else min(c.end_date, today)
    rv["dong"] = closed.isoformat()
    state = "CHOT" if today > min(closed, c.end_date) + timedelta(days=orders.WAIT_DAYS) else "TAM"
    so, chu = numbers(session, c)
    pick, why, owner = suggest(so, chu)
    rv.update(state=state, at=datetime.now(timezone.utc).isoformat(), so=so, chu=chu, goi_y=pick, ly_do=why,
              ly_do_chu=owner)
    c.review = rv
    from . import analyst_ai
    analyst_ai.queue_campaign(c)  # máy Z2 viết lời nhận xét cho phiếu (tạm, rồi chốt)
    audit.log(session, None, "campaign.grade", c.client_id, campaign_id=c.id, state=state, goi_y=pick)
    return rv


def close_expired(session: Session, today: date | None = None) -> list[Campaign]:
    """Chiến dịch đang chạy (kể cả tạm dừng) đã qua ngày kết thúc → Kết thúc + phiếu chấm tạm."""
    today = today or today_vn()
    out = list(session.scalars(select(Campaign).where(Campaign.status == "DANG_CHAY", Campaign.end_date < today)))
    for c in out:
        c.status, c.paused = "KET_THUC", False
        audit.log(session, None, "campaign.expire", c.client_id, campaign_id=c.id)
        grade(session, c, today)
    session.commit()
    return out


def run_all(session: Session, today: date | None = None) -> dict[str, list[Campaign]]:
    """n8n sáng Thứ 2: đóng chiến dịch hết hạn, chấm chốt những phiếu tạm đã đủ ngày chờ."""
    today = today or today_vn()
    closed = close_expired(session, today)
    final = []
    for c in session.scalars(select(Campaign).where(Campaign.status == "KET_THUC")):
        rv = c.review or {}
        if rv.get("state") == "CHOT" or rv.get("quyet_dinh"):
            continue
        if grade(session, c, today).get("state") == "CHOT":
            final.append(c)
    session.commit()
    return {"ket_thuc": closed, "chot": final}


def on_close(session: Session, c: Campaign) -> None:
    """Chủ bấm Kết thúc (có thể sớm): phiếu chấm tạm ngay; chốt sau WAIT_DAYS ngày kể từ hôm đóng."""
    grade(session, c)


def refresh(session: Session, c: Campaign) -> None:
    """Mở trang chiến dịch: hết hạn mà chưa đóng thì đóng; phiếu tạm đủ ngày thì chốt."""
    today = today_vn()
    if c.status == "DANG_CHAY" and c.end_date < today:
        c.status, c.paused = "KET_THUC", False
        audit.log(session, None, "campaign.expire", c.client_id, campaign_id=c.id)
    if c.status == "KET_THUC" and (c.review or {}).get("state") != "CHOT":
        grade(session, c, today)
    session.commit()


def decide(session: Session, user: User, campaign_id: int, choice: str, note: str = "") -> Campaign:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới chốt đánh giá.", status=403)
    if choice not in CHOICES:
        raise _bad("Chọn Tiếp tục, Sửa hoặc Dừng.")
    c = campaigns.get_campaign(session, user, campaign_id)
    if c.status != "KET_THUC" or not (c.review or {}).get("state"):
        raise _bad("Chỉ đánh giá chiến dịch đã kết thúc và có phiếu chấm.")
    rv = dict(c.review)
    rv.update(quyet_dinh=choice, ghi_chu=" ".join((note or "").split())[:500], by=user.full_name,
              decided_at=datetime.now(timezone.utc).isoformat())
    if choice == "TIEP_TUC":
        rv["noi_tiep"] = _follow_on(session, user, c).id
        c = session.get(Campaign, campaign_id)
    c.review, c.status = rv, "DA_DANH_GIA"
    audit.log(session, user.id, "campaign.review", c.client_id, campaign_id=c.id, choice=choice)
    session.commit()
    return c


def _follow_on(session: Session, user: User, c: Campaign) -> Campaign:
    from .planner import next_monday
    closed = date.fromisoformat((c.review or {}).get("dong") or c.end_date.isoformat())
    start = max(next_monday(today_vn()), min(closed, c.end_date) + timedelta(days=1))
    days = (c.end_date - c.start_date).days
    ids = [str(p.id) for p in campaigns.products_of(session, c)]
    form = {"name": f"{c.name} (nối tiếp)"[:200], "goal": c.goal, "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=days)).isoformat(),
            "note": f"Nối tiếp {c.code}. {(c.review or {}).get('ly_do', '')}"[:2000]}
    for k, v in (c.kpi or {}).items():
        form[f"kpi_{k}"] = str(v)
    chans = list(c.channels or [])
    return campaigns.create(session, user, c.client_id, form,
                            lambda k: ids if k == "product_ids" else chans if k == "channels" else [])


def pending_for(session: Session, clients: list[Client]) -> list[Campaign]:
    """Chiến dịch đã kết thúc, có phiếu chấm, chờ Chủ chốt quyết định (cho trang Điều hành)."""
    ids = [c.id for c in clients]
    if not ids:
        return []
    return [c for c in session.scalars(select(Campaign).where(Campaign.client_id.in_(ids), Campaign.status == "KET_THUC")
                                       .order_by(Campaign.end_date)) if (c.review or {}).get("state")]
