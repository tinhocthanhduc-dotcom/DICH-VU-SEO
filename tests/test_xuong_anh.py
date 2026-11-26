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
    assert p.template == "MEO" and p.sizes == ["GBP"] and p.tag == "Ưu đãi"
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
    assert checks["Chưa có ảnh ghép thử"] == "warn" and checks["Có màu thương hiệu"] == "ok"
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
    khach.package = "NOI_BO"  # gói đăng nhập CLI chỉ giao việc của khách Nội bộ (Đợt 4)
    db.commit()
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
    assert "Chữ trên ảnh" in text and "Đổi chỗ đăng" in text and "Thông báo nghỉ lễ" in text
    r = browser.submit(f"/xuong-anh/{pid}/luu", {"template": "MEO", "sizes": ["VUONG"], "headline": "Gọi trong 30 phút",
                                                 "action": "preview"}, page=page)
    assert r.status_code == 400 and "phút" in r.text
    r = browser.submit(f"/xuong-anh/{pid}/luu", {"template": "MEO", "sizes": ["VUONG"], "headline": "Nghỉ lễ 30/4",
                                                 "show_phone": "1", "action": "preview"}, page=page)
    assert r.status_code == 303
    assert "Nhóm duyệt" in browser.get(page).text
    assert browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").status_code == 200


class FakeWeb:
    """WordPress + WooCommerce giả: giữ trạng thái sản phẩm và bài để kiểm tra thay ảnh, hoàn tác."""

    def __init__(self):
        self.product = {"id": 5, "name": "Máy in Brother HL-L2321D", "permalink": "https://tiema.vn/sp/hl2321",
                        "short_description": "<p>Máy in laser trắng đen, in 2 mặt.</p>",
                        "description": '<p>Mô tả</p><img class="wp-image-31" src="https://tiema.vn/u/mota.jpg" alt="mặt trước">',
                        "images": [{"id": 21, "src": "https://tiema.vn/u/dai-dien.jpg", "alt": ""},
                                   {"id": 22, "src": "https://tiema.vn/u/album.jpg", "alt": "mặt sau"}]}
        self.post = {"id": 7, "link": "https://tiema.vn/bai/nap-muc", "featured_media": 40, "status": "publish",
                     "title": {"raw": "Nạp mực tại Bình Tân"}, "excerpt": {"raw": "Nạp mực nhanh."},
                     "content": {"raw": '<!-- wp:image {"id":41} --><figure><img src="https://tiema.vn/u/trong-bai.jpg" '
                                        'class="wp-image-41" srcset="https://tiema.vn/u/trong-bai-300.jpg 300w"/></figure>'
                                        '<!-- /wp:image --><p>Nội dung</p>'}}
        self.media = {40: "https://tiema.vn/u/bai-dai-dien.jpg"}
        self.next_id = 900

    def __call__(self, req: httpx.Request):
        path, m = req.url.path, req.method
        if path.endswith(".jpg") and m == "GET":
            return httpx.Response(200, content=_jpeg(size=(1000, 1000)))
        if path == "/wp-json/wc/v3/products/5":
            if m == "PUT":
                body = __import__("json").loads(req.content)
                if "images" in body:
                    self.product["images"] = [{"id": i["id"], "src": self.media.get(i["id"], f"old-{i['id']}"), "alt": ""}
                                              for i in body["images"]]
                self.product.update({k: v for k, v in body.items() if k == "description"})
            return httpx.Response(200, json=self.product)
        if path == "/wp-json/wp/v2/posts":
            return httpx.Response(200, json=[self.post])
        if path == "/wp-json/wp/v2/posts/7":
            if m == "POST":
                body = __import__("json").loads(req.content)
                if "featured_media" in body:
                    self.post["featured_media"] = body["featured_media"]
                if "content" in body:
                    self.post["content"]["raw"] = body["content"]
            return httpx.Response(200, json=self.post)
        if path == "/wp-json/wp/v2/media" and m == "POST":
            self.next_id += 1
            self.media[self.next_id] = f"https://tiema.vn/u/moi-{self.next_id}.jpg"
            return httpx.Response(201, json={"id": self.next_id, "source_url": self.media[self.next_id]})
        if path.startswith("/wp-json/wp/v2/media/"):
            mid = int(path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"id": mid, "source_url": self.media.get(mid, "")})
        return httpx.Response(404, json={"message": path})


