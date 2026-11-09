"""Mẫu "Thông số sản phẩm": ô thông số có icon, khẩu hiệu dải màu chính, chân trang web + hotline + nút liên hệ."""
import httpx
import pytest
from PIL import Image

from app import content, images, studio
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.image_render import Design, render
from app.image_specs import (footer_note_of, html_lines, maker_of, parse_specs, pick_icon, specs_from_product,
                             specs_text, website_of)
from tests.test_anh import _jpeg

SPECS = [["20 trang/phút", "Tốc độ in A4"], ["1.200 × 1.200 dpi", "Độ phân giải"], ["64 MB", "Bộ nhớ"],
         ["USB • Wi-Fi", "Kết nối"], ["In hai mặt", "Thủ công"], ["150 tờ vào • 100 tờ ra", "Khay giấy"],
         ["100–1.500 trang/tháng", "Khối lượng in khuyến nghị"], ["331 × 215 × 178 mm", "Kích thước máy"]]

PRODUCT = {"id": 21, "name": "Máy in HP Laser 108w", "permalink": "https://thanhduc.vn/sp/hp-108w",
           "short_description": "<ul><li>Tốc độ in: 20 trang/phút</li><li>Độ phân giải: 1200 x 1200 dpi</li></ul>",
           "description": "<table><tr><td>Bộ nhớ</td><td>64 MB</td></tr><tr><td>Kết nối</td><td>USB, Wi-Fi</td></tr>"
                          "</table>",
           "attributes": [{"name": "Khổ giấy", "terms": [{"name": "A4"}, {"name": "A5"}]}],
           "images": [{"src": "https://thanhduc.vn/wp-content/uploads/hp108w.jpg"}]}


def test_doc_thong_so_tu_o_nhap_va_tu_web():
    assert parse_specs("20 trang/phút | Tốc độ in A4\n\n  64 MB |Bộ nhớ \nIn hai mặt") == [
        ["20 trang/phút", "Tốc độ in A4"], ["64 MB", "Bộ nhớ"], ["In hai mặt", ""]]
    assert len(parse_specs("\n".join(f"{i} | x" for i in range(12)))) == 8
    assert specs_text([["64 MB", "Bộ nhớ"], ["In hai mặt", ""]]) == "64 MB | Bộ nhớ\nIn hai mặt"
    text = html_lines(PRODUCT["short_description"] + PRODUCT["description"])
    got = specs_from_product(PRODUCT["attributes"], text)
    assert got[0] == ["A4, A5", "Khổ giấy"]
    assert ["20 trang/phút", "Tốc độ in"] in got and ["64 MB", "Bộ nhớ"] in got and ["USB, Wi-Fi", "Kết nối"] in got


def test_icon_hang_web_tu_nhan():
    assert pick_icon("20 trang/phút", "Tốc độ in A4") == "gauge"
    assert pick_icon("1.200 × 1.200 dpi", "Độ phân giải") == "grid-dots"
    assert pick_icon("64 MB", "Bộ nhớ") == "cpu"
    assert pick_icon("USB • Wi-Fi", "Kết nối") == "wifi"
    assert pick_icon("150 tờ vào", "Khay giấy") == "stack-2"
    assert pick_icon("331 × 215 × 178 mm", "Kích thước máy") == "box"
    assert pick_icon("Có", "Gì đó lạ") == "settings"
    assert maker_of("Máy in HP Laser 108w") == "HP" and maker_of("Máy in Fuji Xerox P225") == "Fuji Xerox"
    assert maker_of("Máy in chính hãng") == ""          # "chính hãng" không phải hãng nào
    assert website_of("https://www.thanhduc.vn/") == "thanhduc.vn"
    assert footer_note_of("Máy tính\nMáy in\nMực in\nSửa chữa máy in tận nơi") == "MÁY TÍNH • MÁY IN • MỰC IN"


@pytest.mark.parametrize("size", [(1080, 1080), (1080, 1350), (1080, 1920), (1200, 630), (1920, 600), (1640, 624)])
@pytest.mark.parametrize("n", [0, 3, 8])
def test_ghep_moi_co(size, n):
    w, h = size
    d = Design(template="THONG_SO", width=w, height=h, headline="HP Laser 108w", subline="Máy in laser đen trắng",
               tag="Gọn cho bàn làm việc. Linh hoạt kết nối.", phone="0888 304 668", brand_name="Thành Đức",
               colors=["#E31B23", "#102A4C"], photo1=Image.new("RGB", (800, 600), (90, 90, 95)),
               specs=SPECS[:n], maker="HP", website="thanhduc.vn", footer_note="MÁY TÍNH • MÁY IN")
    out = render(d)
    assert out.size == (w, h)
    assert out.getpixel((2, h - 3)) == (16, 42, 76)  # chân trang xanh đậm (màu 2)


