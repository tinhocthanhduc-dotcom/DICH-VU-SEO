"""Trợ lý phân tích (PR 3): máy AI trên Z2 viết 3–5 câu nhận xét từ bảng số đã tính.

Hai loại việc, cùng cách giao như Giám đốc AI / landing (máy hỏi /ai/nhan-xet/viec, trả lời, báo lỗi; có claim,
giữ chỗ ngân sách qua ai_gate.admit):

  NHAN_XET_TUAN  ref = id khách. Sau lượt đề xuất tuần có ít nhất 1 đề xuất. Trạng thái ở SyncState "analyst:<id>".ai
  NHAN_XET_CD    ref = id chiến dịch. Mỗi lần có phiếu chấm (tạm, rồi chốt). Trạng thái ở Campaign.review.ai

Lệnh gửi máy CHỈ có số đếm và % (khách hỏi, bài, đơn, chỉ tiêu, kênh) cùng lý do của đề xuất. Không có doanh thu, lãi,
giá vốn, SĐT, tên khách: lời nhận xét hiện cho mọi thành viên. Máy hỏng hoặc hết hạn mức thì phiếu vẫn đủ số, chỉ thiếu
lời nhận xét. Lời nhận xét có giá tiền / hứa giờ / so sánh tuyệt đối thì bị từ chối (cùng bộ luật của landing).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .errors import BusinessError
from .models import LEAD_CHANNELS, REC_KINDS, Campaign, Client, Recommendation, SyncState

WEEK, CD = "NHAN_XET_TUAN", "NHAN_XET_CD"
MAY_MAC_DINH = "claude"
STUCK_MINUTES = 30
MIN_CHARS, MAX_CHARS = 40, 1200
RULE = ("Viết 3–5 câu tiếng Việt, gọi chủ cửa hàng là \"anh\", giọng đồng nghiệp, đi thẳng vào việc nên làm. "
        "Chỉ dựa trên số ở trên, không bịa số khác, không ghi giá tiền, không hứa thời gian, không so sánh tuyệt đối "
        "(rẻ nhất, tốt nhất, số 1). Chỉ trả về đoạn văn, không tiêu đề, không gạch đầu dòng.")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _check(answer: str) -> str:
    from .campaign_landing import blocked
    text = " ".join((answer or "").replace("**", "").split()).strip().strip('"')
    if len(text) < MIN_CHARS:
        raise BusinessError("BAD_ANSWER", "nhận xét quá ngắn")
    text = text[:MAX_CHARS]
    why = blocked(text)
    if why:
        raise BusinessError("BAD_ANSWER", f"nhận xét {why}")
    return text


def _queued(ai: dict | None) -> bool:
    return (ai or {}).get("status") in ("CHO", "DANG")


# ---------- Nhận xét tuần ----------

def _state(session: Session, client_id: int) -> SyncState | None:
    return session.get(SyncState, f"analyst:{client_id}")


def queue_week(session: Session, client_id: int, may: str = MAY_MAC_DINH) -> None:
    st = _state(session, client_id)
    if st is None or not st.value.get("found") or _queued(st.value.get("ai")):
        return
    st.value = {**st.value, "ai": {"status": "CHO", "by": may, "changed": _now().isoformat()}}


def week_prompt(session: Session, client: Client) -> str:
    st = _state(session, client.id)
    so = (st.value.get("so") if st else None) or {}
    lines = [f"Bạn là trợ lý phân tích marketing của {client.name} (cửa hàng ở TP.HCM).",
             f"Tuần bắt đầu {so.get('tuan', '')}. Số theo kênh (tuần qua / trung bình 4 tuần trước):"]
    for ch in sorted(set(so.get("khach_hoi") or {}) | set(so.get("bai_dang") or {})):
        lv, pv = (so.get("khach_hoi") or {}).get(ch) or [0], (so.get("bai_dang") or {}).get(ch) or [0]
        lines.append(f"- {LEAD_CHANNELS.get(ch, ch)}: bài đăng {pv[0]} / {sum(pv[1:]) / 4:.1f}, "
                     f"khách hỏi {lv[0]} / {sum(lv[1:]) / 4:.1f}")
    lines.append("Đề xuất trợ lý đã tính bằng luật:")
    for r in session.scalars(select(Recommendation).where(Recommendation.client_id == client.id,
                                                          Recommendation.status == "MOI")):
        lines.append(f"- {REC_KINDS.get(r.kind, r.kind)}: {r.reason}")
    lines += ["", "Nhận xét tuần: việc nào nên làm trước và vì sao. " + RULE]
    return "\n".join(lines)


def take_week(session: Session, may: str, limit: int = 1) -> list[dict]:
    from . import ai_gate
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    stuck = (_now() - timedelta(minutes=STUCK_MINUTES)).isoformat()
    blocked = ai_gate.blocked_client_ids(session)
    rows = session.scalars(select(SyncState).where(SyncState.key.like("analyst:%"),
                                                   SyncState.value["ai"]["status"].astext.in_(("CHO", "DANG")))
                           .order_by(SyncState.key).with_for_update(skip_locked=True)).all()
    out = []
    for st in rows:
        ai = st.value["ai"]
        if ai["status"] == "DANG" and ai.get("changed", "") >= stuck:
            continue
        if ai.get("by") != may or len(out) >= limit:
            continue
        client = session.get(Client, int(st.key.split(":", 1)[1]))
        if client is None or client.id in blocked or not ai_gate.admit(session, client, WEEK, client.id):
            continue
        st.value = {**st.value, "ai": {**ai, "status": "DANG", "changed": _now().isoformat()}}
        out.append({"id": client.id, "loai": WEEK, "ten": f"{client.code} · nhận xét tuần",
                    "lenh": week_prompt(session, client)})
    session.commit()
    return out


def _running_week(session: Session, client_id: int) -> SyncState:
    st = _state(session, client_id)
    if st is None or (st.value.get("ai") or {}).get("status") != "DANG":
        raise BusinessError("NOT_RUNNING", "Khách này không có việc nhận xét tuần đang chạy.", status=409)
    return st


def submit_week(session: Session, client_id: int, answer: str) -> dict:
    st = _running_week(session, client_id)
    ai = st.value["ai"]
    try:
        text = _check(answer)
    except BusinessError as e:
        st.value = {**st.value, "ai": {**ai, "status": "LOI", "error": e.message[:300], "changed": _now().isoformat()}}
        session.commit()
        return {"ok": False, "loi": e.message}
    st.value = {**st.value, "ai": {**ai, "status": "XONG", "text": text, "error": "", "changed": _now().isoformat()}}
    session.commit()
    return {"ok": True}


def fail_week(session: Session, client_id: int, reason: str) -> None:
    st = _running_week(session, client_id)
    st.value = {**st.value, "ai": {**st.value["ai"], "status": "LOI", "error": (reason or "Máy không viết được.")[:300],
                                   "changed": _now().isoformat()}}
    session.commit()


# ---------- Nhận xét phiếu chấm chiến dịch ----------

def queue_campaign(c: Campaign, may: str = MAY_MAC_DINH) -> None:
    rv = dict(c.review or {})
    ai = rv.get("ai") or {}
    if not rv.get("state") or rv.get("quyet_dinh") or _queued(ai) or (ai.get("for") == rv["state"] and ai.get("status")):
        return
    rv["ai"] = {"status": "CHO", "by": may, "changed": _now().isoformat(), "for": rv["state"]}
    c.review = rv


def campaign_prompt(c: Campaign) -> str:
    from .campaign_review import CHOICES, STATES
    from .models import CAMPAIGN_GOALS
    rv = c.review or {}
    so = rv.get("so") or {}
    lines = [f"Bạn là trợ lý phân tích marketing của {c.client.name} (cửa hàng ở TP.HCM). Nhận xét cuối kỳ chiến dịch.",
             f"Chiến dịch: {c.name}. Mục tiêu: {CAMPAIGN_GOALS.get(c.goal, c.goal)}. "
             f"{c.start_date:%d/%m/%Y} – {c.end_date:%d/%m/%Y} ({so.get('ngay', '')} ngày). {STATES[rv['state']]}.",
             f"Khách hỏi: {so.get('khach_hoi', 0)}" + (f" / chỉ tiêu {so['chi_tieu']['khach_hoi']}"
                                                      if (so.get("chi_tieu") or {}).get("khach_hoi") else ""),
             f"Đơn đã chốt gắn chiến dịch: {so.get('don', 0)}" + (f" / chỉ tiêu {so['chi_tieu']['don']}"
                                                                 if (so.get("chi_tieu") or {}).get("don") else "")
             + (f", {so['huy']} đơn hủy" if so.get("huy") else ""),
             "Khách hỏi theo kênh: " + (", ".join(f"{k} {n}" for k, n in (so.get("kenh") or {}).items()) or "không có"),
             f"Việc Đội AI làm xong: {so.get('viec_xong', 0)}/{so.get('viec_tong', 0)}.",
             f"Trợ lý (luật) gợi ý: {CHOICES[rv['goi_y']]}. {rv.get('ly_do', '')}",
             "", "Nhận xét: điểm làm tốt, điểm chưa tốt, nên làm gì ở đợt sau. " + RULE]
    return "\n".join(lines)


def take_campaign(session: Session, may: str, limit: int = 1) -> list[dict]:
    from . import ai_gate
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    st = Campaign.review["ai"]["status"].astext
    stuck = (_now() - timedelta(minutes=STUCK_MINUTES)).isoformat()
    for c in session.scalars(select(Campaign).where(st == "DANG", Campaign.review["ai"]["changed"].astext < stuck)):
        c.review = {**c.review, "ai": {**c.review["ai"], "status": "CHO"}}
    rows = session.scalars(select(Campaign).where(st == "CHO", Campaign.review["ai"]["by"].astext == may,
                                                  Campaign.client_id.notin_(ai_gate.blocked_client_ids(session)))
                           .order_by(Campaign.id).limit(limit).with_for_update(skip_locked=True)).all()
    out = []
    for c in rows:
        if not ai_gate.admit(session, c.client, CD, c.id):
            continue
        c.review = {**c.review, "ai": {**c.review["ai"], "status": "DANG", "changed": _now().isoformat()}}
        out.append({"id": c.id, "loai": CD, "ten": f"{c.client.code} · {c.code} · nhận xét cuối kỳ",
                    "lenh": campaign_prompt(c)})
    session.commit()
    return out


def _running_cd(session: Session, campaign_id: int) -> Campaign:
    c = session.get(Campaign, campaign_id)
    if c is None or ((c.review or {}).get("ai") or {}).get("status") != "DANG":
        raise BusinessError("NOT_RUNNING", "Chiến dịch này không có việc nhận xét đang chạy.", status=409)
    return c


def submit_campaign(session: Session, campaign_id: int, answer: str) -> dict:
    c = _running_cd(session, campaign_id)
    ai = c.review["ai"]
    try:
        text = _check(answer)
    except BusinessError as e:
        c.review = {**c.review, "ai": {**ai, "status": "LOI", "error": e.message[:300], "changed": _now().isoformat()}}
        session.commit()
        return {"ok": False, "loi": e.message}
    c.review = {**c.review, "ai": {**ai, "status": "XONG", "text": text, "error": "", "changed": _now().isoformat()}}
    session.commit()
    return {"ok": True}


def fail_campaign(session: Session, campaign_id: int, reason: str) -> None:
    c = _running_cd(session, campaign_id)
    c.review = {**c.review, "ai": {**c.review["ai"], "status": "LOI",
                                   "error": (reason or "Máy không viết được.")[:300], "changed": _now().isoformat()}}
    session.commit()
