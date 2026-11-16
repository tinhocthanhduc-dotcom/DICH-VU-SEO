"""Growth OS Đợt 2 (D2-6, D2-7): tin đăng Shopee / TikTok Shop xuất để đăng tay + nhật ký lượt chạy AI."""
import io
import zipfile

import pytest
from PIL import Image
from sqlalchemy import select

from app import ai_runs, content, listings
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.images import media_root
from app.models import Action, AiRun, MediaAsset, Publication, WebItem

TD = {"ext_code": "TD-0045", "name": "Hộp mực in HP 136X W1360X chính hãng", "brand": "HP", "model": "136X",
      "sale_price": "1250000", "price_includes_vat": "co"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


@pytest.fixture
def product(db, owner, td, monkeypatch):
    w = WebItem(client_id=td.id, kind="product", wp_id=4501, title="Hộp mực HP 136X", sku="TD-0045", link="x")
    db.add(w)
    db.commit()
    p = psvc.save_manual(db, owner, td.id, TD)
    psvc.save_brief(db, owner, p.id, {"fact_text_0": "Dùng cho máy HP Laser 108w, MFP 135w, MFP 137fnw",
                                      "fact_kind_0": "DA_KIEM", "fact_source_0": "hp.com",
                                      "fact_text_1": "Số trang in khoảng 2.600 trang (độ phủ 5%)",
                                      "fact_kind_1": "DA_KIEM", "fact_source_1": "hộp sản phẩm",
                                      "messages": "Mực chính hãng HP, in rõ nét, dễ thay."})
    psvc.confirm_brief(db, owner, p.id)
    (media_root() / f"kh{td.id}").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1080, 1080), "white").save(media_root() / f"kh{td.id}/td-0045-01.png")
    a = MediaAsset(client_id=td.id, kind="ANH", file=f"kh{td.id}/td-0045-01.png", status="READY", size="1080")
    db.add(a)
    db.commit()
    monkeypatch.setattr(listings, "set_images", lambda session, prod: [a])  # bộ ảnh Xưởng ảnh đã duyệt
    return p


def test_soan_tin_tu_ho_so_da_kiem_duyet_tai_goi_va_dan_link(db, owner, product):
    li = listings.create(db, owner, product.id, "SHOPEE")
    assert "2.600 trang" in li.description and "Mã hàng: TD-0045" in li.description
    assert listings.create(db, owner, product.id, "SHOPEE").id == li.id  # một tin mỗi sàn
    listings.approve(db, owner, li.id)
    data, name = listings.export_zip(db, owner, li.id)
    z = zipfile.ZipFile(io.BytesIO(data))
    txt = z.read("tin-dang.txt").decode()
    assert name == "td-0045-shopee.zip" and "01.jpg" in z.namelist()
    assert "Giá bán: 1.250.000 đ (đã gồm VAT)" in txt and "NHẬP TAY" in txt and "Mã SKU: TD-0045" in txt
    with pytest.raises(BusinessError):
        listings.mark_posted(db, owner, li.id, "https://lazada.vn/abc")
    listings.mark_posted(db, owner, li.id, "https://shopee.vn/hop-muc-hp-136x-i.1.2")
    assert li.status == "DA_DANG"
    pub = db.scalar(select(Publication).where(Publication.listing_id == li.id))
    assert (pub.status, pub.level, pub.url, pub.bundle_hash) == ("DA_DANG", 3, li.link, li.hash)
    key = f"listing:{li.id}:{li.hash[:16]}:tay"
    assert db.scalar(select(Action).where(Action.business_key == key)).status == "XONG"
    with pytest.raises(BusinessError):  # bấm lại không ghi hai lần
        listings.mark_posted(db, owner, li.id, "https://shopee.vn/khac")


def test_doi_gia_sau_khi_duyet_thi_chan_tai_goi(db, owner, td, product):
    li = listings.create(db, owner, product.id, "TIKTOK")
    listings.approve(db, owner, li.id)
    psvc.save_manual(db, owner, td.id, {**TD, "sale_price": "1300000"}, product_id=product.id)
    assert listings.mismatch(db, li)
    with pytest.raises(BusinessError) as e:
        listings.export_zip(db, owner, li.id)
    assert e.value.code == "BUNDLE_CHANGED"
    listings.approve(db, owner, li.id)  # duyệt lại theo giá mới
    assert "1.300.000" in zipfile.ZipFile(io.BytesIO(listings.export_zip(db, owner, li.id)[0])).read("tin-dang.txt").decode()


