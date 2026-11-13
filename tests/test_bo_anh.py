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
    assert set(projects) == {"01", "02", "03"}
    p01, p03 = projects["01"], projects["03"]
    p02 = projects["02"]   # ảnh giới thiệu có khung: cùng ảnh thật, khung như mẫu Thông số nhưng không ô thông số
    assert p02.template == "KHUNG_SP" and p02.photo1 == sheet.photo and p02.specs == []
    assert product_sets.latest_image(p02) is not None
    assert p01.template == "ANH_SP" and p01.sizes == ["VUONG"] and p03.template == "THONG_SO"
    a01 = product_sets.latest_image(p01)
    assert a01 is not None and a01.file.endswith(".png")
    assert Image.open(images.path_of(a01.file)).size == (1080, 1080)
    assert p03.specs == [] and product_sets.latest_image(p03) is None   # chưa xác nhận thì chưa in thông số
    rows = product_sets.overview(db, sheet)
    assert [r["file"] for r in rows] == ["hp-laser-108w-01-san-pham", "hp-laser-108w-02-gioi-thieu",
                                         "hp-laser-108w-03-thong-so", "hp-laser-108w-04-chon-mua",
                                         "hp-laser-108w-05-muc-tuong-thich"]

    # Bấm lại "Làm bộ ảnh" khi bộ còn đang làm: mở lại bộ cũ, không nhân đôi phiếu
    again = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert again.id == sheet.id and len(product_sets.set_projects(db, again)) == 3

    form = {"label": [r["label"] for r in sheet.rows] + ["Kết nối", "Khay"],
            "value": [r["value"] for r in sheet.rows] + ["USB 2.0 • Wi-Fi • Wi-Fi Direct", "150 tờ"],
            "source": [r["source"] for r in sheet.rows] + ["Hãng", "Hãng"],
            "ok": [str(i) for i in range(len(sheet.rows) + 2)], "cta": "BAO_GIA", "file_slug": "HP Laser 108w"}
    sheet = product_sets.save_sheet(db, owner, sheet.id, form)
    assert len(sheet.rows) == len(form["label"]) and sheet.file_slug == "hp-laser-108w"
    db.expire_all()
    p03 = db.get(MediaProject, p03.id)
    assert len(p03.specs) == min(8, len(form["label"])) and p03.cta == "Yêu cầu báo giá"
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
    assert "hp-laser-108w-03-thong-so" in page and 'name="ok"' in page and 'id="anh-04"' in page and 'id="anh-02"' not in page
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
            "png/hp-laser-108w-02-gioi-thieu.png", "webp/hp-laser-108w-02-gioi-thieu.webp",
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
    assert set(product_sets.set_projects(db, again)) == {"01", "02", "03"}
    assert [r["label"] for r in again.rows][:2] == ["Tốc độ in", "Kết nối"]


