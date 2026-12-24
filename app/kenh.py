"""Báo cáo hợp nhất + lịch đa kênh + mức tự động từng kênh (lộ trình kênh 2027, T7–T9; làm sớm 11/12/2026).

Không viết lại trang nào: báo cáo tháng (app/reports.py) gọi month() để chụp thêm phần "Theo kênh" vào monthly_reports,
trang Lịch đa kênh chỉ đọc lại bài / lượt đăng / video / thư / chiến dịch đã có, trang Tự động gọi levels().
Kênh chưa nối thì ghi "chưa nối" chứ không ẩn, để anh thấy còn thiếu gì.

Trọng tâm (đánh giá 09/12/2026): tỷ lệ đơn biết nguồn. Đơn "biết nguồn" là đơn quy thuộc mức A, B hoặc C (app/orders.py);
mức D là chưa rõ.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (CHANNELS, COUNTED_STATUSES, GBP_STATUSES, LEAD_CHANNELS, SHORT_VIDEO_CHANNELS, Attribution, Campaign,
                     Client, ContentItem, EmailCampaign, ErpOrder, Lead, Listing, Publication, ShortVideo, WebConnection)

VN = timezone(timedelta(hours=7))
KNOWN = ("A_TRUC_TIEP", "B_QUY_TAC", "C_KENH")
GOAL_PCT = 80          # mục tiêu: 8/10 đơn biết nguồn
MARKET = {"SHOPEE": "SHOPEE", "TIKTOK": "TIKTOK"}

# Thang mức tự động (bản lộ trình anh duyệt 09/12/2026)
LEVELS = {"M0": "Chưa có trong app, làm tay ngoài app",
          "M1": "App soạn sẵn, người làm và dán kết quả",
          "M2": "Người duyệt, app tự làm phần còn lại",
          "M3": "App tự làm, báo Zalo trước 24h kèm nút Hoãn",
          "M4": "App tự làm, chỉ báo cáo sau"}


def _span(start: date, end: date) -> tuple[datetime, datetime]:
    return datetime.combine(start, time.min, VN), datetime.combine(end, time.max, VN)


def _pct(part: int, whole: int) -> int | None:
    return round(part * 100 / whole) if whole else None


def _iso_day(raw: str) -> date | None:
    try:
        return datetime.fromisoformat(raw).astimezone(VN).date()
    except (TypeError, ValueError):
        return None


# ---------- Đơn theo nguồn ----------

def order_source(session: Session, client_id: int, start: date, end: date) -> dict:
    """Đơn đã chốt trong kỳ: bao nhiêu đơn biết nguồn, chia theo kênh. Đơn đọc từ sàn tính nguồn là sàn."""
    rows = session.execute(select(ErpOrder, Attribution).outerjoin(Attribution, Attribution.order_id == ErpOrder.id)
                           .where(ErpOrder.client_id == client_id, ErpOrder.kind == "DON",
                                  ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= start,
                                  ErpOrder.order_date <= end)).all()
    by: dict[str, dict] = {}
    known = 0
    for o, a in rows:
        level = a.level if a is not None else "D_CHUA_RO"
        ch = (a.channel if a is not None else "") or o.source or MARKET.get(o.source_system, "")
        if level in KNOWN or ch:
            known += 1
        key = ch or "CHUA_RO"
        b = by.setdefault(key, {"key": key, "kenh": LEAD_CHANNELS.get(key, "Chưa rõ nguồn" if key == "CHUA_RO" else key),
                                "don": 0, "doanh_thu": 0})
        b["don"] += 1
        b["doanh_thu"] += o.net_revenue - o.refunded
    rows_out = sorted(by.values(), key=lambda b: (b["key"] == "CHUA_RO", -b["don"]))
    return {"tong": len(rows), "co_nguon": known, "ty_le": _pct(known, len(rows)), "theo_nguon": rows_out}


def lead_counts(session: Session, client_id: int, start: date, end: date) -> dict:
    from .leads import CALL_PREFIX
    lo, hi = _span(start, end)
    rows = session.execute(select(Lead.channel, Lead.need).where(Lead.client_id == client_id, Lead.at >= lo,
                                                                 Lead.at <= hi)).all()
    by: dict[str, int] = {}
    for ch, _ in rows:
        by[ch] = by.get(ch, 0) + 1
    calls = sum(1 for _, need in rows if (need or "").startswith(CALL_PREFIX))
    theo = [{"kenh": LEAD_CHANNELS.get(k, k), "n": v} for k, v in sorted(by.items(), key=lambda kv: -kv[1])]
    return {"tong": len(rows), "goi": calls, "theo_kenh": theo}


# ---------- Từng kênh ----------

def _pubs(session: Session, client_id: int, channels: tuple[str, ...], lo: datetime, hi: datetime) -> list[Publication]:
    return list(session.scalars(select(Publication).where(Publication.client_id == client_id,
                                                          Publication.channel.in_(channels),
                                                          Publication.status == "DA_DANG",
                                                          Publication.at >= lo, Publication.at <= hi)))


def _row(key: str, name: str, state: str, note: str = "", nums: list | None = None) -> dict:
    """state: NOI (đã nối, app đọc/đăng), TAY (làm tay, có ghi số), CHUA (chưa nối)."""
    return {"key": key, "ten": name, "trang_thai": state, "ghi_chu": note, "so": nums or []}


def channels(session: Session, client: Client, start: date, end: date, data: dict | None = None) -> list[dict]:
    """Một dòng mỗi kênh, kể cả kênh chưa nối. data: số Google đã lấy trong báo cáo (gsc, ga4, reviews) nếu có."""
    from . import email_brevo, facebook, google_business, marketplace
    data = data or {}
    lo, hi = _span(start, end)
    out = []

    # Web + Google tìm kiếm
    web_conn = session.get(WebConnection, client.id)
    nums = [("bài web đã đăng", len(_pubs(session, client.id, ("WEB",), lo, hi)))]
    gsc, ga = data.get("gsc") or {}, data.get("ga4") or {}
    if "cur" in gsc:
        nums.append(("lượt bấm từ Google", gsc["cur"]["clicks"]))
    if "cur" in ga:
        nums.append(("lượt truy cập web", ga["cur"]["sessions"]))
        ct = ga.get("contacts") or {}
        if ct.get("events"):
            for e in ct["events"]:
                nums.append((e["label"].lower(), e["count"]))
    note = "" if (client.gsc_site or client.ga4_property) else "Chưa điền Search Console / GA4 ở Nguồn số liệu."
    out.append(_row("WEB", "Web + Google tìm kiếm", "NOI" if web_conn else "CHUA", note if web_conn else
                    "Chưa nối WordPress (Cài đặt → Kết nối web).", nums))

    # Facebook
    fb = facebook.connection(session, client.id)
    pubs = _pubs(session, client.id, ("FACEBOOK",), lo, hi)
    m = {"reach": 0, "clicks": 0, "reactions": 0, "comments": 0}
    for p in pubs:
        for k in m:
            m[k] += int((p.metrics or {}).get(k) or 0)
    out.append(_row("FACEBOOK", "Facebook Page", "NOI" if facebook.ready(fb) else "CHUA",
                    "" if facebook.ready(fb) else "Chưa nối Page (Uy tín → Facebook).",
                    [("bài đã đăng", len(pubs)), ("tiếp cận", m["reach"]), ("bấm link", m["clicks"]),
                     ("cảm xúc", m["reactions"]), ("bình luận", m["comments"])]))

    # Google Business (Maps)
    gbp = google_business.connection(session, client.id)
    rv = data.get("reviews") or {}
    nums = [("bài Google đã đăng", len(_pubs(session, client.id, ("GOOGLE",), lo, hi)))]
    if rv:
        nums += [("sao", rv["rating"]), ("đánh giá", rv["count"])]
        if rv.get("new") is not None:
            nums.append(("đánh giá mới", rv["new"]))
    if gbp is not None and gbp.status == "SAN_SANG":
        state, note = "NOI", ""
    else:
        state = "TAY" if rv else "CHUA"
        why = GBP_STATUSES.get(gbp.status, gbp.status) if gbp is not None else "chưa nối"
        note = f"Nối API: {why[0].lower() + why[1:]}. Đánh giá ghi tay ở Uy tín → Đánh giá Google, bài Google đăng tay."
    out.append(_row("GOOGLE", "Google Business (Maps)", state, note, nums))

    # Video ngắn
    posts, views = 0, 0
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id, ShortVideo.posts != [])):
        for p in v.posts or []:
            d = _iso_day(p.get("at", ""))
            if d and start <= d <= end:
                posts += 1
                views += int(p.get("views") or 0)
    made = session.scalar(select(func.count()).select_from(ShortVideo).where(ShortVideo.client_id == client.id)) or 0
    out.append(_row("VIDEO", "Video ngắn (TikTok, Reels, Shorts)", "TAY" if made else "CHUA",
                    "App dựng video, người tải về đăng tay rồi dán link + lượt xem." if made
                    else "Chưa làm video nào (Ảnh → Video ngắn).",
                    [("lượt đăng", posts), ("lượt xem đã ghi", views)]))

    # Email
    ec = email_brevo.connection(session, client.id)
    if email_brevo.ready(ec):
        sent = list(session.scalars(select(EmailCampaign).where(EmailCampaign.client_id == client.id,
                                                                EmailCampaign.status == "DA_GUI",
                                                                EmailCampaign.sent_at >= lo, EmailCampaign.sent_at <= hi)))
        st = lambda k: sum(int((c.stats or {}).get(k) or 0) for c in sent)  # noqa: E731
        out.append(_row("EMAIL", "Email (Brevo)", "NOI", "",
                        [("thư đã gửi", len(sent)), ("người nhận", sum(c.recipients for c in sent)),
                         ("mở", st("uniqueViews")), ("bấm", st("uniqueClicks"))]))
    else:
        out.append(_row("EMAIL", "Email (Brevo)", "CHUA",
                        "Chưa nối Brevo (đang tạm ngưng ở bước cài tên miền)." if ec is not None else "Chưa nối Brevo."))

    # Zalo OA + ZNS: chạy ở app quản lý, chưa đẩy số sang app này
    out.append(_row("ZALO_OA", "Zalo OA + ZNS", "CHUA",
                    "Chạy ở app quản lý; số tin ZNS chưa chuyển sang báo cáo này."))

    # Shopee / TikTok Shop
    market_orders = session.scalar(select(func.count()).select_from(ErpOrder).where(
        ErpOrder.client_id == client.id, ErpOrder.source_system.in_(tuple(MARKET)), ErpOrder.kind == "DON",
        ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= start, ErpOrder.order_date <= end)) or 0
    api = [ch for ch in MARKET if marketplace.ready(marketplace.connection(session, client.id, ch))]
    listed = len(_pubs(session, client.id, tuple(MARKET), lo, hi))
    any_file = session.scalar(select(func.count()).select_from(ErpOrder).where(
        ErpOrder.client_id == client.id, ErpOrder.source_system.in_(tuple(MARKET)))) or 0
    state = "NOI" if api else ("TAY" if any_file or listed else "CHUA")
    note = ("Đọc đơn qua API: " + ", ".join(api) + "." if api else
            "Chưa nối API; tải file đơn xuất từ sàn ở Bán hàng → Shopee · TikTok." if state == "TAY" else
            "Chưa có đơn sàn nào; khi có đơn thì tải file đơn từ sàn mỗi tuần.")
    out.append(_row("SAN", "Shopee · TikTok Shop", state, note, [("đơn từ sàn", market_orders), ("tin đăng mới", listed)]))

    # Google Ads
    ads_orders = session.scalar(select(func.count()).select_from(ErpOrder).join(
        Attribution, Attribution.order_id == ErpOrder.id).where(
        ErpOrder.client_id == client.id, Attribution.channel == "ADS", ErpOrder.kind == "DON",
        ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= start, ErpOrder.order_date <= end)) or 0
    ads_leads = session.scalar(select(func.count()).select_from(Lead).where(
        Lead.client_id == client.id, Lead.channel == "ADS", Lead.at >= lo, Lead.at <= hi)) or 0
    out.append(_row("ADS", "Google Ads", "TAY" if ads_orders or ads_leads else "CHUA",
                    "Chưa có tài khoản Ads; khi chạy thử thì ghi nguồn đơn là Google Ads."
                    if not (ads_orders or ads_leads) else "Số ghi theo nguồn Google Ads trên khách hỏi / đơn.",
                    [("khách hỏi", ads_leads), ("đơn", ads_orders)]))
    return out


def month(session: Session, client: Client, cur: tuple[date, date], prev: tuple[date, date], data: dict) -> dict:
    """Phần "Theo kênh" chụp vào báo cáo tháng."""
    now = order_source(session, client.id, *cur)
    before = order_source(session, client.id, *prev)
    leads = lead_counts(session, client.id, *cur)
    leads["prev_tong"] = lead_counts(session, client.id, *prev)["tong"]
    return {"don": {**now, "prev_tong": before["tong"], "prev_co_nguon": before["co_nguon"], "prev_ty_le": before["ty_le"],
                    "muc_tieu": GOAL_PCT},
            "lien_he": leads, "kenh": channels(session, client, *cur, data=data)}


def highlight(k: dict) -> str | None:
    d = (k or {}).get("don") or {}
    if not d.get("tong"):
        return None
    s = f"{d['co_nguon']}/{d['tong']} đơn trong tháng biết khách đến từ đâu ({d['ty_le']}%, mục tiêu {d['muc_tieu']}%)"
    if d.get("prev_ty_le") is not None:
        s += f"; tháng trước {d['prev_ty_le']}%"
    return s + "."


# ---------- Mức tự động từng kênh ----------

@dataclass
class Level:
    key: str              # khớp khóa dòng kênh của báo cáo (WEB, FACEBOOK, GOOGLE...) khi có
    kenh: str
    muc: str              # M0..M4
    tran: str             # mức cao nhất được phép
    viec: str             # đang tự làm gì / còn tay gì
    nang: str = ""        # muốn lên mức sau thì cần gì

    @property
    def y_nghia(self) -> str:
        return LEVELS[self.muc]


def levels(session: Session, client: Client) -> list[Level]:
    """Mức hiện tại đọc từ cài đặt thật (chính sách tự đăng, kết nối), không phải số ghi tay."""
    from . import email_brevo, facebook, google_business, marketplace, team, zalo_article
    a = team.auto(client)
    out: list[Level] = []

    edit = "M3" if a.get("tu_dang") else "M2"
    new = "M3" if a.get("tu_dang") and a.get("tu_dang_moi") else "M2"
    out.append(Level("WEB", "Web: bài sửa, ảnh, link nội bộ", edit, "M4",
                     f"Tự đăng sau {a['cho_sua']} giờ, Zalo báo trước, có Hoãn." if edit == "M3"
                     else "Anh duyệt, app tự đăng lên web.",
                     "" if edit == "M3" else "Bật Tự đăng ở trang Tự động."))
    out.append(Level("WEB_MOI", "Web: bài mới", new, "M3",
                     f"Tự đăng sau {a['cho_moi']} giờ khi đạt {a['diem_moi']} điểm SEO." if new == "M3"
                     else "Anh duyệt, app tự đăng.", "" if new == "M3" else "Bật tự đăng bài mới ở Đội AI."))
    out.append(Level("GIA", "Bài/ảnh có giá, bảo hành, thông số", "M2", "M2",
                     "Luôn chờ anh duyệt tay, dù bật gì.", "Không nâng (trần M2)."))

    fb = facebook.connection(session, client.id)
    if facebook.ready(fb):
        mxh = "M3" if a.get("tu_dang") and a.get("tu_dang_mxh") else "M2"
        out.append(Level("FACEBOOK", "Facebook: bài đăng Page", mxh, "M3",
                         f"Tự lên Page {facebook.post_time_text(client)}, Zalo báo trước." if mxh == "M3"
                         else "Anh duyệt, app tự đăng đúng giờ.", "" if mxh == "M3" else "Bật tự đăng Facebook ở Đội AI."))
        out.append(Level("FB_BL", "Facebook: trả lời bình luận thường", "M4" if fb.auto_reply else "M2", "M4",
                         "Máy tự trả lời; hỏi giá, khiếu nại thì báo anh." if fb.auto_reply
                         else "Máy soạn, anh duyệt.", "" if fb.auto_reply else "Bật ở trang Tự động."))
    else:
        out.append(Level("FACEBOOK", "Facebook", "M0", "M3", "Chưa nối Page.", "Nối Page ở Uy tín → Facebook."))

    linked = {"ZALO": zalo_article.ready(session, client.id), "GOOGLE": google_business.ready(session, client.id) is not None}
    for ch, (key, name) in team.APP_CHANNELS.items():
        if not linked[ch]:
            continue  # chưa nối: dòng kênh bên dưới đã ghi cách nối
        on = bool(a.get("tu_dang") and a.get(key))
        out.append(Level(f"{ch}_BAI", f"{name}: bài đăng", "M3" if on else "M2", "M3",
                         f"Tự duyệt sau {a['cho_moi']} giờ, tự lên {name} đúng ngày, Zalo báo trước." if on
                         else "Anh duyệt, app tự đăng đúng ngày.", "" if on else f"Bật ô bài {name} ở trang Tự động."))

    gbp = google_business.connection(session, client.id)
    if gbp is not None and gbp.status == "SAN_SANG":
        out.append(Level("GOOGLE", "Google Business: trả lời đánh giá", "M2", "M2", "App đọc đánh giá, soạn trả lời, anh duyệt.",
                         "Không nâng (tin gửi khách, trần M2)."))
    else:
        out.append(Level("GOOGLE", "Google Business: trả lời đánh giá", "M1", "M2",
                         "Dán đánh giá vào app, máy soạn trả lời, người dán lên Maps. Bài Google đăng tay.",
                         "Chờ Google duyệt quyền API rồi nối ở Uy tín → Google Business."))

    ec = email_brevo.connection(session, client.id)
    out.append(Level("EMAIL", "Email khách đồng ý nhận tin", "M2" if email_brevo.ready(ec) else "M0", "M2",
                     "Soạn thư, Chủ duyệt, app gửi qua Brevo." if email_brevo.ready(ec) else "Chưa nối Brevo.",
                     "" if email_brevo.ready(ec) else "Cài xong Brevo (tên miền + người gửi) ở Bán hàng → Email."))
    out.append(Level("ZALO_OA", "Zalo OA + ZNS (nhắc mực, hỏi thăm)", "M0", "M2",
                     "Làm ở app quản lý, chưa gửi qua API.",
                     "Có OA gói Tăng trưởng + mẫu ZNS được duyệt. ZNS nhắc mực lên M3 thì anh quyết ở T5/2027."))
    out.append(Level("ZALO_CN", "Zalo cá nhân", "M1", "M1", "App quản lý soạn tin, người bấm gửi.",
                     "Không nâng: Zalo cá nhân không có API chính thức."))
    vids = session.scalar(select(func.count()).select_from(ShortVideo).where(ShortVideo.client_id == client.id)) or 0
    out.append(Level("VIDEO", "Video ngắn", "M1" if vids else "M0", "M2",
                     "App dựng video từ clip thật, người tải về đăng tay, dán link." if vids else "Chưa làm video nào.",
                     "Đăng qua API khi có (TikTok, Reels)."))
    api = [ch for ch in MARKET if marketplace.ready(marketplace.connection(session, client.id, ch))]
    out.append(Level("SAN", "Shopee · TikTok Shop", "M1", "M2",
                     ("Đơn đọc tự động mỗi giờ; " if api else "Đơn nhập bằng file; ") + "tin đăng soạn sẵn, người đăng tay.",
                     "" if api else "Đăng ký nhà phát triển khi sàn mở API cho shop."))
    out.append(Level("ADS", "Google Ads", "M0", "M1", "Chưa chạy.", "Tạo tài khoản, chạy thử 3 tuần."))
    out.append(Level("BAO_CAO", "Báo cáo tháng", "M2", "M2", "Bấm Lấy số liệu là app gom mọi kênh; Chủ xem rồi mới gửi link khách.",
                     "Không nâng (gửi khách là tin gửi khách)."))
    return out


# ---------- Lịch đa kênh ----------

CAL_KINDS = {"WEB": "Web", "FACEBOOK": "Facebook", "GOOGLE": "Google", "ZALO": "Zalo", "VIDEO": "Video",
             "EMAIL": "Email", "SAN": "Sàn", "CD": "Chiến dịch"}


@dataclass
class CalItem:
    day: date
    kind: str             # CAL_KINDS
    title: str
    state: str            # chữ trạng thái
    url: str
    done: bool = False    # đã đăng / đã gửi


@dataclass
class CalDay:
    day: date
    items: list[CalItem] = field(default_factory=list)


def video_state(v: ShortVideo, labels: dict) -> str:
    """Chữ trạng thái mục video trên Lịch: chờ kịch bản → chờ quay / làm → đã tải lên → đã duyệt → đã đăng."""
    if v.kind == "THANH" and v.status in ("NHAP", "CHO_DUYET"):
        return "Đã tải lên, chờ duyệt" if v.status == "CHO_DUYET" else "Đã tải lên, cần sửa"
    return labels.get(v.status, v.status)


def calendar(session: Session, client: Client, first: date) -> tuple[list[CalDay], dict[str, int]]:
    """Mọi thứ lên kênh trong tháng, gom theo ngày. Bài có lượt đăng thì lấy ngày đăng, chưa đăng thì ngày dự kiến."""
    from .models import CONTENT_STATUSES, EMAIL_CAMPAIGN_STATUSES, SHORT_VIDEO_STATUSES
    last = first.replace(day=monthrange(first.year, first.month)[1])
    lo, hi = _span(first, last)
    items: list[CalItem] = []

    posted: dict[int, date] = {}
    for cid, at in session.execute(select(Publication.content_id, func.max(Publication.at)).where(
            Publication.client_id == client.id, Publication.content_id.is_not(None), Publication.status == "DA_DANG")
            .group_by(Publication.content_id)):
        posted[cid] = at.astimezone(VN).date()
    q = select(ContentItem).where(ContentItem.client_id == client.id, ContentItem.status != "DROPPED")
    ids = [cid for cid, d in posted.items() if first <= d <= last]
    q = q.where((ContentItem.planned_date.between(first, last)) | (ContentItem.id.in_(ids or [-1])))
    for it in session.scalars(q):
        d = posted.get(it.id) or it.planned_date
        if d is None or not (first <= d <= last):
            continue
        done = it.id in posted and posted[it.id] == d
        items.append(CalItem(d, it.channel if it.channel in CHANNELS else "WEB", it.title,
                             "Đã đăng" if done else CONTENT_STATUSES.get(it.status, it.status), f"/bai/{it.id}", done))

    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id, ShortVideo.status != "BO")):
        shown = False
        for p in v.posts or []:
            d = _iso_day(p.get("at", ""))
            if d and first <= d <= last:
                shown = True
                views = int(p.get("views") or 0)
                state = "Đã đăng " + SHORT_VIDEO_CHANNELS.get(p.get("kenh"), p.get("kenh", ""))
                items.append(CalItem(d, "VIDEO", v.title, state + (f" · {views:,} lượt xem".replace(",", ".") if views else ""),
                                     f"/video-ngan/{v.id}", True))
        if shown or v.posts:
            continue
        state = video_state(v, SHORT_VIDEO_STATUSES)
        if v.planned_on is not None:  # ngày dự kiến (kế hoạch video, video thành phẩm, hay anh tự hẹn)
            if first <= v.planned_on <= last:
                items.append(CalItem(v.planned_on, "VIDEO", v.title, state, f"/video-ngan/{v.id}"))
        elif v.status in ("CHO_DUYET", "DA_DUYET"):
            d = (v.approved_at or v.updated_at).astimezone(VN).date()
            if first <= d <= last:
                items.append(CalItem(d, "VIDEO", v.title, state, f"/video-ngan/{v.id}"))

    for c in session.scalars(select(EmailCampaign).where(EmailCampaign.client_id == client.id,
                                                         EmailCampaign.status.in_(("DA_LEN_LICH", "DA_GUI", "CHO_DUYET")))):
        at = c.sent_at or c.scheduled_at
        if at is None or not (lo <= at <= hi):
            continue
        items.append(CalItem(at.astimezone(VN).date(), "EMAIL", c.title, EMAIL_CAMPAIGN_STATUSES.get(c.status, c.status),
                             f"/khach-hang/{client.id}/email/thu/{c.id}", c.status == "DA_GUI"))

    for p, li in session.execute(select(Publication, Listing).join(Listing, Listing.id == Publication.listing_id).where(
            Publication.client_id == client.id, Publication.status == "DA_DANG", Publication.at >= lo, Publication.at <= hi)):
        items.append(CalItem(p.at.astimezone(VN).date(), "SAN", li.title or "Tin đăng sàn",
                             "Đã đăng " + {"SHOPEE": "Shopee", "TIKTOK": "TikTok Shop"}.get(li.channel, li.channel),
                             f"/tin-san/{li.id}", True))

    for c in session.scalars(select(Campaign).where(Campaign.client_id == client.id, Campaign.status != "NHAP",
                                                    (Campaign.start_date.between(first, last))
                                                    | (Campaign.end_date.between(first, last)))):
        if first <= c.start_date <= last:
            items.append(CalItem(c.start_date, "CD", f"{c.code} · {c.name}", "Bắt đầu", f"/chien-dich/{c.id}"))
        if first <= c.end_date <= last and c.end_date != c.start_date:
            items.append(CalItem(c.end_date, "CD", f"{c.code} · {c.name}", "Kết thúc", f"/chien-dich/{c.id}"))

    counts: dict[str, int] = {}
    for it in items:
        counts[it.kind] = counts.get(it.kind, 0) + 1
    days: dict[date, CalDay] = {}
    for it in sorted(items, key=lambda i: (i.day, list(CAL_KINDS).index(i.kind), i.title)):
        days.setdefault(it.day, CalDay(it.day)).items.append(it)
    return list(days.values()), counts
