"""Nối Facebook Page (Đợt A API kênh, 17/11/2026): bài Facebook đã duyệt bấm một nút là lên Page, app lưu link bài và
đọc số tương tác về.

Cách nối: mỗi khách dùng app Meta của chính mình (developers.facebook.com, trường hợp "Quản lý mọi thứ trên Trang"),
để ở chế độ Development. Người quản trị Page cũng là quản trị app nên dùng được quyền pages_manage_posts ngay, không
cần Meta xét duyệt app. Chủ nhập App ID + App Secret, bấm "Kết nối Facebook" → đăng nhập Facebook, cho phép → app đổi
sang mã dài hạn → chọn Page → lưu mã Page (mã hóa). Mã Page lấy từ mã người dùng dài hạn nên không tự hết hạn.

Luật giữ nguyên: chỉ bài đã có người duyệt mới đăng; đăng theo đúng bộ xuất bản đã duyệt (bundles); mỗi bộ chỉ đăng
một lần (actions); bản thử (staging) không bao giờ ghi lên Facebook.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, bundles, markdown, publications
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .models import ContentEvent, ContentItem, FacebookConnection, Publication, User

SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "read_insights", "business_management",
          "pages_read_user_content", "pages_manage_engagement", "pages_messaging")
NO_PAGES = ("Facebook không cho app thấy Page nào. Thường do một trong ba lý do: (1) nick vừa đăng nhập không phải quản trị "
            "Page Thành Đức: đăng nhập lại bằng nick quản trị, hoặc vào Page → Cài đặt → Quyền truy cập Trang thêm nick này "
            "với toàn quyền; (2) lúc Facebook hỏi \"Chọn Trang\" anh chưa tick Page: bấm Kết nối lại, chọn \"Chỉnh sửa quyền "
            "truy cập\" và tick Page; (3) Page nằm trong Meta Business Suite: bấm Kết nối lại và tick cả doanh nghiệp "
            "(business_management) khi Facebook hỏi.")
MAX_PHOTOS = 10
METRICS_EVERY = timedelta(hours=20)   # mỗi bài đọc số tối đa ~1 lần/ngày
METRICS_DAYS = 30                     # chỉ đọc số các bài đăng trong 30 ngày gần nhất
PUBLISH_FAILED = "Đăng lên Facebook không được"
VN = timezone(timedelta(hours=7))
POST_TIME = (19, 30)          # giờ đăng mặc định (giờ Việt Nam): buổi tối nhiều người xem; anh đổi ở trang Đội AI
SCHEDULE_MIN = timedelta(minutes=15)   # Facebook chỉ nhận hẹn giờ cách lúc này ít nhất 10 phút
SCHEDULE_MAX_DAYS = 25                 # và không quá xa: xa hơn thì để app hẹn sau


# ---------- Mã hóa ----------

def _fernet() -> Fernet:
    key = hashlib.sha256(("facebook:" + get_settings().secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode() if secret else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise BusinessError("BAD_SECRET", "Không đọc được mã Facebook đã lưu (khóa máy chủ đã đổi). "
                                          "Nhập lại App Secret rồi bấm Kết nối Facebook.")


# ---------- Gọi Graph API ----------

def explain(status: int, err: dict) -> str:
    code, sub = err.get("code"), err.get("error_subcode")
    msg = str(err.get("message") or "")[:300]
    detail = f" (Chi tiết: lỗi {status}, mã {code}{'/' + str(sub) if sub else ''}: {msg})"
    if code == 190:
        text = ("Facebook không nhận mã đăng nhập nữa: mã đã hết hạn, người cấp đổi mật khẩu hoặc gỡ quyền app. "
                "Cách xử lý: vào Kết nối Facebook, bấm Kết nối lại.")
    elif code in (10, 200) or (isinstance(code, int) and 200 <= code < 300):
        text = ("Facebook báo app chưa đủ quyền với Page. Cách xử lý: trong app Meta mở Trường hợp sử dụng → Quản lý mọi "
                "thứ trên Trang → thêm quyền pages_manage_posts, pages_read_engagement, rồi bấm Kết nối lại.")
    elif code == 368:
        text = "Facebook tạm chặn đăng bài từ Page này (nghi spam). Chờ vài giờ rồi thử lại, hoặc đăng tay."
    elif code in (4, 17, 32, 613):
        text = "Facebook báo gọi quá nhiều lần. Chờ khoảng 1 giờ rồi thử lại."
    elif code == 100 and "redirect_uri" in msg:
        text = ("Link nhận ủy quyền chưa khớp. Cách xử lý: trong app Meta, mục Đăng nhập bằng Facebook → Cài đặt, thêm "
                "đúng link ghi trên trang Kết nối Facebook vào ô URI chuyển hướng OAuth hợp lệ.")
    else:
        text = "Facebook từ chối yêu cầu."
    return text + detail


class Graph:
    def __init__(self, http: httpx.Client | None = None):
        self.base = f"https://graph.facebook.com/{get_settings().facebook_graph_version}"
        self.http = http or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0))

    def _do(self, method: str, path: str, **kw) -> dict:
        if method != "GET" and get_settings().is_staging:
            raise BusinessError("STAGING_LOCKED", "Bản thử không đăng lên Facebook (chỉ bản thật mới đăng).")
        url = path if path.startswith("https://") else f"{self.base}/{path.lstrip('/')}"
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise BusinessError("FB_TIMEOUT", "Facebook không trả lời kịp. Thử lại sau ít phút.")
        except httpx.HTTPError as e:
            raise BusinessError("FB_NETWORK", f"Không kết nối được tới Facebook ({type(e).__name__}). Thử lại sau.")
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400 or (isinstance(data, dict) and "error" in data):
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise BusinessError("FB_ERROR", explain(r.status_code, err if isinstance(err, dict) else {}),
                                status=400)
        return data if isinstance(data, dict) else {}

    def get(self, path: str, params: dict) -> dict:
        return self._do("GET", path, params=params)

    def post(self, path: str, data: dict, files: dict | None = None) -> dict:
        return self._do("POST", path, data=data, files=files)

    def raw(self, method: str, url: str, **kw) -> dict:
        """Gọi địa chỉ đầy đủ khác graph.facebook.com (rupload, graph-video: tải video). Bản thử vẫn bị chặn ghi."""
        return self._do(method, url, **kw)


def is_token_error(e: BusinessError) -> bool:
    return e.code == "FB_ERROR" and "mã 190" in e.message


# ---------- Kết nối ----------

def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/ket-noi/facebook/callback"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int) -> FacebookConnection | None:
    return session.get(FacebookConnection, client_id)


def ready(conn: FacebookConnection | None) -> bool:
    return bool(conn and conn.page_id and conn.page_token_enc)


def save_app(session: Session, user: User, client_id: int, app_id: str, app_secret: str) -> FacebookConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    app_id = (app_id or "").strip()
    if not app_id.isdigit() or not 8 <= len(app_id) <= 25:
        raise BusinessError("BAD_APP_ID", "App ID là dãy số (ví dụ 1724004382257742), lấy ở góc trên bảng điều khiển app Meta.")
    secret = (app_secret or "").strip()
    if secret and (len(secret) < 20 or not secret.isalnum()):
        raise BusinessError("BAD_SECRET", "App Secret là dãy 32 ký tự chữ và số (Cài đặt ứng dụng → Thông tin cơ bản → Hiện).")
    conn = connection(session, client.id)
    if conn is None:
        if not secret:
            raise BusinessError("SECRET_REQUIRED", "Cần App Secret.")
        conn = FacebookConnection(client_id=client.id, app_id=app_id, app_secret_enc=encrypt(secret))
        session.add(conn)
    else:
        if conn.app_id != app_id:  # đổi app: mã cũ thuộc app cũ, bỏ hết
            conn.user_token_enc = conn.page_token_enc = ""
            conn.page_id = conn.page_name = ""
        conn.app_id = app_id
        if secret:
            conn.app_secret_enc = encrypt(secret)
    audit.log(session, user.id, "facebook.app", client.id, app_id=app_id)
    session.commit()
    return conn


def login_url(session: Session, user: User, client_id: int) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.app_secret_enc:
        raise BusinessError("NO_APP", "Nhập App ID và App Secret trước.")
    conn.oauth_state = f"{client.id}.{secrets.token_urlsafe(24)}"
    session.commit()
    q = urlencode({"client_id": conn.app_id, "redirect_uri": redirect_uri(), "state": conn.oauth_state,
                   "scope": ",".join(SCOPES), "response_type": "code"})
    return f"https://www.facebook.com/{get_settings().facebook_graph_version}/dialog/oauth?{q}"


def _pages(g: Graph, user_token: str) -> list[dict]:
    """Page người đăng nhập quản lý. Page thuộc doanh nghiệp (Meta Business Suite) có khi không hiện ở me/accounts:
    đọc thêm qua danh sách doanh nghiệp (cần quyền business_management; không có thì bỏ qua)."""
    fields = "id,name,access_token,tasks"
    data = g.get("me/accounts", {"fields": fields, "limit": 100, "access_token": user_token})
    out = [p for p in data.get("data", []) if p.get("id") and p.get("access_token")]
    seen = {p["id"] for p in out}
    try:
        biz = g.get("me/businesses", {"fields": "id,name", "limit": 50, "access_token": user_token}).get("data", [])
        for b in biz:
            for edge in ("owned_pages", "client_pages"):
                rows = g.get(f"{b['id']}/{edge}", {"fields": fields, "limit": 100,
                                                   "access_token": user_token}).get("data", [])
                for p in rows:
                    if p.get("id") and p.get("access_token") and p["id"] not in seen:
                        out.append(p)
                        seen.add(p["id"])
    except BusinessError as e:
        if is_token_error(e):
            raise
    return out


def finish_login(session: Session, user: User, state: str, code: str, error: str = "",
                 http: httpx.Client | None = None) -> FacebookConnection:
    """Facebook trả về sau khi anh bấm Cho phép: đổi mã ngắn → mã dài hạn; chỉ có 1 Page thì chọn luôn."""
    cid = (state or "").split(".", 1)[0]
    if not cid.isdigit():
        raise BusinessError("BAD_STATE", "Link trả về từ Facebook không hợp lệ. Vào Kết nối Facebook bấm Kết nối lại.")
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", "Link trả về từ Facebook đã cũ hoặc không khớp. Bấm Kết nối lại.")
    conn.oauth_state = ""
    if error or not code:
        session.commit()
        raise BusinessError("FB_DENIED", "Facebook chưa cấp quyền (anh bấm Hủy hoặc bỏ tick quyền). Bấm Kết nối lại "
                                         "và để nguyên các quyền app xin.")
    g = Graph(http)
    secret = decrypt(conn.app_secret_enc)
    short = g.get("oauth/access_token", {"client_id": conn.app_id, "client_secret": secret,
                                         "redirect_uri": redirect_uri(), "code": code}).get("access_token", "")
    long = g.get("oauth/access_token", {"grant_type": "fb_exchange_token", "client_id": conn.app_id,
                                        "client_secret": secret, "fb_exchange_token": short}).get("access_token", "")
    if not long:
        raise BusinessError("FB_NO_TOKEN", "Facebook không trả mã đăng nhập. Bấm Kết nối lại.")
    conn.user_token_enc = encrypt(long)
    conn.error = ""
    pages = _pages(g, long)
    audit.log(session, user.id, "facebook.login", client.id, pages=len(pages))
    session.commit()
    if len(pages) == 1:
        return choose_page(session, user, client.id, pages[0]["id"], http=http)
    return conn


def list_pages(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> list[dict]:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.user_token_enc:
        return []
    return [{"id": p["id"], "name": p.get("name", ""), "can_post": "CREATE_CONTENT" in (p.get("tasks") or ["CREATE_CONTENT"])}
            for p in _pages(Graph(http), decrypt(conn.user_token_enc))]


def choose_page(session: Session, user: User, client_id: int, page_id: str,
                http: httpx.Client | None = None) -> FacebookConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None or not conn.user_token_enc:
        raise BusinessError("NOT_LOGGED_IN", "Bấm Kết nối Facebook trước.")
    page = next((p for p in _pages(Graph(http), decrypt(conn.user_token_enc)) if p["id"] == str(page_id)), None)
    if page is None:
        raise BusinessError("NO_PAGE", "Không thấy Page này trong tài khoản Facebook vừa đăng nhập.")
    if page.get("tasks") and "CREATE_CONTENT" not in page["tasks"]:
        raise BusinessError("NO_PAGE_ROLE", "Tài khoản Facebook này không có quyền đăng bài trên Page. Cần vai trò "
                                            "quản trị hoặc biên tập viên của Page.")
    conn.page_id, conn.page_name = page["id"], str(page.get("name", ""))[:200]
    conn.page_token_enc = encrypt(page["access_token"])
    conn.connected_by, conn.connected_at, conn.error = user.full_name[:120], datetime.now(timezone.utc), ""
    audit.log(session, user.id, "facebook.page", client.id, page_id=conn.page_id, page=conn.page_name)
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is not None:
        conn.user_token_enc = conn.page_token_enc = ""
        conn.page_id = conn.page_name = ""
        conn.error = ""
        audit.log(session, user.id, "facebook.disconnect", client.id)
        session.commit()


# ---------- Đăng bài ----------

def message_of(item: ContentItem) -> str:
    return markdown.to_text(item.body or "")


def _event(item: ContentItem, actor: str, action: str, note: str = "") -> None:
    item.events.append(ContentEvent(actor=actor[:120], action=action, note=(note or "")[:2000]))


NO_IMAGE = ("Bài Facebook chưa có ảnh và máy không tìm được ảnh hợp (ảnh bài web dẫn tới, ảnh sản phẩm, ảnh Thư viện "
            "khớp tiêu đề). Thêm ảnh ở mục \"Ảnh đăng kèm\" rồi duyệt lại (anh Tuấn 22/11/2026: bài Facebook luôn kèm ảnh).")


def _norm_link(url: str) -> str:
    return (url or "").split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()


def _web_item_of(session: Session, item: ContentItem):
    """Bài / trang / sản phẩm trên web mà bài Facebook dẫn tới (theo link đích hoặc mã sản phẩm)."""
    from .models import WebItem
    if (item.product_ref or "").startswith("product:") and item.product_ref[8:].isdigit():
        w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "product",
                                                 WebItem.wp_id == int(item.product_ref[8:])))
        if w is not None:
            return w
    want = _norm_link(item.target_url)
    if not want:
        return None
    for w in session.scalars(select(WebItem).where(WebItem.client_id == item.client_id,
                                                   WebItem.link.ilike(f"%{want.rsplit('/', 1)[-1]}%"))).all():
        if _norm_link(w.link) == want:
            return w
    return None


def photo_source(session: Session, item: ContentItem) -> tuple[str, str] | None:
    """Ảnh sẽ đăng kèm khi bài Facebook chưa có ảnh đăng kèm (không tải gì, chỉ chọn):
    ("file", đường dẫn ảnh trên Z2) | ("url", link ảnh trên web khách); kèm câu nguồn ảnh. None = không tìm được ảnh.
    Thứ tự: ảnh Thư viện chèn trong bài / chọn làm ảnh đại diện → ảnh sản phẩm đã tải → ảnh chụp thật khớp tiêu đề
    → ảnh đại diện bài web dẫn tới
    → ảnh đại diện bài web cùng từ khóa → ảnh gốc Thư viện khớp tiêu đề (không lấy ảnh thành phẩm có chữ bài khác)."""
    from .inline_images import match_slot
    from .media_tagging import postable
    from .models import Keyword, MediaAsset

    def asset_ok(a) -> bool:
        return a is not None and a.client_id == item.client_id and a.status == "READY" and bool(a.file) \
            and a.kind in ("GOC", "ANH") and postable(a)
    refs = [aid for aid, _ in markdown.image_refs(item.body or "")]
    ref = item.featured_ref or ""
    if ref.startswith("thu-vien:") and ref[9:].isdigit():
        refs.insert(0, int(ref[9:]))
    for aid in refs:
        a = session.get(MediaAsset, aid)
        if asset_ok(a):
            return "file", a.file, f"ảnh Thư viện #{a.id} trong bài"
    photo = (item.product_data or {}).get("photo") if isinstance(item.product_data, dict) else None
    if photo:
        return "file", str(photo), "ảnh sản phẩm trên web"
    # Anh Tuấn 10/12/2026: ảnh vẽ "đúng kiểu AI" → ảnh chụp thật hợp tiêu đề đứng trước ảnh trên web (có thể là ảnh vẽ).
    from .inline_images import real_photo_for
    real = real_photo_for(session, item, item.title.split(":", 1)[-1] if item.title.lower().startswith("chia sẻ:")
                          else item.title)
    if asset_ok(real):
        return "file", real.file, f"ảnh chụp thật #{real.id} trong Thư viện"
    w = _web_item_of(session, item)
    if w is not None:
        for url in [w.featured_image, *(w.gallery or []), *(w.body_images or [])]:
            if url and str(url).startswith("https://"):
                return "url", str(url), f"ảnh trên web: {w.title[:80]}"
    if item.keyword_id:  # bài cùng từ khóa đã lên web: lấy ảnh đại diện bài web đó
        from .models import WebItem
        wp_ids = session.scalars(select(ContentItem.wp_post_id).where(
            ContentItem.client_id == item.client_id, ContentItem.channel == "WEB",
            ContentItem.keyword_id == item.keyword_id, ContentItem.wp_post_id.is_not(None),
            ContentItem.status.in_(("ON_WEB_DRAFT", "PUBLISHED"))).order_by(ContentItem.id.desc())).all()
        for wp_id in wp_ids:
            w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "post",
                                                     WebItem.wp_id == wp_id))
            if w is not None and (w.featured_image or "").startswith("https://"):
                return "url", w.featured_image, f"ảnh bài web cùng từ khóa: {w.title[:80]}"
    from .studio import raw_choices
    about = item.title.split(":", 1)[-1] if item.title.lower().startswith("chia sẻ:") else item.title
    if item.keyword_id:
        kw = session.get(Keyword, item.keyword_id)
        if kw is not None:
            about = f"{about} {kw.keyword}"
    # Chỉ ảnh chụp / ảnh gốc (GOC): ảnh thành phẩm (ANH) thường in chữ của bài khác, vd. "Nạp mực QUẬN 10" cho bài Quận 7.
    pool = [a for a in raw_choices(session, item.client_id, limit=400) if a.kind == "GOC"]
    a = match_slot(about, pool)
    if asset_ok(a):
        return "file", a.file, f"ảnh Thư viện #{a.id} khớp tiêu đề"
    return None


def has_photo(session: Session, item: ContentItem) -> bool:
    return bool(item.images) or photo_source(session, item) is not None


def require_photo(session: Session, item: ContentItem) -> None:
    """Gọi trước khi duyệt bài Facebook sẽ tự lên Page: chưa có ảnh nào thì chặn ngay, bài giữ nguyên bước cũ."""
    if item.channel == "FACEBOOK" and ready(connection(session, item.client_id)) and not has_photo(session, item):
        raise BusinessError("NO_IMAGE", NO_IMAGE)


def _fallback_photo(session: Session, item: ContentItem, http: httpx.Client | None) -> tuple[str, bytes, str]:
    """(tên file, dữ liệu ảnh, nguồn) cho bài chưa có ảnh đăng kèm; không tìm được thì chặn, không đăng chữ trơn."""
    from .images import path_of
    src = photo_source(session, item)
    if src is None:
        raise BusinessError("NO_IMAGE", NO_IMAGE)
    kind, ref, note = src
    if kind == "file":
        path = path_of(ref)
        try:
            with open(path, "rb") as f:
                return path.name, f.read(), note
        except OSError:
            raise BusinessError("NO_IMAGE", f"Không mở được {note} trên máy chủ. " + NO_IMAGE)
    from .content import wordpress_for
    return "web.jpg", wordpress_for(session, item.client_id, http).fetch_image(ref), note


def publish(session: Session, user: User, item_id: int, http: httpx.Client | None = None,
            at: datetime | None = None) -> ContentItem:
    """Bài Facebook đã duyệt lên Page: tải ảnh (ẩn) rồi đăng một bài kèm các ảnh. Bài chưa có ảnh đăng kèm thì máy lấy
    ảnh hợp (photo_source); không có ảnh nào thì chặn, không đăng chữ trơn (anh Tuấn 22/11/2026).
    `at`: hẹn giờ trên Facebook (Facebook tự đăng lúc đó, bài chuyển "chờ đăng" tới khi app thấy đã lên)."""
    from .content import get_item
    from .images import path_of
    from . import permissions
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")  # Chủ, hoặc Người duyệt với bài rủi ro thấp
    if item.channel != "FACEBOOK":
        raise BusinessError("NOT_FACEBOOK", "Chỉ bài kênh Facebook mới đăng lên Page.")
    if item.status != "APPROVED":
        raise BusinessError("BAD_STEP", "Bài phải ở bước Đã duyệt mới đăng lên Facebook.")
    conn = connection(session, item.client_id)
    if not ready(conn):
        raise BusinessError("NO_FACEBOOK", "Khách chưa nối Facebook Page. Vào tab Facebook để kết nối, hoặc chép bài đăng tay.")
    if not message_of(item):
        raise BusinessError("EMPTY", "Bài chưa có nội dung.")
    bundle = bundles.require_unchanged(session, item, user.full_name)
    key = f"publish:bundle:{bundle.id}:FACEBOOK"
    if bundles.start(session, item.client_id, key, "PUBLISH_FACEBOOK") is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã lên Facebook theo đúng bản đã duyệt rồi, không đăng lần hai.")
    item = get_item(session, user, item_id)
    conn = connection(session, item.client_id)
    g = Graph(http)
    token = decrypt(conn.page_token_enc)
    try:
        files = []
        for img in list(item.images)[:MAX_PHOTOS]:
            path = path_of(img.file)
            with open(path, "rb") as f:
                files.append((path.name, f.read()))
        extra = ""
        if not files:  # bài chưa có ảnh đăng kèm: máy lấy ảnh hợp, không có thì chặn (không đăng chữ trơn)
            name, raw, extra = _fallback_photo(session, item, http)
            files.append((name, raw))
        media = []
        for name, raw in files:
            up = g.post(f"{conn.page_id}/photos", {"published": "false", "access_token": token},
                        files={"source": (name, raw, "image/jpeg")})
            media.append(up["id"])
        data = {"message": message_of(item), "access_token": token}
        if at is not None:
            data.update(published="false", scheduled_publish_time=str(int(at.timestamp())))
        for i, mid in enumerate(media):
            data[f"attached_media[{i}]"] = f'{{"media_fbid":"{mid}"}}'
        post_id = str(g.post(f"{conn.page_id}/feed", data).get("id", ""))
        if not post_id:
            raise BusinessError("FB_NO_ID", "Facebook không trả mã bài vừa đăng. Mở Page kiểm tra trước khi bấm lại.")
    except BusinessError as e:
        session.rollback()
        item = get_item(session, user, item_id)
        _event(item, user.full_name, PUBLISH_FAILED, e.message)
        if is_token_error(e):
            connection(session, item.client_id).error = e.message
        bundles.fail(session, key, e.message)
        session.commit()
        raise
    try:  # link bài: lấy không được thì dựng link theo mã (vẫn mở được)
        link = str(g.get(post_id, {"fields": "permalink_url", "access_token": token}).get("permalink_url") or "")
    except BusinessError:
        link = ""
    link = link or f"https://www.facebook.com/{post_id}"
    if extra:
        _event(item, user.full_name, "Bài chưa có ảnh đăng kèm: máy tự lấy ảnh đăng cùng", extra)
    if at is None:
        item.status = "PUBLISHED"
        _event(item, user.full_name, "Đăng lên Facebook", link)
    else:
        item.status = "ON_WEB_DRAFT"
        _event(item, user.full_name, f"Hẹn Facebook tự đăng lúc {at.astimezone(VN):%H:%M %d/%m/%Y}", link)
    publications.for_content(session, item, "DA_DANG" if at is None else "LEN_LICH", user.full_name, link, level=1,
                             ext_id=post_id, bundle_hash=bundle.hash)
    bundles.finish(session, key, {"post_id": post_id, "link": link[:500], "photos": len(media)})
    audit.log(session, user.id, "content.push_facebook", item.client_id, content_id=item.id, post_id=post_id)
    session.commit()
    return item


def needs_repost(session: Session, item: ContentItem) -> bool:
    """Bài Facebook đã lên Page (hoặc đã hẹn) mà bài không có ảnh đăng kèm: có thể đã lên chữ trơn (trước 22/11/2026)."""
    if item.channel != "FACEBOOK" or item.status not in ("PUBLISHED", "ON_WEB_DRAFT") or item.images:
        return False
    return session.scalar(select(Publication.id).where(
        Publication.content_id == item.id, Publication.channel == "FACEBOOK", Publication.level == 1,
        Publication.status.in_(("DA_DANG", "LEN_LICH")), Publication.ext_id != "").limit(1)) is not None


# Ghi chú việc Codex vẽ (cũng là dấu nhận biết): vẽ xong thì app tự duyệt + hẹn đăng lại bài Facebook.
REDRAW_NOTE = "Ảnh cho bài Facebook đăng lại: minh họa đúng nội dung tiêu đề, khu vực ghi trên ảnh phải đúng như tiêu đề."


def repost_with_photo(session: Session, user: User, item_id: int, planned_date=None, draw: bool = False,
                      http: httpx.Client | None = None, now: datetime | None = None) -> ContentItem:
    """Bài đã lên Page chữ trơn: xóa bài cũ trên Page rồi đăng lại kèm ảnh. Chỉ Chủ bấm.
    - Có ảnh hợp (photo_source) và không ép vẽ: đăng lại ngay / hẹn giờ kèm ảnh đó.
    - `draw=True` hoặc không tìm được ảnh: bài về Nháp, nhờ Codex vẽ ảnh Vuông theo tiêu đề; vẽ xong app tự duyệt và
      hẹn đăng (anh Tuấn 22/11/2026: "ảnh không hợp thì kêu Codex tạo ảnh").
    `planned_date`: ngày đăng lại (giờ đăng Facebook ngày đó); bỏ trống = giữ ngày cũ, ngày đã qua thì đăng ngay."""
    from .content import get_item
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đăng lại bài trên Facebook Page.", status=403)
    item = get_item(session, user, item_id)
    if not needs_repost(session, item):
        raise BusinessError("BAD_STEP", "Chỉ bài Facebook đã lên Page (hoặc đã hẹn) mà chưa có ảnh mới đăng lại kèm ảnh.")
    conn = connection(session, item.client_id)
    if not ready(conn):
        raise BusinessError("NO_FACEBOOK", "Facebook Page đang mất kết nối. Nối lại rồi bấm lại.")
    src = None if draw else photo_source(session, item)
    job = None
    if src is None:  # nhờ Codex vẽ: kiểm chữ trên ảnh trước khi xóa bài cũ
        from .image_jobs import _validate
        from .images import TEMPLATES
        from .models import ImageJob
        was, item.status = item.status, "DRAFT"   # _validate chỉ nhận bài đang nháp; bài sẽ về Nháp ngay dưới
        try:
            sizes, headline, subline, tag = _validate(item, "MEO", ["VUONG"], item.title, "", TEMPLATES["MEO"][3])
        except BusinessError as e:
            item.status = was
            raise BusinessError("NO_IMAGE", f"Không nhờ Codex vẽ được ({e.message}). " + NO_IMAGE)
        item.status = was
        job = ImageJob(template="MEO", sizes=sizes, headline=headline, subline=subline, tag=tag, show_phone=True,
                       note=REDRAW_NOTE, status="QUEUED", changed_at=func.now(), created_by=user.full_name[:120])
    g, token = Graph(http), decrypt(conn.page_token_enc)
    pubs = list(session.scalars(select(Publication).where(
        Publication.content_id == item.id, Publication.channel == "FACEBOOK", Publication.level == 1,
        Publication.status.in_(("DA_DANG", "LEN_LICH")))))
    for p in pubs:
        if p.ext_id:
            try:
                g._do("DELETE", p.ext_id, params={"access_token": token})
            except BusinessError as e:
                if "does not exist" not in e.message and "mã 100" not in e.message:
                    raise
        p.status = "DA_GO"
    if planned_date is not None:
        item.planned_date = planned_date
    elif item.planned_date is not None and item.planned_date < _today(now):
        item.planned_date = None  # ngày cũ đã qua: đăng ngay
    if job is not None:
        item.status = "DRAFT"
        item.image_jobs.append(job)
        _event(item, user.full_name, "Xóa bài chữ trơn trên Facebook Page, nhờ Codex vẽ ảnh rồi tự đăng lại",
               "Vẽ xong app tự duyệt và hẹn đăng" + (f" ngày {item.planned_date:%d/%m}" if item.planned_date else ""))
        session.commit()
        return item
    item.status = "APPROVED"
    _event(item, user.full_name, "Xóa bài chữ trơn trên Facebook Page để đăng lại kèm ảnh", src[2])
    bundles.approve(session, item, f"{user.full_name} (đăng lại kèm ảnh)")
    session.commit()
    item = get_item(session, user, item_id)
    return after_approve(session, user, item, http=http, now=now)


def after_redraw(session: Session, item: ContentItem) -> None:
    """Codex vẽ xong ảnh cho bài đang chờ đăng lại Facebook: Chủ (tài khoản Chủ) duyệt + hẹn đăng như đã bấm.
    Lỗi thì để bài ở Nháp, ghi lịch sử cho anh duyệt tay."""
    from .content import approve_and_publish
    owner = _owner_user(session)
    if owner is None or item.client.package != "NOI_BO":
        return
    try:
        approve_and_publish(session, owner, item.id)
    except BusinessError as e:
        session.rollback()
        item = session.get(ContentItem, item.id)
        _event(item, "Tự động", "Vẽ ảnh xong nhưng chưa tự đăng lại Facebook được", e.message)
        session.commit()


def _today(now: datetime | None):
    return (now or datetime.now(timezone.utc)).astimezone(VN).date()


# ---------- Tự đăng bài đã duyệt (anh chọn 17/11: duyệt xong không phải bấm thêm) ----------

def parse_time(raw: str) -> tuple[int, int] | None:
    """"19:30" → (19, 30). Chỉ nhận 05:00–23:30 (đêm khuya đăng ít người xem, dễ bấm nhầm)."""
    h, sep, m = raw.strip().partition(":")
    if not sep or not h.isdigit() or not m.isdigit() or len(m) != 2:
        return None
    hm = (int(h), int(m))
    return hm if (5, 0) <= hm <= (23, 30) and hm[1] < 60 else None


def post_time(client) -> tuple[int, int]:
    """Giờ đăng bài Facebook của khách (anh chọn ở trang Đội AI), mặc định 19:30."""
    return parse_time(str((getattr(client, "team_quota", None) or {}).get("fb_time", ""))) or POST_TIME


def post_time_text(client) -> str:
    return "%02d:%02d" % post_time(client)


def when(item: ContentItem, now: datetime | None = None) -> datetime | None:
    """Lúc đăng của bài đã duyệt: None = đăng ngay (ngày đăng đã tới và đã qua giờ đăng, hoặc không có ngày)."""
    now = now or datetime.now(timezone.utc)
    if item.planned_date is None:
        return None
    at = datetime(item.planned_date.year, item.planned_date.month, item.planned_date.day, *post_time(item.client),
                  tzinfo=VN)
    return at if at - now >= SCHEDULE_MIN else None


def describe(item: ContentItem) -> str:
    at = when(item)
    return f"tự lên Facebook lúc {at.astimezone(VN):%H:%M ngày %d/%m}" if at else "lên Facebook ngay"


def after_approve(session: Session, user: User, item: ContentItem, http: httpx.Client | None = None,
                  now: datetime | None = None) -> ContentItem:
    """Gọi ngay sau khi người duyệt bấm duyệt bài Facebook: Page đã nối thì đăng ngay hoặc hẹn giờ đăng (mặc định 19:30) ngày đăng.
    Ngày đăng quá xa (Facebook không nhận hẹn) thì để Đã duyệt, lượt mỗi giờ hẹn sau."""
    if item.channel != "FACEBOOK" or item.status != "APPROVED" or not ready(connection(session, item.client_id)):
        return item
    at = when(item, now)
    if at is not None and at - (now or datetime.now(timezone.utc)) > timedelta(days=SCHEDULE_MAX_DAYS):
        return item
    return publish(session, user, item.id, http=http, at=at)


def _owner_user(session: Session) -> User | None:
    return session.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id).limit(1))


def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """Lượt mỗi giờ: (1) bài Facebook đã duyệt, ngày đăng từ hôm nay trở đi, chưa lên → hẹn/đăng (bài duyệt lúc
    chưa nối Page, hoặc ngày đăng còn xa); (2) bài đã hẹn mà Facebook đã đăng → chuyển Đã đăng."""
    from .web_publish import today_vn
    now = now or datetime.now(timezone.utc)
    owner = _owner_user(session)
    done = {"hen": 0, "da_len": 0}
    if owner is None:
        return done
    ids = session.scalars(select(ContentItem.id).where(
        ContentItem.channel == "FACEBOOK", ContentItem.status == "APPROVED",
        ContentItem.planned_date >= today_vn(),
        ContentItem.planned_date <= today_vn() + timedelta(days=SCHEDULE_MAX_DAYS))).all()
    for cid in ids:
        item = session.get(ContentItem, cid)
        if not ready(connection(session, item.client_id)) or not has_photo(session, item):
            continue  # chưa có ảnh: chờ thêm ảnh (thẻ Điều hành ghi "chưa có ảnh"), không ghi lỗi mỗi giờ
        try:
            after_approve(session, owner, item, http=http, now=now)
            done["hen"] += 1
        except BusinessError:
            session.rollback()  # lỗi đã ghi vào lịch sử bài; bài sửa sau duyệt thì chờ duyệt lại
    g = Graph(http)
    pubs = session.scalars(select(Publication).where(Publication.channel == "FACEBOOK", Publication.level == 1,
                                                     Publication.status == "LEN_LICH", Publication.ext_id != "")).all()
    for p in pubs:
        conn = connection(session, p.client_id)
        if not ready(conn):
            continue
        try:
            data = g.get(p.ext_id, {"fields": "is_published,permalink_url", "access_token": decrypt(conn.page_token_enc)})
        except BusinessError:
            continue
        if not data.get("is_published"):
            continue
        p.status = "DA_DANG"
        p.url = str(data.get("permalink_url") or p.url)[:500]
        item = session.get(ContentItem, p.content_id) if p.content_id else None
        if item is not None and item.status == "ON_WEB_DRAFT":
            item.status = "PUBLISHED"
            _event(item, "Facebook", "Đã đăng trên Facebook (theo giờ hẹn)", p.url)
        done["da_len"] += 1
    session.commit()
    return done


# ---------- Số liệu ----------

def _metrics(g: Graph, post_id: str, token: str) -> dict:
    data = g.get(post_id, {"access_token": token, "fields": "shares,reactions.summary(total_count).limit(0),"
                                                            "comments.summary(total_count).limit(0)"})
    out = {"reactions": int(((data.get("reactions") or {}).get("summary") or {}).get("total_count") or 0),
           "comments": int(((data.get("comments") or {}).get("summary") or {}).get("total_count") or 0),
           "shares": int((data.get("shares") or {}).get("count") or 0)}
    # Số tiếp cận / bấm: Meta hay đổi tên chỉ số, đọc được cái nào ghi cái đó, lỗi thì bỏ qua.
    for name, metric in (("reach", "post_impressions_unique"), ("clicks", "post_clicks")):
        try:
            rows = g.get(f"{post_id}/insights", {"metric": metric, "access_token": token}).get("data") or []
            vals = (rows[0].get("values") or [{}]) if rows else [{}]
            if isinstance(vals[-1].get("value"), (int, float)):
                out[name] = int(vals[-1]["value"])
        except BusinessError as e:
            if is_token_error(e):
                raise
    return out


def refresh_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    """Đọc lại số tương tác các bài app đăng lên Facebook trong 30 ngày, mỗi bài tối đa ~1 lần/ngày.
    Gọi từ lượt đồng bộ mỗi giờ của n8n. Trả về số bài đã đọc."""
    now = now or datetime.now(timezone.utc)
    rows = session.scalars(select(Publication).where(
        Publication.channel == "FACEBOOK", Publication.level == 1, Publication.ext_id != "",
        Publication.status == "DA_DANG", Publication.at >= now - timedelta(days=METRICS_DAYS),
        (Publication.metrics_at.is_(None)) | (Publication.metrics_at < now - METRICS_EVERY))
        .order_by(Publication.id).limit(50)).all()
    g, done, broken = Graph(http), 0, set()
    for p in rows:
        if p.client_id in broken:
            continue
        conn = connection(session, p.client_id)
        if not ready(conn):
            continue
        try:
            p.metrics = _metrics(g, p.ext_id, decrypt(conn.page_token_enc))
        except BusinessError as e:
            if is_token_error(e):
                conn.error = e.message
                broken.add(p.client_id)
            p.metrics_at = now  # bài bị xóa trên Facebook... không thử lại liên tục
            continue
        p.metrics_at = now
        done += 1
    session.commit()
    return done


def recent(session: Session, client_id: int, limit: int | None = 20) -> list[Publication]:
    return list(session.scalars(select(Publication).where(Publication.client_id == client_id,
                                                          Publication.channel == "FACEBOOK")
                                .order_by(Publication.id.desc()).limit(limit)))
