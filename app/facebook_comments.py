"""Tự trả lời bình luận Facebook (anh Tuấn duyệt 17/11/2026).

Vòng: app đọc bình luận mới trên các bài 14 ngày gần nhất của Page (mỗi 5 phút, lúc máy AI hỏi việc) → máy AI trên Z2
phân loại + soạn câu trả lời → app quyết:
- Câu hỏi / bình luận thường: tự trả lời ngay trên Facebook (không cần duyệt), tối đa MAX_PER_HOUR câu/giờ và
  MAX_PER_DAY câu/ngày mỗi Page. Quá giới hạn hoặc anh tắt tự trả lời thì để "Chờ duyệt", anh bấm Gửi ở tab Facebook.
- Hỏi giá, khiếu nại, chê, đòi hoàn tiền: KHÔNG trả lời, báo Zalo cho anh (hộp thư ra).
- Spam, tag bạn bè, chỉ biểu tượng: bỏ qua.
Câu trả lời không bao giờ ghi giá; câu nào có dáng giá tiền thì không tự gửi.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import audit, outbox
from .clients import get_client
from .errors import BusinessError
from .facebook import Graph, connection, decrypt, is_token_error, ready
from .models import Client, FacebookComment, FacebookConnection, User

CHECK_EVERY = timedelta(minutes=5)
POST_DAYS = 14
MAX_PER_HOUR = 10
MAX_PER_DAY = 60
MAX_TRIES = 2
STUCK_MINUTES = 20
KINDS = {"THUONG": "Bình luận thường", "HOI_GIA": "Hỏi giá", "KHIEU_NAI": "Khiếu nại / chê", "BO_QUA": "Bỏ qua"}

# Từ khóa chắc chắn cần anh xem, bắt trước cả khi máy AI chưa đọc (máy chỉ được phép làm chặt hơn, không nới ra).
_PRICE_ASK = re.compile(r"\b(giá|gia bao|bao nhiêu|bao nhieu|bn\b|nhiêu tiền|mấy tiền|bảng giá|báo giá|bao tiền|"
                        r"giá sao|ib giá|inbox giá|rẻ|đắt|chiết khấu|giảm giá)", re.I)
_COMPLAINT = re.compile(r"(khiếu nại|lừa|lừa đảo|tệ|dở|kém|chán|thất vọng|bực|hoàn tiền|trả lại tiền|đền|bóc phốt|"
                        r"phốt|scam|không bảo hành|hư lại|hỏng lại|làm ăn|cẩu thả|chậm quá|không ai nghe)", re.I)
_MONEY = re.compile(r"\d[\d.,]*\s*(đ|₫|k\b|nghìn|ngàn|tr\b|triệu|vnd|vnđ)", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def precheck(text: str) -> str:
    """Loại theo từ khóa: HOI_GIA / KHIEU_NAI, hoặc trống nếu chưa thấy gì nhạy cảm."""
    if _COMPLAINT.search(text or ""):
        return "KHIEU_NAI"
    if _PRICE_ASK.search(text or ""):
        return "HOI_GIA"
    return ""


def _time(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


# ---------- Đọc bình luận ----------

def fetch(session: Session, conn: FacebookConnection, http: httpx.Client | None = None,
          now: datetime | None = None) -> int:
    """Lấy bình luận mới trên các bài 14 ngày của Page. Bình luận của chính Page bỏ qua. Trả về số bình luận mới."""
    now = now or _now()
    g = Graph(http)
    token = decrypt(conn.page_token_enc)
    since = int((now - timedelta(days=POST_DAYS)).timestamp())
    fields = ("id,message,created_time,"
              "comments.filter(stream).order(reverse_chronological).limit(50){id,from,message,created_time}")
    try:
        posts = g.get(f"{conn.page_id}/posts", {"fields": fields, "since": since, "limit": 25,
                                                "access_token": token}).get("data", [])
    except BusinessError as e:
        conn.comments_error = e.message
        if is_token_error(e):
            conn.error = e.message
        conn.comments_checked_at = now
        session.commit()
        return 0
    known = set(session.scalars(select(FacebookComment.comment_id).where(FacebookComment.client_id == conn.client_id)))
    new = 0
    for p in posts:
        for c in (p.get("comments") or {}).get("data", []):
            cid = str(c.get("id") or "")
            if not cid or cid in known:
                continue
            frm = c.get("from") or {}
            if str(frm.get("id") or "") == conn.page_id:
                continue  # câu của chính Page (kể cả câu app vừa trả lời)
            msg = str(c.get("message") or "").strip()
            pre = precheck(msg)
            row = FacebookComment(client_id=conn.client_id, comment_id=cid[:80], post_id=str(p.get("id", ""))[:80],
                                  post_text=str(p.get("message") or "")[:1500], author=str(frm.get("name") or "")[:120],
                                  message=msg[:3000], commented_at=_time(c.get("created_time")))
            if not msg:
                row.status, row.kind, row.reason = "BO_QUA", "BO_QUA", "Chỉ có ảnh / nhãn dán, không có chữ"
            elif pre:
                _hold(session, row, pre, "Có từ khóa " + ("hỏi giá" if pre == "HOI_GIA" else "khiếu nại / chê"))
            session.add(row)
            known.add(cid)
            new += 1
    conn.comments_checked_at, conn.comments_error = now, ""
    session.commit()
    return new


def fetch_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    now = now or _now()
    total = 0
    for conn in session.scalars(select(FacebookConnection).where(FacebookConnection.page_id != "")).all():
        if not ready(conn) or (conn.comments_checked_at and now - conn.comments_checked_at < CHECK_EVERY):
            continue
        total += fetch(session, conn, http, now)
    return total


def _hold(session: Session, row: FacebookComment, kind: str, reason: str) -> None:
    """Bình luận nhạy cảm: không trả lời, báo Zalo anh (không ghi tên khách vào tin)."""
    row.status, row.kind, row.reason = "CHO_ANH", kind, reason[:300]
    outbox.add(session, "FB_BINH_LUAN", {"loai": KINDS.get(kind, kind), "trich": row.message[:140]},
               client_id=row.client_id, dedupe_key=f"fb-bl:{row.comment_id}")


# ---------- Máy AI ----------

def prompt(row: FacebookComment) -> str:
    c: Client = row.client
    b = c.brand
    from .clients import reply_scope
    from .reviews import display_name
    ten = display_name(c)
    lines = [
        f"Bạn trực Page Facebook của \"{ten}\" ({c.industry or 'cửa hàng dịch vụ'}), cửa hàng ở TP.HCM.",
        "Đọc bình luận dưới đây, phân loại và (nếu là bình luận thường) soạn MỘT câu trả lời công khai, tiếng Việt có dấu.",
        "",
        f"Bài trên Page (trích): {row.post_text[:500] or '(không rõ)'}",
        f"Bình luận của khách: {row.message}",
        "",
        *reply_scope(c),
        "Phân loại \"loai\":",
        "- THUONG: hỏi thông tin chung (có làm dịch vụ X không, ở đâu, giờ mở cửa, có tới tận nơi không, máy này dùng mực gì...), khen, cảm ơn.",
        "- HOI_GIA: hỏi giá, chi phí, phí, báo giá, khuyến mãi, so giá.",
        "- KHIEU_NAI: phàn nàn, chê, bực, đòi đổi trả / hoàn tiền / bảo hành, tố cáo.",
        "- BO_QUA: spam, quảng cáo của người khác, chỉ tag bạn bè, chỉ biểu tượng, không liên quan.",
        "",
        "Quy tắc câu trả lời (chỉ khi THUONG):",
        "- Gọi khách là anh/chị, xưng \"bên em\" hoặc \"" + ten + "\". 15 đến 60 chữ, 1 đoạn, tối đa 1 biểu tượng cảm xúc.",
        "- Trả lời đúng điều khách hỏi, không bịa thông tin không có trong bài hay hồ sơ.",
        "- Mời khách nhắn tin cho Page" + (f" hoặc gọi {c.phone}" if c.phone else "") + " để được tư vấn cụ thể.",
        "- TUYỆT ĐỐI không ghi giá, số tiền, % giảm giá; không hứa quà, không hứa thời gian tính bằng phút.",
        "- Thời gian thợ tới nơi nếu cần nói (chỉ khi khách ở nơi thợ có tới): \"có mặt trong ngày\".",
    ]
    if b and b.voice:
        lines.append(f"- Giọng văn: {b.voice.strip()[:300]}")
    if b and b.forbidden:
        lines.append(f"- Không được nói: {b.forbidden.strip()[:300]}")
    lines += ["", 'Chỉ trả về JSON: {"loai": "THUONG|HOI_GIA|KHIEU_NAI|BO_QUA", "ly_do": "ngắn", "tra_loi": "câu trả lời hoặc rỗng"}']
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 5, http: httpx.Client | None = None) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    try:
        fetch_due(session, http)
    except Exception:  # noqa: BLE001 - đọc Facebook lỗi không được làm hỏng lượt giao việc
        session.rollback()
    stuck = _now() - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(FacebookComment).where(FacebookComment.status == "DANG_SOAN",
                                                  FacebookComment.ai_changed_at < stuck).values(status="CHO_MAY"))
    rows = session.scalars(select(FacebookComment).join(Client, Client.id == FacebookComment.client_id)
                           .where(FacebookComment.status == "CHO_MAY", Client.status.in_(("ACTIVE", "PROSPECT")))
                           .order_by(FacebookComment.id)
                           .with_for_update(of=FacebookComment, skip_locked=True).limit(20)).all()
    from . import ai_gate
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for r in rows:
        if (r.client.ai_writer or "CODEX").lower() != may or r.client_id in blocked:
            continue
        if not ai_gate.admit(session, r.client, "TRA_LOI_FB", r.id):
            blocked.add(r.client_id)
            continue
        r.status, r.ai_changed_at = "DANG_SOAN", _now()
        out.append({"id": r.id, "loai": "TRA_LOI_FB", "ten": f"{r.client.code} · Bình luận Facebook", "lenh": prompt(r)})
        if len(out) >= limit:
            break
    session.commit()
    return out


def parse_json(answer: str, kinds: dict) -> tuple[str, str, str]:
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    if not m:
        return "", "", ""
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return "", "", ""
    kind = str(d.get("loai", "")).strip().upper()
    return (kind if kind in kinds else ""), str(d.get("ly_do", "")).strip()[:300], str(d.get("tra_loi", "")).strip()


def parse(answer: str) -> tuple[str, str, str]:
    return parse_json(answer, KINDS)


def _sent_since(session: Session, client_id: int, since: datetime) -> int:
    return session.scalar(select(func.count()).select_from(FacebookComment).where(
        FacebookComment.client_id == client_id, FacebookComment.status == "DA_TRA_LOI",
        FacebookComment.replied_by == "Máy tự trả lời", FacebookComment.replied_at >= since)) or 0


def submit(session: Session, comment_id: int, answer: str, http: httpx.Client | None = None) -> dict:
    r = session.get(FacebookComment, comment_id)
    if r is None or r.status != "DANG_SOAN":
        raise BusinessError("NOT_RUNNING", "Bình luận này không còn chờ máy.", status=409)
    kind, why, text = parse(answer)
    if not kind or (kind == "THUONG" and not 5 <= len(text) <= 800):
        r.ai_tries += 1
        r.status = "LOI" if r.ai_tries >= MAX_TRIES else "CHO_MAY"
        r.ai_error, r.ai_changed_at = "AI trả về kết quả không dùng được", _now()
        session.commit()
        return {"ok": False, "ly_do": r.ai_error}
    r.ai_error, r.ai_changed_at, r.kind, r.reason = "", _now(), kind, why or KINDS[kind]
    if kind == "BO_QUA":
        r.status = "BO_QUA"
    elif kind in ("HOI_GIA", "KHIEU_NAI"):
        _hold(session, r, kind, why or KINDS[kind])
    else:
        r.reply = text[:800]
        conn = connection(session, r.client_id)
        now = _now()
        if _MONEY.search(text):
            _hold(session, r, "HOI_GIA", "Câu máy soạn có dáng giá tiền: không tự gửi")
        elif not (conn and conn.auto_reply and ready(conn)):
            r.status = "CHO_DUYET"
        elif (_sent_since(session, r.client_id, now - timedelta(hours=1)) >= MAX_PER_HOUR
              or _sent_since(session, r.client_id, now - timedelta(days=1)) >= MAX_PER_DAY):
            r.status, r.reason = "CHO_DUYET", "Quá giới hạn tự trả lời mỗi giờ / ngày"
        else:
            session.commit()
            try:
                _send(session, r, "Máy tự trả lời", http)
            except BusinessError as e:
                r = session.get(FacebookComment, comment_id)
                r.status, r.ai_error = "CHO_DUYET", e.message[:500]
                session.commit()
                return {"ok": True, "gui": False}
            return {"ok": True, "gui": True}
    session.commit()
    return {"ok": True}


def fail(session: Session, comment_id: int, reason: str) -> None:
    r = session.get(FacebookComment, comment_id)
    if r is None or r.status != "DANG_SOAN":
        raise BusinessError("NOT_RUNNING", "Bình luận này không còn chờ máy.", status=409)
    r.ai_tries += 1
    r.status = "LOI" if r.ai_tries >= MAX_TRIES else "CHO_MAY"
    r.ai_error, r.ai_changed_at = (reason or "máy báo lỗi")[:500], _now()
    session.commit()


# ---------- Gửi / thao tác của người ----------

def _send(session: Session, r: FacebookComment, by: str, http: httpx.Client | None = None) -> None:
    conn = connection(session, r.client_id)
    if not ready(conn):
        raise BusinessError("NO_FACEBOOK", "Page chưa nối.")
    res = Graph(http).post(f"{r.comment_id}/comments", {"message": r.reply, "access_token": decrypt(conn.page_token_enc)})
    r.reply_id, r.status, r.replied_by, r.replied_at = str(res.get("id", ""))[:80], "DA_TRA_LOI", by[:120], _now()
    session.commit()


def list_for(session: Session, client_id: int, limit: int | None = 40) -> list[FacebookComment]:
    order = (FacebookComment.status.in_(("CHO_ANH", "CHO_DUYET"))).desc()
    return list(session.scalars(select(FacebookComment).where(FacebookComment.client_id == client_id)
                                .order_by(order, FacebookComment.id.desc()).limit(limit)))


def act(session: Session, user: User, comment_id: int, action: str, reply: str = "",
        http: httpx.Client | None = None) -> FacebookComment:
    r = session.get(FacebookComment, comment_id)
    if r is None:
        raise BusinessError("NOT_FOUND", "Không thấy bình luận.", status=404)
    get_client(session, user, r.client_id)
    from . import permissions
    permissions.require_approve(session, user, "")
    if action == "gui":
        text = (reply or r.reply or "").strip()
        if not text:
            raise BusinessError("EMPTY", "Câu trả lời đang trống.")
        if r.status == "DA_TRA_LOI":
            raise BusinessError("ALREADY_DONE", "Bình luận này đã được trả lời.")
        r.reply = text[:800]
        session.commit()
        _send(session, r, user.full_name, http)
    elif action == "bo-qua":
        r.status = "BO_QUA"
    elif action == "soan-lai":
        r.status, r.ai_tries, r.ai_error = "CHO_MAY", 0, ""
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    audit.log(session, user.id, f"facebook.comment_{action}", r.client_id, comment_id=r.id)
    session.commit()
    return r


def set_auto(session: Session, user: User, client_id: int, on: bool) -> None:
    client = get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới bật / tắt tự trả lời.", status=403)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_FACEBOOK", "Chưa nối Facebook.")
    conn.auto_reply = on
    audit.log(session, user.id, "facebook.auto_reply", client.id, on=on)
    session.commit()