def test_chan_duyet_khi_thieu_dieu_kien(db, owner, make_user, product):
    li = listings.create(db, owner, product.id, "SHOPEE")
    listings.save(db, owner, li.id, li.title, li.description + "\nGọi 0888.304.668 hoặc Zalo")
    with pytest.raises(BusinessError, match="số điện thoại"):
        listings.approve(db, owner, li.id)
    listings.save(db, owner, li.id, "Mực", li.description.split("\nGọi")[0])
    with pytest.raises(BusinessError, match="Tên tin"):
        listings.approve(db, owner, li.id)
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        listings.approve(db, staff, li.id)


def test_trang_tin_san(db, owner, product, browser):
    browser.login("tuan")
    page = f"/san-pham/{product.id}"
    assert "Soạn tin Shopee" in browser.get(page).text
    r = browser.submit(f"/san-pham/{product.id}/tin-shopee", {}, page=page)
    li = listings.for_product(db, product)["SHOPEE"]
    assert r.status_code == 303 and r.headers["location"] == f"/tin-san/{li.id}"
    assert "Tin Shopee" in browser.get(f"/tin-san/{li.id}").text
    r = browser.submit(f"/tin-san/{li.id}/duyet", {}, page=f"/tin-san/{li.id}")
    assert r.status_code == 303
    assert "Tải gói đăng tay" in browser.get(f"/tin-san/{li.id}").text
    assert browser.get(f"/tin-san/{li.id}/tai-ve").headers["content-type"] == "application/zip"


def test_nhat_ky_luot_ai(db, owner, td):
    item = content.create_item(db, owner, td.id, "Nạp mực Bình Tân", "WEB", "2026-12-05")
    jobs = [{"id": item.id, "lenh": "viết bài"}]
    ai_runs.taken(db, "VIET_BAI", jobs, "codex")
    ai_runs.taken(db, "VIET_BAI", jobs, "codex")  # máy nhận lại: lượt trước thành lỗi
    ai_runs.finished(db, "VIET_BAI", item.id, True, output="bài")
    runs = db.scalars(select(AiRun).order_by(AiRun.id)).all()
    assert [r.status for r in runs] == ["FAILED", "DONE"] and runs[1].client_id == td.id
    assert runs[1].input_hash and runs[1].output_chars == 3 and runs[1].ms is not None
    assert "viết bài" not in str([r.__dict__ for r in runs])  # không lưu nội dung lệnh
    s = ai_runs.summary(db)
    assert s[0]["runs"] == 2 and s[0]["failed"] == 1
    with pytest.raises(BusinessError):
        ai_runs.submitted(db, "VIET_BAI", item.id, lambda: (_ for _ in ()).throw(BusinessError("X", "hỏng")))


def test_chua_co_bo_anh_thi_bao_thieu_anh(db, owner, td):
    w = WebItem(client_id=td.id, kind="product", wp_id=4502, title="Máy HP 108w", sku="TD-0108", link="x")
    db.add(w)
    db.commit()
    p = psvc.save_manual(db, owner, td.id, {**TD, "ext_code": "TD-0108"})
    li = listings.create(db, owner, p.id, "SHOPEE")
    assert listings.set_images(db, p) == []
    assert any("Chưa có ảnh" in x for x in listings.problems(db, li))


def test_soan_lai_khi_chua_xac_nhan_ho_so_thi_noi_ro(db, owner, td, browser):
    p = psvc.save_manual(db, owner, td.id, {**TD, "ext_code": "TD-0200"})
    li = listings.create(db, owner, p.id, "SHOPEE")
    browser.login("tuan")
    r = browser.submit(f"/tin-san/{li.id}/soan-lai", {}, page=f"/tin-san/{li.id}")
    assert "chưa xác nhận" in browser.get(r.headers["location"]).text
