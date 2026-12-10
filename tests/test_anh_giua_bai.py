"""Tự vẽ ảnh giữa bài: chỗ [ẢNH: ...] Thư viện không có ảnh khớp thì nhờ Codex vẽ (tối đa 2), vẽ xong chèn đúng chỗ."""
import base64

import pytest
from fastapi.testclient import TestClient

from app import content, image_jobs, markdown
from app.clients import ClientInput, create_client
from app.main import app
from app.models import ContentItem, ImageJob, MediaAsset
from tests.test_anh import _jpeg
from tests.test_tu_chen_anh import AI, KEY, _asset


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    return create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="NOI_BO", auto_write="1"))


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def _write(api, db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân")
    api.get("/ai/viec", headers=KEY)
    assert api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI}).status_code == 200
    db.expire_all()
    return db.get(ContentItem, item.id)


def test_cho_trong_tu_nho_ve_toi_da_2(api, db, owner, khach):
    nap = _asset(db, khach, "Thợ Thành Đức nạp mực hộp mực Brother tại cửa hàng")
    it = _write(api, db, owner, khach)
    assert [aid for aid, _ in markdown.image_refs(it.body)] == [nap.id]    # chỗ 1 lấy ảnh Thư viện khớp
    slots = sorted(j.slot for j in it.image_jobs if j.slot)
    assert slots == ["trục từ máy in Canon bị mòn", "xe máy giao mực tận nơi"]
    assert any(not j.slot for j in it.image_jobs)                          # ảnh đại diện vẫn nhờ vẽ như cũ
    job = next(j for j in it.image_jobs if j.slot)
    assert job.template == "GIU_NGUYEN" and "TUYỆT ĐỐI không có chữ" in image_jobs.build_prompt(it, job)


def test_ve_xong_chen_dung_cho(api, db, owner, khach):
    it = _write(api, db, owner, khach)
    job = next(j for j in it.image_jobs if j.slot == "trục từ máy in Canon bị mòn")
    job.status = "RUNNING"
    db.commit()
    image_jobs.submit(db, job.id, base64.b64encode(_jpeg()).decode())
    db.expire_all()
    it = db.get(ContentItem, it.id)
    [(aid, alt)] = markdown.image_refs(it.body)
    a = db.get(MediaAsset, aid)
    assert alt == "trục từ máy in Canon bị mòn" and a.client_id == khach.id and "trục từ" in a.description
    assert "trục từ máy in Canon bị mòn" not in markdown.image_slots(it.body)
    assert db.get(ImageJob, job.id) is None and it.status == "DRAFT"


def test_bai_san_pham_khong_ve(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Máy in HP 108w")
    item.body, item.product_ref = AI, "product:5"
    assert image_jobs.auto_slots(item) == []


def test_loi_dan_ve_that_sat_bai_khong_bat_buoc_nguoi(db, owner, khach):
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân")
    item.body = AI
    job = ImageJob(template="MEO", sizes=["NGANG"], headline="Nạp mực", slot="")
    lenh = image_jobs.build_prompt(item, job)
    assert "chậu cây nhỏ" in lenh and "Không bắt buộc có người" in lenh and "bám sát nội dung bài" in lenh
    assert "chụp nhanh bằng điện thoại" in lenh and "không ánh sáng studio" in lenh  # 10/12/2026: bớt kiểu AI
