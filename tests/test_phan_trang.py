"""Danh sách dài được chia trang, chuyển trang vẫn giữ tab lọc và ô tìm kiếm."""
import pytest

from app.clients import ClientInput, create_client
from app.models import Keyword, WebItem


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    return create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))


def test_bai_tren_web_chia_trang_giu_tab(db, owner, tiem, browser):
    for i in range(1, 101):
        db.add(WebItem(client_id=tiem.id, kind="post", wp_id=i, title=f"Bài số {i:03d}"))
    for i in range(1, 6):
        db.add(WebItem(client_id=tiem.id, kind="product", wp_id=1000 + i, title=f"Sản phẩm {i}"))
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/tren-web"
    html = browser.get(page).text
    assert html.count('class="thumb') == 50 and "Tất cả (105)" in html
    assert "1–50 / 105" in html and 'href="?trang=2"' in html
    html = browser.get(page + "?trang=3").text
    assert html.count('class="thumb') == 5 and "101–105 / 105" in html
    # Tab Bài viết: link chuyển trang mang theo loai=post.
    html = browser.get(page + "?loai=post").text
    assert "Sản phẩm 1" not in html and 'href="?loai=post&amp;trang=2"' in html
    html = browser.get(page + "?loai=post&trang=2").text
    assert html.count('class="thumb') == 50 and 'href="?loai=post"' in html  # nút về trang 1
    # Số trang sai thì về trang gần nhất, không lỗi.
    assert browser.get(page + "?trang=99").status_code == 200
    assert browser.get(page + "?trang=abc").status_code == 200
    # Ít bài thì không hiện thanh chuyển trang.
    assert "pager" not in browser.get(page + "?loai=product").text


def test_tu_khoa_chia_trang_giu_bo_loc(db, owner, tiem, browser):
    for i in range(120):
        db.add(Keyword(client_id=tiem.id, keyword=f"nạp mực {i}", area="Bình Tân" if i % 2 else "Quận 6", source="NHAP_TAY", keyword_plain=f"nap muc {i}"))
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/tu-khoa"
    html = browser.get(page).text
    assert html.count('name="ids"') == 50 and "120 từ khóa" in html
    html = browser.get(page + "?area=Bình Tân&trang=2").text
    assert html.count('name="ids"') == 10 and "51–60 / 60" in html and "area=B%C3%ACnh+T%C3%A2n" in html


def test_an_muc_trang(db, owner, tiem, browser):
    db.add(WebItem(client_id=tiem.id, kind="page", wp_id=1, title="Giỏ hàng"))
    db.add(WebItem(client_id=tiem.id, kind="post", wp_id=2, title="Nạp mực Bình Tân"))
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/tren-web"
    html = browser.get(page).text
    assert "Nạp mực Bình Tân" in html and "Giỏ hàng" not in html
    assert "Tất cả (1)" in html and "?loai=page" not in html
    assert "Giỏ hàng" not in browser.get(page + "?loai=page").text


def test_tim_bai_theo_ten(db, owner, tiem, browser):
    db.add(WebItem(client_id=tiem.id, kind="product", wp_id=1, title="Máy in a3 HP MFP M42625dn + khay ADF", slug="may-in-a3-hp-m42625dn"))
    db.add(WebItem(client_id=tiem.id, kind="product", wp_id=2, title="Máy in HP 108w", slug="may-in-hp-108w"))
    db.add(WebItem(client_id=tiem.id, kind="post", wp_id=3, title="Nạp mực Bình Tân", slug="nap-muc-binh-tan"))
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/tren-web"
    html = browser.get(page + "?tim=m42625").text
    assert "M42625dn" in html and "HP 108w" not in html and "Nạp mực Bình Tân" not in html
    assert 'href="?loai=product&amp;tim=m42625"' in html
    html = browser.get(page + "?tim=nap muc").text
    assert "Nạp mực Bình Tân" in html and "M42625dn" not in html


def test_san_pham_va_khach_hoi_chia_trang(db, owner, tiem, browser):
    """10/12/2026: mọi danh sách dài đều chia trang (trước đây khách hỏi chỉ hiện 30 dòng mới nhất, mất dòng cũ)."""
    from datetime import datetime, timedelta, timezone
    from app.models import Lead, Product
    for i in range(1, 56):
        db.add(Product(client_id=tiem.id, source="TAY", ext_code=f"TD-{i:04d}", name=f"Hộp mực {i}"))
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for i in range(1, 36):
        db.add(Lead(client_id=tiem.id, code=f"K{i:04d}", at=t0 + timedelta(hours=i), channel="ZALO", need=f"Hỏi {i:03d}"))
    db.commit()
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{tiem.id}/san-pham").text
    assert "1–50 / 55" in html and "TD-0051" not in html
    assert "TD-0051" in browser.get(f"/khach-hang/{tiem.id}/san-pham?trang=2").text
    html = browser.get(f"/khach-hang/{tiem.id}/khach-hoi").text
    assert "1–30 / 35" in html and "Hỏi 035" in html and "Hỏi 001" not in html
    assert "Hỏi 001" in browser.get(f"/khach-hang/{tiem.id}/khach-hoi?trang=2").text


def test_hai_danh_sach_mot_trang_giu_trang_cua_nhau(browser):
    """Trang có hai danh sách (bình luận + bài Facebook): mỗi cái một tham số, chuyển trang cái này không mất trang cái kia."""
    from starlette.requests import Request
    from app.web import Page
    req = Request({"type": "http", "query_string": b"trang_bl=2&trang_bai=3", "headers": []})
    a, b = Page(req, range(100), 20, param="trang_bl"), Page(req, range(100), 20, param="trang_bai")
    assert a.page == 2 and b.page == 3
    assert a.link(4) == "?trang_bai=3&trang_bl=4" and b.link(1) == "?trang_bl=2"
