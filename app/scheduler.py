"""Hẹn giờ ngay trong app (Marketing 2.0 Đợt 4, 29/12/2026): app tự chạy bù các lượt định kỳ khi n8n lỡ nhịp.

Trước đây bốn lượt định kỳ chỉ chạy khi n8n gọi vào cổng /n8n/...; n8n dừng (đổi máy, tắt workflow, lỗi mạng) thì app
ngừng đăng, ngừng nhắn mà không ai biết. Từ nay:
- Mỗi lượt chạy (n8n gọi hay app tự chạy) đều ghi sổ vào sync_state "sched:<việc>": lúc nào, ai chạy, có lỗi không.
- Một luồng nền trong app mỗi phút xem lịch: lượt nào quá giờ GRACE phút mà chưa ai chạy thì app tự chạy bù. n8n còn
  sống thì n8n luôn chạy trước, app không làm gì. Tắt hẳn n8n thì app chạy thay, trễ GRACE phút.
- n8n gọi vào ngay sau khi app vừa chạy bù thì được trả "đã chạy", không chạy lần hai (không nhắn Zalo trùng).
- App chỉ tự chạy khi Zalo nhắc việc đã cài trong app (tin do app nhắn); chưa cài thì vẫn để n8n nhắn như cũ.
- Web chạy 2 tiến trình: khóa pg_advisory để chỉ một tiến trình chạy mỗi lượt. Bản thử (staging) không chạy.
- Chủ tắt / bật ở trang Sức khỏe (cờ app_flags "scheduler").

Sổ chỉ lưu giờ chạy, người chạy và tên loại lỗi."""
from __future__ import annotations

import logging
import sys
import threading
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from .models import AppFlag, SyncState

log = logging.getLogger(__name__)
VN = ZoneInfo("Asia/Ho_Chi_Minh")
FLAG = "scheduler"
GRACE = 3            # phút: chờ n8n chạy trước, quá chừng này mới chạy bù
TICK_SECONDS = 60
LOCK_ID = 7_202_612_29
SKIP = {"ok": True, "co_tin": False, "tin": "", "da_chay": True}


@dataclass(frozen=True)
class Job:
    code: str
    label: str
    when: str                                  # lịch bằng chữ, hiện ở trang Sức khỏe
    last_due: Callable[[datetime], datetime]   # mốc lịch gần nhất tính tới `now` (giờ VN)
    max_gap: timedelta                         # lần chạy gần nhất cũ hơn chừng này thì coi là trễ (báo ở Điều hành)
    gap: timedelta                             # bên kia vừa chạy trong khoảng này thì không chạy lại
    every: timedelta | None = None             # lượt theo khoảng cách (n8n không chạy đúng phút chẵn): tính từ lần chạy trước


def _every_10(now: datetime) -> datetime:
    return now.replace(minute=now.minute - now.minute % 10, second=0, microsecond=0)


def _hourly_07(now: datetime) -> datetime:
    d = now.replace(minute=7, second=0, microsecond=0)
    return d if d <= now else d - timedelta(hours=1)


def _at_8_16(now: datetime) -> datetime:
    for h in (16, 8):
        d = now.replace(hour=h, minute=0, second=0, microsecond=0)
        if d <= now:
            return d
    return (now - timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0)


def _monday_6(now: datetime) -> datetime:
    d = (now - timedelta(days=now.weekday())).replace(hour=6, minute=0, second=0, microsecond=0)
    return d if d <= now else d - timedelta(days=7)


JOBS: tuple[Job, ...] = (
    Job("hop_thu", "Hộp thư ra (tin Zalo, việc sang ONE)", "10 phút một lần", _every_10,
        timedelta(minutes=40), timedelta(minutes=5), timedelta(minutes=10)),
    Job("dong_bo_erp", "Lượt mỗi giờ (đồng bộ app quản lý, lượt đăng các kênh)", "mỗi giờ, phút thứ 7", _hourly_07,
        timedelta(minutes=150), timedelta(minutes=30)),
    Job("viec_cho", "Nhắc việc chờ duyệt và tự đăng", "8:00 và 16:00 mỗi ngày", _at_8_16,
        timedelta(hours=17), timedelta(hours=2)),
    Job("lap_lich", "Lập lịch tuần", "6:00 sáng Thứ 2", _monday_6, timedelta(days=7, hours=2), timedelta(hours=12)),
)
BY_CODE = {j.code: j for j in JOBS}
_impl: dict[str, Callable[[Session], dict]] = {}


def register(code: str, fn: Callable[[Session], dict]) -> None:
    _impl[code] = fn


def _key(code: str) -> str:
    return f"sched:{code}"


def state(session: Session, code: str) -> dict:
    st = session.get(SyncState, _key(code))
    return dict(st.value) if st is not None and isinstance(st.value, dict) else {}


def _at(v: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v.get("at")))
    except ValueError:
        return None


def _record(session: Session, code: str, by: str, now: datetime, error: str = "") -> None:
    prev = state(session, code)
    value = {"at": now.isoformat(), "by": by, "ok": not error, "loi": error[:60],
             "app_bu": int(prev.get("app_bu") or 0) + (1 if by == "app" else 0)}
    st = session.get(SyncState, _key(code))
    if st is None:
        session.add(SyncState(key=_key(code), value=value))
    else:
        st.value = value
    session.commit()


