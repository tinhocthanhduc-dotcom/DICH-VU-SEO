"""Bài giới thiệu sản phẩm (Đợt 1): chọn sản phẩm trên web → kiểm tra nội dung đã có → bài Facebook / Zalo + ảnh
mẫu Thông số từ cùng dữ liệu, dẫn link về trang sản phẩm cũ → duyệt → lịch. Không tạo bài web, không tự đăng."""
import io
import json
from datetime import datetime, timezone

import httpx
import pytest
from PIL import Image

from app import content, product_post, web_index
from app.clients import ClientInput, assign_member, create_client, save_brand
from app.errors import BusinessError
from app.models import ContentItem, WebItem

URL = "https://thanhduc.vn/san-pham/may-in-hp-m42625dn/"
REAL_WP = content.wordpress_for


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 900), "white").save(buf, "PNG")
    return buf.getvalue()


class FakeWP:
    """Web giả: chỉ cho tải ảnh. Gọi đăng / sửa bài là lỗi test (luồng này không được đụng web)."""
    fetched: list = []

    def fetch_image(self, url):
        FakeWP.fetched.append(url)
        return _png()

    def __getattr__(self, name):
        raise AssertionError(f"Không được gọi web: {name}")


@pytest.fixture(autouse=True)
def fake_web(monkeypatch):
    FakeWP.fetched = []
    monkeypatch.setattr("app.content.wordpress_for", lambda *a, **k: FakeWP())
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO",
                                             website="https://thanhduc.vn", phone="0909123456"))
    save_brand(db, owner, c.id, {"services": "Máy in\nMực in\nSửa máy in", "forbidden": "Không ghi giá"})
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    c.auto_write = False
    c.web_synced_at = datetime(2026, 11, 12, 8, 0, tzinfo=timezone.utc)
    db.commit()
    return c


def _product(db, c, wp_id, title, slug, sku="", specs=None, image="https://thanhduc.vn/wp-content/uploads/m42625dn.jpg"):
    w = WebItem(client_id=c.id, kind="product", wp_id=wp_id, title=title, slug=slug, sku=sku,
                link=f"https://thanhduc.vn/san-pham/{slug}/", featured_image=image,
                specs=specs if specs is not None else [["A3", "Khổ giấy"], ["25 trang/phút", "Tốc độ in"],
                                                       ["Có", "In 2 mặt"]])
    db.add(w)
    db.commit()
    return w


def _post(db, c, wp_id, title, slug, kind="post"):
    w = WebItem(client_id=c.id, kind=kind, wp_id=wp_id, title=title, slug=slug, link=f"https://thanhduc.vn/{slug}/")
    db.add(w)
    db.commit()
    return w


@pytest.fixture
def m42(db, td):
    return _product(db, td, 501, "Máy in HP LaserJet M42625dn", "may-in-hp-m42625dn", sku="TD-M42625DN")


# ---------- Model ----------

def test_ma_model_va_bien_the():
    a = product_post.model_codes("Máy in HP LaserJet M42625dn")
    b = product_post.model_codes("Máy in HP LaserJet M42625fdn")
    assert a == {"m42625dn"} and b == {"m42625fdn"}
    assert product_post.same_model(a, b) == ""
    assert product_post.variant_of(a, b) == ("m42625dn", "m42625fdn")
    assert product_post.model_codes("Máy in Canon LBP 2900") == {"2900", "lbp2900"}
    assert product_post.model_codes("Máy in HP Laser 108w khổ A4 năm 2026, 1200dpi") == {"108w"}
    assert product_post.primary_model("Máy in HP LaserJet M42625dn") == "M42625dn"


def test_viet_tat_bo_duoi_khong_phai_model_khac():
    from types import SimpleNamespace as NS
    def item(text, name="Máy in Canon LBP8730i"):
        return NS(product_data={"name": name}, title=name, body=text, images=[])
    assert product_post.wrong_models(item("Canon LBP8730 in nhanh, LBP 8730i bền")) == []
    assert product_post.wrong_models(item("Canon LBP8730 in nhanh", "Máy in Canon LBP 8730i")) == []
    assert product_post.wrong_models(item("So với LBP8750n")) == []  # khác số: không phải biến thể gần giống
    assert product_post.wrong_models(item("Máy LBP8730x")) == ["LBP8730X"]
    assert product_post.wrong_models(item("Bản M42625fdn", "Máy in HP LaserJet M42625dn")) == ["M42625FDN"]
    assert product_post.wrong_models(item("Bản M42625dn", "Máy in Canon LBP8730")) == []
    assert product_post.wrong_models(item("Bản LBP8730i", "Máy in Canon LBP8730")) == ["LBP8730I"]


