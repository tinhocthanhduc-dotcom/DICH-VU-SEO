"""Tự lấy lượt xem video ngắn đã đăng (anh Tuấn hỏi "làm ngay được không", 13/12/2026).

- Facebook (Reels, video trên Trang): dùng kết nối Facebook Page sẵn có của khách, đọc /{video_id}/video_insights
  (Meta hay đổi tên chỉ số: đọc được tên nào trong VIEW_METRICS thì dùng tên đó), không được thì đọc trường views.
- YouTube Shorts: YouTube Data API v3 videos?part=statistics bằng khóa API (SEO_YOUTUBE_API_KEY, trống thì thử khóa Gemini).
  Không có khóa mà khách đã nối kênh YouTube (app/video_youtube.py, 14/12/2026) thì đọc bằng chính kết nối đó.
- TikTok (14/12/2026): link tiktok.com/@tên/video/<id> của tài khoản đã nối (app/video_tiktok.py) đọc view_count qua
  POST /v2/video/query/ (quyền video.list, Sandbox được). Link rút gọn (vt.tiktok.com, tiktok.com/t/) thì đọc chuyển hướng lấy mã, nhớ ở p["tt_id"] (15/12/2026).
- Zalo OA (14/12/2026): bài app tự đăng (p["zl_id"], app/video_zalo.py) đọc total_view ở article/getdetail.
- Instagram, link Zalo dán tay: vẫn dán tay.

Chạy đi nhờ lượt đồng bộ mỗi giờ (/n8n/dong-bo-erp): mỗi link đã đăng trong 60 ngày đọc tối đa ~1 lần/ngày. Trang video có
nút "Lấy lượt xem ngay". Lượt xem đọc được ghi đè số dán tay (p["tu_dong"] = True); lỗi ghi p["views_loi"], không chặn gì.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .errors import BusinessError
from .models import ShortVideo

log = logging.getLogger(__name__)

DAYS = 60
EVERY = timedelta(hours=20)
VIEW_METRICS = ("blue_reels_play_count", "fb_reels_total_plays", "total_video_views", "post_video_views")
FB_ID = (re.compile(r"facebook\.com/(?:[^/?#]+/)?reels?/(\d{6,})"), re.compile(r"facebook\.com/(?:[^/?#]+/)?videos/(?:[^/?#]+/)?(\d{6,})"),
         re.compile(r"facebook\.com/watch/?\?(?:[^#]*&)?v=(\d{6,})"))
YT_ID = (re.compile(r"youtube\.com/shorts/([A-Za-z0-9_-]{11})"), re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
         re.compile(r"youtube\.com/watch\?(?:[^#]*&)?v=([A-Za-z0-9_-]{11})"))
YT_URL = "https://www.googleapis.com/youtube/v3/videos"
TT_ID = (re.compile(r"tiktok\.com/@[^/?#]+/video/(\d{8,})"),)
TT_SHORT = re.compile(r"^https?://(?:vt\.tiktok\.com|vm\.tiktok\.com|(?:www\.|m\.)?tiktok\.com/t)/[A-Za-z0-9_-]+/?", re.I)
TT_QUERY = "https://open.tiktokapis.com/v2/video/query/"


def _first(patterns, url: str) -> str:
    for p in patterns:
        m = p.search(url or "")
        if m:
            return m.group(1)
    return ""


def fb_id(url: str) -> str:
    return _first(FB_ID, url)


def yt_id(url: str) -> str:
    return _first(YT_ID, url)


def tt_id(url: str) -> str:
    return _first(TT_ID, url)


def source(post: dict) -> str:
    """'FB' / 'YT' / 'TT' / 'ZL' khi đọc tự động được link này, '' khi phải dán tay."""
    url = str(post.get("url") or "")
    if fb_id(url):
        return "FB"
    if yt_id(url):
        return "YT"
    if tt_id(url) or post.get("tt_id") or TT_SHORT.match(url.strip()):
        return "TT"
    if post.get("kenh") == "ZALO" and post.get("zl_id"):
        return "ZL"
    return ""


def auto_any(v) -> bool:
    return any(source(p) for p in v.posts or [])


def yt_key() -> str:
    s = get_settings()
    return s.youtube_api_key or s.gemini_api_key


# ---------- Đọc một link ----------

def fb_views(g, video_id: str, token: str) -> int:
    from .facebook import is_token_error
    try:
        rows = g.get(f"{video_id}/video_insights", {"access_token": token}).get("data") or []
        got = {}
        for r in rows:
            vals = r.get("values") or [{}]
            v = vals[-1].get("value") if vals else None
            if isinstance(v, (int, float)):
                got[r.get("name")] = int(v)
        for name in VIEW_METRICS:
            if name in got:
                return got[name]
    except BusinessError as e:
        if is_token_error(e):
            raise
    data = g.get(video_id, {"access_token": token, "fields": "views"})
    if isinstance(data.get("views"), (int, float)):
        return int(data["views"])
    raise BusinessError("NO_VIEWS", "Facebook không trả lượt xem cho video này.")


def yt_views(http: httpx.Client, video_id: str, key: str = "", token: str = "") -> int:
    """Đọc bằng khóa API (key) hoặc mã đăng nhập kênh YouTube (token)."""
    params = {"part": "statistics", "id": video_id}
    if key:
        params["key"] = key
    try:
        r = http.get(YT_URL, params=params, headers={"Authorization": f"Bearer {token}"} if token and not key else {})
    except httpx.HTTPError as e:
        raise BusinessError("YT_NETWORK", f"Không kết nối được YouTube ({type(e).__name__}).") from None
    if r.status_code == 403:
        raise BusinessError("YT_KEY", "Khóa Google chưa bật YouTube Data API v3 (hoặc hết lượt hôm nay)." if key else
                            "Kết nối YouTube chưa đọc được lượt xem (chưa bật YouTube Data API v3 hoặc cần kết nối lại).")
    if r.status_code == 401:
        raise BusinessError("YT_TOKEN", "Kết nối YouTube hết hiệu lực, vào thẻ YouTube bấm Kết nối lại.")
    if r.status_code != 200:
        raise BusinessError("YT_ERROR", f"YouTube trả lỗi {r.status_code}.")
    items = (r.json() or {}).get("items") or []
    if not items:
        raise BusinessError("NO_VIEWS", "YouTube không thấy video này (đã xóa hoặc để riêng tư).")
    return int((items[0].get("statistics") or {}).get("viewCount") or 0)


# ---------- Lượt mỗi giờ + nút ----------

def refresh(session: Session, http: httpx.Client | None = None, now: datetime | None = None,
            video_id: int | None = None, force: bool = False) -> dict:
    """Đọc lượt xem các link đã đăng. Trả {"doc": số link đọc được, "loi": [lý do], "tay": số link phải dán tay}."""
    from . import facebook
    now = now or datetime.now(timezone.utc)
    q = select(ShortVideo).where(ShortVideo.posts != [])
    if video_id is not None:
        q = q.where(ShortVideo.id == video_id)
    own = http is None
    http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
    g = facebook.Graph(http)
    out = {"doc": 0, "loi": [], "tay": 0}
    broken: set[int] = set()
    yt_tokens: dict = {}
    tokens: dict = {}
    try:
        for v in session.scalars(q.order_by(ShortVideo.id)).all():
            posts, changed = [dict(p) for p in v.posts or []], False
            for p in posts:
                kind = source(p)
                if not kind:
                    out["tay"] += 1
                    continue
                try:
                    at = datetime.fromisoformat(str(p.get("at") or ""))
                    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
                except ValueError:
                    at = now
                last = p.get("views_at") or ""
                try:
                    fresh = bool(last) and p.get("tu_dong") and \
                        now - datetime.fromisoformat(last).astimezone(timezone.utc) < EVERY
                except ValueError:
                    fresh = False
                if not force and (now - at > timedelta(days=DAYS) or fresh):
                    continue
                try:
                    if kind == "FB":
                        conn = facebook.connection(session, v.client_id)
                        if v.client_id in broken or not facebook.ready(conn):
                            raise BusinessError("NO_FB", "Chưa nối Facebook Page trong app (trang Kết nối Facebook).")
                        try:
                            n = fb_views(g, fb_id(p["url"]), facebook.decrypt(conn.page_token_enc))
                        except BusinessError as e:
                            if facebook.is_token_error(e):
                                conn.error = e.message
                                broken.add(v.client_id)
                            raise
                    elif kind == "TT":
                        vid = tt_id(p["url"]) or str(p.get("tt_id") or "") or tt_resolve(http, p["url"])
                        p["tt_id"] = vid
                        n = tt_views(session, http, v.client_id, vid, tokens)
                    elif kind == "ZL":
                        n = zl_views(session, http, v.client_id, str(p["zl_id"]), tokens)
                    elif yt_key():
                        n = yt_views(http, yt_id(p["url"]), yt_key())
                    else:
                        n = yt_views(http, yt_id(p["url"]), token=_yt_token(session, http, v.client_id, yt_tokens))
                except BusinessError as e:
                    if p.get("views_loi") != e.message[:200]:
                        p["views_loi"], changed = e.message[:200], True
                    out["loi"].append(e.message)
                    continue
                p.update(views=n, views_at=now.isoformat(), tu_dong=True)
                p.pop("views_loi", None)
                changed = True
                out["doc"] += 1
            if changed:
                v.posts = posts
        session.commit()
    finally:
        if own:
            http.close()
    return out


def _yt_token(session: Session, http: httpx.Client, client_id: int, cache: dict) -> str:
    """Mã đăng nhập kênh YouTube của khách (đọc lượt xem khi không có khóa API). Lỗi thì báo cách sửa."""
    from . import video_youtube as vyt
    if client_id not in cache:
        conn = vyt.connection(session, client_id)
        if not vyt.ready(conn):
            cache[client_id] = BusinessError("NO_KEY", "Chưa có khóa Google (YOUTUBE_API_KEY) và chưa nối kênh YouTube "
                                                       "(thẻ YouTube của khách) để đọc lượt xem.")
        else:
            try:
                cache[client_id] = vyt.access_token(vyt.Api(http), conn)
            except BusinessError as e:
                cache[client_id] = e
    got = cache[client_id]
    if isinstance(got, BusinessError):
        raise got
    return got


def _token(cache: dict, key: tuple, get) -> str:
    """Lấy mã đăng nhập một lần mỗi lượt; lỗi cũng nhớ để không gọi lại cho từng video."""
    if key not in cache:
        try:
            cache[key] = get()
        except BusinessError as e:
            cache[key] = e
    got = cache[key]
    if isinstance(got, BusinessError):
        raise got
    return got


def tt_resolve(http: httpx.Client, url: str) -> str:
    """Link chia sẻ rút gọn (vt.tiktok.com/…) → mã video, bằng cách đọc chuyển hướng (tối đa 4 bước)."""
    cur = url.strip()
    for _ in range(4):
        found = tt_id(cur)
        if found:
            return found
        try:
            r = http.get(cur, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0"})
        except httpx.HTTPError:
            break
        nxt = r.headers.get("location", "")
        if not nxt:
            break
        cur = str(httpx.URL(cur).join(nxt))
    raise BusinessError("TT_LINK", "Không mở được link TikTok rút gọn để lấy mã video. Dán link đầy đủ dạng "
                                   "tiktok.com/@tên/video/<số> (mở video trên máy tính, chép thanh địa chỉ).")


def tt_views(session: Session, http: httpx.Client, client_id: int, video_id: str, cache: dict) -> int:
    """Lượt xem video TikTok của tài khoản đã nối (quyền video.list). Mã làm mới TikTok đổi mỗi lần: refresh() commit."""
    from . import video_tiktok as vtt
    conn = vtt.connection(session, client_id)
    if not vtt.ready(conn):
        raise BusinessError("NO_TT", "Chưa nối tài khoản TikTok (thẻ TikTok của khách) nên chưa đọc được lượt xem.")
    api = vtt.Api(http)
    token = _token(cache, ("TT", client_id), lambda: vtt.access_token(api, conn))
    try:
        data = api.post(TT_QUERY, token, {"filters": {"video_ids": [video_id]}}, params={"fields": "id,view_count"})
    except vtt.TikTokError as e:
        if "scope_not_authorized" in e.message:
            raise BusinessError("TT_LIST", "TikTok chưa cho đọc lượt xem: thêm quyền video.list ở app TikTok (tab "
                                           "Sandbox) rồi bấm Kết nối TikTok lại.") from None
        raise
    for it in data.get("videos") or []:
        if str(it.get("id")) == video_id and isinstance(it.get("view_count"), (int, float)):
            return int(it["view_count"])
    raise BusinessError("NO_VIEWS", "TikTok không thấy video này trong tài khoản đã nối (khác tài khoản hoặc đã xóa).")


def zl_views(session: Session, http: httpx.Client, client_id: int, art_id: str, cache: dict) -> int:
    """Lượt xem bài viết video Zalo OA (article/getdetail → total_view)."""
    from . import video_zalo as vzl
    conn = vzl.connection(session, client_id)
    if not vzl.ready(conn):
        raise BusinessError("NO_ZL", "Chưa nối Zalo OA (thẻ Zalo OA của khách) nên chưa đọc được lượt xem.")
    api = vzl.Api(http)
    token = _token(cache, ("ZL", client_id), lambda: vzl.access_token(session, api, conn))
    d = api.get(vzl.DETAIL_URL, token, params={"id": art_id})
    if not isinstance(d.get("total_view"), (int, float)):
        raise BusinessError("NO_VIEWS", "Zalo không trả lượt xem cho bài này (bài đã xóa hoặc đang ẩn).")
    return int(d["total_view"])


def summary(out: dict) -> str:
    parts = [f"Đã lấy lượt xem tự động {out['doc']} link."]
    if out["loi"]:
        parts.append("Chưa đọc được: " + "; ".join(dict.fromkeys(out["loi"])) + ".")
    if out["tay"]:
        parts.append(f"{out['tay']} link vẫn dán tay (Instagram, link Zalo dán tay).")
    return " ".join(parts)