def run(code: str, session: Session, by: str, now: datetime | None = None) -> dict:
    """Chạy một lượt định kỳ và ghi sổ. Bên kia (n8n / app) vừa chạy trong khoảng `gap` thì trả SKIP, không chạy lại."""
    now = now or datetime.now(timezone.utc)
    job, prev = BY_CODE[code], state(session, code)
    at = _at(prev)
    if at is not None and prev.get("by") != by and now - at < job.gap:
        return dict(SKIP)
    _record(session, code, by, now)        # ghi trước khi chạy: tiến trình khác thấy ngay lượt này đã có người nhận
    try:
        out = _impl[code](session)
    except Exception as e:  # noqa: BLE001  ghi sổ rồi để nơi gọi xử lý như cũ
        session.rollback()
        _record(session, code, by, now, type(e).__name__)
        raise
    return out if isinstance(out, dict) else {"ok": True}


def enabled(session: Session) -> bool:
    f = session.get(AppFlag, FLAG)
    return not (f is not None and (f.value or {}).get("off"))


def set_enabled(session: Session, user, on: bool) -> None:
    from . import audit
    from .errors import BusinessError
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bật / tắt hẹn giờ trong app.", status=403)
    f = session.get(AppFlag, FLAG)
    if f is None:
        f = AppFlag(name=FLAG, value={})
        session.add(f)
    f.value = {"off": not on}
    audit.log(session, user.id, "scheduler.set", None, on=on)
    session.commit()


def can_run(session: Session) -> str:
    """Trống = app được tự chạy bù. Có chữ = lý do chưa tự chạy."""
    from . import zalo
    from .config import get_settings
    s = get_settings()
    if s.is_staging:
        return "bản thử không chạy lượt định kỳ"
    if not enabled(session):
        return "Chủ đang tắt hẹn giờ trong app"
    if not (zalo.enabled(session) and zalo.owner_chat(session)):
        return "chưa cài Zalo nhắc việc trong app (tin vẫn do n8n nhắn)"
    return ""


def due(session: Session, job: Job, now: datetime) -> bool:
    """Lượt gần nhất theo lịch đã quá GRACE phút mà từ mốc đó chưa ai chạy. Chưa có sổ thì chưa đến hạn (`tick` ghi mốc
    trước): lần đầu lên bản không chạy dồn cả bốn lượt ngoài giờ."""
    at = _at(state(session, job.code))
    if at is None:
        return False
    if job.every:
        return now - at > job.every + timedelta(minutes=GRACE)
    mark = job.last_due(now.astimezone(VN))
    if now < mark + timedelta(minutes=GRACE):
        return False
    return at < mark - timedelta(minutes=2)     # n8n chạy sớm 1–2 phút vẫn tính là đã chạy


def tick(session: Session, now: datetime | None = None) -> list[str]:
    """Một nhịp của luồng nền: chạy bù các lượt đến hạn. Trả mã các lượt app vừa chạy."""
    now = now or datetime.now(timezone.utc)
    if can_run(session):
        return []
    from .db import engine
    lock = engine().connect()      # khóa theo kết nối riêng, giữ suốt nhịp (phiên làm việc đổi kết nối sau mỗi commit)
    ran = []
    try:
        if not lock.execute(text("select pg_try_advisory_lock(:k)"), {"k": LOCK_ID}).scalar():
            return []
        try:
            for job in JOBS:
                if job.code not in _impl:
                    continue
                try:
                    if not state(session, job.code):
                        _record(session, job.code, "moc", now)     # mốc bắt đầu theo dõi, chưa chạy gì
                        continue
                    if not due(session, job, now):
                        continue
                    run(job.code, session, "app", now)
                    ran.append(job.code)
                except Exception as e:  # noqa: BLE001  một lượt lỗi không chặn lượt khác
                    session.rollback()
                    log.warning("scheduler: lượt %s lỗi: %s", job.code, type(e).__name__)
        finally:       # khóa theo kết nối: phải nhả trước khi trả kết nối về bể, không thì khóa kẹt lại
            lock.execute(text("select pg_advisory_unlock(:k)"), {"k": LOCK_ID})
    finally:
        lock.close()
    return ran


@dataclass
class Row:
    job: Job
    at: datetime | None
    by: str
    ok: bool
    error: str
    late: bool
    backups: int


def status(session: Session, now: datetime | None = None) -> list[Row]:
    now = now or datetime.now(timezone.utc)
    rows = []
    for job in JOBS:
        v = state(session, job.code)
        at = _at(v) if v else None
        late = at is not None and now - at > job.max_gap
        rows.append(Row(job, at, str(v.get("by") or ""), bool(v.get("ok", True)), str(v.get("loi") or ""), late,
                        int(v.get("app_bu") or 0)))
    return rows


def late(session: Session, now: datetime | None = None) -> list[Row]:
    return [r for r in status(session, now) if r.late or (r.at is not None and not r.ok)]


# ---------- Luồng nền ----------
_started = False


def _loop() -> None:
    from .db import new_session
    while True:
        _time.sleep(TICK_SECONDS)
        try:
            with new_session() as session:
                tick(session)
        except Exception as e:  # noqa: BLE001  luồng nền không được chết
            log.warning("scheduler: nhịp lỗi: %s", type(e).__name__)


def start() -> None:
    """Gọi lúc app khởi động. Không chạy trong pytest và bản thử."""
    global _started
    from .config import get_settings
    if _started or "pytest" in sys.modules or get_settings().is_staging:
        return
    _started = True
    threading.Thread(target=_loop, name="hen-gio", daemon=True).start()