def _png(size=(1200, 800), color=(60, 60, 64)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_mau_ket_noi_chon_mua_muc_ve_duoc():
    base = dict(width=1080, height=1080, headline="Máy in laser đen trắng HP 108W", phone="0888 304 668",
                brand_name="Thành Đức", colors=["#E31B23", "#102A4C"], maker="HP", website="thanhduc.vn")
    photo = Image.new("RGB", (1200, 800), (60, 60, 64))
    for template, layout, ph in (
            ("KET_NOI", {"points": [{"x": 20, "y": 50, "label": "Cổng USB 2.0"}] * 6}, photo),
            ("KET_NOI", {"points": []}, photo),
            ("CHON_MUA", {"fit": ["Văn phòng nhỏ " * 8], "features": ["Kết nối Wi-Fi"] * 4, "notes": ["Không in hai mặt"]},
             None),
            ("CHON_MUA", {}, None),
            ("MUC", {"oem": "HP 110A (W1112A)", "compat": "", "rows": [["Mã mực", "W1112A", ""]], "note": "x"}, photo),
            ("MUC", {}, None)):
        out = render(Design(template=template, layout=layout, photo1=ph, **base))
        assert out.size == (1080, 1080)
        assert out.getpixel((2, 1077)) == (16, 42, 76)   # chân trang chung với mẫu Thông số
    big = render(Design(template="MUC", layout={"rows": [["Số trang", "", ""]]}, photo1=photo, **base))
    assert big.size == (1080, 1080)


def test_khong_dung_loi_so_sanh_tuyet_doi():
    product_sets.check_claims("In nhanh, gọn", "Phù hợp văn phòng nhỏ")
    for bad in ("Máy rẻ nhất phân khúc", "Mực tiết kiệm nhất", "Thương hiệu số 1", "Tốt nhất hiện nay"):
        with pytest.raises(BusinessError) as e:
            product_sets.check_claims(bad)
        assert e.value.code == "SUPERLATIVE"


def test_nhap_noi_dung_anh_02_04_05(browser, db, owner, noi_bo):
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert set(product_sets.set_projects(db, sheet)) == {"01", "02", "03"}   # 04, 05 chưa đủ tư liệu thật
    rows = {r["slot"]: r for r in product_sets.overview(db, sheet)}
    assert rows["05"]["project"] is None

    # Gợi ý chữ ảnh 04 từ thông số đã xác nhận (chưa lưu)
    product_sets.save_sheet(db, owner, sheet.id, {
        "label": ["Kết nối", "In hai mặt", "Số trang khuyên dùng"], "value": ["USB 2.0 • Wi-Fi", "Không", "100–1.500 trang/tháng"],
        "source": ["Hãng"] * 3, "ok": ["0", "1", "2"]})
    hint = product_sets.suggest_choose(sheet)
    assert "Kết nối USB 2.0 • Wi-Fi" in hint["features"] and "Không in hai mặt tự động" in hint["notes"]
    assert hint["fit"] == ["Nhu cầu in khoảng 100–1.500 trang/tháng"]
    p04 = product_sets.set_projects(db, sheet)["04"]   # có thông số đã xác nhận: tự giao Codex soạn ảnh 04
    assert p04.ai_task == "CHON_MUA" and p04.ai_status == "QUEUED" and product_sets.latest_image(p04) is None

    with pytest.raises(BusinessError) as e:
        product_sets.save_slot(db, owner, sheet.id, "04", {"fit": "Rẻ nhất thị trường", "features": "", "notes": ""})
    assert e.value.code == "SUPERLATIVE"
    db.rollback()
    product_sets.save_slot(db, owner, sheet.id, "04", {"fit": "Văn phòng nhỏ\n\nGia đình", "features": "Kết nối Wi-Fi",
                                                       "notes": "Không in hai mặt tự động"})
    p04 = product_sets.set_projects(db, sheet)["04"]
    assert p04.template == "CHON_MUA" and p04.layout["fit"] == ["Văn phòng nhỏ", "Gia đình"]
    assert product_sets.latest_image(p04) is not None

    # Ô mặt sau đã bỏ: không nhập nội dung ảnh 02 được nữa
    with pytest.raises(BusinessError):
        product_sets.save_slot(db, owner, sheet.id, "02", {"point_x": ["25"], "point_y": ["50"],
                                                           "point_label": ["Cổng USB 2.0"]}, photo=_png())
    db.rollback()

    # Ảnh 05: ảnh hộp mực + tên mực; ô trống giữ trống
    product_sets.save_slot(db, owner, sheet.id, "05", {"oem": "HP 110A (W1112A)", "compat": "", "note": "",
                                                       "row_label": ["Mã mực", ""], "row_oem": ["W1112A", "x"],
                                                       "row_compat": ["", ""]}, photo=_png((900, 900), (20, 20, 20)))
    p05 = product_sets.set_projects(db, sheet)["05"]
    assert p05.template == "MUC" and p05.layout["oem"] == "HP 110A (W1112A)" and p05.layout["rows"] == []

    browser.login("tuan")
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert 'id="bo-pick"' not in page and "W1112A" in page and "Văn phòng nhỏ" in page
    r = browser.submit(f"/xuong-anh/bo/{sheet.id}/noi-dung/04", {"fit": "Tốt nhất", "features": "", "notes": ""},
                       page=f"/xuong-anh/bo/{sheet.id}")
    assert r.status_code == 400 and "so sánh tuyệt đối" in r.text
    r = browser.submit(f"/xuong-anh/bo/{sheet.id}/noi-dung/05", {"oem": "HP 110A", "compat": "Mực 110A có chip",
                                                                 "row_label": "Mã mực", "row_oem": "W1112A",
                                                                 "row_compat": "110A"},
                       page=f"/xuong-anh/bo/{sheet.id}", files={"photo": ("muc.png", _png(), "image/png")})
    assert r.status_code == 303

    # Duyệt cả bộ rồi tải: đủ 5 ảnh PNG + WebP
    browser.submit(f"/xuong-anh/bo/{sheet.id}/thong-so", {"label": ["Kết nối"], "value": ["USB 2.0 • Wi-Fi"],
                                                         "source": ["Hãng"], "ok": ["0"], "cta": "TU_VAN",
                                                         "file_slug": "hp-laser-108w"}, page=f"/xuong-anh/bo/{sheet.id}")
    browser.submit(f"/xuong-anh/bo/{sheet.id}/duyet", {}, page=f"/xuong-anh/bo/{sheet.id}")
    r = browser.get(f"/xuong-anh/bo/{sheet.id}/tai")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert sum(n.startswith("png/") for n in names) == 5 and "webp/hp-laser-108w-05-muc-tuong-thich.webp" in names

    # Đã duyệt: sửa nội dung thì lưu được nhưng báo phải đưa phiếu về đang làm
    db.expire_all()
    with pytest.raises(BusinessError) as e:
        product_sets.save_slot(db, owner, sheet.id, "04", {"fit": "Gia đình", "features": "", "notes": ""})
    assert e.value.code == "LOCKED"


def _woo(state):
    """Web giả có WooCommerce REST: ảnh sản phẩm, tải ảnh lên thư viện."""
    import httpx

    from tests.test_thong_so import PRODUCT

    def handler(req: httpx.Request):
        path = req.url.path
        if path == "/wp-json/wc/store/v1/products":
            return httpx.Response(200, json=[PRODUCT])
        if path.endswith(".jpg"):
            from tests.test_anh import _jpeg
            return httpx.Response(200, content=_jpeg(size=(1000, 1000)))
        if path == "/wp-json/wp/v2/media":
            state["uploads"].append((req.headers["content-type"], req.headers["content-disposition"]))
            mid = 500 + len(state["uploads"])
            return httpx.Response(201, json={"id": mid, "source_url": f"https://thanhduc.vn/up/{mid}.webp"})
        if path.startswith("/wp-json/wp/v2/media/"):
            return httpx.Response(200, json={})
        if path == "/wp-json/wc/v3/products/21":
            if req.method == "PUT":
                state["images"] = [im["id"] for im in json.loads(req.content)["images"]]
            return httpx.Response(200, json={"id": 21, "images": [{"id": i} for i in state["images"]]})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def _approved_set(db, owner, client, http):
    from app import studio as st
    pr = studio.products(db, owner, client.id, "108w", http=http)[0]
    sheet = product_sets.create_set(db, owner, client.id, pr, http=http)
    product_sets.save_sheet(db, owner, sheet.id, {"label": ["Kết nối"], "value": ["USB 2.0 • Wi-Fi"],
                                                  "source": ["Hãng"], "ok": ["0"]})
    product_sets.save_slot(db, owner, sheet.id, "04", {"fit": "Văn phòng nhỏ", "features": "", "notes": ""})
    ids = [r["project"].id for r in product_sets.overview(db, sheet) if r["project"]]
    assert st.batch_action(db, owner, "approve_publish", ids)[0] == 4
    return sheet


def test_dua_bo_anh_len_web_va_hoan_tac(db, owner, noi_bo, make_user):
    state = {"images": [11, 12, 13], "uploads": []}
    http = _woo(state)
    sheet = _approved_set(db, owner, noi_bo, http)
    product_sets.publish(db, owner, sheet.id, http=http)
    assert state["images"] == [501, 502, 503, 504, 11, 12, 13]     # 01, 02, 03, 04 rồi ảnh cũ
    assert all(ct == "image/webp" for ct, _ in state["uploads"])
    assert 'filename="hp-laser-108w-01-san-pham.webp"' in state["uploads"][0][1]
    assert product_sets.progress(db, sheet)["on_web"]
    with pytest.raises(BusinessError) as e:
        product_sets.publish(db, owner, sheet.id, http=http)
    assert e.value.code == "ALREADY"
    product_sets.undo_publish(db, owner, sheet.id, http=http)
    assert state["images"] == [11, 12, 13] and not product_sets.web_state(sheet)

    product_sets.publish(db, owner, sheet.id, drop_old=True, http=http)   # gỡ ảnh cũ khỏi album
    assert state["images"] == [505, 506, 507, 508]
    state["images"] = [999] + state["images"]                              # ai đó sửa trên web
    with pytest.raises(BusinessError) as e:
        product_sets.undo_publish(db, owner, sheet.id, http=http)
    assert e.value.code == "WEB_CHANGED"

    editor = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError) as e:
        product_sets.undo_publish(db, editor, sheet.id, http=http)
    assert e.value.status in (403, 404)


