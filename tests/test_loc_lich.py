"""Lịch nội dung: lọc theo trạng thái/kênh, mới nhất trước, tìm theo tiêu đề/từ khóa (10/12/2026)."""
import pytest

from app import content
from app.clients import ClientInput, create_client
from app.models import Keyword


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    kw = Keyword(client_id=c.id, keyword="nạp mực quận 7", keyword_plain="nap muc quan 7", status="CHOSEN")
    db.add(kw)
    db.flush()
    a = content.create_item(db, owner, c.id, "Bài đầu tháng Alpha", "WEB", "2026-12-01")
    b = content.create_item(db, owner, c.id, "Bài cuối tháng Beta", "FACEBOOK", "2026-12-20", keyword_id=kw.id)
    content.create_item(db, owner, c.id, "Bài tháng trước Gamma", "WEB", "2026-11-05")
    a.status = "PUBLISHED"
    db.commit()
    return c, a, b


def _list(page):
    return page.split('class="cal-list"')[1] if 'class="cal-list"' in page else ""


def test_mac_dinh_moi_nhat_truoc_va_sap_cu(browser, khach):
    c, a, b = khach
    browser.login("tuan")
    page = _list(browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12").text)
    assert page.index("Beta") < page.index("Alpha")
    page = _list(browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&sap=cu").text)
    assert page.index("Alpha") < page.index("Beta")


def test_loc_trang_thai_va_kenh(browser, khach):
    c, a, b = khach
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12").text
    assert "trang_thai=PUBLISHED" in html and "kenh=FACEBOOK" in html  # nhãn đếm bấm được
    page = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&trang_thai=PUBLISHED").text
    assert "Alpha" in _list(page) and "Beta" not in _list(page) and "Bỏ lọc" in page
    page = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&kenh=FACEBOOK").text
    assert "Beta" in _list(page) and "Alpha" not in _list(page)
    page = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&kenh=FACEBOOK&trang_thai=PUBLISHED").text
    assert "Không có bài nào khớp" in page
    assert browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&trang_thai=xyz").status_code == 200


def test_tim_moi_thang_khong_dau(browser, khach):
    c, a, b = khach
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&q=gamma").text
    assert "Gamma" in _list(page) and "Alpha" not in _list(page) and "mọi tháng" in page
    page = browser.get(f"/khach-hang/{c.id}/lich?q=nap+muc+quan+7").text  # tìm theo từ khóa, không dấu
    assert "Beta" in _list(page) and "Alpha" not in _list(page)


def test_lich_dong_chia_trang_giu_bo_loc(browser, db, owner, khach):
    c, a, b = khach
    for i in range(55):
        content.create_item(db, owner, c.id, f"Bài web số {i:02d}", "WEB", f"2026-12-{1 + i % 28:02d}")
    db.commit()
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&kenh=WEB").text
    assert "1–50 / 56" in html and "kenh=WEB" in html and "trang=2" in html
    html = browser.get(f"/khach-hang/{c.id}/lich?thang=2026-12&kenh=WEB&trang=2").text
    assert "51–56 / 56" in html and "Beta" not in html
