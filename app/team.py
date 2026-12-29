"""Đội AI, đợt 1: Trưởng nhóm theo luật giao việc cho các vai, theo dõi tiến độ, gom về hàng chờ anh duyệt.

Trưởng nhóm KHÔNG tự viết, không tự vẽ, không có quyền duyệt hay đăng. Nó chỉ chọn việc dựa trên số liệu đã có trong app,
gọi đúng các phần đã có (lập lịch, Search Console, Xưởng ảnh, Bộ ảnh sản phẩm) rồi ghi một phiếu cho mỗi việc: vì sao chọn,
kết quả kỳ vọng. Máy Codex/Claude trên Z2 làm như cũ; xong việc nào cũng dừng ở bản nháp chờ người duyệt.

Chạy sáng Thứ 2 cùng n8n lập lịch (POST /n8n/lap-lich) cho tuần kế hoạch, hoặc bấm "Giao việc ngay" ở trang Đội AI.
Mỗi khách phải bật Đội AI; hạn mức tuần chặn việc sinh quá nhiều bản nháp. Chạy lại cùng tuần không tạo thêm phiếu.

Luật chọn việc (đợt 1):
- Nghiên cứu: quét Search Console 28 ngày nếu lần quét trước cũ hơn 20 giờ, báo số gợi ý tối ưu đang có.
- SEO: gợi ý Search Console (từ khóa sát trang 1, ít bấm, bài không hiện) có bài trên web thì chiếm suất "sửa bài cũ" của
  tuần trước tiên; phần còn lại do bộ lập lịch lấp (từ khóa Đã chọn chưa có bài, bài điểm SEO thấp). Số bài theo
  "Bài web mỗi tuần" của khách.
- Sửa bài điểm thấp (22/11/2026): ngoài suất trên, mỗi tuần thêm tối đa "sua" bài cũ điểm SEO dưới 80 cho AI viết lại,
  rải đều Thứ 2–Thứ 7. Bài dưới 50 có lượt hiện Google trước, rồi bài dưới 50, rồi bài 50–79 nhiều lượt hiện. Bài vừa
  sửa trong 90 ngày không lấy lại. Bài sửa đi đường tự đăng sau 24h có Zalo báo + Hoãn, trần 4 bài sửa/ngày
  (10/12/2026: mặc định 14 bài/tuần).
- Thiết kế: bài trên web thiếu ảnh đại diện → AI vẽ ảnh đại diện (tối đa anh_dd/tuần); sản phẩm chưa có bộ ảnh, nhiều
  lượt hiện Google trước → làm Bộ ảnh sản phẩm (tối đa bo_anh/tuần). Từ 29/12/2026 chỉ chọn sản phẩm là máy in
  (app/printer_only.py).
- Mạng xã hội (đợt 3): chia sẻ bài web mới lên Facebook/Zalo và Google Business, giới thiệu sản phẩm (tối đa mxh/tuần);
  mỗi đánh giá Google chưa trả lời một phiếu. Không bao giờ tự đăng.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from . import audit, content, content_plan, opportunities, planner
from .clients import get_client
from .content import _event
from .printer_only import is_printer
from .update_guard import problem
from .errors import BusinessError
from .models import (OPPORTUNITY_KINDS, TEAM_KINDS, Client, ContentItem, ImageJob, MediaProject, ProductSheet,
                     Publication, SeoOpportunity, TeamTask, User, WebConnection, WebItem)
from .web_publish import today_vn

ACTOR = "Trưởng nhóm AI"
# 10/12/2026 tăng tốc: "sua" 7 → 14 bài/tuần (46 bài dưới 50 điểm), "trung" 3 → 6 cặp/tuần.
QUOTA = {"sua": 14, "anh_dd": 3, "bo_anh": 2, "link": 10, "mxh": 3, "trung": 6}   # mặc định mỗi tuần, anh sửa ở trang Đội AI
QUOTA_LABELS = {"sua": "Bài điểm SEO thấp cho AI sửa thêm (ngoài số bài web mỗi tuần)", "anh_dd": "Ảnh đại diện cho bài trên web", "bo_anh": "Bộ ảnh sản phẩm (chỉ máy in)", "link": "Link nội bộ chèn vào bài cũ",
                "mxh": "Bài mạng xã hội (Facebook/Zalo, Google Business)",
                "trung": "Cặp bài trùng chủ đề cho AI xử lý"}
QUOTA_MAX = {"sua": 28, "anh_dd": 10, "bo_anh": 10, "link": 30, "mxh": 14, "trung": 10}
# Vai Mạng xã hội (đợt 3): mỗi vòng = 1 bài Facebook cho từng thứ anh chọn (chia sẻ bài web / giới thiệu sản phẩm xen
# kẽ) rồi 1 bài Google Thứ 7; hết nguồn này thì lấy nguồn kia. Thứ đăng Facebook anh chọn ở trang Đội AI (18/11/2026).
FB_DAYS = (1, 3)              # mặc định Thứ 3, Thứ 5 (0 = Thứ 2 ... 6 = Chủ nhật)
GOOGLE_DAY = 5                # bài Google Business: Thứ 7
# 29/12/2026 (Marketing 2.0 Đợt 2) anh Tuấn chọn giảm bài Facebook: 50 bài đăng 30 ngày gần như không ai tương tác.
# Mỗi tuần (Thứ 2 đến Chủ nhật) tối đa FB_WEEK bài Facebook, TÍNH CẢ bài ONE giao; bài ONE được giữ suất trước, còn dư
# suất mới tới bài app tự soạn. Anh chỉnh ở trang Đội AI (0 = app không tự soạn và không tự đăng bài Facebook của app).
FB_WEEK = 3
FB_WEEK_MAX = 7
# 09/12/2026 anh thôi soạn bài Google Business (bài duyệt rồi không ai đăng). 11/12/2026 anh bật lại: 1 bài thứ 7,
# hiện ở Điều hành với nút Chép + "Đã đăng lên Google" để anh đăng tay (chưa có quyền API Google Business).
GOOGLE_POSTS = True
# Việc người làm theo kế hoạch chiến dịch (video, email, nhắn khách...): anh chốt 11/12/2026 thôi giao vì không có người
# nhận, phiếu dồn không ai đóng. Bài FB + landing của chiến dịch máy vẫn làm như cũ (auto_campaigns). Phiếu VIEC_CD còn mở
# quá hạn CAMPAIGN_JOB_GRACE ngày thì tự đóng (BO).
CAMPAIGN_JOBS = False
CAMPAIGN_JOB_GRACE = 7
WEEKDAYS = ("Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật")
SHARE_DAYS = 30               # chia sẻ bài web cập nhật trong 30 ngày
PRODUCT_REPEAT_DAYS = 60      # một sản phẩm không quảng bá lại trong 60 ngày
REVIEW_DAYS = 14
# Tự đăng có hẹn giờ (anh Tuấn chốt 14/11/2026): tắt mặc định; giờ chờ và điểm SEO tối thiểu chỉnh ở trang Đội AI.
AUTO = {"tu_dang": 0, "tu_dang_moi": 0, "tu_dang_mxh": 0, "tu_dang_oa": 0, "tu_dang_google": 0,
        "cho_sua": 24, "cho_moi": 24, "diem_moi": 75}
AUTO_LABELS = {"cho_sua": "Bài sửa, ảnh đại diện, link nội bộ: tự đăng sau (giờ)",
               "cho_moi": "Bài web mới, bài Facebook, Zalo OA, Google: tự đăng sau (giờ); bài mới phải đạt soát chéo",
               "diem_moi": "Điểm SEO tối thiểu của bài mới (tự đăng luôn cần từ 75)"}
AUTO_RANGE = {"tu_dang": (0, 1), "cho_sua": (4, 240), "cho_moi": (12, 336), "diem_moi": (40, 100)}
# CHUYEN_301: anh Tuấn cho tự duyệt 10/12/2026, cùng giờ chờ bài sửa; rào an toàn ở dup_fix.redirect_block.
AUTO_KINDS = {"BAI_SUA": "cho_sua", "ANH_DD": "cho_sua", "LINK": "cho_sua", "BAI_MOI": "cho_moi", "BAI_MXH": "cho_moi",
              "CHUYEN_301": "cho_sua"}
KINDS_SHORT = {"BAI_SUA": "Bài sửa: ", "BAI_MOI": "Bài mới: ", "ANH_DD": "Ảnh đại diện: ", "LINK": "",
               "BAI_MXH": "Facebook: ", "CHUYEN_301": "Chuyển hướng 301: "}
# Bài Zalo OA / Google Business (24/12/2026 anh Tuấn: "app tự duyệt và tự đăng giống facebook"): cùng loại phiếu BAI_MXH,
# cùng rào của Facebook, mỗi kênh một ô bật riêng. Máy tự DUYỆT khi hết giờ chờ; lượt mỗi giờ của kênh đăng đúng ngày giờ.
APP_CHANNELS = {"ZALO": ("tu_dang_oa", "Zalo OA"), "GOOGLE": ("tu_dang_google", "Google")}
ADOPT_AHEAD_DAYS = 2    # nhận bài ONE giao vào Đội AI sớm hơn giờ chờ chừng này ngày, để kịp báo trước và kịp anh Hoãn
NOTICE_HOURS = 16       # tin Zalo 8:00 / 16:00: báo trước việc sẽ đến hạn trước lần nhắn sau
NOTICE_MIN_HOURS = 4    # Zalo báo (gửi thành công) rồi ít nhất 4 giờ mới được tự đăng (anh chốt 17/11/2026)
# Trần tự đăng mỗi ngày (giờ VN) cho mỗi khách, theo loại việc. Quá trần thì việc đã báo nằm chờ sang ngày sau.
# 10/12/2026: bài sửa 3 → 4/ngày (tăng tốc bài điểm thấp + bài trùng), chuyển hướng 301 tối đa 2/ngày.
# 27/12/2026 anh Tuấn chọn tăng tốc: bài web mới và bài Facebook 1 → 2/ngày (12 bài FB đủ điều kiện xếp hàng gần 2 tuần).
# 29/12/2026 giảm bài Facebook: về lại 1 bài/ngày, cộng trần tuần fb_cap().
DAILY_CAP = {"BAI_MOI": 2, "BAI_SUA": 4, "ANH_DD": 5, "LINK": 5, "BAI_MXH": 1, "ZALO": 1, "GOOGLE": 1, "SAN_PHAM": 1,  # SAN_PHAM: bài có thông số
             "CHUYEN_301": 2}
# 19/12/2026 anh chốt: việc do ONE giao KHÔNG bị trần số lượng (DAILY_CAP). Phiếu mang cờ data["one"] (id mục ONE) là
# việc ONE giao: không bị chặn "chờ lượt" và không tính vào trần của việc thường. Rào an toàn khác giữ nguyên
# (Hoãn, báo Zalo trước, công tắc Dừng, tự dừng khi lỗi, việc phải duyệt tay).
ONE_FLAG = "one"
ADOPT_DAYS = 14         # bài sửa từ "Nên tối ưu" chưa có phiếu: chỉ nhận bài tạo trong chừng này ngày
UNDO_DAYS = 7           # việc Đội AI tự đăng: Chủ bấm Gỡ được trong chừng này ngày
RESCAN_HOURS = 20
FINAL = ("XONG", "BO")
DESIGN_DAYS = 3                               # việc ảnh: hạn 3 ngày sau khi giao
STATUS_ORDER = {"LOI": 0, "CHO_DUYET": 1, "GIAO": 2, "XONG": 3, "BO": 4}


def quota(client: Client) -> dict[str, int]:
    q = dict(QUOTA)
    for k, v in (client.team_quota or {}).items():
        if k in q and isinstance(v, int):
            q[k] = v
    return q


def fb_days(client: Client) -> tuple[int, ...]:
    """Các thứ đăng bài Facebook anh chọn (0 = Thứ 2). Chưa chọn lần nào thì Thứ 3, Thứ 5."""
    raw = (client.team_quota or {}).get("fb_days")
    if not isinstance(raw, list):
        return FB_DAYS
    return tuple(sorted({d for d in raw if isinstance(d, int) and 0 <= d <= 6}))


def mxh_plan(client: Client, n: int) -> list[tuple[str, str, int]]:
    """n suất mạng xã hội đầu của tuần: (nguồn, kênh, thứ). Mỗi vòng: Facebook từng thứ đã chọn, rồi 1 bài Google."""
    days, out, k = fb_days(client), [], 0
    while len(out) < n:
        for d in days:
            out.append(("share" if k % 2 == 0 else "product", "FACEBOOK", d))
            k += 1
        out.append(("share", "GOOGLE", GOOGLE_DAY))
    return out[:n]


def fb_cap(client: Client) -> int:
    """Số bài Facebook tối đa mỗi tuần của khách (tính cả bài ONE giao)."""
    raw = (client.team_quota or {}).get("fb_tuan")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= FB_WEEK_MAX else FB_WEEK


def fb_per_week(client: Client) -> int:
    return min(fb_cap(client), sum(1 for _, ch, _ in mxh_plan(client, quota(client)["mxh"]) if ch == "FACEBOOK"))


def _fb_one(session: Session, client_id: int, week: date) -> int:
    """Bài Facebook ONE giao có ngày dự kiến trong tuần (chưa bỏ): được giữ suất trước."""
    return session.scalar(select(func.count(ContentItem.id)).where(
        ContentItem.client_id == client_id, ContentItem.channel == "FACEBOOK", ContentItem.one_plan_id.is_not(None),
        ContentItem.status != "DROPPED", ContentItem.planned_date >= week,
        ContentItem.planned_date < week + timedelta(days=7))) or 0


def fb_room(session: Session, client: Client, week: date, skip_id: int | None = None) -> int:
    """Còn bao nhiêu suất Facebook cho bài app TỰ SOẠN trong tuần: trần tuần trừ bài ONE giao (giữ suất), trừ bài app
    soạn đã đăng trong tuần hoặc đã duyệt hẹn ngày trong tuần. skip_id: không tính chính bài đang xét."""
    from zoneinfo import ZoneInfo
    vn = ZoneInfo("Asia/Ho_Chi_Minh")
    lo = datetime(week.year, week.month, week.day, tzinfo=vn)
    hi = lo + timedelta(days=7)
    done = {i for i in session.scalars(select(Publication.content_id).join(
        ContentItem, ContentItem.id == Publication.content_id).where(
        Publication.client_id == client.id, Publication.channel == "FACEBOOK", Publication.status == "DA_DANG",
        Publication.at >= lo, Publication.at < hi, ContentItem.one_plan_id.is_(None)))}
    done |= set(session.scalars(select(ContentItem.id).where(
        ContentItem.client_id == client.id, ContentItem.channel == "FACEBOOK", ContentItem.one_plan_id.is_(None),
        ContentItem.status == "APPROVED", ContentItem.planned_date >= week,
        ContentItem.planned_date < week + timedelta(days=7))))
    done.discard(skip_id)
    return fb_cap(client) - _fb_one(session, client.id, week) - len(done)


def _fb_from_form(form: dict) -> dict:
    from .facebook import parse_time
    days = [d for d in range(7) if str(form.get(f"fb_d{d}", "")) in ("1", "on")]
    hm = parse_time(str(form.get("fb_time", "")))
    if hm is None:
        raise BusinessError("BAD_QUOTA", "Giờ đăng Facebook: nhập giờ dạng 19:30 (từ 05:00 đến 23:30).")
    out = {"fb_days": days, "fb_time": f"{hm[0]:02d}:{hm[1]:02d}"}
    if "fb_tuan" in form:
        raw = str(form.get("fb_tuan", "")).strip()
        if not raw.isdigit() or int(raw) > FB_WEEK_MAX:
            raise BusinessError("BAD_QUOTA", f"Bài Facebook tối đa mỗi tuần: nhập số từ 0 đến {FB_WEEK_MAX}.")
        out["fb_tuan"] = int(raw)
    return out


def auto(client: Client) -> dict[str, int]:
    """Chính sách tự đăng đang áp (bảng autopublish_policies có phiên bản, Đợt 4): {tu_dang, cho_sua, cho_moi,
    diem_moi, version}."""
    from . import autopublish_policy
    return autopublish_policy.values(client)


def plan_week_of(today: date) -> date:
    """Tuần kế hoạch: giống bộ lập lịch, sáng Thứ 2 xếp cho tuần sau."""
    return planner.next_monday(today)


@dataclass
class Run:
    client: Client
    week: date
    made: list[TeamTask] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    gsc: dict[int, SeoOpportunity] = field(default_factory=dict)  # bài sửa tạo từ gợi ý Search Console


def _task(session: Session, client: Client, week: date, kind: str, ref: str, title: str, reason: str = "",
          expected: str = "", due: date | None = None, status: str = "GIAO", note: str = "",
          data: dict | None = None) -> TeamTask | None:
    """Ghi phiếu; đã có phiếu cùng việc trong tuần thì trả về None (chạy lại không tạo thừa)."""
    have = session.scalar(select(TeamTask).where(TeamTask.client_id == client.id, TeamTask.week_start == week,
                                                 TeamTask.kind == kind, TeamTask.ref == ref))
    if have is not None:
        return None
    t = TeamTask(client_id=client.id, week_start=week, role=TEAM_KINDS[kind][0], kind=kind, ref=ref,
                 title=title[:300], reason=reason, expected=expected, due=due, status=status, note=note,
                 data=data or {})
    if status in FINAL:
        t.done_at = datetime.now(timezone.utc)
    session.add(t)
    session.flush()
    return t


# ---------- Nghiên cứu ----------

def _research(session: Session, run: Run, today: date) -> None:
    c = run.client
    if not c.gsc_site:
        run.notes.append("Chưa nối Search Console nên vai Nghiên cứu chưa có số liệu Google.")
        return
    fresh = c.gsc_scanned_at and datetime.now(timezone.utc) - c.gsc_scanned_at < timedelta(hours=RESCAN_HOURS)
    if not fresh:
        opportunities.scan(session, c, today=today)
    n = len(opportunities.listing(session, c.id, limit=100))
    status, note = ("LOI", c.gsc_scan_error) if c.gsc_scan_error else ("XONG", f"Đang có {n} gợi ý tối ưu.")
    t = _task(session, c, run.week, "QUET_GSC", "", "Quét Search Console 28 ngày",
              "Mỗi tuần xem lại từ khóa và trang nào đang lên/xuống để giao việc sửa bài.",
              "Danh sách gợi ý tối ưu mới cho SEO.", today, status, note)
    if t:
        run.made.append(t)


# ---------- SEO ----------

def _gsc_reason(o: SeoOpportunity) -> str:
    what = OPPORTUNITY_KINDS.get(o.kind, o.kind)
    what = what[0] if isinstance(what, tuple) else what
    return (f"Search Console 28 ngày: \"{o.query}\" vị trí {o.position:.0f}, {o.impressions} lượt hiện, "
            f"{o.clicks} lượt bấm ({what}).")


def _gsc_update(session: Session, user: User, run: Run) -> None:
    """Gợi ý Search Console có bài trên web chiếm suất sửa bài cũ của tuần (nếu tuần chưa có bài sửa)."""
    c = run.client
    n = c.weekly_posts or 0
    if content_plan.updates_per_week(n) == 0 or session.get(WebConnection, c.id) is None:
        return
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    week_items = [i for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.channel == "WEB",
        ContentItem.planned_date >= run.week, ContentItem.planned_date <= end,
        ContentItem.status != "DROPPED")) if i.purpose != planner.FIX_PURPOSE]
    if len(week_items) >= n or any(i.update_ref for i in week_items):
        return
    busy = {i.update_ref for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED"))}
    for o in sorted(opportunities.listing(session, c.id, limit=100), key=lambda o: -o.impressions):
        if not o.wp_ref or o.wp_ref in busy:
            continue
        kind, wp_id = o.wp_ref.split(":")
        w = session.scalar(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == kind,
                                                 WebItem.wp_id == int(wp_id)))
        if w is None or w.kind != "post" or problem(w.kind, w.link, w.content):
            continue
        slots = planner._slots(run.week, n, {i.planned_date for i in week_items})
        day = slots[len(slots) // 2]
        item = content_plan.create_update_from_web(session, user, c, w, opportunities._keyword_for(session, c.id, o.query),
                                                   opportunities.advice(o), day)
        o.status, o.content_id = "DONE", item.id
        run.gsc[item.id] = o
        session.commit()
        return


def _content_task(session: Session, run: Run, item: ContentItem) -> None:
    o = run.gsc.get(item.id)
    if item.update_ref:
        kind = "BAI_SUA"
        if o is not None:
            reason = _gsc_reason(o)
            expected = (f"Sau 4 tuần: vị trí tốt hơn {o.position:.0f}, nhiều hơn {o.clicks} lượt bấm/28 ngày "
                        f"cho \"{o.query}\".")
        else:
            reason = " ".join(item.request_note.split())[:300] or "Bài cũ trên web cần chuẩn SEO."
            expected = "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console."
    else:
        kind = "BAI_MOI"
        kw = item.keyword
        if kw is not None:
            area = f" ({kw.area})" if kw.area else ""
            reason = f"Từ khóa Đã chọn \"{kw.keyword}\"{area}, web chưa có bài cho từ khóa này."
            expected = f"Có trang cho \"{kw.keyword}\"; sau 4–8 tuần xem lượt hiện trong Search Console."
        else:
            reason, expected = "Bài đã có trong app, chưa xếp ngày.", "Đăng đúng lịch tuần."
    t = _task(session, run.client, run.week, kind, f"content:{item.id}", item.title, reason, expected,
              item.planned_date)
    if t:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS[kind][1]}: {reason}")
        run.made.append(t)


def _seo(session: Session, user: User, run: Run) -> None:
    c = run.client
    if not c.weekly_posts:
        run.notes.append("Khách chưa đặt số bài web mỗi tuần nên vai SEO không có việc.")
        return
    _gsc_update(session, user, run)
    planned = planner.plan_week(session, user, c.id, run.week)
    if planned.missing:
        run.notes.append(f"Thiếu {planned.missing} chủ đề: hết từ khóa Đã chọn, anh vào Từ khóa chọn thêm.")
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    for item in session.scalars(select(ContentItem).where(
            ContentItem.client_id == c.id, ContentItem.channel == "WEB",
            ContentItem.planned_date >= run.week, ContentItem.planned_date <= end,
            ContentItem.status != "DROPPED").order_by(ContentItem.planned_date)):
        _content_task(session, run, item)
    session.commit()


def weak_posts(session: Session, client: Client, today: date) -> list[WebItem]:
    """Bài viết trên web điểm SEO dưới 80 sửa được, theo thứ tự nên sửa trước: dưới 50 có lượt hiện Google, dưới 50,
    50–79 nhiều lượt hiện, rồi điểm thấp trước. Bỏ bài đang có bài cập nhật hoặc vừa sửa trong 90 ngày."""
    from . import link_suggest, seo_score
    from .models import DupFix
    busy = content_plan._recently_updated(session, client.id, today)
    # bài đang nằm trong cặp trùng (chờ AI xem, đang gộp/tách, đã gộp) để phần Bài trùng lo, không viết lại riêng
    for a, b in session.execute(select(DupFix.a_ref, DupFix.b_ref).where(
            DupFix.client_id == client.id, DupFix.status.not_in(("BO_QUA", "DA_GO")))):
        busy |= {a, b}
    rows = []
    for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == "post",
                                                   WebItem.score.is_not(None), WebItem.score < seo_score.GOOD)):
        if f"{w.kind}:{w.wp_id}" in busy or problem(w.kind, w.link, w.content):
            continue
        if not link_suggest.topics(w):  # bài chính sách / lạc ngành (tử vi, AI...): không tốn lượt AI viết lại
            continue
        impr = int((w.gsc or {}).get("impr") or 0)
        rows.append(((w.score >= seo_score.FAIR, impr == 0, -impr, w.score, w.id), w))
    return [w for _k, w in sorted(rows, key=lambda r: r[0])]


def _fix_weak(session: Session, user: User, run: Run, n: int, today: date) -> None:
    """Sửa thêm bài điểm SEO thấp: tối đa n bài/tuần (hạn mức "sua"), rải đều Thứ 2–Thứ 7, không chiếm suất bài mới."""
    from . import seo_score
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    have = [t for t in session.scalars(select(TeamTask).where(TeamTask.client_id == c.id, TeamTask.week_start == run.week,
                                                             TeamTask.kind == "BAI_SUA"))
            if (t.data or {}).get("nguon") == "diem_thap"]
    left = n - len(have)
    if left <= 0:
        return
    days = planner.WEEK_DAYS
    for k, w in enumerate(weak_posts(session, c, today)[:left]):
        day = run.week + timedelta(days=((len(have) + k) * days) // n)
        impr = int((w.gsc or {}).get("impr") or 0)
        seen = f", Google cho hiện {impr} lần/28 ngày" if impr else ""
        why = f"Điểm SEO {w.score}/100{seen}"
        try:
            item = content_plan.create_update_from_web(session, user, c, w, None, why, day)
        except BusinessError as e:
            run.notes.append(f"Không tạo được bài sửa cho \"{w.title}\": {e.message}")
            continue
        item.purpose = planner.FIX_PURPOSE
        _event(item, ACTOR, "Giao việc", f"Sửa bài điểm SEO thấp, xếp ngày {day:%d/%m/%Y}")
        target = "dưới 50" if w.score < seo_score.FAIR else "dưới 80"
        t = _task(session, c, run.week, "BAI_SUA", f"content:{item.id}", item.title,
                  why + f" (bài {target} điểm).",
                  f"Điểm SEO từ 80 trở lên; sau 4 tuần xem lượt hiện trang này trong Search Console (hiện {impr}).",
                  day, data={"nguon": "diem_thap"})
        if t:
            run.made.append(t)
        session.commit()


# ---------- Thiết kế ----------

def _featured(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import studio
    c = run.client
    if n <= 0:
        return
    picks, total = studio.picks_missing_featured(session, user, c.id, "post")
    if not picks:
        return
    try:
        _batch, made, skipped = studio.create_batch_from_web(session, user, c.id, picks[:n], "AI", "MEO")
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        run.notes.append(f"Ảnh đại diện: {e.message}")
        return
    for p in made:
        t = _task(session, c, run.week, "ANH_DD", f"media:{p.id}", p.source_title,
                  f"Bài trên web chưa có ảnh đại diện (còn {total} bài thiếu).",
                  "Bài có ảnh đại diện đúng khung thương hiệu, hiện đẹp khi chia sẻ và trên Google.",
                  today + timedelta(days=DESIGN_DAYS))
        if t:
            run.made.append(t)
    if skipped:
        run.notes.append("Ảnh đại diện bỏ qua: " + "; ".join(skipped[:3]))
    session.commit()


def product_dict(w: WebItem) -> dict:
    """Sản phẩm trên web (đã lấy về) thành dữ liệu Làm bộ ảnh, không gọi web lại."""
    return {"id": str(w.wp_id), "name": w.title, "text": w.content or w.excerpt, "image": w.featured_image,
            "gallery": "\n".join(w.gallery or []), "url": w.link,
            "specs": "\n".join(f"{v} | {lab}" for v, lab in (w.specs or []) if v)}


def _product_sets(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import product_sets
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    have = set(session.scalars(select(ProductSheet.product_ref).where(ProductSheet.client_id == c.id)))
    rows = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "product"))
            if str(w.wp_id) not in have and w.featured_image and is_printer(w)]  # chỉ máy in (anh 29/12/2026)
    rows.sort(key=lambda w: (-int((w.gsc or {}).get("impr") or 0), -(w.modified_at or datetime.min.replace(
        tzinfo=timezone.utc)).timestamp()))
    for w in rows[:n]:
        impr = int((w.gsc or {}).get("impr") or 0)
        reason = (f"Sản phẩm có {impr} lượt hiện Google 28 ngày, chưa có bộ ảnh." if impr
                  else "Sản phẩm mới cập nhật trên web, chưa có bộ ảnh.")
        try:
            sheet = product_sets.create_set(session, user, c.id, product_dict(w))
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            run.notes.append(f"Bộ ảnh {w.title[:60]}: {e.message}")
            continue
        note = ""
        if not sheet.rows:  # bản đã lấy về chưa có thông số: hỏi lại trang sản phẩm trên web
            try:
                product_sets.refill_from_web(session, user, sheet.id)
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                note = e.message
        if sheet.rows:
            reason += (f" Đã điền {len(sheet.rows)} dòng thông số từ web; AI trên Z2 tự đối chiếu và tick Đã xác nhận"
                       " (dòng lệch thì sửa theo web hoặc bỏ, có ghi lý do), ảnh xong thì tự duyệt và đưa lên web.")
        t = _task(session, c, run.week, "BO_ANH", f"sheet:{sheet.id}", w.title, reason,
                  "Trang sản phẩm đủ ảnh sản phẩm + thông số đã được AI đối chiếu với web.",
                  today + timedelta(days=DESIGN_DAYS), note=note)
        if t:
            run.made.append(t)
        session.commit()


def _links(session: Session, user: User, run: Run, n: int, today: date) -> None:
    """Đề xuất chèn link nội bộ (cụm chữ có sẵn trong bài cũ → bài liên quan): gom thành một phiếu mỗi tuần."""
    from . import link_suggest
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    link_suggest.refresh(session, c)
    rows = link_suggest.pending(session, c.id)[:n]
    if not rows:
        return
    t = _task(session, c, run.week, "LINK", "links", f"Chèn {len(rows)} link nội bộ vào bài cũ",
              f"{len(rows)} cụm chữ có sẵn trong bài cũ nói đúng chủ đề bài khác mà chưa dẫn link (ưu tiên bài ít "
              "được trỏ tới).", "Bài mồ côi có thêm đường dẫn từ bài khác, Google hiểu nhóm chủ đề tốt hơn.", today,
              "CHO_DUYET")
    if t:
        t.data, t.ready_at = {"ids": [r.id for r in rows]}, datetime.now(timezone.utc)
        run.made.append(t)
    session.commit()


def _dups(session: Session, run: Run, n: int, today: date) -> None:
    """Bài trùng chủ đề / ăn thịt từ khóa: mỗi cặp một phiếu, máy AI chọn Gộp / Tách hướng / Bỏ qua (app/dup_fix.py)."""
    from . import dup_fix
    for r in dup_fix.queue(session, run.client, n, run.week):
        reason = (f"Google cho hiện cả 2 bài cho \"{r.query}\"." if r.query
                  else f"Tiêu đề giống {round(r.similarity * 100)}%.")
        t = _task(session, run.client, run.week, "BAI_TRUNG", f"dup:{r.id}", f"{r.a_title} ↔ {r.b_title}", reason,
                  "Mỗi chủ đề chỉ còn một bài nhắm tới, Google không phân vân giữa hai bài của mình.", today)
        if t:
            run.made.append(t)
    session.commit()


# ---------- Mạng xã hội (đợt 3) ----------

def _social_links(session: Session, c: Client) -> set[str]:
    return {u.rstrip("/") for u in session.scalars(select(ContentItem.target_url).where(
        ContentItem.client_id == c.id, ContentItem.channel != "WEB", ContentItem.target_url != ""))}


def _share_sources(session: Session, c: Client, today: date) -> list[WebItem]:
    """Bài trên web mới đăng / mới cập nhật chưa có bài mạng xã hội dẫn về: mới nhất trước."""
    since = datetime.combine(today - timedelta(days=SHARE_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    shared = _social_links(session, c)
    rows = session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "post",
                                                 WebItem.link != "", WebItem.modified_at >= since)
                           .order_by(WebItem.modified_at.desc()))
    return [w for w in rows if w.link.rstrip("/") not in shared]


def _product_sources(session: Session, c: Client, today: date) -> list[WebItem]:
    """Sản phẩm nên quảng bá: vừa đưa bộ ảnh lên web trước, rồi nhiều lượt hiện Google; bỏ sản phẩm vừa quảng bá."""
    since = datetime.combine(today - timedelta(days=PRODUCT_REPEAT_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    recent = set(session.scalars(select(ContentItem.product_ref).where(
        ContentItem.client_id == c.id, ContentItem.channel != "WEB", ContentItem.product_ref != "",
        ContentItem.created_at >= since)))
    with_set = {s.product_ref for s in session.scalars(select(ProductSheet).where(ProductSheet.client_id == c.id))
                if (s.extra or {}).get("web")}
    rows = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "product",
                                                              WebItem.link != ""))
            if f"product:{w.wp_id}" not in recent]
    rows.sort(key=lambda w: (str(w.wp_id) not in with_set, -int((w.gsc or {}).get("impr") or 0), w.id))
    return rows


def _queue_write(item: ContentItem) -> None:
    from .models import WRITERS
    if item.ai_status is None and not item.body:
        item.ai_status, item.ai_changed_at = "QUEUED", datetime.now(timezone.utc)
        _event(item, ACTOR, f"Giao {WRITERS[item.client.ai_writer]} viết bài {item.channel.title()}")


def _share(session: Session, user: User, run: Run, w: WebItem, channel: str, day: date) -> TeamTask | None:
    from .models import CHANNELS
    c = run.client
    summary = " ".join((w.excerpt or (w.seo or {}).get("description", "")).split())[:600]
    note = f"Bài {CHANNELS[channel]} giới thiệu bài viết trên web, mời khách bấm đọc: {w.link}"
    if summary:
        note += f"\nTóm tắt bài web: {summary}"
    item = ContentItem(client_id=c.id, title=f"Chia sẻ: {w.title}"[:300], channel=channel, planned_date=day,
                       target_url=w.link, request_note=note + "\nCuối bài ghi đúng link trên, không tự thêm link khác.")
    session.add(item)
    _event(item, ACTOR, "Tạo bài chia sẻ bài web", w.link)
    session.flush()
    _queue_write(item)
    impr = int((w.gsc or {}).get("impr") or 0)
    reason = f"Bài web cập nhật {w.modified_at:%d/%m}, chưa có bài {CHANNELS[channel]} dẫn về." + (
        f" Đang có {impr} lượt hiện Google 28 ngày." if impr else "")
    return _task(session, c, run.week, "BAI_MXH", f"content:{item.id}", item.title, reason,
                 "Thêm lượt đọc bài web từ mạng xã hội; anh duyệt rồi đăng tay (app không tự đăng bài mạng xã hội).", day)


def _promote(session: Session, user: User, run: Run, w: WebItem, day: date) -> TeamTask | None:
    from . import product_post
    c = run.client
    try:
        item = product_post.start(session, user, c.id, w.wp_id, "FACEBOOK", day.isoformat())
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        run.notes.append(f"Quảng bá {w.title[:60]}: {e.message}")
        return None
    _queue_write(item)
    impr = int((w.gsc or {}).get("impr") or 0)
    reason = "Sản phẩm vừa có bộ ảnh trên web" if any(
        (s.extra or {}).get("web") for s in session.scalars(select(ProductSheet).where(
            ProductSheet.client_id == c.id, ProductSheet.product_ref == str(w.wp_id)))) else "Sản phẩm đang bán trên web"
    reason += f", {impr} lượt hiện Google 28 ngày." if impr else ", chưa quảng bá trên mạng xã hội 60 ngày qua."
    return _task(session, c, run.week, "BAI_MXH", f"content:{item.id}", f"Giới thiệu: {w.title}", reason,
                 "Khách trên Facebook/Zalo bấm xem trang sản phẩm; anh duyệt rồi đăng tay.", day)


def _social(session: Session, user: User, run: Run, n: int) -> None:
    c = run.client
    if n <= 0:
        return
    shares = _share_sources(session, c, run.week)
    products = _product_sources(session, c, run.week)
    used = _count(session, c, run.week, "BAI_MXH")
    plan = mxh_plan(c, used + n)
    room = fb_room(session, c, run.week) - (session.scalar(select(func.count(ContentItem.id)).where(
        ContentItem.client_id == c.id, ContentItem.channel == "FACEBOOK", ContentItem.one_plan_id.is_(None),
        ContentItem.status.in_(content.DROPPABLE), ContentItem.planned_date >= run.week,
        ContentItem.planned_date < run.week + timedelta(days=7))) or 0)
    full = False
    for i in range(used, used + n):
        source, channel, weekday = plan[i]
        if channel == "GOOGLE" and not GOOGLE_POSTS:
            continue
        if channel == "FACEBOOK":
            if room <= 0:   # đủ số bài Facebook của tuần (tính cả bài ONE giao): không soạn thêm
                full = True
                continue
            room -= 1
        day = run.week + timedelta(days=weekday)
        if channel == "GOOGLE" and session.scalar(select(ContentItem.id).where(
                ContentItem.client_id == c.id, ContentItem.channel == "GOOGLE", ContentItem.one_plan_id.is_not(None),
                ContentItem.planned_date == day, ContentItem.status != "DROPPED").limit(1)) is not None:
            continue  # ONE đã giao bài Google ngày đó (24/12/2026, mỗi ngày một bài): không soạn thêm bài thứ hai
        order = [source, "product" if source == "share" else "share"]
        t = None
        for src in order:
            if src == "share" and shares:
                t = _share(session, user, run, shares.pop(0), channel, day)
            elif src == "product" and products:
                if channel != "FACEBOOK":   # suất Google hết bài web để chia sẻ: bài giới thiệu là bài Facebook
                    if room <= 0:
                        full = True
                        continue
                    room -= 1
                t = _promote(session, user, run, products.pop(0), day)
            if t:
                break
        if t is None:
            if not shares and not products:
                run.notes.append("Mạng xã hội: hết bài web mới và sản phẩm cần quảng bá cho tuần này.")
                break
            continue
        run.made.append(t)
        session.commit()
    if full:
        run.notes.append(f"Facebook: tuần này đã đủ {fb_cap(c)} bài (tính cả bài ONE giao), không soạn thêm.")


def _reviews(session: Session, run: Run, today: date) -> None:
    """Đánh giá Google anh dán vào app (máy trên Z2 soạn trả lời): mỗi đánh giá một phiếu để theo dõi tới khi đăng."""
    from .models import ReviewReply
    c = run.client
    since = datetime.combine(today - timedelta(days=REVIEW_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    have = set(session.scalars(select(TeamTask.ref).where(TeamTask.client_id == c.id, TeamTask.kind == "DANH_GIA")))
    for r in session.scalars(select(ReviewReply).where(ReviewReply.client_id == c.id,
                                                       ReviewReply.status != "DA_DANG",
                                                       ReviewReply.created_at >= since).order_by(ReviewReply.id)):
        ref = f"review:{r.id}"
        if ref in have:
            continue
        who = r.author or "Khách"
        t = _task(session, c, run.week, "DANH_GIA", ref, f"Trả lời đánh giá {r.stars} sao của {who}"[:300],
                  f"Đánh giá Google {r.stars} sao chưa trả lời." + (" Đánh giá thấp: trả lời sớm, mời liên hệ."
                                                                     if r.stars <= 3 else ""),
                  "Khách thấy cửa hàng trả lời; anh đọc, sửa rồi chép lên Google và bấm Đã đăng.", today + timedelta(days=2))
        if t:
            run.made.append(t)
    session.commit()


# ---------- Chạy ----------

# ---------- Giám đốc chiến dịch (Growth OS Đợt 3) ----------

def _campaign_jobs(session: Session, run: Run) -> None:
    """Mỗi dòng kế hoạch đã duyệt của tuần này thành một phiếu. Chiến dịch tạm dừng thì không giao việc mới."""
    from . import campaign_ai
    from .models import Campaign
    if not CAMPAIGN_JOBS:
        return
    for c in session.scalars(select(Campaign).where(Campaign.client_id == run.client.id, Campaign.status == "DANG_CHAY")
                             .order_by(Campaign.id)):
        if c.paused:
            run.notes.append(f"Chiến dịch {c.code} đang tạm dừng: không giao việc mới.")
            continue
        plan = None
        for i, row in campaign_ai.weekly_rows(session, c, run.week):
            from .campaigns import PLAN_CHANNELS, approved_plan
            plan = plan or approved_plan(session, c)
            chan = PLAN_CHANNELS.get(row.get("channel", ""), "")
            t = _task(session, run.client, run.week, "VIEC_CD", f"cd:{c.id}:{i}",
                      f"{c.code}: {row['title']}" + (f" ({chan})" if chan else ""),
                      f"Kế hoạch chiến dịch {c.code} bản {plan.version} đã duyệt, {row['when']}.",
                      "Làm xong trong tuần; bài đăng vẫn qua duyệt như thường, đăng xong dán link.",
                      run.week + timedelta(days=6), data={"campaign_id": c.id, "channel": row.get("channel", "")})
            if t:
                run.made.append(t)


def finish(session: Session, user: User, task_id: int) -> TeamTask:
    """Phiếu việc chiến dịch: người làm bấm Xong (máy không tự biết việc ngoài app đã xong chưa)."""
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    if t.kind != "VIEC_CD":
        raise BusinessError("INVALID", "Phiếu này tự theo bài / ảnh, không bấm Xong tay.", status=400)
    t.status, t.note, t.done_at = "XONG", f"{user.full_name} báo xong.", datetime.now(timezone.utc)
    session.commit()
    return t


def run_client(session: Session, user: User, client_id: int, today: date | None = None, force: bool = False) -> Run:
    """Trưởng nhóm giao việc tuần kế hoạch cho một khách. Đội AI tắt thì không làm gì (trừ khi bấm tay, force)."""
    c = get_client(session, user, client_id)
    today = today or today_vn()
    run = Run(c, plan_week_of(today))
    if not (c.team_on or force):
        return run
    q = quota(c)
    _research(session, run, today)
    _seo(session, user, run)
    _featured(session, user, run, q["anh_dd"] - _count(session, c, run.week, "ANH_DD"), today)
    _product_sets(session, user, run, q["bo_anh"] - _count(session, c, run.week, "BO_ANH"), today)
    _links(session, user, run, q["link"], today)
    _dups(session, run, q["trung"] - _count(session, c, run.week, "BAI_TRUNG"), today)
    _fix_weak(session, user, run, q["sua"], today)  # sau Bài trùng: bài đang trong cặp trùng không sửa riêng
    _social(session, user, run, q["mxh"] - _count(session, c, run.week, "BAI_MXH"))
    _reviews(session, run, today)
    _campaign_jobs(session, run)
    audit.log(session, user.id, "team.run", c.id, week=run.week.isoformat(), tasks=[t.id for t in run.made])
    session.commit()
    return run


def _count(session: Session, c: Client, week: date, kind: str) -> int:
    return len(session.scalars(select(TeamTask.id).where(TeamTask.client_id == c.id, TeamTask.week_start == week,
                                                         TeamTask.kind == kind)).all())


def run_all(session: Session, owner: User, today: date | None = None) -> list[Run]:
    ids = list(session.scalars(select(Client.id).where(Client.status == "ACTIVE", Client.team_on).order_by(Client.code)))
    return [run_client(session, owner, cid, today) for cid in ids]


# ---------- Theo dõi ----------

def _media_state(p: MediaProject) -> tuple[str, str]:
    from .studio import ready_to_send
    from .studio_auto import busy
    if p.status == "DONE":
        return "XONG", ""
    if any(j.status == "FAILED" for j in p.image_jobs) and not p.assets:
        return "LOI", next((j.error for j in p.image_jobs if j.status == "FAILED"), "")[:300]
    if p.ai_status == "FAILED":
        return "LOI", p.ai_error
    if p.status in ("TEAM_OK", "CLIENT_REVIEW", "CHANGES") or (ready_to_send(p) and not busy(p)):
        return "CHO_DUYET", ""
    return "GIAO", ""


def _state(session: Session, t: TeamTask) -> tuple[str, str]:
    kind, _, rid = t.ref.partition(":")
    if kind != "links" and not rid.isdigit():
        return t.status, t.note
    if kind == "content":
        i = session.get(ContentItem, int(rid))
        if i is None:
            return "BO", "Bài đã bị xóa."
        if i.status == "DROPPED":
            return "BO", "Bài đã bỏ."
        if i.status in ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"):
            return "XONG", ""
        if i.ai_status == "FAILED":
            return "LOI", i.ai_error[:300]
        qc = (i.qc or {}).get("status", "")
        if qc in ("CHO", "DANG", "VIET_LAI"):
            from .cross_check import QC_STATUSES
            return "GIAO", QC_STATUSES[qc]
        if i.status in ("DRAFT", "TEAM_OK", "CLIENT_REVIEW", "CHANGES") and i.ai_status is None:
            if qc == "KHONG_DAT":
                return "CHO_DUYET", "Chưa đạt soát chéo: " + "; ".join((i.qc.get("notes") or [])[:3])
            if qc == "DAT":
                return "CHO_DUYET", f"Đạt soát chéo, điểm SEO {i.qc.get('score')}/100"
            return "CHO_DUYET", ""
        return "GIAO", ""
    if kind == "media":
        p = session.get(MediaProject, int(rid))
        return ("BO", "Phiếu ảnh đã bị xóa.") if p is None else _media_state(p)
    if kind == "sheet":
        from .product_sets import set_projects
        sheet = session.get(ProductSheet, int(rid))
        if sheet is None:
            return "BO", "Hồ sơ đã bị xóa."
        states = [_media_state(p)[0] for p in set_projects(session, sheet).values()]
        if not states:
            return "LOI", "Chưa tạo được ảnh nào: thiếu ảnh sản phẩm trên web."
        if all(s == "XONG" for s in states):
            return "XONG", ""
        if "CHO_DUYET" in states:
            return "CHO_DUYET", ""
        if "LOI" in states:
            return "LOI", "Có ảnh trong bộ máy làm lỗi."
        return "GIAO", ""
    if kind == "review":
        from .models import ReviewReply
        r = session.get(ReviewReply, int(rid))
        if r is None:
            return "BO", "Đánh giá đã bị xóa."
        return {"CHO_MAY": ("GIAO", "Máy trên Z2 đang soạn trả lời."), "CHO_DUYET": ("CHO_DUYET", ""),
                "DA_DANG": ("XONG", ""), "LOI": ("LOI", r.ai_error[:300])}.get(r.status, (t.status, t.note))
    if kind == "dup":
        from .dup_fix import task_state
        return task_state(session, t)
    if kind == "links":
        from .models import LinkSuggestion
        ids = (t.data or {}).get("ids") or []
        left = session.scalars(select(LinkSuggestion.id).where(LinkSuggestion.id.in_(ids or [0]),
                                                               LinkSuggestion.status == "NEW")).all()
        return ("CHO_DUYET", t.note) if left else ("XONG", t.note)
    return t.status, t.note


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def adopt_update(session: Session, client: Client, item: ContentItem, why: str) -> TeamTask | None:
    """Bài sửa tạo từ gợi ý "Nên tối ưu" (người bấm "Tạo bài cập nhật") vào Đội AI như bài sửa Đội AI giao:
    soát chéo, Zalo báo trước, tự đăng sau giờ chờ bài sửa, trần 3 bài sửa/ngày; giá / bảo hành / thông số vẫn duyệt tay."""
    day = item.planned_date or today_vn()
    t = _task(session, client, _monday(day), "BAI_SUA", f"content:{item.id}", item.title,
              " ".join((why or "").split())[:300] or "Gợi ý Search Console: bài cũ nên tối ưu.",
              "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console.", day,
              data={"nguon": "toi_uu"})
    if t is not None:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS['BAI_SUA'][1]} (từ gợi ý Nên tối ưu), tự đăng theo cấu hình")
    return t


def adopt_manual(session: Session, client: Client, item: ContentItem) -> TeamTask | None:
    """Bài web người tạo tay (Lịch → Thêm bài, Từ khóa → Lên lịch, Kế hoạch, Điểm SEO, dán link trang, Sản phẩm) vào
    Đội AI như bài Đội AI giao: soát chéo, Zalo báo trước, tự đăng theo cấu hình và trần mỗi ngày.
    Giá / bảo hành / thông số vẫn duyệt tay (never_reason), bài mới vẫn qua rào block_reason."""
    day = item.planned_date or today_vn()
    note = " ".join((item.request_note or "").split())[:300]
    if item.update_ref:
        kind = "BAI_SUA"
        reason = note or "Bài cũ trên web anh đưa vào sửa."
        expected = "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console."
    else:
        kind = "BAI_MOI"
        kw = item.keyword
        if kw is not None:
            reason = f"Anh tạo bài cho từ khóa \"{kw.keyword}\"" + (f" ({kw.area})" if kw.area else "") + "."
            expected = f"Có trang cho \"{kw.keyword}\"; sau 4–8 tuần xem lượt hiện trong Search Console."
        else:
            reason, expected = note or "Bài anh tạo trong app.", "Đăng đúng lịch."
    t = _task(session, client, _monday(day), kind, f"content:{item.id}", item.title, reason, expected,
              item.planned_date, data={"nguon": "tay"})
    if t is not None:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS[kind][1]} (bài tạo tay), tự đăng theo cấu hình")
    return t


def _adopt_orphans(session: Session, client_ids: list[int]) -> bool:
    """Bài web chưa có phiếu Đội AI (tạo tay, hoặc tạo lúc Đội AI đang tắt): nhận vào Đội AI để không bài nào nằm
    ngoài luồng. Bài sửa từ "Nên tối ưu" giữ lý do Search Console. Bỏ qua: bài có thể trùng (anh chọn giữ/bỏ), bản sửa
    thứ hai cho cùng bài cũ (anh chọn một), đề xuất cập nhật trang sản phẩm (chép tay wp-admin), bài cũ hơn ADOPT_DAYS."""
    from .models import SeoOpportunity
    from .opportunities import advice, pending_update
    from .product_post import is_proposal_only
    rows = session.execute(select(ContentItem, SeoOpportunity).outerjoin(
        SeoOpportunity, SeoOpportunity.content_id == ContentItem.id).join(Client, Client.id == ContentItem.client_id).where(
        ContentItem.client_id.in_(client_ids), Client.team_on, ContentItem.channel == "WEB",
        ContentItem.status.in_(("IDEA", "DRAFT", "TEAM_OK")), ContentItem.dup_note == "",
        ContentItem.created_at >= datetime.now(timezone.utc) - timedelta(days=ADOPT_DAYS),
        ~select(TeamTask.id).where(TeamTask.client_id == ContentItem.client_id,
                                   TeamTask.ref == func.concat("content:", ContentItem.id)).exists())
        .order_by(ContentItem.id)).all()
    made, seen = False, set()
    for item, o in rows:
        if item.id in seen or is_proposal_only(item):
            continue
        seen.add(item.id)
        if item.update_ref and pending_update(session, item.client_id, item.update_ref, exclude=item.id) is not None:
            continue
        client = session.get(Client, item.client_id)
        t = adopt_update(session, client, item, advice(o)) if o is not None and item.update_ref else \
            adopt_manual(session, client, item)
        made = made or t is not None
    if made:
        session.commit()
    return made


def adopt_ahead(client: Client) -> int:
    """Bài Zalo OA / Google ONE giao vào Đội AI trước ngày đăng chừng này ngày (giờ chờ + ADOPT_AHEAD_DAYS)."""
    return -(-auto(client)["cho_moi"] // 24) + ADOPT_AHEAD_DAYS


def _adopt_one_social(session: Session, client_ids: list[int], today: date | None = None) -> bool:
    """Bài Zalo OA / Google Business ONE giao, kênh đã bật tự đăng: thành phiếu BAI_MXH để chờ giờ, báo Zalo trước, Hoãn
    được như bài Facebook. ONE giao cả tháng một lúc nên chỉ nhận bài sắp tới ngày; bài đã qua ngày thì để người xem."""
    today, made = today or today_vn(), False
    for c in session.scalars(select(Client).where(Client.id.in_(client_ids), Client.team_on)).all():
        a = auto(c)
        channels = [ch for ch, (key, _) in APP_CHANNELS.items() if a["tu_dang"] and a[key]]
        if not channels:
            continue
        for item in session.scalars(select(ContentItem).where(
                ContentItem.client_id == c.id, ContentItem.channel.in_(channels), ContentItem.one_plan_id.is_not(None),
                ContentItem.status.in_(("IDEA", "DRAFT", "TEAM_OK")),
                ContentItem.planned_date.between(today, today + timedelta(days=adopt_ahead(c))),
                ~select(TeamTask.id).where(TeamTask.client_id == c.id,
                                           TeamTask.ref == func.concat("content:", ContentItem.id)).exists())
                .order_by(ContentItem.planned_date, ContentItem.id)).all():
            name = APP_CHANNELS[item.channel][1]
            t = _task(session, c, _monday(item.planned_date), "BAI_MXH", f"content:{item.id}", item.title,
                      f"ONE giao bài {name} ngày {item.planned_date:%d/%m}.", f"Có bài {name} đúng ngày trong kế hoạch.",
                      item.planned_date, data={ONE_FLAG: item.one_plan_id})
            if t is not None:
                _event(item, ACTOR, "Giao việc", f"Bài {name} ONE giao, tự đăng theo cấu hình")
                made = True
    if made:
        session.commit()
    return made


def _close_stale_jobs(session: Session, client_ids: list[int], today: date | None = None) -> bool:
    """Phiếu việc chiến dịch (người làm) quá hạn CAMPAIGN_JOB_GRACE ngày mà không ai bấm Xong: tự đóng."""
    limit = (today or today_vn()) - timedelta(days=CAMPAIGN_JOB_GRACE)
    rows = session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.kind == "VIEC_CD",
                                                  TeamTask.status.not_in(FINAL), TeamTask.due.is_not(None),
                                                  TeamTask.due <= limit)).all()
    for t in rows:
        t.status, t.done_at = "BO", datetime.now(timezone.utc)
        t.note = f"Quá hạn {CAMPAIGN_JOB_GRACE} ngày, không ai báo xong: tự đóng (anh chốt 11/12/2026)."
    return bool(rows)


def refresh(session: Session, client_ids: list[int]) -> None:
    """Cập nhật trạng thái phiếu theo bài / phiếu ảnh thật (gọi khi mở trang và khi n8n hỏi việc)."""
    if not client_ids:
        return
    from .dup_fix import advance
    advance(session, client_ids)  # bài gộp đã thay xong: sinh phiếu chuyển hướng 301 chờ anh duyệt
    _adopt_orphans(session, client_ids)
    _adopt_one_social(session, client_ids)
    changed = _close_stale_jobs(session, client_ids)
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.status.not_in(FINAL))):
        status, note = _state(session, t)
        if (status, note) != (t.status, t.note):
            if status == "CHO_DUYET" and t.status != "CHO_DUYET":
                t.ready_at, t.notified_at = datetime.now(timezone.utc), None  # bắt đầu tính giờ chờ duyệt
            elif status != "CHO_DUYET":
                t.ready_at = t.notified_at = None
            t.status, t.note = status, note
            t.done_at = datetime.now(timezone.utc) if status in FINAL else None
            changed = True
    if changed:
        session.commit()


def late(t: TeamTask, today: date) -> bool:
    return t.status in ("GIAO", "LOI") and t.due is not None and t.due < today


def tasks(session: Session, client_id: int, week: date) -> list[TeamTask]:
    return sorted(session.scalars(select(TeamTask).where(TeamTask.client_id == client_id, TeamTask.week_start == week)),
                  key=lambda t: (STATUS_ORDER.get(t.status, 9), t.due or date.max, t.id))


def weeks(session: Session, client_id: int) -> list[date]:
    return list(session.scalars(select(TeamTask.week_start).where(TeamTask.client_id == client_id).distinct()
                                .order_by(TeamTask.week_start.desc()).limit(12)))


def counts(session: Session, client_ids: list[int], today: date) -> dict[str, int]:
    """Đếm phiếu đang mở (mọi tuần) cho trang Việc hôm nay và tin Zalo."""
    out = {"CHO_DUYET": 0, "LOI": 0, "TRE": 0}
    if not client_ids:
        return out
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.status.not_in(FINAL))):
        if t.status in out:
            out[t.status] += 1
        if late(t, today):
            out["TRE"] += 1
    return out


def _auto_from_form(form: dict) -> dict:
    a = {"tu_dang": 1 if str(form.get("tu_dang", "")) in ("1", "on") else 0,
         "tu_dang_moi": 1 if str(form.get("tu_dang_moi", "")) in ("1", "on") else 0,
         "tu_dang_mxh": 1 if str(form.get("tu_dang_mxh", "")) in ("1", "on") else 0}
    for key, _ in APP_CHANNELS.values():
        a[key] = 1 if str(form.get(key, "")) in ("1", "on") else 0
    for k, label in AUTO_LABELS.items():
        raw, (lo, hi) = str(form.get(k, AUTO[k])).strip(), AUTO_RANGE[k]
        if not raw.isdigit() or not lo <= int(raw) <= hi:
            raise BusinessError("BAD_QUOTA", f"{label}: nhập số từ {lo} đến {hi}.")
        a[k] = int(raw)
    return a


def save_auto(session: Session, user: User, client_id: int, form: dict) -> Client:
    """Chính sách tự đăng của một khách (trang Tự động). Mỗi lần đổi là một phiên bản mới."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đổi cài đặt tự đăng.", status=403)
    c = get_client(session, user, client_id)
    a = _auto_from_form(form)
    from . import autopublish_policy
    autopublish_policy.save(session, user, c, bool(a["tu_dang"]), a["cho_sua"], a["cho_moi"], a["diem_moi"],
                            new_posts=bool(a["tu_dang_moi"]), social=bool(a["tu_dang_mxh"]),
                            social_oa=bool(a["tu_dang_oa"]), social_google=bool(a["tu_dang_google"]))
    session.commit()
    return c