def test_xem_va_lam_lai_anh_san_pham_tren_web_roi_thay_va_hoan_tac(db, owner, khach):
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    data = studio.web_item(db, owner, khach.id, "PRODUCT", "5", http=http)
    assert [(i["slot"], i["media_id"]) for i in data["images"]] == [("FEATURED", 21), ("GALLERY", 22), ("INLINE", 31)]
    with pytest.raises(BusinessError):
        studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "GALLERY", "https://khac.vn/x.jpg", http=http)
    db.rollback()
    p = studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "GALLERY", "https://tiema.vn/u/album.jpg",
                               http=http)
    assert (p.template, p.sizes, p.target_media_id, p.source_type) == ("GIU_NGUYEN", ["VUONG"], 22, "SAN_PHAM")
    assert p.photo1 and p.source_title == "Máy in Brother HL-L2321D"
    studio.render_preview(db, p, "x")
    db.commit()
    with pytest.raises(BusinessError):  # chưa duyệt thì không thay
        studio.replace_on_web(db, owner, p.id, http=http)
    db.rollback()
    studio.team_approve(db, owner, p.id)
    studio.approve_on_behalf(db, owner, p.id, "Anh Nam duyệt qua Zalo")
    studio.replace_on_web(db, owner, p.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [21, 901]  # chỉ đổi ảnh album, ảnh đại diện giữ nguyên
    assert p.replaced["media_id"] == 901 and studio.previews(p)[0].wp_media_id == 901
    with pytest.raises(BusinessError):
        studio.replace_on_web(db, owner, p.id, http=http)
    db.rollback()
    again = studio.web_item(db, owner, khach.id, "PRODUCT", "5", http=http)
    assert again["images"][1]["src"] == "https://tiema.vn/u/moi-901.jpg"
    studio.undo_replace(db, owner, p.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [21, 22] and p.replaced == {}

    # Ảnh trong mô tả sản phẩm.
    q = studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "INLINE", "https://tiema.vn/u/mota.jpg", http=http)
    studio.render_preview(db, q, "x")
    db.commit()
    studio.team_approve(db, owner, q.id)
    studio.approve_on_behalf(db, owner, q.id, "Qua Zalo")
    studio.replace_on_web(db, owner, q.id, http=http)
    assert "moi-902.jpg" in web.product["description"] and "wp-image-902" in web.product["description"]
    assert "mota.jpg" not in web.product["description"]


def test_bai_tren_web_anh_dai_dien_va_anh_trong_bai(browser, db, owner, khach):
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    assert studio.web_posts(db, owner, khach.id, http=http)[0]["name"] == "Nạp mực tại Bình Tân"
    data = studio.web_item(db, owner, khach.id, "POST", "7", http=http)
    assert [(i["slot"], i["src"]) for i in data["images"]] == [
        ("FEATURED", "https://tiema.vn/u/bai-dai-dien.jpg"), ("INLINE", "https://tiema.vn/u/trong-bai.jpg")]
    p = studio.create_from_web(db, owner, khach.id, "POST", "7", "FEATURED", "https://tiema.vn/u/bai-dai-dien.jpg",
                               http=http)
    assert (p.template, p.sizes, p.source_type, p.headline) == ("MEO", ["NGANG"], "BAI_WEB", "Nạp mực tại Bình Tân")
    studio.render_preview(db, p, "x")
    db.commit()
    studio.team_approve(db, owner, p.id)
    studio.approve_on_behalf(db, owner, p.id, "Qua Zalo")
    studio.replace_on_web(db, owner, p.id, http=http)
    assert web.post["featured_media"] == 901

    q = studio.create_from_web(db, owner, khach.id, "POST", "7", "INLINE", "https://tiema.vn/u/trong-bai.jpg", http=http)
    studio.render_preview(db, q, "x")
    db.commit()
    studio.team_approve(db, owner, q.id)
    studio.approve_on_behalf(db, owner, q.id, "Qua Zalo")
    studio.replace_on_web(db, owner, q.id, http=http)
    raw = web.post["content"]["raw"]
    assert '{"id":902}' in raw and "wp-image-902" in raw and "srcset" not in raw and "trong-bai.jpg" not in raw
    studio.undo_replace(db, owner, q.id, http=http)
    assert "trong-bai.jpg" in web.post["content"]["raw"] and '{"id":41}' in web.post["content"]["raw"]

    # Làm ảnh mới (mạng xã hội) từ bài, không thay gì trên web.
    r = studio.create_from_web(db, owner, khach.id, "POST", "7", http=http)
    # Máy tự lấy ảnh đại diện cũ của bài (đã nằm trong Thư viện) và giao AI soạn chữ.
    assert not r.target_kind and r.template == "MEO" and r.photo1 and r.ai_task == "KE_HOACH"


def _duyet(db, owner, p):
    studio.team_approve(db, owner, p.id)
    studio.approve_on_behalf(db, owner, p.id, "Qua Zalo")


def test_them_anh_dai_dien_cho_bai_chua_co_roi_hoan_tac(db, owner, khach):
    web = FakeWeb()
    web.post["featured_media"] = 0
    http = httpx.Client(transport=httpx.MockTransport(web))
    data = studio.web_item(db, owner, khach.id, "POST", "7", http=http)
    assert data["can_add"]["FEATURED"] and not data["can_add"]["GALLERY"]
    p = studio.create_from_web(db, owner, khach.id, "POST", "7", "FEATURED", http=http, mode="THEM",
                               photo=_jpeg(size=(1200, 800)))
    assert (p.template, p.sizes, p.target_src, p.target_media_id) == ("GIU_NGUYEN", ["NGANG"], "", None)
    assert len(studio.previews(p)) == 1  # có ảnh thì ghép thử luôn
    assert studio.web_item(db, owner, khach.id, "POST", "7", http=http)["adding"]["FEATURED"][0].id == p.id
    with pytest.raises(BusinessError):  # chưa duyệt thì không đưa lên web
        studio.replace_on_web(db, owner, p.id, http=http)
    db.rollback()
    _duyet(db, owner, p)
    studio.replace_on_web(db, owner, p.id, http=http)
    assert web.post["featured_media"] == 901 and "Thêm ảnh đại diện" in p.history[0]["action"]
    # Đã có ảnh đại diện thì không cho thêm nữa, chỉ thay.
    with pytest.raises(BusinessError) as e:
        studio.create_from_web(db, owner, khach.id, "POST", "7", "FEATURED", http=http, mode="THEM")
    assert e.value.code == "CANNOT_ADD"
    db.rollback()
    studio.undo_replace(db, owner, p.id, http=http)
    assert web.post["featured_media"] == 0 and p.replaced == {}


def test_them_anh_album_va_thay_anh_dai_dien_san_pham_bang_anh_thu_vien(db, owner, khach):
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    lib = studio.save_raw(db, khach.id, "x", _jpeg(size=(1000, 1000)), "ảnh", "Máy in mặt bên")
    db.commit()
    assert lib in studio.raw_choices(db, khach.id)
    data = studio.web_item(db, owner, khach.id, "PRODUCT", "5", http=http)
    assert data["can_add"] == {"FEATURED": False, "GALLERY": True, "INLINE": False}
    p = studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "GALLERY", http=http, mode="THEM",
                               asset_id=lib.id)
    assert p.photo1 == lib.file and p.sizes == ["VUONG"] and len(studio.previews(p)) == 1
    _duyet(db, owner, p)
    studio.replace_on_web(db, owner, p.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [21, 22, 901]
    studio.undo_replace(db, owner, p.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [21, 22]

    # Thay ảnh đại diện bằng ảnh tải lên: không tải ảnh cũ về, không khung thương hiệu.
    old = studio.web_item(db, owner, khach.id, "PRODUCT", "5", http=http)["images"][0]["src"]
    q = studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "FEATURED", old,
                               http=http, mode="THAY", photo=_jpeg(size=(900, 900)))
    assert q.template == "GIU_NGUYEN" and q.target_media_id == 21 and len(studio.previews(q)) == 1
    _duyet(db, owner, q)
    studio.replace_on_web(db, owner, q.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [902, 22]
    studio.undo_replace(db, owner, q.id, http=http)
    assert [i["id"] for i in web.product["images"]] == [21, 22]

    # Ảnh của khách khác không chọn được.
    with pytest.raises(BusinessError):
        studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "GALLERY", http=http, mode="THEM",
                               asset_id=999999)
    db.rollback()


def test_thay_anh_bang_ai_ve_khong_chu(db, owner, khach):
    khach.package = "NOI_BO"  # gói đăng nhập CLI chỉ giao việc của khách Nội bộ (Đợt 4)
    db.commit()
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    p = studio.create_from_web(db, owner, khach.id, "POST", "7", "INLINE", "https://tiema.vn/u/trong-bai.jpg",
                               http=http, mode="THAY", ai=True, note="máy in HP trên bàn")
    assert p.template == "GIU_NGUYEN" and len(p.image_jobs) == 1
    jobs = image_jobs.take_jobs(db)
    assert "máy in HP trên bàn" in jobs[0]["lenh"] and "Dòng chữ sẽ đặt" not in jobs[0]["lenh"]
    assert "nửa dưới" not in jobs[0]["lenh"]


def test_trang_anh_tren_web_co_nut_them_va_thay(browser, db, owner, khach, monkeypatch):
    web = FakeWeb()
    web.post["featured_media"] = 0
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    browser.login("tuan")
    page = f"/xuong-anh/web/POST/7?khach={khach.id}"
    text = browser.get(page).text
    assert "Thêm ảnh đại diện" in text and "Thay bằng ảnh khác" in text and "Làm lại ảnh này" in text
    form = {"client_id": khach.id, "kind": "POST", "item_id": "7", "slot": "FEATURED", "src": "", "mode": "THEM",
            "nguon": "MAY"}
    r = browser.submit("/xuong-anh/web/tao", form, page=page,
                       files={"photo": ("a.jpg", _jpeg(size=(1200, 800)), "image/jpeg")})
    assert r.status_code == 303, r.text
    pid = int(r.headers["location"].split("#")[0].rsplit("/", 1)[1])
    text = browser.get(f"/xuong-anh/{pid}").text
    assert "Sẽ thêm: ảnh đại diện" in text and "Nhóm duyệt" in text
    # Bài đã có ảnh đại diện mà vẫn bấm thêm (trang cũ): báo lỗi trên trang ảnh, không tạo phiếu.
    web.post["featured_media"] = 40
    r = browser.submit("/xuong-anh/web/tao", form, page=page)
    assert r.status_code == 400 and "Thay bằng ảnh khác" in r.text


def test_hop_chon_thu_vien_bo_trung_uu_tien_cung_san_pham(browser, db, owner, khach, monkeypatch):
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    khac = studio.save_raw(db, khach.id, "x", _jpeg(color=(10, 120, 10)), "ảnh", "Cửa hàng Bình Tân")
    db.commit()
    # Bấm "Làm lại ảnh này" 3 lần trên cùng một ảnh: Thư viện chỉ giữ 1 ảnh gốc, không lưu trùng.
    made = [studio.create_from_web(db, owner, khach.id, "PRODUCT", "5", "FEATURED", "https://tiema.vn/u/dai-dien.jpg",
                                   http=http) for _ in range(3)]
    db.commit()
    assert len({p.photo1 for p in made}) == 1
    # Ảnh trùng lưu từ trước (cùng file) vẫn chỉ hiện 1 lần, ảnh của sản phẩm này lên đầu.
    dup = studio.save_raw(db, khach.id, "x", _jpeg(color=(10, 120, 10)), "ảnh", "Cửa hàng Bình Tân")
    db.commit()
    rows = studio.pick_choices(db, khach.id, "PRODUCT", "5", "Máy in Brother HL-L2321D")
    ids = [r["a"].id for r in rows]
    assert rows[0]["same"] and rows[0]["a"].file == made[0].photo1
    assert (khac.id in ids) != (dup.id in ids) and next(r for r in rows if not r["same"])["dups"] == 1

    browser.login("tuan")
    text = browser.get(f"/xuong-anh/web/PRODUCT/5?khach={khach.id}").text
    assert 'id="pick"' in text and "Chọn từ Thư viện" in text and "Của sản phẩm này" in text
    assert f'/media/{rows[0]["a"].id}/nho' in text and "Tải ảnh lên từ máy" in text and "Nhờ AI vẽ" in text
    r = browser.get(f'/media/{rows[0]["a"].id}/nho')
    assert r.status_code == 200 and max(Image.open(io.BytesIO(r.content)).size) <= images.THUMB_SIDE


def test_go_mot_anh_khoi_album_san_pham(browser, db, owner, khach, monkeypatch, make_user):
    web = FakeWeb()
    web.product["images"].append({"id": 23, "src": "https://tiema.vn/u/album-2.jpg", "alt": ""})
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    browser.login("tuan")
    page = f"/xuong-anh/web/PRODUCT/5?khach={khach.id}"
    text = browser.get(page).text
    assert text.count("Gỡ khỏi album") == 2 + 1          # 2 ảnh album + câu giải thích, ảnh đại diện không có nút
    r = browser.submit("/xuong-anh/web/go-album", {"client_id": khach.id, "kind": "PRODUCT", "item_id": "5",
                                                    "slot": "GALLERY", "src": "", "media_id": "22"}, page=page)
    assert r.status_code == 303, r.text
    assert [im["id"] for im in web.product["images"]] == [21, 23]   # ảnh đại diện giữ nguyên, chỉ gỡ ảnh 22
    # ảnh đại diện không gỡ được
    r = browser.submit("/xuong-anh/web/go-album", {"client_id": khach.id, "kind": "PRODUCT", "item_id": "5",
                                                    "slot": "GALLERY", "src": "", "media_id": "21"}, page=page)
    assert r.status_code == 400 and "ảnh đại diện" in r.text and [im["id"] for im in web.product["images"]] == [21, 23]
    # Nhân viên không gỡ được
    nv = make_user("nv_go", "editor")
    with pytest.raises(BusinessError):
        studio.remove_gallery_image(db, nv, khach.id, "5", 23, http=http)
    assert [im["id"] for im in web.product["images"]] == [21, 23]


def test_doi_thu_tu_anh_album(browser, db, owner, khach, monkeypatch):
    web = FakeWeb()
    web.product["images"].append({"id": 23, "src": "https://tiema.vn/u/album-2.jpg", "alt": ""})
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    browser.login("tuan")
    page = f"/xuong-anh/web/PRODUCT/5?khach={khach.id}"
    assert "Vị trí 2" in browser.get(page).text
    form = {"client_id": khach.id, "kind": "PRODUCT", "item_id": "5", "slot": "GALLERY", "src": "", "media_id": "23",
            "huong": "trai"}
    r = browser.submit("/xuong-anh/web/doi-cho", form, page=page)
    assert r.status_code == 303, r.text
    assert [im["id"] for im in web.product["images"]] == [21, 23, 22]
    browser.submit("/xuong-anh/web/doi-cho", form, page=page)          # đã đứng đầu album: không vượt ảnh đại diện
    assert [im["id"] for im in web.product["images"]] == [21, 23, 22]
