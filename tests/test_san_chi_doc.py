"""Sàn TMĐT chỉ đọc (11/12/2026): file đơn Shopee/TikTok, API Shopee/TikTok (đọc đơn + sản phẩm), không đếm đôi với ERP."""
import hashlib
import hmac
import io
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import openpyxl
import pytest
from sqlalchemy import select

from app import marketplace as mk
from app import orders
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ErpOrder, MarketplaceProduct

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))


def _xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SHOPEE_HEAD = ["Mã đơn hàng", "Ngày đặt hàng", "Trạng Thái Đơn Hàng", "Lý do hủy", "SKU phân loại hàng", "Số lượng",
               "Tổng giá trị đơn hàng (VND)", "Người Mua"]


def test_file_shopee_gom_don_va_trang_thai(db, owner, td):
    data = _xlsx([SHOPEE_HEAD,
                  ["2612110ABCDEF", "2026-12-01 10:20", "Hoàn thành", "", "TD-0045", 1, 1250000, "khach_a"],
                  ["2612110ABCDEF", "2026-12-01 10:20", "Hoàn thành", "", "TD-0046", 2, 1250000, "khach_a"],
                  ["2612120XYZ123", "2026-12-02 08:00", "Đã hủy", "Người mua hủy", "TD-0045", 1, 500000, "khach_b"],
                  ["2612130QQQ111", "2026-12-03 08:00", "Chờ thanh toán", "", "TD-0045", 1, "300.000", "khach_c"]])
    r = mk.import_file(db, owner, td.id, "SHOPEE", "Order.all.xlsx", data)
    assert (r["tong"], r["moi"]) == (3, 3)
    rows = {o.ext_id: o for o in db.scalars(select(ErpOrder))}
    a = rows["SP-2612110ABCDEF"]
    assert (a.status, a.net_revenue, a.source, a.source_system, a.order_date) == (
        "XAC_NHAN", 1250000, "SHOPEE", "SHOPEE", date(2026, 12, 1))  # tiền đơn không cộng lặp theo dòng sản phẩm
    assert len(a.lines) == 2 and a.customer_hash and "khach_a" not in json.dumps(a.lines)
    assert a.attribution.level == "C_KENH" and a.attribution.channel == "SHOPEE"
    assert rows["SP-2612120XYZ123"].status == "HUY"
    assert (rows["SP-2612130QQQ111"].status, rows["SP-2612130QQQ111"].net_revenue) == ("CHUA_CHOT", 300000)
    # Tải lại cùng file: chỉ cập nhật, không thêm.
    r2 = mk.import_file(db, owner, td.id, "SHOPEE", "Order.all.xlsx", data)
    assert (r2["moi"], r2["cap_nhat"]) == (0, 3)
    assert mk.summary(db, td.id, days=3650)[0]["orders"] == 1


def test_file_tiktok_csv_bo_dong_mo_ta(db, owner, td):
    text = ("Order ID,Order Status,Seller SKU,Quantity,Order Amount,Created Time,Buyer Username\n"
            "Platform unique order ID.,Order status,SKU,Qty,Amount,Time,User\n"
            "576543210987654321,Completed,TD-0045,1,\"149,000\",01/12/2026 10:00:00 AM,abc\n"
            "576543210987654322,Cancelled,TD-0045,1,149000,01/12/2026 11:00:00 AM,abc\n")
    r = mk.import_file(db, owner, td.id, "TIKTOK", "orders.csv", text.encode("utf-8-sig"))
    assert r["moi"] == 2
    o = db.scalar(select(ErpOrder).where(ErpOrder.ext_id == "TT-576543210987654321"))
    assert (o.net_revenue, o.status, o.order_date, o.source) == (149000, "XAC_NHAN", date(2026, 12, 1), "TIKTOK")


def test_file_sai_bao_loi_de_hieu(db, owner, td):
    with pytest.raises(BusinessError) as e:
        mk.import_file(db, owner, td.id, "SHOPEE", "x.csv", "a,b\n1,2\n".encode())
    assert "Mã đơn hàng" in e.value.message