def test_linh_kien_dung_chung_nhieu_may_va_chu_say_khong_phai_model():
    """Bài 93 (04/12/2026): rulo sấy dùng chung nhiều máy Brother bị chặn nhầm 2701DW, M2701D, SAY2361."""
    from types import SimpleNamespace as NS
    name = "Rulo sấy Brother 2321D/2361DN/2366DW/2701D"
    specs = [["2320/2321D/2361DN/2366DW/M2520/M2701D/2701DW", "Dùng cho"]]
    body = ("Rulo sấy 2361 dùng cho Brother HL-L2366DW, M2701D, 2701DW. Bộ sấy 2366 thay nhanh. "
            "Trục sấy 2701 bền.")
    it = NS(product_data={"name": name, "model": "2366DW"}, title=name, body=body, images=[], specs=specs)
    assert product_post.wrong_models(it) == []
    assert "say2361" not in product_post.model_codes("Rulo sấy 2361") and "say2361" not in product_post.model_codes("rulo say 2361")
    # Không có ô thông số: tên sản phẩm có 2701D, bài ghi M2701D / 2701DW cùng họ máy vẫn hợp lệ
    it2 = NS(product_data={"name": name}, title=name, body="Hợp máy M2701D và 2701DW, 2321D.", images=[], specs=[])
    assert product_post.wrong_models(it2) == []
    # Hậu tố lạ (không phải D/DN/DW) vẫn bị bắt
    it3 = NS(product_data={"name": name}, title=name, body="Không dùng cho 2366CDW.", images=[], specs=specs)
    assert product_post.wrong_models(it3) == ["2366CDW"]
    # Máy in (một model) vẫn bắt biến thể DN/DW như cũ
    it4 = NS(product_data={"name": "Máy in Brother HL-L2366DW"}, title="x", body="Bản HL-L2366DN", images=[], specs=[])
    assert "L2366DN" in product_post.wrong_models(it4)


# ---------- Kiểm tra nội dung đã có ----------

def test_nhan_ra_trang_san_pham_da_lien_ket(db, td, m42):
    r = product_post.check(db, td, m42)
    assert r.data_ok and r.page is not None and r.page.link == URL
    assert "mã web #501" in r.page.reason and r.synced_at == td.web_synced_at
    assert "không tạo bài web mới" in r.note


def test_phan_biet_model_gan_giong(db, td, m42):
    _product(db, td, 502, "Máy in HP LaserJet M42625fdn", "may-in-hp-m42625fdn")
    _product(db, td, 503, "Máy in HP LaserJet M42625dn (hàng trưng bày)", "may-in-hp-m42625dn-trung-bay",
             sku="TD-M42625DN")
    _product(db, td, 504, "Hộp mực HP 335A cho máy M42625dn", "hop-muc-hp-335a")
    r = product_post.check(db, td, m42)
    by = {x.title: x.kind for x in r.items}
    assert by["Máy in HP LaserJet M42625fdn"] == "VARIANT"          # khác model: không gộp, không tính trùng
    assert by["Máy in HP LaserJet M42625dn (hàng trưng bày)"] == "SAME"  # cùng SKU
    assert by["Hộp mực HP 335A cho máy M42625dn"] == "OTHER_PURPOSE"   # nhắc model nhưng là sản phẩm khác
    # Kiểm tra từ phía model fdn: trang dn cũng chỉ là biến thể
    fdn = db.query(WebItem).filter_by(wp_id=502).one()
    assert {x.title: x.kind for x in product_post.check(db, td, fdn).items}["Máy in HP LaserJet M42625dn"] == "VARIANT"


