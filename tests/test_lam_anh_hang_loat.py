import base64
import io
import json

import httpx
import pytest
from PIL import Image

from app import image_jobs, studio
from app.errors import BusinessError
from app.models import MediaProject, WebItem
from tests.test_anh import _jpeg
from tests.test_xuong_anh import FakeWeb, khach, owner  # noqa: F401 (fixture)


class ManyWeb(FakeWeb):
    """Thêm bài #8 chưa có ảnh đại diện bên cạnh bài #7 và sản phẩm #5 của FakeWeb."""

    def __init__(self):
        super().__init__()
        self.post8 = {"id": 8, "link": "https://tiema.vn/bai/sua-may-in", "featured_media": 0, "status": "publish",
                      "title": {"raw": "Sửa máy in tại Tân Phú"}, "excerpt": {"raw": ""},
                      "content": {"raw": "<p>Sửa máy in kẹt giấy.</p>"}}

    def __call__(self, req: httpx.Request):
        if req.url.path == "/wp-json/wp/v2/posts/8":
            if req.method == "POST":
                body = json.loads(req.content)
                if "featured_media" in body:
                    self.post8["featured_media"] = body["featured_media"]
            return httpx.Response(200, json=self.post8)
        return super().__call__(req)


def _png() -> str:
    buf = io.BytesIO()
    Image.open(io.BytesIO(_jpeg(size=(1200, 800)))).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_ai_ve_hang_loat_roi_duyet_va_thay_len_web_ca_lo(db, owner, khach):
    khach.package = "NOI_BO"  # gói đăng nhập CLI chỉ giao việc của khách Nội bộ (Đợt 4)
    db.commit()
    web = ManyWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    # Bài #7 đang có phiếu ảnh đại diện dở dang: lô bỏ qua để không làm trùng.
    busy = studio.create_from_web(db, owner, khach.id, "POST", "7", "FEATURED", "https://tiema.vn/u/bai-dai-dien.jpg",
                                  http=http)
    batch, made, skipped = studio.create_batch_from_web(
        db, owner, khach.id, [("post", "8"), ("product", "5"), ("post", "7"), ("post", "8")], "AI",
        note="văn phòng sáng", http=http)
    assert len(made) == 2 and len(skipped) == 1 and f"#{busy.id}" in skipped[0]
    p8, p5 = made
    assert {p.batch for p in made} == {batch} and not busy.batch
    assert (p8.target_kind, p8.target_src, p8.template, p8.sizes) == ("POST", "", "GIU_NGUYEN", ["NGANG"])
    assert (p5.target_kind, p5.target_media_id, p5.sizes) == ("PRODUCT", 21, ["VUONG"])
    assert [studio.stage(p)[0] for p in made] == ["QUEUED", "QUEUED"]
    assert studio.batch_progress(made)["pending"] == 2

    # Z2 nhận việc lần lượt (mỗi lượt tối đa 2), vẽ xong tự ghép thử.
    jobs = image_jobs.take_jobs(db)
    assert len(jobs) == 2 and all("văn phòng sáng" in j["lenh"] for j in jobs)
    for j in jobs:
        image_jobs.submit(db, j["id"], _png())
    db.expire_all()
    made = [db.get(MediaProject, p.id) for p in made]
    assert [studio.stage(p)[0] for p in made] == ["DRAFT", "DRAFT"]
    khach.package = "SEO_DIA_PHUONG"  # phần duyệt bên dưới thử luồng khách ngoài
    db.commit()

    ids = [p.id for p in made]
    # Chưa duyệt thì thay lên web bị bỏ qua, không lỗi cả lô.
    done, skip = studio.batch_action(db, owner, "replace", ids, http=http)
    assert done == 0 and len(skip) == 2
    assert studio.batch_action(db, owner, "team_ok", ids) == (2, [])
    done, skip = studio.batch_action(db, owner, "client_ok", ids)  # khách thường phải ghi cách duyệt
    assert done == 0 and len(skip) == 2
    assert studio.batch_action(db, owner, "client_ok", ids, "Anh Nam duyệt qua Zalo") == (2, [])
    assert studio.batch_action(db, owner, "replace", ids, http=http) == (2, [])
    assert web.post8["featured_media"] == 901 and web.product["images"][0]["id"] == 902
    db.expire_all()
    rows = [db.get(MediaProject, i) for i in ids]
    assert studio.batch_progress(rows)["percent"] == 100
    assert studio.batch_action(db, owner, "undo", ids, http=http) == (2, [])
    assert web.post8["featured_media"] == 0 and [i["id"] for i in web.product["images"]] == [21, 22]


