"""Growth OS Đợt 3 (D3-1, D3-5): chiến dịch, kế hoạch có phiên bản, tạm dừng, link theo dõi UTM + link ngắn."""
from urllib.parse import parse_qs, urlparse

import pytest

from app import campaigns as svc
from app import content
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import CampaignPlan, TrackingLink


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
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


@pytest.fixture
def product(db, owner, td):
    return psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "model": "136X"})


FORM = {"name": "Hộp mực 136X tháng 1", "goal": "DOANH_SO", "start_date": "2027-01-11", "end_date": "2027-02-07",
        "ref_code": "td136x", "kpi_khach_hoi": "10", "kpi_don": "4"}
PLAN = {"message": "Hộp mực thay thế cho HP M211/M236, in rõ, có chip.",
        "schedule": "Tuần 1 | Web | Bài giới thiệu\nTuần 1 | facebook | Bài quảng bá + link ngắn\nTuần 2 | Shopee | Đăng tin"}


def _campaign(db, owner, td, product):
    return svc.create(db, owner, td.id, FORM, FakeList({"channels": ["WEB", "FACEBOOK"], "product_ids": [str(product.id)]}))


def test_tao_chien_dich_tu_dat_ma_va_ma_gioi_thieu(db, owner, td, product):
    c = _campaign(db, owner, td, product)
    assert c.code == "C-2701-136X" and c.ref_code == "TD136X" and c.kpi == {"khach_hoi": 10, "don": 4}
    assert [p.ext_code for p in svc.products_of(db, c)] == ["TD-0045"]
    with pytest.raises(BusinessError, match="đã dùng"):  # mã giới thiệu trùng trong cùng khách
        svc.create(db, owner, td.id, {**FORM, "name": "Khác"}, FakeList({}))
    c2 = svc.create(db, owner, td.id, {**FORM, "ref_code": ""}, FakeList({"product_ids": [str(product.id)]}))
    assert c2.code == "C-2701-136X2"
    with pytest.raises(BusinessError):
        svc.create(db, owner, td.id, {**FORM, "end_date": "2027-01-01"}, FakeList({}))


def test_ke_hoach_phien_ban_duyet_tam_dung_ket_thuc(db, owner, td, product, make_user):
    c = _campaign(db, owner, td, product)
    with pytest.raises(BusinessError, match="Chưa có kế hoạch"):
        svc.approve_plan(db, owner, c.id)
    p1 = svc.save_plan(db, owner, c.id, PLAN)
    assert p1.plan["weeks"][1] == {"when": "Tuần 1", "channel": "FACEBOOK", "title": "Bài quảng bá + link ngắn"}
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        svc.approve_plan(db, staff, c.id)
    svc.approve_plan(db, owner, c.id)
    assert c.status == "DANG_CHAY" and svc.runnable(c)
    p2 = svc.save_plan(db, owner, c.id, {**PLAN, "message": "Bản 2"})
    assert svc.approved_plan(db, c).id == p1.id  # bản cũ vẫn hiệu lực tới khi duyệt bản mới
    svc.approve_plan(db, owner, c.id)
    assert db.get(CampaignPlan, p1.id).status == "HET_HIEU_LUC" and p2.status == "DA_DUYET"
    svc.set_paused(db, owner, c.id, True)
    assert c.status == "DANG_CHAY" and c.paused and not svc.runnable(c)
    svc.set_paused(db, owner, c.id, False)
    svc.close(db, owner, c.id)
    assert c.status == "KET_THUC"
    with pytest.raises(BusinessError):
        svc.save_plan(db, owner, c.id, PLAN)


def test_lich_sai_kenh_bi_chan():
    with pytest.raises(BusinessError, match="Kênh"):
        svc.parse_schedule("Tuần 1 | Myspace | bài")
    with pytest.raises(BusinessError):
        svc.parse_schedule("chỉ một cột")


def test_link_utm_chi_ve_web_khach_va_link_ngan_dem_luot(db, owner, td, product, browser):
    c = _campaign(db, owner, td, product)
    with pytest.raises(BusinessError, match="web của khách"):
        svc.create_link(db, owner, c.id, "FACEBOOK", "https://evil.example.com/x")
    with pytest.raises(BusinessError, match="kênh ngoài"):
        svc.create_link(db, owner, c.id, "WEB", "https://thanhduc.vn/x")
    link = svc.create_link(db, owner, c.id, "FACEBOOK", "https://www.thanhduc.vn/muc-136x?ref=1&utm_source=cu",
                           "Bài FB tuần 1", "Bài FB 1")
    q = parse_qs(urlparse(svc.full_url(link)).query)
    assert q == {"ref": ["1"], "utm_source": ["facebook"], "utm_medium": ["social"],
                 "utm_campaign": ["c-2701-136x"], "utm_content": ["bai-fb-1"]}
    r = browser.get(f"/r/{link.slug}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == svc.full_url(link)
    db.expire_all()
    assert db.get(TrackingLink, link.id).clicks == 1
    assert browser.get("/r/khongco", follow_redirects=False).status_code == 404


def test_trang_chien_dich(db, owner, td, product, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/chien-dich"
    assert "Tạo chiến dịch" in browser.get(page).text
    r = browser.post(f"/khach-hang/{td.id}/chien-dich/them",
                     data={**FORM, "channels": ["WEB", "FACEBOOK"], "product_ids": [str(product.id)],
                           "csrf": browser.csrf(page)}, follow_redirects=False)
    assert r.status_code == 303
    cid = int(r.headers["location"].split("/chien-dich/")[1].split("?")[0])
    detail = f"/chien-dich/{cid}"
    assert browser.submit(f"{detail}/ke-hoach", PLAN, page=detail).status_code == 303
    assert browser.submit(f"{detail}/duyet", {}, page=detail).status_code == 303
    html = browser.get(detail).text
    assert "Đang chạy" in html and "TD136X" in html and "TD-0045" in html
    r = browser.submit(f"{detail}/link", {"channel": "ZALO", "target_url": "https://thanhduc.vn/a"}, page=detail)
    assert r.status_code == 303 and "/r/" in browser.get(detail).text
