from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import content
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.main import app
from app.models import ContentItem

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
AI = "TIÊU ĐỀ: Nạp mực Bình Tân\nMÔ TẢ: Mô tả ngắn\nNỘI DUNG:\n## Mục 1\nNội dung bài."


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def item(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    return content.create_item(db, owner, c.id, "Nạp mực Bình Tân")


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def test_khoa_sai_hoac_chua_bat(api, monkeypatch):
    assert api.get("/ai/viec", headers={"Authorization": "Bearer sai"}).status_code == 401
    assert api.get("/ai/viec").status_code == 401
    monkeypatch.setattr(get_settings(), "ai_worker_key", "")
    assert api.get("/ai/viec", headers=KEY).status_code == 404


def test_nho_codex_viet_tron_vong(api, db, owner, item, browser):
    browser.login("tuan")
    page = f"/bai/{item.id}"
    assert "chưa hỏi việc lần nào" not in browser.get(page).text
    assert browser.submit(f"/bai/{item.id}/nho-codex", {}, page=page).status_code == 303
    html = browser.get(page).text
    assert "Đang chờ Codex nhận việc" in html and "chưa hỏi việc lần nào" in html

    jobs = api.get("/ai/viec", headers=KEY).json()
    assert [j["id"] for j in jobs] == [item.id] and "TIÊU ĐỀ:" in jobs[0]["lenh"]
    assert api.get("/ai/viec", headers=KEY).json() == []  # đã nhận thì không đưa lần nữa
    assert "Codex đang viết" in browser.get(page).text

    r = api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI})
    assert r.status_code == 200 and r.json()["status"] == "DRAFT"
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert it.ai_status is None and it.body.startswith("## Mục 1") and it.meta_description == "Mô tả ngắn"
    assert it.events[0].actor == "Codex (Z2)"
    # Gửi lại lần nữa thì bị từ chối, không ghi đè.
    assert api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI}).status_code == 409


def test_codex_loi_thi_bao_tren_trang(api, db, owner, item, browser):
    content.queue_ai(db, owner, item.id)
    api.get("/ai/viec", headers=KEY)
    api.post(f"/ai/viec/{item.id}/loi", headers=KEY, json={"ly_do": "hết lượt ChatGPT"})
    browser.login("tuan")
    html = browser.get(f"/bai/{item.id}").text
    assert "Codex không viết được: hết lượt ChatGPT" in html and "Nhờ Codex viết" in html


def test_sua_tay_thi_huy_viec_codex(api, db, owner, item):
    content.queue_ai(db, owner, item.id)
    api.get("/ai/viec", headers=KEY)
    content.set_body(db, owner, item.id, pasted=AI)
    assert api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": "khác"}).status_code == 409


def test_bai_da_duyet_trong_luc_cho_thi_bo_viec(api, db, owner, item):
    content.set_body(db, owner, item.id, pasted=AI)
    content.queue_ai(db, owner, item.id)
    content.team_approve(db, owner, item.id)
    assert api.get("/ai/viec", headers=KEY).json() == []
    db.expire_all()
    assert db.get(ContentItem, item.id).ai_status is None
    content.send_to_client(db, owner, item.id)
    with pytest.raises(BusinessError):
        content.queue_ai(db, owner, item.id)  # đang chờ khách thì không nhờ viết lại


def test_dang_viet_qua_lau_thi_dua_lai_hang_cho(api, db, owner, item):
    content.queue_ai(db, owner, item.id)
    api.get("/ai/viec", headers=KEY)
    db.expire_all()
    it = db.get(ContentItem, item.id)
    it.ai_changed_at = datetime.now(timezone.utc) - timedelta(minutes=30)
    db.commit()
    assert [j["id"] for j in api.get("/ai/viec", headers=KEY).json()] == [item.id]


def test_ban_sua_gui_kem_gop_y_khach(db, owner, item):
    content.set_body(db, owner, item.id, pasted=AI)
    content.team_approve(db, owner, item.id)
    token = content.send_to_client(db, owner, item.id).review_token
    content.client_decide(db, token, False, "Anh Nam", "Thêm số hotline")
    prompt = content.build_prompt(db.get(ContentItem, item.id))
    assert "Thêm số hotline" in prompt and "BẢN KHÁCH ĐÃ ĐỌC" in prompt and "Nội dung bài." in prompt


def test_script_tren_z2(monkeypatch):
    from scripts import codex_viet_bai as w
    calls = []

    def fake_call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 1, "ten": "a", "lenh": "viết"}, {"id": 2, "ten": "b", "lenh": "lỗi"}] if method == "GET" else {}

    def fake_codex(lenh, thu_muc):
        if lenh == "lỗi":
            raise RuntimeError("hết lượt")
        return AI
    monkeypatch.setattr(w, "call", fake_call)
    monkeypatch.setattr(w, "hoi_codex", fake_codex)
    monkeypatch.setattr(w, "HOME", __import__("pathlib").Path(__import__("tempfile").mkdtemp()))
    assert w.mot_luot() == 1
    assert ("POST", "/ai/viec/1/tra-loi", {"tra_loi": AI}) in calls
    assert ("POST", "/ai/viec/2/loi", {"ly_do": "hết lượt"}) in calls
