"""Bộ ảnh sản phẩm: hồ sơ thông số có nguồn + xác nhận, ảnh 01 và 03 cùng khung 1080, tải cả bộ đúng tên file."""
import io
import json
import zipfile

import pytest
from PIL import Image

from app import images, product_sets, studio
from app.errors import BusinessError
from app.image_render import Design, render
from app.models import MediaProject
from tests.test_thong_so import _shop, noi_bo, owner  # noqa: F401  (fixture dùng chung)


def _product(db, user, client):
    return studio.products(db, user, client.id, "108w", http=_shop())[0]


def test_ten_file_va_doc_thong_so():
    assert product_sets.slugify("Máy in laser đen trắng HP 108W") == "may-in-laser-den-trang-hp-108w"
    assert product_sets.default_slug("Máy in laser đen trắng HP 108W") == "hp-108w"
    assert product_sets.default_slug("Máy in HP Laser 108w") == "hp-laser-108w"
    assert product_sets.default_slug("Đồ dùng") == "do-dung"
    assert product_sets.parse_rows("20 trang/phút | Tốc độ in\n\nUSB | Kết nối\n | rỗng") == [
        ["20 trang/phút", "Tốc độ in"], ["USB", "Kết nối"]]


def test_anh_01_may_chiem_phan_lon_khung():
    photo = Image.new("RGB", (1254, 1254), (255, 255, 255))
    photo.paste((40, 40, 40), (400, 450, 850, 800))  # máy nhỏ giữa nhiều lề trắng
    out = render(Design(template="ANH_SP", width=1080, height=1080, headline="", photo1=photo))
    assert out.size == (1080, 1080)
    dark = [x for x in range(1080) if out.getpixel((x, 540))[0] < 128]
    assert dark and dark[-1] - dark[0] > 1080 * 0.8   # cắt lề trắng thừa rồi phóng to
    assert out.getpixel((5, 5)) == (255, 255, 255)     # còn lề trắng quanh máy


def test_tao_bo_chi_in_thong_so_da_xac_nhan(db, owner, noi_bo):
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert sheet.file_slug == "hp-laser-108w" and sheet.batch.startswith("BO-") and sheet.photo
    assert sheet.rows and all(r["source"] == "Web" and not r["ok"] for r in sheet.rows)
    projects = product_sets.set_projects(db, sheet)
    assert set(projects) == {"01", "03"}
    p01, p03 = projects["01"], projects["03"]
    assert p01.template == "ANH_SP" and p01.sizes == ["VUONG"] and p03.template == "THONG_SO"
    a01 = product_sets.latest_image(p01)
    assert a01 is not None and a01.file.endswith(".png")
    assert Image.open(images.path_of(a01.file)).size == (1080, 1080)
    assert p03.specs == [] and product_sets.latest_image(p03) is None   # chưa xác nhận thì chưa in thông số
    rows = product_sets.overview(db, sheet)
    assert [r["file"] for r in rows] == ["hp-laser-108w-01-san-pham", "hp-laser-108w-02-ket-noi",
                                         "hp-laser-108w-03-thong-so", "hp-laser-108w-04-chon-mua",
                                         "hp-laser-108w-05-muc-tuong-thich"]
    assert "mặt sau" in rows[1]["note"] and rows[1]["project"] is None

    # Bấm lại "Làm bộ ảnh" khi bộ còn đang làm: mở lại bộ cũ, không nhân đôi phiếu
    again = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert again.id == sheet.id and len(product_sets.set_projects(db, again)) == 2

    form = {"label": [r["label"] for r in sheet.rows] + ["Kết nối", "Khay"],
            "value": [r["value"] for r in sheet.rows] + ["USB 2.0 • Wi-Fi • Wi-Fi Direct", "150 tờ"],
            "source": [r["source"] for r in sheet.rows] + ["Hãng", "Hãng"],
            "ok": [str(i) for i in range(len(sheet.rows) + 2)], "cta": "BAO_GIA", "file_slug": "HP Laser 108w"}
    sheet = product_sets.save_sheet(db, owner, sheet.id, form)
    assert len(sheet.rows) == len(form["label"]) and sheet.file_slug == "hp-laser-108w"
    db.expire_all()
    p03 = db.get(MediaProject, p03.id)
    assert len(p03.specs) == min(5, len(form["label"])) and p03.cta == "Yêu cầu báo giá"
    assert product_sets.latest_image(p03) is not None
    d = images._design(p03, "THONG_SO", "VUONG", p03.headline, "", "", True, p03.photo1, "")
    assert d.cta == "Yêu cầu báo giá"

    # Đổi thứ tự, bỏ dòng
    first = sheet.rows[0]["label"]
    sheet = product_sets.save_sheet(db, owner, sheet.id, {**form, "move": "down:0"})
    assert sheet.rows[1]["label"] == first
    n = len(sheet.rows)
    sheet = product_sets.save_sheet(db, owner, sheet.id, {**form, "move": "drop:0"})
    assert len(sheet.rows) == n - 1

    with pytest.raises(BusinessError) as e:   # khách không cho ghi giá: chặn cả trong hồ sơ
        product_sets.save_sheet(db, owner, sheet.id, {**form, "value": ["Giá 2.990.000đ"], "label": ["Giá"],
                                                      "source": ["Web"], "ok": ["0"]})
    assert e.value.code == "PRICE_IN_IMAGE"


