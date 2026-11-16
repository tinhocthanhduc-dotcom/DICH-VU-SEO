"""Đọc app quản lý qua /marketing/v1 (chỉ đọc): sản phẩm, tồn, nhóm biên, đơn + báo giá → quy thuộc chiến dịch."""
from datetime import datetime, timezone

import httpx
import pytest

from app import campaigns, erp_sync, leads
from app import products as psvc
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import AuditLog, ErpOrder, Product, SyncState


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


PRODUCTS = [{"code": "TD-0045", "name": "Hộp mực in 136X-W1360X", "group": "Hộp mực", "unit": "hộp", "sale_price": 200000,
             "price_includes_vat": False, "vat_rate": 8, "sale_price_with_vat": 216000, "warranty_months": 0,
             "active": True, "updated_at": "2026-11-16T09:12:03+07:00", "data_version": 3},
            {"code": "TD-0999", "name": "Mã cũ", "active": False, "updated_at": "2026-11-16T09:13:00+07:00"}]


def order(**kw):
    base = {"id": 11, "kind": "DON", "number": "DB-2701-0011", "status": "DA_GIAO", "date": "2027-01-13",
            "customer_hash": "abc123", "net_amount": 400000, "lines": [{"product_code": "TD-0045", "qty": 2,
                                                                        "net_amount": 400000}],
            "lead_source": "FACEBOOK", "campaign_code": None, "lead_ref": None, "web_order_ref": None, "quote_id": None,
            "confirmed": True, "delivered_net": 400000, "returned_net": 0, "cancelled_at": None, "version": 2,
            "updated_at": "2027-01-13T10:00:00+07:00"}
    return {**base, **kw}


class FakeErp:
    def __init__(self, orders):
        self.orders = orders
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path, dict(request.url.params)))
        assert request.method == "GET" and request.headers["Authorization"] == "Bearer tdai_test"
        path = request.url.path
        if path == "/marketing/v1/products":
            return httpx.Response(200, json={"items": PRODUCTS, "next_cursor": None})
        if path == "/marketing/v1/stock":
            return httpx.Response(200, json={"items": [{"code": "TD-0045", "available": 11}], "not_found": []})
        if path.endswith("/margin-band"):
            return httpx.Response(200, json={"code": "TD-0045", "band": "CAO"})
        if path == "/marketing/v1/orders":
            return httpx.Response(200, json={"items": self.orders, "next_cursor": None})
        return httpx.Response(404)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_api_key", "tdai_test")
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    return c


@pytest.fixture
def camp(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "model": "136X",
                                            "sale_price": "1250000"})
    c = campaigns.create(db, owner, td.id, {"name": "136X", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                            "end_date": "2027-02-07", "ref_code": "TD136X"},
                         FakeList({"product_ids": [str(p.id)]}))
    campaigns.save_plan(db, owner, c.id, {"message": "x", "schedule": "Tuần 1 | Web | Bài"})
    campaigns.approve_plan(db, owner, c.id)
    return c


def _http(fake):
    return httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": "Bearer tdai_test"})


def test_doc_san_pham_ton_nhom_bien_va_chuyen_ma_nhap_tay(db, owner, td, camp):
    fake = FakeErp([])
    res = erp_sync.run(db, owner, http=_http(fake))
    [p] = db.query(Product).filter_by(client_id=td.id).all()  # mã ngừng bán chưa từng có thì không thêm
    assert (p.source, p.name, p.sale_price, p.price_includes_vat, p.stock_available, p.margin_band) == \
        ("ERP", "Hộp mực in 136X-W1360X", 216000, True, 11, "CAO")
    assert p.model == "136X" and campaigns.products_of(db, camp)[0].id == p.id  # giữ model + chiến dịch
    assert res.converted == 1 and all(m == "GET" for m, _, _ in fake.calls)
    assert db.get(SyncState, f"erp:products:{td.id}").value["since"] == "2026-11-16T09:13:00+07:00"
    erp_sync.run(db, owner, http=_http(fake))
    assert fake.calls[-4][2]["updated_since"] == "2026-11-16T09:13:00+07:00"  # lượt sau đọc tăng dần


