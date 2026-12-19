"""Tự đăng video ngắn đã duyệt lên YouTube (Shorts), anh Tuấn: "giờ bắt đầu làm tự động với youtube" (14/12/2026).

Cách nối (miễn phí): dự án Google Cloud của chính khách, bật YouTube Data API v3, tạo OAuth Client ID loại Web
application (dùng chung được Client ID của Google Business, chỉ cần thêm link trả về), Chủ bấm "Kết nối YouTube" và đăng
nhập bằng tài khoản Google quản lý kênh. App giữ refresh token (mã hóa), xin quyền youtube.upload + youtube.readonly.

- Khi nào đăng: giống Facebook (app/video_facebook.py). Video Đã duyệt (bản mới nhất), tick kênh "YouTube Shorts", chưa
  có link YouTube. Có "Ngày dự kiến đăng" thì đăng lúc giờ đăng của khách ngày đó (giờ đăng Facebook, mặc định 19:30);
  không có ngày thì đăng ngay khi duyệt. Ngày dự kiến đã qua quá 2 ngày thì không tự đăng, bấm "Đăng lên YouTube ngay".
- Video dọc 9:16 dài tới 3 phút YouTube tự xếp vào Shorts; app thêm #Shorts vào tiêu đề. Link ghi dạng
  youtube.com/shorts/{id} (video ngang thì watch?v=), lượt xem đọc bằng app/video_views.py (khóa API hoặc chính kết nối này).
- Tải lên kiểu resumable (2 bước: xin địa chỉ tải lên, gửi file). Hạn mức mặc định: 100 video/ngày/dự án, dư sức.
- Lượt mỗi giờ (/n8n/dong-bo-erp): đăng video đến giờ (tối đa 3/lượt) + kiểm video YouTube đang xử lý; YouTube từ chối
  (bản quyền, lỗi file) thì gỡ link, ghi lý do. Chống đăng trùng: khóa video:{id}:YOUTUBE (bảng actions), lỗi tự thử 3 lần.
- Bản thử (staging) không bao giờ tải video lên YouTube.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, bundles, facebook, permissions
from . import short_video as sv
from . import video_facebook as vfb
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .images import path_of
from .models import YT_PRIVACY, Action, GoogleBusinessConnection, ShortVideo, User, YouTubeConnection
from .web_publish import decrypt, encrypt

SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly",
          "openid", "email")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CLIENT_ID_TAIL = ".apps.googleusercontent.com"
SHORTS_MAX = 180                     # giây: video dọc tới 3 phút YouTube xếp vào Shorts
AUTO_TRIES = 3
PER_RUN = 3
# Video từ kế hoạch ONE (one_plan_id) không bị trần PER_RUN và không tính vào trần (anh chốt 19/12/2026); vẫn phải duyệt.
CATEGORY = "22"                      # People & Blogs (mặc định YouTube cho kênh cửa hàng)
BY = "Tự đăng (app)"
LABEL = {"SHORTS": "YouTube Shorts", "VIDEO": "YouTube"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- Gọi Google ----------

class YouTubeError(BusinessError):
    def __init__(self, kind: str, message: str):
        super().__init__("YT_" + kind, message, status=400)
        self.kind = kind


def explain(status: int, data: dict) -> YouTubeError:
    """Lỗi Google/YouTube → câu dễ hiểu. kind: TOKEN (cần kết nối lại), QUOTA, DISABLED, CHANNEL, NET, OTHER."""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, str):  # cổng đổi mã: {"error": "invalid_grant", ...}
        if err in ("invalid_grant", "unauthorized_client"):
            return YouTubeError("TOKEN", "Google không nhận mã đăng nhập nữa (hết hạn hoặc bị gỡ quyền). Bấm Kết nối "
                                         "YouTube lại.")
        if err == "invalid_client":
            return YouTubeError("OTHER", "Google báo Client ID hoặc Client Secret sai. Chép lại ở Cloud Console → "
                                         "APIs & Services → Credentials rồi lưu lại.")
        return YouTubeError("OTHER", f"Google từ chối ({err}: {str(data.get('error_description', ''))[:200]}).")
    err = err if isinstance(err, dict) else {}
    reasons = {str(e.get("reason", "")) for e in err.get("errors") or [] if isinstance(e, dict)}
    msg = str(err.get("message", ""))[:300]
    detail = f" (Chi tiết: lỗi {status} {', '.join(sorted(reasons))}: {msg})"
    if reasons & {"quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
        return YouTubeError("QUOTA", "YouTube báo hết lượt đăng hôm nay. App tự thử lại ngày mai." + detail)
    if "accessNotConfigured" in reasons or "SERVICE_DISABLED" in json.dumps(err) or "has not been used" in msg:
        return YouTubeError("DISABLED", "Dự án Google Cloud chưa bật YouTube Data API v3. Vào Cloud Console → APIs & "
                                        "Services → Library, tìm \"YouTube Data API v3\", bấm Enable." + detail)
    if reasons & {"youtubeSignupRequired", "channelNotFound"}:
        return YouTubeError("CHANNEL", "Tài khoản Google vừa đăng nhập chưa có kênh YouTube. Tạo kênh trên YouTube rồi "
                                       "Kết nối YouTube lại." + detail)
    if status == 401 or reasons & {"authError", "insufficientPermissions"}:
        return YouTubeError("TOKEN", "Mã đăng nhập YouTube hết hiệu lực hoặc thiếu quyền tải video. Bấm Kết nối YouTube "
                                     "lại và tick đủ các ô quyền." + detail)
    if status == 403:
        return YouTubeError("OTHER", "YouTube không cho tài khoản này đăng video lên kênh." + detail)
    return YouTubeError("OTHER", "YouTube từ chối yêu cầu." + detail)


class Api:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))

    def _send(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise YouTubeError("NET", "YouTube không trả lời kịp. App tự thử lại sau.") from None
        except httpx.HTTPError as e:
            raise YouTubeError("NET", f"Không kết nối được tới YouTube ({type(e).__name__}). Thử lại sau.") from None
        if r.status_code >= 400:
            try:
                data = r.json()
            except ValueError:
                data = {}
            raise explain(r.status_code, data if isinstance(data, dict) else {})
        return r

    def _json(self, r: httpx.Response) -> dict:
        try:
            data = r.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def token(self, form: dict) -> dict:
        return self._json(self._send("POST", TOKEN_URL, data=form))

    def get(self, url: str, token: str, params: dict | None = None) -> dict:
        return self._json(self._send("GET", url, params=params or {}, headers={"Authorization": f"Bearer {token}"}))

    def upload(self, token: str, meta: dict, raw: bytes) -> dict:
        if get_settings().is_staging:
            raise YouTubeError("STAGING", "Bản thử không đăng lên YouTube (chỉ bản thật mới đăng).")
        start = self._send("POST", UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                           headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                                    "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(raw))},
                           content=json.dumps(meta).encode())
        loc = start.headers.get("location", "")
        if not loc.startswith("https://"):
            raise YouTubeError("OTHER", "YouTube không cấp địa chỉ tải video lên. Thử lại sau ít phút.")
        done = self._send("PUT", loc, headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4"},
                          content=raw)
        return self._json(done)


# ---------- Kết nối ----------

def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/ket-noi/youtube/callback"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int) -> YouTubeConnection | None:
    return session.get(YouTubeConnection, client_id)


def ready(conn: YouTubeConnection | None) -> bool:
    return bool(conn and conn.refresh_token_enc and conn.channel_id and conn.status == "SAN_SANG")


def gbp_app(session: Session, client_id: int) -> GoogleBusinessConnection | None:
    """Client ID đã lưu ở Google Business (cùng dự án Google Cloud thì dùng chung được)."""
    g = session.get(GoogleBusinessConnection, client_id)
    return g if g is not None and g.oauth_client_id and g.oauth_secret_enc else None


def _forget(conn: YouTubeConnection) -> None:
    conn.refresh_token_enc = conn.google_email = conn.channel_id = conn.channel_title = ""
    conn.status, conn.error = "CHUA_NOI", ""


def save_app(session: Session, user: User, client_id: int, oauth_client_id: str, secret: str,
             from_gbp: bool = False) -> YouTubeConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    secret_enc = ""
    if from_gbp:
        g = gbp_app(session, client.id)
        if g is None:
            raise BusinessError("NO_GBP_APP", "Chưa lưu Client ID ở trang Google Business, nhập Client ID mới ở đây.",
                                status=400)
        cid, secret_enc = g.oauth_client_id, g.oauth_secret_enc
    else:
        cid = (oauth_client_id or "").strip()
        if not cid.endswith(CLIENT_ID_TAIL) or len(cid) > 120 or " " in cid:
            raise BusinessError("BAD_CLIENT_ID", "Client ID có dạng 123456-abc.apps.googleusercontent.com (Cloud Console "
                                                 "→ APIs & Services → Credentials).", status=400)
        secret = (secret or "").strip()
        if secret and (len(secret) < 20 or " " in secret):
            raise BusinessError("BAD_SECRET", "Client Secret thường bắt đầu bằng GOCSPX-, chép ở cùng chỗ với Client ID.",
                                status=400)
        secret_enc = encrypt(secret) if secret else ""
    conn = connection(session, client.id)
    if conn is None:
        if not secret_enc:
            raise BusinessError("SECRET_REQUIRED", "Cần Client Secret.", status=400)
        conn = YouTubeConnection(client_id=client.id, oauth_client_id=cid, oauth_secret_enc=secret_enc)
        session.add(conn)
    else:
        if conn.oauth_client_id != cid:  # đổi dự án: mã cũ thuộc dự án cũ
            _forget(conn)
        conn.oauth_client_id = cid
        if secret_enc:
            conn.oauth_secret_enc = secret_enc
    audit.log(session, user.id, "youtube.app", client.id, oauth_client_id=cid, dung_chung_gbp=from_gbp)
    session.commit()
    return conn


def login_url(session: Session, user: User, client_id: int) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_secret_enc:
        raise BusinessError("NO_APP", "Nhập Client ID và Client Secret trước.", status=400)
    conn.oauth_state = f"{client.id}.{secrets.token_urlsafe(24)}"
    session.commit()
    q = urlencode({"client_id": conn.oauth_client_id, "redirect_uri": redirect_uri(), "response_type": "code",
                   "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent select_account",
                   "include_granted_scopes": "true", "state": conn.oauth_state})
    return f"{AUTH_URL}?{q}"


def _channel(api: Api, token: str) -> dict:
    items = api.get(f"{API}/channels", token, {"part": "snippet", "mine": "true"}).get("items") or []
    if not items:
        raise YouTubeError("CHANNEL", "Tài khoản Google vừa đăng nhập chưa có kênh YouTube. Tạo kênh trên YouTube (hoặc "
                                      "khi đăng nhập chọn đúng kênh của cửa hàng) rồi Kết nối YouTube lại.")
    return {"id": str(items[0].get("id", "")), "title": str((items[0].get("snippet") or {}).get("title", ""))}


def finish_login(session: Session, user: User, state: str, code: str, error: str = "",
                 http: httpx.Client | None = None) -> YouTubeConnection:
    cid = (state or "").split(".", 1)[0]
    if not cid.isdigit():
        raise BusinessError("BAD_STATE", "Link trả về từ Google không hợp lệ. Bấm Kết nối YouTube lại.", status=400)
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", "Link trả về từ Google đã cũ hoặc không khớp. Bấm Kết nối YouTube lại.", status=400)
    conn.oauth_state = ""
    if error or not code:
        session.commit()
        raise BusinessError("YT_DENIED", "Google chưa cấp quyền (anh bấm Hủy hoặc bỏ tick). Bấm Kết nối YouTube lại và "
                                         "tick đủ các ô quyền YouTube.", status=400)
    api = Api(http)
    tok = api.token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                     "client_id": conn.oauth_client_id, "client_secret": decrypt(conn.oauth_secret_enc)})
    if "youtube.upload" not in str(tok.get("scope", "youtube.upload")):
        session.commit()
        raise BusinessError("YT_SCOPE", "Anh chưa tick quyền tải video lên YouTube. Bấm Kết nối YouTube lại và tick ô đó.",
                            status=400)
    if not tok.get("refresh_token"):
        raise BusinessError("YT_NO_REFRESH", "Google không trả mã dài hạn. Bấm Kết nối YouTube lại.", status=400)
    conn.refresh_token_enc = encrypt(tok["refresh_token"])
    access = str(tok.get("access_token", ""))
    try:
        conn.google_email = str(api.get(USERINFO_URL, access).get("email", ""))[:200]
    except BusinessError:
        conn.google_email = ""
    conn.connected_by, conn.connected_at = user.full_name[:120], _now()
    try:
        ch = _channel(api, access)
    except YouTubeError as e:
        conn.channel_id = conn.channel_title = ""
        conn.status, conn.error = "LOI", e.message
    else:
        conn.channel_id, conn.channel_title = ch["id"][:40], ch["title"][:200]
        conn.status, conn.error = "SAN_SANG", ""
    audit.log(session, user.id, "youtube.login", client.id, email=conn.google_email, channel=conn.channel_id)
    session.commit()
    return conn


def access_token(api: Api, conn: YouTubeConnection) -> str:
    if not conn.refresh_token_enc:
        raise YouTubeError("TOKEN", "Chưa kết nối YouTube. Bấm Kết nối YouTube.")
    tok = api.token({"grant_type": "refresh_token", "refresh_token": decrypt(conn.refresh_token_enc),
                     "client_id": conn.oauth_client_id, "client_secret": decrypt(conn.oauth_secret_enc)})
    return str(tok.get("access_token", ""))


def check_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> YouTubeConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.refresh_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối YouTube trước.", status=400)
    api = Api(http)
    try:
        ch = _channel(api, access_token(api, conn))
    except YouTubeError as e:
        _broken(conn, e)
    else:
        conn.channel_id, conn.channel_title = ch["id"][:40], ch["title"][:200]
        conn.status, conn.error = "SAN_SANG", ""
    session.commit()
    return conn


def set_privacy(session: Session, user: User, client_id: int, privacy: str) -> YouTubeConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    if privacy not in YT_PRIVACY:
        raise BusinessError("BAD_PRIVACY", "Chọn chế độ hiển thị video.", status=400)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_APP", "Nhập Client ID và Client Secret trước.", status=400)
    conn.privacy = privacy
    audit.log(session, user.id, "youtube.privacy", client.id, privacy=privacy)
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is not None:
        _forget(conn)
        audit.log(session, user.id, "youtube.disconnect", client.id)
        session.commit()


def _broken(conn: YouTubeConnection, e: YouTubeError) -> None:
    """Lỗi do kết nối (mất quyền, chưa bật API, không có kênh) → ghi lên kết nối để trang Kết nối báo đỏ."""
    if e.kind in ("TOKEN", "DISABLED", "CHANNEL"):
        conn.status, conn.error = "LOI", e.message
        if e.kind == "TOKEN":
            conn.refresh_token_enc = ""


# ---------- Video ----------

def key(v: ShortVideo) -> str:
    return f"video:{v.id}:YOUTUBE"


def wanted(v: ShortVideo) -> bool:
    return "SHORTS" in (v.channels or [])


def shorts_ok(v: ShortVideo) -> bool:
    return vfb.ratio(v) == "9:16" and 0 < int(v.duration or 0) <= SHORTS_MAX


def yt_post(v: ShortVideo) -> dict | None:
    for p in v.posts or []:
        if p.get("kenh") == "SHORTS":
            return p
    return None


def action(session: Session, v: ShortVideo) -> Action | None:
    return session.scalar(select(Action).where(Action.business_key == key(v)))


_BAD = re.compile(r"[<>]")


def title_of(v: ShortVideo) -> str:
    """Tiêu đề YouTube (tối đa 100 ký tự, không có < >): câu mở đầu 3 giây, không có thì tên video; Shorts thêm #Shorts."""
    base = re.sub(r"\s+", " ", _BAD.sub("", (v.hook or "").strip() or (v.title or "").strip())).strip() or "Video"
    tag = " #Shorts" if shorts_ok(v) else ""
    if len(base) + len(tag) > 100:
        base = base[:100 - len(tag) - 1].rstrip() + "…"
    return base + tag