def test_khong_dua_phi_giao_hang_len_anh(db, owner, noi_bo):
    from app.clients import save_brand
    save_brand(db, owner, noi_bo.id, {"colors": "#E31B23\n#102A4C", "tagline": "Phí giao hàng báo riêng"})
    db.expire_all()

    class P:
        client = noi_bo
        specs, maker, cta = [["64 MB", "Bộ nhớ"]], "", ""
    d = images._design(P(), "THONG_SO", "VUONG", "HP Laser 108w", "", "", True, "", "")
    assert d.footer_note == ""


def test_trang_bo_anh_duyet_va_tai_ve(browser, db, owner, noi_bo):
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    browser.login("tuan")
    assert "Bộ ảnh sản phẩm" in browser.get(f"/xuong-anh?khach={noi_bo.id}").text
    assert sheet.title in browser.get(f"/xuong-anh/bo?khach={noi_bo.id}").text
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "hp-laser-108w-03-thong-so" in page and 'name="ok"' in page and "Đợt 2" in page
    p01 = product_sets.set_projects(db, sheet)["01"]
    assert "Quay lại bộ ảnh" in browser.get(f"/xuong-anh/{p01.id}").text
    r = browser.get(f"/xuong-anh/bo?khach={noi_bo.id}&bo={sheet.batch}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/xuong-anh/bo/{sheet.id}"

    assert browser.get(f"/xuong-anh/bo/{sheet.id}/tai").status_code == 403   # chưa duyệt thì chưa tải
    r = browser.submit(f"/xuong-anh/bo/{sheet.id}/thong-so",
                       {"label": ["Tốc độ in", "Kết nối"], "value": ["20 trang/phút", "USB 2.0 • Wi-Fi"],
                        "source": ["Web", "Hãng"], "ok": ["0", "1"], "cta": "TU_VAN", "file_slug": "hp-laser-108w"},
                       page=f"/xuong-anh/bo/{sheet.id}")
    assert r.status_code == 303
    sheet_img = browser.get(f"/xuong-anh/bo/{sheet.id}/tong-hop.jpg")
    assert sheet_img.status_code == 200 and Image.open(io.BytesIO(sheet_img.content)).width > 1600
    r = browser.submit(f"/xuong-anh/bo/{sheet.id}/duyet", {}, page=f"/xuong-anh/bo/{sheet.id}")
    assert r.status_code == 303 and "2" in r.headers["location"]
    r = browser.get(f"/xuong-anh/bo/{sheet.id}/tai")
    assert r.status_code == 200 and "hp-laser-108w-bo-anh.zip" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"png/hp-laser-108w-01-san-pham.png", "webp/hp-laser-108w-01-san-pham.webp",
            "png/hp-laser-108w-03-thong-so.png", "webp/hp-laser-108w-03-thong-so.webp",
            "hp-laser-108w-tong-hop.jpg", "hp-laser-108w-nguon.json"} == names
    assert Image.open(io.BytesIO(z.read("webp/hp-laser-108w-03-thong-so.webp"))).size == (1080, 1080)
    src = json.loads(z.read("hp-laser-108w-nguon.json"))
    assert src["loi_moi"] == "Liên hệ tư vấn" and src["thong_so"][1]["nguon"] == "Hãng"
    assert [a["so"] for a in src["anh"]] == ["01", "02", "03", "04", "05"]

    # Bộ đã duyệt xong: bấm "Làm bộ ảnh" lần nữa thì mở bộ mới, giữ hồ sơ thông số
    old_batch = sheet.batch
    db.expire_all()
    again = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert again.id == sheet.id and again.batch != old_batch
    assert set(product_sets.set_projects(db, again)) == {"01", "03"}
    assert [r["label"] for r in again.rows][:2] == ["Tốc độ in", "Kết nối"]
