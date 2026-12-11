"""Growth OS Đợt 3 (D3-2): Giám đốc AI.

1. Soạn kế hoạch: người bấm "Nhờ Giám đốc AI soạn" → máy trên Z2 (Codex/Claude) nhận việc qua /ai/chien-dich/viec,
   trả JSON {thong_diep, lich: [{tuan, kenh, viec}], ghi_chu_kpi} → app ghi thành bản kế hoạch NHÁP mới. Máy không
   duyệt được: Chủ vẫn phải duyệt như bản người soạn. Lệnh gửi máy chỉ có tên/model sản phẩm, thông điệp và dòng
   Đã kiểm của hồ sơ, giá bán ERP (đã gồm VAT) nếu thương hiệu cho ghi giá; KHÔNG có giá vốn, SĐT.
2. Giao việc hằng tuần: Trưởng nhóm (team.run_client) đọc kế hoạch ĐÃ DUYỆT của chiến dịch đang chạy, không tạm dừng,
   lấy các dòng "Tuần N" rơi vào tuần kế hoạch và ghi một phiếu VIEC_CD mỗi dòng. Khóa (khách, tuần, loại, cd:<mã>:<dòng>)
   nên chạy lại không giao trùng.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, campaigns
from .clients import price_ok
from .errors import BusinessError
from .models import CAMPAIGN_GOALS, Campaign, User

STUCK_MINUTES = 30
ACTOR = "Giám đốc AI"
_WEEK = re.compile(r"tu[aầ]n\s*(\d{1,2})", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def request(session: Session, user: User, campaign_id: int, may: str = "codex", hint: str = "") -> Campaign:
    """hint: gợi ý của Trợ lý phân tích (lý do bằng số) để máy soạn bản kế hoạch mới có tính tới; vẫn là NHÁP."""
    c = campaigns.get_campaign(session, user, campaign_id)
    if may not in ("codex", "claude"):
        raise BusinessError("INVALID", "Chọn máy Codex hoặc Claude.", status=400)
    if c.status in ("KET_THUC", "DA_DANH_GIA"):
        raise BusinessError("INVALID", "Chiến dịch đã kết thúc.", status=400)
    if (c.ai or {}).get("status") in ("CHO", "DANG"):
        raise BusinessError("INVALID", "Giám đốc AI đang soạn kế hoạch cho chiến dịch này, chờ máy trả bài.", status=400)
    if not campaigns.products_of(session, c):
        raise BusinessError("INVALID", "Chọn sản phẩm cho chiến dịch trước.", status=400)
    c.ai = {"status": "CHO", "by": may, "changed": _now().isoformat(), "asked_by": user.full_name[:120]}
    if hint:
        c.ai["goi_y"] = " ".join(hint.split())[:600]
    audit.log(session, user.id, "campaign.ai_request", c.client_id, campaign_id=c.id, may=may)
    session.commit()
    return c


def prompt(session: Session, c: Campaign) -> str:
    from .products import latest_brief, verified_facts
    weeks = (c.end_date - c.start_date).days // 7 + 1
    chans = [campaigns.PLAN_CHANNELS[x] for x in (c.channels or []) if x in campaigns.PLAN_CHANNELS] \
        or list(campaigns.PLAN_CHANNELS.values())
    lines = [f"Bạn là giám đốc marketing của {c.client.name} (cửa hàng ở TP.HCM). Soạn kế hoạch chiến dịch bằng tiếng Việt.",
             f"Chiến dịch: {c.name}. Mục tiêu: {CAMPAIGN_GOALS[c.goal]}.",
             f"Thời gian: {c.start_date:%d/%m/%Y} – {c.end_date:%d/%m/%Y} ({weeks} tuần).",
             f"Kênh được dùng: {', '.join(chans)}."]
    if c.ref_code:
        lines.append(f"Mã giới thiệu khách đọc khi gọi/nhắn: {c.ref_code} (nhắc trong bài mạng xã hội).")
    if c.kpi:
        lines.append("Chỉ tiêu: " + ", ".join(f"{k} {v}" for k, v in c.kpi.items()) + ".")
    if (c.ai or {}).get("goi_y"):
        lines.append("Đây là bản soạn lại. Trợ lý phân tích gợi ý (số thật tuần trước): " + c.ai["goi_y"])
        old = campaigns.approved_plan(session, c)
        if old is not None and campaigns.schedule_text(old):
            lines.append("Lịch đang chạy (đã duyệt), giữ phần đang tốt:\n" + campaigns.schedule_text(old)[:1500])
    show_price = price_ok(c.client)
    lines.append("Sản phẩm:")
    for p in campaigns.products_of(session, c):
        price = f", giá bán {p.sale_price:,} đ (đã gồm VAT)".replace(",", ".") if show_price and p.sale_price else ""
        lines.append(f"- {p.name}" + (f" (model {p.model})" if p.model else "") + price)
        b = latest_brief(session, p)
        if b is not None and b.status == "DA_KIEM":
            if b.messages:
                lines.append(f"  Thông điệp đã duyệt: {' '.join(b.messages.split())[:400]}")
            for f in verified_facts(b)[:8]:
                lines.append(f"  Đã kiểm: {f['text'][:200]}")
    lines += ["",
              ("Quy tắc: giá chỉ dùng đúng giá bán ở trên (không có thì không nêu số), " if show_price
               else "Quy tắc: không ghi giá, ") + "không hứa khuyến mãi/bảo hành nếu không có ở trên, không nhắc đối thủ, "
              "không bịa thông số ngoài dòng Đã kiểm. Mỗi tuần 2–5 việc, mỗi việc một kênh trong danh sách.",
              f"Tối đa {campaigns.MAX_PLAN_ROWS} việc. Chỉ trả về JSON đúng mẫu, không giải thích thêm:",
              '{"thong_diep": "thông điệp chính 1–3 câu", "lich": [{"tuan": 1, "kenh": "Facebook", '
              '"viec": "Bài giới thiệu ..."}], "ghi_chu_kpi": "cách đo, 1–2 câu"}']
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 1) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    stuck = (_now() - timedelta(minutes=STUCK_MINUTES)).isoformat()
    for c in session.scalars(select(Campaign).where(Campaign.ai["status"].astext == "DANG",
                                                    Campaign.ai["changed"].astext < stuck)):
        c.ai = {**c.ai, "status": "CHO"}
    from . import ai_gate
    rows = session.scalars(select(Campaign).where(Campaign.ai["status"].astext == "CHO", Campaign.ai["by"].astext == may,
                                                  Campaign.client_id.notin_(ai_gate.blocked_client_ids(session)))
                           .order_by(Campaign.id).limit(limit).with_for_update(skip_locked=True)).all()
    out = []
    for c in rows:
        if c.status in ("KET_THUC", "DA_DANH_GIA"):
            c.ai = {**c.ai, "status": ""}
            continue
        if not ai_gate.admit(session, c.client, "KE_HOACH_CD", c.id):
            continue
        c.ai = {**c.ai, "status": "DANG", "changed": _now().isoformat()}
        out.append({"id": c.id, "loai": "KE_HOACH_CD", "ten": f"{c.client.code} · {c.code}", "lenh": prompt(session, c)})
    session.commit()
    return out


def _running(session: Session, campaign_id: int) -> Campaign:
    c = session.get(Campaign, campaign_id)
    if c is None or (c.ai or {}).get("status") != "DANG":
        raise BusinessError("NOT_RUNNING", "Chiến dịch này không có việc soạn kế hoạch đang chạy.", status=409)
    return c


def schedule_from(data: dict) -> str:
    rows = data.get("lich")
    if not isinstance(rows, list) or not rows:
        raise BusinessError("BAD_ANSWER", "thiếu lịch")
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        week, chan, job = str(r.get("tuan", "")).strip(), str(r.get("kenh", "")).strip(), str(r.get("viec", "")).strip()
        if not job:
            continue
        week = week if week.lower().startswith("tu") else f"Tuần {week}"
        out.append(f"{week} | {chan} | {job}" if chan else f"{week} | {job}")
    return "\n".join(out)


def submit(session: Session, campaign_id: int, answer: str) -> dict:
    from .studio_auto import _json
    c = _running(session, campaign_id)
    who = f"{ACTOR} ({c.ai.get('by', '')})"
    try:
        data = _json(answer)
        p = campaigns.add_plan(session, c, {"message": str(data.get("thong_diep") or ""),
                                            "schedule": schedule_from(data),
                                            "kpi_note": str(data.get("ghi_chu_kpi") or "")}, who)
    except BusinessError as e:
        session.rollback()
        c = session.get(Campaign, campaign_id)
        c.ai = {**c.ai, "status": "LOI", "error": e.message[:300], "changed": _now().isoformat()}
        session.commit()
        return {"ok": False, "loi": e.message}
    c.ai = {**c.ai, "status": "XONG", "version": p.version, "error": "", "changed": _now().isoformat()}
    session.commit()
    return {"ok": True, "version": p.version}


def fail(session: Session, campaign_id: int, reason: str) -> None:
    c = _running(session, campaign_id)
    c.ai = {**c.ai, "status": "LOI", "error": (reason or "Máy không soạn được.")[:300], "changed": _now().isoformat()}
    session.commit()


# ---------- Giao việc hằng tuần ----------

def week_no(c: Campaign, week: date) -> int:
    """Tuần kế hoạch (Thứ 2) là tuần thứ mấy của chiến dịch (tuần 1 chứa ngày bắt đầu)."""
    first = c.start_date - timedelta(days=c.start_date.weekday())
    return (week - first).days // 7 + 1


def weekly_rows(session: Session, c: Campaign, week: date) -> list[tuple[int, dict]]:
    """Các dòng của kế hoạch đã duyệt rơi vào tuần này. Chiến dịch tạm dừng / chưa chạy thì không có."""
    if not campaigns.runnable(c) or week > c.end_date or week + timedelta(days=6) < c.start_date:
        return []
    plan = campaigns.approved_plan(session, c)
    if plan is None:
        return []
    n = week_no(c, week)
    out = []
    for i, row in enumerate(plan.plan.get("weeks") or []):
        m = _WEEK.search(row.get("when", ""))
        if m and int(m.group(1)) == n:
            out.append((i, row))
    return out
