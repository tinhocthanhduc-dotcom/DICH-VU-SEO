"""Báo cáo tháng: số liệu Search Console + GA4 + việc nhóm đã làm, chụp lại vào bảng monthly_reports.

Bấm "Lấy số liệu" là gọi Google một lần và lưu lại, xem lại không gọi nữa. Chủ ghi nhận xét rồi tạo link cho khách
xem (không cần tài khoản). Tháng đang chạy thì tính tới 2 ngày trước (Search Console chậm khoảng 2 ngày) và so với
cùng số ngày của tháng trước cho công bằng.
"""
import re
import secrets
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client, plain
from .errors import BusinessError
from .google_api import Google
from .models import Client, ContentEvent, ContentItem, Keyword, MediaAsset, MonthlyReport, User

VN = ZoneInfo("Asia/Ho_Chi_Minh")
GSC_DELAY_DAYS = 2
MIN_IMPRESSIONS = 5   # từ khóa ít hơn 5 lượt hiển thị thì vị trí trung bình không đáng tin, không tính lên top
ORGANIC = "Organic Search"
APPROVED_ACTIONS = ("Khách duyệt qua link", "Ghi nhận khách đã duyệt")
_SITE = re.compile(r"^(sc-domain:[a-z0-9.-]+\.[a-z]{2,}|https?://[^\s/]+/.*)$", re.I)


# ---------- Cài đặt từng khách ----------

def save_sources(session: Session, user: User, client_id: int, gsc_site: str, ga4_property: str) -> Client:
    client = get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới sửa được nguồn số liệu.", status=403)
    site = (gsc_site or "").strip()
    if site and not site.startswith("sc-domain:") and not site.endswith("/"):
        site += "/"
    if site and not _SITE.match(site):
        raise BusinessError("BAD_SITE", "Địa chỉ Search Console dạng sc-domain:tenmien.vn hoặc https://tenmien.vn/")
    prop = re.sub(r"^properties/", "", (ga4_property or "").strip())
    if prop and not prop.isdigit():
        raise BusinessError("BAD_GA4", "Mã thuộc tính GA4 là một dãy số (GA4 → Quản trị → Chi tiết thuộc tính).")
    client.gsc_site, client.ga4_property = site, prop
    audit.log(session, user.id, "report.sources", client.id, gsc_site=site, ga4_property=prop)
    session.commit()
    return client


# ---------- Khoảng ngày ----------

def parse_month(value: str, today: date | None = None) -> date:
    today = today or datetime.now(VN).date()
    if not value:
        first = today.replace(day=1)
        return (first - timedelta(days=1)).replace(day=1) if today.day <= 5 else first  # đầu tháng: xem tháng trước
    try:
        y, m = value.split("-")
        return date(int(y), int(m), 1)
    except ValueError:
        raise BusinessError("BAD_MONTH", "Tháng dạng 2026-11.")


def _prev_month(first: date) -> date:
    return (first - timedelta(days=1)).replace(day=1)


