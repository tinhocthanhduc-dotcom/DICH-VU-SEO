"""Trung tâm điều hành: trang chủ duy nhất của app (gộp trang "Việc hôm nay" cũ, rà soát màn hình 17/11/2026).

Thứ tự trên trang: dải số tuần → sức khỏe hệ thống → Cần anh quyết (một hàng chờ gom mọi nguồn, mỗi việc một lần)
→ Máy sắp tự đăng / đã tự làm 24 giờ qua → việc khác đang chờ (gửi khách, chờ khách, lên web, ảnh, báo cáo...)
→ trợ lý, chiến dịch, chi phí AI.

Một trang cho anh mở mỗi sáng: thẻ chiến dịch (tiến độ, KPI, lượt AI), MỘT hàng chờ duyệt gom mọi thứ đang chờ anh
(bài nháp, phiếu Đội AI chờ duyệt, kế hoạch chiến dịch, trả lời đánh giá), cảnh báo (máy AI, việc AI nằm chờ, ngân sách,
đồng bộ app quản lý). Chỉ đọc; nút trên thẻ gọi đúng các hàm nghiệp vụ đã có (không có đường tắt mới qua quyền).

Doanh thu chiến dịch chỉ hiện cho tài khoản Chủ. Không hiện giá vốn, số điện thoại, tên khách mua.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from . import ai_gate, campaigns, dashboard, orders, team
from .clients import _visible
from .models import (AiRun, AuditLog, Budget, Campaign, CampaignPlan, Client, ContentItem, ErpOrder, FacebookComment,
                     Lead, OutboxEvent, ReviewReply, SalesOpportunity, TeamTask, User)
from .web_publish import today_vn

QUEUE_LIMIT = 60
LEAD_DAYS = 14        # khách hỏi trạng thái Mới trong 14 ngày gần nhất mới vào hàng chờ (cũ hơn xem ở trang Khách hỏi)
LEAD_LATE_HOURS = 24  # quá 24 giờ chưa báo giá thì thẻ ghi "quá 24 giờ"
AUTO_SOON_HOURS = 24  # việc sẽ tự đăng trong 24 giờ tới: tách khối riêng để anh Hoãn kịp
QUICK_MIN_SEO = 50    # bài web dưới mức này không có nút duyệt nhanh ở Điều hành (mở bài sửa, hoặc duyệt ở trang bài)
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
    kind: str            # BAI / PHIEU / KE_HOACH / NHAP_CD / DANH_GIA / BINH_LUAN / KHACH_HOI / CO_HOI
    id: int
    client: Client
    title: str
    preview: str
    url: str
    since: datetime | None
    task: TeamTask | None = None
    auto_due: datetime | None = None   # phiếu sẽ tự đăng lúc này nếu anh không làm gì
    never_auto: str = ""
    never_quote: str = ""              # đúng câu trong bài dính luật giá / bảo hành / thông số (bộ luật an toàn)
    need_owner: str = ""               # có chữ: Người duyệt không duyệt được, phải chờ Chủ (lý do)
    why: str = ""                      # vì sao cần anh (hỏi giá, khiếu nại, quá 24 giờ...)
    seo: int | None = None             # điểm SEO dự kiến của bài web nháp
    planned: date | None = None        # ngày đăng trong lịch
    late: bool = False                 # quá hạn (quá ngày đăng, khách hỏi quá 24 giờ)
    not_auto: str = ""                 # bài chưa tự đăng vì sao (chưa có ảnh, chưa đạt soát chéo...)
    text: str = ""                     # bài Google: nội dung đầy đủ để chép
    link: str = ""                     # bài Google: link cho nút "Tìm hiểu thêm"
    gbp_ready: bool = False            # bài Google: khách đã kết nối Google Business, đăng được qua API (15/12/2026)
    hen: str = ""                      # bài Google: chưa tới ngày thì giờ sẽ tự đăng nếu duyệt bây giờ (24/12/2026)
    capped: int = 0                    # đến hạn nhưng ngày đó đã đủ trần loại việc này (số bài/ngày): chờ lượt sau

    one: bool = False                  # việc ONE giao (nhãn "ONE giao" trên thẻ, 29/12/2026)

    @property
    def quick_ok(self) -> bool:
        """Được bấm duyệt nhanh ngay trên thẻ (bài web điểm SEO quá thấp thì phải mở bài)."""
        return self.seo is None or self.seo >= QUICK_MIN_SEO

    @property
    def anchor(self) -> str:
        return f"q-{self.kind.lower()}-{self.id}"


@dataclass
class Done:
    at: datetime
    text: str
    url: str = ""


@dataclass
class Stats:
    queue: int = 0
    leads_7d: int = 0
    orders_7d: int = 0
    posted_week: int = 0
    target_week: int = 0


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
    auto_soon: list[QueueCard] = field(default_factory=list)  # sẽ tự đăng trong 24 giờ nếu anh không duyệt / hoãn
    auto_done: list[Done] = field(default_factory=list)       # máy đã tự làm trong 24 giờ qua
    today: dashboard.Today | None = None           # các việc khác đang chờ (gửi khách, chờ khách, lên web...)
    stats: Stats = field(default_factory=Stats)
    machines: list = field(default_factory=list)

    @property
    def decide_count(self) -> int:
        return len(self.queue) + len(self.auto_soon)


# ---------- Một hàng chờ, xếp theo rủi ro (Marketing 2.0 Đợt 1, anh chốt 29/12/2026) ----------
# Ba làn: việc duyệt nhanh được (một nút duyệt cả làn), việc chỉ Chủ quyết (giá, bảo hành, thông số, kế hoạch, 301),
# việc phải mở ra xem (điểm SEO thấp, khách hỏi, bình luận, bài Google...).
BULK_MAX = 20   # một lần bấm "Duyệt cả nhóm" duyệt tối đa 20 bài; còn lại bấm lần nữa
LANES = [("nhanh", "Duyệt nhanh được", "Bài không có giá, bảo hành, thông số và đạt điểm SEO. Đọc lướt rồi duyệt từng bài, hoặc duyệt cả nhóm."),
         ("chu", "Chỉ Chủ quyết", "Có giá, bảo hành, thông số sản phẩm, kế hoạch chiến dịch hoặc chuyển hướng 301: máy không tự đăng."),
         ("xem", "Cần mở ra xem", "Điểm SEO thấp, khách hỏi, bình luận, bài Google, đề xuất: mỗi việc cần anh xem rồi mới quyết được.")]


@dataclass
class Lane:
    key: str
    title: str
    hint: str
    cards: list = field(default_factory=list)


def lane_of(q: "QueueCard") -> str:
    if q.need_owner:
        return "chu"
    if q.kind == "BAI" and q.quick_ok:
        return "nhanh"
    return "xem"


def lanes(cards: list) -> list[Lane]:
    """Chia hàng "Cần anh quyết" thành ba làn theo rủi ro, giữ thứ tự trong từng làn. Làn trống thì bỏ."""
    out = [Lane(k, t, h) for k, t, h in LANES]
    by = {ln.key: ln for ln in out}
    for q in cards:
        by[lane_of(q)].cards.append(q)
    return [ln for ln in out if ln.cards]


def bulk_approve(session: Session, user: User, now: datetime | None = None) -> str:
    """Nút "Duyệt cả nhóm" của làn Duyệt nhanh được: duyệt từng bài bằng đúng hàm của nút Duyệt trên thẻ (cùng kiểm
    quyền, điểm SEO, trạng thái). Bài nào lỗi thì bỏ qua bài đó và ghi lại; không đụng làn Chỉ Chủ quyết."""
    from . import audit
    from .errors import BusinessError
    if not user.can_review:
        raise BusinessError("FORBIDDEN", "Duyệt là bước của Người duyệt hoặc Chủ.", status=403)
    now = now or datetime.now(timezone.utc)
    clients = list(session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)))
    if not clients:
        raise BusinessError("EMPTY", "Không có bài nào trong nhóm duyệt nhanh.")
    team.refresh(session, [c.id for c in clients])
    done = {c.id: team._done_today(session, c.id, now) for c in clients}
    waiting, _ = split_auto(queue(session, clients, now, user), now, done)
    ids = [q.id for q in waiting if lane_of(q) == "nhanh"]
    if not ids:
        raise BusinessError("EMPTY", "Không có bài nào trong nhóm duyệt nhanh.")
    ok, failed = [], []
    for item_id in ids[:BULK_MAX]:
        try:
            quick_approve_post(session, user, item_id)
            ok.append(item_id)
        except BusinessError as e:
            session.rollback()
            failed.append((item_id, e.message))
    audit.log(session, user.id, "ops.bulk_approve", None, da_duyet=ok, loi=[i for i, _ in failed])
    session.commit()
    msg = f"Đã duyệt {len(ok)} bài."
    if failed:
        why = "; ".join(f"bài {i}: {m}" for i, m in failed[:3])
        msg += f" {len(failed)} bài chưa duyệt được, vẫn nằm trong hàng chờ ({why}{'; ...' if len(failed) > 3 else ''})"
    if len(ids) > BULK_MAX:
        msg += f" Còn {len(ids) - BULK_MAX} bài, bấm lần nữa để duyệt tiếp."
    return msg


# 29/12/2026: duyệt cả nhóm đăng lần lượt từng bài lên web / Facebook, mỗi bài 30–50 giây. Chạy ngay trong lượt bấm thì cả
# app đứng vài phút và Cloudflare báo 524. Nên nút chỉ khởi động một luồng nền rồi trả trang ngay; kết quả ghi vào
# sync_state và hiện ở đầu trang Điều hành.
BULK_BUSY_MINUTES = 20     # lượt đang chạy quá chừng này coi như đã đứt (app khởi động lại giữa chừng), cho bấm lại
BULK_SHOW_MINUTES = 60     # kết quả lượt gần nhất hiện trên trang chừng này phút


def _bulk_key(user_id: int) -> str:
    return f"bulk_approve:{user_id}"


def bulk_state(session: Session, user: User, now: datetime | None = None) -> dict:
    """Lượt "Duyệt cả nhóm" gần nhất của người này: {"chay": bool, "luc": datetime, "tin": str} hoặc {} nếu không có gì để hiện."""
    from .models import SyncState
    st = session.get(SyncState, _bulk_key(user.id))
    v = dict(st.value or {}) if st else {}
    if not v.get("at"):
        return {}
    now = now or datetime.now(timezone.utc)
    at = datetime.fromisoformat(v["at"])
    age = (now - at).total_seconds() / 60
    if v.get("chay"):
        if age > BULK_BUSY_MINUTES:
            return {"chay": False, "luc": at, "tin": "Lượt duyệt cả nhóm trước bị đứt giữa chừng. Xem hàng chờ còn bài nào thì bấm lại."}
        return {"chay": True, "luc": at, "tin": ""}
    return {"chay": False, "luc": at, "tin": str(v.get("tin") or "")} if age <= BULK_SHOW_MINUTES else {}


def _bulk_save(session: Session, user_id: int, value: dict) -> None:
    from .models import SyncState
    st = session.get(SyncState, _bulk_key(user_id))
    if st is None:
        session.add(SyncState(key=_bulk_key(user_id), value=value))
    else:
        st.value = value
    session.commit()


def bulk_start(session: Session, user: User, now: datetime | None = None) -> None:
    """Kiểm quyền và ghi "đang chạy" trước khi luồng nền bắt đầu. Đang có lượt chạy thì từ chối (bấm hai lần)."""
    from .errors import BusinessError
    if not user.can_review:
        raise BusinessError("FORBIDDEN", "Duyệt là bước của Người duyệt hoặc Chủ.", status=403)
    now = now or datetime.now(timezone.utc)
    if bulk_state(session, user, now).get("chay"):
        raise BusinessError("BUSY", "Lượt duyệt cả nhóm trước vẫn đang chạy. Chờ vài phút rồi tải lại trang.")
    _bulk_save(session, user.id, {"at": now.isoformat(), "chay": True})


def bulk_run(user_id: int) -> None:
    """Thân luồng nền: tự mở phiên database riêng, duyệt cả nhóm, ghi kết quả. Không để lỗi nào làm mất trạng thái."""
    from .db import new_session
    from .errors import BusinessError
    with new_session() as session:
        try:
            msg = bulk_approve(session, session.get(User, user_id))
        except BusinessError as e:
            session.rollback()
            msg = e.message
        except Exception as e:  # noqa: BLE001
            session.rollback()
            msg = f"Lượt duyệt cả nhóm dừng vì lỗi ({type(e).__name__}). Bài đã duyệt thì vẫn giữ; xem hàng chờ rồi bấm lại."
        _bulk_save(session, user_id, {"at": datetime.now(timezone.utc).isoformat(), "chay": False, "tin": msg})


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


def _bai_card(session: Session, i: ContentItem, client: Client, t: TeamTask | None, today: date) -> QueueCard:
    from .autopublish_policy import never_quote, never_reason
    from .seo_score import score_draft
    due = team.due_at(session, t, client) if t is not None and team.auto(client)["tu_dang"] else None
    scored = score_draft(i)
    stop = "" if due is not None else team.why_not_auto(session, t, client, i)
    return QueueCard("BAI", i.id, client, i.title, _preview(i.meta_description or i.body), f"/bai/{i.id}",
                     i.updated_at, task=t, auto_due=due, never_auto=never_reason(session, f"content:{i.id}"),
                     never_quote=never_quote(session, f"content:{i.id}"), seo=scored[0] if scored else None, planned=i.planned_date,
                     late=bool(i.planned_date and i.planned_date < today), not_auto=stop, one=bool(i.one_plan_id))


AHEAD_DAYS = 7           # bài Zalo OA / Google ONE giao cho cả tháng: chỉ hiện bài đăng trong 7 ngày tới để duyệt dần
GOOGLE_FRESH_DAYS = 14   # bài Google cũ hơn (soạn trước khi anh tắt 09/12) không hiện lại


def google_cards(session: Session, ids: list[int], by_id: dict, today: date,
                 limit: int = QUEUE_LIMIT, tasks: dict[int, TeamTask] | None = None) -> list[QueueCard]:
    """Bài Google Business máy đã viết xong, chờ người chép lên Google Maps rồi bấm Đã đăng (anh bật lại 11/12/2026).
    Kênh Google đã bật tự đăng thì thẻ ghi giờ máy tự duyệt và có nút Hoãn như bài khác."""
    since = today - timedelta(days=GOOGLE_FRESH_DAYS)
    rows = session.scalars(select(ContentItem).where(
        ContentItem.client_id.in_(ids), ContentItem.channel == "GOOGLE", ContentItem.status.in_(("DRAFT", "APPROVED")),
        ContentItem.ai_status.is_(None), ContentItem.body != "",
        func.coalesce(ContentItem.planned_date, func.date(ContentItem.created_at)) >= since,
        _soon(today, _daily(session, ids)))
        .order_by(ContentItem.planned_date.nulls_last(), ContentItem.id).limit(limit)).all()
    from . import google_posts
    from .google_business import ready
    # Bài đã duyệt, app tự đăng đúng ngày: không còn là việc chờ người.
    rows = [i for i in rows if i.status == "DRAFT" or not google_posts.waiting(session, i)]
    linked = {cid: ready(session, cid) is not None for cid in {i.client_id for i in rows}}
    states = {i.id: google_posts.state(session, i) for i in rows}
    cards = [QueueCard("GOOGLE", i.id, by_id[i.client_id], i.title, "", f"/bai/{i.id}", i.updated_at,
                      planned=i.planned_date, late=bool(i.planned_date and i.planned_date < today),
                      text=i.body.strip(), link=i.target_url or "", gbp_ready=linked[i.client_id],
                      hen=states[i.id]["hen"], why=_google_error(states[i.id]), one=bool(i.one_plan_id))
             for i in rows]
    from .autopublish_policy import never_quote, never_reason
    on = {cid: team.auto(by_id[cid]) for cid in linked}
    for q, i in zip(cards, rows):
        if i.status != "DRAFT" or not (on[i.client_id]["tu_dang"] and on[i.client_id]["tu_dang_google"]):
            continue
        q.task = (tasks or {}).get(i.id)
        q.auto_due = team.due_at(session, q.task, q.client) if q.task is not None else None
        q.never_auto = never_reason(session, f"content:{i.id}")
        q.never_quote = never_quote(session, f"content:{i.id}")
        q.not_auto = "" if q.auto_due is not None else team.why_not_auto(session, q.task, q.client, i)
    return cards


def _google_error(st: dict) -> str:
    err = st["loi"].removeprefix("CHUA_RO:").strip()
    return f"Tự đăng chưa được: {err}"[:300] if err else ""


def _daily(session: Session, client_ids: list[int]) -> set[int]:
    from . import daily_posts
    return set().union(*(daily_posts.item_ids(session, cid) for cid in client_ids))


def _soon(today: date, daily: set[int]):
    """Bài ONE giao và bài hằng ngày cho ngày còn xa hơn AHEAD_DAYS thì chưa hiện (cả loạt một lúc sẽ ngập hàng chờ)."""
    return or_(and_(ContentItem.one_plan_id.is_(None), ContentItem.id.not_in(daily)), ContentItem.planned_date.is_(None),
               ContentItem.planned_date <= today + timedelta(days=AHEAD_DAYS))


def _cd_due(session: Session, c: Campaign) -> datetime | None:
    from . import auto_campaigns
    st = auto_campaigns.auto_run_state(session, c)
    return st.get("run_at") if st["state"] == "HEN" else None


def queue(session: Session, clients: list[Client], now: datetime, user: User | None = None,
          limit: int = QUEUE_LIMIT) -> list[QueueCard]:
    """Mọi việc đang chờ một quyết định của người: mỗi việc đúng một thẻ."""
    from .autopublish_policy import never_quote, never_reason
    from . import auto_campaigns, sales_opps
    from .facebook_comments import KINDS as FB_KINDS
    today = today_vn()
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
                             task=t, auto_due=due, never_auto=never_reason(session, t.ref),
                             not_auto=team.why_not_auto(session, t, client) if t.kind == "CHUYEN_301" and due is None
                             else ""))
    daily = _daily(session, ids)
    # Bài Google Business: thẻ riêng "đăng tay" (chép + Đã đăng lên Google), không nằm trong hàng duyệt bài thường.
    drafts = session.scalars(select(ContentItem).where(ContentItem.client_id.in_(ids), ContentItem.status == "DRAFT",
                                                       ContentItem.ai_status.is_(None), ContentItem.body != "",
                                                       ContentItem.channel != "GOOGLE",
                                                       or_(ContentItem.channel != "ZALO", _soon(today, daily)))
                             .order_by(ContentItem.updated_at).limit(limit)).all()
    for i in drafts:
        out.append(_bai_card(session, i, by_id[i.client_id], task_of_content.pop(i.id, None), today))
    out += google_cards(session, ids, by_id, today, limit, task_of_content)
    for cid, t in task_of_content.items():  # phiếu gắn bài không còn là nháp (vd. đã duyệt ở trang khác): vẫn hiện
        it = session.get(ContentItem, cid)
        if it is not None and (it.channel == "GOOGLE" or (cid in daily and it.status == "DRAFT" and it.planned_date
                                                          and it.planned_date > today + timedelta(days=AHEAD_DAYS))):
            continue
        client = by_id[t.client_id]
        out.append(QueueCard("PHIEU", t.id, client, t.title, _preview(t.reason or t.note), team.link(t), t.ready_at,
                             task=t, never_auto=never_reason(session, t.ref), never_quote=never_quote(session, t.ref)))
    for q in out:
        q.one = q.one or (q.task is not None and team.from_one(q.task))
        q.need_owner = q.never_auto or ("chuyển hướng 301" if q.task is not None and q.task.kind == "CHUYEN_301"
                                         and q.auto_due is None else "")
    for c in session.scalars(select(Campaign).where(Campaign.client_id.in_(ids), Campaign.status.in_(("NHAP", "DANG_CHAY")))):
        if (c.auto or {}).get("one_cancelled"):  # ONE đã hủy yêu cầu: không còn gì để duyệt
            continue
        p = campaigns.latest_plan(session, c)
        if p is not None and p.status == "NHAP":
            msg = (p.plan or {}).get("message", "")
            if auto_campaigns.is_auto(c) and c.status == "NHAP":
                post = auto_campaigns.parts(session, c)["post"]
                out.append(QueueCard("NHAP_CD", c.id, by_id[c.client_id], f"Nháp chiến dịch {c.code} · {c.name}",
                                     _preview(msg), f"/chien-dich/{c.id}", c.created_at,
                                     need_owner="kế hoạch và ngân sách chiến dịch",
                                     why=f"Tự tạo từ Cơ hội bán. Bài Facebook: {post.lower()}.",
                                     auto_due=_cd_due(session, c)))
            else:
                out.append(QueueCard("KE_HOACH", c.id, by_id[c.client_id], f"Kế hoạch {c.code} · {c.name}",
                                     _preview(msg), f"/chien-dich/{c.id}", p.created_at,
                                     need_owner="kế hoạch và ngân sách chiến dịch",
                                     one=bool((c.auto or {}).get("one_brief"))))
    for r in session.scalars(select(ReviewReply).where(ReviewReply.client_id.in_(ids), ReviewReply.status == "CHO_DUYET")
                             .order_by(ReviewReply.id).limit(limit)):
        out.append(QueueCard("DANH_GIA", r.id, by_id[r.client_id], f"Trả lời đánh giá {r.stars} sao",
                             _preview(r.reply), f"/khach-hang/{r.client_id}/danh-gia", r.ai_changed_at))
    # Bình luận Facebook máy không tự trả lời (hỏi giá, khiếu nại, quá giới hạn / đã tắt tự trả lời).
    for r in session.scalars(select(FacebookComment).where(FacebookComment.client_id.in_(ids),
                                                          FacebookComment.status.in_(("CHO_ANH", "CHO_DUYET")))
                             .order_by(FacebookComment.id).limit(limit)):
        kind = FB_KINDS.get(r.kind, "") if r.kind else ""
        why = (f"{kind}: máy không tự trả lời" if r.status == "CHO_ANH" and kind
               else r.reason or ("Máy đã soạn, chờ anh bấm Gửi" if r.reply else "Chờ người trả lời"))
        out.append(QueueCard("BINH_LUAN", r.id, by_id[r.client_id], "Bình luận Facebook" + (f" · {kind}" if kind else ""),
                             _preview(r.message), f"/khach-hang/{r.client_id}/facebook#bl-{r.id}",
                             r.commented_at or r.created_at, why=why, late=r.status == "CHO_ANH"))
    # Khách hỏi chưa báo giá: việc ra tiền, để lâu là mất khách.
    since = now - timedelta(days=LEAD_DAYS)
    for ld in session.scalars(select(Lead).where(Lead.client_id.in_(ids), Lead.status == "MOI", Lead.at >= since)
                              .order_by(Lead.at).limit(limit)):
        late = ld.at < now - timedelta(hours=LEAD_LATE_HOURS)
        out.append(QueueCard("KHACH_HOI", ld.id, by_id[ld.client_id], f"Khách hỏi {ld.code}", _preview(ld.need),
                             f"/khach-hang/{ld.client_id}/khach-hoi", ld.at,
                             why="Chưa báo giá" + (", quá 24 giờ" if late else ""), late=late))
    # Đề xuất Cơ hội bán còn mới (đề xuất Biên tốt chỉ Chủ thấy).
    for o in session.scalars(select(SalesOpportunity).where(SalesOpportunity.client_id.in_(ids),
                                                           SalesOpportunity.status == "MOI")
                             .order_by(SalesOpportunity.score.desc()).limit(limit)):
        if user is not None and not sales_opps.visible(user, o):
            continue
        out.append(QueueCard("CO_HOI", o.id, by_id[o.client_id], o.title or "Cơ hội bán", _preview(o.reason),
                             f"/khach-hang/{o.client_id}/co-hoi-ban", o.found_at,
                             why="Đề xuất Cơ hội bán: Tạo chiến dịch nháp, Bỏ qua hoặc Đã làm"))
    far = datetime.max.replace(tzinfo=timezone.utc)
    # Việc sắp tự đăng lên trước (anh cần biết để Hoãn), rồi việc quá hạn, rồi việc chờ lâu nhất.
    out.sort(key=lambda q: (q.auto_due or far, not q.late, q.since or far))
    return out[:limit]


def split_auto(cards: list[QueueCard], now: datetime,
               done_today: dict[int, dict[str, int]] | None = None) -> tuple[list[QueueCard], list[QueueCard]]:
    """(việc chờ anh, việc sẽ tự đăng trong 24 giờ tới nếu anh không làm gì). Tính cả trần mỗi ngày theo loại việc
    (team.DAILY_CAP, ngày giờ VN): việc đến hạn mà ngày đó đã đủ trần thì nằm lại hàng chờ, ghi "chờ lượt"."""
    from zoneinfo import ZoneInfo
    vn = ZoneInfo("Asia/Ho_Chi_Minh")
    today = now.astimezone(vn).date()
    used: dict[tuple[int, date], dict[str, int]] = {}
    soon = []
    for q in sorted((q for q in cards if q.auto_due is not None and not (q.task and q.task.hold)
                     and q.auto_due <= now + timedelta(hours=AUTO_SOON_HOURS)), key=lambda q: q.auto_due):
        kind = "GOOGLE" if q.kind == "GOOGLE" else q.task.kind if q.task is not None else ""
        cap = None if q.task is not None and team.from_one(q.task) else team.DAILY_CAP.get(kind)  # ONE giao: không trần
        if cap:
            day = max(q.auto_due, now).astimezone(vn).date()
            n = used.setdefault((q.client.id, day), dict((done_today or {}).get(q.client.id, {})) if day == today else {})
            if n.get(kind, 0) >= cap:
                q.capped = cap
                continue
            n[kind] = n.get(kind, 0) + 1
        soon.append(q)
    keep = {id(q) for q in soon}
    return [q for q in cards if id(q) not in keep], soon


AUTO_ACTIONS = {"team.autopublish": "Tự đăng", "auto_campaigns.draft": "Tự tạo nháp chiến dịch",
                "auto_campaigns.auto_run": "Tự chạy chiến dịch"}


def auto_done(session: Session, clients: list[Client], now: datetime) -> list[Done]:
    """Máy đã tự làm trong 24 giờ qua: tự đăng, tự tạo nháp chiến dịch, tự trả lời bình luận Facebook."""
    ids = [c.id for c in clients]
    since = now - timedelta(hours=24)
    out: list[Done] = []
    for a in session.scalars(select(AuditLog).where(AuditLog.client_id.in_(ids), AuditLog.at >= since,
                                                    AuditLog.action.in_(tuple(AUTO_ACTIONS)))
                             .order_by(AuditLog.at.desc()).limit(30)):
        d = a.detail or {}
        if a.action == "team.autopublish":
            t = session.get(TeamTask, d.get("task_id") or 0)
            out.append(Done(a.at, f"Tự đăng: {t.title if t else d.get('ref', '')}",
                            f"/doi-ai?khach={a.client_id}" if t else ""))
        else:
            c = session.get(Campaign, d.get("campaign_id") or 0)
            out.append(Done(a.at, f"{AUTO_ACTIONS[a.action]}: {c.code + ' · ' + c.name if c else ''}",
                            f"/chien-dich/{c.id}" if c else ""))
    n = session.scalar(select(func.count()).select_from(FacebookComment).where(
        FacebookComment.client_id.in_(ids), FacebookComment.status == "DA_TRA_LOI",
        FacebookComment.replied_by == "Máy tự trả lời", FacebookComment.replied_at >= since)) or 0
    if n:
        cid = session.scalar(select(FacebookComment.client_id).where(
            FacebookComment.client_id.in_(ids), FacebookComment.replied_by == "Máy tự trả lời",
            FacebookComment.replied_at >= since).limit(1))
        out.append(Done(now, f"Tự trả lời {n} bình luận Facebook câu thường", f"/khach-hang/{cid}/facebook"))
    out.sort(key=lambda d: d.at, reverse=True)
    return out


def stats(session: Session, clients: list[Client], now: datetime) -> Stats:
    ids = [c.id for c in clients]
    today = today_vn()
    monday = today - timedelta(days=today.weekday())
    week_ago = now - timedelta(days=7)
    out = Stats()
    out.leads_7d = session.scalar(select(func.count()).select_from(Lead).where(
        Lead.client_id.in_(ids), Lead.at >= week_ago)) or 0
    out.orders_7d = session.scalar(select(func.count()).select_from(ErpOrder).where(
        ErpOrder.client_id.in_(ids), ErpOrder.kind == "DON", ErpOrder.status.in_(("XAC_NHAN", "HOAN")),
        ErpOrder.order_date >= today - timedelta(days=7))) or 0
    out.posted_week = session.scalar(select(func.count()).select_from(ContentItem).where(
        ContentItem.client_id.in_(ids), ContentItem.channel == "WEB", ContentItem.status == "PUBLISHED",
        ContentItem.planned_date >= monday, ContentItem.planned_date <= monday + timedelta(days=6))) or 0
    out.target_week = sum(c.weekly_posts or 0 for c in clients if c.status == "ACTIVE")
    return out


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
    from . import publish_flow
    for r in publish_flow.failing(session):
        out.append(Alert("error", f"Lượt đăng \"{r.label}\" lỗi {r.fails} lượt liên tiếp ({r.error}): kênh này đang không "
                                  "tự đăng được. Xem trang Sức khỏe.",
                         "/suc-khoe" if user.is_owner else ""))
    from . import scheduler
    for r in scheduler.late(session, now):
        why = f"lỗi {r.error}" if (r.at and not r.ok and not r.late) else "quá giờ mà chưa chạy"
        out.append(Alert("error", f"Lượt định kỳ \"{r.job.label}\" {why}. Xem trang Sức khỏe.",
                         "/suc-khoe" if user.is_owner else ""))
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


def build(session: Session, user: User, now: datetime | None = None, base_url: str = "") -> Ops:
    now = now or datetime.now(timezone.utc)
    clients = list(session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)))
    out = Ops()
    from . import autopublish_switch, team
    out.auto_stopped = autopublish_switch.stopped(session)
    out.auto_on = any(c.package == "NOI_BO" and c.team_on and team.auto(c)["tu_dang"] for c in clients)
    if not clients:
        return out
    # Phiếu đi theo bài / ảnh thật: bài đã duyệt hoặc hẹn đăng ở trang khác thì phiếu xong, không còn "Cần anh quyết".
    team.refresh(session, [c.id for c in clients])
    out.campaigns = campaign_cards(session, clients, today_vn())
    done = {c.id: team._done_today(session, c.id, now) for c in clients}
    out.queue, out.auto_soon = split_auto(queue(session, clients, now, user), now, done)
    out.auto_done = auto_done(session, clients, now)
    out.today = dashboard.build(session, user, base_url, now=now)
    in_queue = {q.id for q in out.queue + out.auto_soon if q.kind == "BAI"}
    # Bài đã có thẻ ở hàng chờ thì không nhắc lại ở "quá ngày" / "sắp tới ngày" (thẻ đã ghi ngày đăng).
    out.today.overdue = [i for i in out.today.overdue if i.id not in in_queue]
    out.today.soon = [i for i in out.today.soon if i.id not in in_queue]
    out.machines = out.today.machines
    out.alerts = alerts(session, user, clients, now)
    t = out.today
    for i in t.ai_failed:
        out.alerts.append(Alert("warn", f"Máy viết lỗi: {i.title} ({i.client.code}). {i.ai_error or ''}".strip(),
                                f"/bai/{i.id}"))
    for j in t.image_failed:
        out.alerts.append(Alert("warn", f"Máy vẽ lỗi: {j.headline}. {j.error or ''}".strip(),
                                f"/bai/{j.content_id}" if j.content_id else f"/xuong-anh/{j.project_id}"))
    out.stats = stats(session, clients, now)
    out.stats.queue = out.decide_count
    out.cost = cost(session, user, clients, now)
    from . import analyst
    out.recs = analyst.open_for(session, clients)
    from . import campaign_review
    out.reviews = campaign_review.pending_for(session, clients)
    return out


def _quick_check(session: Session, user, item_id: int):
    """Kiểm nhanh trước khi duyệt (quyền xem bài, điểm SEO). Trả bài; không đăng gì."""
    from . import content
    from .errors import BusinessError
    from .seo_score import score_draft
    item = content.get_item(session, user, item_id)
    scored = score_draft(item)
    if scored and scored[0] < QUICK_MIN_SEO:
        raise BusinessError("LOW_SEO", f"\"{item.title}\" mới {scored[0]}/100 điểm SEO: mở bài sửa trước "
                            "(hoặc duyệt ở trang bài nếu anh vẫn muốn đăng).")
    return item


# 29/12/2026 (anh Tuấn: "chuyển qua chạy nền"): nút Duyệt trên thẻ cũng đăng ngay lên web / Facebook, 30–50 giây một bài.
# Giờ nút kiểm nhanh rồi giao phần duyệt + đăng cho luồng nền; trang trả về ngay, kết quả hiện ở đầu trang Điều hành.
ONE_BUSY_MINUTES = 10      # một bài "đang đăng" quá chừng này coi như đứt, cho bấm lại
ONE_SHOW_MINUTES = 30      # kết quả hiện trên trang chừng này phút


def _one_key(user_id: int, item_id: int | str) -> str:
    return f"bg_approve:{user_id}:{item_id}"


def _one_save(session: Session, user_id: int, item_id: int, value: dict) -> None:
    from .models import SyncState
    st = session.get(SyncState, _one_key(user_id, item_id))
    if st is None:
        session.add(SyncState(key=_one_key(user_id, item_id), value=value))
    else:
        st.value = value
    session.commit()


def approve_states(session: Session, user: User, now: datetime | None = None) -> list[dict]:
    """Các bài người này vừa bấm Duyệt: đang đăng ở nền hoặc vừa xong. Mới nhất trước."""
    from .models import SyncState
    now = now or datetime.now(timezone.utc)
    out = []
    for st in session.scalars(select(SyncState).where(SyncState.key.like(_one_key(user.id, "%")))):
        v = st.value or {}
        if not v.get("at"):
            continue
        at = datetime.fromisoformat(v["at"])
        age = (now - at).total_seconds() / 60
        row = {"id": int(st.key.rsplit(":", 1)[1]), "ten": str(v.get("ten") or ""), "luc": at, "chay": bool(v.get("chay")),
               "ok": bool(v.get("ok", True)), "tin": str(v.get("tin") or "")}
        if row["chay"] and age > ONE_BUSY_MINUTES:
            row.update(chay=False, ok=False, tin="Lượt đăng bị đứt giữa chừng. Mở bài xem đã lên chưa rồi bấm Duyệt lại.")
        if row["chay"] or age <= ONE_SHOW_MINUTES:
            out.append(row)
    return sorted(out, key=lambda r: r["luc"], reverse=True)


def approve_start(session: Session, user: User, item_id: int, now: datetime | None = None) -> str:
    """Kiểm nhanh (sai thì báo ngay trên trang) rồi ghi "đang đăng". Trả tên bài. Bấm hai lần cùng một bài thì từ chối."""
    from .errors import BusinessError
    now = now or datetime.now(timezone.utc)
    item = _quick_check(session, user, item_id)
    if any(r["id"] == item_id and r["chay"] for r in approve_states(session, user, now)):
        raise BusinessError("BUSY", f"\"{item.title}\" đang được duyệt và đăng ở nền. Chờ một phút rồi tải lại trang.")
    _one_save(session, user.id, item_id, {"at": now.isoformat(), "chay": True, "ten": item.title[:120]})
    return item.title


def approve_run(user_id: int, item_id: int) -> None:
    """Thân luồng nền của nút Duyệt: phiên database riêng, duyệt + đăng bằng đúng hàm cũ, ghi kết quả."""
    from .db import new_session
    from .errors import BusinessError
    from .models import SyncState
    with new_session() as session:
        st = session.get(SyncState, _one_key(user_id, item_id))
        ten = str((st.value or {}).get("ten") or "") if st else ""
        ok = True
        try:
            msg = quick_approve_post(session, session.get(User, user_id), item_id)
        except BusinessError as e:
            session.rollback()
            ok, msg = False, e.message
        except Exception as e:  # noqa: BLE001
            session.rollback()
            ok, msg = False, f"Dừng vì lỗi ({type(e).__name__}). Mở bài xem đã lên chưa rồi bấm Duyệt lại."
        _one_save(session, user_id, item_id, {"at": datetime.now(timezone.utc).isoformat(), "chay": False, "ok": ok,
                                               "ten": ten, "tin": msg})


def quick_approve_post(session: Session, user, item_id: int) -> str:
    """Nút "Duyệt" nhanh của bài nháp trên thẻ hàng chờ (Điều hành, Dọn 15 phút) và nút "Duyệt ngay trên ONE"
    (ADR-0009 chỗ 7): cùng kiểm tra. Bài điểm SEO dưới QUICK_MIN_SEO phải mở bài sửa trước."""
    from . import content
    item = _quick_check(session, user, item_id)
    if item.client.package == "NOI_BO":
        content.approve_and_publish(session, user, item_id, manual=True)
        return f"Đã duyệt và đăng \"{item.title}\"."
    content.team_approve(session, user, item_id, manual=True)
    return f"Nhóm đã duyệt \"{item.title}\", chờ gửi khách."
