"""Sửa nhanh ảnh web trên phiếu: căn giữa tự động (bỏ viền mảnh), phóng, dời, xoay, logo kéo thả to nhỏ."""
import io
import json

from PIL import Image, ImageDraw

from app import images, studio
from app.image_frame import clean_frame, place
from app.image_render import Design, render
from tests.test_thong_so import _shop, noi_bo, owner  # noqa: F401  (fixture dùng chung)


def _small_web_photo() -> Image.Image:
    """Ảnh web nhỏ 450×450 có viền xám mảnh ở mép và sản phẩm nhỏ ở giữa (như phiếu 112)."""
    im = Image.new("RGB", (450, 450), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.line((0, 0, 449, 0), fill=(150, 150, 150), width=2)
    d.line((0, 0, 0, 449), fill=(150, 150, 150), width=2)
    d.rectangle((150, 160, 300, 300), fill=(60, 60, 70))
    return im


def test_can_giua_tu_dong_bo_vien_va_phong_to():
    canvas = Image.new("RGBA", (1080, 1080), (255, 255, 255, 255))
    place(canvas, _small_web_photo(), None, {"tu": True})
    box = Image.eval(canvas.convert("L"), lambda v: 255 if v < 128 else 0).getbbox()
    w, h = box[2] - box[0], box[3] - box[1]
    assert max(w, h) > 900  # sản phẩm phóng chiếm ~90% khung, không bị viền xám kéo nhỏ lại
    assert abs((box[0] + box[2]) / 2 - 540) < 20 and abs((box[1] + box[3]) / 2 - 540) < 20


def test_logo_dat_dung_cho_dung_co():
    logo = Image.new("RGBA", (200, 100), (227, 27, 35, 255))
    canvas = Image.new("RGBA", (1000, 1000), (255, 255, 255, 255))
    place(canvas, None, logo, {"logo": {"on": True, "x": 0.1, "y": 0.2, "w": 0.3}})
    red = canvas.getbbox() and Image.eval(canvas.convert("RGB").getchannel("G"), lambda v: 255 if v < 100 else 0).getbbox()
    assert red == (100, 200, 400, 350)
    canvas = Image.new("RGBA", (1000, 1000), (255, 255, 255, 255))
    place(canvas, None, logo, {"logo": {"on": False}})
    assert Image.eval(canvas.convert("RGB").getchannel("G"), lambda v: 255 if v < 100 else 0).getbbox() is None


def test_so_do_sai_thi_ve_mac_dinh():
    f = clean_frame({"z": "abc", "r": 99, "q": 7, "logo": {"w": 5}})
    assert f["z"] == 1.0 and f["r"] == 45.0 and f["q"] == 3 and f["logo"]["w"] == 0.8 and f["logo"]["on"]


def test_mau_giu_nguyen_va_chi_logo_dung_khung():
    for t in ("GIU_NGUYEN", "CHI_LOGO"):
        d = Design(template=t, width=1200, height=630, headline="", photo1=_small_web_photo(),
                   logo=Image.new("RGBA", (200, 100), (227, 27, 35, 255)), frame={"tu": True})
        assert render(d).size == (1200, 630)


def test_phieu_luu_sua_nhanh(browser, db, owner, noi_bo):  # noqa: F811
    from app.images import save_logo
    buf = io.BytesIO()
    _small_web_photo().save(buf, "JPEG")
    logo = io.BytesIO()
    Image.new("RGB", (300, 150), (227, 27, 35)).save(logo, "JPEG")
    save_logo(db, owner, noi_bo.id, logo.getvalue())
    rows = studio.products(db, owner, noi_bo.id, "108w", http=_shop())
    p = studio.create_from_products(db, owner, noi_bo.id, rows, "FACEBOOK", http=_shop(), auto=False)[0]
    p = studio.update_project(db, owner, p.id, {"template": "GIU_NGUYEN", "sizes": ["VUONG"], "headline": ""},
                              photo1=buf.getvalue())
    browser.login("tuan")
    page = browser.get(f"/xuong-anh/{p.id}").text
    assert "Sửa nhanh" in page and "data-sn-logo" in page and "Căn giữa tự động" in page
    frame = {"z": 2, "x": 0.1, "y": 0, "r": 3, "q": 0, "f": False, "logo": {"on": True, "x": 0.05, "y": 0.8, "w": 0.2}}
    r = browser.submit(f"/xuong-anh/{p.id}/luu", {"frame": json.dumps(frame), "action": "preview"},
                       page=f"/xuong-anh/{p.id}")
    assert r.status_code == 303
    db.expire_all()
    p = studio.get_project(db, owner, p.id)
    assert p.frame["z"] == 2 and p.frame["logo"]["w"] == 0.2 and p.template == "GIU_NGUYEN"
    d = images._design(p, p.template, "VUONG", "", "", "", False, p.photo1, "")
    assert d.frame and render(d).size == (1080, 1080)
    assert studio.previews(p)  # đã ghép lại
    copy = studio.duplicate(db, owner, p.id)
    assert copy.frame == p.frame
    r = browser.submit(f"/xuong-anh/{p.id}/luu", {"frame": "", "action": "preview"}, page=f"/xuong-anh/{p.id}")
    db.expire_all()
    assert studio.get_project(db, owner, p.id).frame == {}  # Bỏ chỉnh tay