def description_of(v: ShortVideo) -> str:
    from .video_thanh_pham import channel_text
    text = _BAD.sub("", channel_text(v, "SHORTS") or vfb.message(v))
    while len(text.encode()) > 4900:
        text = text[:-50]
    return text


def tags_of(v: ShortVideo) -> list[str]:
    tags = [t.lstrip("#") for t in re.findall(r"#[\w]+", v.hashtags or "")]
    out, size = [], 0
    for t in dict.fromkeys(tags):
        if size + len(t) + 1 > 450:
            break
        out.append(t)
        size += len(t) + 1
    return out


def link_of(v: ShortVideo, vid: str) -> str:
    return f"https://www.youtube.com/shorts/{vid}" if shorts_ok(v) else f"https://www.youtube.com/watch?v={vid}"


def state(session: Session, v: ShortVideo, now: datetime | None = None) -> dict:
    """Tình trạng YouTube của video cho trang video."""
    now = now or _now()
    conn = connection(session, v.client_id)
    a = action(session, v)
    post = yt_post(v)
    out = {"noi": ready(conn), "post": post, "xu_ly": bool(post and post.get("yt_xu_ly")),
           "loi": a.error if a is not None and a.status == "LOI" else "", "tries": a.tries if a is not None else 0,
           "shorts": shorts_ok(v), "muon": wanted(v), "hen": "", "qua_han": False,
           "che_do": YT_PRIVACY.get(conn.privacy, "") if conn else "",
           "rieng_tu": bool(post and post.get("yt_rieng_tu")),
           "nut": v.status in ("DA_DUYET", "DA_DANG") and sv.can_download(v) and post is None}
    if out["muon"] and post is None and not vfb.too_late(v, now):
        at = vfb.when(v)
        out["hen"] = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at and at > now else "ngay"
    elif out["muon"] and post is None:
        out["qua_han"] = True
    return out


