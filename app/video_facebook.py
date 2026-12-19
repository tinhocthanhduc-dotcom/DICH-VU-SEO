"""Tự đăng video ngắn đã duyệt lên Facebook Page (anh Tuấn chọn 14/12/2026: "làm trước facebook").

Dùng kết nối Facebook Page sẵn có (app/facebook.py), không cần quyền mới: Reels Publishing API chỉ cần pages_show_list,
pages_read_engagement, pages_manage_posts (đã có từ Đợt A).

- Kênh "Facebook Reels" (REELS): video dọc 9:16, 3–90 giây → /{page}/video_reels (start → tải lên rupload → finish).
  Video không hợp Reels (ngang 16:9 hoặc dài hơn 90 giây) thì đăng thành video thường trên Trang.
- Kênh "Facebook (video)" (FB): video thường trên Trang → /{page}/videos.
- Khi nào đăng: video Đã duyệt (bản mới nhất), có tick kênh Facebook Reels hoặc Facebook (video), chưa ghi link Facebook
  tay. Có "Ngày dự kiến đăng" thì đăng lúc giờ đăng Facebook của khách (mặc định 19:30, đổi ở trang Đội AI) ngày đó;
  không có ngày thì đăng ngay khi duyệt. Ngày dự kiến đã qua quá 2 ngày thì KHÔNG tự đăng (tránh video cũ bỗng lên
  Page), bấm "Đăng lên Facebook ngay" nếu vẫn muốn.
- Lượt mỗi giờ (/n8n/dong-bo-erp) đăng video đến giờ + kiểm video Facebook đang xử lý; lỗi xử lý thì gỡ link, ghi lý do.
- Chống đăng trùng: khóa hành động video:{id}:FACEBOOK (bảng actions). Lỗi tự thử lại tối đa 3 lần, sau đó chờ bấm tay.
- Bản thử (staging) không bao giờ ghi lên Facebook (Graph chặn).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, bundles, facebook, permissions
from . import short_video as sv
from .config import get_settings
from .errors import BusinessError
from .images import path_of
from .models import Action, ShortVideo, User

REEL_MIN, REEL_MAX = 3, 90          # giây, theo Reels Publishing API
LATE_DAYS = 2                        # ngày dự kiến đã qua quá chừng này thì không tự đăng
AUTO_TRIES = 3                       # lỗi quá chừng này lần thì thôi tự thử, chờ bấm tay
PER_RUN = 3                          # mỗi lượt giờ đăng tối đa 3 video (Facebook giới hạn 30 video/Trang/24 giờ)
# Video từ kế hoạch ONE (one_plan_id) không bị trần PER_RUN và không tính vào trần (anh chốt 19/12/2026); vẫn phải duyệt.
BY = "Tự đăng (app)"
LABEL = {"REELS": "Facebook Reels", "FB": "video trên Trang Facebook"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def key(v: ShortVideo) -> str:
    return f"video:{v.id}:FACEBOOK"


def ratio(v: ShortVideo) -> str:
    return (v.plan or {}).get("khung", "") if v.kind == "THANH" else "9:16"


def reel_ok(v: ShortVideo) -> bool:
    return ratio(v) == "9:16" and REEL_MIN <= int(v.duration or 0) <= REEL_MAX


def wanted(v: ShortVideo) -> str:
    """Kênh Facebook anh tick cho video: 'REELS', 'FB' hoặc '' (không tick kênh Facebook nào)."""
    chans = v.channels or []
    return "REELS" if "REELS" in chans else "FB" if "FB" in chans else ""


def target(v: ShortVideo, prefer: str = "") -> str:
    """Kiểu đăng thật: Reels nếu muốn Reels và video hợp Reels, không thì video thường trên Trang."""
    want = prefer or wanted(v) or "REELS"
    return "REELS" if want == "REELS" and reel_ok(v) else "FB"


def fb_post(v: ShortVideo) -> dict | None:
    for p in v.posts or []:
        if p.get("kenh") in ("REELS", "FB"):
            return p
    return None


def action(session: Session, v: ShortVideo) -> Action | None:
    return session.scalar(select(Action).where(Action.business_key == key(v)))


def when(v: ShortVideo) -> datetime | None:
    """Giờ đăng theo Ngày dự kiến đăng; None = đăng ngay."""
    if v.planned_on is None:
        return None
    d = v.planned_on
    return datetime(d.year, d.month, d.day, *facebook.post_time(v.client), tzinfo=facebook.VN)


def too_late(v: ShortVideo, now: datetime | None = None) -> bool:
    now = now or _now()
    today = now.astimezone(facebook.VN).date()
    if v.planned_on is not None:
        return v.planned_on < today - timedelta(days=LATE_DAYS)
    return v.approved_at is None or v.approved_at < now - timedelta(days=LATE_DAYS)


def message(v: ShortVideo) -> str:
    return "\n\n".join(s for s in ((v.caption or "").strip(), (v.hashtags or "").strip()) if s)


def state(session: Session, v: ShortVideo, now: datetime | None = None) -> dict:
    """Tình trạng Facebook của video cho trang video."""
    now = now or _now()
    conn = facebook.connection(session, v.client_id)
    a = action(session, v)
    post = fb_post(v)
    out = {"noi": facebook.ready(conn), "post": post, "xu_ly": bool(post and post.get("fb_xu_ly")),
           "loi": a.error if a is not None and a.status == "LOI" else "", "tries": a.tries if a is not None else 0,
           "kieu": target(v), "muon": wanted(v), "hen": "", "qua_han": False,
           "nut": v.status in ("DA_DUYET", "DA_DANG") and sv.can_download(v) and post is None}
    if out["muon"] and post is None and not too_late(v, now):
        at = when(v)
        out["hen"] = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at and at > now else "ngay"
    elif out["muon"] and post is None:
        out["qua_han"] = True
    return out


def due(session: Session, v: ShortVideo, now: datetime | None = None) -> bool:
    now = now or _now()
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v) or not wanted(v) or fb_post(v) is not None:
        return False
    if too_late(v, now):
        return False
    at = when(v)
    if at is not None and at > now:
        return False
    a = action(session, v)
    return a is None or (a.status == "LOI" and a.tries < AUTO_TRIES)


# ---------- Gọi Facebook ----------

def _upload_reel(g: facebook.Graph, page_id: str, token: str, raw: bytes, text: str) -> str:
    start = g.post(f"{page_id}/video_reels", {"upload_phase": "start", "access_token": token})
    vid = str(start.get("video_id") or "")
    if not vid:
        raise BusinessError("FB_NO_ID", "Facebook không cấp mã video Reels. Thử lại sau ít phút.")
    url = f"https://rupload.facebook.com/video-upload/{get_settings().facebook_graph_version}/{vid}"
    up = g.raw("POST", url, headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(raw)),
                                     "Content-Type": "application/octet-stream"}, content=raw)
    if up.get("success") is False:
        raise BusinessError("FB_UPLOAD", "Tải video lên Facebook không xong. Thử lại sau.")
    data = {"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "access_token": token}
    if text:
        data["description"] = text
    g.post(f"{page_id}/video_reels", data)
    return vid


def _upload_video(g: facebook.Graph, page_id: str, token: str, raw: bytes, name: str, text: str) -> str:
    url = f"https://graph-video.facebook.com/{get_settings().facebook_graph_version}/{page_id}/videos"
    data = {"access_token": token, "published": "true"}
    if text:
        data["description"] = text
    out = g.raw("POST", url, data=data, files={"source": (name, raw, "video/mp4")})
    vid = str(out.get("id") or "")
    if not vid:
        raise BusinessError("FB_NO_ID", "Facebook không trả mã video vừa đăng. Mở Page kiểm tra trước khi bấm lại.")
    return vid


def link_of(kind: str, page_id: str, vid: str) -> str:
    return f"https://www.facebook.com/reel/{vid}" if kind == "REELS" else f"https://www.facebook.com/{page_id}/videos/{vid}"


def publish(session: Session, user: User, video_id: int, http: httpx.Client | None = None, actor: str = "",
            prefer: str = "") -> ShortVideo:
    """Đăng video đã duyệt lên Page. `user` là người bấm (hoặc Chủ khi máy tự đăng)."""
    v = sv.get_video(session, user, video_id)
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt bản mới nhất, chưa đăng lên Facebook được.")
    if fb_post(v) is not None:
        raise BusinessError("ALREADY_DONE", "Video này đã có link Facebook rồi, không đăng lần hai.")
    conn = facebook.connection(session, v.client_id)
    if not facebook.ready(conn):
        raise BusinessError("NO_FACEBOOK", "Khách chưa nối Facebook Page. Vào tab Facebook để kết nối, hoặc tải video "
                                           "về đăng tay.")
    path = path_of(v.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ, bấm Dựng lại hoặc tải video lên lại.")
    k = key(v)
    if bundles.start(session, v.client_id, k, "VIDEO_FACEBOOK") is None:
        raise BusinessError("ALREADY_DONE", "Video này đã lên Facebook rồi, không đăng lần hai.")
    v = session.get(ShortVideo, video_id)
    conn = facebook.connection(session, v.client_id)
    kind = target(v, prefer)
    g = facebook.Graph(http)
    token = facebook.decrypt(conn.page_token_enc)
    try:
        raw = path.read_bytes()
        text = message(v)
        vid = (_upload_reel(g, conn.page_id, token, raw, text) if kind == "REELS"
               else _upload_video(g, conn.page_id, token, raw, sv.download_name(v), text))
    except BusinessError as e:
        session.rollback()
        if facebook.is_token_error(e):
            facebook.connection(session, v.client_id).error = e.message
        bundles.fail(session, k, e.message)
        audit.log(session, user.id, "short_video.facebook_fail", v.client_id, video_id=video_id, loi=e.message[:300])
        session.commit()
        raise
    link = link_of(kind, conn.page_id, vid)
    posts = list(v.posts or [])
    posts.append({"kenh": kind, "url": link, "at": _now().isoformat(), "by": actor or user.full_name, "views": 0,
                  "views_at": "", "fb_id": vid, "fb_xu_ly": True, "tu_dang": True})
    v.posts, v.status = posts, "DA_DANG"
    v.version += 1
    bundles.finish(session, k, {"video_id": vid, "kieu": kind, "link": link})
    audit.log(session, user.id, "short_video.facebook", v.client_id, video_id=v.id, fb_video=vid, kieu=kind)
    session.commit()
    return v


def publish_now(session: Session, user: User, video_id: int, http: httpx.Client | None = None) -> str:
    """Nút "Đăng lên Facebook ngay" (Chủ / Người duyệt)."""
    permissions.require_approve(session, user, "")
    a = action(session, sv.get_video(session, user, video_id))
    if a is not None and a.status == "LOI":
        a.tries = 0  # bấm tay: cho máy tự thử lại từ đầu nếu lần này lỗi
        session.commit()
    v = publish(session, user, video_id, http=http)
    return f"Đã gửi video lên {LABEL[fb_post(v)['kenh']]}. Facebook xử lý vài phút rồi mới hiện trên Page."


def after_approve(session: Session, user: User, video_id: int, http: httpx.Client | None = None,
                  now: datetime | None = None) -> str:
    """Gọi ngay sau khi duyệt: đến giờ thì đăng luôn, chưa thì báo giờ sẽ tự đăng. Lỗi không làm hỏng việc duyệt."""
    v = sv.get_video(session, user, video_id)
    if not wanted(v) or fb_post(v) is not None or not facebook.ready(facebook.connection(session, v.client_id)):
        return ""
    if not due(session, v, now):
        st = state(session, v, now)
        return f" Sẽ tự lên {LABEL[target(v)]} lúc {st['hen']}." if st["hen"] and st["hen"] != "ngay" else ""
    try:
        v = publish(session, user, video_id, http=http)
    except BusinessError as e:
        session.rollback()
        return f" Chưa lên Facebook được: {e.message} App sẽ tự thử lại trong giờ tới."
    return f" Đã gửi lên {LABEL[fb_post(v)['kenh']]} (Facebook xử lý vài phút)."


# ---------- Lượt mỗi giờ ----------

def _check(session: Session, g: facebook.Graph, v: ShortVideo) -> bool:
    """Kiểm video Facebook đang xử lý. True nếu có thay đổi."""
    conn = facebook.connection(session, v.client_id)
    if not facebook.ready(conn):
        return False
    posts = [dict(p) for p in v.posts or []]
    p = next((p for p in posts if p.get("kenh") in ("REELS", "FB") and p.get("fb_xu_ly")), None)
    if p is None:
        return False
    data = g.get(str(p.get("fb_id")), {"fields": "status,permalink_url",
                                       "access_token": facebook.decrypt(conn.page_token_enc)})
    st = data.get("status") or {}
    err = ""
    for phase in ("uploading_phase", "processing_phase", "publishing_phase"):
        ph = st.get(phase) or {}
        if ph.get("status") == "error":
            err = str((ph.get("error") or {}).get("message") or f"lỗi ở bước {phase}")
    if st.get("video_status") == "error" and not err:
        err = "Facebook không xử lý được video."
    if err:
        posts.remove(p)
        v.posts = posts
        if not any(x.get("url") for x in posts):
            v.status = "DA_DUYET"
        a = action(session, v)
        if a is not None:
            a.status, a.error, a.updated_at = "LOI", f"Facebook báo lỗi khi xử lý video: {err}"[:2000], _now()
        v.version += 1
        return True
    published = (st.get("publishing_phase") or {}).get("status") == "complete" or st.get("video_status") == "ready"
    if not published:
        try:
            old = _now() - datetime.fromisoformat(str(p.get("at"))) > timedelta(days=1)
        except (TypeError, ValueError):
            old = True
        if not old:
            return False
        p["fb_xu_ly"] = False  # quá 1 ngày vẫn chưa báo xong: thôi kiểm, giữ link (thường video vẫn đã lên)
        v.posts = posts
        return True
    url = str(data.get("permalink_url") or "")
    if url.startswith("/"):
        url = "https://www.facebook.com" + url
    p["fb_xu_ly"] = False
    from .video_views import fb_id
    if url.startswith("https://") and fb_id(url):  # link lạ (không đọc được lượt xem) thì giữ link app dựng
        p["url"] = url[:500]
    v.posts = posts
    return True


def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    now = now or _now()
    done = {"dang": 0, "loi": 0, "xong_xu_ly": 0}
    used = 0  # lượt đăng/lỗi của video thường trong lượt này (video ONE không tính)
    owner = facebook._owner_user(session)
    if owner is None:
        return done
    rows = session.scalars(select(ShortVideo).where(ShortVideo.status.in_(("DA_DUYET", "DA_DANG")))
                           .order_by(ShortVideo.planned_on.nulls_last(), ShortVideo.id)).all()
    g = facebook.Graph(http)
    for v in rows:
        if any(p.get("fb_xu_ly") for p in v.posts or []):
            try:
                if _check(session, g, v):
                    done["xong_xu_ly"] += 1
                session.commit()
            except BusinessError:
                session.rollback()
            continue
        if (not v.one_plan_id and used >= PER_RUN) or not facebook.ready(facebook.connection(session, v.client_id)):
            continue
        if not due(session, v, now):
            continue
        try:
            publish(session, owner, v.id, http=http, actor=BY)
            done["dang"] += 1
            used += 0 if v.one_plan_id else 1
        except BusinessError:
            session.rollback()
            done["loi"] += 1
            used += 0 if v.one_plan_id else 1
    return done
