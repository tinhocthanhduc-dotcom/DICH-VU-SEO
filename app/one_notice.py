"""Nhắn Zalo khi lỗi nối ONE, tối đa một lần mỗi ngày (anh Tuấn 30/12/2026: trước đây ONE tắt là mỗi giờ một tin).

App vẫn chạy đủ khi không có ONE nên lỗi này không gấp: chỉ nhắn khi hỏng liên tục từ FAIL_AFTER (ONE tự cập nhật buổi tối hay ngắt
vài phút) và trong giờ thức. ONE chạy lại thì xóa dấu, lần hỏng sau tính từ đầu.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .models import SyncState

KEY = "one:bao-loi"
FAIL_AFTER = timedelta(hours=2)
VN = timezone(timedelta(hours=7))
HOURS = range(8, 21)


def daily(session: Session, errors: list[str], now: datetime | None = None) -> str:
    """Câu cần nhắn, "" khi không lỗi hoặc chưa tới lượt nhắn. Tự commit."""
    now = now or datetime.now(timezone.utc)
    st = session.get(SyncState, KEY)
    if not errors:
        if st is not None and st.value:
            st.value = {}
            session.commit()
        return ""
    if st is None:
        st = SyncState(key=KEY, value={})
        session.add(st)
    value, local = dict(st.value or {}), now.astimezone(VN)
    value.setdefault("tu", now.isoformat())
    due = now - datetime.fromisoformat(value["tu"]) >= FAIL_AFTER and local.hour in HOURS and value.get("bao") != local.date().isoformat()
    if due:
        value["bao"] = local.date().isoformat()
    st.value = value
    session.commit()
    if not due:
        return ""
    return (" " + " ".join(dict.fromkeys(e.strip() for e in errors)) + " App marketing vẫn chạy bình thường, chỉ phần nối ONE tạm nghỉ. "
            "Còn lỗi thì mai nhắn lại một lần.")
