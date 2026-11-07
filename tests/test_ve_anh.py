import base64
import io

import pytest
from PIL import Image

from app import content, image_jobs, images
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import ContentItem, ImageJob, WorkerHeartbeat
from tests.test_anh import _jpeg
from tests.test_noi_dung import AI_RESULT

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def bai(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", phone="0888.304.668", status="ACTIVE",
                                             package="SEO_DIA_PHUONG"))
    save_brand(db, owner, c.id, {"colors": "#0B5CAD", "forbidden": "Không ghi giá", "areas": "Bình Tân"})
    item = content.create_item(db, owner, c.id, "Máy in kẹt giấy liên tục", "FACEBOOK")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    return item


def _png_b64() -> str:
    buf = io.BytesIO()
    Image.open(io.BytesIO(_jpeg())).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_nho_codex_ve_roi_tu_ghep(browser, db, owner, bai):
    browser.login("tuan")
    page = f"/bai/{bai.id}"
    r = browser.post(f"/bai/{bai.id}/anh", follow_redirects=False, data={
        "action": "codex", "template": "MEO", "sizes": ["VUONG", "DOC"], "headline": "5 cách hết kẹt giấy",
        "tag": "Mẹo hay", "show_phone": "1", "note": "máy in laser trắng đen", "csrf": browser.csrf(page)})
    assert r.status_code == 303, r.text
    assert "Đang chờ Codex nhận việc vẽ" in browser.get(page).text
    assert "chưa hỏi việc vẽ ảnh lần nào" in browser.get(page).text
    # Đang có việc chờ thì không nhờ thêm.
    with pytest.raises(BusinessError):
        image_jobs.queue(db, owner, bai.id, "MEO", ["VUONG"], "X")

    assert browser.get("/ai/anh/viec").status_code == 401
    jobs = browser.get("/ai/anh/viec", headers=KEY).json()
    assert len(jobs) == 1 and "image_gen" in jobs[0]["lenh"] and "khổ vuông" in jobs[0]["lenh"]
    assert "máy in laser trắng đen" in jobs[0]["lenh"] and "không có chữ" in jobs[0]["lenh"].lower()
    assert "Khi nào cần nạp mực" in jobs[0]["lenh"]  # vẽ theo nội dung bài
    assert browser.get("/ai/anh/viec", headers=KEY).json() == []  # đã nhận thì không giao lại
    assert db.get(WorkerHeartbeat, image_jobs.WORKER) is not None

    jid = jobs[0]["id"]
    assert browser.post(f"/ai/anh/viec/{jid}/anh", headers=KEY, json={"anh_base64": "khong-phai-anh"}).status_code == 422
    db.expire_all()
    assert db.get(ImageJob, jid).status == "FAILED"


def test_codex_gui_anh_thi_tao_anh_theo_co(browser, db, owner, bai):
    jid = image_jobs.queue(db, owner, bai.id, "UU_DAI", ["VUONG", "NGANG"], "Ưu đãi cuối năm", tag="Tháng 12").id
    jobs = image_jobs.take_jobs(db)
    assert "khổ vuông" in jobs[0]["lenh"]
    r = browser.post(f"/ai/anh/viec/{jid}/anh", headers=KEY, json={"anh_base64": _png_b64()})
    assert r.status_code == 200 and r.json()["so_anh"] == 2
    db.expire_all()
    item = db.get(ContentItem, bai.id)
    assert not item.image_jobs and [i.size for i in item.images] == ["VUONG", "NGANG"]
    assert item.images[0].photo1 == item.images[1].photo1 and item.images[0].created_by == "Codex (Z2)"
    with Image.open(images.path_of(item.images[1].file)) as im:
        assert im.size == (1200, 630)
    assert any("Vẽ ảnh nền xong" in e.action for e in item.events)
    # Gửi lại lần nữa thì báo việc đã xong.
    assert browser.post(f"/ai/anh/viec/{jid}/anh", headers=KEY, json={"anh_base64": _png_b64()}).status_code == 409


def test_khong_ve_mau_can_anh_that_va_khong_ghi_gia(db, owner, bai):
    for tpl in ("SAN_PHAM", "TRUOC_SAU"):
        with pytest.raises(BusinessError) as e:
            image_jobs.queue(db, owner, bai.id, tpl, ["VUONG"], "Máy in")
        assert e.value.code == "NOT_DRAWABLE"
    with pytest.raises(BusinessError):
        image_jobs.queue(db, owner, bai.id, "UU_DAI", ["VUONG"], "Chỉ 99k")


def test_bai_gui_duyet_trong_luc_ve_thi_khong_ghep(browser, db, owner, bai):
    job = image_jobs.queue(db, owner, bai.id, "MEO", ["VUONG"], "Mẹo")
    image_jobs.take_jobs(db)
    content.team_approve(db, owner, bai.id)
    content.send_to_client(db, owner, bai.id)
    r = browser.post(f"/ai/anh/viec/{job.id}/anh", headers=KEY, json={"anh_base64": _png_b64()})
    assert r.status_code == 409
    db.expire_all()
    assert db.get(ImageJob, job.id).status == "FAILED" and not db.get(ContentItem, bai.id).images


def test_codex_bao_loi_va_huy(browser, db, owner, bai):
    jid = image_jobs.queue(db, owner, bai.id, "MEO", ["VUONG"], "Mẹo").id
    image_jobs.take_jobs(db)
    assert browser.post(f"/ai/anh/viec/{jid}/loi", headers=KEY, json={"ly_do": "hết lượt vẽ"}).status_code == 200
    browser.login("tuan")
    page = f"/bai/{bai.id}"
    assert "hết lượt vẽ" in browser.get(page).text
    browser.post(f"/viec-anh/{jid}/huy", data={"csrf": browser.csrf(page)})
    db.expire_all()
    assert db.get(ImageJob, jid) is None
    # Hết lỗi thì nhờ vẽ lại được.
    image_jobs.queue(db, owner, bai.id, "MEO", ["VUONG"], "Mẹo")
