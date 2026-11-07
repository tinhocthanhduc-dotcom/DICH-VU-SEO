import base64
import io

import httpx
import pytest
from PIL import Image

from app import content, image_jobs, images, studio
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import MediaAsset, MediaProject
from tests.test_anh import _jpeg
from tests.test_noi_dung import AI_RESULT

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
PRODUCTS = [
    {"id": 11, "name": "Hộp mực Brother TN-2385", "short_description": "<p>Mực in đậm, đều. In được khoảng 2.600 trang.</p>",
     "images": [{"src": "https://tiema.vn/wp-content/uploads/tn2385.jpg"}], "permalink": "https://tiema.vn/sp/tn2385",
     "prices": {"price": "450000"}},
    {"id": 12, "name": "Hộp mực Canon 337", "short_description": "", "images": [], "permalink": "https://tiema.vn/sp/337"},
]


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", phone="0888.304.668", status="ACTIVE",
                                             package="SEO_DIA_PHUONG"))
    save_brand(db, owner, c.id, {"colors": "#0B5CAD\n#F5A524", "forbidden": "Không ghi giá\nKhông hứa số phút",
                                 "areas": "Bình Tân\nTân Phú", "selling_points": "Thợ có mặt trong ngày"})
    content.save_connection(db, owner, c.id, "https://tiema.vn", "admin", "abcd efgh ijkl")
    return c


def _shop(log=None):
    def handler(req: httpx.Request):
        if log is not None:
            log.append(req.url.path)
        if req.url.path == "/wp-json/wc/store/v1/products":
            return httpx.Response(200, json=PRODUCTS)
        if req.url.path.endswith(".jpg"):
            return httpx.Response(200, content=_jpeg(size=(1000, 1000)))
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lay_san_pham_tu_woocommerce_khong_lay_gia(db, owner, khach):
    rows = studio.products(db, owner, khach.id, "mực", http=_shop())
    assert [r["name"] for r in rows] == ["Hộp mực Brother TN-2385", "Hộp mực Canon 337"]
    assert rows[0]["image"].endswith("tn2385.jpg") and rows[0]["text"].startswith("Mực in đậm")
    assert "450" not in str(rows)