def test_bai_cung_model_khac_muc_dich_khong_bi_chan(db, owner, td, m42):
    _post(db, td, 10, "HP M42625dn phù hợp văn phòng nào?", "hp-m42625dn-phu-hop-van-phong")
    _post(db, td, 11, "Máy in HP LaserJet M42625dn giá tốt", "may-in-hp-laserjet-gia-tot")   # tiêu đề gần, cũng nhắc model
    _post(db, td, 12, "Máy in HP LaserJet cho văn phòng nhỏ", "may-in-hp-laserjet-van-phong")  # gần chủ đề, không model
    r = product_post.check(db, td, m42)
    by = {x.title: x.kind for x in r.items}
    assert by["HP M42625dn phù hợp văn phòng nào?"] == "OTHER_PURPOSE"
    assert by["Máy in HP LaserJet M42625dn giá tốt"] == "OTHER_PURPOSE"
    assert by["Máy in HP LaserJet cho văn phòng nhỏ"] == "NEAR"
    assert not r.same_purpose
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")   # không bị chặn
    assert item.id


def test_phat_hien_ban_nhap_va_bai_len_lich(db, owner, td, m42):
    first = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK", "2026-11-20")
    content.create_item(db, owner, td.id, "Mẹo dùng HP M42625dn in 2 mặt", "ZALO", "2026-11-25")
    r = product_post.check(db, td, m42, "QUANG_BA", "FACEBOOK")
    same = r.same_purpose
    assert [(x.link, x.status, x.when) for x in same] == [(f"/bai/{first.id}", "Ý tưởng", "20/11/2026")]
    assert any(x.kind == "OTHER_PURPOSE" and x.title.startswith("Mẹo dùng") for x in r.items)
    with pytest.raises(BusinessError) as e:
        product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")
    assert e.value.code == "SAME_PURPOSE"
    db.rollback()
    # Kênh khác (Zalo) là bài khác, không chặn; ghi lý do thì vẫn tạo thêm được
    assert product_post.start(db, owner, td.id, m42.wp_id, "ZALO").channel == "ZALO"
    again = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK", confirm_reason="Bài cho nhóm khách văn phòng")
    assert any("Lý do viết thêm" in ev.note for ev in again.events)


def test_chua_dong_bo_hoac_loi_thi_bao_chua_du_du_lieu(db, td, m42):
    td.web_synced_at = None
    db.commit()
    r = product_post.check(db, td, m42)
    assert not r.data_ok and r.note.startswith("Chưa đủ dữ liệu để kiểm tra")
    td.web_synced_at = datetime(2026, 11, 12, tzinfo=timezone.utc)
    td.web_sync_error = "Web không trả lời (hết giờ chờ)"
    db.commit()
    r = product_post.check(db, td, m42)
    assert not r.data_ok and "bị lỗi" in r.note and "Không trùng" not in r.note


# ---------- Tạo bài ----------

def test_tao_bai_mxh_dan_ve_trang_cu_khong_sinh_bai_web(db, owner, td, m42):
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK", "2026-11-20")
    assert item.channel == "FACEBOOK" and item.purpose == "QUANG_BA" and item.product_ref == "product:501"
    assert item.target_url == URL and item.planned_date.isoformat() == "2026-11-20"
    assert item.product_data["model"] == "M42625dn" and item.product_data["sku"] == "TD-M42625DN"
    assert db.query(ContentItem).filter_by(client_id=td.id, channel="WEB").count() == 0
    assert item.wp_post_id is None
    # Ảnh mẫu Thông số từ ảnh sản phẩm trên web, cùng tên và thông số với bài
    assert FakeWP.fetched == [m42.featured_image]
    [im] = item.images
    assert im.template == "THONG_SO" and im.size == "VUONG" and im.headline == m42.title
    assert item.specs[0] == ["A3", "Khổ giấy"] and item.maker == "HP"
    # Yêu cầu gửi máy viết: đúng sản phẩm, thông số, link, không bịa giá/bảo hành
    p = content.build_prompt(item)
    assert "Model: M42625dn" in p and "Tốc độ in: 25 trang/phút" in p and URL in p
    assert "KHÔNG tự thêm giá, bảo hành" in p
    with pytest.raises(BusinessError):
        content.update_plan(db, owner, item.id, item.title, "WEB", "", "")


def test_khong_cho_tao_bai_web_hay_san_pham_khong_co(db, owner, td, m42):
    with pytest.raises(BusinessError) as e:
        product_post.start(db, owner, td.id, m42.wp_id, "WEB")
    assert e.value.code == "BAD_CHANNEL"
    with pytest.raises(BusinessError) as e:
        product_post.start(db, owner, td.id, 999, "FACEBOOK")
    assert e.value.status == 404