def test_lam_nhieu_san_pham_va_tai_zalo(browser, db, owner, noi_bo):
    state = {"images": [11], "uploads": []}
    http = _woo(state)
    pr = studio.products(db, owner, noi_bo.id, "108w", http=http)[0]
    other = {**pr, "id": "22", "name": "Máy in Canon LBP 2900"}
    with pytest.raises(BusinessError):
        product_sets.create_many(db, owner, noi_bo.id, [])
    done, skipped = product_sets.create_many(db, owner, noi_bo.id, [pr, other, {"id": "", "name": ""}], http=http)
    assert done == 2 and len(skipped) == 1
    titles = {s.title: s for s in product_sets.sheets(db, owner, noi_bo.id)}
    assert set(titles) == {"Máy in HP Laser 108w", "Máy in Canon LBP 2900"}
    assert titles["Máy in Canon LBP 2900"].file_slug == "canon-lbp-2900"

    sheet = titles["Máy in HP Laser 108w"]
    browser.login("tuan")
    assert browser.get(f"/xuong-anh/bo/{sheet.id}/tai-zalo").status_code == 403
    page = browser.get(f"/xuong-anh/bo?khach={noi_bo.id}").text
    assert "0 / 2" in page    # 2 ảnh đã ghép (01, 02), chưa duyệt
    from app import studio as st
    product_sets.save_sheet(db, owner, sheet.id, {"label": ["Kết nối"], "value": ["USB 2.0"], "source": ["Hãng"],
                                                  "ok": ["0"]})
    ids = [r["project"].id for r in product_sets.overview(db, sheet) if r["project"]]
    st.batch_action(db, owner, "approve_publish", ids)
    r = browser.get(f"/xuong-anh/bo/{sheet.id}/tai-zalo")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.namelist() == ["hp-laser-108w-01-san-pham.jpg", "hp-laser-108w-02-gioi-thieu.jpg",
                            "hp-laser-108w-03-thong-so.jpg"]
    assert Image.open(io.BytesIO(z.read("hp-laser-108w-01-san-pham.jpg"))).format == "JPEG"
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "Đưa bộ ảnh lên trang sản phẩm" in page and "Tải bộ gửi Zalo" in page