def test_lam_hang_loat_san_pham_den_thu_vien(browser, db, owner, khach):
    chosen = [{"id": str(p["id"]), "name": p["name"], "text": p["short_description"],
               "image": (p["images"] or [{"src": ""}])[0]["src"], "url": p["permalink"]} for p in PRODUCTS]
    made = studio.create_from_products(db, owner, khach.id, chosen, "TAT_CA", http=_shop())
    assert len(made) == 2
    p1, p2 = made
    assert p1.template == "SAN_PHAM" and p1.sizes == ["VUONG", "DOC", "NGANG"]
    assert p1.headline == "Hộp mực Brother TN-2385" and p1.photo1
    # Ảnh sản phẩm thành tư liệu gốc trong thư viện.
    assert [a.kind for a in studio.library(db, owner, khach.id, "GOC")] == ["GOC"]
    # Gợi ý chữ lấy từ mô tả, điểm mạnh, khu vực.
    subs = [s for _, s in studio.suggestions(p1)]
    assert subs[0].startswith("Mực in đậm") and "Thợ có mặt trong ngày" in subs and "Phục vụ Bình Tân, Tân Phú" in subs

    # Sản phẩm không có ảnh thì không ghép được mẫu Sản phẩm.
    with pytest.raises(BusinessError):
        studio.render_preview(db, p2, "x")
    db.rollback()

    browser.login("tuan")
    page = "/xuong-anh?khach=%d" % khach.id
    assert "Hộp mực Brother TN-2385" in browser.get(page).text
    r = browser.submit("/xuong-anh/ghep-loat", {"client_id": khach.id, "ids": [p1.id, p2.id]}, page=page)
    assert r.status_code == 303
    db.expire_all()
    p1 = db.get(MediaProject, p1.id)
    assert sorted(a.size for a in studio.previews(p1)) == ["DOC", "NGANG", "VUONG"]
    assert all(a.status == "DRAFT" for a in studio.previews(p1))
    # Bản thử chưa duyệt thì chưa tải về được.
    assert browser.get(f"/media/{studio.previews(p1)[0].id}/tai").status_code == 403
    assert not studio.previews(db.get(MediaProject, p2.id))

    browser.submit("/xuong-anh/gui-khach", {"client_id": khach.id, "ids": [p1.id], "action": "team_ok"}, page=page)
    r = browser.submit("/xuong-anh/gui-khach", {"client_id": khach.id, "ids": [p1.id], "action": "send"}, page=page)
    token = r.headers["location"].split("link=")[1]
    assert f"/duyet-anh/{token}" in browser.get(r.headers["location"]).text

    with type(browser)(browser.app) as guest:
        page_text = guest.get(f"/duyet-anh/{token}").text
        assert "Hộp mực Brother TN-2385" in page_text and "Duyệt ảnh này" in page_text
        asset_id = studio.previews(p1)[0].id
        assert guest.get(f"/duyet-anh/{token}/media/{asset_id}").headers["content-type"] == "image/jpeg"
        assert guest.get(f"/media/{asset_id}", follow_redirects=False).status_code == 303  # ngoài link thì phải đăng nhập
        r = guest.post(f"/duyet-anh/{token}/{p1.id}", data={"decision": "changes", "name": "Anh Nam"})
        assert r.status_code == 400 and "cần sửa chỗ nào" in r.text
        guest.post(f"/duyet-anh/{token}/{p1.id}", data={"decision": "approve", "name": "Anh Nam"})
        assert "Đã duyệt" in guest.get(f"/duyet-anh/{token}").text

    db.expire_all()
    p1 = db.get(MediaProject, p1.id)
    assert p1.status == "DONE"
    ready = studio.library(db, owner, khach.id)
    assert len(ready) == 3 and all(a.status == "READY" for a in ready)
    assert "Hộp mực Brother TN-2385" in ready[0].tags and ready[0].description.startswith("Hộp mực Brother")
    assert browser.get(f"/media/{ready[0].id}/tai").status_code == 200
    assert "Hộp mực Brother" in browser.get(f"/thu-vien?khach={khach.id}").text

    # Đã vào thư viện thì phiếu khóa; muốn đổi thì làm bản mới, ảnh cũ giữ nguyên.
    with pytest.raises(BusinessError):
        studio.update_project(db, owner, p1.id, {"headline": "Khác"})
    db.rollback()
    copy = studio.duplicate(db, owner, p1.id)
    assert copy.status == "DRAFT" and copy.photo1 == p1.photo1 and not studio.previews(copy)

    # Ngừng dùng thì không còn trong danh sách sẵn dùng.
    studio.set_asset_status(db, owner, ready[0].id, False)
    assert len(studio.library(db, owner, khach.id)) == 2
    assert len(studio.library(db, owner, khach.id, show_retired=True)) == 3


def test_chu_tu_do_chan_gia_va_sua_thi_bo_ban_thu(db, owner, khach):
    p = studio.create_project(db, owner, khach.id, "TU_DO", "Ưu đãi nạp mực dịp Tết", purpose="GOOGLE")
    assert p.template == "UU_DAI" and p.sizes == ["NGANG"] and p.tag == "Ưu đãi"
    with pytest.raises(BusinessError) as e:
        studio.update_project(db, owner, p.id, {"headline": "Nạp mực chỉ 99k", "sizes": ["NGANG"]})
    assert e.value.code == "PRICE_IN_IMAGE"
    db.rollback()
    studio.preview(db, owner, p.id)
    assert len(studio.previews(p)) == 1
    studio.team_approve(db, owner, p.id)
    # Sửa chữ sau khi nhóm duyệt: về Đang làm, bản thử cũ bị bỏ.
    studio.update_project(db, owner, p.id, {"headline": "Ưu đãi Tết", "sizes": ["NGANG", "VUONG"]})
    assert p.status == "DRAFT" and not studio.previews(p)
    with pytest.raises(BusinessError):
        studio.team_approve(db, owner, p.id)
    checks = dict((m, k) for k, m in studio.checks(p))
    assert checks["Chưa ghép thử"] == "warn" and checks["Có màu thương hiệu"] == "ok"
    db.rollback()