def save_settings(session: Session, user: User, client_id: int, form: dict) -> Client:
    """Hạn mức tuần của Đội AI. Cài đặt tự đăng nằm ở trang Tự động (save_auto); form cũ còn gửi kèm
    các ô tự đăng (có "cho_sua") thì vẫn lưu như trước."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đổi cài đặt Đội AI.", status=403)
    c = get_client(session, user, client_id)
    q = {}
    cur = quota(c)
    for k in QUOTA:
        raw = str(form.get(k, cur[k])).strip()
        if not raw.isdigit() or int(raw) > QUOTA_MAX[k]:
            raise BusinessError("BAD_QUOTA", f"{QUOTA_LABELS[k]}: nhập số từ 0 đến {QUOTA_MAX[k]}.")
        q[k] = int(raw)
    a = _auto_from_form(form) if "cho_sua" in form else None
    fb = _fb_from_form(form) if "fb_time" in form else {}
    weekly = str(form.get("weekly_posts", "")).strip()
    if not weekly.isdigit() or int(weekly) > 14:
        raise BusinessError("BAD_QUOTA", "Bài web mỗi tuần: nhập số từ 0 đến 14.")
    c.team_quota = {**{k: v for k, v in (c.team_quota or {}).items() if k not in AUTO}, **q, **fb}
    c.weekly_posts = int(weekly)
    if a is not None:
        from . import autopublish_policy
        autopublish_policy.save(session, user, c, bool(a["tu_dang"]), a["cho_sua"], a["cho_moi"], a["diem_moi"],
                                new_posts=bool(a["tu_dang_moi"]), social=bool(a["tu_dang_mxh"]),
                                social_oa=bool(a["tu_dang_oa"]), social_google=bool(a["tu_dang_google"]))
    audit.log(session, user.id, "team.settings", c.id, quota=q, weekly_posts=c.weekly_posts, **fb)
    session.commit()
    return c


def set_on(session: Session, user: User, client_id: int, on: bool) -> Client:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bật/tạm dừng Đội AI.", status=403)
    c = get_client(session, user, client_id)
    c.team_on = on
    audit.log(session, user.id, "team.on" if on else "team.pause", c.id)
    session.commit()
    return c


def skip(session: Session, user: User, task_id: int) -> TeamTask:
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    t.status, t.note, t.done_at = "BO", f"{user.full_name} bỏ phiếu.", datetime.now(timezone.utc)
    session.commit()
    return t


def link(t: TeamTask) -> str:
    kind, _, rid = t.ref.partition(":")
    return {"content": f"/bai/{rid}", "media": f"/xuong-anh/{rid}", "sheet": f"/xuong-anh/bo/{rid}",
            "links": f"/khach-hang/{t.client_id}/lien-ket", "review": f"/khach-hang/{t.client_id}/danh-gia",
            "cd": f"/chien-dich/{rid.partition(':')[0]}", "dup": f"/khach-hang/{t.client_id}/bai-trung"}.get(kind, "")


# ---------- Tự đăng có hẹn giờ (đợt 2) ----------

def wait_hours(session: Session, t: TeamTask, client: Client) -> int | None:
    """Số giờ chờ trước khi tự đăng; None = phiếu này không được tự đăng (anh phải duyệt tay)."""
    key = AUTO_KINDS.get(t.kind)
    if key is None or t.hold or t.status != "CHO_DUYET" or t.ready_at is None:
        return None
    from .autopublish_policy import never_reason
    if never_reason(session, t.ref):  # giá / bảo hành / thông số: luôn chờ anh duyệt tay
        return None
    if t.kind in ("BAI_MOI", "BAI_SUA", "BAI_MXH"):
        item = session.get(ContentItem, int(t.ref.split(":")[1]))
        if item is None or item.status not in ("DRAFT", "TEAM_OK") or item.ai_status:
            return None
        if (item.qc or {}).get("status") == "KHONG_DAT":
            return None
        if block_reason(session, t, item, client):
            return None
    if t.kind == "CHUYEN_301" and _redirect_block(session, t):
        return None
    return auto(client)[key]


def _redirect_block(session: Session, t: TeamTask) -> str:
    from .dup_fix import redirect_block
    from .models import DupFix
    kind, _, rid = t.ref.partition(":")
    r = session.get(DupFix, int(rid)) if kind == "dup" and rid.isdigit() else None
    return "không thấy cặp bài" if r is None else redirect_block(session, r)


def block_reason(session: Session, t: TeamTask, item: ContentItem, client: Client) -> str:
    """Rào chắn tự đăng theo loại việc (Đợt 2 tự đăng hoàn toàn). Trống = qua; có chữ = chờ anh duyệt tay."""
    a = auto(client)
    if t.kind == "BAI_MXH" and item.channel in APP_CHANNELS:
        return _channel_block(session, item, client, a)
    if t.kind == "BAI_MXH":
        from . import facebook
        if not a.get("tu_dang_mxh"):
            return "chưa bật tự đăng Facebook"
        if item.channel != "FACEBOOK":
            return "chỉ bài Facebook tự lên Page"
        if not facebook.ready(facebook.connection(session, client.id)):
            return "chưa nối Facebook Page"
        if not facebook.has_photo(session, item):
            return "chưa có ảnh"
        if not from_one(t) and fb_room(session, client, _monday(today_vn()), skip_id=item.id) <= 0:
            return f"tuần này đã đủ {fb_cap(client)} bài Facebook"
        return ""
    if t.kind != "BAI_MOI":
        return ""
    from . import markdown
    from .autopublish_policy import MIN_SCORE
    from .cross_check import passed
    if not a.get("tu_dang_moi", 1):
        return "chưa bật tự đăng bài mới"
    qc = item.qc or {}
    if not passed(item) or not isinstance(qc.get("score"), int) or qc["score"] < MIN_SCORE:
        return f"chưa đạt soát chéo từ {MIN_SCORE} điểm"
    if not (item.featured_ref or list(item.images) or markdown.image_refs(item.body or "")):
        return "chưa có ảnh"
    if item.dup_note:
        return "có thể trùng bài khác"
    if item.keyword_id is not None and session.scalar(select(ContentItem.id).where(
            ContentItem.client_id == item.client_id, ContentItem.keyword_id == item.keyword_id,
            ContentItem.id != item.id, ContentItem.channel == "WEB",
            ContentItem.status.in_(("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"))).limit(1)) is not None:
        return "trùng từ khóa với bài đã đăng"
    return ""


def _channel_block(session: Session, item: ContentItem, client: Client, a: dict) -> str:
    """Rào của bài Zalo OA / Google Business: ô bật của kênh, kết nối, đúng luật nội dung của kênh, còn kịp ngày, có ảnh."""
    from . import facebook, google_posts, zalo_article
    from .google_business import ready as google_ready
    key, name = APP_CHANNELS[item.channel]
    if not a.get(key):
        return f"chưa bật tự đăng {name}"
    if not (zalo_article.ready(session, client.id) if item.channel == "ZALO" else google_ready(session, client.id)):
        return f"chưa nối {name}"
    if item.channel == "ZALO" and zalo_article.problem(item):
        return "bài Zalo OA không được ghi giá"
    if item.channel == "GOOGLE" and google_posts.too_long(item):
        return f"bài Google dài quá {google_posts.MAX_SUMMARY} ký tự"
    if zalo_article.too_late(item):
        return f"đã qua ngày đăng hơn {zalo_article.LATE_DAYS} ngày"
    if not facebook.has_photo(session, item):
        return "chưa có ảnh"
    return ""


def _item_of(session: Session | None, t: TeamTask) -> ContentItem | None:
    kind, _, rid = t.ref.partition(":")
    return session.get(ContentItem, int(rid)) if session is not None and kind == "content" and rid.isdigit() else None


def cap_key(session: Session, t: TeamTask) -> str:
    """Khóa đếm trần mỗi ngày: bài Zalo OA / Google đếm riêng, không ăn lượt của Facebook."""
    item = _item_of(session, t) if t.kind == "BAI_MXH" else None
    return item.channel if item is not None and item.channel in APP_CHANNELS else t.kind


def short_kind(t: TeamTask) -> str:
    """Chữ đầu dòng trong tin Zalo: loại việc, bài mạng xã hội thì đúng tên kênh."""
    item = _item_of(object_session(t), t) if t.kind == "BAI_MXH" else None
    if item is not None and item.channel in APP_CHANNELS:
        return f"{APP_CHANNELS[item.channel][1]}: "
    return KINDS_SHORT.get(t.kind, "")


def goes_live(t: TeamTask) -> str:
    """Bài Zalo OA / Google: lúc bài thật sự lên kênh ("" = ngay khi duyệt, hoặc việc loại khác)."""
    item = _item_of(object_session(t), t) if t.kind == "BAI_MXH" else None
    if item is None or item.channel not in APP_CHANNELS:
        return ""
    from .facebook import VN
    from .zalo_article import when
    at = when(item)
    return f"lên {APP_CHANNELS[item.channel][1]} {at.astimezone(VN):%H:%M %d/%m}" if at else ""


def _orphan_why(item: ContentItem | None) -> str:
    """Vì sao bài không có phiếu Đội AI (xem _adopt_orphans)."""
    head = "bài anh tạo tay, không do Đội AI giao"
    if item is None:
        return head + " nên không có hẹn tự đăng"
    from .product_post import is_proposal_only
    if item.dup_note:
        return head + ": có thể trùng bài khác, anh giữ thì duyệt tay, không thì bấm Bỏ bài"
    if is_proposal_only(item):
        return head + ": đề xuất trang sản phẩm, duyệt xong chép tay trong wp-admin"
    if item.one_plan_id and item.channel in APP_CHANNELS:
        name = APP_CHANNELS[item.channel][1]
        if not auto(item.client)[APP_CHANNELS[item.channel][0]]:
            return f"chưa bật tự đăng {name} ở trang Tự động"
        if item.planned_date is not None and item.planned_date < today_vn():
            return "đã qua ngày đăng"
        return f"tới trước ngày đăng {adopt_ahead(item.client)} ngày Đội AI mới nhận bài"
    if item.one_plan_id and item.channel == "FACEBOOK":
        return "bài Facebook ONE giao, anh duyệt tay"
    if item.channel != "WEB":
        return head + ": bài mạng xã hội tạo tay, anh duyệt tay"
    created = item.created_at or datetime.now(timezone.utc)
    if created < datetime.now(timezone.utc) - timedelta(days=ADOPT_DAYS):
        return head + f": tạo quá {ADOPT_DAYS} ngày nên không tự nhận, anh duyệt tay hoặc bấm Bỏ bài"
    return head + ", sẽ vào Đội AI ở lượt kiểm tới (mỗi giờ)"


def why_not_auto(session: Session, t: TeamTask | None, client: Client, item: ContentItem | None = None) -> str:
    """Vì sao việc này KHÔNG tự đăng (để ghi trên thẻ Điều hành). Trống = sẽ tự đăng, hoặc lý do đã ghi chỗ khác
    (đã hoãn, giá / bảo hành / thông số)."""
    from .autopublish_policy import never_reason
    if not auto(client)["tu_dang"]:
        return "tự đăng của khách này đang tắt"
    if t is None:
        if item is not None and item.update_ref:
            from .opportunities import pending_update
            other = pending_update(session, item.client_id, item.update_ref, exclude=item.id)
            if other is not None:
                return (f"trùng bản sửa khác cho cùng bài cũ trên web (bài #{other.id}): anh giữ một bài, "
                        "xóa bài kia")
        if not client.team_on:
            return "Đội AI của khách này đang tắt"
        return _orphan_why(item)
    if t.hold or never_reason(session, t.ref):
        return ""
    if AUTO_KINDS.get(t.kind) is None:
        return "loại việc này luôn duyệt tay"
    if t.status != "CHO_DUYET" or t.ready_at is None:
        return ""
    if t.kind in ("BAI_MOI", "BAI_SUA", "BAI_MXH"):
        item = session.get(ContentItem, int(t.ref.split(":")[1]))
        if item is None:
            return ""
        if item.ai_status:
            return "máy đang viết / soát"
        if (item.qc or {}).get("status") == "KHONG_DAT":
            return "không đạt soát chéo"
        return block_reason(session, t, item, client)
    if t.kind == "CHUYEN_301":
        return _redirect_block(session, t)
    return ""


def _need_image(session: Session, t: TeamTask, client: Client) -> None:
    """Phiếu bài chỉ còn vướng "chưa có ảnh": nhờ vẽ ảnh minh họa sát nội dung (anh Tuấn 15/12/2026), vẽ xong lượt sau
    tự đăng như thường. Lỗi thì bỏ qua (phiếu vẫn ghi "chưa có ảnh" chờ anh chọn ảnh)."""
    if t.kind not in ("BAI_MOI", "BAI_MXH") or t.status != "CHO_DUYET" or t.ready_at is None:
        return
    item = session.get(ContentItem, int(t.ref.split(":")[1])) if t.ref.startswith("content:") else None
    if item is None or item.ai_status or item.status not in ("DRAFT", "TEAM_OK"):
        return
    if (item.qc or {}).get("status") == "KHONG_DAT" or block_reason(session, t, item, client) != "chưa có ảnh":
        return
    from .post_image import drawing, queue_draw
    if drawing(item) is not None:
        return
    queue_draw(session, item, ACTOR)
    session.commit()


def due_at(session: Session, t: TeamTask, client: Client) -> datetime | None:
    h = wait_hours(session, t, client)
    return t.ready_at + timedelta(hours=h) if h is not None else None


def _publish(session: Session, owner: User, t: TeamTask, hours: int, version: int = 0,
             now: datetime | None = None) -> None:
    from . import content, link_suggest
    from .studio_auto import approve_publish
    kind, _, rid = t.ref.partition(":")
    if kind == "content":
        item = session.get(ContentItem, int(rid))
        if item is not None and item.product_ref and not item.specs_checked:
            # Đã qua never_reason nên thông số khớp trang sản phẩm trên web: AI đánh dấu thay anh, có ghi lịch sử.
            item.specs_checked = True
            _event(item, ACTOR, "Đã kiểm thông số (AI đối chiếu trang sản phẩm trên web)",
                   "Mọi con số và đơn vị trong bài, ảnh khớp thông số trên web.")
            session.flush()
        # Bài Facebook chỉ lên Page khi phiếu là BAI_MXH (đã qua ô "Bài Facebook cũng tự lên Page"), giờ đăng anh chọn ở trang Đội AI.
        if item is not None and t.kind == "BAI_MXH" and item.channel in APP_CHANNELS:
            _approve_channel(session, owner, item)
        else:
            content.approve_and_publish(session, owner, int(rid), post_social=t.kind == "BAI_MXH")
        item = session.get(ContentItem, int(rid))
        _event(item, ACTOR, "Tự đăng có hẹn giờ", f"Chờ duyệt {hours} giờ, Zalo đã báo trước, anh không hoãn.")
    elif kind == "media":
        approve_publish(session, owner, int(rid))
    elif kind == "links":
        from .models import LinkSuggestion
        ids = list(session.scalars(select(LinkSuggestion.id).where(
            LinkSuggestion.id.in_((t.data or {}).get("ids") or [0]), LinkSuggestion.status == "NEW")))
        if ids:
            link_suggest.apply(session, owner, t.client_id, ids)
    elif kind == "dup" and t.kind == "CHUYEN_301":
        from .dup_fix import approve_redirect
        approve_redirect(session, owner, int(rid))
    t.status, t.done_at = "XONG", now or datetime.now(timezone.utc)  # cùng mốc với trần mỗi ngày
    t.data = {**(t.data or {}), "auto": True, "policy_version": version}
    live = goes_live(t)
    t.note = (f"Đội AI tự duyệt sau {hours} giờ chờ, {live} (chính sách tự đăng phiên bản {version})." if live else
              f"Đội AI tự đăng sau {hours} giờ chờ duyệt (chính sách tự đăng phiên bản {version}).")
    audit.log(session, owner.id, "team.autopublish", t.client_id, task_id=t.id, ref=t.ref, policy_version=version)
    session.commit()


def _approve_channel(session: Session, owner: User, item: ContentItem) -> None:
    """Máy duyệt bài Zalo OA / Google theo chính sách: ghi dấu cho đúng bộ xuất bản vừa duyệt. Lượt mỗi giờ của kênh đăng
    đúng ngày giờ (còn kiểm lại nội dung, ảnh, kết nối; công tắc Dừng giữ lại cả bài máy đã duyệt)."""
    from . import google_posts, zalo_article
    (zalo_article if item.channel == "ZALO" else google_posts).approve_by_policy(session, owner, item)


@dataclass
class AutoRun:
    published: list[TeamTask] = field(default_factory=list)
    upcoming: list[tuple[TeamTask, datetime]] = field(default_factory=list)
    failed: list[TeamTask] = field(default_factory=list)
    capped: list[TeamTask] = field(default_factory=list)       # đến hạn nhưng hôm nay đã đủ trần: để ngày sau
    spec_blocked: list[tuple[TeamTask, str]] = field(default_factory=list)  # bài sản phẩm: thông số lệch web (báo 1 lần)
    newly_notified: list[int] = field(default_factory=list)    # phiếu lượt này mới ghi "đã báo" (chờ Zalo gửi được)
    stopped: str = ""                                          # đang Dừng tự đăng: lý do


def from_one(t: TeamTask) -> bool:
    """Phiếu là việc ONE giao (miễn trần mỗi ngày). Phiếu nhận bài tạo tay (_adopt_orphans) không mang cờ ONE, nên xét
    cả bài: bài có mã kế hoạch ONE (one_plan_id) cũng là việc ONE giao (27/12/2026, phiếu T333/T334)."""
    if (t.data or {}).get(ONE_FLAG):
        return True
    item = _item_of(object_session(t), t)
    return item is not None and item.one_plan_id is not None


def _done_today(session: Session, client_id: int, now: datetime) -> dict[str, int]:
    """Số việc đã TỰ đăng hôm nay (ngày giờ VN) theo loại, để giữ trần mỗi ngày."""
    from zoneinfo import ZoneInfo
    vn = ZoneInfo("Asia/Ho_Chi_Minh")
    start = now.astimezone(vn).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    out: dict[str, int] = {}
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id == client_id, TeamTask.status == "XONG",
                                                    TeamTask.done_at >= start)):
        if (t.data or {}).get("auto") and not from_one(t):
            key = cap_key(session, t)
            out[key] = out.get(key, 0) + 1
            if _is_product(session, t):
                out["SAN_PHAM"] = out.get("SAN_PHAM", 0) + 1
    return out


def _is_product(session: Session, t: TeamTask) -> bool:
    kind, _, rid = t.ref.partition(":")
    item = session.get(ContentItem, int(rid)) if kind == "content" and rid.isdigit() else None
    return bool(item is not None and item.product_ref)


def autopublish(session: Session, owner: User, now: datetime | None = None) -> AutoRun:
    """Gọi mỗi lần n8n nhắn Zalo (8:00, 16:00): đăng việc đã đến hạn mà lần nhắn trước đã báo, rồi báo trước việc
    sẽ đến hạn trước lần nhắn sau. Chỉ khách nội bộ, bật Đội AI và bật Tự đăng. Bấm Hoãn là không bao giờ tự đăng.

    Rào chắn (Đợt 1 tự đăng hoàn toàn): công tắc Dừng chung; trần mỗi ngày DAILY_CAP (trừ việc ONE giao); lỗi MAX_FAILS lần liên tiếp thì
    tự Dừng. Mốc "đã báo" ghi ở đây là TẠM: người gọi (n8n_api.notify) xóa đi nếu Zalo không gửi được."""
    from . import autopublish_switch as sw
    now = now or datetime.now(timezone.utc)
    out = AutoRun()
    out.stopped = sw.stopped(session)
    if out.stopped:
        return out
    clients = [c for c in session.scalars(select(Client).where(Client.team_on, Client.status == "ACTIVE",
                                                              Client.package == "NOI_BO")) if auto(c)["tu_dang"]]
    if not clients:
        return out
    refresh(session, [c.id for c in clients])
    for c in clients:
        version = auto(c)["version"]
        today = _done_today(session, c.id, now)
        for t in session.scalars(select(TeamTask).where(TeamTask.client_id == c.id, TeamTask.status == "CHO_DUYET",
                                                        TeamTask.kind.in_(list(AUTO_KINDS)), TeamTask.hold.is_(False))
                                 .order_by(TeamTask.id)).all():
            if out.stopped:
                break
            due = due_at(session, t, c)
            if due is None:
                _need_image(session, t, c)
                if _is_product(session, t):
                    from .autopublish_policy import never_reason
                    why = never_reason(session, t.ref)
                    if why.startswith("thông số chưa khớp") and (t.data or {}).get("spec_note") != why:
                        t.data = {**(t.data or {}), "spec_note": why}
                        out.spec_blocked.append((t, why))
                continue
            if t.notified_at and (t.data or {}).get("policy_version") != version:
                # Chính sách đổi sau khi đã báo trước: báo lại theo phiên bản mới rồi mới được tự đăng.
                t.notified_at = None
            if due <= now and t.notified_at and t.notified_at <= now - timedelta(hours=NOTICE_MIN_HOURS):
                key = cap_key(session, t)
                one = from_one(t)  # việc ONE giao: không trần, không ăn lượt của việc thường
                if not one and (today.get(key, 0) >= DAILY_CAP.get(key, 1) or (
                        _is_product(session, t) and today.get("SAN_PHAM", 0) >= DAILY_CAP["SAN_PHAM"])):
                    out.capped.append(t)
                    continue
                try:
                    _publish(session, owner, t, wait_hours(session, t, c), version, now)
                    out.published.append(t)
                    if not one:
                        today[key] = today.get(key, 0) + 1
                        if _is_product(session, t):
                            today["SAN_PHAM"] = today.get("SAN_PHAM", 0) + 1
                    sw.record_ok(session)
                    session.commit()
                except BusinessError as e:
                    session.rollback()
                    t = session.get(TeamTask, t.id)
                    t.status, t.note = "LOI", f"Tự đăng không được: {e.message}"
                    session.commit()
                    out.failed.append(t)
                    if sw.record_fail(session, e.message):
                        out.stopped = sw.stopped(session)
            elif due <= now + timedelta(hours=NOTICE_HOURS):
                if t.notified_at is None:
                    t.notified_at = now
                    t.data = {**(t.data or {}), "policy_version": version}
                    out.newly_notified.append(t.id)
                    session.commit()  # lỗi đăng việc sau (rollback) không xóa mất mốc báo của việc này
                out.upcoming.append((t, max(due, t.notified_at + timedelta(hours=NOTICE_MIN_HOURS))))
        if out.stopped:
            break
    session.commit()
    return out


def unnotify(session: Session, task_ids: list[int]) -> None:
    """Zalo không gửi được: xóa mốc "đã báo" của lượt vừa rồi, để không tự đăng việc anh chưa được báo."""
    if not task_ids:
        return
    for t in session.scalars(select(TeamTask).where(TeamTask.id.in_(task_ids))):
        t.notified_at = None
    session.commit()


def fb_extra(session: Session, client: Client, today: date | None = None) -> list[ContentItem]:
    """Bài Facebook app TỰ SOẠN (có phiếu Đội AI, không phải bài ONE giao, không phải bài anh tạo tay) đang chờ mà
    vượt trần tuần: tuần đã qua thì dư hết; tuần này và các tuần sau giữ lại số suất còn trống, sớm nhất trước."""
    week = _monday(today or today_vn())
    made = {int(r.split(":")[1]) for r in session.scalars(select(TeamTask.ref).where(
        TeamTask.client_id == client.id, TeamTask.kind == "BAI_MXH", TeamTask.ref.startswith("content:")))
            if r.split(":")[1].isdigit()}
    rooms: dict[date, int] = {}
    out = []
    for i in session.scalars(select(ContentItem).where(
            ContentItem.client_id == client.id, ContentItem.channel == "FACEBOOK", ContentItem.one_plan_id.is_(None),
            ContentItem.status.in_(content.DROPPABLE)).order_by(ContentItem.planned_date, ContentItem.id)):
        if i.id not in made:
            continue
        w = _monday(i.planned_date) if i.planned_date else None
        if w is None or w < week:
            out.append(i)
            continue
        if w not in rooms:
            rooms[w] = fb_room(session, client, w)
        if rooms[w] > 0:
            rooms[w] -= 1
        else:
            out.append(i)
    return out


def drop_fb_extra(session: Session, user: User, client_id: int) -> int:
    """Chủ bấm ở trang Đội AI: bỏ các bài Facebook app tự soạn vượt trần tuần (không xóa, Lấy lại được ở Lịch)."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bỏ bài Facebook dư.", status=403)
    c = get_client(session, user, client_id)
    ids = [i.id for i in fb_extra(session, c)]
    n = 0
    for item_id in ids:
        try:
            content.drop(session, user, item_id, f"Giảm bài Facebook: mỗi tuần tối đa {fb_cap(c)} bài.")
            n += 1
        except BusinessError:
            session.rollback()
    audit.log(session, user.id, "team.fb_drop_extra", c.id, so_bai=n, tran_tuan=fb_cap(c))
    session.commit()
    refresh(session, [c.id])
    return n