def test_chu_dai_khong_loi():
    d = Design(template="THONG_SO", width=1080, height=1080, headline="Máy in đa chức năng " * 6, subline="x " * 80,
               tag="Khẩu hiệu rất dài " * 5, phone="", brand_name="Tiệm A", colors=[],
               specs=[["Giá trị rất dài " * 5, "Nhãn rất dài " * 5]] * 8)
    assert render(d).size == (1080, 1080)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def noi_bo(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", phone="0888.304.668", status="ACTIVE",
                                             package="NOI_BO", website="https://thanhduc.vn"))
    save_brand(db, owner, c.id, {"colors": "#E31B23\n#102A4C", "forbidden": "Không ghi giá",
                                 "services": "Máy tính\nMáy in\nMực in"})
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _shop():
    def handler(req: httpx.Request):
        if req.url.path == "/wp-json/wc/store/v1/products":
            return httpx.Response(200, json=[PRODUCT])
        if req.url.path.endswith(".jpg"):
            return httpx.Response(200, content=_jpeg(size=(1000, 1000)))
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_phieu_thong_so_tu_san_pham_tren_web(browser, db, owner, noi_bo):
    rows = studio.products(db, owner, noi_bo.id, "108w", http=_shop())
    assert "20 trang/phút | Tốc độ in" in rows[0]["specs"]
    p = studio.create_from_products(db, owner, noi_bo.id, rows, "FACEBOOK", http=_shop(), auto=False)[0]
    assert ["64 MB", "Bộ nhớ"] in p.specs
    form = {"template": "THONG_SO", "sizes": ["VUONG", "NGANG"], "headline": "HP Laser 108w",
            "subline": "Máy in laser đen trắng", "tag": "Gọn cho bàn làm việc.", "show_phone": "1",
            "specs": "20 trang/phút | Tốc độ in A4\n64 MB | Bộ nhớ", "maker": ""}
    p = studio.update_project(db, owner, p.id, form)
    assert p.specs == [["20 trang/phút", "Tốc độ in A4"], ["64 MB", "Bộ nhớ"]]
    made = studio.preview(db, owner, p.id)
    assert {a.size for a in studio.previews(made)} == {"VUONG", "NGANG"}
    d = images._design(p, "THONG_SO", "VUONG", p.headline, p.subline, p.tag, True, p.photo1, "")
    assert d.maker == "HP" and d.website == "thanhduc.vn" and d.footer_note == "MÁY TÍNH • MÁY IN • MỰC IN"
    with pytest.raises(BusinessError) as e:  # khách không cho ghi giá: chặn cả trong ô thông số
        studio.update_project(db, owner, p.id, form | {"specs": "Giá 2.990.000đ | Ưu đãi"})
    assert e.value.code == "PRICE_IN_IMAGE"

    browser.login("tuan")
    page = browser.get(f"/xuong-anh/{p.id}").text
    assert 'name="specs"' in page and "20 trang/phút | Tốc độ in A4" in page and "tự nhận từ tên: HP" in page
    r = browser.submit(f"/xuong-anh/{p.id}/luu", {"template": "THONG_SO", "sizes": "VUONG", "headline": "HP Laser 108w",
                                                  "tag": "Gọn", "specs": "64 MB | Bộ nhớ", "maker": "HP",
                                                  "action": "preview"}, page=f"/xuong-anh/{p.id}")
    assert r.status_code == 303
    db.expire_all()
    assert studio.get_project(db, owner, p.id).specs == [["64 MB", "Bộ nhớ"]]