def test_may_quen_link_thi_them_va_chan_model_khac(db, owner, td, m42):
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")
    item.ai_status = "RUNNING"
    db.commit()
    content.ai_submit(db, item.id, "TIÊU ĐỀ: HP M42625dn cho văn phòng\nNỘI DUNG:\nMáy in A3 in 2 mặt, 25 trang/phút.")
    assert item.body.endswith(URL)
    item.body = item.body.replace("HP M42625dn", "") + "\nBản M42625fdn có thêm fax."
    db.commit()
    assert any("M42625FDN" in b for b in product_post.blockers(item))


# ---------- Duyệt ----------

def test_duyet_can_kiem_thong_so_va_duyet_lai_khi_doi_anh_hoac_noi_dung(db, owner, td, m42):
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")
    content.set_body(db, owner, item.id, title=item.title, body=f"Máy in A3, in 2 mặt.\n\nXem chi tiết: {URL}")
    with pytest.raises(BusinessError) as e:
        content.team_approve(db, owner, item.id)
    assert e.value.code == "NOT_READY" and "Đã kiểm thông số" in e.value.message
    db.rollback()
    product_post.save_specs(db, owner, item.id, product_post.specs_form(item), True)
    assert product_post.blockers(item) == []
    content.team_approve(db, owner, item.id)
    assert item.status == "TEAM_OK"
    # Đổi thông số sau khi nhóm duyệt: ảnh ghép lại, bài về nháp, phải duyệt lại
    old_file = item.images[0].file
    product_post.save_specs(db, owner, item.id, "A3 | Khổ giấy\n28 trang/phút | Tốc độ in", True)
    assert item.status == "DRAFT" and item.images[0].file != old_file
    content.team_approve(db, owner, item.id)
    content.set_body(db, owner, item.id, title=item.title, body=f"Sửa câu chữ.\n\n{URL}")
    assert item.status == "DRAFT"
    # Duyệt và đăng (nội bộ): bài MXH chỉ chuyển Đã duyệt, không gọi web
    content.approve_and_publish(db, owner, item.id)
    assert item.status == "APPROVED" and item.wp_post_id is None
    with pytest.raises(BusinessError):
        product_post.save_specs(db, owner, item.id, "A4 | Khổ giấy", True)   # đã duyệt: khóa, phải đưa về nháp
    db.rollback()
    content.mark_published(db, owner, item.id, "https://facebook.com/thanhduc/posts/1")
    assert item.status == "PUBLISHED"
    assert "Đánh dấu đã đăng" in [e.action for e in item.events]


def test_chu_duyet_tay_khong_bi_chan_boi_canh_bao_model(db, owner, make_user, td, m42):
    """Anh Tuấn 04/12/2026: nút duyệt tay phải ưu tiên. Chủ bấm duyệt thì cảnh báo model chỉ ghi lịch sử;
    máy tự duyệt (manual=False) vẫn bị chặn; lỗi khác (chưa kiểm thông số) vẫn chặn."""
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")
    content.set_body(db, owner, item.id, title=item.title, body=f"Bản M42625fdn có fax.\n\nXem chi tiết: {URL}")
    with pytest.raises(BusinessError) as e:
        content.team_approve(db, owner, item.id, manual=True)
    assert "Đã kiểm thông số" in e.value.message and "M42625FDN" not in e.value.message
    db.rollback()
    product_post.save_specs(db, owner, item.id, product_post.specs_form(item), True)
    with pytest.raises(BusinessError) as e:
        content.team_approve(db, owner, item.id)  # không phải bấm tay: vẫn chặn
    assert "M42625FDN" in e.value.message
    db.rollback()
    content.team_approve(db, owner, item.id, manual=True)
    assert item.status == "TEAM_OK"
    ev = [x for x in item.events if x.action == "Chủ duyệt tay, bỏ qua cảnh báo model"]
    assert ev and "M42625FDN" in ev[0].note


