"""App tự nhắn Zalo nhắc việc cho đúng người (rà soát 17/11/2026, PR 2 phân quyền).

Trước đây n8n giữ token bot và chỉ nhắn về một mã chat (Chủ), mỗi workflow dán lại cùng cấu hình. Giờ token bot lưu MỘT
lần trong app (mã hóa, chỉ hiện 4 ký tự cuối), mỗi tài khoản có mã chat Zalo riêng. Khi đã cài: n8n vẫn hẹn giờ gọi
các cổng /n8n/..., app tự nhắn và trả `co_tin: false` nên workflow cũ không nhắn trùng, không phải nhập lại workflow.
Chưa cài (hoặc nhắn Chủ lỗi) thì mọi thứ chạy y như cũ: trả tin để n8n nhắn.

Bản thử (staging) không bao giờ nhắn. Tin chỉ là nhắc việc nội bộ kèm link về app, không phải tin gửi khách.
"""
from __future__ import annotations

import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .errors import BusinessError
from .models import AppSecret, User
from .web_publish import decrypt, encrypt

SECRET_NAME = "zalo_bot_token"
API = "https://bot-api.zaloplatforms.com/bot"
MAX_TEXT = 1900


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới cài Zalo nhắc việc.", status=403)


def save_token(session: Session, user: User, token: str) -> None:
    """Lưu token bot (trống = gỡ, quay về để n8n nhắn như cũ)."""
    _owner(user)
    token = (token or "").strip()
    row = session.get(AppSecret, SECRET_NAME)
    if not token:
        if row is not None:
            session.delete(row)
        audit.log(session, user.id, "zalo.token_remove")
        session.commit()
        return
    if not re.fullmatch(r"[A-Za-z0-9:_\-]{20,200}", token):
        raise BusinessError("BAD_TOKEN", "Token bot Zalo không đúng dạng. Chép lại nguyên dòng token của bot.")
    row = row or AppSecret(name=SECRET_NAME)
    row.value_enc = encrypt(token)
    session.add(row)
    audit.log(session, user.id, "zalo.token", last4=token[-4:])
    session.commit()


def _token(session: Session) -> str:
    row = session.get(AppSecret, SECRET_NAME)
    return decrypt(row.value_enc) if row else ""


def last4(session: Session) -> str:
    t = _token(session)
    return t[-4:] if t else ""


def enabled(session: Session) -> bool:
    return bool(_token(session)) and not get_settings().is_staging


def set_chat_id(session: Session, actor: User, user_id: int, chat_id: str) -> User:
    """Chủ ghi mã chat Zalo cho từng người (trống = không nhắn người đó)."""
    _owner(actor)
    chat_id = (chat_id or "").strip()
    if chat_id and not re.fullmatch(r"[A-Za-z0-9_\-]{3,40}", chat_id):
        raise BusinessError("BAD_CHAT", "Mã chat Zalo chỉ gồm chữ và số, 3–40 ký tự.")
    u = session.get(User, user_id)
    if u is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy tài khoản.", status=404)
    u.zalo_chat_id = chat_id
    audit.log(session, actor.id, "zalo.chat_id", target=u.username, has=bool(chat_id))
    session.commit()
    return u


def send(session: Session, chat_id: str, text: str, http: httpx.Client | None = None) -> bool:
    """Nhắn một tin. Trả False khi chưa cài, bản thử, thiếu mã chat hoặc Zalo từ chối (không ném lỗi: nhắc việc không
    được làm hỏng nghiệp vụ)."""
    if not chat_id or not text or not enabled(session):
        return False
    client = http or httpx.Client(timeout=15)
    try:
        r = client.post(f"{API}{_token(session)}/sendMessage", json={"chat_id": chat_id, "text": text[:MAX_TEXT]})
        return r.status_code == 200 and bool(r.json().get("ok", True))
    except (httpx.HTTPError, ValueError):
        return False
    finally:
        if http is None:
            client.close()


def owner_chat(session: Session) -> str:
    u = session.scalar(select(User).where(User.role == "owner", User.active, User.zalo_chat_id != "").order_by(User.id))
    return u.zalo_chat_id if u else ""


def flush_outbox(session: Session, base: str, http: httpx.Client | None = None) -> int:
    """App tự gửi hộp thư ra cho Chủ (không cần workflow n8n "hộp thư ra"). Gọi đi nhờ các lượt n8n đang chạy sẵn
    (đồng bộ mỗi giờ, nhắc việc 8:00/16:00). Chưa cài Zalo trong app thì không làm gì. Trả số tin đã gửi."""
    from . import outbox
    if not enabled(session) or not owner_chat(session):
        return 0
    res = outbox.take(session, base)
    if res.get("co_tin") and send(session, owner_chat(session), res["tin"], http):
        return outbox.ack(session, res["ma"])
    return 0


def deliver(session: Session, result: dict, http: httpx.Client | None = None) -> dict:
    """Kết quả một cổng n8n ({co_tin, tin, ...}): đã cài Zalo trong app thì app nhắn Chủ và báo n8n khỏi nhắn."""
    if result.get("co_tin") and send(session, owner_chat(session), result.get("tin", ""), http):
        return {**result, "co_tin": False, "app_da_nhan": True}
    return result