def set_hold(session: Session, user: User, task_id: int, hold: bool) -> TeamTask:
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    t.hold = hold
    if not hold:
        t.notified_at = None  # bỏ hoãn thì phải báo lại trước khi tự đăng
    audit.log(session, user.id, "team.hold" if hold else "team.unhold", t.client_id, task_id=t.id)
    session.commit()
    return t


# ---------- Giao ban tuần ----------

def brief(session: Session, client: Client, week: date) -> list[str]:
    """Bản giao ban ngắn: tuần trước đội làm được gì, anh duyệt bao nhiêu, soát chéo ra sao; tuần này giao gì."""
    from .models import TEAM_ROLES
    prev = list(session.scalars(select(TeamTask).where(TeamTask.client_id == client.id,
                                                       TeamTask.week_start == week - timedelta(days=7))))
    cur = list(session.scalars(select(TeamTask).where(TeamTask.client_id == client.id, TeamTask.week_start == week)))
    lines = []
    if prev:
        done = [t for t in prev if t.status == "XONG"]
        auto_n = sum(1 for t in done if (t.data or {}).get("auto"))
        lines.append(f"Tuần {week - timedelta(days=7):%d/%m}: {len(done)}/{len(prev)} việc xong"
                     + (f" ({auto_n} tự đăng, {len(done) - auto_n} anh duyệt)" if auto_n else "") + ".")
        waiting = sum(1 for t in prev if t.status == "CHO_DUYET")
        bad = sum(1 for t in prev if t.status == "LOI")
        if waiting or bad:
            lines.append(f"Còn {waiting} việc chờ duyệt, {bad} việc lỗi từ tuần trước.")
        items = [session.get(ContentItem, int(t.ref.split(":")[1])) for t in prev if t.ref.startswith("content:")]
        qcs = [(i.qc or {}).get("status") for i in items if i is not None and (i.qc or {}).get("status")]
        if qcs:
            first = sum(1 for i in items if i is not None and (i.qc or {}).get("status") == "DAT"
                        and not (i.qc or {}).get("tries"))
            lines.append(f"Soát chéo: {qcs.count('DAT')}/{len(qcs)} bài đạt ({first} bài đạt ngay lần đầu), "
                         f"{qcs.count('KHONG_DAT')} bài cần anh xem.")
    if cur:
        by = {}
        for t in cur:
            by[TEAM_ROLES[t.role]] = by.get(TEAM_ROLES[t.role], 0) + 1
        lines.append(f"Tuần {week:%d/%m}: giao {len(cur)} việc (" + ", ".join(f"{n} {k}" for k, n in by.items()) + ").")
    a = auto(client)
    new = (f"bài mới sau {a['cho_moi']} giờ khi đạt soát chéo và từ {a['diem_moi']} điểm" if a.get("tu_dang_moi", 1)
           else "bài mới vẫn chờ anh duyệt")
    lines.append("Tự đăng: " + (f"bật (bài sửa/ảnh/link sau {a['cho_sua']} giờ, {new})." if a["tu_dang"] and client.package == "NOI_BO"
                                else "tắt, mọi việc chờ anh duyệt."))
    return lines


