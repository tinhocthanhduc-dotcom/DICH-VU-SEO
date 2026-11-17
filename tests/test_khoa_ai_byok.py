"""BYOK (B31): khóa API riêng của khách. Khóa chỉ lưu mã hóa + 4 ký tự cuối; máy gọi API chỉ nhận việc của khách BYOK
có khóa kiểm tra được; khóa lỗi thì việc nằm chờ, không bao giờ lùi về gói đăng nhập; chi phí ghi theo khóa."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import ai_gate, ai_keys, api_worker, campaign_ai, campaigns
from app import products as psvc
from app.ai_providers import ProviderError, Result, scrub
from app.clients import ClientInput, create_client
from app.main import app
from app.models import AiCredential, AiRun, Budget, Campaign, OutboxEvent

SECRET = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-wxyz"
KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ANSWER = json.dumps({"thong_diep": "In rõ.", "ghi_chu_kpi": "Đếm mã.",
                     "lich": [{"tuan": 1, "kenh": "Web", "viec": "Bài giới thiệu"}]}, ensure_ascii=False)


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


class FakeAdapter:
    default_models = {"RE": "claude-haiku-5-5", "VUA": "claude-sonnet-5-5", "MANH": "claude-opus-5-5"}

    def __init__(self, error: ProviderError | None = None):
        self.error = error
        self.calls = []

    def check(self, secret, models):
        assert secret == SECRET
        if self.error:
            raise self.error

    def generate(self, secret, model, prompt, tier, max_tokens, image=None, media_type=""):
        assert secret == SECRET
        self.calls.append((model, tier, max_tokens))
        if self.error:
            raise self.error
        return Result(ANSWER, 10_000, 2_000)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def fake(monkeypatch):
    a = FakeAdapter()
    monkeypatch.setitem(ai_keys.ADAPTERS, "ANTHROPIC", a)
    return a


def _client(db, owner, name, package="SEO_DIA_PHUONG", mode="BYOK"):
    c = create_client(db, owner, ClientInput(name=name, status="ACTIVE", package=package, weekly_posts="1"))
    c.auto_write = False
    c.ai_policy = {"mode": mode} if mode else {}
    db.commit()
    return c


def _camp(db, owner, client, code):
    p = psvc.save_manual(db, owner, client.id, {"ext_code": code, "name": f"Hộp mực {code}", "model": code})
    camp = campaigns.create(db, owner, client.id, {"name": code, "goal": "DOANH_SO", "start_date": "2027-01-11",
                                                   "end_date": "2027-02-07", "ref_code": f"TD{code}X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB"]}))
    campaign_ai.request(db, owner, camp.id, "claude")
    return camp


def _key(db, client, status="OK"):
    cred = ai_keys.add(db, client, "ANTHROPIC", SECRET, "Khóa chính", {})
    cred.status = status
    db.commit()
    return cred


def test_khoa_chi_luu_ma_hoa_va_4_ky_tu_cuoi(db, owner):
    c = _client(db, owner, "Khách A")
    cred = _key(db, c, "CHUA_KIEM")
    assert cred.last4 == "wxyz" and SECRET not in cred.secret_enc and SECRET not in repr(cred)
    assert cred.models == FakeAdapter.default_models
    row = db.execute(text("select * from ai_credentials")).mappings().one()
    assert not any(SECRET in str(v) or SECRET[:20] in str(v) for v in row.values())
    assert ai_keys._secret(cred) == SECRET
    ai_keys.delete(cred)
    db.commit()
    with pytest.raises(ProviderError):
        ai_keys._secret(cred)


def test_loc_khoa_khoi_loi(db):
    assert SECRET not in scrub(f"invalid x-api-key: {SECRET}", SECRET)
    assert SECRET[5:30] not in scrub(f"key {SECRET[5:30]} bad", SECRET)


def test_khach_byok_chua_co_khoa_thi_cho_khong_lui_ve_goi(db, owner, fake):
    c = _client(db, owner, "Khách A")
    camp = _camp(db, owner, c, "A1")
    with TestClient(app) as api:  # máy gói đăng nhập không nhận
        assert api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json() == []
    assert api_worker.run_once(db) == 0 and fake.calls == []
    assert "khóa API" in ai_gate.waiting_reason(db, c)
    _key(db, c, "CHUA_KIEM")  # chưa kiểm tra: vẫn chưa dùng
    assert api_worker.run_once(db) == 0
    db.expire_all()
    assert db.get(Campaign, camp.id).ai["status"] == "CHO"


def test_may_api_chay_viec_va_ghi_chi_phi_theo_khoa(db, owner, fake):
    c = _client(db, owner, "Khách A")
    cred = _key(db, c)
    ai_keys.set_price(db, "ANTHROPIC", "claude-opus-5-5", 100_000, 500_000, date(2026, 1, 1))
    ai_gate.set_budget(db, c.id, ai_gate.DEFAULT_PERIOD, None, 1_000_000)
    camp = _camp(db, owner, c, "A1")
    assert api_worker.run_once(db) == 1
    assert fake.calls == [("claude-opus-5-5", "MANH", ai_keys.MAX_OUT["KE_HOACH_CD"])]
    db.expire_all()
    run = db.scalar(select(AiRun).where(AiRun.kind == "KE_HOACH_CD"))
    assert (run.status, run.provider, run.credential_id, run.writer) == ("DONE", "API", cred.id, "api")
    assert (run.tokens_in, run.tokens_out, run.cost_vnd) == (10_000, 2_000, 2_000)  # 10k×100k/1tr + 2k×500k/1tr
    b = db.scalar(select(Budget).where(Budget.client_id == c.id, Budget.period == ai_gate.period_of()))
    assert (b.used_calls, b.spent_vnd, b.reserved_vnd) == (1, 2_000, 0)
    assert db.get(Campaign, camp.id).ai["status"] not in ("CHO", "DANG")


def test_khoa_loi_thi_danh_dau_va_bao_khong_chuyen_khoa(db, owner, fake):
    c = _client(db, owner, "Khách A")
    cred = _key(db, c)
    camp = _camp(db, owner, c, "A1")
    fake.error = ProviderError("KEY_LOI", "Khóa bị từ chối: invalid x-api-key")
    assert api_worker.run_once(db) == 0
    db.expire_all()
    assert db.get(AiCredential, cred.id).status == "LOI"
    run = db.scalar(select(AiRun).where(AiRun.kind == "KE_HOACH_CD"))
    assert (run.status, run.error_class) == ("FAILED", "CAN_NGUOI")
    kinds = [e.payload.get("loai") for e in db.scalars(select(OutboxEvent))]
    assert "CHO_KEY" in kinds
    # Bấm viết lại: khóa đang lỗi nên không ai nhận, kể cả máy gói đăng nhập.
    campaign_ai.request(db, owner, camp.id, "claude")
    fake.error, fake.calls = None, []
    assert api_worker.run_once(db) == 0 and fake.calls == []
    with TestClient(app) as api:
        assert api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json() == []


def test_tran_tien_ma_chua_co_don_gia_thi_cho(db, owner, fake):
    c = _client(db, owner, "Khách A")
    _key(db, c)
    ai_gate.set_budget(db, c.id, ai_gate.DEFAULT_PERIOD, None, 500_000)
    _camp(db, owner, c, "A1")
    assert api_worker.run_once(db) == 0 and fake.calls == []
    kinds = [e.payload.get("loai") for e in db.scalars(select(OutboxEvent))]
    assert "THIEU_DON_GIA" in kinds


def test_khach_noi_bo_dung_goi_khong_vao_lan_api(db, owner, fake):
    td = _client(db, owner, "Thành Đức", package="NOI_BO", mode="")
    _key(db, td)  # có khóa nhưng chính sách là gói đăng nhập
    _camp(db, owner, td, "T1")
    assert api_worker.run_once(db) == 0 and fake.calls == []
    with TestClient(app) as api:
        assert len(api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json()) == 1


def test_ban_thu_khong_goi_nha_cung_cap(db, owner, fake, monkeypatch):
    c = _client(db, owner, "Khách A")
    cred = _key(db, c, "CHUA_KIEM")
    _camp(db, owner, c, "A1")
    monkeypatch.setattr("app.config.Settings.is_staging", property(lambda self: True))
    assert api_worker.run_once(db) == 0
    with pytest.raises(Exception):
        ai_keys.check(db, cred)
    assert fake.calls == []


def test_kiem_tra_khoa(db, owner, fake):
    c = _client(db, owner, "Khách A")
    cred = _key(db, c, "CHUA_KIEM")
    assert ai_keys.check(db, cred) and cred.status == "OK"
    fake.error = ProviderError("HET_HAN_MUC", "Tài khoản hết tiền")
    assert not ai_keys.check(db, cred) and cred.status == "HET_HAN_MUC"


def test_trang_khoa_ai(browser, db, owner, make_user, fake):
    c = _client(db, owner, "Khách A")
    make_user("nhanvien")
    browser.login("nhanvien")
    assert browser.get("/khoa-ai").status_code == 403
    browser.cookies.clear()
    browser.login("tuan")
    r = browser.submit("/khoa-ai/them", {"client_id": str(c.id), "provider": "ANTHROPIC", "secret": SECRET,
                                         "label": "Khóa chính"}, page="/khoa-ai")
    assert r.status_code == 303 and "loi=" not in r.headers["location"]
    cred = db.scalar(select(AiCredential).where(AiCredential.client_id == c.id))
    page = browser.get("/khoa-ai").text
    assert "…wxyz" in page and SECRET not in page and SECRET[:-4] not in page
    r = browser.submit("/khoa-ai/kiem-tra", {"client_id": str(c.id), "cred_id": str(cred.id)}, page="/khoa-ai")
    db.expire_all()
    assert db.get(AiCredential, cred.id).status == "OK"
    other = _client(db, owner, "Khách B")  # khóa của khách A không thao tác được qua khách B
    r = browser.submit("/khoa-ai/tat", {"client_id": str(other.id), "cred_id": str(cred.id)}, page="/khoa-ai")
    db.expire_all()
    assert db.get(AiCredential, cred.id).status == "OK"
    r = browser.submit("/khoa-ai/xoa", {"client_id": str(c.id), "cred_id": str(cred.id), "chac": "1"}, page="/khoa-ai")
    db.expire_all()
    assert db.get(AiCredential, cred.id).secret_enc == ""
    for path in ("/khoa-ai", "/chi-phi-ai", "/dieu-hanh"):
        assert SECRET not in browser.get(path).text
