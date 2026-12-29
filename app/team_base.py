"""Đội AI: hằng số, hạn mức, trần bài Facebook và phiếu việc dùng chung.

Tách từ team.py 29/12/2026, chỉ dời code. Gọi từ ngoài qua `app.team` như cũ (team.py gom lại mọi tên). Ba tên test
hay thay thế (auto, GOOGLE_POSTS, CAMPAIGN_JOBS) nằm ở team_base; tệp khác gọi qua `base.<tên>`, nên thay thế ở
team_base là có hiệu lực mọi nơi.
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
# Mỗi tuần (Thứ 2 đến Chủ nhật) tối đa FB_WEEK bài Facebook, TÍNH CẢ bài ONE giao; bài app xếp trước, bài ONE chỉ lấy suất
# còn dư (app chạy độc lập với ONE, cùng ngày 29/12; xem one_lane.py). Bài ONE anh đã duyệt thì tính là đã chiếm suất. Anh chỉnh ở trang Đội AI (0 = app không tự soạn và không tự đăng bài Facebook của app).
FB_WEEK = 3
FB_WEEK_MAX = 7
FB_TAKEN = ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED")   # bài ONE giao đã chiếm suất tuần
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


def _fb_count(session: Session, client_id: int, week: date, one: bool, statuses: tuple[str, ...],
              skip_id: int | None = None) -> int:
    """Số bài Facebook có ngày dự kiến trong tuần: bài ONE giao (one) hoặc bài của app, theo trạng thái."""
    plan = ContentItem.one_plan_id
    return session.scalar(select(func.count(ContentItem.id)).where(
        ContentItem.client_id == client_id, ContentItem.channel == "FACEBOOK",
        plan.is_not(None) if one else plan.is_(None), ContentItem.status.in_(statuses), ContentItem.id != (skip_id or 0),
        ContentItem.planned_date >= week, ContentItem.planned_date < week + timedelta(days=7))) or 0


def fb_room(session: Session, client: Client, week: date, skip_id: int | None = None) -> int:
    """Còn bao nhiêu suất Facebook trong tuần: trần tuần trừ bài ONE giao anh đã duyệt / đã đăng, trừ bài app đã đăng
    trong tuần hoặc đã duyệt hẹn ngày trong tuần. Bài ONE chưa ai quyết không giữ suất. skip_id: bài đang xét."""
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
    return fb_cap(client) - _fb_count(session, client.id, week, True, FB_TAKEN, skip_id) - len(done)


def fb_one_room(session: Session, client: Client, week: date, skip_id: int | None = None) -> int:
    """Còn bao nhiêu suất Facebook cho bài ONE giao: phần còn lại sau bài app. Tuần app chưa soạn thì trừ sẵn số bài Đội AI
    sẽ soạn (fb_per_week); bài ONE khác đang chờ cũng chiếm suất."""
    mine = fb_room(session, client, week, skip_id) - _fb_count(session, client.id, week, False, content.DROPPABLE)
    if client.team_on and week >= planner.next_monday(today_vn()):  # tuần chưa tới: Đội AI còn soạn đủ hạn mức
        mine = min(mine, fb_cap(client) - fb_per_week(client) - _fb_count(session, client.id, week, True, FB_TAKEN, skip_id))
    return mine - _fb_count(session, client.id, week, True, content.DROPPABLE, skip_id)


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
