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
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG", auto_write="0"))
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


def test_bam_viet_bai_tron_vong(api, db, owner, item, browser):
    browser.login("tuan")
    page = f"/bai/{item.id}"
    assert "chưa hỏi việc lần nào" not in browser.get(page).text
    assert browser.submit(f"/bai/{item.id}/nho-may", {"writer": ""}, page=page).status_code == 303
    html = browser.get(page).text
    assert "Đang chờ Codex trên Z2 nhận việc" in html and "chưa hỏi việc lần nào" in html

    jobs = api.get("/ai/viec", headers=KEY).json()
    assert [j["id"] for j in jobs] == [item.id] and "TIÊU ĐỀ:" in jobs[0]["lenh"]
    assert api.get("/ai/viec", headers=KEY).json() == []  # đã nhận thì không đưa lần nữa
    assert "Codex trên Z2 đang viết" in browser.get(page).text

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
    assert "Lần trước Codex trên Z2 không viết được: hết lượt ChatGPT" in html and "Viết bài" in html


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
    from scripts import may_ai as w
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
    assert w.mot_luot("codex") == 1
    assert calls[0] == ("GET", "/ai/viec?may=codex", None)
    assert ("POST", "/ai/viec/1/tra-loi", {"tra_loi": AI}) in calls
    assert ("POST", "/ai/viec/2/loi", {"ly_do": "hết lượt"}) in calls


def test_khong_con_tu_chep_sang_chatgpt(db, owner, item, browser):
    browser.login("tuan")
    html = browser.get(f"/bai/{item.id}").text
    assert "tự chép" not in html and "dan-ai" not in html
    assert 'name="writer"' in html and "Claude trên Z2" in html
    assert browser.submit(f"/bai/{item.id}/dan-ai", {"pasted": AI}, page=f"/bai/{item.id}").status_code in (404, 405)


def test_bai_moi_tu_vao_hang_cho_theo_may_cua_khach(api, db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE", package="SEO_DIA_PHUONG",
                                             ai_writer="CLAUDE"))
    it = content.create_item(db, owner, c.id, "Sửa máy in quận 6")
    assert it.ai_status == "QUEUED" and content.writer_of(it) == "CLAUDE"
    assert api.get("/ai/viec?may=codex", headers=KEY).json() == []  # Codex không nhận bài của Claude
    jobs = api.get("/ai/viec?may=claude", headers=KEY).json()
    assert [j["id"] for j in jobs] == [it.id]
    api.post(f"/ai/viec/{it.id}/tra-loi", headers=KEY, json={"tra_loi": AI})
    db.expire_all()
    it = db.get(ContentItem, it.id)
    assert it.status == "DRAFT" and it.events[1].actor == "Claude (Z2)"
    # Viết xong bài web chưa có ảnh: tự nhờ Codex vẽ ảnh đại diện (Claude không vẽ được).
    assert it.events[0].action == "Nhờ Codex vẽ ảnh đại diện"
    assert [(j.template, j.sizes, j.status) for j in it.image_jobs] == [("MEO", ["NGANG"], "QUEUED")]
    assert content.worker_seen(db, "CLAUDE") is not None


def test_tat_tu_dong_thi_bai_moi_cho_bam(db, owner, item):
    assert item.ai_status is None


def test_chon_may_rieng_cho_tung_bai(api, db, owner, item):
    content.queue_ai(db, owner, item.id, "CLAUDE")  # khách mặc định Codex, bài này nhờ Claude
    assert api.get("/ai/viec?may=codex", headers=KEY).json() == []
    assert [j["id"] for j in api.get("/ai/viec?may=claude", headers=KEY).json()] == [item.id]
    with pytest.raises(BusinessError):
        content.queue_ai(db, owner, item.id, "GPT")


def test_ten_may_sai(api):
    assert api.get("/ai/viec?may=gpt", headers=KEY).status_code == 400


def test_form_khach_chon_may_viet(db, owner, browser):
    browser.login("tuan")
    r = browser.submit("/khach-hang/moi", {"name": "Tiệm C", "status": "ACTIVE", "package": "SEO_DIA_PHUONG",
                                           "ai_writer": "CLAUDE", "auto_write": "0"}, page="/khach-hang/moi")
    assert r.status_code == 303
    from app.models import Client
    c = db.query(Client).filter_by(name="Tiệm C").one()
    assert c.ai_writer == "CLAUDE" and c.auto_write is False


def test_script_claude_bo_khoa_api(monkeypatch, tmp_path):
    from scripts import may_ai as w
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return __import__("subprocess").CompletedProcess(cmd, 0, stdout=AI, stderr="")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("SEO_CLAUDE_BIN", "/bin/true")
    monkeypatch.setattr(w.subprocess, "run", fake_run)
    assert w.hoi_claude("viết", tmp_path) == AI
    assert seen["cmd"][:2] == ["/bin/true", "-p"] and "ANTHROPIC_API_KEY" not in seen["env"]


def test_script_ten_cu_van_chay_codex(monkeypatch):
    from scripts import may_ai as w
    got = []
    monkeypatch.setattr(w, "main", lambda argv=None: got.append(argv) or 0)
    import runpy
    import sys
    monkeypatch.setitem(sys.modules, "may_ai", w)
    with pytest.raises(SystemExit):
        runpy.run_path("scripts/codex_viet_bai.py", run_name="__main__")
    assert got == [["--may", "codex"]]
