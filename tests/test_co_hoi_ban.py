"""Cơ hội bán hàng (PRD 5.2): tồn chậm, biên tốt từ số app quản lý; tối đa 5 đề xuất; Bỏ qua / Đã làm; chỉ Chủ thấy biên."""
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import text

from app import campaigns, sales_opps
from app.clients import ClientInput, assign_member, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import ErpOrder, Product, SalesOpportunity

TODAY = date(2027, 3, 1)


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def clean_state(engine, monkeypatch):
    monkeypatch.setattr(sales_opps, "today_vn", lambda: TODAY)
    with engine.begin() as conn:
        conn.execute(text("truncate sync_state"))


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def prod(db, td, code, stock, price=200000, band=None, unit="hộp", **kw):
    p = Product(client_id=td.id, source="ERP", ext_code=code, name=f"Hàng {code}", unit=unit, sale_price=price,
                stock_available=stock, margin_band=band, **kw)
    db.add(p)
    db.flush()
    return p


def sold(db, td, n, code, qty, price=200000, day=TODAY - timedelta(days=10), status="XAC_NHAN"):
    db.add(ErpOrder(client_id=td.id, ext_id=f"DB-{n}", kind="DON", status=status, order_date=day,
                    net_revenue=qty * price, lines=[{"ma": code, "sl": qty, "tien": qty * price}], source_system="ERP"))
    db.flush()


@pytest.fixture
def data(db, td):
    prod(db, td, "TD-SLOW", 24, band="AM")          # tồn 24, 90 ngày bán 3 → 720 ngày
    prod(db, td, "TD-DEAD", 10)                     # tồn 10, không bán cái nào
    prod(db, td, "TD-FAST", 5)                      # bán nhanh: không phải tồn chậm
    prod(db, td, "TD-GOOD", 20, band="CAO")         # biên cao, bán đều
    prod(db, td, "TD-ZERO", 0, band="CAO")          # biên cao nhưng hết hàng
    sold(db, td, 1, "TD-SLOW", 3)
    sold(db, td, 2, "TD-FAST", 20)
    sold(db, td, 3, "TD-GOOD", 14, price=500000)
    sold(db, td, 4, "TD-ZERO", 5)
    sold(db, td, 5, "TD-GOOD", 99, status="CHUA_CHOT")  # đơn chưa chốt không tính
    sold(db, td, 6, "TD-FAST", 1, day=TODAY - timedelta(days=120))  # đơn cũ: chỉ cho biết dữ liệu đủ dài
    db.commit()


def _new(db, td):
    return {(o.kind, o.key): o for o in db.query(SalesOpportunity).filter_by(client_id=td.id, status="MOI")}


def test_ton_cham_va_bien_tot(db, td, data):
    res = sales_opps.scan(db, td, today=TODAY)
    got = _new(db, td)
    assert set(got) == {("TON_CHAM", "TD-SLOW"), ("TON_CHAM", "TD-DEAD"), ("BIEN_TOT", "TD-GOOD")} and res.found == 3
    slow = got[("TON_CHAM", "TD-SLOW")]
    assert "Tồn 24 hộp, 90 ngày qua bán 3" in slow.reason and "2 năm" in slow.reason.replace("2,0 năm", "2 năm")
    assert slow.numbers["ngay_het"] == 720 and slow.numbers["bien"] == "AM"
    assert "không bán được cái nào" in got[("TON_CHAM", "TD-DEAD")].reason
    good = got[("BIEN_TOT", "TD-GOOD")]
    assert "bán 14 hộp" in good.reason and "7 triệu" in good.reason and "Chưa nằm trong chiến dịch" in good.reason


def test_chua_du_du_lieu_don_thi_chua_xet_ton_cham(db, td):
    prod(db, td, "TD-SLOW", 24)
    sold(db, td, 1, "TD-SLOW", 1, day=TODAY - timedelta(days=20))
    db.commit()
    res = sales_opps.scan(db, td, today=TODAY)
    assert res.found == 0 and any("cần đủ 60 ngày" in n for n in res.notes)


