from datetime import date

import pytest

from app import reports, reviews
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ReviewSnapshot

LINK = "https://g.page/r/CTs3U_20CXmkEBM/review"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", phone="0888304668"))
    c.auto_write = False
    db.commit()
    return c


def test_link_chi_nhan_link_google():
    assert reviews.clean_link(LINK) == LINK
    assert reviews.clean_link("g.page/r/abc/review") == "https://g.page/r/abc/review"
    assert reviews.clean_link("  ") == ""
    for bad in ("https://evil.com/review", "http://g.page/r/x/review", "https://g.page.evil.com/r", "javascript:alert(1)"):
        with pytest.raises(BusinessError):
            reviews.clean_link(bad)


def test_ghi_so_sua_cung_ngay_va_tom_tat_thang(db, owner, tiem):
    reviews.add_snapshot(db, owner, tiem.id, "4,7", "15", "2026-10-31")
    reviews.add_snapshot(db, owner, tiem.id, "4.6", "18", "2026-11-10")
    reviews.add_snapshot(db, owner, tiem.id, "4,8", "21", "2026-11-10", "sửa lại")  # cùng ngày: sửa dòng cũ
    assert db.query(ReviewSnapshot).count() == 2
    for rating, count in (("6", "1"), ("0", "1"), ("4,5", "-1"), ("abc", "1")):
        with pytest.raises(BusinessError):
            reviews.add_snapshot(db, owner, tiem.id, rating, count, "2026-11-11")
    s = reviews.month_summary(db, tiem.id, date(2026, 11, 1), date(2026, 11, 30))
    assert s == {"rating": 4.8, "count": 21, "on": "2026-11-10", "prev_rating": 4.7, "prev_count": 15, "new": 6}
    assert reviews.month_summary(db, tiem.id, date(2026, 12, 1), date(2026, 12, 31)) is None
    first = reviews.month_summary(db, tiem.id, date(2026, 10, 1), date(2026, 10, 31))
    assert first["count"] == 15 and first["new"] is None


def test_bao_cao_thang_co_danh_gia(db, owner, tiem):
    reviews.add_snapshot(db, owner, tiem.id, "4,7", "15", "2026-10-31")
    reviews.add_snapshot(db, owner, tiem.id, "4,8", "21", "2026-11-10")
    r = reports.fetch(db, owner, tiem.id, date(2026, 11, 1), today=date(2026, 11, 30))
    assert r.data["reviews"]["new"] == 6
    assert "Google Maps: 4,8 sao trên 21 đánh giá, thêm 6 đánh giá mới trong tháng." in r.data["highlights"]


def test_tin_mau_khong_loc_khach(db, owner, tiem):
    reviews.save_link(db, owner, tiem.id, LINK)
    msgs = reviews.messages(tiem)
    assert len(msgs) == 3 and all(LINK in m["text"] and "Tiệm A" in m["text"] for m in msgs)
    assert not any("hài lòng" in m["text"].lower() for m in msgs)


def test_trang_danh_gia_qr_va_the_in(browser, db, owner, tiem, make_user):
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{tiem.id}/danh-gia")
    assert page.status_code == 200 and "Link xin đánh giá" in page.text and "Tin Zalo mẫu" not in page.text
    assert browser.get(f"/khach-hang/{tiem.id}/danh-gia/in").status_code == 404
    bad = browser.submit(f"/khach-hang/{tiem.id}/danh-gia/link", {"review_link": "https://evil.com/x"},
                         page=f"/khach-hang/{tiem.id}/danh-gia")
    assert bad.status_code == 400 and "link Google" in bad.text
    r = browser.submit(f"/khach-hang/{tiem.id}/danh-gia/link", {"review_link": LINK}, page=f"/khach-hang/{tiem.id}/danh-gia")
    assert r.status_code == 303
    page = browser.get(f"/khach-hang/{tiem.id}/danh-gia").text
    assert "Tin Zalo mẫu" in page and "data:image/png;base64," in page and LINK in page
    r = browser.submit(f"/khach-hang/{tiem.id}/danh-gia/ghi-so", {"rating": "4,7", "count": "15", "taken_on": "2026-11-12"},
                       page=f"/khach-hang/{tiem.id}/danh-gia")
    assert r.status_code == 303 and "4.7" in browser.get(f"/khach-hang/{tiem.id}/danh-gia").text
    qr = browser.get(f"/khach-hang/{tiem.id}/danh-gia/qr.png")
    assert qr.status_code == 200 and qr.content[:8] == b"\x89PNG\r\n\x1a\n"
    card = browser.get(f"/khach-hang/{tiem.id}/danh-gia/in").text
    assert card.count('class="qr"') == 4 and "Tiệm A" in card and "0888304668" in card

    make_user("lan")
    browser.cookies.clear()
    browser.login("lan")
    assert browser.get(f"/khach-hang/{tiem.id}/danh-gia").status_code == 404