def test_nguon_bai_viet_va_khach_noi_bo_duyet_thay(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Máy in kẹt giấy liên tục", "WEB")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    p = studio.create_project(db, owner, khach.id, "BAI_VIET", content_id=item.id)
    assert p.source_title == item.title and p.template == "MEO" and p.source_ref == str(item.id)
    studio.preview(db, owner, p.id)
    studio.team_approve(db, owner, p.id)
    with pytest.raises(BusinessError):
        studio.approve_on_behalf(db, owner, p.id, "")  # khách ngoài thì phải ghi cách duyệt
    db.rollback()
    studio.approve_on_behalf(db, owner, p.id, "Anh Nam duyệt qua Zalo")
    assert p.status == "DONE" and all(a.status == "READY" for a in studio.previews(p))


def test_bai_duoc_duyet_thi_anh_vao_thu_vien_va_khong_mat_file(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân", "FACEBOOK")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    img = images.create_images(db, owner, item.id, "MEO", ["VUONG"], "Nạp mực Bình Tân")[0]
    content.team_approve(db, owner, item.id)
    content.approve_on_behalf(db, owner, item.id, "Qua Zalo")
    lib = studio.library(db, owner, khach.id)
    assert len(lib) == 1 and lib[0].content_image_id == img.id and lib[0].file == img.file
    # Duyệt lại lần nữa không tạo trùng.
    content.back_to_draft(db, owner, item.id)
    content.team_approve(db, owner, item.id)
    content.approve_on_behalf(db, owner, item.id, "Qua Zalo")
    assert len(studio.library(db, owner, khach.id)) == 1
    # Bài xóa ảnh thì file vẫn còn cho thư viện.
    content.back_to_draft(db, owner, item.id)
    images.delete_image(db, owner, img.id)
    assert images.path_of(lib[0].file).exists()


def test_codex_ve_nen_cho_phieu_xuong(browser, db, owner, khach):
    p = studio.create_project(db, owner, khach.id, "TU_DO", "Mẹo giữ máy in bền")
    jid = image_jobs.queue_project(db, owner, p.id, "văn phòng nhỏ").id
    jobs = image_jobs.take_jobs(db)
    assert len(jobs) == 1 and "Mẹo giữ máy in bền" in jobs[0]["lenh"] and "văn phòng nhỏ" in jobs[0]["lenh"]
    buf = io.BytesIO()
    Image.open(io.BytesIO(_jpeg())).save(buf, "PNG")
    r = browser.post(f"/ai/anh/viec/{jid}/anh", headers=KEY,
                     json={"anh_base64": base64.b64encode(buf.getvalue()).decode()})
    assert r.status_code == 200 and r.json()["so_anh"] == 2
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert not p.image_jobs and len(studio.previews(p)) == 2 and p.photo1
    assert db.query(MediaAsset).filter_by(kind="GOC", file=p.photo1).count() == 1
    assert "Vẽ ảnh nền xong" in p.history[0]["action"]


def test_trang_xuong_anh_hien_duoc(browser, db, owner, khach):
    browser.login("tuan")
    assert browser.get("/xuong-anh").status_code == 200
    assert "Chủ đề tự do" in browser.get(f"/xuong-anh/moi?khach={khach.id}&nguon=TU_DO").text
    r = browser.submit("/xuong-anh/moi", {"client_id": khach.id, "source_type": "TU_DO", "title": "Thông báo nghỉ lễ",
                                          "purpose": "FACEBOOK"})
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    page = f"/xuong-anh/{pid}"
    text = browser.get(page).text
    assert "Chốt chữ trước khi ghép" in text and "Thông báo nghỉ lễ" in text
    r = browser.submit(f"/xuong-anh/{pid}/luu", {"template": "UU_DAI", "sizes": ["VUONG"], "headline": "Gọi trong 30 phút",
                                                 "action": "preview"}, page=page)
    assert r.status_code == 400 and "phút" in r.text
    r = browser.submit(f"/xuong-anh/{pid}/luu", {"template": "UU_DAI", "sizes": ["VUONG"], "headline": "Nghỉ lễ 30/4",
                                                 "show_phone": "1", "action": "preview"}, page=page)
    assert r.status_code == 303
    assert "Nhóm duyệt" in browser.get(page).text
    assert browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").status_code == 200
