"""Growth OS Đợt 3 (D3-3, D3-4): khách hỏi + lượt đăng."""
from datetime import datetime, timezone

import pytest

from app import campaigns, content, leads, publications
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import Lead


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
    c = campaigns.create(db, owner, td.id, {"name": "136X tháng 1", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                            "end_date": "2027-02-07", "ref_code": "TD136X"},
                         FakeList({"product_ids": [str(p.id)]}))
    campaigns.save_plan(db, owner, c.id, {"message": "x", "schedule": "Tuần 1 | Web | Bài"})
    campaigns.approve_plan(db, owner, c.id)
    return c


def _at(day):
    return datetime(2027, *day, 3, 0, tzinfo=timezone.utc)


def test_ghi_khach_hoi_gan_chien_dich_theo_ma(db, owner, td, camp):
    lead = leads.record(db, owner, td.id, {"channel": "ZALO", "code_heard": " td136x ", "need": "hỏi giá 2 hộp"},
                        now=_at((1, 20)))
    assert lead.code == "L-2701-0001" and lead.campaign_id == camp.id and lead.evidence == "MA_GIOI_THIEU"
    lead2 = leads.record(db, owner, td.id, {"channel": "DIEN_THOAI", "code_heard": camp.code}, now=_at((3, 1)))
    assert lead2.code == "L-2703-0001" and lead2.evidence == "MA_CD"  # trong 30 ngày sau khi kết thúc
    late = leads.record(db, owner, td.id, {"channel": "ZALO", "code_heard": "TD136X"}, now=_at((3, 20)))
    assert late.campaign_id is None and late.evidence == ""  # quá hạn thì không gắn
    picked = leads.record(db, owner, td.id, {"channel": "FACEBOOK", "campaign_id": str(camp.id)}, now=_at((1, 21)))
    assert picked.campaign_id == camp.id and picked.evidence == "NHAN_VIEN"
    leads.set_status(db, owner, lead.id, "DA_BAO_GIA", quote="BG-0012")
    assert db.get(Lead, lead.id).erp_quote_id == "BG-0012"
    with pytest.raises(BusinessError):
        leads.set_status(db, owner, lead.id, "XYZ")


def test_khong_luu_so_dien_thoai(db, owner, td):
    with pytest.raises(BusinessError, match="số điện thoại"):
        leads.record(db, owner, td.id, {"channel": "ZALO", "need": "anh Nam 0909 123 456 hỏi mực"})
    with pytest.raises(BusinessError):
        leads.record(db, owner, td.id, {"channel": "MYSPACE"})


def test_luot_dang_tay_ghi_link(db, owner, td):
    item = content.create_item(db, owner, td.id, "Hộp mực 136X", "FACEBOOK", "2027-01-12")
    pub = publications.for_content(db, item, "DA_DANG", "Tuấn", url=publications.url_in(
        "đã đăng https://facebook.com/p/1)."), level=3)
    db.commit()
    assert pub.url == "https://facebook.com/p/1" and publications.of_content(db, item)[0].id == pub.id


def test_trang_khach_hoi(db, owner, td, camp, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/khach-hoi"
    assert "Ghi khách hỏi mới" in browser.get(page).text
    r = browser.submit(f"{page}/them", {"channel": "ZALO", "need": "gọi 0888304668"}, page=page)
    assert r.status_code == 400 and "số điện thoại" in r.text
    r = browser.submit(f"{page}/them", {"channel": "ZALO", "need": "hỏi mực 136X", "campaign_id": str(camp.id)},
                       page=page)
    assert r.status_code == 303
    html = browser.get(r.headers["location"]).text
    assert camp.code in html and "Nhân viên xác định" in html
    lead = db.query(Lead).one()
    r = browser.submit(f"/khach-hoi/{lead.id}/trang-thai", {"status": "DA_MUA", "erp_order_id": "DH-77"}, page=page)
    assert r.status_code == 303
    db.expire_all()
    assert db.get(Lead, lead.id).status == "DA_MUA"