def test_doi_du_lieu_san_pham_khong_tu_sua_bai(db, owner, td, m42):
    item = product_post.start(db, owner, td.id, m42.wp_id, "ZALO")
    specs_before, file_before = list(item.specs), item.images[0].file
    m42.specs = [["A4", "Khổ giấy"]]
    db.commit()
    assert product_post.stale(db, item) is not None
    db.refresh(item)
    assert item.specs == specs_before and item.images[0].file == file_before


# ---------- Phân quyền ----------

def test_bien_tap_chi_thay_khach_duoc_giao(db, owner, make_user, td, m42, browser):
    ed = make_user("lan")
    with pytest.raises(BusinessError):
        product_post.start(db, ed, td.id, m42.wp_id, "FACEBOOK")
    db.rollback()
    browser.login("lan")
    assert browser.get(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}").status_code in (403, 404)
    assign_member(db, owner, td.id, ed.id, True)
    assert browser.get(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}").status_code == 200
    item = product_post.start(db, ed, td.id, m42.wp_id, "FACEBOOK")
    with pytest.raises(BusinessError):
        content.team_approve(db, ed, item.id)   # chỉ Chủ duyệt


# ---------- Trang web ----------

def test_trang_chon_san_pham_va_tao_bai(db, owner, td, m42, browser):
    _product(db, td, 502, "Máy in HP LaserJet M42625fdn", "may-in-hp-m42625fdn")
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/gioi-thieu?tim=m42625").text
    assert "M42625dn" in page and "M42625fdn" in page
    page = browser.get(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}").text
    assert "Trang của sản phẩm này" in page and "Model gần giống, là sản phẩm khác" in page
    assert "Quảng bá trang hiện có" in page and "Viết chủ đề khác" in page and "Đề xuất cập nhật trang cũ" in page
    r = browser.submit(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}/tao", {"channel": "FACEBOOK",
                       "planned_date": "2026-11-20", "purpose": "QUANG_BA"}, page=f"/khach-hang/{td.id}/gioi-thieu")
    assert r.status_code == 303 and r.headers["location"].startswith("/bai/")
    page = browser.get(r.headers["location"]).text
    assert "Sản phẩm: Máy in HP LaserJet M42625dn" in page and "Đã kiểm thông số" in page
    assert "Có thể trùng bài đã có" not in page
    # Chưa đồng bộ: báo chưa đủ dữ liệu
    td.web_synced_at = None
    db.commit()
    assert "Chưa đủ dữ liệu để kiểm tra" in browser.get(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}").text


def test_lay_san_pham_tu_web_luu_sku_va_thong_so():
    row = web_index._from_store({"id": 7, "name": "Máy in HP M42625dn", "permalink": URL, "sku": "TD-M42625DN",
                                 "attributes": [{"name": "Khổ giấy", "terms": [{"name": "A3"}]}],
                                 "description": "<p>Tốc độ in: 25 trang/phút</p>", "images": []})
    assert row["sku"] == "TD-M42625DN"
    assert row["specs"] == [["A3", "Khổ giấy"], ["25 trang/phút", "Tốc độ in"]]


# ---------- Đợt 2: đề xuất cập nhật trang cũ ----------

OLD_HTML = "<p>Máy in HP M42625dn khổ A3.</p><p>In nhanh cho văn phòng.</p>"


def _ok_body(db, owner, item, body):
    content.set_body(db, owner, item.id, title=item.title, body=body)
    product_post.save_specs(db, owner, item.id, product_post.specs_form(item), True)


def test_de_xuat_cap_nhat_trang_san_pham_khong_ghi_de(db, owner, td, m42):
    m42.content = OLD_HTML
    db.commit()
    item = product_post.propose_update(db, owner, td.id, m42.wp_id, f"product:{m42.wp_id}", "Bổ sung in 2 mặt")
    assert item.purpose == "CAP_NHAT" and item.channel == "WEB" and item.update_ref == ""
    assert product_post.is_proposal_only(item) and item.target_url == URL
    assert "MÔ TẢ ĐANG CÓ TRÊN WEB" in content.build_prompt(item) and "In nhanh cho văn phòng." in content.build_prompt(item)
    _ok_body(db, owner, item, "Máy in HP M42625dn khổ A3.\n\nIn 2 mặt tự động, in nhanh cho văn phòng.")
    rows = product_post.changes(item)
    assert ("del", "In nhanh cho văn phòng.") in rows and ("add", "In 2 mặt tự động, in nhanh cho văn phòng.") in rows
    assert ("same", "Máy in HP M42625dn khổ A3.") in rows
    # Duyệt: FakeWP báo lỗi nếu app gọi web, nên duyệt xong mà không lỗi là không ghi đè trang sản phẩm
    content.approve_and_publish(db, owner, item.id)
    assert item.status == "APPROVED" and item.wp_post_id is None
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id)
    assert e.value.code == "PROPOSAL_ONLY"
    db.rollback()
    with pytest.raises(BusinessError) as e:   # đề xuất thứ hai cho cùng trang khi bản trước chưa xong
        product_post.propose_update(db, owner, td.id, m42.wp_id, f"product:{m42.wp_id}", "Sửa thêm")
    assert e.value.code == "SAME_PURPOSE"


