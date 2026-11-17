"""Growth OS Đợt 4 (D4-2): cổng trước khi giao việc cho AI: chính sách AI của khách + giữ chỗ ngân sách.

Luồng (SAD 6.5): mỗi loại việc, lúc máy hỏi việc, gọi `admit()` cho từng việc TRƯỚC khi chuyển việc sang "đang chạy",
trong cùng giao dịch:
1. Chính sách: gói đăng nhập CLI chỉ dùng cho khách Nội bộ (điều khoản nhà cung cấp, kiem-dieu-khoan-ai.md). Khách
   ngoài phải có khóa API riêng (BYOK); chưa có máy gọi API thì việc nằm chờ, báo anh, KHÔNG tự chuyển sang gói CLI.
2. Ngân sách tháng: khóa dòng `budgets` (FOR UPDATE), còn đủ thì cộng phần giữ chỗ và ghi `budget_reservations`
   (HELD). Không đủ thì việc nằm chờ (không giao), báo anh một lần mỗi ngày. Năm việc cùng hỏi khi chỉ đủ hai: đúng
   hai việc được giao.
3. Máy trả kết quả hoặc báo lỗi: đối soát (SETTLED), ghi chi phí thật, trả phần giữ dư. Máy chết / việc giao lại:
   trả toàn bộ phần giữ chỗ (RELEASED).

Gói CLI tính theo lượt (chi phí tăng thêm ≈ 0đ); phí thuê bao tháng phân bổ theo tỷ lệ lượt (allocation), không cộng lẫn.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import outbox
from .models import AI_POLICIES, AiPlanFee, AiRun, Budget, BudgetReservation, Client

VN = ZoneInfo("Asia/Ho_Chi_Minh")
DEFAULT_PERIOD = "MAC_DINH"
EST_VND: dict[str, int] = {}  # ước tính tối đa mỗi lượt khi gọi API (BYOK); gói CLI = 0đ
OVER_PCT = 20  # chi phí thật vượt ước tính quá chừng này % thì báo
ORPHAN_MINUTES = 60  # giữ chỗ không gắn được lượt chạy (lỗi ghi nhật ký) thì trả sau chừng này phút


# Làn giao việc: "CLI" = máy gói đăng nhập trên Z2 hỏi việc qua /ai/*; "API" = máy gọi API bằng khóa của khách
# (app/api_worker.py). Các hàm take() của từng loại việc gọi blocked_client_ids()/admit() như nhau; làn quyết định
# khách nào được nhận. Một khách chỉ ở một làn theo chính sách của nó, nên không bao giờ "lùi" từ API về CLI.
_LANE: ContextVar[str] = ContextVar("ai_lane", default="CLI")


def lane() -> str:
    return _LANE.get()


@contextmanager
def api_lane():
    token = _LANE.set("API")
    try:
        yield
    finally:
        _LANE.reset(token)


def period_of(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(VN).strftime("%Y-%m")


def policy(client: Client) -> str:
    mode = (client.ai_policy or {}).get("mode")
    if mode in AI_POLICIES:
        return mode
    return "NOI_BO_CLI" if client.package == "NOI_BO" else "BYOK"


def cli_block_reason(client: Client) -> str:
    """Trống: được giao cho máy gói đăng nhập trên Z2. Có chữ: lý do không được."""
    if client.package != "NOI_BO":
        return "Khách ngoài không được dùng gói đăng nhập (điều khoản nhà cung cấp); cần khóa API riêng (BYOK)."
    mode = policy(client)
    if mode != "NOI_BO_CLI":
        return f"Khách đặt chính sách AI \"{AI_POLICIES[mode]}\", việc chạy ở máy gọi API."
    return ""


def api_block_reason(session: Session, client: Client, kind: str | None = None) -> str:
    """Trống: máy gọi API được nhận việc của khách này (chính sách BYOK + có khóa dùng được cho mức của loại việc)."""
    from . import ai_keys
    mode = policy(client)
    if mode != "BYOK":
        return f"Khách dùng \"{AI_POLICIES[mode]}\", không dùng khóa API riêng."
    if kind is None:
        return "" if client.id in ai_keys.usable_client_ids(session) else "Chưa có khóa API nào kiểm tra được."
    return ai_keys.missing_reason(session, client, kind)


def waiting_reason(session: Session, client: Client) -> str:
    """Cho trang Điều hành: vì sao việc AI của khách đang không có máy nào nhận (trống: có máy nhận)."""
    if policy(client) == "BYOK":
        why = api_block_reason(session, client)
        return f"Cần khóa API riêng (BYOK): {why}" if why else ""
    return cli_block_reason(client)


# ---------- Ngân sách ----------

def _limits_left(b: Budget) -> tuple[int | None, int | None]:
    calls = None if b.limit_calls is None else b.limit_calls - b.used_calls - b.reserved_calls
    vnd = None if b.limit_vnd is None else b.limit_vnd - b.spent_vnd - b.reserved_vnd
    return calls, vnd


def month_budget(session: Session, client_id: int, period: str | None = None, lock: bool = True) -> Budget | None:
    """Dòng ngân sách của tháng; chưa có mà khách có mức mặc định thì tạo từ mức mặc định. Không có gì: không giới hạn."""
    period = period or period_of()
    q = select(Budget).where(Budget.client_id == client_id, Budget.period == period)
    b = session.scalar(q.with_for_update() if lock else q)
    if b is not None:
        return b
    d = session.scalar(select(Budget).where(Budget.client_id == client_id, Budget.period == DEFAULT_PERIOD))
    if d is None:
        return None
    session.execute(insert(Budget).values(client_id=client_id, period=period, limit_calls=d.limit_calls,
                                          limit_vnd=d.limit_vnd, alert_pct=d.alert_pct)
                    .on_conflict_do_nothing(constraint="budgets_client_period"))
    return session.scalar(q.with_for_update() if lock else q)


def _alert(session: Session, client: Client, reason: str, detail: str) -> None:
    outbox.add(session, "AI_CHO", {"loai": reason, "loi": detail}, client_id=client.id,
               dedupe_key=f"ai_cho:{client.id}:{reason}:{datetime.now(VN):%Y-%m-%d}")


def admit(session: Session, client: Client, kind: str, ref_id: int, est_vnd: int | None = None) -> bool:
    """Gọi trong giao dịch giao việc, trước khi chuyển việc sang đang chạy. False: để việc nằm chờ, không giao."""
    api = lane() == "API"
    why = api_block_reason(session, client, kind) if api else cli_block_reason(client)
    if why:
        _alert(session, client, "CHO_KEY", why)
        return False
    has_price = True
    if api and est_vnd is None:
        from . import ai_keys
        cred = ai_keys.for_tier(session, client, ai_keys.KIND_TIER[kind])
        est_vnd, has_price = ai_keys.estimate(session, cred, kind)
    b = month_budget(session, client.id)
    if b is None:
        return True  # chưa đặt ngân sách: không giới hạn (vẫn đếm lượt trong ai_runs)
    if not has_price and b.limit_vnd is not None:
        _alert(session, client, "THIEU_DON_GIA",
               "Khách có trần tiền AI nhưng model đang dùng chưa có đơn giá (nhập ở trang Chi phí AI).")
        return False
    est = EST_VND.get(kind, 0) if est_vnd is None else est_vnd
    calls, vnd = _limits_left(b)
    if (calls is not None and calls < 1) or (vnd is not None and vnd < est):
        _alert(session, client, "HET_NGAN_SACH",
               f"Hết ngân sách AI tháng {b.period}: đã dùng {b.used_calls} lượt"
               + (f"/{b.limit_calls}" if b.limit_calls is not None else "") + ". Việc AI đang nằm chờ.")
        return False
    b.reserved_calls += 1
    b.reserved_vnd += est
    session.add(BudgetReservation(client_id=client.id, budget_id=b.id, kind=kind, ref_id=ref_id, est_calls=1,
                                  est_vnd=est))
    return True


def blocked_client_ids(session: Session) -> set[int]:
    """Khách đang không được giao việc AI (chính sách hoặc hết ngân sách tháng): loại khỏi truy vấn nhận việc để việc
    của khách khác không bị chặn phía sau."""
    out = set()
    clients = session.scalars(select(Client)).all()
    api = lane() == "API"
    if api:
        from . import ai_keys
        keyed = ai_keys.usable_client_ids(session)
    budgets = {b.client_id: b for b in session.scalars(select(Budget).where(Budget.period == period_of()))}
    defaults = {b.client_id: b for b in session.scalars(select(Budget).where(Budget.period == DEFAULT_PERIOD))}
    for c in clients:
        if (policy(c) != "BYOK" or c.id not in keyed) if api else bool(cli_block_reason(c)):
            out.add(c.id)
            continue
        b = budgets.get(c.id)
        if b is not None:
            calls, vnd = _limits_left(b)
            if (calls is not None and calls < 1) or (vnd is not None and vnd < 0):
                out.add(c.id)
        elif c.id in defaults and defaults[c.id].limit_calls == 0:
            out.add(c.id)
    return out


def link(session: Session, kind: str, ref_id: int, run_id: int, client_id: int | None) -> None:
    """Gắn phần giữ chỗ vừa tạo cho việc này vào lượt chạy (gọi trong ai_runs.taken, không commit). Chỉ gắn khi cùng
    khách (khóa ghép budget_reservations → ai_runs)."""
    if client_id is None:
        return  # không rõ khách: phần giữ chỗ mồ côi, sweep() trả lại sau 1 giờ
    session.execute(update(BudgetReservation)
                    .where(BudgetReservation.kind == kind, BudgetReservation.ref_id == ref_id,
                           BudgetReservation.client_id == client_id,
                           BudgetReservation.status == "HELD", BudgetReservation.ai_run_id.is_(None))
                    .values(ai_run_id=run_id))


def _close(session: Session, rows: list[BudgetReservation], status: str, actual_vnd: int = 0) -> None:
    now = datetime.now(timezone.utc)
    for r in rows:
        b = session.scalar(select(Budget).where(Budget.id == r.budget_id).with_for_update())
        r.status, r.settled_at = status, now
        b.reserved_calls = max(0, b.reserved_calls - r.est_calls)
        b.reserved_vnd = max(0, b.reserved_vnd - r.est_vnd)
        if status != "SETTLED":
            continue
        r.actual_vnd = actual_vnd
        b.used_calls += r.est_calls
        b.spent_vnd += actual_vnd
        client = session.get(Client, r.client_id)
        if r.est_vnd and actual_vnd > r.est_vnd * (100 + OVER_PCT) / 100:
            outbox.add(session, "AI_CHO", {"loai": "VUOT_UOC_TINH",
                                           "loi": f"Một lượt {r.kind} tốn {actual_vnd:,}đ, ước tính {r.est_vnd:,}đ."},
                       client_id=client.id, dedupe_key=f"vuot_uoc_tinh:{client.id}:{r.kind}:{now:%Y-%m-%d}")
        for limit, used in ((b.limit_calls, b.used_calls), (b.limit_vnd, b.spent_vnd)):
            if limit and used >= limit:
                _alert(session, client, "HET_NGAN_SACH",
                       f"Đã dùng hết ngân sách AI tháng {b.period} ({used}/{limit}). Việc AI mới sẽ nằm chờ.")
            elif limit and used * 100 >= limit * b.alert_pct:
                outbox.add(session, "AI_CHO", {"loai": "GAN_HET_NGAN_SACH",
                                               "loi": f"Ngân sách AI tháng {b.period} đã dùng {used}/{limit}."},
                           client_id=client.id, dedupe_key=f"gan_het:{b.id}:{limit}")


def settle(session: Session, run_id: int, actual_vnd: int = 0) -> None:
    """Máy trả kết quả hoặc báo lỗi: tính lượt đã dùng, ghi chi phí thật, trả phần giữ dư (không commit)."""
    rows = session.scalars(select(BudgetReservation).where(BudgetReservation.ai_run_id == run_id,
                                                           BudgetReservation.status == "HELD")).all()
    _close(session, list(rows), "SETTLED", actual_vnd)


def release(session: Session, run_ids: list[int]) -> None:
    """Lượt bị bỏ (máy chết, hết giữ chỗ, giao lại): trả toàn bộ phần giữ chỗ (không commit)."""
    if not run_ids:
        return
    rows = session.scalars(select(BudgetReservation).where(BudgetReservation.ai_run_id.in_(run_ids),
                                                           BudgetReservation.status == "HELD")).all()
    _close(session, list(rows), "RELEASED")


def sweep(session: Session, now: datetime | None = None) -> None:
    """Giữ chỗ mồ côi (giao việc xong nhưng ghi nhật ký lỗi nên không gắn được lượt): trả lại sau 1 giờ."""
    now = now or datetime.now(timezone.utc)
    rows = session.scalars(select(BudgetReservation).where(
        BudgetReservation.status == "HELD", BudgetReservation.ai_run_id.is_(None),
        BudgetReservation.created_at < now - timedelta(minutes=ORPHAN_MINUTES))).all()
    _close(session, list(rows), "RELEASED")


# ---------- Đặt ngân sách, phí gói, báo cáo ----------

def set_budget(session: Session, client_id: int, period: str, limit_calls: int | None, limit_vnd: int | None,
               alert_pct: int = 80) -> Budget:
    b = session.scalar(select(Budget).where(Budget.client_id == client_id, Budget.period == period).with_for_update())
    if b is None:
        b = Budget(client_id=client_id, period=period, used_calls=0, reserved_calls=0, spent_vnd=0, reserved_vnd=0)
        session.add(b)
    b.limit_calls, b.limit_vnd, b.alert_pct = limit_calls, limit_vnd, alert_pct
    if period == DEFAULT_PERIOD:  # tháng hiện tại chưa đặt riêng thì theo mức mặc định mới
        cur = session.scalar(select(Budget).where(Budget.client_id == client_id, Budget.period == period_of())
                             .with_for_update())
        if cur is not None:
            cur.limit_calls, cur.limit_vnd, cur.alert_pct = limit_calls, limit_vnd, alert_pct
    session.commit()
    return b


def set_fee(session: Session, month: str, writer: str, fee_vnd: int) -> None:
    session.execute(insert(AiPlanFee).values(month=month, writer=writer, fee_vnd=fee_vnd)
                    .on_conflict_do_update(index_elements=["month", "writer"],
                                           set_={"fee_vnd": fee_vnd, "updated_at": func.now()}))
    session.commit()


def month_range(month: str) -> tuple[datetime, datetime]:
    y, m = map(int, month.split("-"))
    start = datetime(y, m, 1, tzinfo=VN)
    end = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=VN)
    return start, end


def allocation(session: Session, month: str | None = None) -> dict:
    """Phí gói tháng phân bổ theo tỷ lệ lượt chạy (lượt DONE + FAILED, không tính lượt bị giao lại / mất giữ chỗ).

    Trả {"month", "fees": {writer: vnd}, "rows": [{client_id, code, calls: {writer: n}, allocated_vnd, spent_vnd}],
    "missing_fee": [writer có lượt mà chưa nhập phí]}. Báo cáo không bao giờ coi chi phí AI là 0 khi thiếu phí gói."""
    month = month or period_of()
    start, end = month_range(month)
    counted = AiRun.error_class.notin_(("NHAN_LAI", "MAT_GIU_CHO"))
    rows = session.execute(select(AiRun.client_id, AiRun.writer, func.count())
                           .where(AiRun.created_at >= start, AiRun.created_at < end, AiRun.status != "RUNNING",
                                  counted, AiRun.provider == "CLI")
                           .group_by(AiRun.client_id, AiRun.writer)).all()
    fees = dict(session.execute(select(AiPlanFee.writer, AiPlanFee.fee_vnd).where(AiPlanFee.month == month)).all())
    total = defaultdict(int)
    per: dict[int | None, dict[str, int]] = defaultdict(dict)
    for cid, writer, n in rows:
        total[writer] += n
        per[cid][writer] = per[cid].get(writer, 0) + n
    spent = dict(session.execute(select(Budget.client_id, Budget.spent_vnd).where(Budget.period == month)).all())
    codes = dict(session.execute(select(Client.id, Client.code)).all())
    out = []
    for cid, calls in sorted(per.items(), key=lambda kv: codes.get(kv[0], "")):
        alloc = sum(round(fees.get(w, 0) * n / total[w]) for w, n in calls.items() if total[w])
        out.append({"client_id": cid, "code": codes.get(cid, "(không rõ khách)"), "calls": calls,
                    "allocated_vnd": alloc, "spent_vnd": spent.get(cid, 0)})
    return {"month": month, "fees": fees, "rows": out, "missing_fee": sorted(w for w in total if w not in fees)}