def test_codex_soan_anh_04_va_khoa_mau_theo_o(db, owner, noi_bo):
    from app import studio_auto
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    # Phiếu ảnh 01 lỡ bị đổi sang mẫu Thông số: lưu hồ sơ thì về lại đúng mẫu Ảnh sản phẩm
    p01 = product_sets.set_projects(db, sheet)["01"]
    p01.template = "THONG_SO"
    db.commit()
    product_sets.save_sheet(db, owner, sheet.id, {
        "label": ["Kết nối", "In hai mặt"], "value": ["USB 2.0 • Wi-Fi • Wi-Fi Direct", "Thủ công"],
        "source": ["Hãng", "Hãng"], "ok": ["0", "1"]})
    db.expire_all()
    p01 = db.get(MediaProject, p01.id)
    assert p01.template == "ANH_SP" and product_sets.latest_image(p01) is not None
    studio.update_project(db, owner, p01.id, {"template": "THONG_SO", "headline": p01.headline})
    assert p01.template == "ANH_SP"
    with pytest.raises(BusinessError):
        studio.set_purpose(db, owner, p01.id, "BANNER")
    db.rollback()

    # Ảnh 04: Codex trên Z2 nhận việc, lệnh chỉ có thông số đã xác nhận
    p04 = product_sets.set_projects(db, sheet)["04"]
    assert studio_auto.take(db, "claude") == []
    jobs = studio_auto.take(db, "codex")
    assert [j["id"] for j in jobs] == [p04.id] and jobs[0]["loai"] == "CHON_MUA"
    assert "Wi-Fi Direct" in jobs[0]["lenh"] and "rẻ nhất" in jobs[0]["lenh"]

    # Trả lời có so sánh tuyệt đối: không nhận, báo lỗi trên phiếu
    with pytest.raises(BusinessError):
        studio_auto.submit(db, p04.id, json.dumps({"phu_hop": ["Máy rẻ nhất cho gia đình"]}))
    db.expire_all()
    p04 = db.get(MediaProject, p04.id)
    assert p04.ai_status == "FAILED" and product_sets.latest_image(p04) is None

    # Nhờ soạn lại, lần này đạt: chữ vào hồ sơ, ghép ảnh 04, phiếu vẫn chờ người duyệt
    product_sets.ask_choose(db, owner, sheet.id)
    assert studio_auto.take(db, "codex")[0]["id"] == p04.id
    studio_auto.submit(db, p04.id, json.dumps({"phu_hop": ["Văn phòng nhỏ", "Gia đình"],
                                               "dac_diem": ["In từ điện thoại qua Wi-Fi Direct"],
                                               "luu_y": ["In hai mặt bằng tay"]}, ensure_ascii=False))
    db.expire_all()
    p04 = db.get(MediaProject, p04.id)
    sheet = product_sets.get_sheet(db, owner, sheet.id)
    assert product_sets.section(sheet, "04")["fit"] == ["Văn phòng nhỏ", "Gia đình"]
    assert p04.layout["notes"] == ["In hai mặt bằng tay"] and p04.status == "DRAFT" and not p04.ai_task
    assert product_sets.latest_image(p04) is not None


