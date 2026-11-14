from datetime import date, datetime, timezone

import pytest

from app import content, overview
from app.clients import ClientInput, create_client
from app.models import ContentEvent, Keyword, WebConnection


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    c.auto_write = False
    db.commit()
    return c


def _item(db, owner, client, title, status="IDEA", planned="", **kw):
    i = content.create_item(db, owner, client.id, title, planned_date=planned)
    i.status = status
    for k, v in kw.items():
        setattr(i, k, v)
    db.commit()
    return i


def _steps(ov):
    return {s.label: s for s in ov.setup}


def test_khach_moi_bao_thieu_thiet_lap(db, owner, tiem):
    ov = overview.build(db, owner, tiem, today=date(2026, 11, 9))
    s = _steps(ov)
    assert not s["Hồ sơ thương hiệu"].done and s["Hồ sơ thương hiệu"].url.endswith("/thuong-hieu")
    assert not s["Kết nối WordPress"].done and s["Kết nối WordPress"].url.endswith("/ket-noi")
    assert not s["Từ khóa đã chọn"].done
    assert [m.label for m in ov.setup_missing] == ["Hồ sơ thương hiệu", "Kết nối WordPress", "Từ khóa đã chọn"]
    assert not s["Số liệu Google"].required and s["Số liệu Google"].url == "/cai-dat/google"


def test_du_thiet_lap(db, owner, tiem):
    b = tiem.brand
    b.description, b.services, b.areas = "Tiệm sửa máy in", "Sửa máy in", ["Bình Tân"]
    db.add(WebConnection(client_id=tiem.id, wp_url="https://a.vn", wp_user="u", wp_password_enc="x"))
    db.add(Keyword(client_id=tiem.id, keyword="sửa máy in bình tân", keyword_plain="sua may in binh tan", status="CHOSEN"))
    db.commit()
    db.refresh(tiem)
    ov = overview.build(db, owner, tiem, today=date(2026, 11, 9))
    assert ov.setup_missing == []

    tiem.web_sync_error = "Web trả lỗi 401"
    db.commit()
    s = _steps(overview.build(db, owner, tiem, today=date(2026, 11, 9)))
    assert not s["Kết nối WordPress"].done and "401" in s["Kết nối WordPress"].detail


def test_ho_so_thieu_noi_ro_muc_nao(db, owner, tiem):
    tiem.brand.description = "Tiệm"
    db.commit()
    s = _steps(overview.build(db, owner, tiem, today=date(2026, 11, 9)))
    assert "dịch vụ chính" in s["Hồ sơ thương hiệu"].detail and "khu vực" in s["Hồ sơ thương hiệu"].detail


def test_dang_cho_va_viec_tiep_theo(db, owner, tiem):
    today = date(2026, 11, 9)
    nhap = _item(db, owner, tiem, "Bài nháp", "DRAFT")
    cho = _item(db, owner, tiem, "Chờ khách", "CLIENT_REVIEW")
    db.add(ContentEvent(content_id=cho.id, actor="Tuan", action="Gửi khách duyệt",
                        at=datetime(2026, 11, 5, 3, tzinfo=timezone.utc)))
    hen = _item(db, owner, tiem, "Đã hẹn", "ON_WEB_DRAFT", planned="2026-11-20")
    tre = _item(db, owner, tiem, "Trễ", "IDEA", planned="2026-11-02")
    _item(db, owner, tiem, "Đang viết", "IDEA", ai_status="RUNNING")
    _item(db, owner, tiem, "Đã đăng", "PUBLISHED", planned="2026-11-03")
    db.commit()

    ov = overview.build(db, owner, tiem, today=today)
    by = {g.label: g for g in ov.groups}
    assert [i.id for i, _ in by["Chờ anh đọc và duyệt"].items] == [nhap.id]
    assert by["Chờ anh đọc và duyệt"].items[0][1] == "Anh đọc bài, ổn thì bấm Nhóm duyệt"
    assert by["Đang chờ khách duyệt"].items[0][1] == "Đang chờ khách duyệt từ 05/11"
    assert by["Đã hẹn ngày, web tự đăng"].items[0] == (hen, "Đã hẹn, web tự đăng 8:00 ngày 20/11")
    assert [i.id for i, _ in by["Quá ngày đăng mà chưa duyệt xong"].items] == [tre.id]
    assert by["Máy đang viết"].who == "máy"
    assert ov.groups[0].label == "Quá ngày đăng mà chưa duyệt xong"


def test_thang_nay_tinh_con_thieu(db, owner, tiem):
    tiem.weekly_posts = 3
    db.commit()
    _item(db, owner, tiem, "A", "PUBLISHED", planned="2026-11-03")
    _item(db, owner, tiem, "B", "ON_WEB_DRAFT", planned="2026-11-20")
    _item(db, owner, tiem, "C", "DRAFT", planned="2026-11-25")
    m = overview.build(db, owner, tiem, today=date(2026, 11, 9)).month
    assert m.target == 13 and m.planned == 3 and m.published == 2 and m.missing == 10


def test_noi_bo_huong_dan_duyet_va_dang(db, owner, tiem):
    tiem.package = "NOI_BO"
    db.commit()
    i = _item(db, owner, tiem, "Nội bộ", "DRAFT")
    assert overview.next_step(i, date(2026, 11, 9)) == "Anh đọc bài, ổn thì bấm Duyệt và đăng"


def test_trang_khach_va_lich_hien_viec(browser, db, owner, tiem):
    _item(db, owner, tiem, "Bài nháp hiện ở tổng quan", "DRAFT", planned=date.today().isoformat())
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{tiem.id}")
    assert r.status_code == 200
    assert "còn thiếu 3 mục bắt buộc" in r.text
    assert "Bài nháp hiện ở tổng quan" in r.text and "Anh đọc bài, ổn thì bấm Nhóm duyệt" in r.text
    r = browser.get(f"/khach-hang/{tiem.id}/lich")
    assert "Việc tiếp theo" in r.text and "Anh đọc bài, ổn thì bấm Nhóm duyệt" in r.text


def test_loi_lay_bai_cu_ghi_gio_gon_va_xoa_khi_kiem_tra_lai(db, owner, tiem, browser, monkeypatch):
    content.save_connection(db, owner, tiem.id, "https://tiema.vn", "admin", "abcd efgh")
    tiem.web_sync_error = ("Web của khách đang bị lỗi phía máy chủ. (Chi tiết: lỗi 500: <!DOCTYPE html> <html dir='ltr'>"
                           "<head><meta charset=\"UTF-8\" /><title>Database Error</title>")
    tiem.web_synced_at = datetime(2026, 11, 14, 8, 5, tzinfo=timezone.utc)
    db.commit()
    text, url, action = [w for w in overview.warnings(db, tiem) if w[2] == "Kiểm tra kết nối"][0]
    assert "15:05 ngày 14/11" in text and "<!DOCTYPE" not in text and "Database Error" in text
    assert action == "Kiểm tra kết nối"

    monkeypatch.setattr("app.web_publish.WordPress.whoami", lambda self: "admin")
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/ket-noi"
    r = browser.post(page, data={"wp_url": "https://tiema.vn", "wp_user": "admin", "wp_password": "",
                                 "csrf": browser.csrf(page)}, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    assert db.get(type(tiem), tiem.id).web_sync_error == ""
    assert not any("lấy bài" in w[0] for w in overview.warnings(db, db.get(type(tiem), tiem.id)))