def test_de_xuat_cap_nhat_bai_viet_dung_id_cu_sau_khi_duyet(db, owner, td, m42, monkeypatch):
    monkeypatch.setattr("app.content.wordpress_for", REAL_WP)
    post = _post(db, td, 77, "HP M42625dn phù hợp văn phòng nào?", "hp-m42625dn-phu-hop")
    post.content = OLD_HTML
    db.commit()
    item = product_post.propose_update(db, owner, td.id, m42.wp_id, "post:77", "Thêm phần in 2 mặt")
    assert item.update_ref == "post:77" and item.purpose == "CAP_NHAT" and item.product_ref == "product:501"
    _ok_body(db, owner, item, "## HP M42625dn\n\nBản mới có phần in 2 mặt.")
    log = []

    def handler(req):
        log.append((req.method, req.url.path))
        if req.method == "GET":
            return httpx.Response(200, json={"id": 77, "title": {"raw": post.title}, "content": {"raw": OLD_HTML},
                                             "excerpt": {"raw": ""}, "featured_media": 0, "status": "publish"})
        return httpx.Response(200, json={"id": 77, "status": "publish", "link": post.link, "meta": {}})
    content.team_approve(db, owner, item.id)
    assert log == []                               # mới duyệt nhóm: bài công khai chưa bị đụng
    content.approve_on_behalf(db, owner, item.id, "")
    content.push_to_web(db, owner, item.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert ("POST", "/wp-json/wp/v2/posts/77") in log
    assert not any(m == "POST" and p == "/wp-json/wp/v2/posts" for m, p in log)   # không tạo bài mới
    assert item.update_backup["content"] == OLD_HTML and item.status == "PUBLISHED"


def test_ban_nhap_cu_khi_san_pham_doi_va_cap_nhat_chu_dong(db, owner, td, m42):
    item = product_post.start(db, owner, td.id, m42.wp_id, "FACEBOOK")
    _ok_body(db, owner, item, f"Máy in A3.\n\n{URL}")
    content.team_approve(db, owner, item.id)
    m42.specs = [["A3", "Khổ giấy"], ["30 trang/phút", "Tốc độ in"]]
    db.commit()
    found = product_post.check(db, td, m42)
    assert any("bản nháp có thể đã cũ" in r.reason for r in found.items)
    assert item.status == "TEAM_OK" and item.specs_checked          # không tự sửa
    product_post.refresh_from_web(db, owner, item.id)
    assert item.specs[1] == ["30 trang/phút", "Tốc độ in"] and not item.specs_checked and item.status == "DRAFT"
    assert product_post.stale(db, item) is None
    # Bài đã duyệt giữ nguyên bản đã duyệt
    _ok_body(db, owner, item, f"Máy in A3.\n\n{URL}")
    content.approve_and_publish(db, owner, item.id)
    m42.specs = [["A4", "Khổ giấy"]]
    db.commit()
    with pytest.raises(BusinessError) as e:
        product_post.refresh_from_web(db, owner, item.id)
    assert e.value.code == "LOCKED"


def test_trang_de_xuat_cap_nhat(db, owner, td, m42, browser):
    _post(db, td, 77, "HP M42625dn phù hợp văn phòng nào?", "hp-m42625dn-phu-hop")
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}").text
    assert 'value="product:501"' in page and 'value="post:77"' in page
    r = browser.submit(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}/cap-nhat", {"target": "product:501", "note": ""},
                       page=f"/khach-hang/{td.id}/gioi-thieu")
    assert r.status_code == 400 and "cần cập nhật gì" in r.text
    r = browser.submit(f"/khach-hang/{td.id}/gioi-thieu/{m42.wp_id}/cap-nhat",
                       {"target": "product:501", "note": "Thêm in 2 mặt"}, page=f"/khach-hang/{td.id}/gioi-thieu")
    assert r.status_code == 303
    assert "bản đề xuất cập nhật trang sản phẩm" in browser.get(r.headers["location"]).text