def test_khong_dem_doi_voi_erp(db, owner, td):
    # Đơn sàn đọc trước, sau đó nhân viên ghi đơn ERP mang mã đơn sàn: bản sao sàn bị bỏ.
    assert mk.upsert_order(db, td.id, "SHOPEE", "2612110ABCDEF", "XAC_NHAN", date(2026, 12, 1), 100000) == "moi"
    orders.save(db, owner, td.id, {"ma": "DH-9", "loai": "DON", "ngay": "2026-12-01", "doanh_thu": "100000",
                                   "nguon": "SHOPEE", "ma_don_web": "2612110abcdef"})
    left = db.scalars(select(ErpOrder)).all()
    assert [o.ext_id for o in left] == ["DH-9"]
    # Đọc sàn lại: ERP đã có thì bỏ qua (so mã không phân biệt hoa thường).
    assert mk.upsert_order(db, td.id, "SHOPEE", "2612110ABCDEF", "XAC_NHAN", date(2026, 12, 1), 100000) == "erp"
    assert db.scalar(select(ErpOrder).where(ErpOrder.ext_id == "SP-2612110ABCDEF")) is None


def test_erp_sync_bo_ban_sao_san(db, owner, td):
    from app import erp_sync
    mk.upsert_order(db, td.id, "TIKTOK", "576543210987654321", "XAC_NHAN", date(2026, 12, 1), 149000)
    erp_sync._order_row(db, td, {"kind": "DON", "id": 5, "number": "DH-5", "confirmed": True, "date": "2026-12-01",
                                 "net_amount": 149000, "lead_source": "TIKTOK_SHOP",
                                 "web_order_ref": "576543210987654321"})
    db.commit()
    assert [o.ext_id for o in db.scalars(select(ErpOrder))] == ["DH-5"]


# ---------- API ----------