def due(session: Session, v: ShortVideo, now: datetime | None = None) -> bool:
    now = now or _now()
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v) or not wanted(v) or yt_post(v) is not None:
        return False
    if vfb.too_late(v, now):
        return False
    at = vfb.when(v)
    if at is not None and at > now:
        return False
    a = action(session, v)
    return a is None or (a.status == "LOI" and a.tries < AUTO_TRIES)


def publish(session: Session, user: User, video_id: int, http: httpx.Client | None = None, actor: str = "") -> ShortVideo:
    """Tải video đã duyệt lên kênh YouTube. `user` là người bấm (hoặc Chủ khi máy tự đăng)."""
    v = sv.get_video(session, user, video_id)
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt bản mới nhất, chưa đăng lên YouTube được.")
    if yt_post(v) is not None:
        raise BusinessError("ALREADY_DONE", "Video này đã có link YouTube rồi, không đăng lần hai.")
    conn = connection(session, v.client_id)
    if not ready(conn):
        raise BusinessError("NO_YOUTUBE", "Khách chưa nối kênh YouTube. Vào thẻ YouTube của khách để kết nối, hoặc tải "
                                          "video về đăng tay.")
    path = path_of(v.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ, bấm Dựng lại hoặc tải video lên lại.")
    k = key(v)
    if bundles.start(session, v.client_id, k, "VIDEO_YOUTUBE") is None:
        raise BusinessError("ALREADY_DONE", "Video này đã lên YouTube rồi, không đăng lần hai.")
    v = session.get(ShortVideo, video_id)
    conn = connection(session, v.client_id)
    privacy = conn.privacy if conn.privacy in YT_PRIVACY else "public"
    meta = {"snippet": {"title": title_of(v), "description": description_of(v), "tags": tags_of(v),
                        "categoryId": CATEGORY, "defaultLanguage": "vi", "defaultAudioLanguage": "vi"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "embeddable": True}}
    api = Api(http)
    try:
        out = api.upload(access_token(api, conn), meta, path.read_bytes())
        vid = str(out.get("id") or "")
        if not vid:
            raise YouTubeError("OTHER", "YouTube không trả mã video vừa đăng. Mở YouTube Studio kiểm tra trước khi bấm lại.")
    except YouTubeError as e:
        session.rollback()
        _broken(connection(session, v.client_id), e)
        bundles.fail(session, k, e.message)
        audit.log(session, user.id, "short_video.youtube_fail", v.client_id, video_id=video_id, loi=e.message[:300])
        session.commit()
        raise
    posts = list(v.posts or [])
    posts.append({"kenh": "SHORTS", "url": link_of(v, vid), "at": _now().isoformat(), "by": actor or user.full_name,
                  "views": 0, "views_at": "", "yt_id": vid, "yt_xu_ly": True, "yt_che_do": privacy, "tu_dang": True})
    v.posts, v.status = posts, "DA_DANG"
    v.version += 1
    bundles.finish(session, k, {"video_id": vid, "che_do": privacy, "link": posts[-1]["url"]})
    audit.log(session, user.id, "short_video.youtube", v.client_id, video_id=v.id, yt_video=vid, che_do=privacy)
    session.commit()
    return v


def publish_now(session: Session, user: User, video_id: int, http: httpx.Client | None = None) -> str:
    """Nút "Đăng lên YouTube ngay" (Chủ / Người duyệt)."""
    permissions.require_approve(session, user, "")
    a = action(session, sv.get_video(session, user, video_id))
    if a is not None and a.status == "LOI":
        a.tries = 0
        session.commit()
    v = publish(session, user, video_id, http=http)
    return f"Đã tải video lên {LABEL['SHORTS' if shorts_ok(v) else 'VIDEO']}. YouTube xử lý vài phút rồi mới xem được."


def after_approve(session: Session, user: User, video_id: int, http: httpx.Client | None = None,
                  now: datetime | None = None) -> str:
    """Gọi ngay sau khi duyệt: đến giờ thì đăng luôn, chưa thì báo giờ sẽ tự đăng. Lỗi không làm hỏng việc duyệt."""
    v = sv.get_video(session, user, video_id)
    if not wanted(v) or yt_post(v) is not None or not ready(connection(session, v.client_id)):
        return ""
    if not due(session, v, now):
        st = state(session, v, now)
        return f" Sẽ tự lên YouTube lúc {st['hen']}." if st["hen"] and st["hen"] != "ngay" else ""
    try:
        publish(session, user, video_id, http=http)
    except BusinessError as e:
        session.rollback()
        return f" Chưa lên YouTube được: {e.message} App sẽ tự thử lại trong giờ tới."
    return " Đã tải lên YouTube (YouTube xử lý vài phút)."


# ---------- Lượt mỗi giờ ----------

def _check(session: Session, api: Api, token: str, v: ShortVideo) -> bool:
    """Kiểm video YouTube đang xử lý. True nếu có thay đổi."""
    posts = [dict(p) for p in v.posts or []]
    p = next((p for p in posts if p.get("kenh") == "SHORTS" and p.get("yt_xu_ly")), None)
    if p is None:
        return False
    items = api.get(f"{API}/videos", token, {"part": "status", "id": str(p.get("yt_id"))}).get("items") or []
    st = (items[0].get("status") or {}) if items else {}
    up = st.get("uploadStatus", "")
    if not items or up in ("failed", "rejected", "deleted"):
        why = {"failed": f"xử lý lỗi ({st.get('failureReason', '')})", "rejected": f"từ chối ({st.get('rejectionReason', '')})",
               "deleted": "video đã bị xóa"}.get(up, "không thấy video trên kênh (đã xóa?)")
        posts.remove(p)
        v.posts = posts
        if not any(x.get("url") for x in posts):
            v.status = "DA_DUYET"
        a = action(session, v)
        if a is not None:
            a.status, a.error, a.updated_at = "LOI", f"YouTube {why}."[:2000], _now()
            a.tries = AUTO_TRIES  # YouTube từ chối nội dung: không tự tải lại, chờ người xem
        v.version += 1
        return True
    if up == "processed":
        p["yt_xu_ly"] = False
        want = p.get("yt_che_do") or "public"
        p["yt_rieng_tu"] = want != "private" and st.get("privacyStatus") == "private"
        v.posts = posts
        return True
    try:
        old = _now() - datetime.fromisoformat(str(p.get("at"))) > timedelta(days=1)
    except (TypeError, ValueError):
        old = True
    if old:
        p["yt_xu_ly"] = False
        v.posts = posts
        return True
    return False


def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    now = now or _now()
    done = {"dang": 0, "loi": 0, "xong_xu_ly": 0}
    used = 0  # lượt đăng/lỗi của video thường trong lượt này (video ONE không tính)
    owner = facebook._owner_user(session)
    if owner is None:
        return done
    conns = {c.client_id: c for c in session.scalars(select(YouTubeConnection)).all() if ready(c)}
    if not conns:
        return done
    rows = session.scalars(select(ShortVideo).where(ShortVideo.status.in_(("DA_DUYET", "DA_DANG")),
                                                    ShortVideo.client_id.in_(list(conns)))
                           .order_by(ShortVideo.planned_on.nulls_last(), ShortVideo.id)).all()
    api, tokens = Api(http), {}
    for v in rows:
        if any(p.get("yt_xu_ly") for p in v.posts or []):
            try:
                if v.client_id not in tokens:
                    tokens[v.client_id] = access_token(api, conns[v.client_id])
                if _check(session, api, tokens[v.client_id], v):
                    done["xong_xu_ly"] += 1
                session.commit()
            except YouTubeError as e:
                session.rollback()
                _broken(connection(session, v.client_id), e)
                session.commit()
            continue
        if (not v.one_plan_id and used >= PER_RUN) or not ready(connection(session, v.client_id)):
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
