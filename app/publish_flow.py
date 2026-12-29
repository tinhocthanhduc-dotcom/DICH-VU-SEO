"""Một đường đăng chung cho mọi kênh, bước 1 (Marketing 2.0 Đợt 2, 29/12/2026).

Trước đây lượt mỗi giờ (/n8n/dong-bo-erp) gọi từng kênh bằng một khối try/except chép lại 8 lần; kênh nào hỏng thì lỗi bị
nuốt mất, không ai biết kênh đó đã ngừng đăng. Từ nay mọi kênh đăng ký ở STEPS và chạy qua `run()`:
- một kênh lỗi không chặn kênh khác (rollback rồi chạy tiếp), lỗi được ghi log bằng tên loại lỗi;
- mỗi kênh ghi lại lượt gần nhất (giờ chạy, kết quả, số lượt lỗi liên tiếp) vào sync_state "publish_flow";
- lỗi liên tiếp từ ALERT_AFTER lượt thì Điều hành hiện cảnh báo; trang Tự động có bảng "Lượt đăng theo kênh".

Phần riêng của từng kênh (gọi API, hẹn giờ, thử lại) vẫn nằm trong module kênh; các bước sau sẽ rút dần phần hẹn giờ và
thử lại về đây, từng kênh một, vì mỗi lần đổi đều chạm tới việc đăng thật ra ngoài.
Không lưu nội dung lỗi (có thể chứa dữ liệu trả về của kênh), chỉ lưu tên loại lỗi."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from .models import SyncState

log = logging.getLogger(__name__)
KEY = "publish_flow"
ALERT_AFTER = 3     # lỗi liên tiếp chừng này lượt (khoảng 3 giờ) thì báo ở Điều hành


def _facebook(session: Session):
    from . import facebook
    out = facebook.run_due(session)
    facebook.refresh_due(session)   # số tương tác bài đã đăng (mỗi bài khoảng 1 lần/ngày)
    return out


def _video_facebook(session: Session):
    from . import video_facebook
    return video_facebook.run_due(session)


def _video_youtube(session: Session):
    from . import video_youtube
    return video_youtube.run_due(session)


def _video_tiktok(session: Session):
    from . import video_tiktok
    return video_tiktok.run_due(session)


def _video_zalo(session: Session):
    from . import video_zalo
    return video_zalo.run_due(session)


def _zalo(session: Session):
    from . import zalo_article
    return zalo_article.run_due(session)


def _google(session: Session):
    from . import google_posts
    return google_posts.run_due(session)


def _post_results(session: Session):
    from . import post_results
    return post_results.refresh_due(session)


def _views(session: Session):
    from . import video_views
    return video_views.refresh(session)


@dataclass(frozen=True)
class Step:
    code: str
    label: str
    fn: Callable[[Session], object]


# Thứ tự chạy giữ như lượt mỗi giờ cũ.
STEPS: tuple[Step, ...] = (
    Step("FACEBOOK", "Bài Facebook", _facebook),
    Step("VIDEO_FACEBOOK", "Video lên Facebook", _video_facebook),
    Step("VIDEO_YOUTUBE", "Video lên YouTube Shorts", _video_youtube),
    Step("VIDEO_TIKTOK", "Video vào hộp thư TikTok", _video_tiktok),
    Step("VIDEO_ZALO", "Video lên Zalo OA", _video_zalo),
    Step("ZALO", "Bài viết Zalo OA", _zalo),
    Step("GOOGLE", "Bài Google Maps", _google),
    Step("LUOT_XEM", "Đọc lượt xem video", _views),
    Step("BAI_RA_KHACH", "Số GA4 cho Bài nào ra khách", _post_results),   # mỗi ngày một lần (Đợt 3)
)


def _numbers(result) -> dict[str, int]:
    """Chỉ giữ các con số đếm của kết quả (đăng, lỗi, hẹn...), không giữ chữ."""
    if isinstance(result, bool):
        return {}
    if isinstance(result, int):
        return {"so": result}
    if isinstance(result, dict):
        return {str(k)[:20]: v for k, v in result.items() if isinstance(v, int) and not isinstance(v, bool)}
    return {}


def run(session: Session, now: datetime | None = None) -> dict[str, dict]:
    """Chạy lượt đăng của mọi kênh. Trả {mã kênh: {at, ok, ket_qua, loi, loi_lien_tiep}} và lưu vào sync_state."""
    now = now or datetime.now(timezone.utc)
    st = session.get(SyncState, KEY)
    old = dict(st.value or {}) if st is not None else {}
    out: dict[str, dict] = {}
    for step in STEPS:
        prev = old.get(step.code) if isinstance(old.get(step.code), dict) else {}
        try:
            row = {"at": now.isoformat(), "ok": True, "ket_qua": _numbers(step.fn(session)), "loi": "",
                   "loi_lien_tiep": 0}
        except Exception as e:  # noqa: BLE001  một kênh lỗi không chặn kênh khác
            session.rollback()
            log.warning("publish_flow: lượt đăng %s lỗi: %s", step.code, type(e).__name__)
            row = {"at": now.isoformat(), "ok": False, "ket_qua": {}, "loi": type(e).__name__[:60],
                   "loi_lien_tiep": int(prev.get("loi_lien_tiep") or 0) + 1}
        out[step.code] = row
    try:
        st = session.get(SyncState, KEY)
        if st is None:
            session.add(SyncState(key=KEY, value=out))
        else:
            st.value = out
        session.commit()
    except Exception:  # noqa: BLE001  ghi sổ lỗi không được làm hỏng lượt mỗi giờ
        session.rollback()
    return out


@dataclass
class Row:
    code: str
    label: str
    at: datetime | None = None
    ok: bool = True
    result: str = ""
    error: str = ""
    fails: int = 0


def status(session: Session) -> list[Row]:
    """Lượt gần nhất của từng kênh, cho trang Tự động."""
    st = session.get(SyncState, KEY)
    saved = st.value if st is not None and isinstance(st.value, dict) else {}
    rows = []
    for step in STEPS:
        v = saved.get(step.code) if isinstance(saved.get(step.code), dict) else None
        r = Row(step.code, step.label)
        if v:
            try:
                r.at = datetime.fromisoformat(str(v.get("at")))
            except ValueError:
                r.at = None
            r.ok, r.error, r.fails = bool(v.get("ok")), str(v.get("loi") or ""), int(v.get("loi_lien_tiep") or 0)
            r.result = ", ".join(f"{k} {n}" for k, n in (v.get("ket_qua") or {}).items() if n)
        rows.append(r)
    return rows


def failing(session: Session) -> list[Row]:
    """Kênh lỗi liên tiếp từ ALERT_AFTER lượt: cảnh báo ở Điều hành."""
    return [r for r in status(session) if not r.ok and r.fails >= ALERT_AFTER]
