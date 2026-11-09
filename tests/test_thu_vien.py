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


def test_chon_nhieu_anh_ngung_dung_tai_ve_xoa_han(browser, db, owner, khach, make_user):  # noqa: F811
    import io
    import zipfile
    from app import studio
    from app.images import path_of
    from app.models import MediaAsset
    a1, a2, a3, a4 = [_asset(db, khach, f"Máy in số {i}", kind="ANH") for i in range(4)]
    # a3 đang dùng (giả lập): xóa hẳn thì chỉ chuyển Ngừng dùng.
    busy = {a3.id: "đang nằm trong bài viết"}
    real = studio.assets_in_use
    studio_busy = lambda s, cid, rows: {k: v for k, v in busy.items() if k in {a.id for a in rows}}  # noqa: E731
    browser.login("tuan")
    page = f"/thu-vien?khach={khach.id}"
    text = browser.get(page).text
    assert 'id="lib-bulk"' in text and text.count('name="ids"') == 4 and "Xóa hẳn" in text

    def bulk(action, ids):
        return browser.submit("/thu-vien/hang-loat", {"client_id": khach.id, "loai": "ANH", "action": action,
                                                      "ids": [str(i) for i in ids]}, page=page)

    r = bulk("TAI", [a1.id, a2.id])
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert len(zipfile.ZipFile(io.BytesIO(r.content)).namelist()) == 2

    r = bulk("NGUNG", [a1.id, a2.id])
    assert r.status_code == 303 and "Ng%E1%BB%ABng+d%C3%B9ng%3A+2" in r.headers["location"]
    db.expire_all()
    assert db.get(MediaAsset, a1.id).status == "RETIRED" and db.get(MediaAsset, a4.id).status == "READY"
    bulk("DUNG_LAI", [a1.id])
    db.expire_all()
    assert db.get(MediaAsset, a1.id).status == "READY"

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(studio, "assets_in_use", studio_busy)
    id3, id4, f4 = a3.id, a4.id, db.get(MediaAsset, a4.id).file
    r = bulk("XOA", [id3, id4])
    mp.undo()
    assert real is studio.assets_in_use
    db.expire_all()
    assert db.get(MediaAsset, id4) is None and not path_of(f4).exists()
    assert db.get(MediaAsset, id3).status == "RETIRED"
    assert "%23" + str(id3) in r.headers["location"]

    # Người khác (không phải Chủ, không phụ trách khách) không xóa được.
    make_user("nhanvien")
    browser.cookies.clear()
    browser.login("nhanvien")
    id1 = a1.id
    r = bulk("XOA", [id1])
    db.expire_all()
    assert db.get(MediaAsset, id1) is not None


def test_anh_dang_dung_khong_xoa_duoc(db, owner, khach):  # noqa: F811
    from app import studio
    from app.models import MediaProject
    a, b, c = [_asset(db, khach, f"Ảnh {i}") for i in range(3)]
    b.wp_media_id = 55
    p = studio._new(khach.id, "t", "SAN_PHAM", "Máy", "", "1", "", "FACEBOOK")
    p.photo1 = c.file
    db.add(p)
    db.commit()
    busy = studio.assets_in_use(db, khach.id, [a, b, c])
    assert set(busy) == {b.id, c.id} and isinstance(db.get(MediaProject, p.id), MediaProject)
