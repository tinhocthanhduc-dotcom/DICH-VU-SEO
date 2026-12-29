"""Đếm lượt người mở từng màn hình và ẩn/hiện thẻ của khách (Marketing 2.0 Đợt 1, anh Tuấn chốt 29/12/2026).

Vì sao: log truy cập trên Z2 mất mỗi lần lên bản (chỉ còn ~36 giờ), nên không biết thẻ nào thật sự có người dùng. Ở đây chỉ
cộng số theo ngày và theo thẻ; không ghi ai mở, không ghi địa chỉ đầy đủ. Ẩn thẻ chỉ bỏ lối vào trên menu: trang vẫn mở được
bằng link, dữ liệu và việc máy đang chạy giữ nguyên.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import Client, TabView, User
from .web.nav import ALWAYS_SHOWN, CLIENT_GROUPS, TAB_LABELS, view_key

_VN = ZoneInfo("Asia/Ho_Chi_Minh")
DAYS = 30


def today() -> date:
    return datetime.now(_VN).date()


def count(session: Session, path: str, query: str = "") -> None:
    """Cộng 1 lượt mở cho màn hình của đường dẫn này. Gọi sau khi trang đã trả về cho người đang đăng nhập."""
    key = view_key(path, query)
    if not key:
        return
    stmt = insert(TabView).values(day=today(), key=key, views=1)
    session.execute(stmt.on_conflict_do_update(index_elements=["day", "key"], set_={"views": TabView.views + 1}))
    session.commit()


def totals(session: Session, days: int = DAYS) -> dict[str, int]:
    since = today() - timedelta(days=days - 1)
    rows = session.execute(select(TabView.key, func.sum(TabView.views)).where(TabView.day >= since).group_by(TabView.key))
    return {k: int(v) for k, v in rows}


def first_day(session: Session) -> date | None:
    return session.scalar(select(func.min(TabView.day)))


def table(session: Session, client: Client) -> list[dict]:
    """Từng nhóm thẻ của khách kèm lượt mở 30 ngày và đang hiện hay ẩn, cho trang Thẻ hiển thị."""
    seen = totals(session)
    hidden = set(client.hidden_tabs or [])
    return [{"label": label,
             "tabs": [{"key": k, "label": lb, "views": seen.get(k, 0), "hidden": k in hidden, "locked": k in ALWAYS_SHOWN}
                      for k, _, lb in tabs]}
            for _, label, tabs in CLIENT_GROUPS]


def set_hidden(session: Session, user: User, client: Client, keys: list[str]) -> list[str]:
    """Đặt danh sách thẻ ẩn của khách. Chỉ Chủ; khóa lạ hoặc thẻ không cho ẩn thì bỏ qua."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới ẩn hoặc hiện thẻ.", status=403)
    new = sorted({k for k in keys if k in TAB_LABELS and k not in ALWAYS_SHOWN})
    old = sorted(client.hidden_tabs or [])
    if new != old:
        client.hidden_tabs = new
        audit.log(session, user.id, "client.hidden_tabs", client.id, truoc=old, sau=new)
        session.commit()
    return new
