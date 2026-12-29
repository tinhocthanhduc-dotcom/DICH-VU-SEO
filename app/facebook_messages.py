"""Tự trả lời tin nhắn Messenger của Page (anh Tuấn 12/12/2026), cùng luật với bình luận (app/facebook_comments.py).

Vòng: mỗi 5 phút (lúc máy AI hỏi việc) app đọc các cuộc trò chuyện Messenger mới của Page (quyền pages_messaging) →
các tin liền nhau của khách chưa được Page trả lời gộp thành một lượt → máy AI phân loại + soạn câu trả lời → app quyết:
- Câu hỏi thường: tự trả lời ngay (không cần duyệt), tối đa MAX_PER_HOUR / MAX_PER_DAY câu mỗi Page.
  Quá giới hạn hoặc anh tắt tự trả lời thì "Chờ duyệt", anh bấm Gửi ở tab Facebook.
- Hỏi giá, đặt hàng, khiếu nại: KHÔNG tự gửi; Zalo báo anh, máy để sẵn câu gợi ý để anh sửa rồi bấm Gửi.
- Spam / chỉ biểu tượng: bỏ qua.
Cửa sổ 24 giờ của Messenger: chỉ gửi được khi tin cuối của khách chưa quá 24 giờ; quá thì ghi "Quá 24 giờ", anh trả lời
trong Meta Business Suite (app không dùng thẻ tin nhắn để lách luật).
Mỗi cuộc trò chuyện mới (30 ngày chưa có) ghi một khách hỏi nguồn "Facebook Messenger", không lưu tên / số điện thoại.
App luôn tự ghi, có nối ONE hay không (29/12/2026: app chạy đủ khi ONE tắt). ONE bật nguồn Messenger cũng gửi cuộc đó về: one_sync
gộp hai bên theo giờ khách nhắn, bên nào về trước cũng vậy.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from . import audit, outbox
from .clients import get_client
from .errors import BusinessError
from .facebook import Graph, connection, decrypt, is_token_error, ready
from .facebook_comments import _COMPLAINT, _MONEY, _PRICE_ASK, parse_json
from .models import Client, FacebookConnection, FacebookMessage, Lead, User

CHECK_EVERY = timedelta(minutes=5)
LOOK_BACK = timedelta(days=2)       # chỉ đọc cuộc trò chuyện có tin trong 2 ngày
WINDOW = timedelta(hours=24)        # cửa sổ trả lời của Messenger
LEAD_GAP = timedelta(days=30)       # cùng người nhắn lại sau 30 ngày mới tính khách hỏi mới
MAX_PER_HOUR = 10
MAX_PER_DAY = 60
MAX_TRIES = 2
STUCK_MINUTES = 20
KINDS = {"THUONG": "Hỏi thường", "HOI_GIA": "Hỏi giá", "DAT_HANG": "Đặt hàng / hẹn thợ",
         "KHIEU_NAI": "Khiếu nại / chê", "BO_QUA": "Bỏ qua"}
HOLD = ("HOI_GIA", "DAT_HANG", "KHIEU_NAI")
_ORDER = re.compile(r"(đặt hàng|đặt mua|chốt|lấy \d|giao (cho|tới|đến)|ship|địa chỉ|qua (sửa|nạp)|hẹn thợ|"
                    r"cho thợ|tới (sửa|nạp)|mua \d|lấy cái|lấy hộp)", re.I)
_PHONE = re.compile(r"(?:\+?84|0)(?:[\s.\-]?\d){8,10}")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def precheck(text: str) -> str:
    if _COMPLAINT.search(text or ""):
        return "KHIEU_NAI"
    if _ORDER.search(text or ""):
        return "DAT_HANG"
    if _PRICE_ASK.search(text or ""):
        return "HOI_GIA"
    return ""


def _time(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def in_window(row: FacebookMessage, now: datetime | None = None) -> bool:
    return row.received_at is not None and (now or _now()) - row.received_at < WINDOW


# ---------- Đọc tin nhắn ----------

def fetch(session: Session, conn: FacebookConnection, http: httpx.Client | None = None,
          now: datetime | None = None) -> int:
    """Đọc các cuộc trò chuyện mới. Mỗi cuộc: các tin của khách sau câu trả lời cuối của Page = một lượt chờ trả lời.
    Lượt đang chờ máy / chờ duyệt mà khách nhắn thêm thì gộp vào lượt đó. Trả về số lượt mới."""
    now = now or _now()
    token = decrypt(conn.page_token_enc)
    fields = "id,updated_time,participants,messages.limit(15){id,message,from,created_time}"
    try:
        convs = Graph(http).get(f"{conn.page_id}/conversations", {
            "platform": "messenger", "fields": fields, "limit": 25, "access_token": token}).get("data", [])
    except BusinessError as e:
        conn.messages_error = e.message
        if "mã 10" in e.message or "pages_messaging" in e.message:
            conn.messages_error = ("Chưa có quyền pages_messaging. Làm theo mục \"Bật tự trả lời tin nhắn\" bên dưới "
                                   "rồi bấm Kết nối lại.")
        if is_token_error(e):
            conn.error = e.message
        conn.messages_checked_at = now
        session.commit()
        return 0
    new = 0
    for cv in convs:
        upd = _time(cv.get("updated_time"))
        if upd is not None and now - upd > LOOK_BACK:
            continue
        msgs = (cv.get("messages") or {}).get("data", [])  # mới nhất trước
        waiting = []
        for m in msgs:
            if str((m.get("from") or {}).get("id") or "") == conn.page_id:
                break  # tới câu trả lời gần nhất của Page
            waiting.append(m)
        if not waiting:
            continue
        waiting.reverse()  # cũ trước
        last = waiting[-1]
        mid = str(last.get("id") or "")[:120]
        if not mid or session.scalar(select(FacebookMessage.id).where(FacebookMessage.last_mid == mid)):
            continue
        frm = last.get("from") or {}
        text = "\n".join(str(m.get("message") or "").strip() for m in waiting if str(m.get("message") or "").strip())
        older = msgs[len(waiting):len(waiting) + 6]
        hist = "\n".join(f"{'Page' if str((m.get('from') or {}).get('id')) == conn.page_id else 'Khách'}: "
                         f"{str(m.get('message') or '')[:300]}" for m in reversed(older))
        conv_id = str(cv.get("id") or "")[:80]
        row = session.scalar(select(FacebookMessage).where(
            FacebookMessage.client_id == conn.client_id, FacebookMessage.conv_id == conv_id,
            FacebookMessage.status.in_(("CHO_MAY", "CHO_DUYET", "CHO_ANH", "LOI"))))
        if row is None:
            row = FacebookMessage(client_id=conn.client_id, conv_id=conv_id)
            session.add(row)
            new += 1
        row.last_mid, row.psid = mid, str(frm.get("id") or "")[:40]
        row.author, row.message, row.history = str(frm.get("name") or "")[:120], text[:3000], hist[:3000]
        row.received_at = _time(last.get("created_time")) or now
        row.status, row.ai_tries, row.ai_error, row.reply = "CHO_MAY", 0, "", ""
        if not text:
            row.status, row.kind, row.reason = "BO_QUA", "BO_QUA", "Chỉ có ảnh / nhãn dán, không có chữ"
        session.flush()
        _lead(session, conn.client_id, row, now)
    conn.messages_checked_at, conn.messages_error = now, ""
    session.commit()
    return new


def fetch_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    now = now or _now()
    total = 0
    for conn in session.scalars(select(FacebookConnection).where(FacebookConnection.page_id != "")).all():
        if not ready(conn) or (conn.messages_checked_at and now - conn.messages_checked_at < CHECK_EVERY):
            continue
        total += fetch(session, conn, http, now)
    return total


def _lead(session: Session, client_id: int, row: FacebookMessage, now: datetime) -> None:
    """Cuộc trò chuyện mới → một khách hỏi nguồn Facebook Messenger (không tên, không SĐT)."""
    from .leads import _next_code
    if row.lead_id:
        return
    ext = f"fbm:{row.conv_id}"[:60]
    talked = select(FacebookMessage.lead_id).where(FacebookMessage.client_id == client_id, FacebookMessage.conv_id == row.conv_id,
                                                   FacebookMessage.lead_id.is_not(None))   # dòng đã gộp với ONE mang mã của ONE
    old = session.scalar(select(Lead).where(Lead.client_id == client_id, or_(Lead.ext_id == ext, Lead.id.in_(talked)),
                                            Lead.at >= now - LEAD_GAP).order_by(Lead.id.desc()).limit(1))
    if old is None:
        from .one_sync import one_messenger
        old = one_messenger(session, client_id, row.received_at or now)
    if old is not None:
        row.lead_id = old.id
        return
    need = " ".join(_PHONE.sub("[số điện thoại]", row.message or "").split())[:300]
    lead = Lead(client_id=client_id, code=_next_code(session, client_id, now), at=row.received_at or now,
                channel="MESSENGER", need=f"Nhắn Page: {need}"[:500], ext_id=ext, taken_by="Máy (Messenger)")
    session.add(lead)
    session.flush()
    row.lead_id = lead.id


def _hold(session: Session, row: FacebookMessage, kind: str, reason: str) -> None:
    """Hỏi giá / đặt hàng / khiếu nại: không tự gửi, Zalo báo anh (không ghi tên khách vào tin)."""
    row.status, row.kind, row.reason = "CHO_ANH", kind, reason[:300]
    outbox.add(session, "FB_TIN_NHAN", {"loai": KINDS.get(kind, kind), "trich": row.message[:140]},
               client_id=row.client_id, dedupe_key=f"fb-tn:{row.last_mid}")


# ---------- Máy AI ----------

def prompt(row: FacebookMessage) -> str:
    c: Client = row.client
    b = c.brand
    from .clients import reply_scope
    from .reviews import display_name
    ten = display_name(c)
    lines = [
        f"Bạn trực tin nhắn Messenger của Page \"{ten}\" ({c.industry or 'cửa hàng dịch vụ'}), cửa hàng ở TP.HCM.",
        "Đọc tin khách vừa nhắn, phân loại và soạn MỘT câu trả lời riêng cho khách, tiếng Việt có dấu.",
        "",
    ]
    if row.history:
        lines += ["Mấy tin trước đó (để hiểu ngữ cảnh):", row.history[:1500], ""]
    lines += [
        f"Khách vừa nhắn: {row.message}",
        "",
        *reply_scope(c),
        "Phân loại \"loai\":",
        "- THUONG: hỏi thông tin chung (có làm dịch vụ X không, ở đâu, giờ mở cửa, có tới tận nơi không, máy này dùng mực gì...), chào, cảm ơn.",
        "- HOI_GIA: hỏi giá, chi phí, báo giá, khuyến mãi.",
        "- DAT_HANG: muốn mua, đặt hàng, hẹn thợ tới, gửi địa chỉ / số điện thoại.",
        "- KHIEU_NAI: phàn nàn, chê, đòi đổi trả / hoàn tiền / bảo hành.",
        "- BO_QUA: spam, quảng cáo của người khác, chỉ biểu tượng.",
        "",
        "Quy tắc câu trả lời (soạn cho MỌI loại trừ BO_QUA; loại khác THUONG thì người sẽ duyệt trước khi gửi):",
        "- Gọi khách là anh/chị, xưng \"em\" hoặc \"bên em\". 15 đến 80 chữ, thân thiện, tối đa 1 biểu tượng cảm xúc.",
        "- Trả lời đúng điều khách hỏi, không bịa thông tin. Không biết thì xin số điện thoại hoặc mời gọi"
        + (f" {c.phone}" if c.phone else "") + " để bên em tư vấn.",
        "- TUYỆT ĐỐI không ghi giá, số tiền, % giảm giá (hỏi giá: hỏi rõ model máy / nhu cầu để báo đúng).",
        "- Thời gian thợ tới nơi nếu cần nói (chỉ khi khách ở nơi thợ có tới): \"có mặt trong ngày\". Không hứa thời gian tính bằng phút.",
    ]
    if b and b.voice:
        lines.append(f"- Giọng văn: {b.voice.strip()[:300]}")
    if b and b.forbidden:
        lines.append(f"- Không được nói: {b.forbidden.strip()[:300]}")
    lines += ["", 'Chỉ trả về JSON: {"loai": "THUONG|HOI_GIA|DAT_HANG|KHIEU_NAI|BO_QUA", "ly_do": "ngắn", '
                  '"tra_loi": "câu trả lời hoặc rỗng"}']
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 5, http: httpx.Client | None = None) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    try:
        fetch_due(session, http)
    except Exception:  # noqa: BLE001 - đọc Facebook lỗi không được làm hỏng lượt giao việc
        session.rollback()
    stuck = _now() - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(FacebookMessage).where(FacebookMessage.status == "DANG_SOAN",
                                                  FacebookMessage.ai_changed_at < stuck).values(status="CHO_MAY"))
    rows = session.scalars(select(FacebookMessage).join(Client, Client.id == FacebookMessage.client_id)
                           .where(FacebookMessage.status == "CHO_MAY", Client.status.in_(("ACTIVE", "PROSPECT")))
                           .order_by(FacebookMessage.id)
                           .with_for_update(of=FacebookMessage, skip_locked=True).limit(20)).all()
    from . import ai_gate
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for r in rows:
        if (r.client.ai_writer or "CODEX").lower() != may or r.client_id in blocked:
            continue
        if not ai_gate.admit(session, r.client, "TRA_LOI_TIN", r.id):
            blocked.add(r.client_id)
            continue
        r.status, r.ai_changed_at = "DANG_SOAN", _now()
        out.append({"id": r.id, "loai": "TRA_LOI_TIN", "ten": f"{r.client.code} · Tin nhắn Messenger", "lenh": prompt(r)})
        if len(out) >= limit:
            break
    session.commit()
    return out


def _sent_since(session: Session, client_id: int, since: datetime) -> int:
    return session.scalar(select(func.count()).select_from(FacebookMessage).where(
        FacebookMessage.client_id == client_id, FacebookMessage.status == "DA_TRA_LOI",
        FacebookMessage.replied_by == "Máy tự trả lời", FacebookMessage.replied_at >= since)) or 0


def submit(session: Session, message_id: int, answer: str, http: httpx.Client | None = None) -> dict:
    r = session.get(FacebookMessage, message_id)
    if r is None or r.status != "DANG_SOAN":
        raise BusinessError("NOT_RUNNING", "Tin nhắn này không còn chờ máy.", status=409)
    kind, why, text = parse_json(answer, KINDS)
    if not kind or (kind != "BO_QUA" and not 5 <= len(text) <= 1000):
        r.ai_tries += 1
        r.status = "LOI" if r.ai_tries >= MAX_TRIES else "CHO_MAY"
        r.ai_error, r.ai_changed_at = "AI trả về kết quả không dùng được", _now()
        session.commit()
        return {"ok": False, "ly_do": r.ai_error}
    pre = precheck(r.message)
    if pre and kind in ("THUONG", "BO_QUA"):  # máy chỉ được làm chặt hơn từ khóa, không nới ra
        kind, why = pre, f"Có từ khóa {KINDS[pre].lower()}"
    r.ai_error, r.ai_changed_at, r.kind, r.reason, r.reply = "", _now(), kind, why or KINDS[kind], text[:1000]
    now = _now()
    conn = connection(session, r.client_id)
    if kind == "BO_QUA":
        r.status = "BO_QUA"
    elif kind in HOLD:
        _hold(session, r, kind, why or KINDS[kind])
    elif _MONEY.search(text):
        _hold(session, r, "HOI_GIA", "Câu máy soạn có dáng giá tiền: không tự gửi")
    elif not in_window(r, now):
        r.status = "QUA_24H"
    elif not (conn and conn.auto_reply_messages and ready(conn)):
        r.status = "CHO_DUYET"
    elif (_sent_since(session, r.client_id, now - timedelta(hours=1)) >= MAX_PER_HOUR
          or _sent_since(session, r.client_id, now - timedelta(days=1)) >= MAX_PER_DAY):
        r.status, r.reason = "CHO_DUYET", "Quá giới hạn tự trả lời mỗi giờ / ngày"
    else:
        session.commit()
        try:
            _send(session, r, "Máy tự trả lời", http)
        except BusinessError as e:
            r = session.get(FacebookMessage, message_id)
            r.status, r.ai_error = "CHO_DUYET", e.message[:500]
            session.commit()
            return {"ok": True, "gui": False}
        return {"ok": True, "gui": True}
    session.commit()
    return {"ok": True}


def fail(session: Session, message_id: int, reason: str) -> None:
    r = session.get(FacebookMessage, message_id)
    if r is None or r.status != "DANG_SOAN":
        raise BusinessError("NOT_RUNNING", "Tin nhắn này không còn chờ máy.", status=409)
    r.ai_tries += 1
    r.status = "LOI" if r.ai_tries >= MAX_TRIES else "CHO_MAY"
    r.ai_error, r.ai_changed_at = (reason or "máy báo lỗi")[:500], _now()
    session.commit()


# ---------- Gửi / thao tác của người ----------

def _send(session: Session, r: FacebookMessage, by: str, http: httpx.Client | None = None) -> None:
    conn = connection(session, r.client_id)
    if not ready(conn):
        raise BusinessError("NO_FACEBOOK", "Page chưa nối.")
    if not in_window(r):
        r.status = "QUA_24H"
        session.commit()
        raise BusinessError("OUT_OF_WINDOW", "Khách nhắn đã quá 24 giờ, Messenger không cho app trả lời nữa. "
                                             "Anh trả lời trong Meta Business Suite.")
    if not r.psid:
        raise BusinessError("NO_RECIPIENT", "Không rõ người nhận tin này.")
    import json
    res = Graph(http).post(f"{conn.page_id}/messages", {
        "recipient": json.dumps({"id": r.psid}), "messaging_type": "RESPONSE",
        "message": json.dumps({"text": r.reply}, ensure_ascii=False), "access_token": decrypt(conn.page_token_enc)})
    r.reply_mid, r.status, r.replied_by, r.replied_at = str(res.get("message_id", ""))[:120], "DA_TRA_LOI", by[:120], _now()
    session.commit()


def list_for(session: Session, client_id: int, limit: int | None = 40) -> list[FacebookMessage]:
    order = (FacebookMessage.status.in_(("CHO_ANH", "CHO_DUYET"))).desc()
    return list(session.scalars(select(FacebookMessage).where(FacebookMessage.client_id == client_id)
                                .order_by(order, FacebookMessage.id.desc()).limit(limit)))


def act(session: Session, user: User, message_id: int, action: str, reply: str = "",
        http: httpx.Client | None = None) -> FacebookMessage:
    r = session.get(FacebookMessage, message_id)
    if r is None:
        raise BusinessError("NOT_FOUND", "Không thấy tin nhắn.", status=404)
    get_client(session, user, r.client_id)
    from . import permissions
    permissions.require_approve(session, user, "")
    if action == "gui":
        text = (reply or r.reply or "").strip()
        if not text:
            raise BusinessError("EMPTY", "Câu trả lời đang trống.")
        if r.status == "DA_TRA_LOI":
            raise BusinessError("ALREADY_DONE", "Tin nhắn này đã được trả lời.")
        r.reply = text[:1000]
        session.commit()
        _send(session, r, user.full_name, http)
    elif action == "bo-qua":
        r.status = "BO_QUA"
    elif action == "soan-lai":
        r.status, r.ai_tries, r.ai_error = "CHO_MAY", 0, ""
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    audit.log(session, user.id, f"facebook.message_{action}", r.client_id, message_id=r.id)
    session.commit()
    return r


def set_auto(session: Session, user: User, client_id: int, on: bool) -> None:
    client = get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới bật / tắt tự trả lời tin nhắn.", status=403)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_FACEBOOK", "Chưa nối Facebook.")
    conn.auto_reply_messages = on
    audit.log(session, user.id, "facebook.auto_reply_messages", client.id, on=on)
    session.commit()