def _shopee_api(log):
    def handler(req: httpx.Request):
        p = req.url.path
        q = dict(req.url.params)
        log.append((p, q, req.content.decode() if req.method == "POST" else ""))
        if p in ("/api/v2/auth/token/get", "/api/v2/auth/access_token/get"):
            return httpx.Response(200, json={"access_token": "AT1", "refresh_token": "RT1", "expire_in": 14400,
                                             "error": "", "message": ""})
        if p == "/api/v2/shop/get_shop_info":
            return httpx.Response(200, json={"error": "", "shop_name": "Mực in Thành Đức",
                                             "expire_time": int((NOW + timedelta(days=365)).timestamp())})
        if p == "/api/v2/order/get_order_list":
            return httpx.Response(200, json={"error": "", "response": {
                "order_list": [{"order_sn": "2612110ABCDEF"}], "more": False, "next_cursor": ""}})
        if p == "/api/v2/order/get_order_detail":
            return httpx.Response(200, json={"error": "", "response": {"order_list": [{
                "order_sn": "2612110ABCDEF", "order_status": "COMPLETED", "create_time": int(NOW.timestamp()),
                "buyer_user_id": 99, "total_amount": 180000.0,
                "item_list": [{"model_sku": "TD-0045", "model_quantity_purchased": 2, "model_discounted_price": 75000.0}]}]}})
        if p == "/api/v2/product/get_item_list":
            return httpx.Response(200, json={"error": "", "response": {"item": [{"item_id": 1}], "has_next_page": False}})
        if p == "/api/v2/product/get_item_base_info":
            return httpx.Response(200, json={"error": "", "response": {"item_list": [{
                "item_id": 1, "item_sku": "td-0045", "item_name": "Hộp mực 136X", "item_status": "NORMAL",
                "price_info": [{"current_price": 160000.0}], "stock_info_v2": {"summary_info": {"total_available_stock": 9}}}]}})
        return httpx.Response(404, json={"error": "not_found", "message": p})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_shopee_ket_noi_va_doc(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "sale_price": "150000"})
    with pytest.raises(BusinessError):
        mk.save_app(db, owner, td.id, "SHOPEE", "abc", "k" * 32)
    mk.save_app(db, owner, td.id, "SHOPEE", "2001234", "k" * 64)
    url = mk.login_url(db, owner, td.id, "SHOPEE")
    q = parse_qs(urlparse(url).query)
    ts = q["timestamp"][0]
    want = hmac.new(b"k" * 64, f"2001234/api/v2/shop/auth_partner{ts}".encode(), hashlib.sha256).hexdigest()
    assert q["sign"][0] == want
    state = parse_qs(urlparse(q["redirect"][0]).query)["state"][0]
    log = []
    http = _shopee_api(log)
    conn = mk.finish_login(db, owner, "SHOPEE", state, "CODE1", "55555", http=http)
    assert (conn.shop_id, conn.shop_name) == ("55555", "Mực in Thành Đức") and mk.ready(conn)
    assert mk.decrypt(conn.access_token_enc) == "AT1" and "AT1" not in conn.access_token_enc
    # Mã cũ (state) không dùng lại được.
    with pytest.raises(BusinessError):
        mk.finish_login(db, owner, "SHOPEE", state, "CODE1", "55555", http=http)
    msg = mk.sync_one(db, conn, http, now=NOW)
    assert "1 mới" in msg and "sản phẩm 1" in msg
    o = db.scalar(select(ErpOrder).where(ErpOrder.ext_id == "SP-2612110ABCDEF"))
    assert (o.net_revenue, o.status, o.source_system) == (150000, "XAC_NHAN", "SHOPEE")
    row = db.scalar(select(MarketplaceProduct))
    assert row.product_id == p.id and "giá sàn 160.000đ" in mk.mismatch(row)
    # Chỉ đọc: không có lời gọi nào ngoài các đường đọc + lấy mã.
    paths = {x[0] for x in log}
    assert paths <= {"/api/v2/auth/token/get", "/api/v2/shop/get_shop_info", "/api/v2/order/get_order_list",
                     "/api/v2/order/get_order_detail", "/api/v2/product/get_item_list",
                     "/api/v2/product/get_item_base_info", "/api/v2/auth/access_token/get"}
    # Mã sắp hết hạn: tự làm mới trước khi đọc.
    conn.access_expires_at = NOW + timedelta(minutes=5)
    db.commit()
    log.clear()
    mk.sync_one(db, conn, http, now=NOW + timedelta(hours=1))
    assert log[0][0] == "/api/v2/auth/access_token/get"


def test_shopee_ma_het_han_bao_ket_noi_lai(db, owner, td):
    mk.save_app(db, owner, td.id, "SHOPEE", "2001234", "k" * 64)
    conn = mk.connection(db, td.id, "SHOPEE")
    conn.shop_id, conn.access_token_enc = "1", mk.encrypt("X")
    conn.access_expires_at = NOW + timedelta(hours=3)
    db.commit()
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(
        200, json={"error": "error_auth", "message": "Invalid access_token."})))
    with pytest.raises(BusinessError):
        mk.sync_one(db, conn, http, now=NOW)
    assert "Kết nối lại" in mk.connection(db, td.id, "SHOPEE").error
    assert mk.hourly(db, http, now=NOW) == 0


def test_tiktok_chu_ky():
    params = {"app_key": "abc", "timestamp": 1700000000, "shop_cipher": "C", "page_size": 50, "access_token": "x"}
    raw = "SECRET" + "/order/202309/orders/search" + "app_keyabcpage_size50shop_cipherCtimestamp1700000000" + "{}" + "SECRET"
    want = hmac.new(b"SECRET", raw.encode(), hashlib.sha256).hexdigest()
    assert mk.tiktok_sign("SECRET", "/order/202309/orders/search", params, "{}") == want


