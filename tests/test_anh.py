import io
import json

import httpx
import pytest
from PIL import Image, ImageDraw

from app import content, images
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.image_render import Design, fit, render, text_on
from app.models import ContentImage, ContentItem
from tests.test_noi_dung import AI_RESULT


def _jpeg(color=(90, 90, 100), size=(1200, 900)) -> bytes:
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).rectangle((300, 200, 900, 700), fill=(240, 240, 240))
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


def _png_logo() -> bytes:
    im = Image.new("RGBA", (400, 140), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, 399, 139), 30, fill=(200, 30, 40, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", phone="0888.304.668", status="ACTIVE",
                                             package="SEO_DIA_PHUONG"))
    save_brand(db, owner, c.id, {"colors": "#0B5CAD\n#F5A524", "forbidden": "Không ghi giá\nKhông hứa số phút"})
    return c


@pytest.mark.parametrize("template", list(images.TEMPLATES))
@pytest.mark.parametrize("size", list(images.SIZES))
def test_moi_mau_moi_co_ra_dung_kich_thuoc(template, size):
    _, w, h = images.SIZES[size]
    photo = Image.open(io.BytesIO(_jpeg()))
    out = render(Design(template=template, width=w, height=h, headline="Máy in Brother kẹt giấy, in nhòe mực " * 3,
                        subline="Thợ có mặt trong ngày", tag="Mẹo hay", phone="0888.304.668", brand_name="Tiệm A",
                        colors=["#0B5CAD"], photo1=photo, photo2=photo))
    assert out.size == (w, h) and out.mode == "RGB"


def test_chu_dai_tu_thu_nho_va_cat_bot():
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    short = fit(draw, "Nạp mực", "Bold", 800, 300, 80, 30)
    assert short.font.size == 80 and short.lines == ["Nạp mực"]
    long = fit(draw, "chữ rất dài " * 80, "Bold", 800, 200, 80, 30)
    assert long.font.size == 30 and long.height <= 200 and long.lines[-1].endswith("…")
    assert text_on((255, 230, 0)) != text_on((11, 92, 173))  # nền vàng chữ đen, nền xanh đậm chữ trắng


