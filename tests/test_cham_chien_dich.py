"""Trợ lý phân tích (PR 2): chiến dịch hết hạn tự Kết thúc, phiếu chấm tạm → chốt, Chủ chọn Tiếp tục / Sửa / Dừng."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app import campaign_review, campaigns
from app.config import get_settings
from app.errors import BusinessError
from app.models import Attribution, Campaign, ErpOrder
from tests.test_tro_ly_phan_tich import FakeList, lead

TODAY = date(2027, 3, 8)


@pytest.fixture(autouse=True)
def fixed_day(engine, monkeypatch):
    for mod in ("app.campaign_review", "app.analyst"):
        monkeypatch.setattr(f"{mod}.today_vn", lambda: TODAY)
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)
    with engine.begin() as conn:
        conn.execute(text("truncate sync_state"))


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    from app.clients import ClientInput, create_client
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def make(db, owner, td, start, end, kpi=None, ref=""):
    from app import products as psvc
    p = psvc.save_manual(db, owner, td.id, {"ext_code": f"TD-{start:%m%d}", "name": "Hộp mực 136X", "model": "136X"})
    form = {"name": "Đẩy 136X", "goal": "DOANH_SO", "start_date": start.isoformat(), "end_date": end.isoformat(),
            "ref_code": ref}
    for k, v in (kpi or {}).items():
        form[f"kpi_{k}"] = str(v)
    c = campaigns.create(db, owner, td.id, form, FakeList({"channels": ["FACEBOOK", "GBP"], "product_ids": [str(p.id)]}))
    c = db.get(Campaign, c.id)
    c.status = "DANG_CHAY"
    db.commit()
    return c


def order(db, td, c, n, day, revenue=500000, status="XAC_NHAN"):
    o = ErpOrder(client_id=td.id, ext_id=f"DB-{n}", kind="DON", status=status, order_date=day, net_revenue=revenue)
    db.add(o)
    db.flush()
    db.add(Attribution(order_id=o.id, campaign_id=c.id, level="A_TRUC_TIEP", channel="FACEBOOK"))
    db.flush()


def test_het_han_cham_tam_roi_chot(db, owner, td):
    c = make(db, owner, td, TODAY - timedelta(days=30), TODAY - timedelta(days=2), kpi={"khach_hoi": 10, "don": 2})
    for i in range(12):
        lead(db, td, "MAPS" if i < 8 else "FACEBOOK", c.start_date + timedelta(days=i), status="DA_MUA", campaign=c)
    order(db, td, c, 1, c.start_date + timedelta(days=3))
    order(db, td, c, 2, c.start_date + timedelta(days=5))
    order(db, td, c, 3, c.start_date + timedelta(days=6), status="HUY")
    db.commit()
    out = campaign_review.run_all(db, TODAY)
    c = db.get(Campaign, c.id)
    assert [x.id for x in out["ket_thuc"]] == [c.id] and c.status == "KET_THUC"
    rv = c.review
    assert rv["state"] == "TAM" and rv["goi_y"] == "TIEP_TUC" and rv["so"]["don"] == 2 and rv["so"]["huy"] == 1
    assert rv["so"]["dat"] == {"khach_hoi": 1.2, "don": 1.0} and "Google Maps (8)" in rv["ly_do"]
    assert rv["chu"]["doanh_thu"] == 1000000 and "doanh_thu" not in rv["so"]
    later = TODAY + timedelta(days=13)
    out = campaign_review.run_all(db, later)
    assert [x.id for x in out["chot"]] == [c.id]
    assert db.get(Campaign, c.id).review["state"] == "CHOT"
    assert campaign_review.run_all(db, later)["chot"] == []   # đã chốt thì không chấm lại


def test_goi_y_sua_va_dung():
    base = {"khach_hoi": 4, "don": 1, "chi_tieu": {"khach_hoi": 10}, "dat": {"khach_hoi": 0.6}, "kenh": {},
            "viec_xong": 2, "viec_tong": 3}
    assert campaign_review.suggest(base, {})[0] == "SUA"
    assert campaign_review.suggest({**base, "dat": {"khach_hoi": 0.2}}, {})[0] == "DUNG"
    assert campaign_review.suggest({**base, "chi_tieu": {}, "dat": {}, "don": 0, "khach_hoi": 1}, {})[0] == "DUNG"
    assert campaign_review.suggest({**base, "chi_tieu": {}, "dat": {}, "don": 3}, {})[0] == "TIEP_TUC"
    pick, why, owner = campaign_review.suggest({**base, "dat": {"khach_hoi": 1.5}},
                                               {"lai": {"lai_dong_gop": -200000, "uoc_tinh": True}})
    assert pick == "SUA" and "đang lỗ" in owner and "-200.000đ" in owner and "lỗ" not in why


def test_ket_thuc_som_va_chot_tiep_tuc(db, owner, td, make_user):
    c = make(db, owner, td, TODAY - timedelta(days=10), TODAY + timedelta(days=20), kpi={"don": 1}, ref="TD136X")
    order(db, td, c, 1, TODAY - timedelta(days=2))
    db.commit()
    campaigns.close(db, owner, c.id)
    c = db.get(Campaign, c.id)
    assert c.review["state"] == "TAM" and c.review["dong"] == TODAY.isoformat()
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        campaign_review.decide(db, staff, c.id, "TIEP_TUC")
    with pytest.raises(BusinessError):
        campaign_review.decide(db, owner, c.id, "XYZ")
    c = campaign_review.decide(db, owner, c.id, "TIEP_TUC", "Chạy thêm 1 tháng")
    assert c.status == "DA_DANH_GIA" and c.review["quyet_dinh"] == "TIEP_TUC"
    nxt = db.get(Campaign, c.review["noi_tiep"])
    assert nxt.status == "NHAP" and nxt.kpi == {"don": 1} and nxt.channels == ["FACEBOOK", "GBP"]
    assert nxt.start_date == TODAY + timedelta(days=7) and campaigns.products_of(db, nxt)
    assert nxt.ref_code == "" and c.code in nxt.note
    with pytest.raises(BusinessError):
        campaign_review.decide(db, owner, c.id, "DUNG")


def test_trang_chien_dich_va_dieu_hanh(db, owner, td, browser):
    c = make(db, owner, td, TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    browser.login("tuan")
    html = browser.get(f"/chien-dich/{c.id}").text      # mở trang: hết hạn thì tự đóng + chấm tạm
    assert "Chấm cuối kỳ" in html and "Chấm tạm" in html and "Dừng hẳn" in html
    assert "chờ chốt đánh giá" in browser.get("/dieu-hanh").text
    r = browser.submit(f"/chien-dich/{c.id}/danh-gia", {"chon": "DUNG"}, page=f"/chien-dich/{c.id}")
    assert r.status_code == 303
    html = browser.get(f"/chien-dich/{c.id}").text
    assert "Đã chốt: Dừng hẳn" in html and "Đã đánh giá" in html


def test_n8n_bao_chien_dich_het_han(db, owner, td, browser, monkeypatch):
    c = make(db, owner, td, TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    out = browser.post("/n8n/lap-lich", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert f"/chien-dich/{c.id}#danh-gia" in out["tin"] and c.code in out["tin"]


def test_lai_dong_gop_chi_chu_thay(db, owner, td, monkeypatch, browser, make_user):
    from app.clients import assign_member
    c = make(db, owner, td, TODAY - timedelta(days=30), TODAY - timedelta(days=1), kpi={"don": 1})
    order(db, td, c, 1, TODAY - timedelta(days=5))
    db.commit()
    monkeypatch.setattr("app.profit.summary", lambda s, camp: {"ma": camp.code, "cua_so": {
        "7": {"lai_dong_gop": 50000}, "30": {"lai_dong_gop": -120000, "uoc_tinh": False, "cua_so_ngay": 30}}})
    campaign_review.run_all(db, TODAY)
    rv = db.get(Campaign, c.id).review
    assert rv["chu"]["lai"]["lai_dong_gop"] == -120000 and rv["goi_y"] == "SUA" and "đang lỗ" in rv["ly_do_chu"]
    staff = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, staff.id, True)
    browser.login("nhanvien")
    html = browser.get(f"/chien-dich/{c.id}").text
    assert "Chấm cuối kỳ" in html and "Lãi đóng góp" not in html and "đang lỗ" not in html and "Chốt đánh giá" not in html
