"""Tự đăng hoàn toàn, Đợt 1 (anh Tuấn chốt 17/11/2026): công tắc Dừng tự đăng + link Hoãn bấm từ tin Zalo.

- Công tắc chung cả app: Dừng là không tự đăng gì và không báo trước gì, cho tới khi Chủ bấm Bật lại ở trang Điều hành.
- Tự dừng khi tự đăng lỗi `MAX_FAILS` lần liên tiếp (đếm qua các lượt), Zalo báo lý do.
- Link trong tin Zalo (Hoãn từng việc, Dừng hết) ký bằng SECRET_KEY nên không cần đăng nhập. Link chỉ làm được việc
  theo hướng AN TOÀN (hoãn, dừng), không bao giờ đăng hay bỏ hoãn.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .models import Action, AppFlag, ContentItem, User

FLAG = "tu_dang"
MAX_FAILS = 2


def _flag(session: Session) -> AppFlag:
    f = session.get(AppFlag, FLAG)
    if f is None:
        f = AppFlag(name=FLAG, value={})
        session.add(f)
    return f


def state(session: Session) -> dict:
    f = session.get(AppFlag, FLAG)
    return dict(f.value or {}) if f is not None else {}


def stopped(session: Session) -> str:
    """Trống = tự đăng đang chạy theo chính sách từng khách. Có chữ = đang Dừng, kèm lý do."""
    s = state(session)
    return s.get("ly_do", "Đã dừng") if s.get("dung") else ""


def stop(session: Session, user: User | None, reason: str) -> None:
    f = _flag(session)
    f.value = {**(f.value or {}), "dung": True, "ly_do": reason[:300], "luc": datetime.now(timezone.utc).isoformat(),
               "boi": user.full_name if user else "Hệ thống"}
    audit.log(session, user.id if user else None, "autopublish.stop", reason=reason[:300])
    session.commit()


def resume(session: Session, user: User) -> None:
    f = _flag(session)
    f.value = {"dung": False, "loi_lien_tiep": 0}
    audit.log(session, user.id, "autopublish.resume")
    session.commit()


def record_fail(session: Session, why: str) -> bool:
    """Ghi một lần tự đăng lỗi. Trả True nếu vừa tự Dừng vì lỗi liên tiếp."""
    f = _flag(session)
    n = int((f.value or {}).get("loi_lien_tiep", 0)) + 1
    f.value = {**(f.value or {}), "loi_lien_tiep": n}
    session.commit()
    if n >= MAX_FAILS and not stopped(session):
        stop(session, None, f"Tự đăng lỗi {n} lần liên tiếp (lần cuối: {why[:150]}). Anh xem lỗi rồi bấm Bật lại.")
        return True
    return False


def machine_ok(session: Session, ok_key: str) -> bool:
    """Bài Zalo OA / Google do MÁY duyệt theo chính sách (dấu duyệt có "auto"), không phải người bấm."""
    result = session.scalar(select(Action.result).where(Action.business_key == ok_key))
    return bool((result or {}).get("auto"))


def held(session: Session, item: ContentItem, ok_key: str) -> str:
    """Vì sao bài Zalo OA / Google MÁY đã duyệt không được tự lên lúc này: xét công tắc ngay lúc đăng, không phải lúc
    duyệt (review #229 M1: tắt ô rồi mà bài đã hẹn vẫn lên). Trống = được đăng. Bài người duyệt không bị giữ."""
    if not machine_ok(session, ok_key):
        return ""
    if stopped(session):
        return "tự đăng đang Dừng"
    from . import team
    client, policy = item.client, team.auto(item.client)
    if not (client.team_on and client.status == "ACTIVE" and policy["tu_dang"]):
        return "tự đăng của khách này đang tắt"
    key, name = team.APP_CHANNELS[item.channel]
    return "" if policy[key] else f"ô tự đăng {name} đang tắt"


def record_ok(session: Session) -> None:
    f = session.get(AppFlag, FLAG)
    if f is not None and (f.value or {}).get("loi_lien_tiep"):
        f.value = {**f.value, "loi_lien_tiep": 0}


def sign(action: str, ident: int | str = "") -> str:
    msg = f"tu-dang:{action}:{ident}".encode()
    return hmac.new(get_settings().secret_key.encode(), msg, hashlib.sha256).hexdigest()[:24]


def check(action: str, ident: int | str, given: str) -> bool:
    return bool(given) and hmac.compare_digest(sign(action, ident), given)


def hold_link(base: str, task_id: int) -> str:
    return f"{base}/hoan/{task_id}?k={sign('hoan', task_id)}"


def stop_link(base: str) -> str:
    return f"{base}/dung-tu-dang?k={sign('dung')}"
