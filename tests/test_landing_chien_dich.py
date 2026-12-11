"""Landing page chiến dịch: máy soạn nháp, luật cứng, Chủ duyệt, đẩy lên web dạng nháp, kiểm đã đăng + link theo dõi."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import campaign_landing as lp
from app import campaigns
from app import content
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.main import app
from app.models import Campaign, TrackingLink

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ANSWER = json.dumps({
    "tieu_de": "Hộp mực HP 136X giao tận nơi", "mo_ta": "Mực in rõ cho máy HP M211.",
    "loi_ich": ["Thợ có mặt trong ngày", "Chỉ 99k một hộp", "In khoảng 2.6k trang", "Xuất hóa đơn VAT"],
    "hoi_dap": [{"hoi": "Có hóa đơn không?", "dap": "Có."}, {"hoi": "Bao lâu tới?", "dap": "Có mặt sau 30 phút."}],
    "noi_dung": ["## Vì sao chọn 136X", "Hộp mực chính hãng, in <rõ> nét."]}, ensure_ascii=False)


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1",
                                             website="https://thanhduc.vn"))
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "app", "mat-khau-ung-dung")
    return c


@pytest.fixture
def camp(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực HP 136X", "model": "136X",
                                            "sale_price": "1250000"})
    return campaigns.create(db, owner, td.id, {"name": "Hộp mực 136X tháng 1", "goal": "DOANH_SO",
                                               "start_date": "2027-01-11", "end_date": "2027-02-07", "ref_code": "TD136X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB", "FACEBOOK"]}))


class FakeWeb:
    def __init__(self):
        self.pages, self.calls = {}, []

    def handler(self, request: httpx.Request):
        self.calls.append((request.method, request.url.path))
        path = request.url.path
        if request.method == "POST" and path.endswith("/wp/v2/pages"):
            body = json.loads(request.content)
            pid = 900 + len(self.pages)
            self.pages[pid] = {**body, "id": pid, "link": f"https://thanhduc.vn/?page_id={pid}"}
            return httpx.Response(201, json=self.pages[pid])
        if "/wp/v2/pages/" in path:
            pid = int(path.rsplit("/", 1)[1])
            if pid not in self.pages:
                return httpx.Response(404, json={"code": "rest_post_invalid_id", "message": "x"})
            if request.method == "POST":
                self.pages[pid].update(json.loads(request.content))
            return httpx.Response(200, json=self.pages[pid])
        return httpx.Response(404, json={})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def test_luat_cung():
    for bad in ["Chỉ 150.000đ", "Giá từ 99k", "giá: 120", "2 triệu/tháng", "Có mặt sau 30 phút", "trong 2 giờ",
                "có mặt trong 24h", "Rẻ nhất Bình Tân", "Dịch vụ số 1", "Uy tín hàng đầu"]:
        assert lp.blocked(bad), bad
    for good in ["Thợ có mặt trong ngày", "In khoảng 2.6k trang", "10 năm kinh nghiệm", "Canon 3500 trang",
                 "Bảo hành 12 tháng", "Giá báo theo số lượng"]:
        assert lp.blocked(good) == "", good
    # 11/12/2026 anh bỏ quy tắc giấu giá: thương hiệu cho ghi giá thì chỉ còn chặn hứa phút/giờ và so sánh tuyệt đối.
    for ok in ["Chỉ 150.000đ", "Giá từ 99k", "2 triệu/tháng"]:
        assert lp.blocked(ok, allow_price=True) == "", ok
    for bad in ["Có mặt sau 30 phút", "Rẻ nhất Bình Tân"]:
        assert lp.blocked(bad, allow_price=True), bad


def _cam_gia(db, owner, td):
    from app.clients import save_brand
    save_brand(db, owner, td.id, {"forbidden": "Không nêu giá"})
    db.refresh(td)


def test_may_soan_ghi_gia_ban_that(db, owner, camp, td):
    lp.request_ai(db, owner, camp.id, "claude")
    [job] = lp.take(db, "claude")
    assert "giá bán 1.250.000 đ (đã gồm VAT)" in job["lenh"] and "giá chỉ được ghi đúng giá bán" in job["lenh"]
    assert lp.submit(db, camp.id, ANSWER)["ok"] is True
    db.expire_all()
    d = lp.data_of(db.get(Campaign, camp.id))
    assert "Chỉ 99k một hộp" in d["loi_ich"] and len(db.get(Campaign, camp.id).landing["warn"]) == 1


def test_may_soan_bo_dong_vi_pham(db, owner, camp, td):
    _cam_gia(db, owner, td)
    lp.request_ai(db, owner, camp.id, "claude")
    with pytest.raises(BusinessError, match="đang soạn"):
        lp.request_ai(db, owner, camp.id, "claude")
    with TestClient(app) as api:
        assert api.get("/ai/landing/viec?may=codex", headers=KEY).json() == []
        [job] = api.get("/ai/landing/viec?may=claude", headers=KEY).json()
        assert job["loai"] == "LANDING_CD" and "Hộp mực HP 136X" in job["lenh"]
        assert "1250000" not in job["lenh"] and "1.250.000" not in job["lenh"]
        assert "có mặt trong ngày" in job["lenh"]
        r = api.post(f"/ai/landing/viec/{camp.id}/tra-loi", headers=KEY, json={"tra_loi": "Đây:\n" + ANSWER})
        assert r.json()["ok"] is True
    db.expire_all()
    c = db.get(Campaign, camp.id)
    d = lp.data_of(c)
    assert c.landing["status"] == "NHAP" and c.landing["ai"]["status"] == "XONG"
    assert d["loi_ich"] == ["Thợ có mặt trong ngày", "In khoảng 2.6k trang", "Xuất hóa đơn VAT"]
    assert d["hoi_dap"] == [{"hoi": "Có hóa đơn không?", "dap": "Có."}]
    assert len(c.landing["warn"]) == 2 and d["slug"] == "hop-muc-136x-thang-1" and d["index"] is False
    assert lp.page_html(d) == "<h2>Vì sao chọn 136X</h2>\n<p>Hộp mực chính hãng, in &lt;rõ&gt; nét.</p>"


def test_tra_loi_hong_thi_bao_loi(db, owner, camp):
    lp.request_ai(db, owner, camp.id, "codex")
    lp.take(db, "codex")
    assert lp.submit(db, camp.id, json.dumps({"tieu_de": "Rẻ nhất", "loi_ich": ["a"]}))["ok"] is False
    db.expire_all()
    c = db.get(Campaign, camp.id)
    assert c.landing["ai"]["status"] == "LOI" and not c.landing.get("data")


def test_nguoi_nhap_vi_pham_thi_bao_ngay(db, owner, camp, td):
    lp.save(db, owner, camp.id, {"tieu_de": "Nạp mực", "loi_ich": "Chỉ 99k\nNhanh"})  # cho ghi giá: lưu được
    _cam_gia(db, owner, td)
    with pytest.raises(BusinessError, match="có giá tiền"):
        lp.save(db, owner, camp.id, {"tieu_de": "Nạp mực", "loi_ich": "Chỉ 99k\nNhanh"})
    with pytest.raises(BusinessError, match="dấu \\|"):
        lp.save(db, owner, camp.id, {"tieu_de": "Nạp mực", "loi_ich": "A\nB", "hoi_dap": "không có gạch"})


def test_duyet_day_nhap_kiem_dang(db, owner, make_user, camp):
    web = FakeWeb()
    lp.save(db, owner, camp.id, {"tieu_de": "Hộp mực 136X tận nơi", "mo_ta": "Gọi là có.", "loi_ich": "Có mặt trong ngày\nHóa đơn VAT",
                                 "hoi_dap": "Có hóa đơn? | Có.", "noi_dung": "Đoạn một", "slug": "Hộp Mực 136X!"})
    with pytest.raises(BusinessError, match="Duyệt landing trước"):
        lp.push(db, owner, camp.id, http=web.client())
    editor = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        lp.approve(db, editor, camp.id)
    lp.approve(db, owner, camp.id)
    c = lp.push(db, owner, camp.id, http=web.client())
    [page] = web.pages.values()
    assert page["status"] == "draft" and page["slug"] == "hop-muc-136x" and page["title"] == "Hộp mực 136X tận nơi"
    meta = json.loads(page["meta"]["_tdt_lp"])
    assert meta["ma"] == camp.code and meta["ref"] == "TD136X" and meta["san_pham"] == ["TD-0045"]
    assert meta["ket_thuc"] == "2027-02-07" and meta["index"] is False and meta["hoi_dap"] == [{"hoi": "Có hóa đơn?", "dap": "Có."}]
    assert c.landing["status"] == "DA_DAY" and c.landing["wp_id"] == 900 and c.landing["warn"] == []
    assert "post=900&action=edit" in lp.edit_url(c, "https://thanhduc.vn")

    # Sửa sau khi đẩy: phải duyệt lại; đẩy lại thì sửa đúng trang nháp cũ, không tạo trang mới.
    lp.save(db, owner, camp.id, {**lp.form_text(c), "tieu_de": "Hộp mực 136X giao trong ngày"})
    with pytest.raises(BusinessError, match="Duyệt landing trước"):
        lp.push(db, owner, camp.id, http=web.client())
    lp.approve(db, owner, camp.id)
    lp.push(db, owner, camp.id, http=web.client())
    assert len(web.pages) == 1 and web.pages[900]["title"] == "Hộp mực 136X giao trong ngày"

    with pytest.raises(BusinessError, match="vẫn là bản nháp"):
        lp.check_live(db, owner, camp.id, http=web.client())
    web.pages[900].update(status="publish", link="https://thanhduc.vn/hop-muc-136x/")
    c, made = lp.check_live(db, owner, camp.id, http=web.client())
    assert made == 3 and c.landing["status"] == "DA_DANG" and c.landing["link"] == "https://thanhduc.vn/hop-muc-136x/"
    links = db.query(TrackingLink).filter_by(campaign_id=camp.id).all()
    assert sorted(x.channel for x in links) == ["FACEBOOK", "GBP", "ZALO"]
    assert all(x.utm["utm_campaign"] == camp.code.lower() for x in links)
    assert lp.check_live(db, owner, camp.id, http=web.client())[1] == 0  # không tạo trùng

    # Trang đã đăng: app không sửa, không đẩy đè.
    with pytest.raises(BusinessError, match="đã đăng"):
        lp.save(db, owner, camp.id, lp.form_text(c))


def test_doi_san_pham_sau_duyet_phai_duyet_lai(db, owner, td, camp):
    web = FakeWeb()
    lp.save(db, owner, camp.id, {"tieu_de": "136X", "loi_ich": "A\nB"})
    lp.approve(db, owner, camp.id)
    p2 = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0046", "name": "Hộp mực 137A", "model": "137A"})
    c = db.get(Campaign, camp.id)
    campaigns.update_info(db, owner, camp.id, {"name": c.name, "goal": c.goal, "start_date": "2027-01-11",
                                               "end_date": "2027-02-07", "ref_code": "TD136X"},
                          FakeList({"product_ids": [str(p2.id)], "channels": ["WEB"]}))
    with pytest.raises(BusinessError, match="đã đổi sau khi duyệt"):
        lp.push(db, owner, camp.id, http=web.client())
    assert web.pages == {}


def test_trang_web_da_dang_thi_khong_ghi_de(db, owner, camp):
    web = FakeWeb()
    lp.save(db, owner, camp.id, {"tieu_de": "136X", "loi_ich": "A\nB"})
    lp.approve(db, owner, camp.id)
    lp.push(db, owner, camp.id, http=web.client())
    web.pages[900]["status"] = "publish"
    with pytest.raises(BusinessError, match="không ghi đè"):
        lp.push(db, owner, camp.id, http=web.client())


def test_man_hinh_chien_dich(db, owner, camp, browser):
    browser.login("tuan")
    page = f"/chien-dich/{camp.id}"
    html = browser.get(page).text
    assert "Landing page" in html and "Nhờ máy soạn landing" in html
    r = browser.submit(f"{page}/landing", {"tieu_de": "Hộp mực 136X", "loi_ich": "A\nB", "slug": "hop-muc-136x"}, page=page)
    assert r.status_code == 303
    html = browser.get(page).text
    assert "Duyệt landing" in html and "Bản nháp" in html
    r = browser.submit(f"{page}/landing", {"tieu_de": "Rẻ nhất", "loi_ich": "A\nB"}, page=page)
    assert r.status_code == 400 and "so sánh tuyệt đối" in r.text


def test_dang_cong_khai_luon(db, owner, camp):
    web = FakeWeb()
    lp.save(db, owner, camp.id, {"tieu_de": "Hộp mực 136X tận nơi", "mo_ta": "Gọi là có.", "loi_ich": "Có mặt trong ngày\nHóa đơn VAT",
                                 "hoi_dap": "Có hóa đơn? | Có.", "noi_dung": "Đoạn một"})
    lp.approve(db, owner, camp.id)
    c = lp.push(db, owner, camp.id, http=web.client(), publish=True)
    [page] = web.pages.values()
    assert page["status"] == "publish" and c.landing["status"] == "DA_DANG" and c.landing["link"]
    links = db.query(TrackingLink).filter_by(campaign_id=camp.id).all()
    assert sorted(x.channel for x in links) == ["FACEBOOK", "GBP", "ZALO"]


def test_bang_chien_dich_co_cot_landing(db, owner, td, camp, browser):
    """Anh xem tất cả landing trên bảng Chiến dịch: trạng thái + link mở trang (26/11/2026)."""
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/chien-dich"
    html = browser.get(page).text
    assert "<th>Landing</th>" in html and "Chưa có" in html
    camp.landing = {"status": "DA_DANG", "link": "https://thanhduc.vn/hop-muc-136x/", "wp_id": 5}
    db.commit()
    html = browser.get(page).text
    assert "Đang chạy trên web" in html and 'href="https://thanhduc.vn/hop-muc-136x/"' in html
    assert f'/chien-dich/{camp.id}#landing' in html


def test_ke_hoach_chien_dich_ghi_gia_ban_that(db, owner, camp, td):
    from app import campaign_ai
    text = campaign_ai.prompt(db, camp)
    assert "giá bán 1.250.000 đ (đã gồm VAT)" in text and "giá chỉ dùng đúng giá bán ở trên" in text
    _cam_gia(db, owner, td)
    text = campaign_ai.prompt(db, camp)
    assert "1.250.000" not in text and "không ghi giá" in text


def test_cho_trong_dien_gia_khong_tu_dang():
    from app.autopublish_policy import text_reason
    assert text_reason("Nạp mực HP 136X. Giá: [điền giá] đ. Bấm Gọi ngay.") == "còn chỗ trống [điền giá]"