def test_doc_don_bao_gia_va_quy_thuoc(db, owner, td, camp):
    lead = leads.record(db, owner, td.id, {"channel": "ZALO", "code_heard": "TD136X"},
                        now=datetime(2027, 1, 12, 3, tzinfo=timezone.utc))
    rows = [
        order(id=5, kind="BAO_GIA", number="BG-0005", status="CHAP_NHAN", campaign_code="td136x", confirmed=False,
              delivered_net=0, updated_at="2027-01-12T09:00:00+07:00"),
        order(id=11, quote_id=5),                                              # từ báo giá có mã → A
        order(id=12, number="DB-0012", lead_ref=lead.code, lead_source=None),   # khách hỏi tự đọc mã → A
        order(id=13, number="DB-0013", confirmed=False, status="NHAP", delivered_net=0),   # chưa chốt
        order(id=14, number="DB-0014", status="DA_HUY", cancelled_at="2027-01-14T08:00:00+07:00"),
        order(id=15, number="DB-0015", campaign_code="TD136X", returned_net=150000),        # trả hàng
        order(id=16, number="DB-0016", lead_source="SHOPEE", web_order_ref="SP-1"),          # chỉ biết kênh
        order(id=17, number="DB-0017", lead_source="TIKTOK_SHOP", web_order_ref="SP-1"),     # trùng mã sàn
    ]
    erp_sync.run(db, owner, http=_http(FakeErp(rows)))
    got = {o.ext_id: o for o in db.query(ErpOrder).filter_by(client_id=td.id)}
    assert got["DB-2701-0011"].replaces_quote == "BG-0005"
    assert got["DB-2701-0011"].attribution.rule.startswith("TU_BAO_GIA")
    assert got["DB-0012"].attribution.level == "A_TRUC_TIEP" and got["DB-0012"].attribution.rule == "KHACH_HOI_CO_MA"
    assert got["DB-0013"].status == "CHUA_CHOT" and got["DB-0014"].status == "HUY"
    assert (got["DB-0015"].status, got["DB-0015"].refunded) == ("HOAN", 150000)
    assert got["DB-0016"].attribution.level == "C_KENH" and got["DB-0017"].web_order_ref == ""
    assert got["DB-0017"].source == "TIKTOK" and got["DB-2701-0011"].customer_hash == "abc123"
    from app import orders
    r7, _ = orders.report(db, camp, today=datetime(2027, 1, 15).date())
    # A: 0011 (400k) + 0012 (400k) + 0015 (400k − 150k trả); báo giá đã thành đơn không đếm; chưa chốt/hủy không tính.
    assert (r7["orders_a"], r7["revenue_a"], r7["quotes"]) == (3, 1050000, 0)
    # Đơn sửa bên ERP (vd. hủy) → lượt sau ghi đè đúng dòng, không thêm dòng mới.
    erp_sync.run(db, owner, http=_http(FakeErp([order(id=12, number="DB-0012", status="DA_HUY",
                                                      cancelled_at="2027-01-16T08:00:00+07:00")])))
    db.expire_all()
    assert db.query(ErpOrder).filter_by(ext_id="DB-0012").one().status == "HUY"


def test_loi_khoa_va_ban_thu(db, owner, td, monkeypatch):
    with pytest.raises(BusinessError, match="thu hồi"):
        erp_sync.run(db, owner, http=_http(lambda req: httpx.Response(401)))
    assert db.query(AuditLog).filter_by(action="erp.sync").count() == 0
    monkeypatch.setattr(get_settings(), "env", "staging")
    with pytest.raises(BusinessError, match="Bản thử"):
        erp_sync.run(db, owner, http=_http(FakeErp([])))
    monkeypatch.setattr(get_settings(), "env", "production")
    monkeypatch.setattr(get_settings(), "erp_api_key", "")
    with pytest.raises(BusinessError, match="ERP_API_KEY"):
        erp_sync.run(db, owner)


def test_nut_dong_bo_va_cong_n8n(db, owner, td, browser, monkeypatch):
    monkeypatch.setattr(erp_sync, "_client", lambda: _http(FakeErp([order()])))
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/don-hang"
    assert "Đồng bộ app quản lý ngay" in browser.get(page).text
    r = browser.submit(f"{page}/dong-bo", {}, page=page)
    assert r.status_code == 303 and "DB-2701-0011" in browser.get(r.headers["location"]).text
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is False
