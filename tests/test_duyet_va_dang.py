"""Đợt 1 rút gọn quy trình: khách nội bộ một lần bấm Duyệt và đăng, bài hẹn ngày tự chuyển Đã đăng."""
import json
from datetime import timedelta

import httpx
import pytest

from app import content, web_index
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem
from app.web_publish import today_vn
from tests.test_quet_trung import _wp

AI_RESULT = """TIÊU ĐỀ: Nạp mực máy in tại Bình Tân
MÔ TẢ: Nạp mực máy in tại nhà khu Bình Tân, thợ có mặt trong ngày.
NỘI DUNG:
## Khi nào cần nạp mực

Bản in mờ, có vệt trắng.
"""


@pytest.fixture(autouse=True)
def _bo_qua_quy_tac_anh(monkeypatch):
    """Test này xét luồng duyệt / đăng, không xét ảnh: bỏ qua quy tắc "bài đăng phải có ảnh sát nội dung" (15/12/2026,
    có test riêng ở test_anh_sat_noi_dung.py)."""
    monkeypatch.setattr("app.post_image.require", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def noi_bo(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _wp_publish(log):
    def handler(req: httpx.Request):
        sent = json.loads(req.content or b"{}")
        log.append((req.method, req.url.path, sent))
        return httpx.Response(201, json={"id": 5, "status": sent.get("status", "draft"),
                                         "link": "https://thanhduc.vn/nap-muc"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _draft(db, owner, client, planned=""):
    item = content.create_item(db, owner, client.id, "Nạp mực Bình Tân", "WEB", planned)
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    return item


def test_noi_bo_mot_lan_bam_la_dang_ngay(db, owner, noi_bo):
    item = _draft(db, owner, noi_bo)
    log = []
    item = content.approve_and_publish(db, owner, item.id, http=_wp_publish(log))
    assert item.status == "PUBLISHED" and item.wp_post_id == 5
    assert log[0][1] == "/wp-json/wp/v2/posts" and log[0][2]["status"] == "publish"
    actions = [e.action for e in item.events]
    assert "Duyệt (khách nội bộ)" in actions and "Đăng lên web" in actions


def test_noi_bo_ngay_sau_thi_hen_gio_roi_tu_cap_nhat_da_dang(db, owner, noi_bo):
    later = today_vn() + timedelta(days=3)
    item = _draft(db, owner, noi_bo, later.isoformat())
    log = []
    item = content.approve_and_publish(db, owner, item.id, http=_wp_publish(log))
    assert item.status == "ON_WEB_DRAFT"
    assert log[0][2]["status"] == "future" and log[0][2]["date"] == f"{later.isoformat()}T08:00:00"
    assert "lúc 8:00" in content.publish_when(item, True)
    # Tới ngày WordPress tự đăng: lần lấy lại bài trên web thấy bài 5 đang đăng thì app chuyển Đã đăng.
    item.wp_post_id = 5  # trùng mã bài mẫu trong _wp
    db.commit()
    web_index.sync_client(db, owner, noi_bo.id, http=_wp([]))
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.status == "PUBLISHED" and item.events[0].action == "Đã đăng trên web (tự cập nhật)"


def test_khach_ngoai_van_phai_duyet_hai_lop(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    item = _draft(db, owner, c)
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, owner, item.id)
    assert e.value.code == "NOT_INTERNAL"


def test_bien_tap_khong_tu_duyet_dang(db, owner, noi_bo, make_user):
    item = _draft(db, owner, noi_bo)
    with pytest.raises(BusinessError):
        content.approve_and_publish(db, make_user("lan"), item.id)
    assert db.get(ContentItem, item.id).status == "DRAFT"


def test_nut_duyet_va_dang_tren_trang_bai(browser, db, owner, noi_bo, monkeypatch):
    item = _draft(db, owner, noi_bo)
    browser.login("tuan")
    page = browser.get(f"/bai/{item.id}").text
    assert "Duyệt và đăng" in page and "Nhóm duyệt</button>" not in page and "bài đăng lên web ngay" in page
    calls = []
    monkeypatch.setattr(content, "push_to_web", lambda s, u, i, http=None: calls.append(i))
    r = browser.submit(f"/bai/{item.id}/duyet-dang", {}, page=f"/bai/{item.id}")
    assert r.status_code == 303 and calls == [item.id]
    db.expire_all()
    assert db.get(ContentItem, item.id).status == "APPROVED"
