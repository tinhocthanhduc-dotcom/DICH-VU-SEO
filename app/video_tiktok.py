"""Gửi video ngắn đã duyệt vào hộp thư TikTok, anh Tuấn: "mở luồng hướng dẫn làm với tiktok và zalo" (14/12/2026).

Vì sao không đăng thẳng: TikTok chỉ cho đăng thẳng công khai (Direct Post, quyền video.publish) khi app qua audit, và
TikTok ghi rõ không duyệt app nội bộ đăng lên tài khoản của chính mình. App chưa audit đăng thẳng thì video bị khóa
Riêng tư. Nên app dùng cách "Upload" (quyền video.upload): đẩy video vào hộp thư TikTok, chủ tài khoản mở TikTok
(Hộp thư › Thông báo hệ thống), thêm nhạc rồi bấm Đăng. Tối đa 5 video chờ trong hộp thư mỗi 24 giờ (app tự giữ 3/ngày).

Cách nối (miễn phí): app TikTok for Developers của khách (Login Kit + Content Posting API, Sandbox được, không cần gửi
xét), redirect https://<miền>/ket-noi/tiktok/callback (đi chung đường với TikTok Shop, phân biệt bằng state "v<id>.").

- Khi nào gửi: giống Facebook/YouTube. Video Đã duyệt (bản mới nhất), tick kênh "TikTok", chưa có link TikTok. Có
  "Ngày dự kiến đăng" thì gửi lúc giờ đăng của khách ngày đó (mặc định 19:30), không thì gửi ngay khi duyệt. Quá 2 ngày
  không tự gửi, bấm "Gửi vào TikTok ngay". Gửi xong bot Zalo nhắc Chủ mở TikTok đăng, rồi nhắn riêng một tin chữ mô tả
  TikTok để nhấn giữ chép dán (26/12/2026). Nút "Gửi caption TikTok qua Zalo" nhắn lại chữ đó cho người bấm.
- Lượt mỗi giờ (/n8n/dong-bo-erp): gửi video đến giờ + hỏi TikTok tình trạng video đã gửi. Chủ đăng xong và video công
  khai thì app tự ghi link (cần ô "Tên TikTok" ở trang kết nối), không thì dán link tay như cũ.
- Chống gửi trùng: khóa video:{id}:TIKTOK (bảng actions), lỗi tự thử 3 lần. Bản thử (staging) không gửi.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, bundles, facebook, permissions, zalo
from . import short_video as sv
from . import video_facebook as vfb
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .images import path_of
from .models import Action, ShortVideo, TikTokConnection, User
from .web_publish import decrypt, encrypt

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
OPEN = "https://open.tiktokapis.com/v2"
TOKEN_URL = f"{OPEN}/oauth/token/"
USER_URL = f"{OPEN}/user/info/"
INIT_URL = f"{OPEN}/post/publish/inbox/video/init/"
STATUS_URL = f"{OPEN}/post/publish/status/fetch/"
SCOPES = ("user.info.basic", "video.upload", "video.list")  # video.list: đọc lượt xem (app/video_views.py)
KIND = "VIDEO_TIKTOK"
AUTO_TRIES = 3
PER_RUN = 3
DAY_CAP = 3                 # TikTok cho 5 video chờ trong hộp thư mỗi 24 giờ; app giữ 3 cho chắc
WATCH_DAYS = 7              # hỏi tình trạng video đã gửi trong 7 ngày
MB = 1024 * 1024
CHUNK = 10 * MB             # TikTok: mỗi phần 5–64 MB, phần cuối tới 128 MB; dưới 64 MB gửi một lần
BY = "Tự gửi (app)"
STATE_MARK = "v"            # state "v<khách>.<mã>" để phân biệt với TikTok Shop dùng chung link trả về


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- Gọi TikTok ----------

class TikTokError(BusinessError):
    def __init__(self, kind: str, message: str):
        super().__init__("TT_" + kind, message, status=400)
        self.kind = kind


def explain(status: int, data: dict) -> TikTokError:
    """Lỗi TikTok → câu dễ hiểu. kind: TOKEN (kết nối lại), QUOTA, BANNED, NET, OTHER."""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, str):  # cổng đổi mã: {"error": "invalid_grant", "error_description": ...}
        if err in ("invalid_grant", "invalid_request") and "code" in str(data.get("error_description", "")).lower():
            return TikTokError("TOKEN", "TikTok không nhận mã đăng nhập (mã đã dùng hoặc hết hạn). Bấm Kết nối TikTok "
                                        "lại.")
        if err == "invalid_client":
            return TikTokError("OTHER", "TikTok báo Client key hoặc Client secret sai. Chép lại ở trang app TikTok for "
                                        "Developers (đúng bộ khóa của Sandbox nếu đang dùng Sandbox) rồi lưu lại.")
        if err in ("invalid_grant", "access_denied"):
            return TikTokError("TOKEN", "TikTok không nhận mã đăng nhập nữa (hết hạn hoặc bị gỡ quyền). Bấm Kết nối "
                                        "TikTok lại.")
        return TikTokError("OTHER", f"TikTok từ chối ({err}: {str(data.get('error_description', ''))[:200]}).")
    err = err if isinstance(err, dict) else {}
    code = str(err.get("code", "") or "")
    detail = f" (Chi tiết: lỗi {status} {code}: {str(err.get('message', ''))[:200]})"
    if code in ("access_token_invalid", "token_not_authorized_for_specified_publish_id") or status == 401:
        return TikTokError("TOKEN", "Mã đăng nhập TikTok hết hiệu lực. Bấm Kết nối TikTok lại." + detail)
    if code == "scope_not_authorized":
        return TikTokError("TOKEN", "Tài khoản TikTok chưa cấp quyền gửi video (video.upload). Kiểm app TikTok đã thêm "
                                    "quyền video.upload, rồi bấm Kết nối TikTok lại và đồng ý mọi quyền." + detail)
    if code in ("spam_risk_too_many_pending_share", "spam_risk_too_many_posts", "rate_limit_exceeded") or status == 429:
        return TikTokError("QUOTA", "Hộp thư TikTok đang đủ 5 video chờ đăng (hoặc gửi quá nhanh). Anh mở TikTok đăng "
                                    "bớt video đang chờ, app tự gửi lại sau." + detail)
    if code.startswith("spam_risk") or code == "spam_risk_user_banned_from_posting":
        return TikTokError("BANNED", "TikTok đang chặn tài khoản này đăng bài mới. Mở app TikTok xem thông báo." + detail)
    if code in ("unaudited_client_can_only_post_to_private_accounts", "app_version_check_failed"):
        return TikTokError("OTHER", "TikTok chưa cho app này gửi video (app ở chế độ chưa duyệt). Xem hướng dẫn ở trang "
                                    "kết nối TikTok." + detail)
    return TikTokError("OTHER", "TikTok từ chối yêu cầu." + detail)


class Api:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))

    def _send(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise TikTokError("NET", "TikTok không trả lời kịp. App tự thử lại sau.") from None
        except httpx.HTTPError as e:
            raise TikTokError("NET", f"Không kết nối được tới TikTok ({type(e).__name__}). Thử lại sau.") from None
        data = self._json(r)
        err = data.get("error")
        bad = (isinstance(err, str) and err) or (isinstance(err, dict) and err.get("code") not in (None, "", "ok"))
        if r.status_code >= 400 or bad:
            raise explain(r.status_code, data)
        return r

    @staticmethod
    def _json(r: httpx.Response) -> dict:
        try:
            data = r.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def token(self, form: dict) -> dict:
        return self._json(self._send("POST", TOKEN_URL, data=form,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"}))

    def post(self, url: str, token: str, body: dict, params: dict | None = None) -> dict:
        return self._json(self._send("POST", url, json=body, params=params or {},
                                     headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json; charset=UTF-8"})).get("data") or {}

    def get(self, url: str, token: str, params: dict) -> dict:
        return self._json(self._send("GET", url, params=params,
                                     headers={"Authorization": f"Bearer {token}"})).get("data") or {}

    def upload(self, token: str, raw: bytes) -> str:
        """Đẩy video vào hộp thư TikTok (init + gửi file từng phần). Trả publish_id."""
        if get_settings().is_staging:
            raise TikTokError("STAGING", "Bản thử không gửi video lên TikTok (chỉ bản thật mới gửi).")
        size = len(raw)
        chunk, count = plan_chunks(size)
        data = self.post(INIT_URL, token, {"source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                                           "chunk_size": chunk, "total_chunk_count": count}})
        url, pid = str(data.get("upload_url", "")), str(data.get("publish_id", ""))
        if not url.startswith("https://") or not pid:
            raise TikTokError("OTHER", "TikTok không cấp địa chỉ gửi video. Thử lại sau ít phút.")
        for i in range(count):
            start = i * chunk
            end = size if i == count - 1 else start + chunk
            self._send("PUT", url, content=raw[start:end],
                       headers={"Content-Type": "video/mp4", "Content-Length": str(end - start),
                                "Content-Range": f"bytes {start}-{end - 1}/{size}"})
        return pid


def plan_chunks(size: int) -> tuple[int, int]:
    """Cỡ mỗi phần và số phần theo luật TikTok: ≤64 MB gửi một lần; lớn hơn chia phần 10 MB, phần cuối gánh phần dư."""
    if size <= 64 * MB:
        return size, 1
    return CHUNK, size // CHUNK


# ---------- Kết nối ----------

def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/ket-noi/tiktok/callback"


def is_video_state(state: str) -> bool:
    return (state or "").startswith(STATE_MARK)


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int) -> TikTokConnection | None:
    return session.get(TikTokConnection, client_id)


def ready(conn: TikTokConnection | None) -> bool:
    return bool(conn and conn.refresh_token_enc and conn.open_id and conn.status == "SAN_SANG")


def _forget(conn: TikTokConnection) -> None:
    conn.access_token_enc = conn.refresh_token_enc = conn.open_id = conn.display_name = ""
    conn.access_expires_at = conn.refresh_expires_at = None
    conn.status, conn.error = "CHUA_NOI", ""


def save_app(session: Session, user: User, client_id: int, client_key: str, secret: str) -> TikTokConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    key = (client_key or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
        raise BusinessError("BAD_CLIENT_KEY", "Client key là chuỗi chữ số liền (TikTok for Developers › app › Sandbox "
                                              "hoặc Production › Client key).", status=400)
    secret = (secret or "").strip()
    if secret and (len(secret) < 16 or " " in secret):
        raise BusinessError("BAD_SECRET", "Client secret chép ở ngay dưới Client key (bấm hình con mắt để hiện).",
                            status=400)
    conn = connection(session, client.id)
    if conn is None:
        if not secret:
            raise BusinessError("SECRET_REQUIRED", "Cần Client secret.", status=400)
        conn = TikTokConnection(client_id=client.id, client_key=key, client_secret_enc=encrypt(secret))
        session.add(conn)
    else:
        if conn.client_key != key:  # đổi app (Sandbox ↔ Production): mã cũ thuộc app cũ
            _forget(conn)
        conn.client_key = key
        if secret:
            conn.client_secret_enc = encrypt(secret)
    audit.log(session, user.id, "tiktok.app", client.id, client_key=key)
    session.commit()
    return conn


def set_username(session: Session, user: User, client_id: int, name: str) -> TikTokConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_APP", "Nhập Client key và Client secret trước.", status=400)
    name = (name or "").strip().lstrip("@")
    m = re.search(r"tiktok\.com/@([\w.]+)", name)
    name = m.group(1) if m else name
    if name and not re.fullmatch(r"[\w.]{2,30}", name):
        raise BusinessError("BAD_USERNAME", "Tên TikTok là phần sau chữ @ (ví dụ mucinthanhduc), chỉ gồm chữ, số, "
                                            "dấu chấm, gạch dưới.", status=400)
    conn.username = name
    audit.log(session, user.id, "tiktok.username", client.id, username=name)
    session.commit()
    return conn


def login_url(session: Session, user: User, client_id: int) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.client_secret_enc:
        raise BusinessError("NO_APP", "Nhập Client key và Client secret trước.", status=400)
    conn.oauth_state = f"{STATE_MARK}{client.id}.{secrets.token_urlsafe(24)}"
    session.commit()
    q = urlencode({"client_key": conn.client_key, "response_type": "code", "scope": ",".join(SCOPES),
                   "redirect_uri": redirect_uri(), "state": conn.oauth_state, "disable_auto_auth": 1})
    return f"{AUTH_URL}?{q}"


def _store(conn: TikTokConnection, tok: dict) -> str:
    access = str(tok.get("access_token", ""))
    if not access:
        raise TikTokError("TOKEN", "TikTok không trả mã đăng nhập. Bấm Kết nối TikTok lại.")
    now = _now()
    conn.access_token_enc = encrypt(access)
    conn.access_expires_at = now + timedelta(seconds=int(tok.get("expires_in") or 86400))
    if tok.get("refresh_token"):  # TikTok có thể đổi refresh token mỗi lần làm mới: luôn giữ cái mới nhất
        conn.refresh_token_enc = encrypt(str(tok["refresh_token"]))
        conn.refresh_expires_at = now + timedelta(seconds=int(tok.get("refresh_expires_in") or 31536000))
    if tok.get("open_id"):
        conn.open_id = str(tok["open_id"])[:100]
    return access


def _profile(api: Api, token: str) -> dict:
    return api.get(USER_URL, token, {"fields": "open_id,display_name,avatar_url"}).get("user") or {}


def finish_login(session: Session, user: User, state: str, code: str, error: str = "",
                 http: httpx.Client | None = None) -> TikTokConnection:
    cid = (state or "")[len(STATE_MARK):].split(".", 1)[0]
    if not is_video_state(state) or not cid.isdigit():
        raise BusinessError("BAD_STATE", "Link trả về từ TikTok không hợp lệ. Bấm Kết nối TikTok lại.", status=400)
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", "Link trả về từ TikTok đã cũ hoặc không khớp. Bấm Kết nối TikTok lại.",
                            status=400)
    conn.oauth_state = ""
    if error or not code:
        session.commit()
        raise BusinessError("TT_DENIED", "TikTok chưa cấp quyền (anh bấm Hủy, hoặc tài khoản TikTok này chưa được thêm "
                                         "vào Target users của Sandbox). Bấm Kết nối TikTok lại.", status=400)
    api = Api(http)
    tok = api.token({"client_key": conn.client_key, "client_secret": decrypt(conn.client_secret_enc), "code": code,
                     "grant_type": "authorization_code", "redirect_uri": redirect_uri()})
    if "video.upload" not in str(tok.get("scope", "video.upload")):
        session.commit()
        raise BusinessError("TT_SCOPE", "Tài khoản chưa cấp quyền gửi video (video.upload). Kiểm app TikTok đã thêm quyền "
                                        "video.upload, rồi bấm Kết nối TikTok lại.", status=400)
    access = _store(conn, tok)
    try:
        prof = _profile(api, access)
    except TikTokError:
        prof = {}
    conn.display_name = str(prof.get("display_name", ""))[:200]
    conn.connected_by, conn.connected_at = user.full_name[:120], _now()
    conn.status, conn.error = "SAN_SANG", ""
    audit.log(session, user.id, "tiktok.login", client.id, open_id=conn.open_id, ten=conn.display_name)
    session.commit()
    return conn


def access_token(api: Api, conn: TikTokConnection) -> str:
    """Mã còn hạn thì dùng, sắp hết thì làm mới (ghi mã mới vào conn, người gọi commit)."""
    if not conn.refresh_token_enc:
        raise TikTokError("TOKEN", "Chưa kết nối TikTok. Bấm Kết nối TikTok.")
    if conn.access_token_enc and conn.access_expires_at and conn.access_expires_at > _now() + timedelta(minutes=10):
        return decrypt(conn.access_token_enc)
    tok = api.token({"client_key": conn.client_key, "client_secret": decrypt(conn.client_secret_enc),
                     "grant_type": "refresh_token", "refresh_token": decrypt(conn.refresh_token_enc)})
    return _store(conn, tok)


def check_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> TikTokConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.refresh_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối TikTok trước.", status=400)
    api = Api(http)
    try:
        prof = _profile(api, access_token(api, conn))
    except TikTokError as e:
        _broken(conn, e)
    else:
        conn.display_name = str(prof.get("display_name", conn.display_name))[:200]
        conn.status, conn.error = "SAN_SANG", ""
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is not None:
        _forget(conn)
        audit.log(session, user.id, "tiktok.disconnect", client.id)
        session.commit()


def _broken(conn: TikTokConnection, e: TikTokError) -> None:
    if e.kind == "TOKEN":
        conn.status, conn.error = "LOI", e.message
        conn.access_token_enc = conn.refresh_token_enc = ""


# ---------- Video ----------

def key(v: ShortVideo) -> str:
    return f"video:{v.id}:TIKTOK"


def wanted(v: ShortVideo) -> bool:
    return "TIKTOK" in (v.channels or [])


def tt_post(v: ShortVideo) -> dict | None:
    for p in v.posts or []:
        if p.get("kenh") == "TIKTOK" and p.get("url"):
            return p
    return None


def action(session: Session, v: ShortVideo) -> Action | None:
    return session.scalar(select(Action).where(Action.business_key == key(v)))


def sent_today(session: Session, client_id: int, now: datetime | None = None) -> int:
    since = (now or _now()) - timedelta(hours=24)
    return int(session.scalar(select(func.count()).select_from(Action).where(
        Action.client_id == client_id, Action.kind == KIND, Action.status == "XONG", Action.done_at >= since)) or 0)


def link_of(conn: TikTokConnection | None, post_id: str) -> str:
    return f"https://www.tiktok.com/@{conn.username}/video/{post_id}" if conn and conn.username else ""


STEP = {"PROCESSING_UPLOAD": "TikTok đang nhận video", "SEND_TO_USER_INBOX": "Đã vào hộp thư TikTok, chờ anh đăng",
        "PUBLISH_COMPLETE": "Anh đã đăng trên TikTok", "FAILED": "TikTok báo lỗi"}


def state(session: Session, v: ShortVideo, now: datetime | None = None) -> dict:
    """Tình trạng TikTok của video cho trang video."""
    now = now or _now()
    conn = connection(session, v.client_id)
    a = action(session, v)
    post = tt_post(v)
    sent = a is not None and a.status == "XONG"
    res = (a.result or {}) if sent else {}
    out = {"noi": ready(conn), "post": post, "gui": sent, "buoc": STEP.get(res.get("trang_thai", ""), ""),
           "gui_luc": f"{a.done_at.astimezone(facebook.VN):%H:%M %d/%m}" if sent and a.done_at else "",
           "can_link": sent and res.get("trang_thai") == "PUBLISH_COMPLETE" and post is None,
           "loi": a.error if a is not None and a.status == "LOI" else "", "tries": a.tries if a is not None else 0,
           "muon": wanted(v), "hen": "", "qua_han": False, "cap": post is None and bool(caption(v)),
           "nut": v.status in ("DA_DUYET", "DA_DANG") and sv.can_download(v) and post is None and not sent}
    if out["muon"] and post is None and not sent and not vfb.too_late(v, now):
        at = vfb.when(v)
        out["hen"] = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at and at > now else "ngay"
    elif out["muon"] and post is None and not sent:
        out["qua_han"] = True
    return out


def due(session: Session, v: ShortVideo, now: datetime | None = None) -> bool:
    now = now or _now()
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v) or not wanted(v) or tt_post(v) is not None:
        return False
    if vfb.too_late(v, now):
        return False
    at = vfb.when(v)
    if at is not None and at > now:
        return False
    a = action(session, v)
    if not (a is None or (a.status == "LOI" and a.tries < AUTO_TRIES)):
        return False
    return sent_today(session, v.client_id, now) < DAY_CAP


def caption(v: ShortVideo) -> str:
    """Chữ đăng TikTok: bản riêng kênh TikTok (không link, 5 hashtag), chưa có thì bản chính caption + hashtag."""
    from .video_thanh_pham import channel_text
    return channel_text(v, "TIKTOK") or vfb.message(v)


def _pieces(text: str, size: int = zalo.MAX_TEXT) -> list[str]:
    """Cắt chữ dài thành vài tin Zalo, ngắt ở cuối dòng (tin bot tối đa ~2.000 ký tự)."""
    out, cur = [], ""
    for ln in text.splitlines():
        while len(ln) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(ln[:size])
            ln = ln[size:]
        if cur and len(cur) + 1 + len(ln) > size:
            out.append(cur)
            cur = ln
        else:
            cur = f"{cur}\n{ln}" if cur else ln
    if cur.strip():
        out.append(cur)
    return [x.strip("\n") for x in out if x.strip()]


def send_caption(session: Session, chat_id: str, v: ShortVideo) -> str:
    """Nhắn riêng chữ đăng TikTok (không kèm lời dặn) để nhấn giữ tin là chép dán được ngay. Trả "" nếu được."""
    text = caption(v)
    if not text:
        return "Video chưa có chữ mô tả. Bấm \"Soạn lại caption chuẩn SEO\" hoặc gõ caption rồi lưu."
    for part in _pieces(text):
        why = zalo.try_send(session, chat_id, part)
        if why:
            return why
    return ""


def _remind(session: Session, v: ShortVideo) -> None:
    chat = zalo.owner_chat(session)
    has = bool(caption(v))
    intro = (f"📥 Video \"{(v.hook or v.title or 'video')[:80]}\" đã vào hộp thư TikTok. Anh mở TikTok › Hộp thư › "
             "Thông báo hệ thống, thêm nhạc rồi bấm Đăng. "
             + ("Tin ngay sau là chữ mô tả TikTok: nhấn giữ tin › Sao chép rồi dán vào ô mô tả." if has else
                "Video chưa có chữ mô tả, soạn ở trang video trong app Marketing."))
    if zalo.try_send(session, chat, intro) == "" and has:
        send_caption(session, chat, v)


def caption_to_zalo(session: Session, user: User, video_id: int) -> str:
    """Nút "Gửi caption TikTok qua Zalo": nhắn chữ đăng TikTok về Zalo của người bấm để chép dán khi đăng."""
    v = sv.get_video(session, user, video_id)
    chat = user.zalo_chat_id or ""
    if not chat:
        raise BusinessError("NO_ZALO_CHAT", "Tài khoản của anh chưa có mã chat Zalo nên bot chưa nhắn được. Chủ ghi mã "
                                            "chat ở trang Tài khoản (Cài đặt › Tài khoản, cột Mã chat Zalo).")
    why = send_caption(session, chat, v)
    if why:
        raise BusinessError("ZALO_FAIL", "Chưa gửi được caption qua Zalo: " + why)
    audit.log(session, user.id, "short_video.tiktok_caption_zalo", v.client_id, video_id=v.id)
    session.commit()
    return "Đã gửi caption TikTok qua bot Zalo. Mở Zalo, nhấn giữ tin › Sao chép rồi dán vào ô mô tả TikTok."


def publish(session: Session, user: User, video_id: int, http: httpx.Client | None = None, actor: str = "") -> ShortVideo:
    """Gửi video đã duyệt vào hộp thư TikTok. `user` là người bấm (hoặc Chủ khi máy tự gửi)."""
    v = sv.get_video(session, user, video_id)
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt bản mới nhất, chưa gửi TikTok được.")
    if tt_post(v) is not None:
        raise BusinessError("ALREADY_DONE", "Video này đã có link TikTok rồi, không gửi lần hai.")
    conn = connection(session, v.client_id)
    if not ready(conn):
        raise BusinessError("NO_TIKTOK", "Khách chưa nối tài khoản TikTok. Vào thẻ TikTok của khách để kết nối, hoặc "
                                         "tải video về đăng tay.")
    path = path_of(v.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ, bấm Dựng lại hoặc tải video lên lại.")
    k = key(v)
    if bundles.start(session, v.client_id, k, KIND) is None:
        raise BusinessError("ALREADY_DONE", "Video này đã gửi vào hộp thư TikTok rồi, mở TikTok để đăng.")
    v = session.get(ShortVideo, video_id)
    conn = connection(session, v.client_id)
    api = Api(http)
    try:
        token = access_token(api, conn)
        session.commit()  # giữ mã mới làm mới (TikTok có thể đã đổi refresh token)
        pid = api.upload(token, path.read_bytes())
    except TikTokError as e:
        session.rollback()
        _broken(connection(session, v.client_id), e)
        bundles.fail(session, k, e.message)
        audit.log(session, user.id, "short_video.tiktok_fail", v.client_id, video_id=video_id, loi=e.message[:300])
        session.commit()
        raise
    bundles.finish(session, k, {"publish_id": pid, "trang_thai": "PROCESSING_UPLOAD", "by": actor or user.full_name})
    audit.log(session, user.id, "short_video.tiktok", v.client_id, video_id=v.id, publish_id=pid)
    session.commit()
    _remind(session, v)
    return v


def publish_now(session: Session, user: User, video_id: int, http: httpx.Client | None = None) -> str:
    """Nút "Gửi vào TikTok ngay" (Chủ / Người duyệt)."""
    permissions.require_approve(session, user, "")
    a = action(session, sv.get_video(session, user, video_id))
    if a is not None and a.status == "LOI":
        a.tries = 0
        session.commit()
    publish(session, user, video_id, http=http)
    return "Đã gửi video vào hộp thư TikTok. Anh mở TikTok › Hộp thư › Thông báo hệ thống để thêm nhạc và đăng."


def after_approve(session: Session, user: User, video_id: int, http: httpx.Client | None = None,
                  now: datetime | None = None) -> str:
    """Gọi ngay sau khi duyệt: đến giờ thì gửi luôn, chưa thì báo giờ sẽ tự gửi. Lỗi không làm hỏng việc duyệt."""
    v = sv.get_video(session, user, video_id)
    if not wanted(v) or tt_post(v) is not None or not ready(connection(session, v.client_id)):
        return ""
    if not due(session, v, now):
        st = state(session, v, now)
        return f" Sẽ tự gửi vào hộp thư TikTok lúc {st['hen']}." if st["hen"] and st["hen"] != "ngay" else ""
    try:
        publish(session, user, video_id, http=http)
    except BusinessError as e:
        session.rollback()
        return f" Chưa gửi TikTok được: {e.message} App sẽ tự thử lại trong giờ tới."
    return " Đã gửi vào hộp thư TikTok, mở TikTok để đăng."


# ---------- Lượt mỗi giờ ----------

def _check(session: Session, api: Api, token: str, a: Action, now: datetime) -> bool:
    """Hỏi TikTok tình trạng video đã gửi. True nếu có thay đổi."""
    res = dict(a.result or {})
    st = api.post(STATUS_URL, token, {"publish_id": res.get("publish_id", "")})
    new = str(st.get("status", ""))
    ids = [str(x) for x in st.get("publicaly_available_post_id") or [] if x]
    if not new or (new == res.get("trang_thai") and not (new == "PUBLISH_COMPLETE" and ids)):
        return False
    res["trang_thai"] = new
    if new == "FAILED":
        res["ly_do"] = str(st.get("fail_reason", ""))
        a.status, a.error = "LOI", f"TikTok báo lỗi khi nhận video ({res['ly_do'] or 'không rõ'})."
        a.tries = AUTO_TRIES  # không tự gửi lại, chờ người xem rồi bấm gửi lại
    a.result, a.updated_at = res, now
    if new == "PUBLISH_COMPLETE" and ids:
        v = session.get(ShortVideo, int(a.business_key.split(":")[1]))
        url = link_of(connection(session, a.client_id), ids[0])
        if v is not None and url and tt_post(v) is None:
            posts = [p for p in v.posts or [] if p.get("kenh") != "TIKTOK"]
            posts.append({"kenh": "TIKTOK", "url": url, "at": now.isoformat(), "by": res.get("by", BY), "views": 0,
                          "views_at": "", "tt_id": ids[0], "tu_dang": True})
            v.posts, v.status = posts, "DA_DANG"
            v.version += 1
            res["da_ghi_link"] = True
            a.result = res
    return True


def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    now = now or _now()
    done = {"gui": 0, "loi": 0, "cap_nhat": 0}
    owner = facebook._owner_user(session)
    if owner is None:
        return done
    conns = {c.client_id: c for c in session.scalars(select(TikTokConnection)).all() if ready(c)}
    if not conns:
        return done
    api, tokens = Api(http), {}

    def tok(cid: int) -> str:
        if cid not in tokens:
            tokens[cid] = access_token(api, conns[cid])
            session.commit()
        return tokens[cid]

    watch = session.scalars(select(Action).where(Action.kind == KIND, Action.status == "XONG",
                                                 Action.client_id.in_(list(conns)),
                                                 Action.done_at >= now - timedelta(days=WATCH_DAYS))).all()
    for a in watch:
        if (a.result or {}).get("trang_thai") == "FAILED" or (a.result or {}).get("da_ghi_link"):
            continue
        try:
            if _check(session, api, tok(a.client_id), a, now):
                done["cap_nhat"] += 1
            session.commit()
        except TikTokError as e:
            session.rollback()
            _broken(connection(session, a.client_id), e)
            session.commit()
            conns = {c: x for c, x in conns.items() if ready(connection(session, c))}
            if a.client_id not in conns:
                continue
    rows = session.scalars(select(ShortVideo).where(ShortVideo.status.in_(("DA_DUYET", "DA_DANG")),
                                                    ShortVideo.client_id.in_(list(conns)))
                           .order_by(ShortVideo.planned_on.nulls_last(), ShortVideo.id)).all()
    for v in rows:
        if done["gui"] + done["loi"] >= PER_RUN:
            break
        if not ready(connection(session, v.client_id)) or not due(session, v, now):
            continue
        try:
            publish(session, owner, v.id, http=http, actor=BY)
            done["gui"] += 1
        except BusinessError:
            session.rollback()
            done["loi"] += 1
    return done
