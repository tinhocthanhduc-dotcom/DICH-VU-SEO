"""Máy viết xong tự chèn ảnh Thư viện vào chỗ [ẢNH: ...]; gắn từ khóa khi thêm bài ở Lịch và ở Kế hoạch."""
import pytest
from fastapi.testclient import TestClient

from app import content, inline_images, keywords, markdown, studio
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.main import app
from app.models import ContentItem, Keyword
from tests.test_anh import _jpeg

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
AI = """TIÊU ĐỀ: Nạp mực máy in tại Bình Tân
MÔ TẢ: Nạp mực máy in tại nhà khu Bình Tân, thợ có mặt trong ngày.
NỘI DUNG:
Bản in mờ là dấu hiệu cần nạp mực.

[ẢNH: thợ đang nạp mực hộp mực Brother]

## Thay trục từ

Trục từ mòn làm bản in có vệt đen.

[ẢNH: trục từ máy in Canon bị mòn]

## Giao hàng

[ẢNH: xe máy giao mực tận nơi]
"""


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    return create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="NOI_BO", auto_write="0"))


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def _asset(db, client, desc, status="READY"):
    a = studio.save_raw(db, client.id, "Tuấn", _jpeg(), "ảnh", desc)
    a.kind, a.status, a.description = "GOC", status, desc
    db.commit()
    return a


def test_khop_cho_goi_y(db, khach):
    nap = _asset(db, khach, "Thợ Thành Đức nạp mực hộp mực Brother tại cửa hàng")
    truc = _asset(db, khach, "Trục từ Canon mòn sau 2 năm dùng")
    assert inline_images.match_slot("thợ đang nạp mực hộp mực Brother", [nap, truc]) is nap
    assert inline_images.match_slot("trục từ máy in Canon bị mòn", [nap, truc]) is truc
    assert inline_images.match_slot("xe máy giao mực tận nơi", [nap, truc]) is None  # chung 1 chữ: không chèn bừa
    assert inline_images.match_slot("ảnh minh họa", [nap, truc]) is None


def test_may_viet_xong_tu_chen_anh(api, db, owner, khach):
    nap = _asset(db, khach, "Thợ Thành Đức nạp mực hộp mực Brother tại cửa hàng")
    truc = _asset(db, khach, "Trục từ Canon mòn sau 2 năm dùng")
    _asset(db, khach, "Trục từ Canon mòn bản chưa duyệt", status="DRAFT")
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân")
    content.queue_ai(db, owner, item.id)
    api.get("/ai/viec", headers=KEY)
    assert api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI}).status_code == 200
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert [aid for aid, _ in markdown.image_refs(it.body)] == [nap.id, truc.id]
    assert markdown.image_slots(it.body) == ["xe máy giao mực tận nơi"]  # chỗ không có ảnh hợp: giữ cho người chọn
    assert dict(markdown.image_refs(it.body))[nap.id] == "Thợ Thành Đức nạp mực hộp mực Brother tại cửa hàng"
    assert it.status == "DRAFT" and any("Chèn 2 ảnh Thư viện" in e.action for e in it.events)


def test_nut_tu_chen_khi_thu_vien_co_anh_moi(db, owner, khach, browser):
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân")
    content.set_body(db, owner, item.id, pasted=AI)
    browser.login("tuan")
    page = f"/bai/{item.id}"
    assert "Tự chèn ảnh Thư viện vào 3 chỗ gợi ý" in browser.get(page).text
    r = browser.submit(f"/bai/{item.id}/tu-chen-anh", {}, page=page)
    assert r.status_code == 400 and "Chưa có ảnh nào trong Thư viện khớp" in r.text
    xe = _asset(db, khach, "Xe máy giao mực tận nơi khách")
    assert browser.submit(f"/bai/{item.id}/tu-chen-anh", {}, page=page).status_code == 303
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert [aid for aid, _ in markdown.image_refs(it.body)] == [xe.id] and len(markdown.image_slots(it.body)) == 2
    content.approve_and_publish(db, owner, item.id)  # chưa có kết nối web: chỉ duyệt
    with pytest.raises(BusinessError):
        inline_images.fill_now(db, owner, item.id)  # đã duyệt thì phải đưa về nháp mới sửa


def test_them_bai_o_lich_gan_tu_khoa(db, owner, khach, browser):
    keywords.add_manual(db, owner, khach.id, "nạp mực máy in bình tân\nmáy in cũ giá rẻ")
    kw = db.query(Keyword).filter_by(keyword="nạp mực máy in bình tân").one()
    bo = db.query(Keyword).filter_by(keyword="máy in cũ giá rẻ").one()
    bo.status = "SKIPPED"
    db.commit()
    browser.login("tuan")
    lich = f"/khach-hang/{khach.id}/lich"
    html = browser.get(lich).text
    assert "nạp mực máy in bình tân (mới)" in html and "máy in cũ giá rẻ" not in html
    r = browser.submit(f"{lich}/them", {"title": "", "channel": "WEB", "planned_date": "", "keyword_id": str(kw.id)},
                       page=lich)
    assert r.status_code == 303
    db.expire_all()
    it = db.query(ContentItem).one()
    assert it.keyword_id == kw.id and it.title == "Nạp mực máy in bình tân"
    assert db.get(Keyword, kw.id).status == "CHOSEN"
    r = browser.submit(f"{lich}/them", {"title": "", "channel": "WEB", "planned_date": "", "keyword_id": ""}, page=lich)
    assert r.status_code == 400


def test_tu_khoa_khach_khac_bi_chan(db, owner, khach):
    other = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE", package="SEO_DIA_PHUONG"))
    keywords.add_manual(db, owner, other.id, "sửa máy in quận 6")
    kw = db.query(Keyword).one()
    with pytest.raises(BusinessError):
        content.create_item(db, owner, khach.id, "Bài", keyword_id=kw.id)


def test_doi_tu_khoa_o_ke_hoach(db, owner, khach, browser):
    keywords.add_manual(db, owner, khach.id, "nạp mực bình tân")
    kw = db.query(Keyword).one()
    item = content.create_item(db, owner, khach.id, "Nạp mực tại nhà")
    browser.login("tuan")
    page = f"/bai/{item.id}"
    form = {"title": item.title, "channel": "WEB", "planned_date": "", "request_note": "", "keyword_id": str(kw.id)}
    assert browser.submit(f"/bai/{item.id}/ke-hoach", form, page=page).status_code == 303
    db.expire_all()
    assert db.get(ContentItem, item.id).keyword_id == kw.id
    assert f'value="{kw.id}" selected' in browser.get(page).text
    form["keyword_id"] = ""
    browser.submit(f"/bai/{item.id}/ke-hoach", form, page=page)
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert it.keyword_id is None and any(e.action == "Bỏ gắn từ khóa" for e in it.events)
