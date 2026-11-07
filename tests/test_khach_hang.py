from sqlalchemy import select

from app.models import AuditLog, Client


def test_chua_dang_nhap_chuyen_ve_trang_dang_nhap(browser):
    r = browser.get("/khach-hang", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/dang-nhap?next=")


def test_sai_mat_khau(browser, make_user):
    make_user("tuan", "owner")
    r = browser.post("/dang-nhap", data={"username": "tuan", "password": "sai-mat-khau-1"})
    assert r.status_code == 400
    assert "Sai tên đăng nhập" in r.text


def test_chu_tao_khach_cap_ma_va_ho_so_thuong_hieu(browser, make_user, db):
    make_user("tuan", "owner")
    browser.login("tuan")
    r = browser.submit("/khach-hang/moi", {"name": "Tiệm A", "website": "tiema.vn", "status": "ACTIVE",
                                           "package": "SEO_DIA_PHUONG", "monthly_fee": "5.000.000"})
    assert r.status_code == 303
    r2 = browser.submit("/khach-hang/moi", {"name": "Tiệm B", "status": "PROSPECT", "package": "KHAO_SAT"})
    assert r2.status_code == 303
    rows = db.scalars(select(Client).order_by(Client.id)).all()
    assert [c.code for c in rows] == ["KH001", "KH002"]
    assert rows[0].website == "https://tiema.vn"
    assert rows[0].monthly_fee == 5_000_000
    assert rows[0].brand is not None
    assert db.scalar(select(AuditLog).where(AuditLog.action == "client.create")) is not None
    page = browser.get("/khach-hang?q=tiem a")
    assert "Tiệm A" in page.text and "Tiệm B" not in page.text


def test_loi_nhap_lieu_hien_lai_form(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    r = browser.submit("/khach-hang/moi", {"name": "Tiệm A", "status": "ACTIVE", "package": "KHAO_SAT",
                                           "monthly_fee": "năm triệu"})
    assert r.status_code == 400
    assert "chữ số" in r.text and 'value="Tiệm A"' in r.text


def test_thieu_csrf_bi_chan(browser, make_user, db):
    make_user("tuan", "owner")
    browser.login("tuan")
    r = browser.post("/khach-hang/moi", data={"name": "Giả mạo", "status": "ACTIVE", "package": "KHAO_SAT"})
    assert r.status_code == 403
    assert db.scalar(select(Client)) is None


def test_ho_so_thuong_hieu_va_doan_tom_tat(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    browser.submit("/khach-hang/moi", {"name": "Tiệm A", "status": "ACTIVE", "package": "KHAO_SAT"})
    bad = browser.submit("/khach-hang/1/thuong-hieu", {"colors": "xanh"})
    assert bad.status_code == 400 and "#RRGGBB" in bad.text
    ok = browser.submit("/khach-hang/1/thuong-hieu", {
        "description": "Sửa xe máy", "services": "Thay nhớt\nVá xe", "areas": "Bình Tân\nQuận 6",
        "colors": "#0055a4", "forbidden": "Không ghi giá"})
    assert ok.status_code == 303
    page = browser.get("/khach-hang/1").text
    assert "Bình Tân, Quận 6" in page and "#0055A4" in page
    assert "Tuyệt đối không viết: Không ghi giá" in page


def test_bien_tap_chi_thay_khach_duoc_giao(browser, make_user):
    make_user("tuan", "owner")
    editor = make_user("lan")
    browser.login("tuan")
    browser.submit("/khach-hang/moi", {"name": "Tiệm A", "status": "ACTIVE", "package": "KHAO_SAT"})
    browser.submit("/khach-hang/moi", {"name": "Tiệm B", "status": "ACTIVE", "package": "KHAO_SAT"})
    browser.submit("/khach-hang/1/giao-viec", {"user_id": str(editor.id), "assigned": "1"})
    browser.cookies.clear()

    browser.login("lan")
    lst = browser.get("/khach-hang").text
    assert "Tiệm A" in lst and "Tiệm B" not in lst
    assert browser.get("/khach-hang/2").status_code == 404
    # Biên tập viên sửa được hồ sơ thương hiệu của khách được giao, nhưng không tạo hay sửa thông tin khách.
    assert browser.submit("/khach-hang/1/thuong-hieu", {"voice": "Vui vẻ"}).status_code == 303
    assert browser.get("/khach-hang/1/sua").status_code == 403
    assert browser.submit("/khach-hang/moi", {"name": "X", "status": "ACTIVE", "package": "KHAO_SAT"}).status_code == 403


def test_khoa_tai_khoan_dang_xuat_ngay(browser, make_user, engine):
    from fastapi.testclient import TestClient
    from app.main import app
    make_user("tuan", "owner")
    editor = make_user("lan")
    with TestClient(app) as other:
        other.post("/dang-nhap", data={"username": "lan", "password": "matkhau-test-123"})
        assert other.get("/khach-hang", follow_redirects=False).status_code == 200
        browser.login("tuan")
        assert browser.submit(f"/tai-khoan/{editor.id}/trang-thai", {"active": "0"}).status_code == 303
        assert other.get("/khach-hang", follow_redirects=False).status_code == 303


def test_tao_thanh_duc_lam_khach_so_1(make_user, db, capsys):
    from scripts import tao_khach_thanh_duc
    make_user("tuan", "owner")
    assert tao_khach_thanh_duc.main() == 0
    assert tao_khach_thanh_duc.main() == 0  # chạy lại không tạo trùng
    rows = db.scalars(select(Client)).all()
    assert len(rows) == 1 and rows[0].code == "KH001" and rows[0].package == "NOI_BO"
    assert "Không ghi giá" in rows[0].brand.forbidden
    assert "bỏ qua" in capsys.readouterr().out