def test_anh_03_da_duyet_khi_chua_co_thong_so_thi_lam_lai(db, owner, noi_bo):
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    p03 = product_sets.set_projects(db, sheet)["03"]
    # Chưa tick thông số: không cho ghép ảnh 03 trống ô từ phiếu lẻ
    with pytest.raises(BusinessError) as e:
        studio.render_preview(db, p03, "x")
    assert e.value.code == "NO_SPECS"
    db.rollback()
    # Giả lập ảnh 03 cũ đã duyệt lúc chưa có thông số
    p03.status = "DONE"
    db.commit()
    product_sets.save_sheet(db, owner, sheet.id, {
        "label": ["Tốc độ in", "Kết nối"], "value": ["20 trang/phút", "USB 2.0 • Wi-Fi"], "source": ["Hãng"] * 2,
        "ok": ["0", "1"], "subline": "Máy in laser đen trắng • USB & Wi-Fi",
        "tag": "Gọn cho bàn làm việc. Linh hoạt kết nối."})
    row = {r["slot"]: r for r in product_sets.overview(db, sheet)}["03"]
    assert row["stale"] and "Làm lại" in row["note"]
    with pytest.raises(BusinessError):
        product_sets.save_sheet(db, owner, sheet.id, {"label": ["A"], "value": ["B"], "source": ["Hãng"], "ok": ["0"],
                                                      "tag": "Máy in tốt nhất"})
    db.rollback()
    product_sets.redo_slot(db, owner, sheet.id, "03")
    new03 = product_sets.set_projects(db, sheet)["03"]
    assert new03.id != p03.id and new03.specs == [["20 trang/phút", "Tốc độ in"], ["USB 2.0 • Wi-Fi", "Kết nối"]]
    assert new03.tag.startswith("Gọn cho") and new03.subline.startswith("Máy in laser")
    assert product_sets.latest_image(new03) is not None
    assert not {r["slot"]: r for r in product_sets.overview(db, sheet)}["03"]["stale"]