# ---------- Gỡ việc Đội AI đã tự đăng (Đợt 2 tự đăng hoàn toàn) ----------

def can_undo(t: TeamTask, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    d = t.data or {}
    return (t.status == "XONG" and bool(d.get("auto")) and not d.get("go_luc") and t.ref.startswith("content:")
            and t.kind in ("BAI_MOI", "BAI_SUA", "BAI_MXH") and t.done_at is not None
            and now - t.done_at <= timedelta(days=UNDO_DAYS))


def undo_auto(session: Session, user: User, task_id: int, http=None) -> TeamTask:
    """Chủ gỡ việc Đội AI đã tự đăng: bài web mới về nháp trên web, bài sửa trả lại bản cũ, bài Facebook bị xóa khỏi
    Page, bài Zalo OA / Google chưa tới giờ thì gỡ hẹn. Bài trong app về Nháp và phiếu đánh dấu Đã gỡ (không tự đăng lại)."""
    from . import content, facebook, one_work
    from .models import Publication
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ gỡ bài Đội AI đã tự đăng.", status=403)
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    if not can_undo(t):
        raise BusinessError("CANT_UNDO", f"Chỉ gỡ được bài Đội AI tự đăng trong {UNDO_DAYS} ngày gần đây.")
    item = session.get(ContentItem, int(t.ref.split(":")[1]))
    if item is None:
        raise BusinessError("NOT_FOUND", "Bài đã bị xóa.", status=404)
    pubs = list(session.scalars(select(Publication).where(Publication.content_id == item.id,
                                                          Publication.status.in_(("DA_DANG", "LEN_LICH")))))
    if item.channel == "FACEBOOK":
        conn = facebook.connection(session, item.client_id)
        if not facebook.ready(conn):
            raise BusinessError("NO_FACEBOOK", "Facebook Page đang mất kết nối. Nối lại rồi bấm Gỡ, hoặc xóa tay trên Page.")
        g, token = facebook.Graph(http), facebook.decrypt(conn.page_token_enc)
        for p in pubs:
            if p.channel == "FACEBOOK" and p.ext_id:
                g._do("DELETE", p.ext_id, params={"access_token": token})
        how = "Đã xóa bài khỏi Facebook Page"
    elif item.channel in APP_CHANNELS:
        name = APP_CHANNELS[item.channel][1]
        if pubs or not (item.status == "DRAFT" or one_work.stoppable(session, item)):
            raise BusinessError("CANT_UNDO", f"Bài đã lên (hoặc đang gửi lên) {name}, app không xóa được từ đây. Ẩn hoặc xóa "
                                             f"bài trên {name}.")
        how = f"Đã gỡ hẹn, bài không tự lên {name} nữa"
    elif item.update_ref:
        if item.status == "PUBLISHED" and (item.update_backup or {}).get("content") \
                and not (item.update_backup or {}).get("restored_at"):
            content.undo_update(session, user, item.id, http)
        how = "Đã trả lại bài cũ trên web"
    else:
        if item.wp_post_id:
            wp = content.wordpress_for(session, item.client_id, http)
            wp._call("POST", f"wp/v2/posts/{int(item.wp_post_id)}", json={"status": "draft"})
        how = "Đã đưa bài về nháp trên web"
    for p in pubs:
        p.status = "DA_GO"
    item.status = "DRAFT"
    _event(item, user.full_name, "Gỡ bài Đội AI đã tự đăng", how)
    t.data = {**(t.data or {}), "go_luc": datetime.now(timezone.utc).isoformat(), "go_boi": user.full_name}
    t.note = f"{how} ({user.full_name} bấm Gỡ). Bài về Nháp, chờ anh duyệt tay nếu muốn đăng lại."
    audit.log(session, user.id, "team.undo_auto", t.client_id, task_id=t.id, content_id=item.id)
    session.commit()
    return t
