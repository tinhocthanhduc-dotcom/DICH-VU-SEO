"""Growth OS Đợt 3 (D3-8): đơn / báo giá, quy thuộc 4 mức, đếm một lần, báo cáo cửa sổ 7/30 ngày."""
from datetime import date, datetime, timezone

import pytest

from app import campaigns, leads, orders
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ErpOrder


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


@pytest.fixture
def camp(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "model": "136X"})
    c = campaigns.create(db, owner, td.id, {"name": "136X", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                            "end_date": "2027-02-07", "ref_code": "TD136X"},
                         FakeList({"product_ids": [str(p.id)]}))
    campaigns.save_plan(db, owner, c.id, {"message": "x", "schedule": "Tuần 1 | Web | Bài"})
    campaigns.approve_plan(db, owner, c.id)
    return c


def _order(db, owner, td, **kw):
    form = {"ma": "DH-1", "loai": "DON", "trang_thai": "XAC_NHAN", "ngay": "2027-01-13", "doanh_thu": "1.250.000", **kw}
    return orders.save(db, owner, td.id, form)


def test_bon_muc_quy_thuoc(db, owner, td, camp):
    a = _order(db, owner, td, ma="DH-A", ma_cd="td136x")
    assert (a.attribution.level, a.attribution.campaign_id, a.net_revenue) == ("A_TRUC_TIEP", camp.id, 1250000)
    lead = leads.record(db, owner, td.id, {"channel": "FACEBOOK", "campaign_id": str(camp.id)},
                        now=datetime(2027, 1, 12, 3, tzinfo=timezone.utc))
    b = _order(db, owner, td, ma="DH-B", ma_khach_hoi=lead.code)
    assert (b.attribution.level, b.attribution.rule) == ("B_QUY_TAC", "KHACH_HOI_NHAN_VIEN")
    c = _order(db, owner, td, ma="DH-C", nguon="SHOPEE")
    assert (c.attribution.level, c.attribution.campaign_id, c.attribution.channel) == ("C_KENH", None, "SHOPEE")
    d = _order(db, owner, td, ma="DH-D")
    assert d.attribution.level == "D_CHUA_RO"
    # Mã chiến dịch ngoài thời gian (quá 30 ngày sau kết thúc) thì không gán.
    late = _order(db, owner, td, ma="DH-L", ma_cd="TD136X", ngay="2027-04-01")
    assert late.attribution.level == "D_CHUA_RO"


def test_khach_hoi_ghi_so_don_sau_thi_tinh_lai(db, owner, td, camp):
    o = _order(db, owner, td, ma="DH-9")
    assert o.attribution.level == "D_CHUA_RO"
    lead = leads.record(db, owner, td.id, {"channel": "ZALO", "code_heard": "TD136X"},
                        now=datetime(2027, 1, 12, 3, tzinfo=timezone.utc))
    leads.set_status(db, owner, lead.id, "DA_MUA", order="DH-9")
    db.refresh(o)
    assert (o.attribution.level, o.attribution.rule) == ("A_TRUC_TIEP", "KHACH_HOI_CO_MA")


def test_bao_gia_thanh_don_huy_hoan_va_bao_cao(db, owner, td, camp):
    _order(db, owner, td, ma="BG-1", loai="BAO_GIA", ma_cd="TD136X")
    o = _order(db, owner, td, ma="DH-2", thay_bao_gia="BG-1", doanh_thu="2000000")
    assert o.attribution.level == "A_TRUC_TIEP" and o.attribution.rule.startswith("TU_BAO_GIA")
    _order(db, owner, td, ma="BG-2", loai="BAO_GIA", ma_cd="TD136X")  # báo giá chưa thành đơn
    _order(db, owner, td, ma="DH-3", ma_cd="TD136X", trang_thai="HUY")
    _order(db, owner, td, ma="DH-4", ma_cd="TD136X", trang_thai="HOAN", doanh_thu="1000000", hoan="400000")
    r7, r30 = orders.report(db, camp, today=date(2027, 1, 15))
    assert r7["state"] == "CHUA_DU" and r7["quotes"] == 1  # BG-1 đã thành đơn nên không đếm
    assert r7["orders_a"] == 2 and r7["revenue_a"] == 2000000 + 600000  # hủy loại, hoàn trừ phần hoàn
    assert r7["cancelled"] == 1 and r7["refunded"] == 400000
    assert orders.report(db, camp, today=date(2027, 1, 20))[0]["state"] == "TAM_TINH"
    assert orders.report(db, camp, today=date(2027, 3, 1))[0]["state"] == "DU"
    # Đơn web/sàn chỉ tính một lần.
    _order(db, owner, td, ma="DH-5", ma_don_web="WEB-881")
    with pytest.raises(BusinessError, match="một lần"):
        _order(db, owner, td, ma="DH-6", ma_don_web="WEB-881")


def test_csv_khong_nhan_gia_von_va_bam_khach(db, owner, td, camp):
    with pytest.raises(BusinessError, match="giá vốn"):
        orders.import_csv(db, owner, td.id, "ma,ngay,doanh_thu,gia_von\nDH-1,2027-01-13,100,50")
    n = orders.import_csv(db, owner, td.id, "ma,loai,ngay,doanh_thu,ma_cd,khach\n"
                                            "DH-7,DON,13/01/2027,1250000,TD136X,0909 123 456\n"
                                            "DH-8,DON,14/01/2027,900000,,+84909123456\n")
    assert n == 2
    a, b = db.query(ErpOrder).order_by(ErpOrder.ext_id).all()
    assert a.customer_hash == b.customer_hash and "0909" not in a.customer_hash  # cùng khách, không lưu SĐT
    with pytest.raises(BusinessError, match="Dòng 3"):
        orders.import_csv(db, owner, td.id, "ma,ngay\nDH-9,2027-01-13\nDH-10,hôm qua")
    assert db.query(ErpOrder).count() == 2  # lỗi một dòng thì không ghi dòng nào


def test_trang_don_hang_va_bao_cao_chien_dich(db, owner, td, camp, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/don-hang"
    assert "Ghi một báo giá / đơn" in browser.get(page).text
    r = browser.submit(f"{page}/them", {"ma": "DH-1", "loai": "DON", "trang_thai": "XAC_NHAN", "ngay": "2027-01-13",
                                        "doanh_thu": "1250000", "ma_cd": "TD136X"}, page=page)
    assert r.status_code == 303 and camp.code in browser.get(r.headers["location"]).text
    assert browser.submit(f"{page}/dan-csv", {"csv": "x"}, page=page).status_code == 400
    html = browser.get(f"/chien-dich/{camp.id}").text
    assert "Kết quả theo cửa sổ" in html and "1.250.000" in html and "không chứng minh" in html
