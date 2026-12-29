"""Bài nào ra khách (Marketing 2.0 Đợt 3, 29/12/2026): mỗi trang trên web một dòng, đi từ lượt hiện trên Google tới
khách liên hệ và đơn, để biết bài nào đáng viết thêm, bài nào có người đọc mà chưa ai gọi.

Ghép ba nguồn, đều trong 28 ngày gần nhất:
- Google Search Console: lượt hiện, lượt bấm, vị trí (đã có sẵn ở web_items.gsc, quét mỗi ngày).
- GA4: lượt vào web theo trang đích, lượt bấm gọi / Zalo / gửi báo giá / đặt hàng theo trang (sự kiện plugin web gửi).
  Bấm "Lấy số liệu" hoặc lượt mỗi giờ tự lấy mỗi ngày một lần; chụp vào sync_state "post_results:<mã khách>".
- Đơn đã chốt từ app quản lý: chỉ gắn được với TRANG SẢN PHẨM (đơn có dòng hàng trùng mã sản phẩm của trang), tính mọi
  nguồn đơn. Bài viết thường chưa gắn được đơn cho tới khi đơn ghi nguồn (việc bên ONE); với bài viết, "ra khách" là
  khách bấm gọi / Zalo / gửi báo giá từ bài đó.

Chỉ lưu con số theo đường dẫn trang, không lưu gì về khách."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .google_api import Google
from .models import COUNTED_STATUSES, Client, ErpOrder, SyncState, User, WebItem
from .reports import CONTACT_EVENTS

VN = ZoneInfo("Asia/Ho_Chi_Minh")
DAYS = 28
REFRESH_HOURS = 20      # lượt mỗi giờ tự lấy lại khi số đã cũ hơn chừng này giờ
GA_LIMIT = 2000
READ_MIN = 20           # từ chừng này lượt vào (bấm Google hoặc lượt vào web) mà chưa ai liên hệ thì coi là "có người đọc"
SEEN_MIN = 100          # từ chừng này lượt hiện Google mà ít người bấm thì coi là "hiện nhiều, ít bấm"
KINDS = {"post": "Bài viết", "page": "Trang", "product": "Sản phẩm"}
VERDICTS = {"RA_KHACH": "Ra khách", "CO_DOC": "Có người đọc, chưa ra khách", "IT_BAM": "Hiện nhiều, ít người bấm",
            "CHUA_THAY": "Chưa ai thấy"}
ADVICE = {"RA_KHACH": "Giữ bài này mới, viết thêm bài cùng chủ đề.",
          "CO_DOC": "Thêm nút gọi / Zalo và lời mời rõ hơn ở đầu và cuối bài.",
          "IT_BAM": "Sửa tiêu đề và mô tả cho hấp dẫn hơn.",
          "CHUA_THAY": "Chưa cần làm gì; bài mới thì chờ Google xếp hạng."}


def _key(client_id: int) -> str:
    return f"post_results:{client_id}"


def path_of(url: str) -> str:
    """Đường dẫn chuẩn để ghép số: bỏ tên miền, tham số; chữ thường; luôn có gạch chéo cuối."""
    p = (urlsplit(url or "").path or "/").lower()
    return p if p.endswith("/") else p + "/"


def _range(today: date) -> tuple[date, date]:
    end = today - timedelta(days=1)
    return end - timedelta(days=DAYS - 1), end


def _ga4(g: Google, prop: str, start: date, end: date) -> dict[str, dict]:
    dr = [{"startDate": start.isoformat(), "endDate": end.isoformat()}]
    pages: dict[str, dict] = {}

    def row(path: str) -> dict:
        return pages.setdefault(path_of(path), {"vao": 0, "goi": 0, "zalo": 0, "khac": 0})

    for r in g.ga4_report(prop, {"dateRanges": dr, "dimensions": [{"name": "landingPage"}],
                                 "metrics": [{"name": "sessions"}],
                                 "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}], "limit": GA_LIMIT}):
        if r["dims"][0].startswith("/"):
            row(r["dims"][0])["vao"] += int(r["mets"][0])
    only = {"filter": {"fieldName": "eventName", "inListFilter": {"values": list(CONTACT_EVENTS)}}}
    for r in g.ga4_report(prop, {"dateRanges": dr, "dimensions": [{"name": "pagePath"}, {"name": "eventName"}],
                                 "metrics": [{"name": "eventCount"}], "dimensionFilter": only,
                                 "orderBys": [{"metric": {"metricName": "eventCount"}, "desc": True}], "limit": GA_LIMIT}):
        page, ev = r["dims"]
        if page.startswith("/") and ev in CONTACT_EVENTS:
            row(page)[{"bam_goi": "goi", "bam_zalo": "zalo"}.get(ev, "khac")] += int(r["mets"][0])
    return pages


def _save(session: Session, client: Client, value: dict) -> None:
    st = session.get(SyncState, _key(client.id))
    if st is None:
        session.add(SyncState(key=_key(client.id), value=value))
    else:
        st.value = value


def fetch(session: Session, user: User | None, client_id: int, google: Google | None = None,
          today: date | None = None, now: datetime | None = None) -> dict:
    """Lấy số GA4 28 ngày theo trang rồi chụp lại. Lỗi Google thì báo BusinessError, số cũ giữ nguyên."""
    client = get_client(session, user, client_id) if user is not None else session.get(Client, client_id)
    if not client.ga4_property:
        raise BusinessError("NO_GA4", "Chưa điền mã GA4 ở Báo cáo › Nguồn số liệu, nên chưa đọc được lượt vào web và "
                                      "lượt bấm gọi / Zalo theo trang.")
    today = today or datetime.now(VN).date()
    start, end = _range(today)
    g = google or Google.from_db(session)
    value = {"at": (now or datetime.now(timezone.utc)).isoformat(), "range": [start.isoformat(), end.isoformat()],
             "pages": _ga4(g, client.ga4_property, start, end)}
    _save(session, client, value)
    if user is not None:
        audit.log(session, user.id, "post_results.fetch", client.id, so_trang=len(value["pages"]))
    session.commit()
    return value


def snapshot(session: Session, client_id: int) -> dict:
    st = session.get(SyncState, _key(client_id))
    return dict(st.value) if st is not None and isinstance(st.value, dict) else {}


def fetched_at(snap: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(snap.get("at")))
    except ValueError:
        return None


def refresh_due(session: Session, google: Google | None = None, now: datetime | None = None) -> int:
    """Lượt mỗi giờ: khách đang chạy có mã GA4 mà số đã cũ hơn REFRESH_HOURS giờ thì lấy lại. Trả số khách đã lấy."""
    now = now or datetime.now(timezone.utc)
    done = 0
    for c in session.scalars(select(Client).where(Client.status == "ACTIVE", Client.ga4_property != "")).all():
        at = fetched_at(snapshot(session, c.id))
        if at is not None and at > now - timedelta(hours=REFRESH_HOURS):
            continue
        try:
            fetch(session, None, c.id, google=google, now=now)
            done += 1
        except BusinessError:
            session.rollback()
    return done


def _orders(session: Session, client_id: int, start: date, end: date) -> dict[str, list[int]]:
    """Mã sản phẩm (chữ thường) → [số đơn đã chốt có mã đó, doanh thu các dòng hàng đó]."""
    out: dict[str, list[int]] = {}
    for o in session.scalars(select(ErpOrder).where(
            ErpOrder.client_id == client_id, ErpOrder.kind == "DON", ErpOrder.status.in_(COUNTED_STATUSES),
            ErpOrder.order_date >= start, ErpOrder.order_date <= end)):
        seen = set()
        for ln in o.lines or []:
            code = str((ln or {}).get("ma") or "").strip().lower()
            if not code:
                continue
            b = out.setdefault(code, [0, 0])
            if code not in seen:
                b[0] += 1
                seen.add(code)
            tien = (ln or {}).get("tien")
            b[1] += int(tien) if isinstance(tien, (int, float)) and not isinstance(tien, bool) else 0
    return out


@dataclass
class Row:
    item: WebItem
    kind: str
    path: str
    impr: int = 0
    clicks: int = 0
    pos: float | None = None
    visits: int = 0
    calls: int = 0
    zalo: int = 0
    other: int = 0
    orders: int | None = None      # None: không phải trang sản phẩm có mã, chưa gắn được đơn
    revenue: int = 0
    verdict: str = "CHUA_THAY"

    @property
    def contacts(self) -> int:
        return self.calls + self.zalo + self.other


def verdict(r: Row) -> str:
    if r.contacts or r.orders:
        return "RA_KHACH"
    if max(r.clicks, r.visits) >= READ_MIN:
        return "CO_DOC"
    if r.impr >= SEEN_MIN:
        return "IT_BAM"
    return "CHUA_THAY"


@dataclass
class Result:
    rows: list[Row]
    at: datetime | None
    range: tuple[date, date]
    has_ga4: bool
    counts: dict[str, int]
    total: dict[str, int]


def build(session: Session, client: Client, today: date | None = None) -> Result:
    today = today or datetime.now(VN).date()
    snap = snapshot(session, client.id)
    try:
        rng = (date.fromisoformat(snap["range"][0]), date.fromisoformat(snap["range"][1]))
    except (KeyError, IndexError, TypeError, ValueError):
        rng = _range(today)
    pages = snap.get("pages") if isinstance(snap.get("pages"), dict) else {}
    orders = _orders(session, client.id, *rng)
    rows = []
    for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind.in_(list(KINDS)),
                                                   WebItem.link != "").order_by(WebItem.id)):
        gsc, path = w.gsc or {}, path_of(w.link)
        ga = pages.get(path) or {}
        r = Row(w, KINDS[w.kind], path, impr=int(gsc.get("impr") or 0), clicks=int(gsc.get("clicks") or 0),
                pos=round(float(gsc["pos"]), 1) if isinstance(gsc.get("pos"), (int, float)) and gsc.get("pos") else None,
                visits=int(ga.get("vao") or 0), calls=int(ga.get("goi") or 0), zalo=int(ga.get("zalo") or 0),
                other=int(ga.get("khac") or 0))
        if w.kind == "product" and (w.sku or "").strip():
            n, money = orders.get(w.sku.strip().lower(), [0, 0])
            r.orders, r.revenue = n, money
        r.verdict = verdict(r)
        rows.append(r)
    order = list(VERDICTS)
    rows.sort(key=lambda r: (order.index(r.verdict), -(r.contacts + (r.orders or 0)), -max(r.clicks, r.visits), -r.impr))
    counts = {k: sum(1 for r in rows if r.verdict == k) for k in VERDICTS}
    total = {"clicks": sum(r.clicks for r in rows), "visits": sum(r.visits for r in rows),
             "contacts": sum(r.contacts for r in rows), "orders": sum(r.orders or 0 for r in rows)}
    return Result(rows, fetched_at(snap) if snap else None, rng, bool(client.ga4_property), counts, total)
