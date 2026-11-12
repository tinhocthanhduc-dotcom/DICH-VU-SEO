"""Đợt B: ảnh sản phẩm giữ đúng hàng thật. Tách nền trên Z2, mẫu Sản phẩm trên nền AI (Codex chỉ vẽ nền), khóa sản phẩm."""
import base64

import httpx
import pytest
from PIL import Image, ImageDraw

from app import content, cutout, image_jobs, images, studio, studio_auto
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import MediaProject
from tests.test_anh import _jpeg
from tests.test_xuong_anh import PRODUCTS, _shop

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def noi_bo(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", phone="0888.304.668", status="ACTIVE",
                                             package="NOI_BO", ai_writer="CLAUDE"))
    save_brand(db, owner, c.id, {"colors": "#0B5CAD\n#F5A524", "areas": "Bình Tân"})
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _product(bg=(255, 255, 255)) -> Image.Image:
    im = Image.new("RGB", (1000, 800), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((300, 250, 700, 600), 20, fill=(40, 40, 45))
    d.rectangle((340, 200, 660, 260), fill=(200, 30, 30))
    return im


def _bytes(im: Image.Image) -> bytes:
    import io
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95)
    return buf.getvalue()


def test_tach_nen_anh_nen_trang_va_luu_dung_lai(db, noi_bo):
    out = cutout.cut(_product())
    assert out is not None and out.mode == "RGBA"
    assert out.getpixel((0, out.height - 1))[3] < 40           # góc ngoài sản phẩm trong suốt
    assert out.getpixel((out.width // 2, out.height // 2))[3] > 200
    assert 380 <= out.width <= 440                             # cắt sát sản phẩm
    assert cutout.cut(_product(bg=(120, 90, 60))) is None      # nền lộn xộn, không có mô hình: không đoán bừa

    rel = images.save_photo(noi_bo.id, _bytes(_product()), "ảnh")
    assert cutout.state(rel) == "new"
    assert cutout.cutout_for(rel) is not None and cutout.state(rel) == "done"
    assert images.path_of(rel).with_name(images.path_of(rel).stem + f"-tach{cutout.CUT_VERSION}.png").exists()
    bad = images.save_photo(noi_bo.id, _bytes(_product(bg=(120, 90, 60))), "ảnh")
    assert cutout.cutout_for(bad) is None and cutout.state(bad) == "none"  # nhớ là không tách được, khỏi thử lại


def test_banner_san_pham_codex_chi_ve_nen(db, owner, noi_bo):
    PRODUCTS[0]["images"] = [{"src": "https://tiema.vn/wp-content/uploads/tn2385.jpg"}]
    chosen = [{"id": "11", "name": "Hộp mực Brother TN-2385", "text": "Mực in đậm.",
               "image": "https://tiema.vn/wp-content/uploads/tn2385.jpg", "url": ""}]
    p = studio.create_from_products(db, owner, noi_bo.id, chosen, "BANNER", http=_shop())[0]
    product = p.photo1
    # Banner sản phẩm: mặc định mẫu Sản phẩm (mẫu Nền AI đã bỏ khỏi danh sách); phiếu cũ dùng Nền AI vẫn chạy.
    assert p.template == "SAN_PHAM" and p.sizes == ["BANNER"] and studio.previews(p)
    assert not p.image_jobs   # mẫu Sản phẩm: không nhờ vẽ
    p.template = "SP_NEN"
    studio_auto.queue_draw(p, "x")
    db.commit()
    assert p.ai_task == "KE_HOACH" and [j.status for j in p.image_jobs] == ["QUEUED"]
    job = image_jobs.take_jobs(db)[0]
    assert "PHÔNG NỀN TRỐNG" in job["lenh"] and "không vẽ máy in, hộp mực" in job["lenh"]
    assert "nửa bên phải ảnh có mặt bàn" in job["lenh"] and "Hộp mực Brother TN-2385" in job["lenh"]
    image_jobs.submit(db, job["id"], base64.b64encode(_jpeg(size=(1536, 1024))).decode())
    db.expire_all()
    p = db.get(MediaProject, p.id)
    # Ảnh vẽ chỉ làm nền; ảnh 1 vẫn là ảnh sản phẩm thật.
    assert p.photo1 == product and p.background and p.background != product and studio.previews(p)
    assert p.ai_task == "SOAT" and "sản phẩm bị cắt cụt" in studio_auto.qc_prompt(p, "a.jpg")

    # AI soạn chữ chọn "ảnh" khác trong Thư viện cho sản phẩm: không cho đổi (khóa sản phẩm).
    other = studio.save_raw(db, noi_bo.id, "x", _jpeg(), "ảnh", "Hộp mực Brother TN-1010")
    p.ai_task, p.ai_status = "KE_HOACH", "RUNNING"
    db.commit()
    studio_auto.submit(db, p.id, f'{{"mau": "SP_NEN", "chu_lon": "Hộp mực TN-2385 chính hãng", "anh": "{other.id}"}}')
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.photo1 == product and p.headline == "Hộp mực TN-2385 chính hãng"


def test_ban_moi_giu_nen_va_anh_bai_khong_ve_nen(db, owner, noi_bo):
    rel = images.save_photo(noi_bo.id, _bytes(_product()), "ảnh")
    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Máy in mới về", purpose="BANNER", auto=False)
    p.template = "SP_NEN"  # phiếu cũ đã dùng mẫu Nền AI (nay bỏ khỏi danh sách) vẫn sửa và ghép được
    db.commit()
    studio.update_project(db, owner, p.id, {"template": "SP_NEN", "sizes": ["BANNER", "VUONG"],
                                            "headline": "Máy in mới về"})
    p.photo1, p.background = rel, rel
    studio.render_preview(db, p, "x")
    db.commit()
    assert sorted(a.size for a in studio.previews(p)) == ["BANNER", "VUONG"]
    assert studio.duplicate(db, owner, p.id).background == rel
    item = content.create_item(db, owner, noi_bo.id, "Máy in mới về", "WEB")
    with pytest.raises(BusinessError) as e:
        image_jobs.queue(db, owner, item.id, "SP_NEN", ["VUONG"], "Máy in mới về")
    assert e.value.code == "NOT_DRAWABLE"


def test_tach_nen_bang_mo_hinh_chay_nen_sau_roi_ghep_lai(db, owner, noi_bo, monkeypatch):
    rel = images.save_photo(noi_bo.id, _bytes(_product(bg=(120, 90, 60))), "ảnh")
    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Hộp mực mới", purpose="SAN_PHAM", auto=False)
    p.template, p.sizes, p.photo1 = "CHI_LOGO", ["VUONG"], rel
    db.commit()
    seen = []

    def fake_cut(im):
        seen.append(im.size)
        out = im.convert("RGBA").crop((300, 200, 700, 600))
        return out
    monkeypatch.setattr(cutout, "slow", lambda: True)
    monkeypatch.setattr(cutout, "cut", fake_cut)
    studio.render_preview(db, p, "x")   # chưa tách: ghép bằng ảnh nguyên ngay, giao tách nền sau
    db.commit()
    first = studio.previews(p)[0].file
    cutout._pool.shutdown(wait=True)
    cutout._pool = None
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert seen == [(1000, 800)] and cutout.state(rel) == "done" and not studio_auto.busy(p)
    assert studio.previews(p)[0].file != first and "Tách nền ảnh sản phẩm xong" in p.history[0]["action"]
