"""Nối Google Business Profile (hồ sơ Google Maps) của khách. Kênh T1 lộ trình 2027, anh Tuấn cho làm sớm 11/12/2026.

Cách nối: mỗi khách dùng dự án Google Cloud của chính mình, đã được Google duyệt quyền Business Profile API (xin ở
support.google.com/business/contact/api_default, chờ vài ngày tới ~2 tuần; chưa duyệt thì hạn mức là 0). Chủ dán
OAuth Client ID + Secret (loại Web application), bấm "Kết nối Google" → đăng nhập bằng email chủ/quản lý hồ sơ Maps →
app giữ refresh token (mã hóa) → kiểm tra quyền → chọn địa điểm.

Phần này kết nối, kiểm tra quyền và (15/12/2026, Google đã duyệt) đọc đánh giá / đăng trả lời qua API v4 cho
app/google_reviews.py (duyệt trong app) và app/one_reviews.py (duyệt ở ONE): chỉ đăng đúng chữ anh đã duyệt. Bản thử (staging) chỉ đọc.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, outbox
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .models import GoogleBusinessConnection, User
from .web_publish import decrypt, encrypt

SCOPES = ("https://www.googleapis.com/auth/business.manage", "openid", "email")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
ACCOUNTS_URL = "https://mybusinessaccountmanagement.googleapis.com/v1/accounts"
INFO_URL = "https://mybusinessbusinessinformation.googleapis.com/v1"
# API cần bật trong Cloud Console (APIs & Services → Library). Đọc đánh giá dùng API v4 cũ (Google My Business API).
APIS = {"mybusinessaccountmanagement.googleapis.com": "My Business Account Management API",
        "mybusinessbusinessinformation.googleapis.com": "My Business Business Information API",
        "businessprofileperformance.googleapis.com": "Business Profile Performance API",
        "mybusiness.googleapis.com": "Google My Business API"}
RECHECK = timedelta(hours=12)   # đang chờ duyệt: mỗi 12 giờ máy tự kiểm lại, duyệt rồi thì nhắn Zalo
CLIENT_ID_TAIL = ".apps.googleusercontent.com"


class GoogleError(BusinessError):
    def __init__(self, kind: str, message: str):
        super().__init__("GBP_" + kind, message, status=400)
        self.kind = kind
        self.http = 0  # mã HTTP Google trả (0 = không tới được Google / lỗi cổng đổi mã chưa gắn)

    @property
    def unsure(self) -> bool:
        """Không biết Google đã làm hay chưa: mất mạng/hết giờ chờ, hoặc Google lỗi phía máy chủ (5xx)."""
        return self.kind == "NET" or self.http >= 500


def explain(status: int, data: dict) -> GoogleError:
    """Lỗi Google → câu dễ hiểu. kind: QUOTA (chưa duyệt), DISABLED (chưa bật API), TOKEN (cần kết nối lại), OTHER."""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, str):  # lỗi ở cổng đổi mã: {"error": "invalid_grant", "error_description": ...}
        if err in ("invalid_grant", "unauthorized_client"):
            return GoogleError("TOKEN", "Google không nhận mã đăng nhập nữa (đã hết hạn hoặc bị gỡ quyền). "
                                        "Bấm Kết nối Google lại.")
        if err == "invalid_client":
            return GoogleError("OTHER", "Google báo Client ID hoặc Client Secret sai. Chép lại ở Cloud Console → "
                                        "APIs & Services → Credentials rồi lưu lại.")
        return GoogleError("OTHER", f"Google từ chối ({err}: {str(data.get('error_description', ''))[:200]}).")
    err = err if isinstance(err, dict) else {}
    st, msg = str(err.get("status", "")), str(err.get("message", ""))[:300]
    detail = f" (Chi tiết: lỗi {status} {st}: {msg})"
    if status == 429 or st == "RESOURCE_EXHAUSTED":
        return GoogleError("QUOTA", "Google CHƯA DUYỆT quyền Business Profile API cho dự án này (hạn mức đang là 0). "
                                    "Đây là bình thường khi vừa nộp đơn: chờ email của Google, máy tự kiểm lại mỗi 12 giờ "
                                    "và nhắn Zalo khi được duyệt." + detail)
    if st == "PERMISSION_DENIED" and ("has not been used" in msg or "disabled" in msg or "SERVICE_DISABLED" in str(err)):
        return GoogleError("DISABLED", "Dự án Google Cloud chưa bật API. Vào Cloud Console → APIs & Services → Library, "
                                       "tìm và bấm Enable cho 4 API ghi trên trang này, chờ vài phút rồi bấm Kiểm tra lại."
                           + detail)
    if status == 401 or st == "UNAUTHENTICATED":
        return GoogleError("TOKEN", "Mã đăng nhập Google hết hiệu lực. Bấm Kết nối Google lại." + detail)
    if status == 403:
        return GoogleError("OTHER", "Google báo tài khoản vừa đăng nhập không có quyền với hồ sơ này. Đăng nhập lại bằng "
                                    "email là chủ sở hữu hoặc người quản lý hồ sơ trên Google Maps." + detail)
    if status == 404 or st == "NOT_FOUND":
        return GoogleError("NOT_FOUND", "Google không thấy mục này (đánh giá đã bị xóa hoặc địa điểm đã đổi)." + detail)
    return GoogleError("OTHER", "Google từ chối yêu cầu." + detail)


class Api:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))

    def _do(self, method: str, url: str, **kw) -> dict:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise GoogleError("NET", "Google không trả lời kịp. Thử lại sau ít phút.")
        except httpx.HTTPError as e:
            raise GoogleError("NET", f"Không kết nối được tới Google ({type(e).__name__}). Thử lại sau.")
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            err = explain(r.status_code, data if isinstance(data, dict) else {})
            err.http = r.status_code
            raise err
        return data if isinstance(data, dict) else {}

    def token(self, form: dict) -> dict:
        return self._do("POST", TOKEN_URL, data=form)

    def get(self, url: str, access_token: str, params: dict | None = None) -> dict:
        return self._do("GET", url, params=params or {}, headers={"Authorization": f"Bearer {access_token}"})

    def put(self, url: str, access_token: str, body: dict) -> dict:
        return self._do("PUT", url, json=body, headers={"Authorization": f"Bearer {access_token}"})


# ---------- Kết nối ----------

def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/ket-noi/google-business/callback"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int) -> GoogleBusinessConnection | None:
    return session.get(GoogleBusinessConnection, client_id)


def save_app(session: Session, user: User, client_id: int, oauth_client_id: str, secret: str) -> GoogleBusinessConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    cid = (oauth_client_id or "").strip()
    if not cid.endswith(CLIENT_ID_TAIL) or len(cid) > 120 or " " in cid:
        raise BusinessError("BAD_CLIENT_ID", "Client ID có dạng 123456-abc.apps.googleusercontent.com (Cloud Console → "
                                             "APIs & Services → Credentials).", status=400)
    secret = (secret or "").strip()
    if secret and (len(secret) < 20 or " " in secret):
        raise BusinessError("BAD_SECRET", "Client Secret thường bắt đầu bằng GOCSPX-, chép ở cùng chỗ với Client ID.",
                            status=400)
    conn = connection(session, client.id)
    if conn is None:
        if not secret:
            raise BusinessError("SECRET_REQUIRED", "Cần Client Secret.", status=400)
        conn = GoogleBusinessConnection(client_id=client.id, oauth_client_id=cid, oauth_secret_enc=encrypt(secret))
        session.add(conn)
    else:
        if conn.oauth_client_id != cid:  # đổi dự án: mã cũ thuộc dự án cũ, bỏ hết
            _forget(conn)
        conn.oauth_client_id = cid
        if secret:
            conn.oauth_secret_enc = encrypt(secret)
    audit.log(session, user.id, "gbp.app", client.id, oauth_client_id=cid)
    session.commit()
    return conn


def _forget(conn: GoogleBusinessConnection) -> None:
    conn.refresh_token_enc = conn.google_email = ""
    conn.account_name = conn.location_name = conn.location_title = ""
    conn.status, conn.error, conn.checked_at = "CHUA_NOI", "", None


def login_url(session: Session, user: User, client_id: int) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_secret_enc:
        raise BusinessError("NO_APP", "Nhập Client ID và Client Secret trước.", status=400)
    conn.oauth_state = f"{client.id}.{secrets.token_urlsafe(24)}"
    session.commit()
    q = urlencode({"client_id": conn.oauth_client_id, "redirect_uri": redirect_uri(), "response_type": "code",
                   "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
                   "include_granted_scopes": "true", "state": conn.oauth_state})
    return f"{AUTH_URL}?{q}"


def finish_login(session: Session, user: User, state: str, code: str, error: str = "",
                 http: httpx.Client | None = None) -> GoogleBusinessConnection:
    cid = (state or "").split(".", 1)[0]
    if not cid.isdigit():
        raise BusinessError("BAD_STATE", "Link trả về từ Google không hợp lệ. Bấm Kết nối Google lại.", status=400)
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", "Link trả về từ Google đã cũ hoặc không khớp. Bấm Kết nối Google lại.", status=400)
    conn.oauth_state = ""
    if error or not code:
        session.commit()
        raise BusinessError("GBP_DENIED", "Google chưa cấp quyền (anh bấm Hủy hoặc bỏ tick). Bấm Kết nối Google lại và "
                                          "tick ô \"Xem, sửa, tạo và xóa hồ sơ doanh nghiệp\".", status=400)
    api = Api(http)
    tok = api.token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                     "client_id": conn.oauth_client_id, "client_secret": decrypt(conn.oauth_secret_enc)})
    if "business.manage" not in str(tok.get("scope", "business.manage")):
        session.commit()
        raise BusinessError("GBP_SCOPE", "Anh chưa tick quyền quản lý hồ sơ doanh nghiệp. Bấm Kết nối Google lại và tick ô đó.",
                            status=400)
    if not tok.get("refresh_token"):
        raise BusinessError("GBP_NO_REFRESH", "Google không trả mã dài hạn. Bấm Kết nối Google lại.", status=400)
    conn.refresh_token_enc = encrypt(tok["refresh_token"])
    try:
        conn.google_email = str(api.get(USERINFO_URL, tok.get("access_token", "")).get("email", ""))[:200]
    except BusinessError:
        conn.google_email = ""
    conn.connected_by, conn.connected_at = user.full_name[:120], datetime.now(timezone.utc)
    conn.account_name = conn.location_name = conn.location_title = ""
    audit.log(session, user.id, "gbp.login", client.id, email=conn.google_email)
    session.commit()
    check(session, conn, http=http)
    return conn


def _access_token(api: Api, conn: GoogleBusinessConnection) -> str:
    if not conn.refresh_token_enc:
        raise GoogleError("TOKEN", "Chưa đăng nhập Google. Bấm Kết nối Google.")
    tok = api.token({"grant_type": "refresh_token", "refresh_token": decrypt(conn.refresh_token_enc),
                     "client_id": conn.oauth_client_id, "client_secret": decrypt(conn.oauth_secret_enc)})
    return str(tok.get("access_token", ""))


def locations(api: Api, token: str) -> list[dict]:
    """Mọi địa điểm tài khoản Google thấy: [{account, name, title, address}]."""
    out = []
    accounts = api.get(ACCOUNTS_URL, token, {"pageSize": 20}).get("accounts", [])
    for acc in accounts:
        page = ""
        for _ in range(5):
            data = api.get(f"{INFO_URL}/{acc['name']}/locations", token,
                           {"readMask": "name,title,storefrontAddress", "pageSize": 100, **({"pageToken": page} if page else {})})
            for loc in data.get("locations", []):
                addr = loc.get("storefrontAddress") or {}
                out.append({"account": acc["name"], "name": loc.get("name", ""), "title": loc.get("title", ""),
                            "address": ", ".join((addr.get("addressLines") or []) + [addr.get("locality", "")]).strip(", ")})
            page = data.get("nextPageToken", "")
            if not page:
                break
    return out


def check(session: Session, conn: GoogleBusinessConnection, http: httpx.Client | None = None) -> list[dict]:
    """Thử gọi API: biết đã được duyệt chưa, đã bật API chưa, và lấy danh sách địa điểm. Ghi trạng thái lên kết nối."""
    api, before, found = Api(http), conn.status, []
    conn.checked_at = datetime.now(timezone.utc)
    try:
        found = locations(api, _access_token(api, conn))
    except GoogleError as e:
        conn.status = {"QUOTA": "CHO_DUYET", "DISABLED": "CHUA_BAT_API"}.get(e.kind, "LOI")
        conn.error = e.message
        if e.kind == "TOKEN":
            conn.refresh_token_enc = ""
            conn.status = "CHUA_NOI"
        session.commit()
        return []
    conn.error = ""
    if conn.location_name and any(f["name"] == conn.location_name for f in found):
        conn.status = "SAN_SANG"
    elif len(found) == 1:
        conn.account_name, conn.location_name, conn.location_title = found[0]["account"], found[0]["name"], found[0]["title"][:200]
        conn.status = "SAN_SANG"
    elif found:
        conn.status = "CHON_DIA_DIEM"
    else:
        conn.status, conn.error = "LOI", ("Đã vào được API nhưng tài khoản Google này không quản lý hồ sơ Maps nào. Đăng nhập "
                                          "lại bằng email chủ sở hữu / người quản lý hồ sơ.")
    if before in ("CHO_DUYET", "CHUA_BAT_API") and conn.status in ("SAN_SANG", "CHON_DIA_DIEM"):
        outbox.add(session, "HE_THONG", {"loi": "Google đã duyệt quyền Business Profile API. Kết nối Google Business "
                                                 "đã chạy được" + ("." if conn.status == "SAN_SANG" else ", anh vào chọn địa điểm.")},
                   client_id=conn.client_id, dedupe_key=f"gbp-duyet-{conn.client_id}")
    session.commit()
    return found


def check_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> list[dict]:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.refresh_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối Google trước.", status=400)
    return check(session, conn, http=http)


def choose_location(session: Session, user: User, client_id: int, name: str,
                    http: httpx.Client | None = None) -> GoogleBusinessConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.refresh_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối Google trước.", status=400)
    api = Api(http)
    loc = next((f for f in locations(api, _access_token(api, conn)) if f["name"] == name), None)
    if loc is None:
        raise BusinessError("NO_LOCATION", "Không thấy địa điểm này trong tài khoản Google vừa đăng nhập.", status=400)
    conn.account_name, conn.location_name, conn.location_title = loc["account"], loc["name"], loc["title"][:200]
    conn.status, conn.error = "SAN_SANG", ""
    audit.log(session, user.id, "gbp.location", client.id, location=loc["name"], title=loc["title"])
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is not None:
        _forget(conn)
        audit.log(session, user.id, "gbp.disconnect", client.id)
        session.commit()


def recheck_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    """Lượt mỗi giờ: kết nối đang chờ Google duyệt / chưa bật API thì 12 giờ kiểm lại một lần."""
    now = now or datetime.now(timezone.utc)
    rows = session.scalars(select(GoogleBusinessConnection).where(
        GoogleBusinessConnection.status.in_(("CHO_DUYET", "CHUA_BAT_API")),
        GoogleBusinessConnection.refresh_token_enc != "")).all()
    n = 0
    for conn in rows:
        if conn.checked_at is None or now - conn.checked_at >= RECHECK:
            check(session, conn, http=http)
            n += 1
    return n


# ---------- Đánh giá (API v4, 15/12/2026): đọc và đăng trả lời đã duyệt ----------

REVIEWS_API = "https://mybusiness.googleapis.com/v4"
PAGE_SIZE = 50
MAX_REVIEWS = 200


def ready(session: Session, client_id: int) -> GoogleBusinessConnection | None:
    """Kết nối đã sẵn sàng (đã chọn địa điểm, có mã đăng nhập), hoặc None."""
    conn = connection(session, client_id)
    if conn is None or conn.status != "SAN_SANG" or not conn.refresh_token_enc:
        return None
    if not conn.account_name.startswith("accounts/") or not conn.location_name.startswith("locations/"):
        return None
    return conn


def location_path(conn: GoogleBusinessConnection) -> str:
    """accounts/<a>/locations/<l>: đường của địa điểm trong API v4."""
    return f"{conn.account_name}/{conn.location_name}"


def access_token(conn: GoogleBusinessConnection, api: Api) -> str:
    return _access_token(api, conn)


def list_reviews(api: Api, token: str, path: str) -> list[dict]:
    """Đánh giá mới cập nhật trước, tối đa MAX_REVIEWS (dữ liệu thô của Google)."""
    out, page = [], ""
    while len(out) < MAX_REVIEWS:
        data = api.get(f"{REVIEWS_API}/{path}/reviews", token,
                       {"pageSize": PAGE_SIZE, "orderBy": "updateTime desc", **({"pageToken": page} if page else {})})
        items = data.get("reviews") or []
        out.extend(r for r in items if isinstance(r, dict))
        page = data.get("nextPageToken") or ""
        if not items or not isinstance(page, str) or not page:
            break
    return out[:MAX_REVIEWS]


def get_review(api: Api, token: str, path: str, review_id: str) -> dict:
    return api.get(f"{REVIEWS_API}/{path}/reviews/{review_id}", token, {})


def current_reply(api: Api, token: str, path: str, review_id: str) -> str:
    """Câu trả lời đang có trên Google của đánh giá này ("" = chưa trả lời)."""
    return reply_of(get_review(api, token, path, review_id))


def reply_of(raw: dict) -> str:
    reply = raw.get("reviewReply")
    text = reply.get("comment") if isinstance(reply, dict) else None
    return text.strip() if isinstance(text, str) else ""


def put_reply(api: Api, token: str, path: str, review_id: str, text: str) -> dict:
    """Đăng (hoặc ghi đè) câu trả lời của doanh nghiệp. Gửi lại cùng chữ chỉ ghi đè, không thành hai câu."""
    return api.put(f"{REVIEWS_API}/{path}/reviews/{review_id}/reply", token, {"comment": text})


def create_post(api: Api, token: str, path: str, summary: str, url: str = "", photo_url: str = "") -> dict:
    """Bài "Thông tin cập nhật" (localPosts, STANDARD) với nút Gọi ngay, hoặc Tìm hiểu thêm khi có link.
    photo_url: link ảnh công khai (Google tự tải về, JPG/PNG ≥250×250, ≥10 KB)."""
    action = {"actionType": "LEARN_MORE", "url": url} if url else {"actionType": "CALL"}
    body = {"languageCode": "vi", "summary": summary, "topicType": "STANDARD", "callToAction": action}
    if photo_url:
        body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": photo_url}]
    return api._do("POST", f"{REVIEWS_API}/{path}/localPosts", json=body,
                   headers={"Authorization": f"Bearer {token}"})
