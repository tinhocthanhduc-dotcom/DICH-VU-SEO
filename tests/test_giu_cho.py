"""Growth OS Đợt 4 (D4-1): giữ chỗ việc AI, báo sống, chặn kết quả trễ, phân loại lỗi, hộp thư ra.

Có cả test lỗi của cổng Đợt 4: tắt máy giữa chừng (máy khác nhận lại), mất mạng khi báo sống."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import ai_runs, campaign_ai, campaigns, outbox
from app import products as psvc
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.main import app
from app.models import AiRun, Campaign, OutboxEvent
from scripts import may_ai

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
N8N = {"Authorization": "Bearer khoa-n8n-test"}
ANSWER = json.dumps({"thong_diep": "Hộp mực in rõ.", "ghi_chu_kpi": "Đếm mã.",
                     "lich": [{"tuan": 1, "kenh": "Web", "viec": "Bài giới thiệu"}]}, ensure_ascii=False)


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def camp(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    c.auto_write = False
    db.commit()
    p = psvc.save_manual(db, owner, c.id, {"ext_code": "TD-0045", "name": "Hộp mực HP 136X", "model": "136X",
                                           "sale_price": "1250000"})
    camp = campaigns.create(db, owner, c.id, {"name": "136X", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                              "end_date": "2027-02-07", "ref_code": "TD136X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB"]}))
    campaign_ai.request(db, owner, camp.id, "claude")
    return camp


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def _take(api):
    [job] = api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json()
    assert len(job["claim"]) == 32
    return job


def _submit(api, cid, claim):
    return api.post(f"/ai/chien-dich/viec/{cid}/tra-loi", headers={**KEY, "X-Claim": claim}, json={"tra_loi": ANSWER})


def _plans(db, cid):
    db.expire_all()
    return campaigns.latest_plan(db, db.get(Campaign, cid))


def test_tra_ket_qua_kem_dung_claim(db, camp, api):
    job = _take(api)
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    assert run.status == "RUNNING" and run.lease_until > datetime.now(timezone.utc) and run.attempt == 1
    r = _submit(api, camp.id, "sai" * 10)
    assert r.status_code == 409 and _plans(db, camp.id) is None  # claim lạ: không đụng việc gốc
    assert _submit(api, camp.id, job["claim"]).json()["ok"] is True
    db.expire_all()
    assert db.get(AiRun, run.id).status == "DONE" and _plans(db, camp.id).made_by == "Giám đốc AI (claude)"


def test_tat_may_giua_chung_may_khac_nhan_lai(db, camp, api):
    """Cổng Đợt 4: máy A nhận việc rồi chết; quá hạn treo, máy B nhận lại. Kết quả trễ của A bị từ chối, của B được nhận."""
    a = _take(api)
    c = db.get(Campaign, camp.id)
    c.ai = {**c.ai, "changed": (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()}  # A treo quá 30 phút
    db.commit()
    b = _take(api)
    assert a["claim"] != b["claim"]
    db.expire_all()
    old = db.scalar(select(AiRun).where(AiRun.claim_token == a["claim"]))
    assert old.status == "FAILED" and old.error_class == "NHAN_LAI"
    assert db.scalar(select(AiRun).where(AiRun.claim_token == b["claim"])).attempt == 2
    late = _submit(api, camp.id, a["claim"])
    assert late.status_code == 409 and "lượt khác" in late.json()["message"]
    assert _plans(db, camp.id) is None
    assert api.post("/ai/giu-cho", headers={**KEY, "X-Claim": a["claim"]}).status_code == 409  # A báo sống: bị từ chối
    assert _submit(api, camp.id, b["claim"]).json()["ok"] is True
    assert _plans(db, camp.id) is not None


def test_het_han_giu_cho_thi_bo_ket_qua(db, camp, api):
    job = _take(api)
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    run.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    r = _submit(api, camp.id, job["claim"])
    assert r.status_code == 409 and "Hết hạn giữ chỗ" in r.json()["message"]
    db.expire_all()
    assert db.get(AiRun, run.id).error_class == "MAT_GIU_CHO" and _plans(db, camp.id) is None


def test_bao_song_gia_han(db, camp, api):
    job = _take(api)
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=30)
    db.commit()
    r = api.post("/ai/giu-cho", headers={**KEY, "X-Claim": job["claim"]})
    assert r.json()["ok"] is True
    db.expire_all()
    assert db.get(AiRun, run.id).lease_until > datetime.now(timezone.utc) + timedelta(minutes=9)
    assert api.post("/ai/giu-cho", headers={**KEY, "X-Claim": "khong-co"}).status_code == 409
    assert api.post("/ai/giu-cho", headers={"X-Claim": job["claim"]}).status_code == 401  # vẫn cần khóa máy


def test_may_ban_cu_khong_gui_claim_van_nhan(db, camp, api):
    _take(api)
    r = api.post(f"/ai/chien-dich/viec/{camp.id}/tra-loi", headers=KEY, json={"tra_loi": ANSWER})
    assert r.json()["ok"] is True


@pytest.mark.parametrize("reason,cls", [
    ("claude thoát mã 1: Claude AI usage limit reached", "HET_LUOT"),
    ("codex thoát mã 1: 429 Too Many Requests", "HET_LUOT"),
    ("claude thoát mã 1: Invalid API key · Please run /login", "CAN_NGUOI"),
    ("Không thấy lệnh codex trên máy chủ.", "CAN_NGUOI"),
    ("claude chạy quá 600 giây", "TAM_THOI"),
    ("codex thoát mã 1: stream error: connection reset", "TAM_THOI"),
    ("Kết quả lạ", "MAY_LOI"),
])
def test_phan_loai_loi(reason, cls):
    assert ai_runs.classify(reason) == cls


def test_loi_can_nguoi_vao_hop_thu_mot_lan_moi_ngay(db, camp, api, monkeypatch):
    job = _take(api)
    r = api.post(f"/ai/chien-dich/viec/{camp.id}/loi", headers={**KEY, "X-Claim": job["claim"]},
                 json={"ly_do": "claude thoát mã 1: usage limit reached"})
    assert r.json()["ok"] is True
    db.expire_all()
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    assert run.status == "FAILED" and run.error_class == "HET_LUOT"
    [ev] = db.scalars(select(OutboxEvent)).all()
    assert ev.topic == "AI_LOI" and ev.client_id == camp.client_id and ev.payload["may"] == "claude"
    # Cùng loại lỗi, cùng máy, cùng ngày: không báo thêm.
    db.expire_all()
    campaign_ai.request(db, _owner(db), camp.id, "claude")
    job2 = _take(api)
    api.post(f"/ai/chien-dich/viec/{camp.id}/loi", headers={**KEY, "X-Claim": job2["claim"]},
             json={"ly_do": "usage limit reached again"})
    assert len(db.scalars(select(OutboxEvent)).all()) == 1
    # Lỗi tạm thời không báo.
    db.expire_all()
    campaign_ai.request(db, _owner(db), camp.id, "claude")
    job3 = _take(api)
    api.post(f"/ai/chien-dich/viec/{camp.id}/loi", headers={**KEY, "X-Claim": job3["claim"]},
             json={"ly_do": "claude chạy quá 600 giây"})
    assert len(db.scalars(select(OutboxEvent)).all()) == 1


def _owner(db):
    from app.models import User
    return db.scalar(select(User).where(User.username == "tuan"))


@pytest.fixture
def n8n_key(monkeypatch):
    monkeypatch.setenv("SEO_N8N_KEY", "khoa-n8n-test")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("SEO_N8N_KEY")
    get_settings.cache_clear()


def test_hop_thu_cho_n8n_gui_it_nhat_mot_lan(db, camp, n8n_key):
    outbox.add(db, "AI_LOI", {"may": "codex", "viec": "Viết bài", "loai": "Hết lượt gói", "loi": "usage limit"},
               client_id=camp.client_id, dedupe_key="k1")
    outbox.add(db, "AI_LOI", {"may": "codex"}, dedupe_key="k1")  # trùng: bỏ
    db.rollback()  # giao dịch của người gọi bị hủy: tin cũng mất
    assert db.scalars(select(OutboxEvent)).all() == []
    outbox.add(db, "AI_LOI", {"may": "codex", "viec": "Viết bài", "loai": "Hết lượt gói", "loi": "usage limit"},
               client_id=camp.client_id, dedupe_key="k1")
    db.commit()
    with TestClient(app) as api:
        assert api.get("/n8n/hop-thu", headers={"Authorization": "Bearer sai"}).status_code == 401
        first = api.get("/n8n/hop-thu", headers=N8N).json()
        assert first["co_tin"] and "Máy codex (Viết bài)" in first["tin"] and len(first["ma"]) == 1
        again = api.get("/n8n/hop-thu", headers=N8N).json()  # chưa báo đã gửi (Zalo lỗi): lần sau vẫn còn
        assert again["ma"] == first["ma"]
        assert api.post("/n8n/hop-thu/da-gui", headers=N8N, json={"ma": first["ma"]}).json()["da_gui"] == 1
        assert api.get("/n8n/hop-thu", headers=N8N).json() == {"co_tin": False, "tin": "", "ma": []}


def test_tin_hong_bo_sau_nhieu_lan(db, n8n_key):
    outbox.add(db, "AI_LOI", {"may": "codex"})
    db.commit()
    for _ in range(outbox.MAX_ATTEMPTS):
        assert outbox.take(db)["co_tin"]
    assert outbox.take(db)["co_tin"] is False
    assert db.scalar(select(OutboxEvent)).status == "BO"


# ---------- Phía máy trên Z2 ----------

def test_may_gui_claim_va_bao_song_khi_mat_mang(monkeypatch, tmp_path):
    """Cổng Đợt 4: mạng mất lúc báo sống thì máy chỉ ghi log, phút sau báo lại; app nói 409 thì bỏ việc còn lại."""
    monkeypatch.setattr(may_ai, "HOME", tmp_path)
    calls = []
    beats = iter([may_ai.LoiApp(0, "mất mạng"), None, may_ai.LoiApp(409, "đã giao lại")])  # các nhịp của việc 2

    def fake_call(method, path, body=None, claim=""):
        calls.append((method, path, claim))
        if method == "GET":
            return [{"id": 1, "lenh": "a", "claim": "c1"}, {"id": 2, "lenh": "b", "claim": "c2"}]
        if path == "/ai/giu-cho" and claim == "c2":
            e = next(beats)
            if e:
                raise e
        return {"ok": True}

    def fake_hoi(lenh, thu_muc, anh=None):
        if lenh == "a":  # việc 1 chạy lâu: ba nhịp báo sống cho việc 2 đang xếp hàng
            for _ in range(3):
                giu_ref[0].bao_mot_lan()
        return "xong " + lenh

    giu_ref = [None]
    real = may_ai.GiuCho

    class Spy(real):
        def __enter__(self):
            giu_ref[0] = self
            return self  # không chạy luồng thật trong test

    monkeypatch.setattr(may_ai, "call", fake_call)
    monkeypatch.setattr(may_ai, "GiuCho", Spy)
    monkeypatch.setattr(may_ai, "hoi_claude", fake_hoi)
    assert may_ai._viec_co_anh("/ai/chien-dich/viec", "claude", "kế hoạch") == 1
    sent = [(p, c) for m, p, c in calls if m == "POST" and p != "/ai/giu-cho"]
    assert sent == [("/ai/chien-dich/viec/1/tra-loi", "c1")]  # việc 2 mất giữ chỗ: không làm, không gửi
    assert "c2" in giu_ref[0].mat


def test_workflow_hop_thu_hop_le():
    path = os.path.join(os.path.dirname(__file__), "..", "deploy", "n8n", "hop-thu.json")
    wf = json.load(open(path, encoding="utf-8"))
    names = {n["name"] for n in wf["nodes"]}
    assert set(wf["connections"]) <= names and len({n["id"] for n in wf["nodes"]}) == len(wf["nodes"])
    for links in wf["connections"].values():
        assert all(c["node"] in names for branch in links["main"] for c in branch)
    text = json.dumps(wf)
    assert "/n8n/hop-thu" in text and "/n8n/hop-thu/da-gui" in text and wf["active"] is False
