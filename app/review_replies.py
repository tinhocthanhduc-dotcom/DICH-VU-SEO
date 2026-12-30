"""Trả lời đánh giá Google: người dán đánh giá, máy AI trên Z2 soạn câu trả lời, người đọc/sửa rồi tự chép lên Google.

Luôn dùng được, có nối ONE hay không (anh Tuấn 29/12/2026: app chạy độc lập với ONE). Câu trả lời duyệt ở ONE đi đường riêng
(one_reviews.py); đánh giá đã trả lời trên Google thì app không ghi đè bằng câu của ONE.

Đã nối Google Business thì đánh giá mới tự về đây và người duyệt bấm là app đăng (google_reviews.py, 30/12/2026). Không bao giờ
tự đăng: luôn có người duyệt trước khi khách thấy.
"""
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import audit, permissions
from .clients import get_client
from .errors import BusinessError
from .models import Client, ReviewReply, User
from .reviews import display_name

MAX_TRIES = 2
STUCK_MINUTES = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def add(session: Session, user: User, client_id: int, author: str, stars: str, text: str) -> ReviewReply:
    client = get_client(session, user, client_id)
    try:
        s = int(str(stars).strip())
    except ValueError:
        s = 0
    if not 1 <= s <= 5:
        raise BusinessError("BAD_STARS", "Chọn số sao khách chấm (1 đến 5).")
    body = (text or "").strip()
    if len(body) > 4000:
        raise BusinessError("TOO_LONG", "Đánh giá dài quá 4.000 ký tự, chép phần chính thôi.")
    r = ReviewReply(client_id=client.id, author=(author or "").strip()[:120], stars=s, review_text=body,
                    created_by=user.full_name, status="CHO_MAY")
    session.add(r)
    session.flush()
    audit.log(session, user.id, "review.reply_add", client.id, reply_id=r.id, stars=s)
    session.commit()
    return r


def list_for(session: Session, client_id: int, limit: int | None = 30) -> list[ReviewReply]:
    return list(session.scalars(select(ReviewReply).where(ReviewReply.client_id == client_id)
                                .order_by(ReviewReply.status.in_(("DA_DANG", "BO_QUA")), ReviewReply.created_at.desc()).limit(limit)))


def _mine(session: Session, user: User, reply_id: int) -> ReviewReply:
    r = session.get(ReviewReply, reply_id)
    if r is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy đánh giá này.", status=404)
    get_client(session, user, r.client_id)
    return r


def act(session: Session, user: User, reply_id: int, action: str, reply_text: str = "") -> ReviewReply:
    r = _mine(session, user, reply_id)
    session.refresh(r, with_for_update=True)
    if r.google_review_id and r.status == "DA_DANG":
        raise BusinessError("ALREADY_DONE", "Đánh giá này đã trả lời trên Google. Muốn sửa câu trả lời thì sửa thẳng trên Google.")
    if action == "luu":
        text = (reply_text or "").strip()
        if not text:
            raise BusinessError("EMPTY", "Câu trả lời đang trống.")
        r.reply, r.status = text[:3000], "CHO_DUYET"
    elif action == "da-dang":
        if r.google_review_id:  # đánh giá tự về từ Google: đánh dấu đã đăng cũng là quyền của người duyệt
            permissions.require_approve(session, user)
        if not r.reply.strip():
            raise BusinessError("EMPTY", "Chưa có câu trả lời để đăng.")
        if reply_text.strip():
            r.reply = reply_text.strip()[:3000]
        r.status, r.done_at = "DA_DANG", _now()
    elif action == "soan-lai":
        r.status, r.ai_tries, r.ai_error = "CHO_MAY", 0, ""
    elif action == "xoa" and r.google_review_id:  # xóa hẳn thì lượt đọc Google sau lại đưa về
        r.status, r.done_at = "BO_QUA", _now()
    elif action == "xoa":
        cid = r.client_id
        session.delete(r)
        audit.log(session, user.id, "review.reply_delete", cid, reply_id=reply_id)
        session.commit()
        return r
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    audit.log(session, user.id, f"review.reply_{action}", r.client_id, reply_id=r.id)
    session.commit()
    return r


# ---------- Máy AI trên Z2 ----------

