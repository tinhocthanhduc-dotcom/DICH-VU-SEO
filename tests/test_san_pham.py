"""Growth OS Đợt 2 (D2-1, D2-2, D2-3): sản phẩm nhập tay / ERP, ghép trang web, hồ sơ có nhãn đã kiểm."""
import pytest
from sqlalchemy.exc import IntegrityError

from app import products as svc
from app.clients import ClientInput, assign_member, create_client
from app.errors import BusinessError
from app.models import Product, ProductBrief, WebItem

TD = {"ext_code": "td-0045", "name": "Hộp mực in 136X-W1360X", "brand": "HP", "model": "136X",
      "sale_price": "1.250.000", "price_includes_vat": "co", "stock_available": "12", "margin_band": "VUA"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def _web(db, c, title, sku="", specs=None):
    w = WebItem(client_id=c.id, kind="product", wp_id=abs(hash(title)) % 100000, title=title, sku=sku,
                link=f"https://thanhduc.vn/{sku or 'x'}", specs=specs or [])
    db.add(w)
    db.commit()
    return w


def test_them_tay_chuan_hoa_va_tu_ghep_theo_sku(db, owner, td):
    w = _web(db, td, "Hộp mực HP 136X", sku="TD-0045")
    p = svc.save_manual(db, owner, td.id, TD)
    assert (p.ext_code, p.source, p.sale_price, p.price_includes_vat, p.stock_available) == \
        ("TD-0045", "TAY", 1250000, True, 12)
    assert p.web_item_id == w.id


def test_trung_ma_va_sai_du_lieu_bi_chan(db, owner, td):
    svc.save_manual(db, owner, td.id, TD)
    with pytest.raises(BusinessError, match="đã có"):
        svc.save_manual(db, owner, td.id, TD)
    for bad in ({"ext_code": "td 45"}, {"name": " "}, {"sale_price": "-5"}, {"margin_band": "XYZ"}):
        with pytest.raises(BusinessError):
            svc.save_manual(db, owner, td.id, {**TD, "ext_code": "TD-9", **bad})


def test_sua_doi_gia_thi_tang_phien_ban_du_lieu(db, owner, td):
    p = svc.save_manual(db, owner, td.id, TD)
    svc.save_manual(db, owner, td.id, {**TD, "brand": "HP Inc"}, product_id=p.id)
    assert p.data_version == 1
    svc.save_manual(db, owner, td.id, {**TD, "sale_price": "1300000"}, product_id=p.id)
    assert p.data_version == 2


def test_san_pham_erp_chi_sua_hang_va_model(db, owner, td):
    p = Product(client_id=td.id, source="ERP", ext_code="TD-0045", name="Tên ERP", sale_price=100)
    db.add(p)
    db.commit()
    svc.save_manual(db, owner, td.id, {**TD, "name": "Đổi tên", "sale_price": "1", "model": "W1360X"}, product_id=p.id)
    assert (p.name, p.sale_price, p.model) == ("Tên ERP", 100, "W1360X")


def test_khong_ghep_duoc_trang_web_cua_khach_khac(db, owner, td):
    other = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    w_other = _web(db, other, "Mực khác", sku="TD-0045")
    p = svc.save_manual(db, owner, td.id, TD)
    assert p.web_item_id is None  # không tự ghép sang web khách khác
    with pytest.raises(BusinessError):
        svc.link_web(db, owner, p.id, w_other.id)
    # Database cũng chặn, kể cả khi code bỏ sót kiểm tra (khóa ngoại kép).
    p.web_item_id = w_other.id
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_ho_so_khong_cho_brief_tro_sang_san_pham_khach_khac(db, owner, td):
    other = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    p = svc.save_manual(db, owner, td.id, TD)
    db.add(ProductBrief(client_id=other.id, product_id=p.id, version=1, facts=[]))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_ho_so_phien_ban_nhan_va_xac_nhan(db, owner, td, make_user):
    _web(db, td, "Hộp mực HP 136X", sku="TD-0045", specs=[["1.150 trang", "Số trang"], ["HP 136X", "Mã mực"]])
    p = svc.save_manual(db, owner, td.id, TD)
    with pytest.raises(BusinessError, match="nguồn"):
        svc.save_brief(db, owner, p.id, {"fact_text_0": "Dùng cho HP M211", "fact_kind_0": "DA_KIEM"})
    b1 = svc.save_brief(db, owner, p.id, {"fact_text_0": "Dùng cho HP M211", "fact_kind_0": "DA_KIEM",
                                          "fact_source_0": "Hộp sản phẩm", "fact_text_1": "",
                                          "fact_text_2": "Văn phòng hay mua 2 hộp", "fact_kind_2": "GIA_DINH",
                                          "audience": "Văn phòng nhỏ Bình Tân"})
    assert b1.version == 1 and len(b1.facts) == 2
    b2 = svc.draft_from_web(db, owner, p.id)
    assert b2.version == 2 and len(b2.facts) == 4 and b2.audience == "Văn phòng nhỏ Bình Tân"
    assert {f["kind"] for f in b2.facts[2:]} == {"CHUA_KIEM"}
    with pytest.raises(BusinessError, match="Chưa kiểm"):
        svc.confirm_brief(db, owner, p.id)
    assert svc.verified_facts(b2) == []
    # Nhân viên không xác nhận được.
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, nv.id, True)
    db.commit()
    b3 = svc.save_brief(db, nv, p.id, {"fact_text_0": "Dùng cho HP M211", "fact_kind_0": "DA_KIEM",
                                       "fact_source_0": "Hộp sản phẩm",
                                       "fact_text_1": "Số trang: 1.150 trang", "fact_kind_1": "DA_KIEM",
                                       "fact_source_1": "https://thanhduc.vn/TD-0045"})
    with pytest.raises(BusinessError):
        svc.confirm_brief(db, nv, p.id)
    svc.confirm_brief(db, owner, p.id)
    assert b3.status == "DA_KIEM" and [f["text"] for f in svc.verified_facts(b3)][1] == "Số trang: 1.150 trang"
    assert db.get(ProductBrief, b1.id).status == "NHAP"  # phiên bản cũ giữ nguyên


def test_man_hinh_san_pham(browser, db, owner, td):
    browser.login("tuan")
    r = browser.submit(f"/khach-hang/{td.id}/san-pham/them", TD, page=f"/khach-hang/{td.id}/san-pham")
    assert r.status_code == 303
    page = browser.get(r.headers["location"]).text
    assert "TD-0045" in page and "Nhập tay" in page and "Hồ sơ sản phẩm" in page
    lst = browser.get(f"/khach-hang/{td.id}/san-pham").text
    assert "1.250.000" in lst
    bad = browser.submit(f"/khach-hang/{td.id}/san-pham/them", TD, page=f"/khach-hang/{td.id}/san-pham")
    assert bad.status_code == 400 and "đã có" in bad.text
