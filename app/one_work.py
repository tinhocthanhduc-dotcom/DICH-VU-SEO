"""Nhận việc ONE giao và gửi kết quả về ONE (anh Tuấn chốt 12/12/2026: ONE giao việc, app thực thi, số liệu về ONE).

Hai chiều, chạy cùng lượt đồng bộ mỗi giờ (/n8n/dong-bo-erp) và nút "Đồng bộ app quản lý ngay":

1. Việc ONE giao (quyền "Nhận việc ONE giao"): app đọc các yêu cầu chiến dịch ONE đã gửi (chủ đề, sản phẩm, mục tiêu khách
   hỏi / đơn, ngân sách, ngày) và tạo CHIẾN DỊCH NHÁP cho khách nối ONE, nhờ Giám đốc AI soạn kế hoạch. Nháp này KHÔNG tự
   chạy: anh vẫn duyệt kế hoạch trong app như mọi chiến dịch (việc chờ duyệt về ONE theo đường one_tasks). Tạo xong app
   báo ONE mã chiến dịch (ONE ghi "App đã nhận"). Một yêu cầu chỉ thành một chiến dịch (Campaign.auto["one_brief"]).
   ONE hủy yêu cầu đã gửi: chiến dịch được đánh dấu (auto["one_cancelled"]), đang chạy thì tạm dừng, nháp thì không
   duyệt được và rời hàng "Cần anh quyết". Không xóa gì.
   Yêu cầu đã nhận (19/12/2026, ONE-181): app báo ONE trạng thái chiến dịch mỗi khi đổi (lập kế hoạch, đang chạy, tạm
   dừng, kết thúc, đã đánh giá). Khi app báo kết thúc, ONE chấm đạt/không đạt so mục tiêu và mở Việc cho anh xem.
1b. Kế hoạch video (13/12/2026, quyền content.read): GET /ext/v1/content-plan?month=YYYY-MM&channel=video (tháng này +
   tháng sau). Mỗi mục ONE thành một mục video "Chờ kịch bản" (app/video_thanh_pham.py, ShortVideo.one_plan_id), báo
   ONE POST /ext/v1/content-plan/{id}/accept {app_ref: "VID-<id>"}. ONE chưa có đường này / khóa chưa có quyền: bỏ qua êm.
1c. Bài theo kế hoạch ONE (19/12/2026, ONE-190, anh chốt "ONE lên kế hoạch riêng, gửi app triển khai + đo kết quả",
   không đụng chiến dịch): cùng quyền content.read, đọc thêm channel wordpress / facebook_page / zalo_oa / google_business. Mỗi mục ONE
   thành một BÀI trong Lịch nội dung (Ý tưởng, đúng kênh WEB / FACEBOOK / ZALO / GOOGLE, đúng ngày ONE đặt; khách bật "tự
   viết" thì máy Z2 tự viết như bài thường), báo ONE accept {app_ref: "BAI-<id>"}. Bài vẫn qua anh duyệt rồi mới đăng
   như mọi bài. Bài app xếp trước: trùng kênh + ngày thì bài ONE dời ngày hoặc bỏ kèm lý do (one_lane.py, 29/12/2026).
   Đăng xong (Đã đăng), app báo ONE POST /ext/v1/content-plan/{id}/posted {app_ref, url?} kèm link lượt
   đăng (nếu có). ONE bỏ qua mục: bài chưa đăng, kể cả đã duyệt hẹn ngày, thì app chuyển "Đã bỏ" (Lấy lại được).
1d. Số mỗi ngày (19/12/2026, ONE-191, quyền "Gửi kết quả theo tháng"): mỗi lượt đồng bộ app gửi ONE
   POST /ext/v1/content-plan/stats {day: hôm nay, items} số cộng dồn của từng mục ONE app đã nhận và đã đăng: bài
   Facebook (cảm xúc, bình luận, chia sẻ, bấm, lượt tiếp cận là lượt xem), bài Zalo OA (lượt xem, chia sẻ), video ngắn
   (tổng lượt xem các nơi đăng). Bài web không gửi (ONE tự đọc Search Console). Video theo kế hoạch ONE đăng xong
   cũng báo .../posted kèm link nơi đăng đầu tiên. Chỉ số, không tên / SĐT khách.
1e. Công tắc nhận, trần riêng mỗi tuần và lịch bài 14 ngày của app gửi ONE (29/12/2026): one_giao.py.
2. Kết quả (quyền "Gửi kết quả theo tháng"): tháng trước và tháng này, app gửi ONE
   - mỗi chiến dịch chạy trong tháng: khách hỏi gắn chiến dịch, đơn mức A/B và doanh thu thuần của các đơn đó;
   - một dòng "Bài đã đăng": số bài app đã đăng trong tháng, theo kênh (bài web, Facebook...);
   - mỗi video ngắn có đăng trong tháng một dòng kind "video" (VID-<id>): posts, posts_video, video_views (việc #6).
   ONE dùng các số này cho KPI phòng Marketing. Chỉ gửi số, không gửi tên / SĐT khách hay nội dung bài.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import audit, campaigns, one_giao, one_lane, one_sync, one_tasks, orders
from .config import get_settings
from .errors import BusinessError
from .models import (COUNTED_STATUSES, SHORT_VIDEO_CHANNELS, Attribution, Campaign, Client, ErpOrder, Lead, Product,
                     Publication, ShortVideo, User)

log = logging.getLogger(__name__)
VN = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_CAMPAIGN_DAYS = 120   # chiến dịch nhỏ tối đa 4 tháng (campaigns._values)
MAX_RESULTS = 500         # ONE nhận tối đa 500 dòng một lượt
MAX_CHANNELS = 15         # ONE nhận tối đa 20 số mỗi dòng
NOTE_CHARS = 2000
BRIEF_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ERRORS = {401: "Khóa ONE chưa có quyền này. Vào ONE › Thiết lập › App kết nối › Đổi quyền, bật \"Nhận việc ONE giao\" "
               "và \"Gửi kết quả theo tháng\" (khóa giữ nguyên).",
          422: "ONE từ chối dữ liệu (không hợp lệ).",
          429: "ONE báo gọi quá nhiều lần, lượt sau gửi tiếp."}


def enabled() -> bool:
    return one_sync.enabled()


def _client() -> httpx.Client:
    return one_tasks._client()


def _call(http: httpx.Client, method: str, path: str, **kw) -> httpx.Response:
    try:
        r = http.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise BusinessError("ONE_UNREACHABLE", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    if r.status_code in ERRORS:
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code] + _why(r), status=502)
    return r


def _why(r: httpx.Response) -> str:
    """Lý do ngắn ONE trả khi từ chối (422), để biết trường nào sai thay vì đoán (16/12/2026)."""
    if r.status_code != 422:
        return ""
    try:
        detail = r.json().get("detail")
    except (ValueError, AttributeError):
        return ""
    if isinstance(detail, str):
        why = detail
    elif isinstance(detail, list) and detail and isinstance(detail[0], dict):
        why = ".".join(str(x) for x in detail[0].get("loc", [])[1:]) + " " + str(detail[0].get("type", ""))
    else:
        return ""
    why = re.sub(r"[^\w .:-]", "", why)[:80].strip()
    return f" Chi tiết: {why}." if why else ""


def month_start(d: date) -> date:
    return d.replace(day=1)


def prev_month(first: date) -> date:
    return (first - timedelta(days=1)).replace(day=1)


def next_month(first: date) -> date:
    return (first + timedelta(days=32)).replace(day=1)


def _bounds(first: date) -> tuple[datetime, datetime]:
    return datetime.combine(first, time.min, VN), datetime.combine(next_month(first), time.min, VN)


# ---------- 1. Việc ONE giao → chiến dịch nháp ----------

def _brief_campaign(session: Session, client: Client, brief_id: str) -> Campaign | None:
    return session.scalar(select(Campaign).where(Campaign.client_id == client.id,
                                                 Campaign.auto["one_brief"].astext == brief_id))


def _products(session: Session, client: Client, text: str) -> list[int]:
    """Sản phẩm ONE ghi trùng tên sản phẩm trong app (cùng tên từ app quản lý), tách theo dấu phẩy / chấm phẩy."""
    names = {" ".join(n.split()).lower() for n in re.split(r"[,;\n]", text or "") if n.strip()}
    if not names:
        return []
    return list(session.scalars(select(Product.id).where(Product.client_id == client.id,
                                                         func.lower(Product.name).in_(names)).limit(10)))


def _note(b: dict) -> str:
    lines = ["Việc ONE giao (anh vẫn duyệt kế hoạch trong app trước khi chạy)."]
    if b.get("products"):
        lines.append(f"Sản phẩm: {b['products']}")
    if b.get("note"):
        lines.append(f"Ghi chú: {b['note']}")
    budget = int(b.get("budget_minor") or 0)
    lines.append(f"Ngân sách ONE giao: {budget:,}đ".replace(",", ".") if budget else "Ngân sách ONE giao: 0đ")
    return "\n".join(lines)[:NOTE_CHARS]


def _make(session: Session, owner: User, client: Client, b: dict, today: date) -> Campaign:
    start = max(date.fromisoformat(b["start_on"]), today)
    end = min(max(date.fromisoformat(b["due_on"]), start), start + timedelta(days=MAX_CAMPAIGN_DAYS))
    form = {"name": (b.get("title") or "Chiến dịch ONE giao")[:200], "goal": "DOANH_SO",
            "start_date": start.isoformat(), "end_date": end.isoformat(), "note": _note(b)}
    for key, field in (("goal_inquiries", "kpi_khach_hoi"), ("goal_orders", "kpi_don")):
        if int(b.get(key) or 0) > 0:
            form[field] = str(int(b[key]))
    ids = [str(i) for i in _products(session, client, b.get("products") or "")]
    c = campaigns.create(session, owner, client.id, form, lambda k: ids if k == "product_ids" else [])
    c.auto = {**(c.auto or {}), "one_brief": b["id"]}
    session.commit()
    try:  # Giám đốc AI soạn kế hoạch nháp; lỗi (vd. đang có việc AI khác) không chặn việc nhận yêu cầu
        from . import campaign_ai
        campaign_ai.request(session, owner, c.id)
    except BusinessError as e:
        log.info("one_work: chưa nhờ AI soạn kế hoạch được: %s", e.message)
        session.rollback()
    return c


def _stop(session: Session, owner: User, client: Client, brief_id: str, today: date) -> bool:
    """ONE hủy yêu cầu đã gửi: đánh dấu chiến dịch đã tạo cho yêu cầu đó, tạm dừng nếu đang chạy (máy không nhận việc
    mới), nháp thì không duyệt được nữa. Không xóa gì: bài, ảnh, số liệu giữ nguyên; anh tự Kết thúc nếu muốn.
    Trả True khi lần này mới dừng."""
    c = _brief_campaign(session, client, brief_id)
    if c is None or (c.auto or {}).get("one_cancelled") or c.status in ("KET_THUC", "DA_DANH_GIA"):
        return False
    c.auto = {**(c.auto or {}), "one_cancelled": today.isoformat()}
    paused = c.status == "DANG_CHAY" and not c.paused
    if paused:
        c.paused = True
    audit.log(session, owner.id, "one.brief_cancel", client.id, campaign_id=c.id, paused=paused)
    session.commit()
    return True


def cancelled_by_one(c: Campaign) -> bool:
    return bool((c.auto or {}).get("one_cancelled"))


def one_state(c: Campaign) -> str:
    """Trạng thái chiến dịch theo cách ONE hiểu (ONE-181): planning, running, paused, ended, reviewed."""
    if c.status == "DA_DANH_GIA":
        return "reviewed"
    if c.status == "KET_THUC":
        return "ended"
    if c.status == "DANG_CHAY":
        return "paused" if c.paused else "running"
    return "planning"


def _report_state(session: Session, c: Campaign, http: httpx.Client, brief_id: str) -> bool:
    """Báo ONE chiến dịch của yêu cầu đang ở đâu, chỉ khi đổi so với lần báo trước (auto["one_state"]). ONE dùng
    "ended"/"reviewed" để chấm đạt/không đạt sớm, không phải chờ hết hạn (19/12/2026). ONE cũ chưa có đường này
    (404/405) thì bỏ qua êm; lỗi khác chỉ ghi log, lượt sau báo lại. Trả True khi ONE đã ghi trạng thái mới."""
    state = one_state(c)
    if (c.auto or {}).get("one_state") == state:
        return False
    try:
        r = http.post(f"/ext/v1/briefs/{brief_id}/state", json={"state": state})
    except httpx.HTTPError as e:
        log.info("one_work: chưa báo được trạng thái chiến dịch: %s", type(e).__name__)
        return False
    if r.status_code != 200:
        if r.status_code not in SKIP_STATUS:
            log.info("one_work: ONE trả %s khi báo trạng thái chiến dịch", r.status_code)
        return False
    c.auto = {**(c.auto or {}), "one_state": state}
    session.commit()
    return True


def take_briefs(session: Session, owner: User, client: Client, http: httpx.Client, today: date) -> dict:
    """Đọc yêu cầu ONE đã gửi; yêu cầu mới thành chiến dịch nháp rồi báo ONE mã chiến dịch; yêu cầu ONE đã hủy thì
    dừng chiến dịch của nó (_stop). Yêu cầu đã nhận: báo ONE trạng thái chiến dịch khi đổi (_report_state, 19/12/2026).
    Trả {moi, da_nhan, huy, trang_thai}."""
    r = _call(http, "GET", "/ext/v1/briefs")
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi đọc việc giao.", status=502)
    try:
        briefs = [b for b in r.json()["briefs"] if isinstance(b, dict) and BRIEF_ID.match(str(b.get("id", "")))]
    except (ValueError, KeyError, TypeError):
        raise BusinessError("ONE_ERROR", "ONE trả dữ liệu việc giao không đọc được.", status=502) from None
    made = taken = stopped = states = 0
    for b in briefs:
        if b.get("status") == "cancelled":
            stopped += _stop(session, owner, client, b["id"], today)
            continue
        if b.get("status") != "sent":
            taken += 1
            c = _brief_campaign(session, client, b["id"]) if b.get("status") == "accepted" else None
            if c is not None and c.code == b.get("app_ref"):
                states += _report_state(session, c, http, b["id"])
            continue
        c = _brief_campaign(session, client, b["id"])
        if c is None:
            if not one_giao.takes(client, "CHIEN_DICH"):
                continue  # anh đang tắt nhận chiến dịch ONE giao: yêu cầu nằm chờ bên ONE
            try:
                c = _make(session, owner, client, b, today)
            except (BusinessError, ValueError, KeyError, TypeError) as e:
                session.rollback()
                log.warning("one_work: không tạo được chiến dịch cho việc ONE giao: %s", type(e).__name__)
                continue
            made += 1
        a = _call(http, "POST", f"/ext/v1/briefs/{b['id']}/accept", json={"app_ref": c.code})
        if a.status_code == 200:
            taken += 1
            states += _report_state(session, c, http, b["id"])
    if made:
        audit.log(session, owner.id, "one.briefs", client.id, moi=made)
        session.commit()
    return {"moi": made, "da_nhan": taken, "huy": stopped, "trang_thai": states}


# ---------- 1b. Kế hoạch video ONE → mục video (13/12/2026) ----------

PLAN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SKIP_STATUS = {401, 403, 404, 405, 501}   # ONE chưa có đường này / khóa chưa có quyền content.read: bỏ qua êm


def _plan_items(body) -> list[dict]:
    rows = body if isinstance(body, list) else (body.get("items") or body.get("plan") or []) if isinstance(body, dict) else []
    return [x for x in rows if isinstance(x, dict) and PLAN_ID.match(str(x.get("id", "")))] if isinstance(rows, list) else []


def _video_from_plan(session: Session, owner: User, client: Client, it: dict):
    from . import video_thanh_pham as vtp
    from .models import ShortVideo
    form = {k: str(it.get(k) or "") for k in vtp.PLAN_FIELDS}
    plan = vtp.plan_values(form)
    plan |= plan_from_one(it)
    plan["co_gia"] = bool(vtp_price(it))
    try:
        day = date.fromisoformat(str(it.get("planned_on") or "")[:10])
    except ValueError:
        day = None
    title = (plan.get("topic") or plan.get("code") or "Video theo kế hoạch ONE")[:200]
    plats = it.get("platforms") if isinstance(it.get("platforms"), list) else []
    v = ShortVideo(client_id=client.id, kind=vtp.KIND, title=title, brief=plan.get("key_message", "")[:2000],
                   planned_on=day, channels=vtp.channel_codes(plats), plan=plan, one_plan_id=str(it["id"]),
                   clips=[], created_by="ONE", cta=plan.get("cta", "")[:120], status="CHO_KB", dirty=False, ai="")
    session.add(v)
    session.flush()
    audit.log(session, owner.id, "one.video_plan", client.id, video_id=v.id)
    return v


def plan_from_one(it: dict) -> dict:
    """Mã đo đơn + bản giao của ONE (19/12/2026). ONE ghi mã đo đơn ở "campaign" (vd ONE-PQL8RYC5, khách đọc mã khi đặt
    hàng), bản giao ở "script_brief" (Markdown). Bản giao của app lấy hai thứ này làm gốc (vtp.handoff)."""
    out = {}
    code = str(it.get("campaign") or it.get("code") or "").strip()
    if ONE_CODE.match(code):
        out["code"] = code
    brief = it.get("script_brief")
    if isinstance(brief, str) and brief.strip():
        out["one_brief"] = brief.strip()[:4000]
    return out


ONE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}$")


def vtp_price(it: dict) -> bool:
    from .short_video import PRICE
    return bool(PRICE.search(str(it.get("key_message") or "")))


def _refresh_plan(session: Session, v, it: dict) -> None:
    """Mục đã nhận trước 19/12 chưa có mã đo đơn / bản giao ONE: bổ sung (chỉ khi video chưa làm xong)."""
    extra = plan_from_one(it)
    if v.status not in ("CHO_KB", "CHO_LAM") or not extra:
        return
    plan = dict(v.plan or {})
    if all(plan.get(k) == val for k, val in extra.items()):
        return
    v.plan = plan | extra
    v.version += 1
    session.commit()


def take_video_plan(session: Session, owner: User, client: Client, http: httpx.Client, today: date) -> dict:
    """Đọc kế hoạch video ONE (tháng này + tháng sau). Mục mới thành mục video "Chờ kịch bản" (một mục ONE = một mục
    app) rồi báo ONE mã mục. ONE chưa có đường / khóa chưa có quyền thì bỏ qua êm. Trả {video_moi}."""
    from .models import ShortVideo
    made = 0
    first = month_start(today)
    for m in (first, next_month(first)):
        try:
            r = http.request("GET", "/ext/v1/content-plan", params={"month": m.strftime("%Y-%m"), "channel": "video"})
        except httpx.HTTPError:
            return {"video_moi": made}
        if r.status_code in SKIP_STATUS:
            return {"video_moi": made}
        if r.status_code != 200:
            raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi đọc kế hoạch video.", status=502)
        try:
            items = _plan_items(r.json())
        except ValueError:
            raise BusinessError("ONE_ERROR", "ONE trả kế hoạch video không đọc được.", status=502) from None
        for it in items:
            v = session.scalar(select(ShortVideo).where(ShortVideo.client_id == client.id,
                                                        ShortVideo.one_plan_id == str(it["id"])))
            # ONE gửi "skipped" khi chủ bỏ qua mục (ONE-156 §106); "cancelled" giữ cho tương thích.
            if it.get("status") in ("skipped", "cancelled"):
                if v is not None and v.status in ("CHO_KB", "CHO_LAM"):
                    v.status = "BO"
                    v.note = "ONE đã hủy mục kế hoạch này."
                    audit.log(session, owner.id, "one.video_plan_cancel", client.id, video_id=v.id)
                    session.commit()
                continue
            if it.get("taken_by_other_app"):
                continue  # app khác đã nhận mục này: không tạo trùng, không báo nhận
            if v is None:
                if not one_giao.accepts(client, "VIDEO", it.get("planned_on")):
                    continue  # tắt nhận: mục nằm chờ bên ONE
                try:
                    v = _video_from_plan(session, owner, client, it)
                    session.commit()
                except (BusinessError, ValueError, TypeError) as e:
                    session.rollback()
                    log.warning("one_work: không tạo được mục video từ kế hoạch ONE: %s", type(e).__name__)
                    continue
                made += 1
            elif it.get("app_ref"):
                if v.status == "BO":
                    _catch_up_skip(http, it, f"VID-{v.id}", v.one_reason)
                else:
                    _refresh_plan(session, v, it)
                continue
            try:
                r = http.request("POST", f"/ext/v1/content-plan/{it['id']}/accept", json={"app_ref": f"VID-{v.id}"})
            except httpx.HTTPError:
                continue  # lượt sau báo lại
            why = one_giao.over_cap(session, v) if r.status_code == 200 and v.status == "CHO_KB" else ""
            if why:
                v.plan = {**(v.plan or {}), "_truoc_bo": v.status}
                v.status, v.note, v.one_reason = "BO", why, one_giao.OVER_CAP
                v.version += 1
                audit.log(session, owner.id, "one.video_plan_cancel", client.id, video_id=v.id, ly_do=why)
                session.commit()
                _catch_up_skip(http, it | {"app_ref": f"VID-{v.id}"}, f"VID-{v.id}", v.one_reason)
    return {"video_moi": made}


# ---------- 1c. Bài theo kế hoạch ONE (ONE-190) ----------

# kênh ONE → kênh bài app. google_business để cuối: ONE cũ chưa có kênh này trả 422 thì các kênh trước vẫn đọc đủ.
POST_CHANNELS = {"wordpress": "WEB", "facebook_page": "FACEBOOK", "zalo_oa": "ZALO", "google_business": "GOOGLE"}
POST_URL = re.compile(r"^https://[^\s<>\"]{1,492}$")


def _post_note(it: dict) -> str:
    lines = ["Bài theo kế hoạch nội dung ONE."]
    for key, label in (("keyword", "Từ khóa"), ("product", "Sản phẩm"), ("key_message", "Thông điệp chính"),
                       ("cta", "Kêu gọi"), ("campaign", "Mã đo đơn ONE (ghi trong bài)")):
        if it.get(key):
            lines.append(f"{label}: {str(it[key])[:500]}")
    return "\n".join(lines)[:NOTE_CHARS]


def _post_from_plan(session: Session, owner: User, client: Client, it: dict, channel: str):
    from . import content
    day = str(it.get("planned_on") or "")[:10]
    title = " ".join(str(it.get("topic") or "").split())[:300] or "Bài theo kế hoạch ONE"
    item = content.create_item(session, owner, client.id, title, channel, day, request_note=_post_note(it))
    item.one_plan_id = str(it["id"])
    if channel in ("ZALO", "GOOGLE") and item.dup_note and client.auto_write and item.ai_status is None:
        # Bài ngắn Zalo OA / Google cố ý nói về sản phẩm, từ khóa đã có trang trên web: trùng chủ đề là bình thường,
        # không dừng chờ người như bài web (24/12/2026, mỗi ngày phải có bài).
        content.queue_ai(session, owner, item.id)
    audit.log(session, owner.id, "one.post_plan", client.id, content_id=item.id)
    session.commit()
    return item


def stoppable(session: Session, item) -> bool:
    """Bài Zalo OA / Google / Facebook đã duyệt, đang chờ tới ngày tự đăng (review #228 M1). Đang gửi thì lượt sau
    xét lại; app đã thôi tự thử (hết số lần, hoặc có thể bài đã lên) thì để nguyên cho người xem."""
    from . import bundles, google_posts
    from .models import Action
    if item.status != "APPROVED" or item.channel == "WEB":
        return False
    b = bundles.current(session, item)
    return b is None or session.scalar(select(Action.id).where(
        Action.business_key.startswith(f"publish:bundle:{b.id}:"),
        or_(Action.status == "DANG_LAM", (Action.status == "LOI") & or_(
            Action.tries >= google_posts.AUTO_TRIES, Action.error.startswith(google_posts.UNSURE))))) is None


def take_post_plan(session: Session, owner: User, client: Client, http: httpx.Client, today: date) -> dict:
    """Đọc mục bài web / Facebook / Zalo OA trong kế hoạch ONE (tháng này + tháng sau). Mục mới thành bài Ý tưởng (một
    mục ONE = một bài), báo ONE accept BAI-<id>. Mục ONE bỏ qua: bài chưa đăng (kể cả đã duyệt hẹn ngày) thì "Đã bỏ". Mục ONE đã tự soạn bài
    đăng hoặc app khác đã nhận (taken_by_other_app) thì không tạo. Trả {bai_moi}."""
    from . import content
    from .models import ContentItem
    made = 0
    first = month_start(today)
    for one_channel, channel in POST_CHANNELS.items():
        for m in (first, next_month(first)):
            try:
                r = http.request("GET", "/ext/v1/content-plan", params={"month": m.strftime("%Y-%m"),
                                                                        "channel": one_channel})
            except httpx.HTTPError:
                return {"bai_moi": made}
            if r.status_code in SKIP_STATUS or r.status_code == 422:  # 422: ONE cũ chưa nhận kênh này
                break
            if r.status_code != 200:
                raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi đọc kế hoạch bài.", status=502)
            try:
                items = _plan_items(r.json())
            except ValueError:
                raise BusinessError("ONE_ERROR", "ONE trả kế hoạch bài không đọc được.", status=502) from None
            for it in items:
                item = session.scalar(select(ContentItem).where(ContentItem.client_id == client.id,
                                                                ContentItem.one_plan_id == str(it["id"])))
                if it.get("status") in ("skipped", "cancelled"):
                    if item is not None and (item.status in content.DROPPABLE or stoppable(session, item)):
                        try:
                            if item.status == "APPROVED":  # đã duyệt hẹn mà chưa đăng: gỡ hẹn, không thì tới ngày vẫn tự lên
                                content.back_to_draft(session, owner, item.id)
                            content.drop(session, owner, item.id, "ONE đã bỏ mục kế hoạch này.")
                        except BusinessError:
                            session.rollback()
                    continue
                if it.get("taken_by_other_app"):
                    continue
                if item is None:
                    if not one_giao.accepts(client, channel, it.get("planned_on")):
                        continue  # tắt nhận kênh này: mục nằm chờ bên ONE
                    try:
                        item = _post_from_plan(session, owner, client, it, channel)
                    except (BusinessError, ValueError, TypeError) as e:
                        session.rollback()
                        log.warning("one_work: không tạo được bài từ kế hoạch ONE: %s", type(e).__name__)
                        continue
                    made += 1
                elif it.get("app_ref") or item.status == "DROPPED":
                    if item.status == "DROPPED":
                        _catch_up_skip(http, it, f"BAI-{item.id}", item.one_reason)
                    continue  # đã nhận, hoặc bài đã bỏ (ONE từ chối nhận): không hỏi lại mỗi giờ
                try:
                    r = http.request("POST", f"/ext/v1/content-plan/{it['id']}/accept",
                                     json={"app_ref": f"BAI-{item.id}"})
                except httpx.HTTPError:
                    continue  # lượt sau báo lại
                if r.status_code == 200 and one_lane.admit(session, owner, item, today):
                    # Quá trần riêng, hoặc đụng bài app (trùng ngày, hết suất Facebook): đã bỏ kèm lý do trong app, báo ONE luôn (29/12/2026)
                    _catch_up_skip(http, it | {"app_ref": f"BAI-{item.id}"}, f"BAI-{item.id}", item.one_reason)
                if r.status_code == 409 and item.status in content.DROPPABLE:
                    # ONE đã soạn bài cho mục này hoặc app khác nhận trước: bỏ bài để không đăng trùng (review #222 L1)
                    try:
                        content.drop(session, owner, item.id, "ONE không giao mục này cho app (đã có bài khác).")
                    except BusinessError:
                        session.rollback()
    return {"bai_moi": made}


def _post_link(session: Session, item) -> str:
    """Link lượt đăng mới nhất của bài trên đúng kênh của bài (https), hoặc "" khi đăng tay không có link."""
    for url in session.scalars(select(Publication.url).where(
            Publication.content_id == item.id, Publication.status == "DA_DANG",
            Publication.channel == item.channel).order_by(Publication.id.desc()).limit(5)):
        if url and POST_URL.fullmatch(url):
            return url
    return ""


def report_posted(session: Session, client: Client, http: httpx.Client) -> int:
    """Bài theo kế hoạch ONE đã đăng mà chưa báo (hoặc nay mới có link): POST .../posted. Trả số mục ONE đã nhận."""
    from .models import ContentItem
    told = 0
    rows = session.scalars(select(ContentItem).where(ContentItem.client_id == client.id,
                                                     ContentItem.one_plan_id.is_not(None),
                                                     ContentItem.status == "PUBLISHED").order_by(ContentItem.id)
                           .limit(200))
    for item in rows:
        link = _post_link(session, item)
        if item.one_posted_url is not None and (item.one_posted_url == link or not link):
            continue
        try:
            r = http.request("POST", f"/ext/v1/content-plan/{item.one_plan_id}/posted",
                             json={"app_ref": f"BAI-{item.id}"} | ({"url": link} if link else {}))
        except httpx.HTTPError:
            return told
        if r.status_code in (401, 403, 405, 501):
            return told  # ONE cũ / khóa chưa có quyền: thôi lượt này, lượt sau báo
        if r.status_code in (200, 404, 409):
            # 200 ONE đã nhận; 404 mục không còn của app này, 409 ONE đã bỏ mục: khỏi báo lại.
            item.one_posted_url = link
            told += r.status_code == 200
            session.commit()
        else:
            log.warning("one_work: ONE trả %s khi báo đã đăng mục %s", r.status_code, item.one_plan_id)
    return told


# ---------- 1d. Số mỗi ngày (ONE-191) ----------

FB_STATS = {"reactions": "reactions", "comments": "comments", "shares": "shares", "clicks": "clicks", "reach": "views"}
MAX_FIGURE = 10**12


def _figure(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_FIGURE else None


def _post_stats(session: Session, item) -> dict:
    if item.channel == "FACEBOOK":
        pub = session.scalar(select(Publication).where(
            Publication.content_id == item.id, Publication.status == "DA_DANG", Publication.channel == "FACEBOOK",
            Publication.metrics_at.is_not(None)).order_by(Publication.metrics_at.desc()).limit(1))
        raw = pub.metrics if pub is not None and isinstance(pub.metrics, dict) else {}
        return {one: _figure(raw.get(app)) for app, one in FB_STATS.items() if _figure(raw.get(app)) is not None}
    if item.channel == "ZALO":
        from .models import ZaloOaArticle
        row = session.execute(select(func.sum(ZaloOaArticle.views), func.sum(ZaloOaArticle.shares)).where(
            ZaloOaArticle.client_id == item.client_id, ZaloOaArticle.content_id == item.id)).one()
        if row[0] is None:
            return {}
        return {k: v for k, v in (("views", _figure(int(row[0]))), ("shares", _figure(int(row[1] or 0))))
                if v is not None}
    return {}  # bài web: ONE tự đọc Search Console


def _video_views(v) -> int | None:
    views = [p.get("views") for p in (v.posts or []) if isinstance(p, dict) and _figure(p.get("views")) is not None]
    return _figure(sum(views)) if views else None


def stats_items(session: Session, client: Client) -> list[dict]:
    """Số cộng dồn của mục ONE app đã nhận và đã đăng (bài Facebook / Zalo OA, video ngắn). Tối đa 500 mục."""
    from .models import ContentItem
    out: list[dict] = []
    for item in session.scalars(select(ContentItem).where(
            ContentItem.client_id == client.id, ContentItem.one_plan_id.is_not(None),
            ContentItem.status == "PUBLISHED", ContentItem.channel.in_(("FACEBOOK", "ZALO")))
            .order_by(ContentItem.id.desc()).limit(MAX_RESULTS)):
        metrics = _post_stats(session, item)
        if metrics:
            out.append({"id": item.one_plan_id, "app_ref": f"BAI-{item.id}", "metrics": metrics})
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id,
                                                      ShortVideo.one_plan_id.is_not(None))
                             .order_by(ShortVideo.id.desc()).limit(MAX_RESULTS)):
        views = _video_views(v)
        if views is not None:
            out.append({"id": v.one_plan_id, "app_ref": f"VID-{v.id}", "metrics": {"views": views}})
    return out[:MAX_RESULTS]


def send_stats(session: Session, client: Client, http: httpx.Client, today: date) -> int:
    """Gửi ONE số hôm nay. ONE cũ chưa có đường này / khóa chưa có quyền: bỏ qua êm. Trả số mục ONE lưu."""
    with session.begin_nested():  # chỉ đọc
        items = stats_items(session, client)
    if not items:
        return 0
    try:
        r = http.request("POST", "/ext/v1/content-plan/stats", json={"day": today.isoformat(), "items": items})
    except httpx.HTTPError:
        return 0
    if r.status_code in SKIP_STATUS:
        return 0
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi nhận số mỗi ngày.", status=502)
    return int(r.json().get("saved") or 0)


def report_video_posted(session: Session, client: Client, http: httpx.Client) -> int:
    """Video theo kế hoạch ONE đã có nơi đăng mà chưa báo: POST .../posted kèm link nơi đăng đầu tiên (https)."""
    told = 0
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id,
                                                      ShortVideo.one_plan_id.is_not(None)).order_by(ShortVideo.id)
                             .limit(200)):
        posts = [p for p in (v.posts or []) if isinstance(p, dict)]
        if not posts:
            continue
        link = next((p.get("url") for p in posts if isinstance(p.get("url"), str) and POST_URL.fullmatch(p["url"])), "")
        if v.one_posted_url is not None and (v.one_posted_url == link or not link):
            continue
        try:
            r = http.request("POST", f"/ext/v1/content-plan/{v.one_plan_id}/posted",
                             json={"app_ref": f"VID-{v.id}"} | ({"url": link} if link else {}))
        except httpx.HTTPError:
            return told
        if r.status_code in (401, 403, 405, 501):
            return told
        if r.status_code in (200, 404, 409):
            v.one_posted_url = link
            told += r.status_code == 200
            session.commit()
        else:
            log.warning("one_work: ONE trả %s khi báo video đã đăng %s", r.status_code, v.one_plan_id)
    return told


# Trạng thái mục ONE không cần báo bỏ nữa: ONE đã bỏ / đã đăng.
NO_SKIP = ("skipped", "cancelled", "posted", "published", "done")


def _skip(http: httpx.Client, plan_id: str, ref: str, reason: str) -> httpx.Response:
    """Báo ONE app bỏ mục, kèm mã lý do. ONE bản cũ chưa nhận mã lý do (422) thì báo lại không kèm."""
    path, body = f"/ext/v1/content-plan/{plan_id}/skip", {"app_ref": ref}
    r = http.request("POST", path, json=body | {"reason": reason or one_giao.BY_USER})
    return http.request("POST", path, json=body) if r.status_code == 422 else r


def _catch_up_skip(http: httpx.Client, it: dict, ref: str, reason: str = "") -> None:
    """Bài / video ONE giao đã bỏ trong app mà ONE vẫn ghi kế hoạch (bỏ ở màn Dọn 15 phút, hoặc lúc bấm Bỏ ONE chưa
    nhận): báo ONE bỏ qua (27/12/2026). Chỉ khi ONE ghi đúng mục này của app (app_ref), lỗi thì lượt sau báo lại."""
    if it.get("app_ref") != ref or it.get("status") in NO_SKIP:
        return
    try:
        r = _skip(http, it["id"], ref, reason)
    except httpx.HTTPError:
        return
    if r.status_code != 200:
        log.warning("one_work: ONE trả %s khi báo bỏ mục %s", r.status_code, it["id"])


def _ref(v) -> str:
    from .models import ShortVideo
    return f"{'VID' if isinstance(v, ShortVideo) else 'BAI'}-{v.id}"


def tell_skip(v, skipped: bool, http: httpx.Client | None = None) -> bool | None:
    """Báo ONE khi anh bấm "Bỏ video" / "Khôi phục" (19/12/2026), "Bỏ bài" / "Lấy lại" (27/12/2026) trong app với mục
    từ kế hoạch ONE. POST /ext/v1/content-plan/{id}/skip hoặc /unskip {app_ref VID-/BAI-}. Trả None nếu không phải
    mục ONE / chưa nối ONE, True nếu ONE nhận, False nếu ONE chưa có đường này hoặc lỗi mạng (khi đó anh bấm Bỏ qua
    bên ONE)."""
    if not getattr(v, "one_plan_id", None) or not enabled():
        return None
    own = http is None
    http = http or _client()
    try:
        r = _skip(http, v.one_plan_id, _ref(v), v.one_reason) if skipped else http.request(
            "POST", f"/ext/v1/content-plan/{v.one_plan_id}/unskip", json={"app_ref": _ref(v)})
        return r.status_code == 200
    except httpx.HTTPError:
        return False
    finally:
        if own:
            http.close()


# ---------- 2. Kết quả → ONE ----------

def _key(channel: str) -> str:
    return "posts_" + (re.sub(r"[^a-z0-9]+", "_", (channel or "khac").lower()).strip("_") or "khac")[:30]


def video_rows(session: Session, client: Client, lo: datetime, hi: datetime, label: str) -> list[dict]:
    """Mỗi video ngắn có lượt đăng trong tháng một dòng kind="video" (việc #6, 13/12/2026): kể cả video ngoài kế hoạch
    ONE, video dựng từ clip. id = mã video của app (VID-<id>, đúng mã đã báo ONE khi nhận kế hoạch). Metrics:
    posts_video = số lượt đăng (link) trong tháng, video_views = lượt xem đã ghi của các lượt đó. Thêm theo từng nền
    tảng (ONE-162, bảng Số liệu theo kênh): video_<mã kênh viết thường> = số lượt đăng, views_<mã> = lượt xem, ví dụ
    video_tiktok / views_tiktok, video_shorts / views_shorts (mã trong SHORT_VIDEO_CHANNELS). views_<mã> và video_views
    chỉ gửi khi đã đọc được lượt xem của ít nhất một lượt (views_at có giờ hoặc views > 0): chưa có số thì ONE hiện
    "–" thay vì 0 (review #210 M1). Chỉ số + tên nội bộ
    của video, không gửi link, caption hay tên / SĐT khách."""
    rows = []
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id, ShortVideo.posts != [])
                             .order_by(ShortVideo.id)):
        n = views = 0
        read = False  # review #210 M1: có ít nhất một lượt đã đọc được lượt xem (lượt mới đăng ghi views 0, views_at "")
        per: dict[str, int] = {}
        for p in v.posts or []:
            try:
                at = datetime.fromisoformat(str(p.get("at") or ""))
            except ValueError:
                continue
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            if lo <= at < hi:
                seen = max(0, int(p.get("views") or 0))
                known = bool(p.get("views_at")) or seen > 0
                n += 1
                views += seen
                read = read or known
                kenh = p.get("kenh")
                if kenh in SHORT_VIDEO_CHANNELS:
                    code = kenh.lower()
                    per[f"video_{code}"] = per.get(f"video_{code}", 0) + 1
                    if known:  # chưa đọc được lượt xem (Instagram, link dán tay, chưa tới lượt đọc) thì không gửi số 0 giả
                        per[f"views_{code}"] = per.get(f"views_{code}", 0) + seen
        if n:
            metrics = {"posts": n, "posts_video": n} | ({"video_views": views} if read else {}) | per
            row = {"id": f"VID-{v.id}", "kind": "video", "title": (v.title or f"Video #{v.id}")[:160], "month": label,
                   "metrics": metrics}
            # Không gửi plan_id: ONE chỉ nhận id, kind, title, month, brief_id, metrics (thừa trường → 422 cả lượt,
            # lỗi 16/12/2026). ONE nối mục kế hoạch qua id = VID-<id> (app_ref đã báo khi nhận mục).
            rows.append(row)
    return rows


def results(session: Session, client: Client, months: list[date]) -> list[dict]:
    rows: list[dict] = []
    for first in months:
        lo, hi = _bounds(first)
        label = first.strftime("%Y-%m")
        pubs = dict(session.execute(select(Publication.channel, func.count()).where(
            Publication.client_id == client.id, Publication.status == "DA_DANG", Publication.at >= lo,
            Publication.at < hi).group_by(Publication.channel)).all())
        metrics = {"posts": sum(pubs.values())}
        for ch, n in sorted(pubs.items(), key=lambda x: -x[1])[:MAX_CHANNELS]:
            key = _key(ch)
            metrics[key] = metrics.get(key, 0) + n
        from .models import ZaloOaConnection
        from .zalo_article import month_posts
        n_oa = month_posts(session, client.id, lo, hi)  # bài viết + bài video lên Zalo OA (việc #9)
        if n_oa or session.get(ZaloOaConnection, client.id) is not None:
            metrics["oa_posts"] = n_oa
        rows.append({"id": "BAI-DANG", "kind": "posts", "title": "Bài đã đăng (mọi kênh)", "month": label,
                     "metrics": metrics})
        rows += video_rows(session, client, lo, hi, label)
        last = next_month(first) - timedelta(days=1)
        for c in session.scalars(select(Campaign).where(Campaign.client_id == client.id, Campaign.start_date <= last,
                                                         Campaign.end_date >= first)
                                 .order_by(Campaign.start_date, Campaign.id).limit(MAX_RESULTS // len(months) - 1)):
            leads = session.scalar(select(func.count()).select_from(Lead).where(
                Lead.campaign_id == c.id, Lead.at >= lo, Lead.at < hi)) or 0
            sold = list(session.scalars(select(ErpOrder).join(Attribution, Attribution.order_id == ErpOrder.id).where(
                Attribution.campaign_id == c.id, Attribution.level.in_(("A_TRUC_TIEP", "B_QUY_TAC")),
                ErpOrder.kind == "DON", ErpOrder.status.in_(COUNTED_STATUSES), ErpOrder.order_date >= first,
                ErpOrder.order_date <= last)))
            row = {"id": c.code, "kind": "campaign", "title": c.name[:160] or c.code, "month": label,
                   "metrics": {"inquiries": int(leads), "orders": len(sold),
                               "revenue_minor": max(0, int(sum(orders.counted_revenue(o) for o in sold)))}}
            brief = (c.auto or {}).get("one_brief")
            if isinstance(brief, str) and BRIEF_ID.match(brief):
                row["brief_id"] = brief
            rows.append(row)
    return rows[:MAX_RESULTS]


def send_results(session: Session, client: Client, http: httpx.Client, today: date) -> int:
    current = month_start(today)
    months = [prev_month(current), current]
    with session.begin_nested():  # chỉ đọc; lỗi của chính app không làm hỏng lượt đồng bộ
        rows = results(session, client, months)
    r = _call(http, "POST", "/ext/v1/results", json={"months": [m.strftime("%Y-%m") for m in months], "items": rows})
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi nhận kết quả.", status=502)
    return len(rows)


# ---------- Nhận xét tuần về ONE (ADR-0009 chỗ 6) ----------

def send_week_note(session: Session, client: Client, http: httpx.Client) -> int:
    """Lời nhận xét tuần của trợ lý phân tích (đã XONG) gửi về bản tin sáng ONE, mỗi tuần một lần. Anh xem điều hành ở
    ONE; trang Điều hành của app giữ số chi tiết cho người làm. Đã gửi (hoặc ONE từ chối vì tuần quá cũ) thì ghi
    ai.one_sent = tuần để không gửi lại. Trả 1 khi vừa gửi xong, 0 khi không có gì để gửi."""
    from .analyst_ai import _state
    st = _state(session, client.id)
    if st is None:
        return 0
    ai, week = st.value.get("ai") or {}, (st.value.get("so") or {}).get("tuan")
    if ai.get("status") != "XONG" or not ai.get("text") or not week or ai.get("one_sent") == week:
        return 0
    try:
        r = http.request("POST", "/ext/v1/notes", json={"kind": "week", "period": week, "text": ai["text"]})
    except httpx.HTTPError as e:
        raise BusinessError("ONE_UNREACHABLE", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    if r.status_code == 404:  # ONE chưa lên bản có nhận xét tuần (ONE-206): thử lại lượt sau, không báo lỗi
        return 0
    if r.status_code in (401, 429):
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code not in (200, 422):
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code} khi nhận nhận xét tuần.", status=502)
    st.value = {**st.value, "ai": {**ai, "one_sent": week, "one_refused": r.status_code == 422}}
    session.commit()
    return 1 if r.status_code == 200 else 0


# ---------- Một lượt ----------

def run(session: Session, owner: User | None, http: httpx.Client | None = None, today: date | None = None) -> dict:
    """Nhận việc ONE giao rồi gửi kết quả. Trả {moi, da_nhan, ket_qua}. Lỗi một chiều không chặn chiều kia; lỗi cuối
    cùng (nếu có) báo bằng BusinessError sau khi làm xong phần làm được."""
    if not enabled() or owner is None:
        return {}
    client = session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))
    if client is None:
        return {}
    today = today or datetime.now(timezone.utc).astimezone(VN).date()
    own = http is None
    http = http or _client()
    out: dict = {}
    errors: list[str] = []
    try:
        try:
            out |= take_briefs(session, owner, client, http, today)
        except BusinessError as e:
            session.rollback()
            errors.append(f"việc giao: {e.message}")
        try:
            out |= take_video_plan(session, owner, client, http, today)
        except BusinessError as e:
            session.rollback()
            errors.append(f"kế hoạch video: {e.message}")
        try:
            out |= take_post_plan(session, owner, client, http, today)
            out["bai_da_bao"] = report_posted(session, client, http) + report_video_posted(session, client, http)
            out["so_ngay"] = send_stats(session, client, http, today)
            out["lich"] = one_giao.send_schedule(session, client, http, today)
        except BusinessError as e:
            session.rollback()
            errors.append(f"kế hoạch bài: {e.message}")
        try:
            out["nhan_xet"] = send_week_note(session, client, http)
        except BusinessError as e:
            session.rollback()
            errors.append(f"nhận xét tuần: {e.message}")
        try:
            out["ket_qua"] = send_results(session, client, http, today)
        except BusinessError as e:
            errors.append(f"kết quả: {e.message}")
        except Exception as e:  # noqa: BLE001  (lỗi khi lập số liệu của chính app)
            log.exception("one_work: lập kết quả lỗi")
            errors.append(f"kết quả: app lỗi khi lập số liệu ({type(e).__name__})")
    finally:
        if own:
            http.close()
    if errors:
        raise BusinessError("ONE_WORK", "Chưa xong với ONE (" + "; ".join(errors) + ").", status=502)
    return out


def summary(counts: dict) -> str:
    if not counts:
        return ""
    stopped = f", ONE hủy {counts['huy']} (đã dừng)" if counts.get("huy") else ""
    video = f" Kế hoạch video mới: {counts['video_moi']}." if counts.get("video_moi") else ""
    if counts.get("bai_moi") or counts.get("bai_da_bao"):
        video += f" Bài theo kế hoạch ONE: mới {counts.get('bai_moi', 0)}, báo đã đăng {counts.get('bai_da_bao', 0)}."
    if counts.get("so_ngay"):
        video += f" Số mỗi ngày gửi ONE: {counts['so_ngay']} mục."
    if counts.get("nhan_xet"):
        video += " Đã gửi nhận xét tuần về bản tin sáng ONE."
    return (f"Việc ONE giao: mới {counts.get('moi', 0)}, đang làm {counts.get('da_nhan', 0)}{stopped}. "
            f"Kết quả gửi ONE: {counts.get('ket_qua', 0)} dòng.{video}")