# ---------- Đợt 3: bài web chủ đề khác ----------

def test_bai_web_chu_de_khac_dan_link_ve_trang_san_pham(db, owner, td, m42):
    with pytest.raises(BusinessError) as e:
        product_post.write_new_topic(db, owner, td.id, m42.wp_id, "HP M42625dn phù hợp văn phòng nào?", "")
    assert e.value.code == "ANGLE_REQUIRED"
    db.rollback()
    # Cùng model với trang sản phẩm nhưng khác mục đích: không bị chặn
    item = product_post.write_new_topic(db, owner, td.id, m42.wp_id, "HP M42625dn phù hợp văn phòng nào?",
                                        "Tư vấn chọn máy", "2026-11-25")
    assert item.channel == "WEB" and item.purpose == "CHU_DE_KHAC" and item.target_url == URL and not item.dup_note
    p = content.build_prompt(item)
    assert "Tư vấn chọn máy" in p and "không chép lại mô tả sản phẩm" in p and URL in p
    item.ai_status = "RUNNING"
    db.commit()
    content.ai_submit(db, item.id, "TIÊU ĐỀ: HP M42625dn phù hợp văn phòng nào?\nMÔ TẢ: x\nNỘI DUNG:\n## Văn phòng 10 người\n\nMáy hợp.")
    assert f"]({URL})" in item.body                       # máy quên link thì app thêm link Markdown
    assert not any("link" in b for b in product_post.blockers(item))


def test_chu_de_van_gan_bai_cu_thi_phai_ghi_ly_do(db, owner, td, m42):
    _post(db, td, 30, "So sánh máy in HP M42625dn và Canon iR 2206", "so-sanh-hp-m42625dn-canon-ir2206")
    with pytest.raises(BusinessError) as e:
        product_post.write_new_topic(db, owner, td.id, m42.wp_id, "So sánh máy in HP M42625dn và Canon iR 2206",
                                     "So sánh với máy khác")
    assert e.value.code == "NEAR_EXISTING" and "So sánh máy in HP M42625dn" in e.value.message
    db.rollback()
    with pytest.raises(BusinessError) as e:   # gần như chép lại tên trang sản phẩm
        product_post.write_new_topic(db, owner, td.id, m42.wp_id, "Máy in HP LaserJet M42625dn", "Tư vấn chọn máy")
    assert e.value.code == "NEAR_EXISTING"
    db.rollback()
    item = product_post.write_new_topic(db, owner, td.id, m42.wp_id, "So sánh máy in HP M42625dn và Canon iR 2206",
                                        "So sánh với máy khác", confirm_reason="Bài cũ viết năm 2023, đã lỗi thời")
    assert "Đã xác nhận viết mới: Bài cũ viết năm 2023" in item.dup_note
    assert any("Lý do vẫn viết mới" in ev.note for ev in item.events)


def test_trang_viet_chu_de_khac(db, owner, td, m42, browser):
    _post(db, td, 30, "So sánh máy in HP M42625dn và Canon iR 2206", "so-sanh-hp-m42625dn-canon-ir2206")
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/gioi-thieu"
    r = browser.submit(f"{page}/{m42.wp_id}/chu-de-khac", {"title": "So sánh máy in HP M42625dn và Canon iR 2206",
                       "angle": "So sánh với máy khác"}, page=page)
    assert r.status_code == 400 and "Lý do vẫn viết mới" in r.text
    r = browser.submit(f"{page}/{m42.wp_id}/chu-de-khac", {"title": "So sánh máy in HP M42625dn và Canon iR 2206",
                       "angle": "So sánh với máy khác", "reason": "Bài cũ đã lỗi thời"}, page=page)
    assert r.status_code == 303
    assert db.query(ContentItem).filter_by(purpose="CHU_DE_KHAC").count() == 1