def test_tao_anh_gan_bai_va_bai_ve_nhap(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Sửa máy in kẹt giấy", "FACEBOOK")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    content.team_approve(db, owner, item.id)
    made = images.create_images(db, owner, item.id, "SAN_PHAM", ["VUONG", "DOC"], "Máy in kẹt giấy",
                                photo1=_jpeg())
    assert [m.size for m in made] == ["VUONG", "DOC"] and made[0].photo1 == made[1].photo1
    item = db.get(ContentItem, item.id)
    assert item.status == "DRAFT"  # nhóm đã duyệt bản cũ, ảnh mới thì duyệt lại
    with Image.open(images.path_of(made[1].file)) as im:
        assert im.size == (1080, 1350)
    # Mẫu đã bỏ (Trước và sau, Ưu đãi, Chỉ logo, Nền AI) không chọn được nữa.
    with pytest.raises(BusinessError) as e:
        images.create_images(db, owner, item.id, "TRUOC_SAU", ["VUONG"], "X", photo1=_jpeg(), photo2=_jpeg())
    assert e.value.code == "BAD_TEMPLATE"
    # Đổi chữ, dùng lại ảnh chụp cũ.
    again = images.create_images(db, owner, item.id, "SAN_PHAM", ["NGANG"], "Đổi chữ", reuse_from=made[0].id)
    assert again[0].photo1 == made[0].photo1
    # Xóa một cỡ thì ảnh gốc vẫn còn vì cỡ khác đang dùng.
    images.delete_image(db, owner, made[0].id)
    assert not images.path_of(made[0].file).exists() and images.path_of(made[0].photo1).exists()


def test_chu_tren_anh_khong_duoc_ghi_gia(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Ưu đãi", "FACEBOOK")
    for text in ("Nạp mực chỉ 99.000đ", "Có mặt sau 30 phút"):
        with pytest.raises(BusinessError):
            images.create_images(db, owner, item.id, "MEO", ["VUONG"], text)
    assert not db.get(ContentItem, item.id).images


def test_file_khong_phai_anh_bi_tu_choi(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Sản phẩm", "FACEBOOK")
    with pytest.raises(BusinessError) as e:
        images.create_images(db, owner, item.id, "SAN_PHAM", ["VUONG"], "Máy in", photo1=b"<html>khong phai anh")
    assert e.value.code == "NOT_IMAGE"


def test_anh_khoa_khi_cho_khach_va_tai_ve_chi_khi_da_duyet(browser, db, owner, khach, make_user):
    item = content.create_item(db, owner, khach.id, "Mẹo xử lý kẹt giấy", "FACEBOOK")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    browser.login("tuan")
    page = f"/bai/{item.id}"
    r = browser.post(f"/bai/{item.id}/anh", follow_redirects=False,
                     data={"template": "MEO", "sizes": ["VUONG"], "headline": "5 cách xử lý kẹt giấy",
                           "tag": "Mẹo hay", "show_phone": "1", "csrf": browser.csrf(page)},
                     files={"photo1": ("a.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 303, r.text
    img = db.query(ContentImage).one()
    assert browser.get(f"/anh/{img.id}").headers["content-type"] == "image/jpeg"
    assert browser.get(f"/anh/{img.id}/tai").status_code == 403  # chưa duyệt
    # Ghi giá trên ảnh: báo lỗi ngay trên trang bài.
    r = browser.post(f"/bai/{item.id}/anh", data={"template": "MEO", "sizes": ["VUONG"],
                                                  "headline": "Giảm còn 150k", "csrf": browser.csrf(page)})
    assert r.status_code == 400 and "ghi giá" in r.text

    content.team_approve(db, owner, item.id)
    content.send_to_client(db, owner, item.id)
    db.expire_all()
    item = db.get(ContentItem, item.id)
    with pytest.raises(BusinessError):  # đang chờ khách thì khóa ảnh
        images.delete_image(db, owner, img.id)
    with type(browser)(browser.app) as guest:
        page_text = guest.get(f"/duyet/{item.review_token}").text
        assert f"/duyet/{item.review_token}/anh/{img.id}" in page_text
        assert guest.get(f"/duyet/{item.review_token}/anh/{img.id}").status_code == 200
        assert guest.get(f"/anh/{img.id}", follow_redirects=False).status_code == 303  # phải đăng nhập
        guest.post(f"/duyet/{item.review_token}", data={"decision": "approve", "name": "Anh Nam"})
    r = browser.get(f"/anh/{img.id}/tai")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]

    # Biên tập viên không được giao khách này thì không xem được ảnh.
    make_user("lan")
    with type(browser)(browser.app) as other:
        other.login("lan")
        assert other.get(f"/anh/{img.id}").status_code == 404


def test_logo_tai_len_va_dong_vao_anh(browser, db, owner, khach):
    browser.login("tuan")
    page = f"/khach-hang/{khach.id}/thuong-hieu"
    r = browser.post(f"/khach-hang/{khach.id}/logo", follow_redirects=False, data={"csrf": browser.csrf(page)},
                     files={"logo": ("logo.png", _png_logo(), "image/png")})
    assert r.status_code == 303
    db.refresh(khach.brand)
    assert khach.brand.logo_file.endswith(".png")
    assert browser.get(f"/khach-hang/{khach.id}/logo").headers["content-type"] == "image/png"
    item = content.create_item(db, owner, khach.id, "Ưu đãi", "FACEBOOK")
    made = images.create_images(db, owner, item.id, "MEO", ["VUONG"], "Ưu đãi cuối năm", show_phone=False)
    with Image.open(images.path_of(made[0].file)) as im:
        assert im.getpixel((100, 100))[0] > 150  # góc trên trái có logo đỏ trên nền trắng
    old = khach.brand.logo_file
    browser.post(f"/khach-hang/{khach.id}/logo", data={"remove": "1", "csrf": browser.csrf(page)})
    db.refresh(khach.brand)
    assert khach.brand.logo_file == "" and not images.path_of(old).exists()


def test_len_web_kem_anh_dai_dien(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân", "WEB")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    images.create_images(db, owner, item.id, "MEO", ["VUONG", "NGANG"], "Nạp mực Bình Tân")
    content.team_approve(db, owner, item.id)
    content.approve_on_behalf(db, owner, item.id, "Anh Nam duyệt qua Zalo")
    content.save_connection(db, owner, khach.id, "https://tiema.vn", "admin", "abcd efgh ijkl")
    log = []

    def handler(req: httpx.Request):
        if req.url.path == "/wp-json/wp/v2/media":
            log.append(("media", req.headers["content-type"], len(req.content)))
            return httpx.Response(201, json={"id": 501})
        if req.url.path.startswith("/wp-json/wp/v2/media/"):
            log.append(("alt", json.loads(req.content)["alt_text"]))
            return httpx.Response(200, json={"id": 501})
        if req.method == "GET":
            return httpx.Response(200, json={"id": 77, "status": "draft"})
        log.append(("post", json.loads(req.content)))
        return httpx.Response(201, json={"id": 77, "status": "draft"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    content.push_to_web(db, owner, item.id, http=http)
    assert log[0][0] == "media" and log[0][1] == "image/jpeg" and log[0][2] > 1000
    assert log[-1][1]["featured_media"] == 501
    ngang = next(i for i in db.get(ContentItem, item.id).images if i.size == "NGANG")
    assert ngang.wp_media_id == 501
    # Đẩy lại thì không tải ảnh lên lần nữa.
    log.clear()
    content.push_to_web(db, owner, item.id, http=http)
    assert [x[0] for x in log] == ["post"] and log[0][1]["featured_media"] == 501
