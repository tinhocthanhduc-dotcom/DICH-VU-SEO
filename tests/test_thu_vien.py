"""Trang Thư viện: thẻ ảnh gọn, nhãn cỡ ngắn, phân trang giữ bộ lọc, sửa xong quay về đúng trang."""
from app import images
from app.web.studio_views import LIBRARY_PER_PAGE
from tests.test_anh_trong_bai import _asset, khach, owner  # noqa: F401


def test_nhan_co_gon():
    assert images.size_short("NGANG") == "Ngang 1200×630"
    assert images.size_short("DOC") == "Dọc 1080×1350"
    assert images.size_short("VUONG") == "Vuông 1080×1080"
    assert images.size_short("1600x900") == "Ngang 1600×900"
    assert images.size_short("") == ""


def test_phan_trang_thu_vien(browser, db, owner, khach):  # noqa: F811
    assets = [_asset(db, khach, f"Máy in số {i}", kind="ANH") for i in range(LIBRARY_PER_PAGE + 3)]
    assets[0].size = "DOC"
    db.commit()
    browser.login("tuan")
    page1 = browser.get(f"/thu-vien?khach={khach.id}").text
    assert f"{LIBRARY_PER_PAGE + 3} ảnh" in page1 and "trang 1/2" in page1
    assert page1.count('class="lib-card') == LIBRARY_PER_PAGE
    page2 = browser.get(f"/thu-vien?khach={khach.id}&trang=2").text
    assert page2.count('class="lib-card') == 3 and "Dọc 1080×1350" in page2

    r = browser.post(f"/thu-vien/{assets[0].id}/trang-thai", follow_redirects=False,
                     data={"csrf": browser.csrf(f"/thu-vien?khach={khach.id}&trang=2"), "active": "0", "trang": "2"})
    assert r.status_code == 303 and "trang=2" in r.headers["location"]
    assert "lib-card retired" in browser.get(r.headers["location"].split("#")[0]).text
