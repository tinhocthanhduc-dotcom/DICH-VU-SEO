"""Growth OS Đợt 4 (D4-4): Trung tâm điều hành (UI-01) + hàng chờ duyệt chung (UI-02).

Một trang cho anh mở mỗi sáng: thẻ chiến dịch (tiến độ, KPI, lượt AI), MỘT hàng chờ duyệt gom mọi thứ đang chờ anh
(bài nháp, phiếu Đội AI chờ duyệt, kế hoạch chiến dịch, trả lời đánh giá), cảnh báo (máy AI, việc AI nằm chờ, ngân sách,
đồng bộ app quản lý). Chỉ đọc; nút trên thẻ gọi đúng các hàm nghiệp vụ đã có (không có đường tắt mới qua quyền).

Doanh thu chiến dịch chỉ hiện cho tài khoản Chủ. Không hiện giá vốn, số điện thoại, tên khách mua.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai_gate, campaigns, dashboard, orders, team
from .clients import _visible
from .models import (AiRun, Budget, Campaign, CampaignPlan, Client, ContentItem, OutboxEvent, ReviewReply, TeamTask,
                     User)
from .web_publish import today_vn

QUEUE_LIMIT = 60
ERP_LATE_HOURS = 3  # n8n đồng bộ mỗi giờ; quá 3 giờ không có lần nào thành công là có vấn đề


@dataclass
class CampaignCard:
    c: Campaign
    week: int            # tuần thứ mấy của chiến dịch (0 = chưa bắt đầu)
    weeks: int
    tasks_done: int
    tasks_total: int
    plan_status: str     # trạng thái bản kế hoạch mới nhất
    kpi: dict            # cửa sổ 30 ngày: leads, orders_a/b, revenue_a/b, state
    ai_runs: int


@dataclass
class QueueCard:
    kind: str            # BAI / PHIEU / KE_HOACH / DANH_GIA
    id: int
    client: Client
    title: str
    preview: str
    url: str
    since: datetime | None
    task: TeamTask | None = None
    auto_due: datetime | None = None   # phiếu sẽ tự đăng lúc này nếu anh không làm gì
    never_auto: str = ""
    need_owner: str = ""               # có chữ: Người duyệt không duyệt được, phải chờ Chủ (lý do)


@dataclass
class Alert:
    level: str           # error / warn
    text: str
    url: str = ""


@dataclass
class Ops:
    campaigns: list[CampaignCard] = field(default_factory=list)
    queue: list[QueueCard] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    cost: dict = field(default_factory=dict)
    recs: list = field(default_factory=list)       # đề xuất tuần còn mới của Trợ lý phân tích
    reviews: list = field(default_factory=list)    # chiến dịch đã kết thúc chờ Chủ chốt đánh giá
    auto_stopped: str = ""                         # tự đăng đang Dừng: lý do (trống = đang chạy)
    auto_on: bool = False                          # có khách nội bộ đang bật tự đăng


def _preview(text: str, n: int = 220) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "…"


def campaign_cards(session: Session, clients: list[Client], today: date) -> list[CampaignCard]:
    ids = [c.id for c in clients]
    rows = session.scalars(select(Campaign).where(Campaign.client_id.in_(ids), Campaign.status.in_(("NHAP", "DANG_CHAY")))
                           .order_by(Campaign.status.desc(), Campaign.start_date)).all()
    out = []
    for c in rows:
        weeks = max(1, ((c.end_date - c.start_date).days // 7) + 1)
        week = 0 if today < c.start_date else min(weeks, (today - c.start_date).days // 7 + 1)
        counts = dict(session.execute(select(TeamTask.status, func.count()).where(
            TeamTask.client_id == c.client_id, TeamTask.kind == "VIEC_CD", TeamTask.ref.like(f"cd:{c.id}:%"))
            .group_by(TeamTask.status)).all())
        plan = campaigns.latest_plan(session, c)
        kpi = next((r for r in orders.report(session, c, today) if r["days"] == 30), {})
        runs = session.scalar(select(func.count()).select_from(AiRun).where(AiRun.kind == "KE_HOACH_CD",
                                                                            AiRun.ref_id == c.id)) or 0
        out.append(CampaignCard(c, week, weeks, counts.get("XONG", 0), sum(n for s, n in counts.items() if s != "BO"),
                                plan.status if plan else "", kpi, runs))
    return out


def queue(session: Session, clients: list[Client], now: datetime) -> list[QueueCard]:
    from .autopublish_policy import never_reason
    ids = [c.id for c in clients]
    by_id = {c.id: c for c in clients}
    out: list[QueueCard] = []
    tasks = session.scalars(select(TeamTask).where(TeamTask.client_id.in_(ids), TeamTask.status == "CHO_DUYET")
                            .order_by(TeamTask.ready_at.nulls_last(), TeamTask.id)).all()
    task_of_content = {}
    for t in tasks:
        kind, _, rid = t.ref.partition(":")
        if kind == "content":
            task_of_content[int(rid)] = t
            continue
        client = by_id[t.client_id]
        due = team.due_at(session, t, client) if team.auto(client)["tu_dang"] else None
        out.append(QueueCard("PHIEU", t.id, client, t.title, _preview(t.reason or t.note), team.link(t), t.ready_at,
                             task=t, auto_due=due, never_auto=never_reason(session, t.ref)))
    drafts = session.scalars(select(ContentItem).where(ContentItem.client_id.in_(ids), ContentItem.status == "DRAFT",
                                                       ContentItem.ai_status.is_(None), ContentItem.body != "")
                             .order_by(ContentItem.updated_at).limit(QUEUE_LIMIT)).all()
    for i in drafts:
        t = task_of_content.pop(i.id, None)
        client = by_id[i.client_id]
        due = team.due_at(session, t, client) if t is not None and team.auto(client)["tu_dang"] else None
        out.append(QueueCard("BAI", i.id, client, i.title, _preview(i.meta_description or i.body), f"/bai/{i.id}",
                             i.updated_at, task=t, auto_due=due, never_auto=never_reason(session, f"content:{i.id}")))
    for cid, t in task_of_content.items():  # phiếu gắn bài không còn là nháp (vd. đã duyệt ở trang khác): vẫn hiện
        client = by_id[t.client_id]
        out.append(QueueCard("PHIEU", t.id, client, t.title, _preview(t.reason or t.note), team.link(t), t.ready_at,
                             task=t, never_auto=never_reason(session, t.ref)))
    for q in out:
        q.need_owner = q.never_auto
    for c in session.scalars(select(Campaign).where(Campaign.client_id.in_(ids), Campaign.status.in_(("NHAP", "DANG_CHAY")))):
        p = campaigns.latest_plan(session, c)
        if p is not None and p.status == "NHAP":
            msg = (p.plan or {}).get("message", "")
            out.append(QueueCard("KE_HOACH", c.id, by_id[c.client_id], f"Kế hoạch {c.code} · {c.name}",
                                 _preview(msg), f"/chien-dich/{c.id}", p.created_at,
                                 need_owner="kế hoạch và ngân sách chiến dịch"))
    for r in session.scalars(select(ReviewReply).where(ReviewReply.client_id.in_(ids), ReviewReply.status == "CHO_DUYET")
                             .order_by(ReviewReply.id).limit(QUEUE_LIMIT)):
        out.append(QueueCard("DANH_GIA", r.id, by_id[r.client_id], f"Trả lời đánh giá {r.stars} sao",
                             _preview(r.reply), f"/khach-hang/{r.client_id}/danh-gia", r.ai_changed_at))
    far = datetime.max.replace(tzinfo=timezone.utc)
    # Việc sắp tự đăng lên trước (anh cần biết để Hoãn), rồi việc chờ lâu nhất.
    out.sort(key=lambda q: (q.auto_due or far, q.since or far))
    return out[:QUEUE_LIMIT]


def alerts(session: Session, user: User, clients: list[Client], now: datetime) -> list[Alert]:
    out = []
    for m in dashboard.machines(session, now):
        if m.late:
            out.append(Alert("error", f"Máy {m.name} không hỏi việc từ "
                                      + (f"{m.seen_at.astimezone(timezone(timedelta(hours=7))):%d/%m %H:%M}"
                                         if m.seen_at else "trước tới giờ") + f", còn {m.queued} việc chờ.", "/"))
    for c in clients:
        why = ai_gate.waiting_reason(session, c)
        if why and c.status == "ACTIVE":
            out.append(Alert("warn", f"{c.code}: việc AI đang nằm chờ. {why}", "/chi-phi-ai" if user.is_owner else ""))
    period = ai_gate.period_of(now)
    for b in session.scalars(select(Budget).where(Budget.client_id.in_([c.id for c in clients]), Budget.period == period)):
        code = next(c.code for c in clients if c.id == b.client_id)
        for limit, used, unit in ((b.limit_calls, b.used_calls + b.reserved_calls, "lượt"),
                                  (b.limit_vnd, b.spent_vnd + b.reserved_vnd, "đ")):
            if limit is not None and limit > 0 and used * 100 >= limit * b.alert_pct:
                out.append(Alert("error" if used >= limit else "warn",
                                 f"{code}: ngân sách AI tháng đã dùng {used}/{limit} {unit}.",
                                 "/chi-phi-ai" if user.is_owner else ""))
    failed = session.scalar(select(func.count()).select_from(AiRun).where(
        AiRun.client_id.in_([c.id for c in clients]), AiRun.status == "FAILED",
        AiRun.error_class.in_(("CAN_NGUOI", "HET_LUOT", "LOI_CODE")), AiRun.finished_at >= now - timedelta(hours=24)))
    if failed:
        out.append(Alert("warn", f"{failed} lượt AI lỗi cần người xem trong 24 giờ qua (đăng nhập, hết lượt, lỗi code)."))
    if user.is_owner:
        from . import zalo
        app_zalo = zalo.enabled(session) and bool(zalo.owner_chat(session))
        # App tự gửi đi nhờ lượt đồng bộ mỗi giờ nên cho chờ lâu hơn; còn n8n "hộp thư ra" hỏi 10 phút một lần.
        wait = 90 if app_zalo else 30
        stuck = session.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.status == "CHO", OutboxEvent.created_at < now - timedelta(minutes=wait))) or 0
        if stuck and app_zalo:
            out.append(Alert("warn", f"{stuck} tin Zalo trong hộp thư ra chưa gửi được quá {wait} phút: bấm Nhắn thử ở "
                                     "Tài khoản để kiểm tra token bot và mã chat.", "/tai-khoan"))
        elif stuck:
            out.append(Alert("warn", f"{stuck} tin Zalo trong hộp thư ra chưa gửi được: chưa cài Zalo nhắc việc. "
                                     "Vào Tài khoản → Zalo nhắc việc nhập token bot và mã chat của anh.", "/tai-khoan"))
        from . import erp_sync
        from .config import get_settings
        if get_settings().erp_api_key and not get_settings().is_staging:
            at = erp_sync.last_run(session).get("at")
            if not at or datetime.fromisoformat(at) < now - timedelta(hours=ERP_LATE_HOURS):
                out.append(Alert("error", "App quản lý (ERP) chưa đồng bộ được quá "
                                          f"{ERP_LATE_HOURS} giờ: xem workflow n8n \"đồng bộ ERP\"."))
    return out


def cost(session: Session, user: User, clients: list[Client], now: datetime) -> dict:
    """Lượt AI tháng này của các khách mình xem; phí gói phân bổ chỉ hiện cho Chủ."""
    period = ai_gate.period_of(now)
    start, end = ai_gate.month_range(period)
    ids = [c.id for c in clients]
    runs = dict(session.execute(select(AiRun.status, func.count()).where(
        AiRun.client_id.in_(ids), AiRun.created_at >= start, AiRun.created_at < end).group_by(AiRun.status)).all())
    out = {"period": period, "done": runs.get("DONE", 0), "failed": runs.get("FAILED", 0),
           "running": runs.get("RUNNING", 0)}
    if user.is_owner:
        alloc = ai_gate.allocation(session, period)
        out.update(allocated=sum(r["allocated_vnd"] for r in alloc["rows"]),
                   spent=sum(r["spent_vnd"] for r in alloc["rows"]), missing_fee=alloc["missing_fee"])
    return out


def build(session: Session, user: User, now: datetime | None = None) -> Ops:
    now = now or datetime.now(timezone.utc)
    clients = list(session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)))
    out = Ops()
    from . import autopublish_switch, team
    out.auto_stopped = autopublish_switch.stopped(session)
    out.auto_on = any(c.package == "NOI_BO" and c.team_on and team.auto(c)["tu_dang"] for c in clients)
    if not clients:
        return out
    out.campaigns = campaign_cards(session, clients, today_vn())
    out.queue = queue(session, clients, now)
    out.alerts = alerts(session, user, clients, now)
    out.cost = cost(session, user, clients, now)
    from . import analyst
    out.recs = analyst.open_for(session, clients)
    from . import campaign_review
    out.reviews = campaign_review.pending_for(session, clients)
    return out
