"""Màn "Việc ONE giao" (anh Tuấn 29/12/2026: "2 app chạy độc lập… app phân rõ việc do ONE giao").

Việc ONE giao là việc anh đã duyệt bên ONE rồi mới sang đây: chiến dịch nháp, bài web, Facebook, Zalo OA, Google, video.
Tệp này giữ phần quyền của app với làn đó, tách khỏi việc app tự làm:
- Công tắc nhận từng loại. Tắt: việc mới nằm chờ bên ONE, app không tạo gì. Bật lại: chỉ nhận mục có ngày từ hôm bật.
- Trần riêng mỗi tuần từng kênh. Quá trần: bỏ kèm lý do, báo ONE. Trần Facebook chung (team_base.fb_cap) vẫn áp trước.
- Danh sách việc ONE giao (chờ làm, đã làm, đã bỏ kèm lý do) và so hai nguồn: app tự làm với ONE giao.
- Gửi ONE lịch bài 14 ngày tới của app (ngày, kênh, chủ đề) và loại đang tắt nhận, để ONE không đề xuất trùng.
Cài đặt nằm trong Client.team_quota["one_lane"]: {"off": [...], "since": {loại: ngày}, "cap": {kênh: số}, "v": phiên bản}.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import CHANNELS, CONTENT_STATUSES, SHORT_VIDEO_STATUSES, Campaign, Client, ContentItem, Publication, ShortVideo, User

log = logging.getLogger(__name__)
KEY = "one_lane"
# loại → (tên, mã kênh bên ONE)
KINDS = {"CHIEN_DICH": ("Chiến dịch", "campaign"), "WEB": ("Bài web", "wordpress"), "FACEBOOK": ("Bài Facebook", "facebook_page"),
         "ZALO": ("Bài Zalo OA", "zalo_oa"), "GOOGLE": ("Bài Google", "google_business"), "VIDEO": ("Video ngắn", "video")}
CAPS = {"WEB": 7, "FACEBOOK": 3, "ZALO": 7, "GOOGLE": 7, "VIDEO": 7}   # mặc định, mỗi tuần (Thứ 2 đến Chủ nhật)
CAP_MAX = 30
# Mã lý do bỏ, lưu ở one_reason và báo ONE. Trống = người bấm bỏ trong app.
APP_TAKEN, OVER_CAP, BY_USER = "app_taken", "over_cap", "app_user"
FILTERS = {"": "Tất cả", "cho": "Chờ làm", "xong": "Đã làm", "bo": "Đã bỏ"}
DAYS = 30            # so hai nguồn: bài đăng trong chừng này ngày
AHEAD = 14           # lịch gửi ONE
MAX_SCHEDULE = 300


# ---------- cài đặt ----------

def _raw(client: Client) -> dict:
    v = (client.team_quota or {}).get(KEY)
    return v if isinstance(v, dict) else {}


def version(client: Client) -> int:
    v = _raw(client).get("v")
    return v if isinstance(v, int) else 0


def takes(client: Client, kind: str) -> bool:
    return kind not in (_raw(client).get("off") or [])


def accepts(client: Client, kind: str, planned_on: str) -> bool:
    """Nhận mục mới này không: loại đang bật, và mục không thuộc những ngày loại đó đang tắt."""
    since = (_raw(client).get("since") or {}).get(kind) or ""
    return takes(client, kind) and str(planned_on or "")[:10] >= since


def cap(client: Client, channel: str) -> int:
    v = (_raw(client).get("cap") or {}).get(channel)
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= CAP_MAX else CAPS[channel]


def _edit(session: Session, user: User, client_id: int, ver) -> Client:
    from .clients import get_client
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ chỉnh việc ONE giao.", status=403)
    get_client(session, user, client_id)
    c = session.scalar(select(Client).where(Client.id == client_id).with_for_update().execution_options(populate_existing=True))
    if str(version(c)) != str(ver):
        raise BusinessError("VERSION_CONFLICT", "Cài đặt vừa được đổi ở nơi khác. Tải lại trang rồi thử lại.")
    return c


def _store(session: Session, user: User, c: Client, new: dict, **what) -> None:
    c.team_quota = {**(c.team_quota or {}), KEY: {**_raw(c), **new, "v": version(c) + 1}}
    audit.log(session, user.id, "one_lane.settings", c.id, **what)
    session.commit()


def set_take(session: Session, user: User, client_id: int, kind: str, on: bool, ver, today: date) -> None:
    if kind not in KINDS:
        raise BusinessError("BAD_KIND", "Chọn loại việc.")
    c = _edit(session, user, client_id, ver)
    if takes(c, kind) == on:
        return
    off = set(_raw(c).get("off") or []) ^ {kind}
    since = dict(_raw(c).get("since") or {})
    if on:
        since[kind] = today.isoformat()
    _store(session, user, c, {"off": sorted(off), "since": since}, loai=kind, nhan=on)


def set_caps(session: Session, user: User, client_id: int, form: dict, ver) -> None:
    new = {}
    for channel in CAPS:
        raw = str(form.get(channel, "")).strip()
        if not raw.isascii() or not raw.isdigit() or int(raw) > CAP_MAX:
            raise BusinessError("BAD_QUOTA", f"{KINDS[channel][0]}: nhập số từ 0 đến {CAP_MAX}.")
        new[channel] = int(raw)
    c = _edit(session, user, client_id, ver)
    if new != {k: cap(c, k) for k in CAPS}:
        _store(session, user, c, {"cap": new}, tran=new)


def _week(d: date) -> date:
    return d - timedelta(days=d.weekday())


def over_cap(session: Session, item: ContentItem | ShortVideo) -> str:
    """Lý do nếu mục ONE vừa nhận vượt trần riêng của kênh trong tuần đó, "" khi còn chỗ. Mục nhận trước giữ chỗ trước."""
    video = isinstance(item, ShortVideo)
    channel, day = ("VIDEO", item.planned_on) if video else (item.channel, item.planned_date)
    if day is None or channel not in CAPS:
        return ""
    model = ShortVideo if video else ContentItem
    col, week = (model.planned_on if video else model.planned_date), _week(day)
    q = select(func.count(model.id)).where(
        model.client_id == item.client_id, model.one_plan_id.is_not(None), model.id < item.id,
        model.status != ("BO" if video else "DROPPED"), col >= week, col < week + timedelta(days=7))
    if not video:
        q = q.where(ContentItem.channel == channel)
    n = cap(item.client, channel)
    if (session.scalar(q) or 0) < n:
        return ""
    return f"Tuần {week:%d/%m} đã đủ {n} {KINDS[channel][0].lower()} ONE giao (số anh đặt ở trang Việc ONE giao)."


# ---------- danh sách ----------

@dataclass
class Row:
    kind: str
    title: str
    url: str
    day: date | None
    group: str        # cho | xong | bo
    label: str
    why: str = ""


def rows(session: Session, client: Client) -> list[Row]:
    """Mọi việc ONE giao của khách, việc có ngày mới nhất trước."""
    out = []
    for i in session.scalars(select(ContentItem).where(ContentItem.client_id == client.id, ContentItem.one_plan_id.is_not(None))
                             .order_by(ContentItem.id.desc()).limit(1000)):
        bo = i.status == "DROPPED"
        why = next((e.note for e in i.events if e.action == "Bỏ bài"), "") if bo else ""
        out.append(Row(i.channel, i.title, f"/bai/{i.id}", i.planned_date, "bo" if bo else "xong" if i.status == "PUBLISHED" else "cho",
                       CONTENT_STATUSES[i.status], why or ("Bỏ trong app." if bo else "")))
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id, ShortVideo.one_plan_id.is_not(None))
                             .order_by(ShortVideo.id.desc()).limit(1000)):
        bo = v.status == "BO"
        out.append(Row("VIDEO", v.title, f"/video-ngan/{v.id}", v.planned_on, "bo" if bo else "xong" if v.status == "DA_DANG" else "cho",
                       SHORT_VIDEO_STATUSES[v.status], (v.note or "Bỏ trong app.") if bo else ""))
    from .models import CAMPAIGN_STATUSES
    for c in session.scalars(select(Campaign).where(Campaign.client_id == client.id, Campaign.auto["one_brief"].astext.is_not(None))
                             .order_by(Campaign.id.desc()).limit(200)):
        huy = bool((c.auto or {}).get("one_cancelled"))
        out.append(Row("CHIEN_DICH", c.name, f"/chien-dich/{c.id}", c.start_date,
                       "bo" if huy else "xong" if c.status in ("KET_THUC", "DA_DANH_GIA") else "cho",
                       CAMPAIGN_STATUSES[c.status], "ONE đã hủy yêu cầu này." if huy else ""))
    return sorted(out, key=lambda r: (r.day or date.min, r.title), reverse=True)


# ---------- so hai nguồn ----------

@dataclass
class Source:
    label: str
    posts: int = 0
    per: dict | None = None
    views: int = 0
    viewed: int = 0        # số bài đã có số lượt xem
    acts: int = 0
    contacts: int = 0

    @property
    def avg(self) -> int | None:
        return round(self.views / self.viewed) if self.viewed else None


def compare(session: Session, client: Client, today: date) -> list[Source]:
    """Bài và video đăng trong DAYS ngày: app tự làm và ONE giao. Lượt xem, tương tác lấy từ số app đã đọc của từng kênh; lượt
    liên hệ là khách bấm gọi / Zalo / báo giá trên trang của bài web (số 28 ngày ở trang Bài nào ra khách)."""
    from . import one_work, post_results
    lo = datetime.combine(today - timedelta(days=DAYS), time.min, one_work.VN)
    out = {False: Source("App tự làm", per={}), True: Source("ONE giao", per={})}
    contacts = {r.path: r.contacts for r in post_results.build(session, client, today).rows}

    def add(s: Source, name: str, views: int | None, acts: int = 0) -> None:
        s.posts += 1
        s.per[name] = s.per.get(name, 0) + 1
        s.acts += acts
        if views is not None:
            s.views += views
            s.viewed += 1

    seen = set()
    for item, url in session.execute(select(ContentItem, Publication.url).join(Publication, Publication.content_id == ContentItem.id).where(
            Publication.client_id == client.id, Publication.status == "DA_DANG", Publication.at >= lo,
            Publication.channel == ContentItem.channel).order_by(Publication.id.desc())):
        if item.id in seen:
            continue
        seen.add(item.id)
        s, m = out[item.one_plan_id is not None], one_work._post_stats(session, item)
        add(s, CHANNELS[item.channel], m.get("views"), sum(m.get(k, 0) for k in ("reactions", "comments", "shares")))
        if item.channel == "WEB" and url:
            s.contacts += contacts.get(post_results.path_of(url), 0)
    for v in session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id, ShortVideo.posts != [])):
        if _first_post(v) is not None and _first_post(v) >= lo:
            add(out[v.one_plan_id is not None], "Video", one_work._video_views(v))
    return list(out.values())


def _first_post(v: ShortVideo) -> datetime | None:
    ats = []
    for p in v.posts or []:
        try:
            at = datetime.fromisoformat(str((p or {}).get("at") or ""))
        except ValueError:
            continue
        ats.append(at if at.tzinfo else at.replace(tzinfo=timezone.utc))
    return min(ats, default=None)


# ---------- lịch 14 ngày gửi ONE ----------

def schedule(session: Session, client: Client, today: date) -> dict:
    """Bài app TỰ xếp trong AHEAD ngày tới, kể cả hôm nay. Chỉ ngày, kênh, chủ đề; không gửi nội dung bài."""
    end = today + timedelta(days=AHEAD)
    items = [{"day": d.isoformat(), "channel": KINDS[ch][1], "topic": " ".join(t.split())[:200]}
             for d, ch, t in session.execute(select(ContentItem.planned_date, ContentItem.channel, ContentItem.title).where(
                 ContentItem.client_id == client.id, ContentItem.one_plan_id.is_(None), ContentItem.status != "DROPPED",
                 ContentItem.channel.in_([k for k in CAPS if k != "VIDEO"]),
                 ContentItem.planned_date >= today, ContentItem.planned_date < end)
                 .order_by(ContentItem.planned_date, ContentItem.id).limit(MAX_SCHEDULE)) if t.strip()]
    items += [{"day": d.isoformat(), "channel": "video", "topic": " ".join(t.split())[:200]}
              for d, t in session.execute(select(ShortVideo.planned_on, ShortVideo.title).where(
                  ShortVideo.client_id == client.id, ShortVideo.one_plan_id.is_(None), ShortVideo.status != "BO",
                  ShortVideo.planned_on >= today, ShortVideo.planned_on < end)
                  .order_by(ShortVideo.planned_on, ShortVideo.id).limit(MAX_SCHEDULE)) if t.strip()]
    return {"from": today.isoformat(), "days": AHEAD, "items": sorted(items, key=lambda x: x["day"])[:MAX_SCHEDULE],
            "off": [one for k, (_, one) in KINDS.items() if not takes(client, k)]}


def send_schedule(session: Session, client: Client, http: httpx.Client, today: date) -> int:
    """Mỗi lượt đồng bộ gửi lại cả lịch (ONE thay bản cũ). ONE bản cũ chưa có đường này: bỏ qua êm. Trả số bài ONE nhận."""
    from .one_work import SKIP_STATUS
    body = schedule(session, client, today)
    try:
        r = http.request("POST", "/ext/v1/schedule", json=body)
    except httpx.HTTPError:
        return 0
    if r.status_code != 200:
        if r.status_code not in SKIP_STATUS:
            log.warning("one_giao: ONE trả %s khi nhận lịch bài", r.status_code)
        return 0
    return len(body["items"])
