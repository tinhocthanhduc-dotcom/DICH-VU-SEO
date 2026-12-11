"""Sàn TMĐT chỉ đọc: Shopee + TikTok Shop (T6 lộ trình kênh, làm sớm 11/12/2026).

Mục đích duy nhất: biết đơn nào đến từ sàn (nguồn SHOPEE / TIKTOK) để báo cáo quy thuộc đủ kênh, và so giá / tồn
trên sàn với app quản lý. App KHÔNG ghi gì lên sàn: không sửa giá, không đăng sản phẩm, không trả lời tin nhắn.

Hai đường vào, cùng ghi vào bảng erp_orders (source_system SHOPEE / TIKTOK, kind DON, quy thuộc mức C "chỉ biết kênh"):
1. Tải file đơn xuất từ Kênh Người Bán Shopee / TikTok Seller Center (dùng ngay, không cần sàn duyệt).
2. API mỗi giờ (đi nhờ lượt n8n /n8n/dong-bo-erp), khi sàn đã duyệt app "nhà bán tự làm" của khách:
   - Shopee Open Platform v2, app loại Seller In-house System. Mã đăng nhập sống 4 giờ, tự làm mới; ủy quyền 365 ngày.
   - TikTok Shop Partner Center, API 202309, app Custom / Seller in-house. Mã sống ~7 ngày, tự làm mới.

Không đếm đôi: đơn sàn mang "mã đơn sàn" trong web_order_ref. Nếu app quản lý (hoặc nhập tay) đã có đơn mang đúng mã đó
thì đơn ERP thắng: bản sao từ sàn bị bỏ (xem orders.drop_market_twin).
Không lưu tên / SĐT / địa chỉ người mua: chỉ băm mã người mua để biết khách mua lại.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import re
import secrets
import time as _time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, orders
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .models import (MARKETPLACES, ErpOrder, MarketplaceConnection, MarketplaceProduct, Product, User)

VN = timezone(timedelta(hours=7))
SYSTEMS = orders.MARKET_SYSTEMS          # ("SHOPEE", "TIKTOK"): source_system của đơn sàn
PREFIX = {"SHOPEE": "SP-", "TIKTOK": "TT-"}
FIRST_DAYS = 30                          # lần đầu nối: đọc lại 30 ngày
OVERLAP = timedelta(minutes=10)          # đọc lùi 10 phút để không sót đơn đổi trạng thái sát mốc
SHOPEE_WINDOW = timedelta(days=15)       # Shopee chỉ cho hỏi tối đa 15 ngày mỗi lần
PRODUCTS_EVERY = timedelta(hours=20)     # sản phẩm đọc ~1 lần/ngày
MAX_PAGES = 40
SHOPEE_HOST = "https://partner.shopeemobile.com"
TIKTOK_AUTH = "https://auth.tiktok-shops.com"
TIKTOK_API = "https://open-api.tiktokglobalshop.com"
TIKTOK_AUTHORIZE = "https://services.tiktokshop.com/open/authorize"
UNPAID = {"SHOPEE": ("UNPAID",), "TIKTOK": ("UNPAID", "ON_HOLD")}
CANCELLED = {"SHOPEE": ("CANCELLED", "IN_CANCEL"), "TIKTOK": ("CANCELLED",)}
RETURNED = {"SHOPEE": ("TO_RETURN",), "TIKTOK": ()}


# ---------- Mã hóa ----------

def _fernet() -> Fernet:
    key = hashlib.sha256(("marketplace:" + get_settings().secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode() if secret else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise BusinessError("BAD_SECRET", "Không đọc được khóa sàn đã lưu (khóa máy chủ đã đổi). Nhập lại Secret rồi "
                                          "bấm Kết nối lại.", status=400)


# ---------- Kết nối ----------

def _channel(ch: str) -> str:
    ch = (ch or "").upper()
    if ch not in MARKETPLACES:
        raise BusinessError("NOT_FOUND", "Không có sàn này.", status=404)
    return ch


def redirect_uri(channel: str) -> str:
    return get_settings().public_url.rstrip("/") + f"/ket-noi/{channel.lower()}/callback"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def connection(session: Session, client_id: int, channel: str) -> MarketplaceConnection | None:
    return session.get(MarketplaceConnection, (client_id, channel))


def ready(conn: MarketplaceConnection | None) -> bool:
    return bool(conn and conn.shop_id and conn.access_token_enc)


def save_app(session: Session, user: User, client_id: int, channel: str, app_id: str, app_secret: str,
             service_id: str = "") -> MarketplaceConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    channel = _channel(channel)
    app_id, secret, service_id = (app_id or "").strip(), (app_secret or "").strip(), (service_id or "").strip()
    if channel == "SHOPEE" and not (app_id.isdigit() and 4 <= len(app_id) <= 20):
        raise BusinessError("BAD_APP_ID", "Partner ID của Shopee là dãy số (Open Platform → App Management → App List → "
                                          "bấm vào app, dòng Live Partner ID).", status=400)
    if channel == "TIKTOK":
        if not re.fullmatch(r"[A-Za-z0-9]{6,40}", app_id):
            raise BusinessError("BAD_APP_ID", "App key của TikTok Shop là dãy chữ + số (Partner Center → App & Service → "
                                              "bấm vào app → ô App key).", status=400)
        if service_id and not service_id.isdigit():
            raise BusinessError("BAD_APP_ID", "Service ID là dãy số ghi ngay dưới tên app trong Partner Center.", status=400)
    if secret and (len(secret) < 16 or not re.fullmatch(r"[A-Za-z0-9_\-]+", secret)):
        raise BusinessError("BAD_SECRET", "Secret / Partner Key là dãy chữ + số dài, chép nguyên không có dấu cách.",
                            status=400)
    conn = connection(session, client.id, channel)
    if conn is None:
        if not secret:
            raise BusinessError("SECRET_REQUIRED", "Cần dán Secret / Partner Key.", status=400)
        conn = MarketplaceConnection(client_id=client.id, channel=channel, app_id=app_id)
        session.add(conn)
    elif conn.app_id != app_id:   # đổi app: mã cũ thuộc app cũ, bỏ hết
        _forget(conn)
    conn.app_id = app_id
    if channel == "TIKTOK":
        conn.service_id = service_id or conn.service_id
    if secret:
        conn.app_secret_enc = encrypt(secret)
    audit.log(session, user.id, "san.app", client.id, kenh=channel, app_id=app_id)
    session.commit()
    return conn


def _forget(conn: MarketplaceConnection) -> None:
    conn.access_token_enc = conn.refresh_token_enc = ""
    conn.shop_id = conn.shop_name = conn.shop_cipher = ""
    conn.access_expires_at = conn.refresh_expires_at = None


def login_url(session: Session, user: User, client_id: int, channel: str) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    channel = _channel(channel)
    conn = connection(session, client.id, channel)
    if conn is None or not conn.app_secret_enc:
        raise BusinessError("NO_APP", "Nhập mã app và Secret trước.", status=400)
    conn.oauth_state = f"{client.id}.{secrets.token_urlsafe(24)}"
    session.commit()
    if channel == "SHOPEE":
        path, ts = "/api/v2/shop/auth_partner", int(_time.time())
        sign = _shopee_sign(conn.app_id, decrypt(conn.app_secret_enc), path, ts)
        back = redirect_uri(channel) + "?state=" + quote(conn.oauth_state)
        return f"{SHOPEE_HOST}{path}?" + urlencode({"partner_id": conn.app_id, "timestamp": ts, "sign": sign,
                                                     "redirect": back})
    if not conn.service_id:
        raise BusinessError("NO_SERVICE_ID", "Nhập Service ID của app TikTok Shop (số ghi dưới tên app) rồi bấm Lưu.",
                            status=400)
    return f"{TIKTOK_AUTHORIZE}?" + urlencode({"service_id": conn.service_id, "state": conn.oauth_state})


def finish_login(session: Session, user: User, channel: str, state: str, code: str, shop_id: str = "",
                 http: httpx.Client | None = None) -> MarketplaceConnection:
    channel = _channel(channel)
    name = MARKETPLACES[channel]
    cid = (state or "").split(".", 1)[0]
    if not cid.isdigit():
        raise BusinessError("BAD_STATE", f"Link trả về từ {name} không hợp lệ. Bấm Kết nối lại.", status=400)
    client = get_client(session, user, int(cid))
    _owner(user)
    conn = connection(session, client.id, channel)
    if conn is None or not conn.oauth_state or not secrets.compare_digest(conn.oauth_state, state):
        raise BusinessError("BAD_STATE", f"Link trả về từ {name} đã cũ hoặc không khớp. Bấm Kết nối lại.", status=400)
    conn.oauth_state = ""
    if not code:
        session.commit()
        raise BusinessError("DENIED", f"{name} chưa cấp quyền (anh bấm Hủy?). Bấm Kết nối lại và chọn Đồng ý / "
                                      "Authorize.", status=400)
    api = Api(conn, http)
    if channel == "SHOPEE":
        if not str(shop_id).isdigit():
            raise BusinessError("NO_SHOP", "Shopee không trả mã shop. Khi ủy quyền, đăng nhập bằng tài khoản shop "
                                           "(không phải tài khoản chính nhiều shop) rồi thử lại.", status=400)
        api.shopee_token(code=code, shop_id=str(shop_id))
        info = api.shopee("GET", "/api/v2/shop/get_shop_info", {})
        conn.shop_name = str(info.get("shop_name") or "")[:200]
        if info.get("expire_time"):
            conn.refresh_expires_at = datetime.fromtimestamp(int(info["expire_time"]), timezone.utc)
    else:
        api.tiktok_token(code=code)
        shops = api.tiktok("GET", "/authorization/202309/shops", {}, shop=False).get("shops") or []
        if not shops:
            raise BusinessError("NO_SHOP", "TikTok Shop không trả shop nào cho app này. Kiểm app đã bật quyền "
                                           "Shop Authorized Information chưa, rồi Kết nối lại.", status=400)
        s = shops[0]
        conn.shop_id, conn.shop_name = str(s.get("id") or "")[:40], str(s.get("name") or "")[:200]
        conn.shop_cipher = str(s.get("cipher") or "")[:200]
    conn.connected_by, conn.connected_at, conn.error = user.full_name[:120], datetime.now(timezone.utc), ""
    audit.log(session, user.id, "san.ket_noi", client.id, kenh=channel, shop=conn.shop_name)
    session.commit()
    return conn


def disconnect(session: Session, user: User, client_id: int, channel: str) -> None:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id, _channel(channel))
    if conn is not None:
        _forget(conn)
        conn.error = ""
        audit.log(session, user.id, "san.ngat", client.id, kenh=conn.channel)
        session.commit()


# ---------- Gọi API sàn ----------

def _shopee_sign(partner_id: str, key: str, path: str, ts: int, token: str = "", shop_id: str = "") -> str:
    base = f"{partner_id}{path}{ts}{token}{shop_id}"
    return hmac.new(key.encode(), base.encode(), hashlib.sha256).hexdigest()


def tiktok_sign(secret: str, path: str, params: dict, body: str = "") -> str:
    keys = sorted(k for k in params if k not in ("sign", "access_token"))
    raw = secret + path + "".join(f"{k}{params[k]}" for k in keys) + body + secret
    return hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()


TOKEN_WORDS = ("invalid_access_token", "invalid_acceess_token", "error_auth", "invalid_refresh_token", "access token",
               "105002", "36004004", "36004005")


class Api:
    """Gọi API sàn bằng kết nối đã lưu. Chỉ đọc (GET / tìm kiếm); không có hàm nào ghi lên sàn."""

    def __init__(self, conn: MarketplaceConnection, http: httpx.Client | None = None):
        self.conn = conn
        self.http = http or httpx.Client(timeout=httpx.Timeout(40.0, connect=15.0))
        self.name = MARKETPLACES[conn.channel]

    def _send(self, method: str, url: str, **kw) -> dict:
        try:
            r = self.http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise BusinessError("SAN_TIMEOUT", f"{self.name} không trả lời kịp. Thử lại sau ít phút.", status=400)
        except httpx.HTTPError as e:
            raise BusinessError("SAN_NETWORK", f"Không kết nối được tới {self.name} ({type(e).__name__}).", status=400)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if r.status_code >= 500:
            raise BusinessError("SAN_ERROR", f"{self.name} đang lỗi (mã {r.status_code}). Thử lại sau.", status=400)
        return data

    def _fail(self, code, msg) -> BusinessError:
        detail = f"{code}: {str(msg)[:200]}"
        if any(w in detail.lower() for w in TOKEN_WORDS):
            return BusinessError("SAN_TOKEN", f"{self.name} không nhận mã đăng nhập nữa (hết hạn ủy quyền hoặc shop gỡ "
                                              f"app). Vào trang Sàn TMĐT bấm Kết nối lại. (Chi tiết {detail})",
                                 status=400)
        if "permission" in detail.lower() or "scope" in detail.lower() or "no_permission" in detail.lower():
            return BusinessError("SAN_SCOPE", f"App trên {self.name} chưa được cấp quyền đọc này (đơn / sản phẩm). "
                                              f"Vào trang nhà phát triển bật quyền rồi Kết nối lại. (Chi tiết {detail})",
                                 status=400)
        return BusinessError("SAN_ERROR", f"{self.name} từ chối yêu cầu. (Chi tiết {detail})", status=400)

    # Shopee
    def _shopee_auth_call(self, path: str, body: dict) -> dict:
        ts, pid = int(_time.time()), self.conn.app_id
        sign = _shopee_sign(pid, decrypt(self.conn.app_secret_enc), path, ts)
        data = self._send("POST", f"{SHOPEE_HOST}{path}", params={"partner_id": pid, "timestamp": ts, "sign": sign},
                          json={**body, "partner_id": int(pid)})
        if data.get("error"):
            raise self._fail(data.get("error"), data.get("message"))
        if not data.get("access_token"):
            raise BusinessError("SAN_NO_TOKEN", "Shopee không trả mã đăng nhập. Bấm Kết nối lại.", status=400)
        self.conn.access_token_enc = encrypt(data["access_token"])
        self.conn.refresh_token_enc = encrypt(data.get("refresh_token", ""))
        self.conn.access_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expire_in") or 14400))
        return data

    def shopee_token(self, code: str, shop_id: str) -> None:
        self._shopee_auth_call("/api/v2/auth/token/get", {"code": code, "shop_id": int(shop_id)})
        self.conn.shop_id = shop_id

    def shopee_refresh(self) -> None:
        self._shopee_auth_call("/api/v2/auth/access_token/get",
                               {"refresh_token": decrypt(self.conn.refresh_token_enc), "shop_id": int(self.conn.shop_id)})

    def shopee(self, method: str, path: str, params: dict) -> dict:
        ts, pid, token = int(_time.time()), self.conn.app_id, decrypt(self.conn.access_token_enc)
        sign = _shopee_sign(pid, decrypt(self.conn.app_secret_enc), path, ts, token, self.conn.shop_id)
        q = {"partner_id": pid, "timestamp": ts, "sign": sign, "access_token": token, "shop_id": self.conn.shop_id,
             **params}
        data = self._send(method, f"{SHOPEE_HOST}{path}", params=q)
        if data.get("error"):
            raise self._fail(data.get("error"), data.get("message"))
        # đa số trả trong "response"; shop/get_shop_info trả thẳng ở ngoài
        return data["response"] if isinstance(data.get("response"), dict) else data

    # TikTok Shop
    def _tiktok_token_call(self, path: str, params: dict) -> None:
        data = self._send("GET", f"{TIKTOK_AUTH}{path}", params={"app_key": self.conn.app_id,
                                                                  "app_secret": decrypt(self.conn.app_secret_enc),
                                                                  **params})
        if data.get("code") not in (0, None):
            raise self._fail(data.get("code"), data.get("message"))
        d = data.get("data") or {}
        if not d.get("access_token"):
            raise BusinessError("SAN_NO_TOKEN", "TikTok Shop không trả mã đăng nhập. Bấm Kết nối lại.", status=400)
        self.conn.access_token_enc = encrypt(d["access_token"])
        self.conn.refresh_token_enc = encrypt(d.get("refresh_token", ""))
        for col, key in (("access_expires_at", "access_token_expire_in"), ("refresh_expires_at", "refresh_token_expire_in")):
            if d.get(key):
                setattr(self.conn, col, datetime.fromtimestamp(int(d[key]), timezone.utc))

    def tiktok_token(self, code: str) -> None:
        self._tiktok_token_call("/api/v2/token/get", {"auth_code": code, "grant_type": "authorized_code"})

    def tiktok_refresh(self) -> None:
        self._tiktok_token_call("/api/v2/token/refresh", {"refresh_token": decrypt(self.conn.refresh_token_enc),
                                                          "grant_type": "refresh_token"})

    def tiktok(self, method: str, path: str, params: dict, body: dict | None = None, shop: bool = True) -> dict:
        import json
        q = {"app_key": self.conn.app_id, "timestamp": int(_time.time()), **params}
        if shop:
            q["shop_cipher"] = self.conn.shop_cipher
        raw = json.dumps(body, separators=(",", ":")) if body is not None else ""
        q["sign"] = tiktok_sign(decrypt(self.conn.app_secret_enc), path, q, raw)
        headers = {"x-tts-access-token": decrypt(self.conn.access_token_enc), "content-type": "application/json"}
        data = self._send(method, f"{TIKTOK_API}{path}", params=q, headers=headers,
                          content=raw.encode() if raw else None)
        if data.get("code") not in (0, None):
            raise self._fail(data.get("code"), data.get("message"))
        return data.get("data") or {}

    def refresh_if_needed(self, now: datetime) -> bool:
        exp = self.conn.access_expires_at
        if exp is not None and exp - now > timedelta(minutes=30):
            return False
        (self.shopee_refresh if self.conn.channel == "SHOPEE" else self.tiktok_refresh)()
        return True


# ---------- Ghi đơn sàn ----------

def _to_int(v) -> int:
    if v is None or v == "":
        return 0
    if isinstance(v, (int, float)):
        return int(round(v))
    s = str(v).strip()
    if re.fullmatch(r"\d+\.\d{1,2}", s):        # "125000.00" (số thập phân kiểu máy)
        return int(round(float(s)))
    digits = re.sub(r"[^\d]", "", s)            # "1.250.000", "₫1,250,000"
    return int(digits) if digits else 0


def _status(channel: str, raw: str) -> str:
    st = (raw or "").upper()
    if st in CANCELLED[channel]:
        return "HUY"
    if st in UNPAID[channel]:
        return "CHUA_CHOT"
    if st in RETURNED[channel]:
        return "HOAN"
    return "XAC_NHAN"


def upsert_order(session: Session, client_id: int, channel: str, order_id: str, status: str, day: date, net: int,
                 buyer: str = "", lines: list | None = None, by: str = "") -> str:
    """Ghi một đơn sàn. Trả "moi" / "cap_nhat" / "erp" (app quản lý đã có đơn mang mã này, không đếm đôi) / "bo"."""
    ref = re.sub(r"\s+", "", str(order_id or "")).upper()[:40]
    if not re.fullmatch(r"[A-Z0-9]{6,36}", ref):
        return "bo"
    norm_ref = func.upper(func.replace(ErpOrder.web_order_ref, " ", ""))
    twin = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client_id, norm_ref == ref,
                                                 ErpOrder.source_system.not_in(SYSTEMS)).limit(1))
    if twin is not None:
        return "erp"
    ext = PREFIX[channel] + ref
    o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client_id, ErpOrder.ext_id == ext))
    if o is not None and o.source_system not in SYSTEMS:
        return "erp"
    res = "cap_nhat" if o is not None else "moi"
    if o is None:
        o = ErpOrder(client_id=client_id, ext_id=ext)
        session.add(o)
    net = max(int(net or 0), 0)
    o.kind, o.status, o.order_date = "DON", status, day
    o.net_revenue, o.refunded = net, net if status == "HOAN" else 0
    o.source, o.web_order_ref, o.source_system = channel, ref, channel
    o.campaign_code, o.lead_code, o.replaces_quote = o.campaign_code or "", o.lead_code or "", ""
    if buyer:
        o.customer_hash = orders.customer_hash(client_id, f"{channel}:{buyer}")
    if lines is not None:
        o.lines = lines[:100]
    o.by, o.updated_at = by[:120], datetime.now(timezone.utc)
    session.flush()
    orders.attribute(session, o)
    return res


# ---------- Đọc đơn qua API ----------

def _vn_day(ts) -> date:
    return datetime.fromtimestamp(int(ts or 0), timezone.utc).astimezone(VN).date()


def _shopee_orders(api: Api, frm: datetime, to: datetime) -> list[dict]:
    sns: list[str] = []
    start = frm
    while start < to:
        end = min(start + SHOPEE_WINDOW, to)
        cursor = ""
        for _ in range(MAX_PAGES):
            r = api.shopee("GET", "/api/v2/order/get_order_list", {
                "time_range_field": "update_time", "time_from": int(start.timestamp()), "time_to": int(end.timestamp()),
                "page_size": 100, "cursor": cursor, "response_optional_fields": "order_status"})
            sns += [x["order_sn"] for x in r.get("order_list") or [] if x.get("order_sn")]
            cursor = r.get("next_cursor") or ""
            if not r.get("more") or not cursor:
                break
        start = end
    out = []
    for i in range(0, len(sns), 50):
        r = api.shopee("GET", "/api/v2/order/get_order_detail", {
            "order_sn_list": ",".join(sns[i:i + 50]),
            "response_optional_fields": "buyer_user_id,total_amount,item_list,order_status,create_time"})
        out += r.get("order_list") or []
    return out


def _shopee_row(x: dict) -> dict:
    items = x.get("item_list") or []
    goods = sum(_to_int(it.get("model_discounted_price")) * int(it.get("model_quantity_purchased") or 0) for it in items)
    return dict(order_id=x.get("order_sn"), status=_status("SHOPEE", x.get("order_status")),
                day=_vn_day(x.get("create_time")), net=goods or _to_int(x.get("total_amount")),
                buyer=str(x.get("buyer_user_id") or ""),
                lines=[{"ma": it.get("model_sku") or it.get("item_sku"), "sl": it.get("model_quantity_purchased"),
                        "tien": _to_int(it.get("model_discounted_price")) * int(it.get("model_quantity_purchased") or 0)}
                       for it in items])


def _tiktok_orders(api: Api, frm: datetime, to: datetime) -> list[dict]:
    out, token = [], ""
    for _ in range(MAX_PAGES):
        params = {"page_size": 50, "sort_field": "update_time", "sort_order": "ASC"}
        if token:
            params["page_token"] = token
        r = api.tiktok("POST", "/order/202309/orders/search", params,
                       {"update_time_ge": int(frm.timestamp()), "update_time_lt": int(to.timestamp())})
        out += r.get("orders") or []
        token = r.get("next_page_token") or ""
        if not token:
            break
    return out


def _tiktok_row(x: dict) -> dict:
    pay = x.get("payment") or {}
    items = x.get("line_items") or []
    return dict(order_id=x.get("id"), status=_status("TIKTOK", x.get("status")), day=_vn_day(x.get("create_time")),
                net=_to_int(pay.get("sub_total")) or _to_int(pay.get("total_amount")), buyer=str(x.get("user_id") or ""),
                lines=[{"ma": it.get("seller_sku"), "sl": 1, "tien": _to_int(it.get("sale_price"))} for it in items])


def sync_orders(session: Session, conn: MarketplaceConnection, api: Api, now: datetime) -> dict:
    frm = (conn.orders_since - OVERLAP) if conn.orders_since else now - timedelta(days=FIRST_DAYS)
    rows = ([_shopee_row(x) for x in _shopee_orders(api, frm, now)] if conn.channel == "SHOPEE"
            else [_tiktok_row(x) for x in _tiktok_orders(api, frm, now)])
    count = {"moi": 0, "cap_nhat": 0, "erp": 0, "bo": 0}
    by = f"{MARKETPLACES[conn.channel]} API"
    for r in rows:
        count[upsert_order(session, conn.client_id, conn.channel, r["order_id"], r["status"], r["day"], r["net"],
                           r["buyer"], r["lines"], by)] += 1
    conn.orders_since, conn.orders_synced_at = now, now
    return count


# ---------- Đọc sản phẩm qua API ----------

def _shopee_products(api: Api) -> list[dict]:
    ids, offset = [], 0
    for _ in range(MAX_PAGES):
        r = api.shopee("GET", "/api/v2/product/get_item_list", {"offset": offset, "page_size": 100,
                                                                "item_status": "NORMAL"})
        ids += [str(x["item_id"]) for x in r.get("item") or [] if x.get("item_id")]
        if not r.get("has_next_page"):
            break
        offset = r.get("next_offset") or offset + 100
    out = []
    for i in range(0, len(ids), 50):
        r = api.shopee("GET", "/api/v2/product/get_item_base_info", {"item_id_list": ",".join(ids[i:i + 50])})
        for it in r.get("item_list") or []:
            price = (it.get("price_info") or [{}])[0].get("current_price")
            stock = ((it.get("stock_info_v2") or {}).get("summary_info") or {}).get("total_available_stock")
            out.append(dict(item_id=str(it.get("item_id")), sku=str(it.get("item_sku") or ""),
                            name=str(it.get("item_name") or ""), price=_to_int(price) if price is not None else None,
                            stock=int(stock) if stock is not None else None, status=str(it.get("item_status") or "")))
    return out


def _tiktok_products(api: Api) -> list[dict]:
    out, token = [], ""
    for _ in range(MAX_PAGES):
        params = {"page_size": 100}
        if token:
            params["page_token"] = token
        r = api.tiktok("POST", "/product/202309/products/search", params, {"status": "ACTIVATE"})
        for p in r.get("products") or []:
            for s in p.get("skus") or [{}]:
                price = (s.get("price") or {})
                qty = sum(int(i.get("quantity") or 0) for i in s.get("inventory") or [])
                out.append(dict(item_id=str(p.get("id")), sku=str(s.get("seller_sku") or ""),
                                name=str(p.get("title") or ""),
                                price=_to_int(price.get("sale_price") or price.get("tax_exclusive_price")) or None,
                                stock=qty if s.get("inventory") else None, status=str(p.get("status") or "")))
        token = r.get("next_page_token") or ""
        if not token:
            break
    return out


def _norm_code(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def save_products(session: Session, client_id: int, channel: str, items: list[dict], now: datetime) -> int:
    codes = {_norm_code(p.ext_code): p.id for p in session.scalars(select(Product).where(Product.client_id == client_id,
                                                                                         Product.active.is_(True)))}
    seen = set()
    for it in items:
        key = (it["item_id"][:40], it["sku"][:80])
        if key in seen:
            continue
        seen.add(key)
        row = session.scalar(select(MarketplaceProduct).where(
            MarketplaceProduct.client_id == client_id, MarketplaceProduct.channel == channel,
            MarketplaceProduct.item_id == key[0], MarketplaceProduct.sku == key[1]))
        if row is None:
            row = MarketplaceProduct(client_id=client_id, channel=channel, item_id=key[0], sku=key[1])
            session.add(row)
        row.name, row.price, row.stock, row.status = it["name"][:300], it["price"], it["stock"], it["status"][:20]
        row.product_id, row.synced_at = codes.get(_norm_code(it["sku"])), now
    # sản phẩm không còn bán trên sàn: bỏ khỏi danh sách (bản sao đọc lại được, không phải dữ liệu gốc)
    for old in session.scalars(select(MarketplaceProduct).where(MarketplaceProduct.client_id == client_id,
                                                                MarketplaceProduct.channel == channel,
                                                                MarketplaceProduct.synced_at < now)):
        session.delete(old)
    session.flush()
    return len(seen)


def products_for(session: Session, client_id: int) -> list[MarketplaceProduct]:
    return list(session.scalars(select(MarketplaceProduct).where(MarketplaceProduct.client_id == client_id)
                                .order_by(MarketplaceProduct.channel, MarketplaceProduct.name)))


def mismatch(row: MarketplaceProduct) -> str:
    """Lệch so với app quản lý: giá (giá ERP đã gồm VAT) hoặc tồn sàn lớn hơn tồn kho thật."""
    p = row.product
    if p is None:
        return "chưa ghép mã" if row.sku else "sàn chưa ghi SKU"
    notes = []
    if row.price and p.sale_price and row.price != p.sale_price:
        notes.append(f"giá sàn {row.price:,}đ, app quản lý {p.sale_price:,}đ".replace(",", "."))
    if row.stock is not None and p.stock_available is not None and row.stock > p.stock_available:
        notes.append(f"tồn sàn {row.stock} > kho {p.stock_available}")
    return "; ".join(notes)


# ---------- Mỗi giờ ----------

def sync_one(session: Session, conn: MarketplaceConnection, http: httpx.Client | None = None,
             now: datetime | None = None, force_products: bool = False) -> str:
    now = now or datetime.now(timezone.utc)
    api = Api(conn, http)
    try:
        api.refresh_if_needed(now)
        session.commit()   # mã mới phải lưu ngay: Shopee chỉ cho dùng mã làm mới một lần
        c = sync_orders(session, conn, api, now)
        msg = f"Đơn: {c['moi']} mới, {c['cap_nhat']} cập nhật" + (f", {c['erp']} đã có ở app quản lý" if c["erp"] else "")
        if force_products or conn.products_synced_at is None or now - conn.products_synced_at > PRODUCTS_EVERY:
            items = _shopee_products(api) if conn.channel == "SHOPEE" else _tiktok_products(api)
            n = save_products(session, conn.client_id, conn.channel, items, now)
            conn.products_synced_at = now
            msg += f"; sản phẩm {n}"
        conn.last_summary, conn.error = msg[:300], ""
        session.commit()
        return msg
    except BusinessError as e:
        session.rollback()
        conn.error = e.message[:1000]
        session.commit()
        raise


def hourly(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> int:
    """n8n mỗi giờ (đi nhờ /n8n/dong-bo-erp). Bản thử không chạy: mã làm mới Shopee dùng một lần, chạy hai nơi sẽ hỏng."""
    if get_settings().is_staging:
        return 0
    n = 0
    for conn in session.scalars(select(MarketplaceConnection).where(MarketplaceConnection.access_token_enc != "",
                                                                    MarketplaceConnection.shop_id != "")).all():
        try:
            sync_one(session, conn, http, now)
            n += 1
        except BusinessError:
            continue
    return n


def sync_now(session: Session, user: User, client_id: int, channel: str, http: httpx.Client | None = None) -> str:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id, _channel(channel))
    if not ready(conn):
        raise BusinessError("NOT_CONNECTED", "Chưa kết nối shop.", status=400)
    msg = sync_one(session, conn, http, force_products=True)
    audit.log(session, user.id, "san.doc", client.id, kenh=conn.channel)
    session.commit()
    return msg


# ---------- Tải file đơn xuất từ sàn ----------

def _plain(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# Tên cột trong file xuất (tiếng Việt / tiếng Anh). Ưu tiên theo thứ tự.
COLS = {
    "id": ("ma don hang", "id don hang", "order id", "order sn", "ma don"),
    "status": ("trang thai don hang", "order status", "trang thai"),
    "day": ("ngay dat hang", "thoi gian tao don hang", "thoi gian tao", "created time", "order create time",
            "order creation time", "ngay tao"),
    "amount": ("tong gia ban san pham", "tong gia tri don hang vnd", "tong gia tri don hang", "order amount",
               "so tien don hang", "tong tien don hang", "tong so tien nguoi mua thanh toan", "tong thanh toan"),
    "cancel": ("ly do huy", "cancel reason", "cancelation return type", "cancellation return type",
               "loai huy tra hang"),
    "buyer": ("nguoi mua", "ten dang nhap nguoi mua", "buyer username", "ten nguoi dung nguoi mua", "buyer user id"),
    "sku": ("sku phan loai hang", "seller sku", "sku san pham", "sku nguoi ban", "sku"),
    "qty": ("so luong", "quantity"),
}


def _find_cols(header: list) -> dict:
    names = [_plain(h) for h in header]
    out = {}
    for key, wants in COLS.items():
        for w in wants:
            hit = next((i for i, n in enumerate(names) if n == w), None)
            if hit is None:
                hit = next((i for i, n in enumerate(names) if n.startswith(w)), None)
            if hit is not None:
                out[key] = hit
                break
    return out


def _file_status(status: str, cancel: str) -> str:
    s = _plain(status) + " " + _plain(cancel)
    if re.search(r"\bhuy\b|cancel", s):
        return "HUY"
    if re.search(r"tra hang|hoan tien|return|refund", s):
        return "HOAN"
    if re.search(r"cho thanh toan|chua thanh toan|unpaid", s):
        return "CHUA_CHOT"
    return "XAC_NHAN"


def _file_day(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%d-%m-%Y %H:%M", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    m = re.match(r"(\d{4})[-/](\d{2})[-/](\d{2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    return None


def _read_rows(filename: str, data: bytes) -> list[list]:
    if data[:2] == b"PK":   # .xlsx
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001
            raise BusinessError("BAD_FILE", "Không mở được file Excel. Xuất lại file từ sàn rồi tải lên nguyên bản.",
                                status=400)
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    for enc in ("utf-8-sig", "utf-16", "cp1258"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise BusinessError("BAD_FILE", "Không đọc được file. Dùng file .xlsx hoặc .csv xuất từ sàn.", status=400)
    dialect = csv.excel_tab if text.count("\t") > text.count(",") else csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect)]


def import_file(session: Session, user: User, client_id: int, channel: str, filename: str, data: bytes) -> dict:
    """Đọc file đơn xuất từ Kênh Người Bán Shopee / TikTok Seller Center. Mỗi dòng file là một sản phẩm trong đơn:
    gom theo mã đơn, tiền đơn lấy theo cột tổng (không cộng lặp)."""
    client = get_client(session, user, client_id)
    channel = _channel(channel)
    if not data:
        raise BusinessError("NO_FILE", "Chưa chọn file.", status=400)
    if len(data) > 15 * 1024 * 1024:
        raise BusinessError("BIG_FILE", "File quá 15 MB. Xuất từng tháng một rồi tải lên.", status=400)
    rows = _read_rows(filename, data)
    head_at = next((i for i, r in enumerate(rows[:10]) if "id" in _find_cols(r)), None)
    if head_at is None:
        raise BusinessError("BAD_FILE", "Không thấy cột \"Mã đơn hàng\" / \"Order ID\" trong file. Dùng đúng file "
                                        "xuất ở mục Đơn hàng của sàn (không sửa tên cột).", status=400)
    cols = _find_cols(rows[head_at])
    for need, label in (("day", "Ngày đặt hàng / Created Time"), ("amount", "Tổng giá trị đơn / Order Amount")):
        if need not in cols:
            raise BusinessError("BAD_FILE", f"File thiếu cột {label}. Xuất lại file đơn đầy đủ cột.", status=400)

    def cell(r, key):
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) else None

    grouped: dict[str, dict] = {}
    for r in rows[head_at + 1:]:
        oid = re.sub(r"\s+", "", str(cell(r, "id") or "")).upper()
        if not re.fullmatch(r"[A-Z0-9]{6,36}", oid):
            continue   # dòng mô tả cột (file TikTok) hoặc dòng trống
        day = _file_day(cell(r, "day"))
        if day is None:
            continue
        g = grouped.setdefault(oid, dict(status=_file_status(str(cell(r, "status") or ""), str(cell(r, "cancel") or "")),
                                         day=day, net=0, buyer=str(cell(r, "buyer") or "").strip(), lines=[]))
        g["net"] = max(g["net"], _to_int(cell(r, "amount")))
        if cell(r, "sku"):
            g["lines"].append({"ma": str(cell(r, "sku"))[:40], "sl": _to_int(cell(r, "qty")) or 1})
    if not grouped:
        raise BusinessError("BAD_FILE", "File không có đơn nào đọc được.", status=400)
    count = {"moi": 0, "cap_nhat": 0, "erp": 0, "bo": 0}
    by = f"File {MARKETPLACES[channel]} ({user.full_name})"
    for oid, g in grouped.items():
        count[upsert_order(session, client.id, channel, oid, g["status"], g["day"], g["net"], g["buyer"], g["lines"],
                           by)] += 1
    audit.log(session, user.id, "san.nhap_file", client.id, kenh=channel, file=(filename or "")[:80], **count)
    session.commit()
    return {**count, "tong": len(grouped)}


# ---------- Số tóm tắt ----------

def summary(session: Session, client_id: int, days: int = 30) -> list[dict]:
    since = datetime.now(VN).date() - timedelta(days=days - 1)
    out = []
    for ch, name in MARKETPLACES.items():
        q = select(func.count(), func.coalesce(func.sum(ErpOrder.net_revenue - ErpOrder.refunded), 0)).where(
            ErpOrder.client_id == client_id, ErpOrder.source == ch, ErpOrder.kind == "DON",
            ErpOrder.status.in_(("XAC_NHAN", "HOAN")), ErpOrder.order_date >= since)
        n_all, rev_all = session.execute(q).one()
        n_mirror = session.scalar(select(func.count()).where(
            ErpOrder.client_id == client_id, ErpOrder.source_system == ch, ErpOrder.kind == "DON",
            ErpOrder.status.in_(("XAC_NHAN", "HOAN")), ErpOrder.order_date >= since))
        out.append(dict(channel=ch, name=name, orders=n_all, revenue=int(rev_all), from_market=n_mirror,
                        from_erp=n_all - n_mirror))
    return out