def test_may_trang_nen_trang_khong_bi_thung():
    """Máy in trắng chụp nền trắng: mặt máy trắng không được coi là nền (thủng lỗ làm ảnh bị lóa)."""
    from PIL import ImageDraw

    from app import cutout
    im = Image.new("RGB", (450, 450), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((80, 120, 370, 380), fill=(250, 250, 250), outline=(60, 60, 60), width=4)
    d.rectangle((100, 140, 350, 180), fill=(40, 40, 40))
    out = cutout.cut(im)
    assert out.getpixel((out.width // 2, out.height // 2 + 60))[3] == 255


def test_lay_anh_goc_thay_anh_thu_nho():
    from app.web_publish import WordPress, full_size_url
    assert full_size_url("https://thanhduc.vn/wp-content/uploads/2024/05/hp-450x450.jpg") == \
        "https://thanhduc.vn/wp-content/uploads/2024/05/hp.jpg"
    assert full_size_url("https://thanhduc.vn/a-450x450.jpg") == "https://thanhduc.vn/a-450x450.jpg"
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.path)
        return httpx.Response(200, content=b"goc") if req.url.path.endswith("/hp.jpg") else httpx.Response(404)
    wp = WordPress("https://thanhduc.vn", "admin", "x", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wp.fetch_image("https://thanhduc.vn/wp-content/uploads/hp-450x450.jpg") == b"goc"
    assert seen == ["/wp-content/uploads/hp.jpg"]


def test_logo_ngang_tach_bieu_tuong_va_logo_hang(db, owner, noi_bo):
    """Logo JPG nền trắng → nền trong suốt; tách biểu tượng (logo ngang hoặc đứng); logo hãng in cạnh tên máy."""
    import io

    from PIL import ImageDraw

    from app.clients import save_brand
    from app.image_specs import logo_icon

    def logo(wide: bool) -> bytes:
        im = Image.new("RGB", (900, 400) if wide else (400, 500), (255, 255, 255))
        d = ImageDraw.Draw(im)
        d.ellipse((20, 20, 360, 360) if wide else (40, 20, 360, 300), fill=(220, 30, 30))
        d.rectangle((420, 150, 860, 230) if wide else (40, 360, 360, 420), fill=(200, 20, 20))
        buf = io.BytesIO()
        im.save(buf, "JPEG")
        return buf.getvalue()

    for wide in (True, False):
        b = images.save_logo(db, owner, noi_bo.id, logo(wide))
        lg = Image.open(images.path_of(b.logo_file))
        assert lg.mode == "RGBA" and lg.getpixel((lg.width - 1, 0))[3] < 40 or lg.getpixel((0, lg.height - 1))[3] < 40
        icon = logo_icon(lg)
        assert icon is not None and abs(icon.width - icon.height) < icon.width * 0.25  # chỉ còn hình tròn
    save_brand(db, owner, noi_bo.id, {"colors": "#E31B23\n#102A4C", "short_name": "Thành Đức",
                                      "tagline": "Máy tính - Máy in - Mực in"})
    images.save_maker_logo(db, owner, noi_bo.id, "hp", logo(True))
    db.expire_all()
    brand = noi_bo.brand
    assert brand.short_name == "Thành Đức" and list(brand.maker_logos) == ["HP"]

    class P:  # phiếu tối giản cho _design
        client = noi_bo
        specs = [["64 MB", "Bộ nhớ"]]
        maker = ""
    d = images._design(P(), "THONG_SO", "VUONG", "Máy in HP Laser 108w", "", "", True, "", "")
    assert d.maker == "HP" and d.maker_logo is not None and d.footer_note == "MÁY TÍNH - MÁY IN - MỰC IN"
    assert render(d).size == (1080, 1080)


def test_trang_ho_so_co_logo_hang(browser, db, owner, noi_bo):
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/thuong-hieu").text
    assert 'name="short_name"' in page and 'name="tagline"' in page and "Tải logo hãng" in page
    r = browser.submit(f"/khach-hang/{noi_bo.id}/logo-hang", {"maker": "Canon"},
                       page=f"/khach-hang/{noi_bo.id}/thuong-hieu",
                       files={"logo": ("canon.png", _jpeg(size=(400, 200)), "image/jpeg")})
    assert r.status_code == 303
    assert browser.get(f"/khach-hang/{noi_bo.id}/logo-hang/Canon").status_code == 200


def test_anh_nen_trang_giu_nguyen_khong_tach(db, owner, noi_bo):
    """Máy in trắng chụp nền trắng: mẫu nền sáng giữ nguyên ảnh gốc (không tách, khỏi bị khoét thân máy);
    mẫu nền AI vẫn tách nền."""
    from PIL import ImageDraw
    im = Image.new("RGB", (900, 900), (255, 255, 255))
    ImageDraw.Draw(im).rectangle((200, 200, 700, 700), fill=(245, 245, 245), outline=(40, 40, 40), width=6)
    import io
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    rel = images.save_photo(noi_bo.id, buf.getvalue(), "ảnh")
    assert images.keep_original("THONG_SO", rel) and images.keep_original("CHI_LOGO", rel)
    assert not images.keep_original("SP_NEN", rel)

    class P:
        client = noi_bo
        specs = [["64 MB", "Bộ nhớ"]]
        maker = ""
    d = images._design(P(), "THONG_SO", "VUONG", "HP M42625dn", "", "", True, rel, "")
    assert d.cutout is None and d.photo1 is not None and render(d).size == (1080, 1080)


def test_ten_ngan_tu_ten_thuong_hieu():
    from app.image_specs import short_brand
    assert short_brand("Tin Học Thành Đức") == "Thành Đức"
    assert short_brand("Công ty TNHH Thương mại Dịch vụ Tin Học Thành Đức") == "Thành Đức"
    assert short_brand("Tiệm A") == "Tiệm A"


def test_lam_gon_thong_so():
    from app.image_specs import tidy_specs
    out = tidy_specs([["Máy in HP LaserJet MFP M42625n (8AF51A)", "Model"], ["60 đến 128 g/m²", "Khay ADF"],
                      ["Khay 1: 100 tờ, Khay 2: 250 tờ", "Khay giấy"], ["512 MB", "Bộ nhớ ram"]],
                     "Máy in a3 HP MFP M42625dn", "HP")
    assert out[0] == ["LaserJet MFP M42625dn", "Model"]        # mã máy khớp tiêu đề, bỏ "Máy in HP" và mã kho
    assert out[1] == ["60–128 g/m²", "Định lượng giấy ADF"]
    assert out[2] == ["Khay 1: 100 tờ\nKhay 2: 250 tờ", "Sức chứa giấy"]
    assert out[3] == ["512 MB", "Bộ nhớ ram"]