def test_lam_lai_hang_loat_ghep_thu_ngay_va_gioi_han(db, owner, khach, make_user, monkeypatch):
    web = ManyWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    batch, made, skipped = studio.create_batch_from_web(db, owner, khach.id, [("post", "7"), ("post", "8")],
                                                        "LAM_LAI", "GIU_NGUYEN", http=http)
    assert len(made) == 1 and "chưa có ảnh đại diện" in skipped[0]
    p = made[0]
    assert p.template == "GIU_NGUYEN" and p.photo1 and len(studio.previews(p)) == 1 and not p.image_jobs

    with pytest.raises(BusinessError) as e:  # mẫu Sản phẩm cần ảnh chụp thật, không cho AI vẽ
        studio.create_batch_from_web(db, owner, khach.id, [("post", "8")], "AI", "SAN_PHAM", http=http)
    assert e.value.code == "BAD_TEMPLATE"
    with pytest.raises(BusinessError) as e:
        studio.create_batch_from_web(db, owner, khach.id, [("post", str(i)) for i in range(100, 121)], "AI",
                                     http=http)
    assert e.value.code == "TOO_MANY"
    monkeypatch.setattr(studio, "QUEUE_MAX", 0)
    with pytest.raises(BusinessError) as e:
        studio.create_batch_from_web(db, owner, khach.id, [("post", "8")], "AI", http=http)
    assert e.value.code == "QUEUE_FULL"
    # Nhân viên không duyệt / thay lên web hàng loạt được.
    with pytest.raises(BusinessError) as e:
        studio.batch_action(db, make_user("nhanvien"), "team_ok", [p.id])
    assert e.value.status == 403


def test_ve_loi_thi_ve_lai_ca_lo(db, owner, khach):
    khach.package = "NOI_BO"  # gói đăng nhập CLI chỉ giao việc của khách Nội bộ (Đợt 4)
    db.commit()
    web = ManyWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    _, made, _ = studio.create_batch_from_web(db, owner, khach.id, [("post", "8")], "AI", "MEO", http=http)
    p = made[0]
    assert p.template == "MEO" and p.headline == "Sửa máy in tại Tân Phú"
    # Codex vẽ hỏng thì máy tự thử lại 2 lượt, lượt thứ 3 mới báo lỗi cho người.
    for lan in range(3):
        job = image_jobs.take_jobs(db)[0]
        image_jobs.fail(db, job["id"], "Codex hết lượt")
        db.expire_all()
        p = db.get(MediaProject, p.id)
        assert studio.stage(p)[0] == ("QUEUED" if lan < 2 else "FAILED")
    assert p.ai_tries == 2
    assert studio.batch_action(db, owner, "redraw", [p.id], "tông xanh") == (1, [])
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert [j.status for j in p.image_jobs] == ["QUEUED"] and p.image_jobs[0].note == "tông xanh"
    done, skip = studio.batch_action(db, owner, "redraw", [p.id])  # đang chờ vẽ thì không xếp thêm
    assert done == 0 and skip


def test_trang_bai_tren_web_tick_chon_va_xem_tien_do_lo(browser, db, owner, khach, monkeypatch):
    web = ManyWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    db.add_all([WebItem(client_id=khach.id, kind="post", wp_id=7, title="Nạp mực tại Bình Tân",
                        featured_image="https://tiema.vn/u/bai-dai-dien.jpg"),
                WebItem(client_id=khach.id, kind="post", wp_id=8, title="Sửa máy in tại Tân Phú", featured_image=""),
                WebItem(client_id=khach.id, kind="product", wp_id=5, title="Máy in Brother HL-L2321D",
                        featured_image="https://tiema.vn/u/dai-dien.jpg")])
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{khach.id}/tren-web"
    text = browser.get(page).text
    assert 'value="post:8"' in text and "Làm ảnh đại diện hàng loạt" in text and "Chọn tất cả 1 bài thiếu" in text
    text = browser.get(page + "?thieu=1").text
    assert "Sửa máy in tại Tân Phú" in text and "Nạp mực tại Bình Tân" not in text

    r = browser.submit("/xuong-anh/hang-loat", {"client_id": khach.id, "ids": [], "nguon": "AI"}, page=page)
    assert r.status_code == 303 and "loi=" in r.headers["location"]
    r = browser.submit("/xuong-anh/hang-loat", {"client_id": khach.id, "tat_ca_thieu": "1", "nguon": "AI", "mau": ""},
                       page=page)
    assert r.status_code == 303 and "lo=" in r.headers["location"], r.headers["location"]
    text = browser.get(r.headers["location"]).text
    assert "Lô làm hàng loạt" in text and "Chờ AI vẽ" in text and 'http-equiv="refresh"' in text
    assert "Thay ảnh lên web" in text and "Sửa máy in tại Tân Phú" in text
    text = browser.get("/xuong-anh?khach=%d" % khach.id).text
    assert "Lô làm hàng loạt gần đây" in text

    # Duyệt hàng loạt từ trang danh sách phiếu: báo số phiếu làm được và bỏ qua.
    pid = db.query(MediaProject).filter(MediaProject.batch != "").one().id
    r = browser.submit("/xuong-anh/gui-khach", {"client_id": khach.id, "ids": [pid], "action": "team_ok"},
                       page="/xuong-anh?khach=%d" % khach.id)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert "Bỏ qua 1" in browser.get(r.headers["location"]).text