def ranges(month: date, today: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """(kỳ này, kỳ trước) theo ngày. Tháng đang chạy thì cắt ở hôm nay trừ độ trễ, kỳ trước cùng số ngày."""
    end = min(month.replace(day=monthrange(month.year, month.month)[1]), today - timedelta(days=GSC_DELAY_DAYS))
    if end < month:
        raise BusinessError("TOO_EARLY", "Tháng này chưa có số liệu (Search Console chậm khoảng 2 ngày).")
    prev = _prev_month(month)
    prev_end = min(prev + timedelta(days=(end - month).days), month - timedelta(days=1))
    return (month, end), (prev, prev_end)


# ---------- Lấy số liệu ----------

def _gsc(g: Google, site: str, cur: tuple[date, date], prev: tuple[date, date], tracked: list[str]) -> dict:
    s, e = cur[0].isoformat(), cur[1].isoformat()
    ps, pe = prev[0].isoformat(), prev[1].isoformat()

    def total(rows):
        r = rows[0] if rows else {}
        return {"clicks": int(r.get("clicks", 0)), "impressions": int(r.get("impressions", 0)),
                "ctr": round(r.get("ctr", 0) * 100, 1), "position": round(r.get("position", 0), 1)}

    def by_query(rows):
        return {r["keys"][0]: r for r in rows}

    q_now = by_query(g.gsc_query(site, s, e, ["query"]))
    q_before = by_query(g.gsc_query(site, ps, pe, ["query"]))

    def top(qs, limit):
        return {q for q, r in qs.items() if r["position"] <= limit and r["impressions"] >= MIN_IMPRESSIONS}

    queries = []
    for q, r in sorted(q_now.items(), key=lambda kv: (-kv[1]["clicks"], -kv[1]["impressions"]))[:30]:
        p = q_before.get(q)
        queries.append({"query": q, "clicks": int(r["clicks"]), "impressions": int(r["impressions"]),
                        "position": round(r["position"], 1), "prev_position": round(p["position"], 1) if p else None})
    top10_now, top10_before = top(q_now, 10), top(q_before, 10)
    new_top10 = sorted(top10_now - top10_before, key=lambda q: -q_now[q]["impressions"])[:15]

    plain_now = {plain(q): r for q, r in q_now.items()}
    plain_before = {plain(q): r for q, r in q_before.items()}
    tracked_rows = []
    for kw in tracked:
        r, p = plain_now.get(plain(kw)), plain_before.get(plain(kw))
        tracked_rows.append({"keyword": kw, "position": round(r["position"], 1) if r else None,
                             "prev_position": round(p["position"], 1) if p else None,
                             "clicks": int(r["clicks"]) if r else 0, "impressions": int(r["impressions"]) if r else 0})
    tracked_rows.sort(key=lambda t: (t["position"] is None, t["position"] or 0))

    pages = [{"page": r["keys"][0], "clicks": int(r["clicks"]), "impressions": int(r["impressions"]),
              "position": round(r["position"], 1)} for r in g.gsc_query(site, s, e, ["page"], limit=15)]
    return {"cur": total(g.gsc_query(site, s, e, [])), "prev": total(g.gsc_query(site, ps, pe, [])),
            "top3": len(top(q_now, 3)), "top10": len(top10_now), "top10_prev": len(top10_before),
            "new_top10": [{"query": q, "position": round(q_now[q]["position"], 1)} for q in new_top10],
            "queries": queries, "pages": pages, "tracked": tracked_rows}


# Sự kiện liên hệ do plugin web gửi (THANHDUC-WORDPRESS conversion-tracking) + tên GA4 phổ biến.
CONTACT_EVENTS = {"bam_goi": "Bấm gọi", "bam_zalo": "Bấm Zalo", "gui_bao_gia": "Gửi báo giá",
                  "dat_hang_web": "Đặt hàng web", "generate_lead": "Gửi form liên hệ", "purchase": "Mua hàng"}


def _contacts(g: Google, prop: str, cur: tuple[date, date], prev: tuple[date, date]) -> dict:
    """Đếm lượt bấm gọi/Zalo/báo giá/đặt hàng (eventCount, không cần đánh dấu sự kiện chính)."""
    def dr(r):
        return [{"startDate": r[0].isoformat(), "endDate": r[1].isoformat()}]

    only = {"filter": {"fieldName": "eventName", "inListFilter": {"values": list(CONTACT_EVENTS)}}}

    def by_event(r):
        rows = g.ga4_report(prop, {"dateRanges": dr(r), "dimensions": [{"name": "eventName"}],
                                   "metrics": [{"name": "eventCount"}], "dimensionFilter": only})
        return {row["dims"][0]: int(row["mets"][0]) for row in rows if row["dims"][0] in CONTACT_EVENTS}

    now, before = by_event(cur), by_event(prev)
    events = [{"name": k, "label": label, "count": now.get(k, 0), "prev": before.get(k, 0)}
              for k, label in CONTACT_EVENTS.items() if now.get(k) or before.get(k)]
    pages: dict[str, dict] = {}
    if now:
        rows = g.ga4_report(prop, {"dateRanges": dr(cur), "dimensions": [{"name": "pagePath"}, {"name": "eventName"}],
                                   "metrics": [{"name": "eventCount"}], "dimensionFilter": only,
                                   "orderBys": [{"metric": {"metricName": "eventCount"}, "desc": True}], "limit": 200})
        for row in rows:
            page, ev = row["dims"]
            p = pages.setdefault(page, {"page": page, "total": 0, "bam_goi": 0, "bam_zalo": 0, "khac": 0})
            c = int(row["mets"][0])
            p["total"] += c
            p[ev if ev in ("bam_goi", "bam_zalo") else "khac"] += c
    top = sorted(pages.values(), key=lambda p: -p["total"])[:10]
    return {"total": sum(now.values()), "prev_total": sum(before.values()), "events": events, "pages": top}


def _ga4(g: Google, prop: str, cur: tuple[date, date], prev: tuple[date, date]) -> dict:
    def dr(r):
        return [{"startDate": r[0].isoformat(), "endDate": r[1].isoformat()}]

    def channels(r):
        rows = g.ga4_report(prop, {"dateRanges": dr(r), "dimensions": [{"name": "sessionDefaultChannelGroup"}],
                                   "metrics": [{"name": "sessions"}, {"name": "keyEvents"}]})
        out = {"sessions": 0, "organic": 0, "key_events": 0}
        for row in rows:
            out["sessions"] += int(row["mets"][0])
            out["key_events"] += int(row["mets"][1])
            if row["dims"][0] == ORGANIC:
                out["organic"] = int(row["mets"][0])
        return out

    events = g.ga4_report(prop, {"dateRanges": dr(cur), "dimensions": [{"name": "eventName"}],
                                 "metrics": [{"name": "keyEvents"}],
                                 "orderBys": [{"metric": {"metricName": "keyEvents"}, "desc": True}], "limit": 10})
    organic_filter = {"filter": {"fieldName": "sessionDefaultChannelGroup", "stringFilter": {"value": ORGANIC}}}
    pages = g.ga4_report(prop, {"dateRanges": dr(cur), "dimensions": [{"name": "landingPage"}],
                                "metrics": [{"name": "sessions"}, {"name": "keyEvents"}],
                                "dimensionFilter": organic_filter,
                                "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}], "limit": 10})
    return {"cur": channels(cur), "prev": channels(prev), "contacts": _contacts(g, prop, cur, prev),
            "events": [{"name": r["dims"][0], "count": int(r["mets"][0])} for r in events if r["mets"][0] > 0],
            "pages": [{"page": r["dims"][0], "sessions": int(r["mets"][0]), "key_events": int(r["mets"][1])}
                      for r in pages]}


def _work(session: Session, client_id: int, cur: tuple[date, date]) -> dict:
    start = datetime.combine(cur[0], time.min, VN)
    end = datetime.combine(cur[0].replace(day=monthrange(cur[0].year, cur[0].month)[1]), time.max, VN)

    def titles(actions):
        rows = session.execute(select(ContentItem.title, ContentItem.channel, func.max(ContentEvent.at))
                               .join(ContentEvent, ContentEvent.content_id == ContentItem.id)
                               .where(ContentItem.client_id == client_id, ContentEvent.action.in_(actions),
                                      ContentEvent.at.between(start, end))
                               .group_by(ContentItem.id).order_by(func.max(ContentEvent.at))).all()
        return [{"title": t, "channel": c, "at": at.astimezone(VN).strftime("%d/%m")} for t, c, at in rows]

    images = session.scalar(select(func.count()).select_from(MediaAsset)
                            .where(MediaAsset.client_id == client_id, MediaAsset.kind == "ANH",
                                   MediaAsset.status == "READY", MediaAsset.created_at.between(start, end)))
    return {"approved": titles(APPROVED_ACTIONS), "published": titles(("Đánh dấu đã đăng",)), "images": images or 0}


def n(value: float | int | None) -> str:
    """1234567 -> 1.234.567"""
    return f"{int(value or 0):,}".replace(",", ".")


def _pct(now: float, before: float) -> int | None:
    return None if not before else round((now - before) * 100 / before)


def five(data: dict) -> list[dict]:
    """Báo cáo tháng 5 con số (Marketing 2.0 Đợt 3): đi từ Google tới đơn, mỗi số kèm số cùng kỳ tháng trước.
    value None = nguồn đó chưa nối / chưa lấy được, giao diện ghi "chưa có số"."""
    gsc, ga, k = data.get("gsc") or {}, data.get("ga4") or {}, data.get("kenh") or {}
    ct, don, lh = ga.get("contacts") or {}, k.get("don") or {}, k.get("lien_he") or {}
    rows = [
        ("bam", "Lượt bấm từ Google", gsc["cur"]["clicks"] if "cur" in gsc else None,
         gsc["prev"]["clicks"] if "prev" in gsc else None, ""),
        ("lien_he", "Khách liên hệ từ web", ct.get("total") if "cur" in ga else None, ct.get("prev_total"), ""),
        ("khach_hoi", "Khách hỏi đã ghi nhận", lh.get("tong"), lh.get("prev_tong"), ""),
        ("don", "Đơn đã chốt", don.get("tong"), don.get("prev_tong"), ""),
        ("nguon", "Đơn biết nguồn", don.get("ty_le") if don.get("tong") else None, don.get("prev_ty_le"), "%"),
    ]
    out = []
    for key, label, now, before, unit in rows:
        row = {"key": key, "label": label, "value": now, "prev": before, "unit": unit, "pct": None, "diem": None}
        if now is not None and before is not None:
            if unit == "%":
                row["diem"] = int(now) - int(before)          # tỷ lệ: so bằng điểm phần trăm
            else:
                row["pct"] = _pct(now, before)
        out.append(row)
    if don.get("muc_tieu") is not None:
        out[-1]["muc_tieu"] = don["muc_tieu"]
    return out


def highlights(data: dict) -> list[str]:
    """Vài câu tóm tắt tự động (không dùng AI) để khách đọc nhanh."""
    from .kenh import highlight
    out = []
    src = highlight(data.get("kenh"))
    if src:
        out.append(src)
    gsc = data.get("gsc") or {}
    if "cur" in gsc:
        c, p = gsc["cur"], gsc["prev"]
        pct = _pct(c["clicks"], p["clicks"])
        change = "" if pct is None else (f", tăng {pct}%" if pct > 0 else f", giảm {-pct}%" if pct < 0 else ", không đổi")
        out.append(f"Khách bấm vào web từ Google {n(c['clicks'])} lần{change} so với cùng kỳ tháng trước; "
                   f"web hiện ra trên Google {n(c['impressions'])} lần.")
        out.append(f"{gsc['top10']} từ khóa đang ở trang 1 Google (tháng trước {gsc['top10_prev']}), "
                   f"trong đó {gsc['top3']} từ khóa ở top 3.")
        if gsc["new_top10"]:
            out.append("Mới lên trang 1: " + ", ".join(f"\"{q['query']}\"" for q in gsc["new_top10"][:5]) + ".")
    ga = data.get("ga4") or {}
    if "cur" in ga:
        c, p = ga["cur"], ga["prev"]
        pct = _pct(c["organic"], p["organic"])
        change = "" if pct is None else f" ({'+' if pct >= 0 else ''}{pct}%)"
        out.append(f"{n(c['sessions'])} lượt truy cập web, {n(c['organic'])} lượt từ Google{change}.")
        ct = ga.get("contacts") or {}
        if ct.get("total"):
            parts = ", ".join(f"{n(e['count'])} {e['label'].lower()}" for e in ct["events"] if e["count"])
            pct = _pct(ct["total"], ct.get("prev_total", 0))
            change = "" if pct is None else f" ({'+' if pct >= 0 else ''}{pct}% so với tháng trước)"
            out.append(f"Khách liên hệ từ web {n(ct['total'])} lần{change}: {parts}.")
        elif c["key_events"]:
            out.append(f"{n(c['key_events'])} lượt khách liên hệ / chuyển đổi ghi nhận trên web.")
    rv = data.get("reviews") or {}
    if rv:
        extra = f", thêm {rv['new']} đánh giá mới trong tháng" if rv.get("new") else ""
        out.append(f"Google Maps: {str(rv['rating']).replace('.', ',')} sao trên {n(rv['count'])} đánh giá{extra}.")
    w = data.get("work") or {}
    if w:
        out.append(f"Nhóm đã hoàn thành {len(w.get('approved', []))} bài được duyệt, {len(w.get('published', []))} bài "
                   f"đã đăng và {w.get('images', 0)} ảnh thành phẩm trong tháng.")
    return out


def fetch(session: Session, user: User, client_id: int, month: date, google: Google | None = None,
          today: date | None = None) -> MonthlyReport:
    """Gọi Google lấy số liệu tháng rồi lưu (ghi đè lần lấy trước, giữ nhận xét và link khách)."""
    client = get_client(session, user, client_id)
    today = today or datetime.now(VN).date()
    cur, prev = ranges(month, today)
    data: dict = {"range": [cur[0].isoformat(), cur[1].isoformat()], "prev_range": [prev[0].isoformat(), prev[1].isoformat()],
                  "partial": cur[1] < month.replace(day=monthrange(month.year, month.month)[1])}
    if client.gsc_site or client.ga4_property:
        try:
            g = google or Google.from_db(session)
        except BusinessError as e:
            g, data["google_error"] = None, e.message
        if g and client.gsc_site:
            tracked = list(session.scalars(select(Keyword.keyword).where(Keyword.client_id == client.id,
                                                                         Keyword.status == "CHOSEN")
                                           .order_by(Keyword.keyword).limit(50)))
            try:
                data["gsc"] = _gsc(g, client.gsc_site, cur, prev, tracked)
            except BusinessError as e:
                data["gsc"] = {"error": e.message}
        if g and client.ga4_property:
            try:
                data["ga4"] = _ga4(g, client.ga4_property, cur, prev)
            except BusinessError as e:
                data["ga4"] = {"error": e.message}
    data["work"] = _work(session, client.id, cur)
    from .reviews import month_summary
    rv = month_summary(session, client.id, cur[0], cur[1])
    if rv:
        data["reviews"] = rv
    from . import kenh
    data["kenh"] = kenh.month(session, client, cur, prev, data)
    data["highlights"] = highlights(data)

    report = session.scalar(select(MonthlyReport).where(MonthlyReport.client_id == client.id,
                                                        MonthlyReport.month == month))
    if report is None:
        report = MonthlyReport(client_id=client.id, month=month)
        session.add(report)
    report.data, report.fetched_by, report.fetched_at = data, user.full_name, func.now()
    session.flush()
    audit.log(session, user.id, "report.fetch", client.id, month=month.isoformat())
    session.commit()
    return report


# ---------- Xem, nhận xét, gửi khách ----------

def get_report(session: Session, user: User, client_id: int, month: date) -> MonthlyReport | None:
    get_client(session, user, client_id)
    return session.scalar(select(MonthlyReport).where(MonthlyReport.client_id == client_id, MonthlyReport.month == month))


def list_reports(session: Session, user: User, client_id: int) -> list[MonthlyReport]:
    get_client(session, user, client_id)
    return list(session.scalars(select(MonthlyReport).where(MonthlyReport.client_id == client_id)
                                .order_by(MonthlyReport.month.desc())))


def _own(session: Session, user: User, report_id: int) -> MonthlyReport:
    report = session.get(MonthlyReport, report_id)
    if report is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy báo cáo.", status=404)
    get_client(session, user, report.client_id)
    return report


def save_note(session: Session, user: User, report_id: int, note: str) -> MonthlyReport:
    report = _own(session, user, report_id)
    report.note = (note or "").strip()[:5000]
    session.commit()
    return report


def share(session: Session, user: User, report_id: int) -> MonthlyReport:
    """Chủ xem xong mới tạo link cho khách: đây là bước người duyệt trước khi gửi khách."""
    report = _own(session, user, report_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới gửi báo cáo cho khách.", status=403)
    if not report.share_token:
        report.share_token = secrets.token_urlsafe(24)
    report.shared_at = func.now()
    audit.log(session, user.id, "report.share", report.client_id, month=report.month.isoformat())
    session.commit()
    return report


def unshare(session: Session, user: User, report_id: int) -> MonthlyReport:
    report = _own(session, user, report_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới thu hồi link.", status=403)
    report.share_token, report.shared_at = None, None
    session.commit()
    return report


def by_token(session: Session, token: str) -> MonthlyReport:
    report = session.scalar(select(MonthlyReport).where(MonthlyReport.share_token == token)) if token else None
    if report is None:
        raise BusinessError("NOT_FOUND", "Link báo cáo không còn hiệu lực. Liên hệ bên làm dịch vụ để lấy link mới.",
                            status=404)
    return report


def unsent_last_month(session: Session, clients: list[Client], today: date) -> list[Client]:
    """Khách đang phục vụ có nguồn số liệu mà báo cáo tháng trước chưa gửi (nhắc từ ngày 3 trở đi)."""
    if today.day < 3:
        return []
    last = _prev_month(today.replace(day=1))
    ids = [c.id for c in clients if c.status == "ACTIVE" and (c.gsc_site or c.ga4_property)]
    if not ids:
        return []
    sent = set(session.scalars(select(MonthlyReport.client_id).where(MonthlyReport.client_id.in_(ids),
                                                                     MonthlyReport.month == last,
                                                                     MonthlyReport.share_token.is_not(None))))
    return [c for c in clients if c.id in ids and c.id not in sent]