def test_toi_da_5_luan_phien_va_san_pham_dang_co_chien_dich(db, owner, td, data):
    for i in range(6):
        prod(db, td, f"TD-S{i}", 50 + i)
    p = db.query(Product).filter_by(client_id=td.id, ext_code="TD-GOOD").one()
    db.commit()
    assert len(_pick := sales_opps._pick(
        sales_opps.candidates(db, td, TODAY, sales_opps.ScanResult()), set())) == 5 and _pick[0].kind == "BIEN_TOT"
    campaigns.create(db, owner, td.id, {"name": "Đẩy hàng tốt", "goal": "LOI_NHUAN", "start_date": "2027-03-01",
                                        "end_date": "2027-03-28"}, FakeList({"product_ids": [str(p.id)]}))
    sales_opps.scan(db, td, today=TODAY)
    got = _new(db, td)
    assert len(got) == 5 and all(k == "TON_CHAM" for k, _ in got)  # mã đang có chiến dịch thì không đề xuất


def test_bo_qua_an_4_tuan_va_quet_lai(db, owner, td, data):
    sales_opps.scan(db, td, today=TODAY)
    o = _new(db, td)[("TON_CHAM", "TD-DEAD")]
    sales_opps.decide(db, owner, td.id, o.id, "BO_QUA")
    with pytest.raises(Exception):
        sales_opps.decide(db, owner, td.id, o.id, "DA_LAM")  # đã xử lý
    sales_opps.scan(db, td, today=TODAY + timedelta(days=7))
    db.refresh(o)
    assert o.status == "BO_QUA" and ("TON_CHAM", "TD-DEAD") not in _new(db, td)
    o.snooze_until = TODAY  # hết 4 tuần
    db.commit()
    sales_opps.scan(db, td, today=TODAY + timedelta(days=1))
    db.refresh(o)
    assert o.status == "MOI" and o.decided_by == ""
    # Bán hết hàng tồn: quét lại thì đề xuất không còn đúng.
    db.query(Product).filter_by(client_id=td.id, ext_code="TD-DEAD").one().stock_available = 0
    db.commit()
    sales_opps.scan(db, td, today=TODAY + timedelta(days=1))
    db.refresh(o)
    assert o.status == "HET"


def test_hoi_nhom_bien_cho_ma_dang_xet(db, td, data, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_api_key", "tdai_test")
    monkeypatch.setattr(get_settings(), "erp_client_code", td.code)
    db.query(Product).filter_by(client_id=td.id, ext_code="TD-FAST").one().margin_band = None
    db.commit()
    asked = []

    def fake(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"band": "CAO"})
    http = httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake))
    sales_opps.scan(db, td, today=TODAY, http=http)
    assert "/marketing/v1/products/TD-FAST/margin-band" in asked
    assert ("BIEN_TOT", "TD-FAST") in _new(db, td)  # TD-FAST bán chạy, giờ biết biên Cao


def test_trang_chu_va_nhan_vien(db, owner, td, data, make_user, browser):
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, nv.id, True)
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/co-hoi-ban"
    assert "Chưa quét lần nào" in browser.get(page).text
    r = browser.submit(f"{page}/quet", {}, page=page)
    assert r.status_code == 303
    html = browser.get(r.headers["location"]).text
    assert "Đã quét: 3 đề xuất" in html and "TD-GOOD" in html and "đang lỗ" in html
    o = _new(db, td)[("TON_CHAM", "TD-SLOW")]
    r = browser.submit(f"{page}/da-lam", {"ma": str(o.id)}, page=page)
    assert r.status_code == 303 and "Đã xử lý 8 tuần" in browser.get(page).text
    browser.post("/dang-xuat")
    browser.cookies.clear()
    browser.login("nhanvien")
    html = browser.get(page).text
    assert "TD-DEAD" in html and "TD-GOOD" not in html and "Quét ngay" not in html and "đang lỗ" not in html
    good = _new(db, td)[("BIEN_TOT", "TD-GOOD")]
    assert browser.submit(f"{page}/bo-qua", {"ma": str(good.id)}, page=page).status_code == 404
    assert browser.submit(f"{page}/quet", {}, page=page).status_code == 403


