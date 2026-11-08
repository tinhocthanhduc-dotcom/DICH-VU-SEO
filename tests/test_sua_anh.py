"""Trình sửa ảnh: lưu thành bản mới (không ghi đè), đi đúng chỗ (tư liệu gốc / phiếu), AI tách nền và làm đẹp."""
import io

import pytest
from PIL import Image, ImageDraw

from app import editor, images, studio
from app.models import MediaAsset, MediaProject
from tests.test_anh import _jpeg
from tests.test_xuong_anh import khach, owner  # noqa: F401


def _asset(db, client, kind="GOC", desc="Hộp mực HP 05A", status="READY"):
    a = studio.save_raw(db, client.id, "Tuấn", _jpeg(), "ảnh", desc)
    a.kind, a.status = kind, status
    db.commit()
    return a


def _edited(size=(1000, 800), color=(30, 90, 160)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


def _on_white() -> bytes:
    im = Image.new("RGB", (600, 400), (255, 255, 255))
    ImageDraw.Draw(im).rectangle((150, 100, 450, 300), fill=(20, 20, 20))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _post(browser, path, data: bytes, page: str, **fields):
    return browser.post(path, data={"csrf": browser.csrf(page), **fields},
                        files={"image": ("anh.jpg", data, "image/jpeg")})


def test_trang_sua_anh_mo_duoc(browser, db, owner, khach):  # noqa: F811
    a = _asset(db, khach, kind="ANH")
    browser.login("tuan")
    html = browser.get(f"/sua-anh/{a.id}").text
    assert "fabric-5.3.0.min.js" in html and "/static/editor.js?v=" in html and "Lưu bản mới" in html
    assert "AI sửa ảnh" in html and "Tách nền" in html and "tạo phiếu mới để duyệt" in html
    assert browser.get("/static/vendor/fabric-5.3.0.min.js").status_code == 200
    assert browser.get("/static/editor.js").status_code == 200
    assert browser.get("/font/bold.ttf").headers["content-type"] == "font/ttf"
    assert browser.get("/font/..%2Fconfig.ttf").status_code == 404
    lib = browser.get(f"/thu-vien?khach={khach.id}").text
    assert f'href="/sua-anh/{a.id}"' in lib


def test_luu_tu_lieu_goc_thanh_ban_moi(browser, db, owner, khach):  # noqa: F811
    a = _asset(db, khach)
    browser.login("tuan")
    r = _post(browser, f"/sua-anh/{a.id}/luu", _edited(), f"/sua-anh/{a.id}", note="Cắt ảnh 1000×800, Thêm chữ")
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith(f"/thu-vien?khach={khach.id}&loai=GOC#a")
    new = db.get(MediaAsset, int(url.split("#a")[1]))
    assert new.parent_id == a.id and new.kind == "GOC" and new.status == "READY" and "đã sửa" in new.tags
    assert new.edit_note == "Cắt ảnh 1000×800, Thêm chữ" and new.file != a.file
    # Ảnh cũ còn nguyên; ảnh sửa tay không tải thẳng về đăng được (phải qua phiếu duyệt).
    assert db.get(MediaAsset, a.id).file == a.file
    assert browser.get(f"/media/{new.id}/tai").status_code == 403
    assert [v.id for v in editor.versions(db, new)] == [a.id, new.id]
    page = browser.get(f"/sua-anh/{new.id}").text
    assert "Các bản đã lưu" in page and "Cắt ảnh 1000×800" in page
    assert "Sửa từ #" in browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").text

    # Lưu và làm phiếu duyệt: phiếu mới mẫu Giữ nguyên ảnh, đúng cỡ ảnh đã sửa, có ảnh ghép thử.
    r = _post(browser, f"/sua-anh/{new.id}/luu", _edited((1200, 630)), f"/sua-anh/{new.id}", mode="phieu")
    p = db.get(MediaProject, int(r.json()["url"].split("/")[2].split("#")[0]))
    assert p.template == "GIU_NGUYEN" and p.sizes == ["NGANG"] and p.status == "DRAFT"
    assert len(studio.previews(p)) == 1


def test_sua_anh_thanh_pham_tao_phieu_moi(browser, db, owner, khach):  # noqa: F811
    a = _asset(db, khach, kind="ANH")
    browser.login("tuan")
    r = _post(browser, f"/sua-anh/{a.id}/luu", _edited((1080, 1080)), f"/sua-anh/{a.id}")
    p = db.get(MediaProject, int(r.json()["url"].split("/")[2].split("#")[0]))
    assert p.template == "GIU_NGUYEN" and p.sizes == ["VUONG"] and p.source_type == "TU_DO"
    assert any("ảnh sửa tay" in h["action"] for h in p.history)
    # Cỡ quá nhỏ để đăng thì báo lỗi dễ hiểu, không tạo gì.
    r = _post(browser, f"/sua-anh/{a.id}/luu", _edited((200, 150)), f"/sua-anh/{a.id}")
    assert r.status_code == 400 and "300–4000" in r.json()["error"]


def _phieu(db, owner, khach):  # noqa: F811
    p = studio.create_project(db, owner, khach.id, "TU_DO", "Hộp mực HP 05A", auto=False)
    studio.update_project(db, owner, p.id, {"template": "GIU_NGUYEN", "sizes": ["VUONG", "DOC"]}, _jpeg())
    studio.preview(db, owner, p.id)
    return p


def test_sua_anh_goc_cua_phieu_thi_phieu_ghep_lai(browser, db, owner, khach):  # noqa: F811
    p = _phieu(db, owner, khach)
    photo = db.query(MediaAsset).filter_by(file=p.photo1).one()
    old_previews = [a.id for a in studio.previews(p)]
    browser.login("tuan")
    page = browser.get(f"/xuong-anh/{p.id}").text
    assert f'/sua-anh/{photo.id}?phieu={p.id}' in page and "Sửa tay" in page
    assert "phiếu dùng ảnh này và ghép lại" in browser.get(f"/sua-anh/{photo.id}?phieu={p.id}").text
    r = _post(browser, f"/sua-anh/{photo.id}/luu", _edited(), f"/sua-anh/{photo.id}?phieu={p.id}", phieu=str(p.id))
    assert r.json()["url"] == f"/xuong-anh/{p.id}#ket-qua"
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.photo1 != photo.file and p.sizes == ["VUONG", "DOC"]
    assert len(studio.previews(p)) == 2 and not set(a.id for a in studio.previews(p)) & set(old_previews)


def test_sua_anh_ghep_cua_phieu_chuyen_giu_nguyen_dung_co(browser, db, owner, khach):  # noqa: F811
    p = studio.create_project(db, owner, khach.id, "TU_DO", "Ưu đãi nạp mực", auto=False)
    studio.preview(db, owner, p.id)
    prev = studio.previews(p)[0]
    w, h = Image.open(images.path_of(prev.file)).size
    size = prev.size
    browser.login("tuan")
    r = _post(browser, f"/sua-anh/{prev.id}/luu", _edited((w, h)), f"/sua-anh/{prev.id}?phieu={p.id}", phieu=str(p.id))
    assert r.json()["url"] == f"/xuong-anh/{p.id}#ket-qua"
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.template == "GIU_NGUYEN" and p.sizes == [size] and len(studio.previews(p)) == 1


def test_ai_tach_nen_va_lam_dep(browser, db, owner, khach):  # noqa: F811
    a = _asset(db, khach)
    browser.login("tuan")
    page = f"/sua-anh/{a.id}"
    r = browser.post("/sua-anh/ai/tach-nen", data={"csrf": browser.csrf(page)},
                     files={"image": ("lop.png", _on_white(), "image/png")})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    out = Image.open(io.BytesIO(r.content))
    assert out.size == (600, 400) and out.mode == "RGBA"  # giữ khổ ảnh để nằm đúng chỗ trên khung
    assert out.getpixel((5, 5))[3] == 0 and out.getpixel((300, 200))[3] == 255
    # Nền lộn xộn mà không có mô hình tách nền: báo lỗi dễ hiểu.
    r = browser.post("/sua-anh/ai/tach-nen", data={"csrf": browser.csrf(page)},
                     files={"image": ("lop.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 400 and "Không tách được nền" in r.json()["error"]
    r = browser.post("/sua-anh/ai/lam-dep", data={"csrf": browser.csrf(page)},
                     files={"image": ("lop.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (1200, 900)
    # Không có mã chống giả mạo thì không chạy.
    r = browser.post("/sua-anh/ai/lam-dep", files={"image": ("lop.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 403


def test_bien_tap_khong_sua_anh_khach_khong_duoc_giao(browser, db, owner, khach, make_user):  # noqa: F811
    a = _asset(db, khach)
    make_user("lan", "editor")
    browser.login("lan")
    assert browser.get(f"/sua-anh/{a.id}").status_code in (403, 404)
    r = browser.post(f"/sua-anh/{a.id}/luu", data={"csrf": browser.csrf()},
                     files={"image": ("anh.jpg", _edited(), "image/jpeg")})
    assert r.status_code in (403, 404)
    assert db.query(MediaAsset).count() == 1


@pytest.mark.parametrize("w,h,key", [(1200, 630, "NGANG"), (1600, 900, "1600x900"), (200, 200, "")])
def test_co_anh_sau_khi_sua(w, h, key):
    assert editor.size_key(w, h) == key