def _tiktok_api(log):
    def handler(req: httpx.Request):
        p = req.url.path
        log.append((req.method, p, dict(req.url.params), req.content.decode()))
        if p == "/api/v2/token/get":
            return httpx.Response(200, json={"code": 0, "data": {
                "access_token": "TAT", "refresh_token": "TRT",
                "access_token_expire_in": int((NOW + timedelta(days=7)).timestamp()),
                "refresh_token_expire_in": int((NOW + timedelta(days=60)).timestamp())}})
        if p == "/authorization/202309/shops":
            assert req.headers["x-tts-access-token"] == "TAT"
            return httpx.Response(200, json={"code": 0, "data": {"shops": [
                {"id": "7000", "name": "Thành Đức Shop", "cipher": "ROW_abc", "region": "VN"}]}})
        if p == "/order/202309/orders/search":
            assert req.url.params["shop_cipher"] == "ROW_abc"
            return httpx.Response(200, json={"code": 0, "data": {"orders": [
                {"id": "576543210987654321", "status": "COMPLETED", "create_time": int(NOW.timestamp()), "user_id": "u1",
                 "payment": {"sub_total": "149000", "total_amount": "164000"},
                 "line_items": [{"seller_sku": "TD-0045", "sale_price": "149000"}]},
                {"id": "576543210987654322", "status": "UNPAID", "create_time": int(NOW.timestamp()),
                 "payment": {"total_amount": "99000"}}], "next_page_token": ""}})
        if p == "/product/202309/products/search":
            return httpx.Response(200, json={"code": 0, "data": {"products": [
                {"id": "17", "title": "Hộp mực", "status": "ACTIVATE",
                 "skus": [{"seller_sku": "ZZ-1", "price": {"sale_price": "149000"}, "inventory": [{"quantity": 3}]}]}],
                "next_page_token": ""}})
        return httpx.Response(404, json={"code": 404, "message": p})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tiktok_ket_noi_va_doc(db, owner, td):
    mk.save_app(db, owner, td.id, "TIKTOK", "6abc123def", "s" * 40)
    with pytest.raises(BusinessError) as e:
        mk.login_url(db, owner, td.id, "TIKTOK")
    assert "Service ID" in e.value.message
    mk.save_app(db, owner, td.id, "TIKTOK", "6abc123def", "", "7123456789")
    url = mk.login_url(db, owner, td.id, "TIKTOK")
    state = parse_qs(urlparse(url).query)["state"][0]
    assert url.startswith(mk.TIKTOK_AUTHORIZE)
    log = []
    http = _tiktok_api(log)
    conn = mk.finish_login(db, owner, "TIKTOK", state, "AUTH", http=http)
    assert (conn.shop_cipher, conn.shop_name) == ("ROW_abc", "Thành Đức Shop")
    mk.sync_one(db, conn, http, now=NOW)
    got = {o.ext_id: o for o in db.scalars(select(ErpOrder))}
    assert got["TT-576543210987654321"].net_revenue == 149000
    assert got["TT-576543210987654322"].status == "CHUA_CHOT"
    assert {m for m, *_ in log} <= {"GET", "POST"}
    assert all(p in ("/api/v2/token/get", "/authorization/202309/shops", "/order/202309/orders/search",
                     "/product/202309/products/search") for _, p, *_ in log)
    row = db.scalar(select(MarketplaceProduct))
    assert (row.sku, row.stock, mk.mismatch(row)) == ("ZZ-1", 3, "chưa ghép mã")


def test_nhan_vien_khong_ket_noi_duoc(db, owner, td, make_user):
    from app.clients import assign_member
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, nv.id, True)
    with pytest.raises(BusinessError):
        mk.save_app(db, nv, td.id, "SHOPEE", "2001234", "k" * 64)


def test_trang_san_va_tai_file(browser, owner, td):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/san")
    assert r.status_code == 200 and "Đọc file Shopee" in r.text and "/ket-noi/shopee/callback" in r.text
    data = _xlsx([SHOPEE_HEAD, ["2612110ABCDEF", "01/12/2026 10:20", "Hoàn thành", "", "TD-0045", 1, 1250000, "a"]])
    r = browser.post(f"/khach-hang/{td.id}/san/shopee/file", data={"csrf": browser.csrf(f"/khach-hang/{td.id}/san")},
                     files={"file": ("Order.all.xlsx", data)}, follow_redirects=True)
    assert r.status_code == 200 and "1 mới" in r.text
    assert "SP-2612110ABCDEF" in browser.get(f"/khach-hang/{td.id}/don-hang").text
