"""Trợ lý phân tích (Analyst, backlog B23, SAD 6): đề xuất tuần.

Sáng Thứ 2 (cùng n8n lập lịch) hoặc bấm "Chạy ngay": so tuần vừa qua (Thứ 2 → Chủ nhật) với trung bình 4 tuần trước đó,
bằng luật cố định trên số đã có trong app, không gọi máy AI, không tốn tiền. Tối đa MAX_SHOWN đề xuất, mỗi đề xuất có
lý do bằng số và một hướng làm:

  KE_HOACH  nhờ Giám đốc AI soạn bản kế hoạch NHÁP mới cho chiến dịch, có kèm lý do; anh vẫn duyệt như mọi bản.
  MO        mở trang liên quan để tự làm (duyệt bài, cập nhật khách hỏi, ghi số đánh giá...), xong bấm Đã làm.

Trợ lý KHÔNG tự đổi kế hoạch, không đăng, không gửi tin (PRD M5 nguyên tắc 4). Số dùng ở đây không có SĐT, tên khách,
giá vốn. Doanh thu / lãi không đưa vào lý do (lý do hiện cho mọi thành viên của khách).

Các luật:
  KENH_IM         4 tuần đăng ≥ KENH_IM_POSTS bài một kênh mà 3 tuần liền 0 khách hỏi từ kênh đó, trong khi kênh khác có.
  KENH_TOT        tuần qua kênh ra ≥ 3 khách hỏi và gấp đôi trung bình 4 tuần trước: nên làm thêm.
  KHACH_HOI_GIAM  tổng khách hỏi tuần qua ≤ một nửa trung bình (trung bình ≥ 4).
  CD_CHAM         chiến dịch đang chạy đã qua ≥ 40% thời gian mà chỉ tiêu (khách hỏi / đơn) đạt chưa tới nửa phần
                  đáng lẽ phải có; không có chỉ tiêu thì: chạy ≥ 14 ngày mà 0 khách hỏi, 0 đơn.
  CHO_DUYET       ≥ 3 việc chờ duyệt, việc cũ nhất ≥ 3 ngày (chưa duyệt thì không lên được).
  KHACH_HOI_TREO  ≥ 3 khách hỏi còn "Mới" quá 7 ngày: chưa ghi báo giá / đã mua thì không tính được đơn cho chiến dịch.
  DANH_GIA        chưa ghi số đánh giá Google quá 14 ngày, hoặc 28 ngày số đánh giá không tăng.
  TOI_UU          ≥ 3 gợi ý tối ưu từ Search Console để quá 14 ngày chưa làm.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .models import (COUNTED_STATUSES, LEAD_CHANNELS, Attribution, Campaign, CampaignPlan, Client, ContentItem,
                     ErpOrder, Lead, Publication, Recommendation, ReviewSnapshot, SeoOpportunity, SyncState, TeamTask,
                     User)
from .web_publish import today_vn

_VN = timezone(timedelta(hours=7))
MAX_SHOWN = 5
BASE_WEEKS = 4            # trung bình so sánh: 4 tuần trước tuần vừa qua
KENH_IM_POSTS = 4         # 4 tuần đăng ít nhất chừng này bài một kênh mới xét "không ra khách"
QUIET_WEEKS = 3
SKIP_DAYS = 28            # Bỏ qua: ẩn 4 tuần
DONE_DAYS = 28            # Đã làm / Đã nhờ soạn: ẩn 4 tuần
CD_MIN_SHARE = 0.4        # chiến dịch đã qua chừng này thời gian mới xét chậm chỉ tiêu
CD_NO_KPI_DAYS = 14
WAIT_DAYS = 3             # việc chờ duyệt cũ hơn chừng này ngày
WAIT_MIN = 3
LEAD_STALE_DAYS = 7
REVIEW_LATE_DAYS = 14
REVIEW_FLAT_DAYS = 28
OPT_LATE_DAYS = 14
# Kênh lượt đăng (publications.channel) → kênh khách hỏi (leads.channel)
PUB_TO_LEAD = {"WEB": "WEB", "FACEBOOK": "FACEBOOK", "ZALO": "ZALO", "GOOGLE": "MAPS", "SHOPEE": "SHOPEE",
               "TIKTOK": "TIKTOK"}
# Kênh khách hỏi → kênh trong kế hoạch chiến dịch (campaigns.PLAN_CHANNELS)
LEAD_TO_PLAN = {"WEB": "WEB", "FACEBOOK": "FACEBOOK", "ZALO": "ZALO", "MAPS": "GBP", "SHOPEE": "SHOPEE",
                "TIKTOK": "TIKTOK"}
ORDER = ("CD_CHAM", "KENH_IM", "KENH_TOT", "KHACH_HOI_GIAM", "CHO_DUYET", "KHACH_HOI_TREO", "TOI_UU", "DANH_GIA")


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _avg(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _lo(d: date) -> datetime:
    return datetime.combine(d, time.min, _VN)


def _hi(d: date) -> datetime:
    return datetime.combine(d, time.max, _VN)


@dataclass
class Cand:
    kind: str
    key: str
    title: str
    reason: str
    numbers: dict
    score: float
    action: str = "MO"
    link: str = ""
    campaign_id: int | None = None


@dataclass
class Week:
    """Số tổng của khách: tuần vừa qua (index 0) và BASE_WEEKS tuần trước (1..4), theo kênh. Chỉ số đếm."""
    start: date                                   # Thứ 2 của tuần vừa qua
    leads: dict[str, list[int]] = field(default_factory=dict)   # kênh khách hỏi → [tuần 0, tuần 1, ...]
    posts: dict[str, list[int]] = field(default_factory=dict)   # kênh khách hỏi (đã quy đổi) → số bài đăng

    def total(self, which: str, i: int) -> int:
        return sum(v[i] for v in getattr(self, which).values())

    def base(self, which: str, ch: str | None = None) -> float:
        rows = [getattr(self, which).get(ch, [0] * (BASE_WEEKS + 1))] if ch else getattr(self, which).values()
        return sum(sum(v[1:]) for v in rows) / BASE_WEEKS

    def as_dict(self) -> dict:
        return {"tuan": self.start.isoformat(), "khach_hoi": self.leads, "bai_dang": self.posts}


def week_numbers(session: Session, client_id: int, start: date) -> Week:
    w = Week(start)
    n = BASE_WEEKS + 1
    first = start - timedelta(days=7 * BASE_WEEKS)
    lo, hi = _lo(first), _hi(start + timedelta(days=6))

    def idx(at: datetime) -> int:
        return (start - monday(at.astimezone(_VN).date())).days // 7

    for ch, at in session.execute(select(Lead.channel, Lead.at).where(Lead.client_id == client_id, Lead.at >= lo,
                                                                     Lead.at <= hi)):
        w.leads.setdefault(ch, [0] * n)[idx(at)] += 1
    for ch, at in session.execute(select(Publication.channel, Publication.at).where(
            Publication.client_id == client_id, Publication.status == "DA_DANG", Publication.at >= lo,
            Publication.at <= hi)):
        key = PUB_TO_LEAD.get(ch)
        if key:
            w.posts.setdefault(key, [0] * n)[idx(at)] += 1
    return w


def _running(session: Session, client_id: int, today: date) -> list[Campaign]:
    return list(session.scalars(select(Campaign).where(Campaign.client_id == client_id, Campaign.status == "DANG_CHAY",
                                                       Campaign.paused.is_(False), Campaign.start_date <= today,
                                                       Campaign.end_date >= today).order_by(Campaign.start_date)))


def _campaign_with(cs: list[Campaign], lead_ch: str) -> Campaign | None:
    plan_ch = LEAD_TO_PLAN.get(lead_ch)
    return next((c for c in cs if plan_ch and plan_ch in (c.channels or [])), None)


def _channel_rules(w: Week, client: Client, cs: list[Campaign]) -> list[Cand]:
    out = []
    recent = {ch: sum(v[:QUIET_WEEKS]) for ch, v in w.leads.items()}
    for ch, posts in w.posts.items():
        made = sum(posts[:BASE_WEEKS])
        if made < KENH_IM_POSTS or recent.get(ch, 0) > 0:
            continue
        best = max(((o, n) for o, n in recent.items() if o != ch and o in PUB_TO_LEAD.values()),
                   key=lambda x: x[1], default=(None, 0))
        if best[1] < 3:
            continue
        name, other = LEAD_CHANNELS.get(ch, ch), LEAD_CHANNELS.get(best[0], best[0])
        c = _campaign_with(cs, ch)
        why = (f"{BASE_WEEKS} tuần qua đăng {made} bài {name} nhưng {QUIET_WEEKS} tuần liền không có khách hỏi nào từ "
               f"{name}, trong khi {other} ra {best[1]} khách hỏi. Nên giảm bớt bài {name}, dời sang {other}"
               + (f" trong kế hoạch {c.code}." if c else "."))
        out.append(Cand("KENH_IM", ch, f"{name}: đăng đều mà không ra khách", why,
                        {"kenh": ch, "bai_4_tuan": made, "khach_hoi_3_tuan": 0, "kenh_tot": best[0],
                         "kenh_tot_khach_hoi": best[1]}, float(made),
                        "KE_HOACH" if c else "MO", "" if c else f"/doi-ai?khach={client.id}", c.id if c else None))
    for ch, v in w.leads.items():
        base = w.base("leads", ch)
        if ch not in PUB_TO_LEAD.values() or v[0] < 3 or v[0] < 2 * base:
            continue
        name = LEAD_CHANNELS.get(ch, ch)
        c = _campaign_with(cs, ch)
        posts = w.posts.get(ch, [0])[0]
        why = (f"Tuần qua {name} ra {v[0]} khách hỏi, trung bình {BASE_WEEKS} tuần trước {_avg(base)}/tuần"
               + (f" (tuần qua đăng {posts} bài {name})." if posts else ".")
               + f" Nên làm thêm bài {name} khi kênh đang lên" + (f" trong kế hoạch {c.code}." if c else "."))
        out.append(Cand("KENH_TOT", ch, f"{name} đang ra nhiều khách hỏi", why,
                        {"kenh": ch, "khach_hoi": v[0], "trung_binh": round(base, 2), "bai": posts},
                        float(v[0] - base), "KE_HOACH" if c else "MO",
                        "" if c else f"/doi-ai?khach={client.id}", c.id if c else None))
    now, base = w.total("leads", 0), w.base("leads")
    if base >= 4 and now <= base / 2:
        posts_now, posts_base = w.total("posts", 0), w.base("posts")
        why = (f"Tuần qua có {now} khách hỏi, trung bình {BASE_WEEKS} tuần trước {_avg(base)}/tuần. "
               f"Bài đã đăng tuần qua {posts_now}, trung bình {_avg(posts_base)}/tuần."
               + (" Đăng ít hơn hẳn: xem lại hàng chờ duyệt." if posts_now < posts_base / 2 else
                  " Bài vẫn đều: xem báo cáo Google (lượt hiện, từ khóa) và kiểm tra số điện thoại/nút Zalo trên web."))
        out.append(Cand("KHACH_HOI_GIAM", "TONG", "Khách hỏi tuần qua giảm mạnh", why,
                        {"khach_hoi": now, "trung_binh": round(base, 2), "bai": posts_now,
                         "bai_trung_binh": round(posts_base, 2)}, base - now,
                        link=f"/khach-hang/{client.id}/bao-cao"))
    return out


def campaign_progress(session: Session, c: Campaign, today: date) -> dict:
    """Từ ngày bắt đầu tới hôm nay: khách hỏi gắn chiến dịch, đơn mức A/B đã chốt, phần thời gian đã qua."""
    end = min(today, c.end_date)
    leads = session.scalar(select(func.count()).select_from(Lead).where(
        Lead.campaign_id == c.id, Lead.at >= _lo(c.start_date), Lead.at <= _hi(end))) or 0
    orders = session.scalar(select(func.count()).select_from(ErpOrder).join(Attribution, Attribution.order_id == ErpOrder.id)
                            .where(Attribution.campaign_id == c.id, Attribution.level.in_(("A_TRUC_TIEP", "B_QUY_TAC")),
                                   ErpOrder.kind == "DON", ErpOrder.status.in_(COUNTED_STATUSES),
                                   ErpOrder.order_date >= c.start_date, ErpOrder.order_date <= end)) or 0
    days = (c.end_date - c.start_date).days + 1
    gone = max(0, (end - c.start_date).days + 1)
    return {"khach_hoi": leads, "don": orders, "ngay": gone, "tong_ngay": days, "da_qua": round(gone / days, 3)}


def _campaign_rules(session: Session, cs: list[Campaign], today: date) -> list[Cand]:
    out = []
    for c in cs:
        p = campaign_progress(session, c, today)
        share = p["da_qua"]
        kpi = {k: v for k, v in (c.kpi or {}).items() if k in ("khach_hoi", "don") and v}
        label = {"khach_hoi": "khách hỏi", "don": "đơn"}
        slow = [k for k, goal in kpi.items() if share >= CD_MIN_SHARE and p[k] < goal * share / 2]
        if slow:
            parts = [f"{label[k]} {p[k]}/{kpi[k]} ({p[k] / kpi[k]:.0%})" for k in slow]
            why = (f"Đã qua {p['ngay']}/{p['tong_ngay']} ngày ({share:.0%} thời gian) mà mới đạt "
                   + ", ".join(parts) + ". Nên soạn lại kế hoạch cho phần còn lại: đổi thông điệp hoặc dời bài sang "
                   "kênh đang ra khách.")
            score = 10 + sum(1 - p[k] / kpi[k] for k in slow)
        elif not kpi and p["ngay"] >= CD_NO_KPI_DAYS and p["khach_hoi"] == 0 and p["don"] == 0:
            why = (f"Đã chạy {p['ngay']} ngày, chưa có khách hỏi hay đơn nào gắn chiến dịch. Kiểm tra khách có đọc mã "
                   f"{c.ref_code or c.code} không, rồi soạn lại kế hoạch. Nên đặt chỉ tiêu để trợ lý đo được.")
            score = 8.0
        else:
            continue
        out.append(Cand("CD_CHAM", c.code, f"{c.code} · {c.name}", why, {**p, "chi_tieu": kpi}, score, "KE_HOACH",
                        f"/chien-dich/{c.id}", c.id))
    return out


def _upkeep_rules(session: Session, client: Client, today: date, now: datetime) -> list[Cand]:
    out = []
    cid = client.id
    old = now - timedelta(days=WAIT_DAYS)
    since: list[datetime] = []
    since += [t for t in session.scalars(select(func.coalesce(TeamTask.ready_at, TeamTask.created_at)).where(
        TeamTask.client_id == cid, TeamTask.status == "CHO_DUYET")) if t]
    since += [t for t in session.scalars(select(ContentItem.updated_at).where(
        ContentItem.client_id == cid, ContentItem.status == "DRAFT", ContentItem.ai_status.is_(None),
        ContentItem.body != "")) if t]
    since += [t for t in session.scalars(select(CampaignPlan.created_at).join(
        Campaign, Campaign.id == CampaignPlan.campaign_id).where(
        CampaignPlan.client_id == cid, CampaignPlan.status == "NHAP", Campaign.status.in_(("NHAP", "DANG_CHAY")))) if t]
    stale = [t for t in since if t < old]
    if len(since) >= WAIT_MIN and stale:
        days = (now - min(stale)).days
        why = (f"Có {len(since)} việc đang chờ duyệt (bài, phiếu Đội AI, kế hoạch), việc cũ nhất chờ {days} ngày. "
               "Chưa duyệt thì bài không lên và chiến dịch chậm theo.")
        out.append(Cand("CHO_DUYET", "HANG", "Hàng chờ duyệt đang dồn", why, {"so_viec": len(since), "cu_nhat_ngay": days},
                        float(len(since)), link="/dieu-hanh"))
    cut = _lo(today - timedelta(days=LEAD_STALE_DAYS))
    n = session.scalar(select(func.count()).select_from(Lead).where(Lead.client_id == cid, Lead.status == "MOI",
                                                                   Lead.at < cut)) or 0
    if n >= 3:
        why = (f"{n} khách hỏi còn trạng thái Mới quá {LEAD_STALE_DAYS} ngày. Ghi Đã báo giá / Đã mua / Không mua "
               "(kèm số báo giá, số đơn) thì đơn mới tính đúng cho chiến dịch.")
        out.append(Cand("KHACH_HOI_TREO", "MOI", "Khách hỏi chưa cập nhật kết quả", why, {"so_khach_hoi": n}, float(n),
                        link=f"/khach-hang/{cid}/khach-hoi"))
    snaps = list(session.scalars(select(ReviewSnapshot).where(ReviewSnapshot.client_id == cid)
                                 .order_by(ReviewSnapshot.taken_on.desc()).limit(30)))
    last = snaps[0] if snaps else None
    if last is None or (today - last.taken_on).days > REVIEW_LATE_DAYS:
        why = ("Chưa ghi số sao / số đánh giá Google lần nào." if last is None else
               f"Lần ghi số đánh giá Google gần nhất là {last.taken_on:%d/%m/%Y} ({(today - last.taken_on).days} ngày "
               f"trước): {last.count} đánh giá, {_avg(last.rating)} sao.") + " Ghi số mới để theo dõi được tiến độ."
        out.append(Cand("DANH_GIA", "GHI", "Ghi số đánh giá Google", why,
                        {"lan_cuoi": last.taken_on.isoformat() if last else None}, 1.0,
                        link=f"/khach-hang/{cid}/danh-gia"))
    else:
        ref = next((s for s in snaps if (last.taken_on - s.taken_on).days >= REVIEW_FLAT_DAYS), None)
        if ref is not None and last.count <= ref.count:
            why = (f"Từ {ref.taken_on:%d/%m} tới {last.taken_on:%d/%m} số đánh giá Google vẫn {last.count}. "
                   "Nhắc thợ đưa thẻ QR đánh giá sau mỗi lần sửa/giao mực, và trả lời các đánh giá mới.")
            out.append(Cand("DANH_GIA", "DUNG", "Đánh giá Google không tăng", why,
                            {"tu": ref.taken_on.isoformat(), "den": last.taken_on.isoformat(), "so": last.count}, 2.0,
                            link=f"/khach-hang/{cid}/danh-gia"))
    n = session.scalar(select(func.count()).select_from(SeoOpportunity).where(
        SeoOpportunity.client_id == cid, SeoOpportunity.status == "NEW",
        SeoOpportunity.found_at < now - timedelta(days=OPT_LATE_DAYS))) or 0
    if n >= 3:
        why = (f"{n} gợi ý tối ưu từ Search Console (trang tụt hạng, nhiều lượt hiện mà ít bấm) để quá {OPT_LATE_DAYS} "
               "ngày chưa làm. Bấm Tạo bài cập nhật cho 1–2 trang có nhiều lượt hiện nhất.")
        out.append(Cand("TOI_UU", "GSC", "Gợi ý tối ưu từ Google để lâu", why, {"so_goi_y": n}, float(n),
                        link=f"/khach-hang/{cid}"))
    return out


def candidates(session: Session, client: Client, today: date, w: Week, now: datetime) -> list[Cand]:
    cs = _running(session, client.id, today)
    return (_campaign_rules(session, cs, today) + _channel_rules(w, client, cs)
            + _upkeep_rules(session, client, today, now))


def _pick(cands: list[Cand], blocked: set[tuple[str, str]]) -> list[Cand]:
    """Theo thứ tự ưu tiên của loại, trong loại điểm cao trước; mỗi loại tối đa 2 để không một loại chiếm hết."""
    by_kind: dict[str, list[Cand]] = defaultdict(list)
    for c in sorted(cands, key=lambda c: -c.score):
        if (c.kind, c.key) not in blocked and len(by_kind[c.kind]) < 2:
            by_kind[c.kind].append(c)
    out = [c for k in ORDER for c in by_kind.get(k, [])]
    return out[:MAX_SHOWN]


@dataclass
class RunResult:
    found: int = 0
    notes: list[str] = field(default_factory=list)


def run(session: Session, client: Client, today: date | None = None, now: datetime | None = None) -> RunResult:
    today = today or today_vn()
    now = now or datetime.now(timezone.utc)
    start = monday(today) - timedelta(days=7)   # tuần vừa qua (đủ 7 ngày)
    res = RunResult()
    w = week_numbers(session, client.id, start)
    if not w.leads and not w.posts:
        res.notes.append("5 tuần qua chưa có khách hỏi hay bài đăng nào được ghi: luật theo kênh chưa có số để so.")
    rows = {(r.kind, r.key): r for r in session.scalars(select(Recommendation).where(
        Recommendation.client_id == client.id))}
    blocked = {k for k, r in rows.items() if r.status in ("BO_QUA", "DA_LAM", "DA_GIAO")
               and (r.snooze_until is None or r.snooze_until > today)}
    picked = _pick(candidates(session, client, today, w, now), blocked)
    keep = set()
    for c in picked:
        r = rows.get((c.kind, c.key))
        if r is None:
            r = Recommendation(client_id=client.id, kind=c.kind, key=c.key)
            session.add(r)
        elif r.status != "MOI":
            r.decided_by, r.decided_at, r.snooze_until = "", None, None
        r.campaign_id, r.week, r.title, r.reason, r.numbers = c.campaign_id, start, c.title[:300], c.reason, c.numbers
        r.action, r.link, r.score, r.status, r.found_at = c.action, c.link[:300], c.score, "MOI", now
        keep.add((c.kind, c.key))
    for k, r in rows.items():
        if r.status == "MOI" and k not in keep:
            r.status = "HET"
    res.found = len(picked)
    key = f"analyst:{client.id}"
    st = session.get(SyncState, key)
    if st is None:
        st = SyncState(key=key, value={})
        session.add(st)
    st.value = {"at": now.isoformat(), "found": res.found, "notes": res.notes, "so": w.as_dict()}
    from . import analyst_ai
    analyst_ai.queue_week(session, client.id)  # máy Z2 viết lời nhận xét; hỏng thì trang vẫn đủ số
    audit.log(session, None, "analyst.run", client.id, found=res.found)
    session.commit()
    return res


def run_all(session: Session, today: date | None = None) -> dict[str, int]:
    """n8n sáng Thứ 2 (trong /n8n/lap-lich): mọi khách đang phục vụ. Một khách lỗi không làm hỏng khách khác."""
    out = {}
    for c in session.scalars(select(Client).where(Client.status == "ACTIVE").order_by(Client.code)):
        try:
            out[c.code] = run(session, c, today).found
        except Exception:
            session.rollback()
            out[c.code] = 0
    return out


def run_now(session: Session, user: User, client_id: int) -> RunResult:
    client = get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới chạy được.", status=403)
    return run(session, client)


def last_run(session: Session, client_id: int) -> dict:
    st = session.get(SyncState, f"analyst:{client_id}")
    return dict(st.value) if st is not None else {}


def table(last: dict) -> list[dict]:
    """Bảng số tuần qua theo kênh cho trang: kênh, bài tuần qua / TB, khách hỏi tuần qua / TB."""
    so = last.get("so") or {}
    leads, posts = so.get("khach_hoi") or {}, so.get("bai_dang") or {}
    out = []
    for ch in sorted(set(leads) | set(posts), key=lambda k: list(LEAD_CHANNELS).index(k) if k in LEAD_CHANNELS else 99):
        lv, pv = leads.get(ch) or [0], posts.get(ch) or [0]
        out.append({"kenh": LEAD_CHANNELS.get(ch, ch), "bai": pv[0], "bai_tb": _avg(sum(pv[1:]) / BASE_WEEKS),
                    "khach_hoi": lv[0], "khach_hoi_tb": _avg(sum(lv[1:]) / BASE_WEEKS)})
    return out


def listing(session: Session, user: User, client_id: int) -> tuple[list[Recommendation], list[Recommendation]]:
    get_client(session, user, client_id)
    rows = list(session.scalars(select(Recommendation).where(Recommendation.client_id == client_id)))
    new = sorted((r for r in rows if r.status == "MOI"), key=lambda r: (ORDER.index(r.kind), -r.score))
    since = datetime.now(timezone.utc) - timedelta(days=56)
    done = sorted((r for r in rows if r.status in ("BO_QUA", "DA_LAM", "DA_GIAO") and r.decided_at is not None
                   and r.decided_at >= since), key=lambda r: r.decided_at, reverse=True)
    return new, done


def open_for(session: Session, clients: list[Client]) -> list[Recommendation]:
    """Đề xuất còn mới của các khách (cho trang Điều hành)."""
    ids = [c.id for c in clients]
    if not ids:
        return []
    rows = session.scalars(select(Recommendation).where(Recommendation.client_id.in_(ids),
                                                        Recommendation.status == "MOI"))
    return sorted(rows, key=lambda r: (r.client_id, ORDER.index(r.kind), -r.score))


def get(session: Session, user: User, client_id: int, rec_id: int) -> Recommendation:
    get_client(session, user, client_id)
    r = session.get(Recommendation, rec_id)
    if r is None or r.client_id != client_id:
        raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
    return r


def _close(session: Session, user: User, r: Recommendation, status: str, days: int) -> None:
    r.status, r.snooze_until = status, today_vn() + timedelta(days=days)
    r.decided_by, r.decided_at = user.full_name, datetime.now(timezone.utc)
    audit.log(session, user.id, "analyst.decide", r.client_id, rec_id=r.id, status=status)


def decide(session: Session, user: User, client_id: int, rec_id: int, status: str) -> Recommendation:
    if status not in ("BO_QUA", "DA_LAM"):
        raise _bad("Thao tác không hợp lệ.")
    r = get(session, user, client_id, rec_id)
    if r.status != "MOI":
        raise _bad("Đề xuất này đã được xử lý.")
    _close(session, user, r, status, SKIP_DAYS if status == "BO_QUA" else DONE_DAYS)
    session.commit()
    return r


def ask_plan(session: Session, user: User, client_id: int, rec_id: int, may: str = "codex") -> Recommendation:
    """Làm: nhờ Giám đốc AI soạn bản kế hoạch NHÁP mới có tính tới lý do của đề xuất. Không đổi bản đang chạy."""
    from . import campaign_ai
    r = get(session, user, client_id, rec_id)
    if r.status != "MOI":
        raise _bad("Đề xuất này đã được xử lý.")
    if r.action != "KE_HOACH" or r.campaign_id is None:
        raise _bad("Đề xuất này không gắn chiến dịch nào: mở trang liên quan để làm.")
    rid, reason = r.id, r.reason
    campaign_ai.request(session, user, r.campaign_id, may, hint=reason)
    r = session.get(Recommendation, rid)
    _close(session, user, r, "DA_GIAO", DONE_DAYS)
    session.commit()
    return r
