"""Tự đăng video ngắn đã duyệt lên Zalo OA (bài viết dạng video), anh Tuấn: "mở luồng hướng dẫn làm với tiktok và zalo"
(14/12/2026). OA "Mực in Thành Đức" đã xác thực + gói Tăng trưởng (gói rẻ nhất mở OpenAPI).

Cách nối: app Zalo for Developers RIÊNG của app Marketing (không dùng chung app "Quan ly Thanh Duc" của app quản lý, vì
refresh token OA chỉ dùng được 1 lần, hai app dùng chung sẽ giành nhau), quyền Quản lý bài viết, callback
https://<miền>/ket-noi/zalo/callback, tên miền đã xác thực. OAuth v4 + PKCE.

Luồng đăng (Zalo xử lý video không đồng bộ):
  1. Tải video lên (upload_video/preparevideo, ≤50 MB, quá thì app nén lại) → mã token.
  2. Hỏi upload_video/verify tới khi status 1 → video_id.
  3. Tạo bài viết type=video (tiêu đề ≤150, mô tả ≤300, ảnh bìa = link công khai có chữ ký) → mã token bài.
  4. Hỏi article/verify → id bài → getdetail lấy link_view → ghi vào "Đã đăng ở đâu".
Bấm "Đăng lên Zalo OA ngay" thì app chờ tối đa ~30 giây đi hết các bước; chưa xong thì lượt mỗi giờ đi tiếp.
Khi nào đăng: giống Facebook/YouTube (tick kênh "Zalo OA", theo ngày dự kiến + giờ đăng, quá 2 ngày không tự đăng).
Khóa chống trùng video:{id}:ZALO (bảng actions), lỗi tự thử 3 lần. Bản thử (staging) không đăng.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import subprocess
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from .field_media import poster_of
from .images import path_of
from .models import Action, ShortVideo, User, ZaloOaConnection
from .web_publish import decrypt, encrypt

AUTH_URL = "https://oauth.zaloapp.com/v4/oa/permission"
TOKEN_URL = "https://oauth.zaloapp.com/v4/oa/access_token"
OPEN = "https://openapi.zalo.me/v2.0"
OA_URL = f"{OPEN}/oa/getoa"
UPLOAD_URL = f"{OPEN}/article/upload_video/preparevideo"
UPLOAD_CHECK_URL = f"{OPEN}/article/upload_video/verify"
CREATE_URL = f"{OPEN}/article/create"
VERIFY_URL = f"{OPEN}/article/verify"
DETAIL_URL = f"{OPEN}/article/getdetail"
KIND = "VIDEO_ZALO"
MAX_BYTES = 50 * 1024 * 1024
AUTO_TRIES = 3
PER_RUN = 3
WATCH_DAYS = 3
WAIT_STEPS = 6          # bấm "Đăng ngay": chờ tối đa 6 × 5 giây cho Zalo xử lý
WAIT_SEC = 5
BY = "Tự đăng (app)"
TOKEN_CODES = {-216, -124, -118, -14014, -14019, -14002}
QUOTA_CODES = {-223, -32}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sleep(sec: float) -> None:
    time.sleep(sec)


# ---------- Gọi Zalo ----------

class ZaloError(BusinessError):
    def __init__(self, kind: str, message: str):
        super().__init__("ZL_" + kind, message, status=400)
        self.kind = kind


def explain(data: dict, status: int = 200) -> ZaloError:
    """Lỗi Zalo → câu dễ hiểu. kind: TOKEN (kết nối lại), QUOTA, PERM, NET, OTHER."""
    try:
        code = int(data.get("error") or 0)
    except (TypeError, ValueError):
        code = 0
    msg = str(data.get("message") or data.get("error_description") or data.get("error_reason") or "")[:200]
    detail = f" (Chi tiết: lỗi {code or status}: {msg})"
    if code in TOKEN_CODES or status == 401:
        return ZaloError("TOKEN", "Mã đăng nhập Zalo OA hết hiệu lực hoặc bị gỡ quyền. Bấm Kết nối Zalo OA lại." + detail)
    if code in QUOTA_CODES:
        return ZaloError("QUOTA", "Zalo báo hết hạn mức gọi hôm nay. App tự thử lại sau." + detail)
    if code in (-224, -230, -217, -229) or "permission" in msg.lower() or "package" in msg.lower():
        return ZaloError("PERM", "Zalo chưa cho app đăng bài: kiểm app Zalo đã được cấp quyền Quản lý bài viết, OA đã xác "
                                 "thực và còn gói dịch vụ, rồi Kết nối Zalo OA lại." + detail)
    return ZaloError("OTHER", "Zalo từ chối yêu cầu." + detail)


class Api:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=httpx.Timeout(300.0, connect=15.0))

    def _send(self, method: str, url: str, **kw) -> dict:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise ZaloError("NET", "Zalo không trả lời kịp. App tự thử lại sau.") from None
        except httpx.HTTPError as e:
            raise ZaloError("NET", f"Không kết nối được tới Zalo ({type(e).__name__}). Thử lại sau.") from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        err = data.get("error")
        if r.status_code >= 400 or (err not in (None, 0, "0") and not data.get("access_token")):
            raise explain(data, r.status_code)
        return data

    def token(self, form: dict, secret: str) -> dict:
        return self._send("POST", TOKEN_URL, data=form, headers={"secret_key": secret})

    def get(self, url: str, token: str, params: dict | None = None, headers: dict | None = None) -> dict:
        return self._send("GET", url, params=params or {},
                          headers={"access_token": token, **(headers or {})}).get("data") or {}

    def post(self, url: str, token: str, body: dict) -> dict:
        return self._send("POST", url, json=body, headers={"access_token": token}).get("data") or {}

    def upload(self, token: str, name: str, raw: bytes) -> str:
        if get_settings().is_staging:
            raise ZaloError("STAGING", "Bản thử không đăng video lên Zalo OA (chỉ bản thật mới đăng).")
        data = self._send("POST", UPLOAD_URL, headers={"access_token": token},
                          files={"file": (name, raw, "video/mp4")}).get("data") or {}
        tok = str(data.get("token") or "")
        if not tok:
            raise ZaloError("OTHER", "Zalo không trả mã video vừa tải lên. Thử lại sau ít phút.")
        return tok


# ---------- Kết nối ----------

def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/ket-noi/zalo/callback"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int) -> ZaloOaConnection | None:
    return session.get(ZaloOaConnection, client_id)


def ready(conn: ZaloOaConnection | None) -> bool:
    return bool(conn and conn.refresh_token_enc and conn.status == "SAN_SANG")


def _forget(conn: ZaloOaConnection) -> None:
    conn.access_token_enc = conn.refresh_token_enc = conn.oa_id = conn.oa_name = conn.code_verifier_enc = ""
    conn.access_expires_at = None
    conn.status, conn.error = "CHUA_NOI", ""


def save_app(session: Session, user: User, client_id: int, app_id: str, secret: str) -> ZaloOaConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    app_id = (app_id or "").strip()
    if not re.fullmatch(r"\d{6,30}", app_id):
        raise BusinessError("BAD_APP_ID", "ID ứng dụng là dãy số (developers.zalo.me › app › Cài đặt).", status=400)
    secret = (secret or "").strip()
    if secret and (len(secret) < 10 or " " in secret):
        raise BusinessError("BAD_SECRET", "Khóa bí mật chép ở ngay dưới ID ứng dụng (trang Cài đặt của app Zalo).",
                            status=400)
    conn = connection(session, client.id)
    if conn is None:
        if not secret:
            raise BusinessError("SECRET_REQUIRED", "Cần Khóa bí mật của ứng dụng.", status=400)
        conn = ZaloOaConnection(client_id=client.id, app_id=app_id, secret_enc=encrypt(secret))
        session.add(conn)
    else:
        if conn.app_id != app_id:
            _forget(conn)
        conn.app_id = app_id
        if secret:
            conn.secret_enc = encrypt(secret)
    audit.log(session, user.id, "zalo_oa.app", client.id, app_id=app_id)
    session.commit()
    return conn


_VERIFY_NAME = re.compile(r"[A-Za-z0-9_.-]{6,110}\.html")


def save_verify(session: Session, user: User, client_id: int, file_name: str, body: str) -> ZaloOaConnection:
    """Tệp HTML Zalo đòi đặt ở gốc tên miền app Marketing để xác thực (tên miền con chạy tunnel không thêm TXT được)."""
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_APP", "Nhập ID ứng dụng và Khóa bí mật trước.", status=400)
    name = (file_name or "").strip().rsplit("/", 1)[-1]
    body = (body or "").strip()
    if name and (not _VERIFY_NAME.fullmatch(name) or "zalo" not in name.lower()):
        raise BusinessError("BAD_VERIFY", "Tên tệp xác thực có dạng zalo_verifier....html (chép đúng tên Zalo đưa).",
                            status=400)
    if name and (not (0 < len(body) <= 2000) or "<script" in body.lower()):
        raise BusinessError("BAD_VERIFY", "Dán nội dung tệp xác thực Zalo đưa (một dòng thẻ meta).", status=400)
    conn.verify_file, conn.verify_body = name, body if name else ""
    audit.log(session, user.id, "zalo_oa.verify_file", client.id, ten_tep=name)
    session.commit()
    return conn


def verify_file(session: Session, name: str) -> str | None:
    if not _VERIFY_NAME.fullmatch(name or ""):
        return None
    conn = session.scalar(select(ZaloOaConnection).where(ZaloOaConnection.verify_file == name))
    return conn.verify_body if conn is not None and conn.verify_body else None


def login_url(session: Session, user: User, client_id: int) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.secret_enc:
        raise BusinessError("NO_APP", "Nhập ID ứng dụng và Khóa bí mật trước.", status=400)
    verifier = secrets.token_urlsafe(32)[:43]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    conn.oauth_state = f"{client.id}.{secrets.token_urlsafe(24)}"
    conn.code_verifier_enc = encrypt(verifier)
    session.commit()
    q = urlencode({"app_id": conn.app_id, "redirect_uri": redirect_uri(), "code_challenge": challenge,
                   "state": conn.oauth_state})
    return f"{AUTH_URL}?{q}"


def _store(conn: ZaloOaConnection, tok: dict) -> str:
    access, refresh = str(tok.get("access_token") or ""), str(tok.get("refresh_token") or "")
    if not access or not refresh:
        raise ZaloError("TOKEN", "Zalo không trả mã đăng nhập. Bấm Kết nối Zalo OA lại.")
    conn.access_token_enc, conn.refresh_token_enc = encrypt(access), encrypt(refresh)
    try:
        life = int(tok.get("expires_in") or 90000)
    except (TypeError, ValueError):
        life = 90000
    conn.access_expires_at = _now() + timedelta(seconds=life)
    return access


def _oa(api: Api, token: str) -> dict:
    return api.get(OA_URL, token)


def finish_login(session: Session, user: User, state: str, code: str, oa_id: str = "",
                 http: httpx.Client | None = None) -> ZaloOaConnection:
    cid = (state or "").split(".", 1)[0]
    if not cid.isdigit():
        raise BusinessError("BAD_STATE", "Link trả về từ Zalo không hợp lệ. Bấm Kết nối Zalo OA lại.", status=400)
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", "Link trả về từ Zalo đã cũ hoặc không khớp. Bấm Kết nối Zalo OA lại.", status=400)
    verifier = decrypt(conn.code_verifier_enc) if conn.code_verifier_enc else ""
    conn.oauth_state = conn.code_verifier_enc = ""
    if not code:
        session.commit()
        raise BusinessError("ZL_DENIED", "Zalo chưa cấp quyền (anh bấm Hủy hoặc chưa chọn OA). Bấm Kết nối Zalo OA lại "
                                         "và chọn OA của cửa hàng.", status=400)
    api = Api(http)
    access = _store(conn, api.token({"code": code, "app_id": conn.app_id, "grant_type": "authorization_code",
                                     "code_verifier": verifier}, decrypt(conn.secret_enc)))
    session.commit()  # refresh token chỉ dùng 1 lần: giữ ngay
    conn.oa_id = (oa_id or "")[:40]
    try:
        info = _oa(api, access)
        conn.oa_id = str(info.get("oa_id") or conn.oa_id)[:40]
        conn.oa_name = str(info.get("name") or "")[:200]
    except ZaloError:
        pass
    conn.connected_by, conn.connected_at = user.full_name[:120], _now()
    conn.status, conn.error = "SAN_SANG", ""
    audit.log(session, user.id, "zalo_oa.login", client.id, oa_id=conn.oa_id, ten=conn.oa_name)
    session.commit()
    return conn


def access_token(session: Session, api: Api, conn: ZaloOaConnection) -> str:
    """Mã còn hạn thì dùng; sắp hết thì làm mới và COMMIT ngay (refresh token cũ hết hiệu lực khi đã dùng)."""
    if not conn.refresh_token_enc:
        raise ZaloError("TOKEN", "Chưa kết nối Zalo OA. Bấm Kết nối Zalo OA.")
    if conn.access_token_enc and conn.access_expires_at and conn.access_expires_at > _now() + timedelta(minutes=10):
        return decrypt(conn.access_token_enc)
    access = _store(conn, api.token({"refresh_token": decrypt(conn.refresh_token_enc), "app_id": conn.app_id,
                                     "grant_type": "refresh_token"}, decrypt(conn.secret_enc)))
    session.commit()
    return access


def check_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> ZaloOaConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.refresh_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối Zalo OA trước.", status=400)
    api = Api(http)
    try:
        info = _oa(api, access_token(session, api, conn))
    except ZaloError as e:
        _broken(conn, e)
    else:
        conn.oa_name = str(info.get("name") or conn.oa_name)[:200]
        conn.status, conn.error = "SAN_SANG", ""
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is not None:
        _forget(conn)
        audit.log(session, user.id, "zalo_oa.disconnect", client.id)
        session.commit()


def _broken(conn: ZaloOaConnection | None, e: ZaloError) -> None:
    if conn is not None and e.kind in ("TOKEN", "PERM"):
        conn.status, conn.error = "LOI", e.message
        if e.kind == "TOKEN":
            conn.access_token_enc = conn.refresh_token_enc = ""


# ---------- Ảnh bìa công khai (Zalo đòi link ảnh) ----------

def cover_sig(video_id: int) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"zalo-bia:{video_id}".encode(), hashlib.sha256).hexdigest()[:24]


def cover_url(v: ShortVideo) -> str:
    return f"{get_settings().public_url.rstrip('/')}/cong-khai/video-bia/{v.id}/{cover_sig(v.id)}.jpg"


def cover_path(session: Session, video_id: int, sig: str) -> Path | None:
    if not hmac.compare_digest(cover_sig(video_id), sig or ""):
        return None
    v = session.get(ShortVideo, video_id)
    if v is None or not v.file:
        return None
    p = path_of(poster_of(v.file))
    return p if p.exists() else None


# ---------- Video ----------

def key(v: ShortVideo) -> str:
    return f"video:{v.id}:ZALO"


def wanted(v: ShortVideo) -> bool:
    return "ZALO" in (v.channels or [])


def zl_post(v: ShortVideo) -> dict | None:
    for p in v.posts or []:
        if p.get("kenh") == "ZALO" and p.get("url"):
            return p
    return None


def action(session: Session, v: ShortVideo) -> Action | None:
    return session.scalar(select(Action).where(Action.business_key == key(v)))


def zl_len(t: str) -> int:
    """Độ dài Zalo đếm: theo đơn vị UTF-16 (biểu tượng 📞 / 🖨️ tính 2–3), không theo số ký tự Python.
    Bài 187 (15/12/2026): mô tả 300 ký tự có biểu tượng bị Zalo trả lỗi -201 "description allow 1 to 300"."""
    return len(t.encode("utf-16-le")) // 2


def fit(text: str, limit: int) -> str:
    """Cắt gọn cho vừa giới hạn của Zalo: ưu tiên dừng ở cuối câu, không thì ở khoảng trắng, thêm "…"."""
    t = unicodedata.normalize("NFC", text or "").strip()
    if zl_len(t) <= limit:
        return t
    cut, n = [], 0
    for ch in t:
        n += zl_len(ch)
        if n > limit - 1:
            break
        cut.append(ch)
    head = "".join(cut)
    ends = [m.end() for m in re.finditer(r"[.!?…](?=\s)|\n", head)]
    if ends and ends[-1] >= len(head) // 2:
        return head[:ends[-1]].rstrip()
    sp = max(head.rfind(" "), head.rfind("\n"))
    if sp >= len(head) // 2:
        head = head[:sp]
    return head.rstrip(" \n,;:-–") + "…"


def title_of(v: ShortVideo) -> str:
    t = re.sub(r"\s+", " ", (v.hook or "").strip() or (v.title or "").strip()).strip() or "Video"
    return fit(t, 150)


def description_of(v: ShortVideo) -> str:
    from .video_thanh_pham import channel_text
    t = re.sub(r"[ \t]+", " ", channel_text(v, "ZALO") or vfb.message(v)).strip() or title_of(v)
    return fit(t, 300)


STEP = {"VIDEO": "Zalo đang xử lý video", "BAI": "Zalo đang tạo bài viết", "XONG": "Đã lên Zalo OA"}


def state(session: Session, v: ShortVideo, now: datetime | None = None) -> dict:
    now = now or _now()
    conn = connection(session, v.client_id)
    a = action(session, v)
    post = zl_post(v)
    busy = a is not None and a.status == "XONG" and (a.result or {}).get("buoc") in ("VIDEO", "BAI")
    out = {"noi": ready(conn), "post": post, "xu_ly": busy, "buoc": STEP.get((a.result or {}).get("buoc", ""), "")
           if a is not None else "", "loi": a.error if a is not None and a.status == "LOI" else "",
           "tries": a.tries if a is not None else 0, "muon": wanted(v), "hen": "", "qua_han": False,
           "nut": v.status in ("DA_DUYET", "DA_DANG") and sv.can_download(v) and post is None and not busy}
    if out["muon"] and post is None and not busy and not vfb.too_late(v, now):
        at = vfb.when(v)
        out["hen"] = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at and at > now else "ngay"
    elif out["muon"] and post is None and not busy:
        out["qua_han"] = True
    return out


def due(session: Session, v: ShortVideo, now: datetime | None = None) -> bool:
    now = now or _now()
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v) or not wanted(v) or zl_post(v) is not None:
        return False
    if vfb.too_late(v, now):
        return False
    at = vfb.when(v)
    if at is not None and at > now:
        return False
    a = action(session, v)
    return a is None or (a.status == "LOI" and a.tries < AUTO_TRIES)


def _video_bytes(path: Path) -> bytes:
    """File ≤50 MB thì gửi nguyên; lớn hơn thì nén H.264 720p (Zalo giới hạn 50 MB)."""
    if path.stat().st_size <= MAX_BYTES:
        return path.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        for crf in (28, 32, 36):
            out = Path(tmp) / f"zalo-{crf}.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vf", "scale='min(720,iw)':-2",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-c:a", "aac", "-b:a", "96k",
                                "-movflags", "+faststart", str(out)], capture_output=True, timeout=900, check=False)
            if r.returncode == 0 and out.exists() and out.stat().st_size <= MAX_BYTES:
                return out.read_bytes()
    raise ZaloError("SIZE", "Video quá 50 MB và nén lại vẫn không đủ nhỏ cho Zalo. Cắt video ngắn hơn rồi thử lại.")


def _fail(session: Session, a: Action, why: str) -> None:
    a.status, a.error, a.updated_at = "LOI", why[:2000], _now()
    a.tries = AUTO_TRIES  # Zalo từ chối nội dung/xử lý lỗi: không tự đăng lại, chờ người xem


def advance(session: Session, api: Api, token: str, a: Action) -> bool:
    """Đi tiếp một bước cho video đang đăng. True nếu có thay đổi."""
    res = dict(a.result or {})
    step = res.get("buoc")
    v = session.get(ShortVideo, int(a.business_key.split(":")[1]))
    if v is None:
        return False
    if step == "VIDEO":
        tok = res.get("upload_token", "")
        d = api.get(UPLOAD_CHECK_URL, token, params={"token": tok}, headers={"token": tok})
        try:
            st = int(d.get("status") or 0)
        except (TypeError, ValueError):
            st = 0
        if st in (2, 4, 5):
            _fail(session, a, f"Zalo không nhận video ({d.get('status_message') or {2: 'bị khóa', 4: 'xử lý lỗi', 5: 'đã xóa'}[st]}).")
            return True
        if st != 1 or not d.get("video_id"):
            return False
        body = {"type": "video", "title": title_of(v), "description": description_of(v), "video_id": str(d["video_id"]),
                "avatar": cover_url(v), "status": "show", "comment": "show"}
        created = api.post(CREATE_URL, token, body)
        if not created.get("token"):
            raise ZaloError("OTHER", "Zalo không trả mã bài viết vừa tạo. Mở OA kiểm tra trước khi bấm lại.")
        res.update({"buoc": "BAI", "video_id": str(d["video_id"]), "bai_token": str(created["token"])})
        a.result, a.updated_at = res, _now()
        return True
    if step == "BAI":
        d = api.post(VERIFY_URL, token, {"token": res.get("bai_token", "")})
        art = str(d.get("id") or "")
        if not art:
            return False
        try:
            link = str(api.get(DETAIL_URL, token, params={"id": art}).get("link_view") or "")
        except ZaloError:
            link = ""
        conn = connection(session, v.client_id)
        link = link or (f"https://zalo.me/{conn.oa_id}" if conn and conn.oa_id else "https://oa.zalo.me")
        posts = [p for p in v.posts or [] if p.get("kenh") != "ZALO"]
        posts.append({"kenh": "ZALO", "url": link, "at": _now().isoformat(), "by": res.get("by", BY), "views": 0,
                      "views_at": "", "zl_id": art, "tu_dang": True})
        v.posts, v.status = posts, "DA_DANG"
        v.version += 1
        res.update({"buoc": "XONG", "bai_id": art, "link": link})
        a.result, a.updated_at = res, _now()
        audit.log(session, None, "short_video.zalo", v.client_id, video_id=v.id, bai_id=art)
        return True
    return False


def publish(session: Session, user: User, video_id: int, http: httpx.Client | None = None, actor: str = "",
            wait: int = 0) -> ShortVideo:
    """Tải video đã duyệt lên Zalo và đi tiếp các bước (chờ tối đa `wait` lượt hỏi)."""
    v = sv.get_video(session, user, video_id)
    if v.status not in ("DA_DUYET", "DA_DANG") or not sv.can_download(v):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt bản mới nhất, chưa đăng lên Zalo OA được.")
    if zl_post(v) is not None:
        raise BusinessError("ALREADY_DONE", "Video này đã có link Zalo OA rồi, không đăng lần hai.")
    conn = connection(session, v.client_id)
    if not ready(conn):
        raise BusinessError("NO_ZALO", "Khách chưa nối Zalo OA. Vào thẻ Zalo OA của khách để kết nối.")
    path = path_of(v.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ, bấm Dựng lại hoặc tải video lên lại.")
    k = key(v)
    if bundles.start(session, v.client_id, k, KIND) is None:
        raise BusinessError("ALREADY_DONE", "Video này đang được đăng lên Zalo OA rồi.")
    v = session.get(ShortVideo, video_id)
    conn = connection(session, v.client_id)
    api = Api(http)
    try:
        token = access_token(session, api, conn)
        up = api.upload(token, f"video-{v.id}.mp4", _video_bytes(path))
    except ZaloError as e:
        session.rollback()
        _broken(connection(session, v.client_id), e)
        bundles.fail(session, k, e.message)
        audit.log(session, user.id, "short_video.zalo_fail", v.client_id, video_id=video_id, loi=e.message[:300])
        session.commit()
        raise
    bundles.finish(session, k, {"buoc": "VIDEO", "upload_token": up, "by": actor or user.full_name})
    session.commit()
    a = action(session, v)
    for _ in range(wait):
        _sleep(WAIT_SEC)
        try:
            advance(session, api, token, a)
            session.commit()
        except ZaloError:
            session.rollback()
            break
        if (a.result or {}).get("buoc") == "XONG" or a.status == "LOI":
            break
    return session.get(ShortVideo, video_id)


def publish_now(session: Session, user: User, video_id: int, http: httpx.Client | None = None) -> str:
    """Nút "Đăng lên Zalo OA ngay" (Chủ / Người duyệt)."""
    permissions.require_approve(session, user, "")
    a = action(session, sv.get_video(session, user, video_id))
    if a is not None and a.status == "LOI":
        a.tries = 0
        session.commit()
    v = publish(session, user, video_id, http=http, wait=WAIT_STEPS)
    if zl_post(v) is not None:
        return "Đã đăng video lên Zalo OA."
    st = state(session, v)
    if st["loi"]:
        raise BusinessError("ZL_FAIL", st["loi"])
    return "Đã tải video lên Zalo. Zalo còn đang xử lý, app tự đăng bài trong lượt kiểm tới (tối đa 1 giờ)."


def after_approve(session: Session, user: User, video_id: int, http: httpx.Client | None = None,
                  now: datetime | None = None) -> str:
    v = sv.get_video(session, user, video_id)
    if not wanted(v) or zl_post(v) is not None or not ready(connection(session, v.client_id)):
        return ""
    if not due(session, v, now):
        st = state(session, v, now)
        return f" Sẽ tự lên Zalo OA lúc {st['hen']}." if st["hen"] and st["hen"] != "ngay" else ""
    try:
        publish(session, user, video_id, http=http)
    except BusinessError as e:
        session.rollback()
        return f" Chưa lên Zalo OA được: {e.message} App sẽ tự thử lại trong giờ tới."
    return " Đã tải lên Zalo OA (Zalo xử lý vài phút rồi app tự đăng bài)."


# ---------- Lượt mỗi giờ ----------

def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    now = now or _now()
    done = {"dang": 0, "loi": 0, "buoc": 0}
    owner = facebook._owner_user(session)
    if owner is None:
        return done
    conns = {c.client_id: c for c in session.scalars(select(ZaloOaConnection)).all() if ready(c)}
    if not conns:
        return done
    api, tokens = Api(http), {}

    def tok(cid: int) -> str:
        if cid not in tokens:
            tokens[cid] = access_token(session, api, conns[cid])
        return tokens[cid]

    busy = session.scalars(select(Action).where(Action.kind == KIND, Action.status == "XONG",
                                                Action.client_id.in_(list(conns)),
                                                Action.done_at >= now - timedelta(days=WATCH_DAYS))).all()
    for a in busy:
        if (a.result or {}).get("buoc") not in ("VIDEO", "BAI") or not ready(connection(session, a.client_id)):
            continue
        for _ in range(2):  # VIDEO → BAI → XONG có thể đi liền trong một lượt
            try:
                changed = advance(session, api, tok(a.client_id), a)
                session.commit()
            except ZaloError as e:
                session.rollback()
                _broken(connection(session, a.client_id), e)
                session.commit()
                break
            if not changed or a.status == "LOI":
                break
            done["buoc"] += 1
    rows = session.scalars(select(ShortVideo).where(ShortVideo.status.in_(("DA_DUYET", "DA_DANG")),
                                                    ShortVideo.client_id.in_(list(conns)))
                           .order_by(ShortVideo.planned_on.nulls_last(), ShortVideo.id)).all()
    for v in rows:
        if done["dang"] + done["loi"] >= PER_RUN:
            break
        if not ready(connection(session, v.client_id)) or not due(session, v, now):
            continue
        try:
            publish(session, owner, v.id, http=http, actor=BY)
            done["dang"] += 1
        except BusinessError:
            session.rollback()
            done["loi"] += 1
    return done