def test_n8n_thu_hai_bao_co_hoi(db, td, data, browser, monkeypatch, owner):
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    out = browser.post("/n8n/lap-lich", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["co_tin"] and f"/khach-hang/{td.id}/co-hoi-ban" in out["tin"] and "3 đề xuất" in out["tin"]


def test_ban_kem(db, td):
    prod(db, td, "TD-MAY", 5, price=3000000, unit="máy")
    prod(db, td, "TD-MUC", 40)
    prod(db, td, "TD-CAP", 0)  # hết hàng: không gợi ý bán kèm
    for i in range(10):  # 10 đơn máy in, 4 đơn kèm mực, 3 đơn kèm cáp; 30 đơn mực lẻ
        lines = [{"ma": "TD-MAY", "sl": 1, "tien": 3000000}]
        if i < 4:
            lines.append({"ma": "TD-MUC", "sl": 1, "tien": 200000})
        if i < 3:
            lines.append({"ma": "TD-CAP", "sl": 1, "tien": 50000})
        db.add(ErpOrder(client_id=td.id, ext_id=f"DM-{i}", kind="DON", status="XAC_NHAN",
                        order_date=TODAY - timedelta(days=30), lines=lines, source_system="ERP"))
    for i in range(30):
        sold(db, td, 100 + i, "TD-MUC", 1, day=TODAY - timedelta(days=100 + i))
    db.commit()
    sales_opps.scan(db, td, today=TODAY)
    got = _new(db, td)
    pair = got[("BAN_KEM", "TD-MAY+TD-MUC")]  # máy là mã chính dù mực bán nhiều đơn hơn
    assert "10 đơn mua TD-MAY, 4 đơn trong đó mua kèm TD-MUC (40%)" in pair.reason
    assert not any(k[0] == "BAN_KEM" and "TD-CAP" in k[1] for k in got)


def test_tao_chien_dich_nhap_tu_de_xuat(db, owner, td, data, browser):
    sales_opps.scan(db, td, today=TODAY)
    o = _new(db, td)[("TON_CHAM", "TD-SLOW")]
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/co-hoi-ban"
    assert "Tạo chiến dịch nháp" in browser.get(page).text
    r = browser.submit(f"{page}/tao-chien-dich", {"ma": str(o.id)}, page=page)
    assert r.status_code == 303 and r.headers["location"].startswith("/chien-dich/")
    db.refresh(o)
    c = o.campaign
    assert o.status == "DA_TAO_CD" and c.status == "NHAP" and c.goal == "GIAI_PHONG_TON"
    assert c.start_date == date(2027, 3, 8) and c.end_date == date(2027, 4, 4) and "720" not in c.name
    assert [p.ext_code for p in campaigns.products_of(db, c)] == ["TD-SLOW"] and "Tồn 24 hộp" in c.note
    assert "Đã tạo chiến dịch" in browser.get(page).text
    # Mã đã vào chiến dịch thì lượt quét sau không đề xuất lại.
    sales_opps.scan(db, td, today=TODAY + timedelta(days=7))
    assert ("TON_CHAM", "TD-SLOW") not in _new(db, td)


def test_ban_lai_doc_so_dem_app_quan_ly(db, owner, td, data, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_api_key", "tdai_test")
    monkeypatch.setattr(get_settings(), "erp_client_code", td.code)
    state = {"ink": 404}

    def fake(request):
        if request.url.path == "/marketing/v1/ink-rhythm/summary":
            if state["ink"] == 404:
                return httpx.Response(404)
            return httpx.Response(200, json={"goi": 18, "sap": 7, "hen": 3, "xong_tuan": 5,
                                             "list_path": "/khach-hang/nhac-muc"})
        return httpx.Response(200, json={"band": None})
    http = httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake))
    res = sales_opps.scan(db, td, today=TODAY, http=http)
    assert ("BAN_LAI", "MUC") not in _new(db, td) and not res.notes  # cổng chưa có: lặng lẽ bỏ qua
    state["ink"] = 200
    sales_opps.scan(db, td, today=TODAY, http=http)
    o = _new(db, td)[("BAN_LAI", "MUC")]
    assert "18 khách đã quá nhịp" in o.reason and "7 khách sắp đến hạn" in o.reason
    assert o.numbers["link"] == "https://quanlythanhduc.com/khach-hang/nhac-muc" and o.codes == []
    with pytest.raises(BusinessError, match="không tạo chiến dịch"):
        sales_opps.create_campaign(db, owner, td.id, o.id)
