"""Đội AI: tự đăng có hẹn giờ, trần ngày, bỏ bài Facebook dư, Hoãn và Gỡ việc đã tự đăng.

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
from . import team_base as base  # noqa: F401
from .team_base import (  # noqa: F401
    ACTOR, ADOPT_DAYS, APP_CHANNELS, AUTO_KINDS, DAILY_CAP, KINDS_SHORT, NOTICE_HOURS, NOTICE_MIN_HOURS,
    ONE_FLAG, UNDO_DAYS, fb_cap, fb_one_room, fb_room,
)
from .team_track import (  # noqa: F401
    _monday, adopt_ahead, refresh,
)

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
    return base.auto(client)[key]


def _redirect_block(session: Session, t: TeamTask) -> str:
    from .dup_fix import redirect_block
    from .models import DupFix
    kind, _, rid = t.ref.partition(":")
    r = session.get(DupFix, int(rid)) if kind == "dup" and rid.isdigit() else None
    return "không thấy cặp bài" if r is None else redirect_block(session, r)


def block_reason(session: Session, t: TeamTask, item: ContentItem, client: Client) -> str:
    """Rào chắn tự đăng theo loại việc (Đợt 2 tự đăng hoàn toàn). Trống = qua; có chữ = chờ anh duyệt tay."""
    a = base.auto(client)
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
        room = fb_one_room if from_one(t) else fb_room   # bài ONE chỉ lấy suất còn dư sau bài app (29/12/2026)
        if room(session, client, _monday(today_vn()), skip_id=item.id) <= 0:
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
        if not base.auto(item.client)[APP_CHANNELS[item.channel][0]]:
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
    if not base.auto(client)["tu_dang"]:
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
                                                              Client.package == "NOI_BO")) if base.auto(c)["tu_dang"]]
    if not clients:
        return out
    refresh(session, [c.id for c in clients])
    for c in clients:
        version = base.auto(c)["version"]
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
