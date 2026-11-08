"""Đợt 2: n8n lấy tóm tắt việc chờ để nhắn Zalo. Chỉ đọc, có khóa riêng."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import content, n8n_api
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.main import app

AI = "TIÊU ĐỀ: Nạp mực Bình Tân\nMÔ TẢ: x\nNỘI DUNG:\nBài."


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SEO_N8N_KEY", "khoa-n8n-test")
    get_settings.cache_clear()
    yield {"Authorization": "Bearer khoa-n8n-test"}
    monkeypatch.delenv("SEO_N8N_KEY")
    get_settings.cache_clear()


def test_khong_co_viec_thi_khong_nhan(db, owner):
    assert n8n_api.summary(db, "https://app") == {"so_viec": 0, "co_tin": False, "tin": ""}


def test_tom_tat_bai_cho_duyet_kem_link(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    items = []
    for n in range(7):
        it = content.create_item(db, owner, c.id, f"Bài số {n}")
        content.set_body(db, owner, it.id, pasted=AI)
        items.append(it)
    out = n8n_api.summary(db, "https://app")
    assert out["co_tin"] and out["so_viec"] >= 7
    assert "Chờ anh duyệt (7):" in out["tin"] and f"https://app/bai/{items[0].id}" in out["tin"]
    assert "và 2 bài khác" in out["tin"] and out["tin"].endswith("Mở app: https://app/")


def test_cong_can_dung_khoa(db, owner, key):
    with TestClient(app) as api:
        assert api.get("/n8n/viec-cho").status_code == 401
        assert api.get("/n8n/viec-cho", headers={"Authorization": "Bearer sai"}).status_code == 401
        r = api.get("/n8n/viec-cho", headers=key)
        assert r.status_code == 200 and r.json()["co_tin"] is False


def test_tat_khi_chua_dat_khoa(db):
    get_settings.cache_clear()
    with TestClient(app) as api:
        assert api.get("/n8n/viec-cho", headers={"Authorization": "Bearer x"}).status_code == 404


def test_workflow_n8n_hop_le():
    path = os.path.join(os.path.dirname(__file__), "..", "deploy", "n8n", "nhan-viec-cho-duyet.json")
    wf = json.load(open(path, encoding="utf-8"))
    names = {n["name"] for n in wf["nodes"]}
    assert set(wf["connections"]) <= names
    for links in wf["connections"].values():
        assert all(c["node"] in names for branch in links["main"] for c in branch)
    assert wf["settings"]["timezone"] == "Asia/Ho_Chi_Minh" and wf["active"] is False
    # n8n chỉ gọi cổng đọc của app, không có lệnh nào tới cổng duyệt/đăng.
    text = json.dumps(wf)
    assert "/n8n/viec-cho" in text and "duyet-dang" not in text and "len-web" not in text
