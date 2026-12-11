"""Đọc app quản lý (THANHDUC-APP) qua cổng chỉ đọc /marketing/v1 (docs/growth-os-api.md bên app quản lý).

- Sản phẩm: tên, nhóm, đơn vị, giá bán (lưu giá đã gồm VAT để ghi lên tin/bài), còn bán hay ngừng; tồn khả dụng;
  nhóm biên (CAO/VUA/THAP/AM, không bao giờ có số giá vốn). Mã đã nhập tay (nguồn TAY) trùng mã ERP thì chuyển
  sang nguồn ERP, giữ hồ sơ, tin sàn, chiến dịch.
- Đơn + báo giá: vào bảng erp_orders (nguồn ERP) rồi quy thuộc chiến dịch như đơn nhập tay. Đơn chưa chốt ghi
  "Chưa chốt" (không tính). Đơn tính theo tiền đã giao (net_revenue của ERP: sau giảm giá, trước VAT); chốt mà chưa
  giao thì tạm tính theo tiền hàng của đơn. Hàng trả (DA_NHAN) trừ vào doanh thu.
- Growth OS KHÔNG ghi gì vào app quản lý. Khóa đọc nằm trong deploy/.env (ERP_API_KEY), không lưu vào database,
  không hiện ở đâu.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, orders
from .config import get_settings
from .errors import BusinessError
from .models import (CampaignProduct, Client, ErpOrder, Product, ProductBrief, SyncState, User)

SOURCE_MAP = {"WEB": "WEB", "GOOGLE_MAPS": "MAPS", "FACEBOOK": "FACEBOOK", "ZALO": "ZALO", "SHOPEE": "SHOPEE",
              "TIKTOK_SHOP": "TIKTOK", "KHACH_CU": "KHACH_CU", "GIOI_THIEU": "GIOI_THIEU",
              "GOOGLE_ADS": "ADS", "ADS": "ADS", "KHAC": "KHAC"}
QUOTE_DEAD = ("DA_HUY", "TU_CHOI")
LOOKBACK = timedelta(minutes=5)   # ERP dặn: đọc lại lùi 5 phút vì giao dịch dài có thể ghi giờ sớm hơn
MAX_PAGES = 50
BAND_LIMIT = 60                   # mỗi lượt hỏi nhóm biên tối đa 60 mã (mã đang dùng cho marketing)
ERRORS = {401: "Khóa đọc app quản lý sai hoặc đã thu hồi. Tạo lại khóa Growth OS rồi dán vào deploy/.env.",
          403: "App quản lý từ chối: khóa không đúng phạm vi, hoặc gọi từ ngoài Z2.",
          423: "Giám đốc đang tạm dừng khóa Growth OS bên app quản lý."}


@dataclass
class SyncResult:
    products: int = 0
    converted: int = 0
    stock: int = 0
    bands: int = 0
    orders: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        s = (f"Sản phẩm cập nhật {self.products} (chuyển từ nhập tay {self.converted}), tồn {self.stock}, "
             f"nhóm biên {self.bands}; đơn/báo giá {self.orders}.")
        return s + (" " + " ".join(self.notes) if self.notes else "")


def enabled() -> bool:
    s = get_settings()
    return bool(s.erp_api_key) and not s.is_staging


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.erp_api_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.erp_api_key}"})


def _get(http: httpx.Client, path: str, params: dict | None = None) -> dict:
    try:
        r = http.get(path, params={k: v for k, v in (params or {}).items() if v not in (None, "")})
    except httpx.HTTPError as e:
        raise BusinessError("ERP_DOWN", f"Không gọi được app quản lý ({type(e).__name__}).", status=502) from None
    if r.status_code in ERRORS:
        raise BusinessError("ERP_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ERP_ERROR", f"App quản lý trả lỗi {r.status_code} ở {path}.", status=502)
    return r.json()


def _state(session: Session, key: str) -> SyncState:
    st = session.get(SyncState, key)
    if st is None:
        st = SyncState(key=key, value={})
        session.add(st)
    return st


def _since(raw: str | None, back: timedelta = timedelta(0)) -> str | None:
    if not raw:
        return None
    return (datetime.fromisoformat(raw) - back).isoformat()


# ---------- Sản phẩm ----------

def _product_row(session: Session, client: Client, item: dict, res: SyncResult) -> None:
    code = str(item.get("code") or "").strip().upper()[:40]
    if not code:
        return
    p = session.scalar(select(Product).where(Product.client_id == client.id, Product.source == "ERP",
                                             Product.ext_code == code))
    if p is None:
        p = session.scalar(select(Product).where(Product.client_id == client.id, Product.source == "TAY",
                                                 Product.ext_code == code))
        if p is not None:
            p.source = "ERP"
            p.data_version += 1
            res.converted += 1
    if p is None:
        if not item.get("active", True):
            return  # mã đã ngừng bán mà chưa từng có ở đây: không thêm
        p = Product(client_id=client.id, source="ERP", ext_code=code, name="", created_by="App quản lý")
        session.add(p)
    price = item.get("sale_price_with_vat")
    price = int(price) if isinstance(price, (int, float)) else None
    new = {"name": str(item.get("name") or code)[:300], "group_name": str(item.get("group") or "")[:120],
           "unit": str(item.get("unit") or "")[:30], "sale_price": price, "price_includes_vat": True if price else None,
           "active": bool(item.get("active", True))}
    if any(getattr(p, k) != v for k, v in new.items()) and p.id is not None:
        p.data_version += 1
    for k, v in new.items():
        setattr(p, k, v)
    p.data = {**(p.data or {}), "erp": {"vat_rate": item.get("vat_rate"), "sale_price_ex_vat": item.get("sale_price"),
                                        "warranty_months": item.get("warranty_months"),
                                        "data_version": item.get("data_version"), "updated_at": item.get("updated_at")}}
    p.synced_at = datetime.now(timezone.utc)
    res.products += 1


def sync_products(session: Session, client: Client, http: httpx.Client, res: SyncResult) -> None:
    st = _state(session, f"erp:products:{client.id}")
    since, cursor, top = st.value.get("since"), None, st.value.get("since")
    for _ in range(MAX_PAGES):
        data = _get(http, "/marketing/v1/products", {"updated_since": since, "cursor": cursor, "limit": 500})
        for item in data.get("items") or []:
            _product_row(session, client, item, res)
            if item.get("updated_at") and (top is None or item["updated_at"] > top):
                top = item["updated_at"]
        session.flush()
        cursor = data.get("next_cursor")
        if not cursor:
            break
    st.value = {**st.value, "since": top}


def sync_stock(session: Session, client: Client, http: httpx.Client, res: SyncResult) -> None:
    prods = {p.ext_code: p for p in session.scalars(select(Product).where(Product.client_id == client.id,
                                                                          Product.source == "ERP", Product.active))}
    codes = sorted(prods)
    for i in range(0, len(codes), 200):
        data = _get(http, "/marketing/v1/stock", {"codes": ",".join(codes[i:i + 200])})
        for item in data.get("items") or []:
            p = prods.get(str(item.get("code") or "").upper())
            if p is not None and isinstance(item.get("available"), int):
                p.stock_available = item["available"]
                res.stock += 1


def _marketing_products(session: Session, client: Client) -> list[Product]:
    """Mã đang dùng cho marketing: có hồ sơ hoặc nằm trong chiến dịch. Chỉ hỏi nhóm biên những mã này."""
    used = select(ProductBrief.product_id).union(select(CampaignProduct.product_id))
    return list(session.scalars(select(Product).where(Product.client_id == client.id, Product.source == "ERP",
                                                      Product.id.in_(used)).order_by(Product.id).limit(BAND_LIMIT)))


def sync_bands(session: Session, client: Client, http: httpx.Client, res: SyncResult) -> None:
    _fetch_bands(http, _marketing_products(session, client), res)


def refresh_bands(session: Session, client: Client, products: list[Product], http: httpx.Client | None = None) -> int:
    """Hỏi nhóm biên cho các mã ngoài danh sách marketing (vd. mã lượt quét Cơ hội bán hàng đang xét). Tối đa
    BAND_LIMIT mã. Chỉ chạy khi đã nối app quản lý và đúng khách nhận dữ liệu ERP; trả số mã đã cập nhật."""
    if not enabled() or client.code != get_settings().erp_client_code:
        return 0
    todo = [p for p in products if p.source == "ERP"][:BAND_LIMIT]
    if not todo:
        return 0
    own = http is None
    http = http or _client()
    res = SyncResult()
    try:
        _fetch_bands(http, todo, res)
    finally:
        if own:
            http.close()
    return res.bands


def ink_summary(client: Client, http: httpx.Client | None = None) -> dict | None:
    """Số khách đến hạn lấy mực do app quản lý tính (màn Nhắc mực), chỉ số đếm, không thông tin khách.
    None khi chưa nối, không phải khách nhận ERP, hoặc app quản lý chưa có cổng này (404)."""
    if not enabled() or client.code != get_settings().erp_client_code:
        return None
    own = http is None
    http = http or _client()
    try:
        r = http.get("/marketing/v1/ink-rhythm/summary")
    except httpx.HTTPError as e:
        raise BusinessError("ERP_DOWN", f"Không gọi được app quản lý ({type(e).__name__}).", status=502) from None
    finally:
        if own:
            http.close()
    if r.status_code == 404:
        return None
    if r.status_code in ERRORS:
        raise BusinessError("ERP_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ERP_ERROR", f"App quản lý trả lỗi {r.status_code} ở /ink-rhythm/summary.", status=502)
    data = r.json()
    out = {k: int(data.get(k) or 0) for k in ("goi", "sap", "hen", "xong_tuan")}
    path = str(data.get("list_path") or "/khach-hang/nhac-muc")
    out["link"] = get_settings().erp_web_url.rstrip("/") + (path if path.startswith("/") else "/" + path)
    return out


def _fetch_bands(http: httpx.Client, products: list[Product], res: SyncResult) -> None:
    for p in products:
        try:
            data = _get(http, f"/marketing/v1/products/{p.ext_code}/margin-band")
        except BusinessError as e:
            if "404" in e.message:
                continue
            raise
        band = data.get("band")
        p.margin_band = band if band in ("CAO", "VUA", "THAP", "AM") else None
        res.bands += 1


# ---------- Đơn + báo giá ----------

def _order_row(session: Session, client: Client, item: dict) -> ErpOrder | None:
    kind = item.get("kind")
    if kind not in ("DON", "BAO_GIA") or item.get("id") is None:
        return None
    key = f"{kind}:{item['id']}"
    number = str(item.get("number") or key)[:40]
    o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client.id, ErpOrder.erp_key == key))
    if o is None:  # đơn nhân viên đã ghi tay cùng số: nhận lại, nguồn ERP thắng
        o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client.id, ErpOrder.ext_id == number))
    if o is None:
        o = ErpOrder(client_id=client.id, ext_id=number)
        session.add(o)
    status = item.get("status") or ""
    if kind == "DON":
        if item.get("cancelled_at") or status == "DA_HUY":
            st = "HUY"
        elif not item.get("confirmed"):
            st = "CHUA_CHOT"
        else:
            st = "HOAN" if int(item.get("returned_net") or 0) > 0 else "XAC_NHAN"
        delivered = int(item.get("delivered_net") or 0)
        net = delivered if delivered > 0 else int(item.get("net_amount") or 0)
        refunded = min(int(item.get("returned_net") or 0), net)
    else:
        st = "HUY" if status in QUOTE_DEAD else "XAC_NHAN"
        net, refunded = int(item.get("net_amount") or 0), 0
    o.erp_key, o.ext_id, o.kind, o.status = key, number, kind, st
    try:
        o.order_date = date.fromisoformat(str(item.get("date")))
    except ValueError:
        o.order_date = datetime.now(timezone.utc).date()
    o.net_revenue, o.refunded = max(net, 0), max(refunded, 0)
    o.source = SOURCE_MAP.get(str(item.get("lead_source") or ""), "")
    o.campaign_code = "".join(ch for ch in str(item.get("campaign_code") or "").upper() if ch.isalnum() or ch == "-")[:24]
    o.lead_code = str(item.get("lead_ref") or "").strip().upper()[:16]
    web_ref = str(item.get("web_order_ref") or "").strip()[:60]
    if web_ref:
        orders.drop_market_twin(session, client.id, web_ref, o)  # bản sao đọc từ sàn: đơn ERP thắng
        twin = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client.id, ErpOrder.web_order_ref == web_ref))
        if twin is not None and twin is not o:
            web_ref = ""  # đã có đơn khác mang mã này: không đếm đôi, giữ đơn cũ
    o.web_order_ref = web_ref
    o.replaces_quote = ""
    if kind == "DON" and item.get("quote_id"):
        q = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client.id,
                                                  ErpOrder.erp_key == f"BAO_GIA:{item['quote_id']}"))
        o.replaces_quote = q.ext_id if q is not None else ""
    o.customer_hash = str(item.get("customer_hash") or "")[:64]
    o.lines = [{"ma": ln.get("product_code"), "sl": ln.get("qty"), "tien": ln.get("net_amount")}
               for ln in (item.get("lines") or [])][:100]
    o.source_system, o.by, o.updated_at = "ERP", "App quản lý", datetime.now(timezone.utc)
    session.flush()
    orders.attribute(session, o)
    return o


def sync_orders(session: Session, client: Client, http: httpx.Client, res: SyncResult) -> None:
    st = _state(session, f"erp:orders:{client.id}")
    since, cursor, top = _since(st.value.get("since"), LOOKBACK), None, st.value.get("since")
    rows = []
    for _ in range(MAX_PAGES):
        data = _get(http, "/marketing/v1/orders", {"changed_since": since, "cursor": cursor, "limit": 500})
        rows += data.get("items") or []
        cursor = data.get("next_cursor")
        if not cursor:
            break
    # Báo giá trước, đơn sau: đơn lập từ báo giá cần thấy báo giá để kế thừa chiến dịch.
    for item in sorted(rows, key=lambda x: (x.get("kind") != "BAO_GIA", x.get("updated_at") or "")):
        if _order_row(session, client, item) is not None:
            res.orders += 1
        if item.get("updated_at") and (top is None or item["updated_at"] > top):
            top = item["updated_at"]
    st.value = {**st.value, "since": top}


def refresh_products(session: Session, client: Client, http: httpx.Client | None = None) -> int:
    """Chỉ đọc mã hàng mới/đổi từ lần trước (rất nhanh), không commit. Dùng khi anh gõ mã TD vừa tạo bên app quản lý
    mà lượt đồng bộ mỗi giờ chưa chạy tới (Sản phẩm từ ảnh, 25/11/2026). Không nối app quản lý thì trả 0."""
    if not enabled() or client.code != get_settings().erp_client_code:
        return 0
    own = http is None
    http = http or _client()
    res = SyncResult()
    try:
        sync_products(session, client, http, res)
    finally:
        if own:
            http.close()
    return res.products


def run(session: Session, user: User | None = None, http: httpx.Client | None = None) -> SyncResult:
    """Một lượt đồng bộ đầy đủ. Lỗi giữa chừng thì không ghi gì (giữ mốc cũ, lượt sau đọc lại)."""
    if not get_settings().erp_api_key:
        raise BusinessError("DISABLED", "Chưa nối app quản lý: thiếu ERP_API_KEY trong deploy/.env.", status=400)
    if get_settings().is_staging:
        raise BusinessError("DISABLED", "Bản thử không đọc app quản lý.", status=400)
    client = session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))
    if client is None:
        raise BusinessError("NOT_FOUND", f"Không có khách {get_settings().erp_client_code} để nhận dữ liệu ERP.",
                            status=400)
    own = http is None
    http = http or _client()
    res = SyncResult()
    try:
        sync_products(session, client, http, res)
        sync_stock(session, client, http, res)
        sync_bands(session, client, http, res)
        sync_orders(session, client, http, res)
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            http.close()
    _state(session, "erp:last_run").value = {"at": datetime.now(timezone.utc).isoformat(), "client_id": client.id,
                                             "summary": res.summary()}
    audit.log(session, user.id if user else None, "erp.sync", client.id, products=res.products, orders=res.orders)
    session.commit()
    try:  # phiếu ảnh sản phẩm đang chờ chọn mã vì mã TD chưa đồng bộ: giờ có mã thì tự khớp và đi tiếp
        from . import product_intake
        product_intake.rematch(session, client.id)
    except Exception:  # noqa: BLE001
        session.rollback()
    return res


def last_run(session: Session) -> dict:
    st = session.get(SyncState, "erp:last_run")
    return dict(st.value) if st is not None else {}