def prompt(r: ReviewReply) -> str:
    c: Client = r.client
    b = c.brand
    ten = display_name(c)
    lines = [
        f"Bạn là người phụ trách chăm sóc khách của \"{ten}\" ({c.industry or 'cửa hàng dịch vụ'}) tại Việt Nam.",
        "Hãy soạn MỘT câu trả lời công khai cho đánh giá Google dưới đây, bằng tiếng Việt có dấu, tự nhiên như người thật viết.",
        "",
        f"Người đánh giá: {r.author or '(không rõ tên)'}",
        f"Số sao: {r.stars}/5",
        f"Nội dung: {r.review_text or '(khách chỉ chấm sao, không viết gì)'}",
        "",
        "Quy tắc:",
        f"- Xưng \"{ten}\" hoặc \"bên em\", gọi khách là anh/chị (dùng tên nếu có, chỉ tên gọi, không họ đầy đủ).",
        "- 30 đến 80 chữ, 1 đoạn, không gạch đầu dòng, không hashtag, tối đa 1 biểu tượng cảm xúc.",
        "- Nhắc lại đúng chi tiết khách đã viết (nếu có), không bịa thêm việc khách không nói.",
        "- Không nêu giá, không hứa giảm giá/quà, không nhồi từ khóa, không nhắc đối thủ, không lộ thông tin cá nhân của khách.",
    ]
    if r.stars <= 3:
        lines += [
            "- Đây là đánh giá chưa tốt: xin lỗi chân thành, không cãi, không đổ lỗi cho khách.",
            "- Nói ngắn bên mình sẽ xem lại, mời khách liên hệ trực tiếp để được xử lý"
            + (f" qua số {c.phone}." if c.phone else "."),
        ]
    else:
        lines.append("- Cảm ơn cụ thể, mời khách quay lại khi cần.")
    if b and b.voice:
        lines.append(f"- Giọng văn của thương hiệu: {b.voice.strip()[:400]}")
    if b and b.forbidden:
        lines.append(f"- Tuyệt đối không nói: {b.forbidden.strip()[:400]}")
    lines += ["", 'Chỉ trả về JSON đúng dạng: {"tra_loi": "câu trả lời"}']
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 3) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    stuck = _now() - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(ReviewReply).where(ReviewReply.status == "DANG_SOAN", ReviewReply.ai_changed_at < stuck)
                    .values(status="CHO_MAY"))
    rows = session.scalars(select(ReviewReply).join(Client, Client.id == ReviewReply.client_id)
                           .where(ReviewReply.status == "CHO_MAY", Client.status.in_(("ACTIVE", "PROSPECT")))
                           .order_by(ReviewReply.stars, ReviewReply.created_at)
                           .with_for_update(of=ReviewReply, skip_locked=True).limit(20)).all()
    from . import ai_gate
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for r in rows:
        if (r.client.ai_writer or "CODEX").lower() != may or r.client_id in blocked:
            continue
        if not ai_gate.admit(session, r.client, "TRA_LOI_DANH_GIA", r.id):
            blocked.add(r.client_id)
            continue
        r.status, r.ai_changed_at = "DANG_SOAN", _now()
        out.append({"id": r.id, "loai": "TRA_LOI_DANH_GIA", "ten": f"{r.client.code} · Đánh giá {r.stars} sao",
                    "lenh": prompt(r)})
        if len(out) >= limit:
            break
    session.commit()
    return out


def _running(session: Session, reply_id: int) -> ReviewReply:
    r = session.get(ReviewReply, reply_id)
    if r is None or r.status != "DANG_SOAN":
        raise BusinessError("NOT_RUNNING", "Đánh giá này không còn chờ máy.", status=409)
    return r


def _give_up(r: ReviewReply, reason: str) -> None:
    r.ai_tries = (r.ai_tries or 0) + 1
    r.status = "LOI" if r.ai_tries >= MAX_TRIES else "CHO_MAY"
    r.ai_error, r.ai_changed_at = reason[:500], _now()


def clean_answer(answer: str) -> str:
    text = ""
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    if m:
        try:
            text = str(json.loads(m.group(0)).get("tra_loi", ""))
        except (ValueError, AttributeError):
            text = ""
    if not text and answer and "{" not in answer:
        text = answer
    text = re.sub(r"\s+\n", "\n", text.strip().strip('"').strip())
    return text if 20 <= len(text) <= 1500 else ""


def submit(session: Session, reply_id: int, answer: str) -> dict:
    r = _running(session, reply_id)
    text = clean_answer(answer)
    if not text:
        _give_up(r, "AI trả về câu trả lời không dùng được")
        session.commit()
        return {"ok": False, "ly_do": r.ai_error}
    r.reply, r.status, r.ai_error, r.ai_changed_at = text, "CHO_DUYET", "", _now()
    if r.google_review_id:  # app tự đọc về: anh chưa biết có đánh giá này, nhắn một lần
        from . import outbox
        outbox.add(session, "DANH_GIA", {"sao": r.stars, "duong_dan": f"/khach-hang/{r.client_id}/danh-gia"}, r.client_id,
                   f"danh-gia:{r.id}")
    session.commit()
    return {"ok": True}


def fail(session: Session, reply_id: int, reason: str) -> None:
    r = _running(session, reply_id)
    _give_up(r, reason or "máy báo lỗi")
    session.commit()