def test_anh_goc_rieng_cho_tung_o_va_anh_album_tren_web(db, owner, noi_bo):
    from app.models import MediaAsset
    pr = _product(db, owner, noi_bo)
    base = pr["image"].rsplit("/", 1)[0]
    pr["gallery"] = f"{base}/hp108w-2.jpg\n{base}/hp108w-3.jpg\nhttp://khong-an-toan/x.jpg"
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert len(sheet.extra["web_photos"]) == 2   # chỉ link https
    album = [a for a in db.query(MediaAsset).filter(MediaAsset.client_id == noi_bo.id).all()
             if "album" in (a.description or "")]
    assert len(album) == 2
    # Ảnh 03 chọn ảnh album riêng ở phiếu lẻ: lưu hồ sơ không đặt lại; ảnh 01 vẫn là ảnh đại diện
    p03 = product_sets.set_projects(db, sheet)["03"]
    studio.update_project(db, owner, p03.id, {"headline": p03.headline, "photo1_asset": str(album[0].id)})
    product_sets.save_sheet(db, owner, sheet.id, {"label": ["Kết nối"], "value": ["USB 2.0 • Wi-Fi"],
                                                  "source": ["Hãng"], "ok": ["0"]})
    db.expire_all()
    p = product_sets.set_projects(db, product_sets.get_sheet(db, owner, sheet.id))
    assert p["03"].photo1 == album[0].file and p["01"].photo1 == sheet.photo and p["02"].photo1 == sheet.photo
    # Tạo lại bộ không tải album lần nữa
    product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    assert len([a for a in db.query(MediaAsset).all() if "album" in (a.description or "")]) == 2


def test_anh_05_gon_chi_anh_va_ten_muc(db, owner, noi_bo):
    pr = _product(db, owner, noi_bo)
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_shop())
    with pytest.raises(BusinessError) as e:   # chưa có ảnh hộp mực: lưu nhưng báo rõ
        product_sets.save_slot(db, owner, sheet.id, "05", {"oem": "HP 110A (W1112A)", "note": ""})
    assert e.value.code == "NOT_READY"
    product_sets.save_slot(db, owner, sheet.id, "05", {"oem": "HP 110A (W1112A)", "note": "Dùng cho HP Laser 108w",
                                                       "compat": "bỏ qua", "row_label": ["x"], "row_oem": ["y"],
                                                       "row_compat": ["z"]}, photo=_png((900, 900), (20, 20, 20)))
    p05 = product_sets.set_projects(db, sheet)["05"]
    assert p05.layout["oem"] == "HP 110A (W1112A)" and p05.layout["compat"] == "" and p05.layout["rows"] == []
    assert product_sets.latest_image(p05) is not None


def test_dua_len_web_khong_can_du_bo(db, owner, noi_bo):
    from app import studio as st
    state = {"images": [11, 12], "uploads": []}
    http = _woo(state)
    pr = studio.products(db, owner, noi_bo.id, "108w", http=http)[0]
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=http)
    with pytest.raises(BusinessError) as e:   # chưa duyệt ảnh nào: không đưa
        product_sets.publish(db, owner, sheet.id, http=http)
    assert e.value.code == "NOT_APPROVED"
    db.rollback()
    p01 = product_sets.set_projects(db, sheet)["01"]
    assert st.batch_action(db, owner, "approve_publish", [p01.id])[0] == 1
    product_sets.publish(db, owner, sheet.id, http=http)   # chỉ ảnh 01 đã duyệt, 02/03 chưa duyệt không đưa
    assert state["images"] == [501, 11, 12] and len(state["uploads"]) == 1
    assert 'filename="hp-laser-108w-01-san-pham.webp"' in state["uploads"][0][1]
