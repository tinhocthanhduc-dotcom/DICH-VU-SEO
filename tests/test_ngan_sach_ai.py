"""Growth OS Đợt 4 (D4-2): giữ chỗ ngân sách AI, đối soát, trả dư; chặn khách ngoài dùng gói CLI; phí gói phân bổ.

Cổng Đợt 4: năm việc cùng hỏi khi ngân sách chỉ đủ hai thì đúng hai việc được giao."""
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import ai_gate, ai_runs, campaign_ai, campaigns
from app import products as psvc
from app.clients import ClientInput, create_client
from app.db import new_session
from app.main import app
from app.models import AiRun, Budget, BudgetReservation, Campaign, Client, OutboxEvent

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ANSWER = json.dumps({"thong_diep": "In rõ.", "ghi_chu_kpi": "Đếm mã.",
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


def _client(db, owner, name, package="NOI_BO"):
    c = create_client(db, owner, ClientInput(name=name, status="ACTIVE", package=package, weekly_posts="1"))
    c.auto_write = False
    db.commit()
    return c


def _camp(db, owner, client, code):
    p = psvc.save_manual(db, owner, client.id, {"ext_code": code, "name": f"Hộp mực {code}", "model": code})
    camp = campaigns.create(db, owner, client.id, {"name": code, "goal": "DOANH_SO", "start_date": "2027-01-11",
                                                   "end_date": "2027-02-07", "ref_code": f"TD{code}X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB"]}))
    campaign_ai.request(db, owner, camp.id, "claude")
    return camp


@pytest.fixture
def td(db, owner):
    return _client(db, owner, "Thành Đức")


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def _take(api):
    return api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json()


def _budget(db, client_id):
    db.expire_all()
    return db.scalar(select(Budget).where(Budget.client_id == client_id, Budget.period == ai_gate.period_of()))


def test_nam_viec_cung_hoi_khi_ngan_sach_du_hai(db, td):
    """Cổng Đợt 4: năm phiên song song cùng giữ chỗ; khóa dòng ngân sách nên chỉ đúng hai phiên được."""
    ai_gate.set_budget(db, td.id, ai_gate.period_of(), 2, None)
    start = threading.Barrier(5)
    results = []

    def worker(i):
        with new_session() as s:
            client = s.get(Client, td.id)
            start.wait()
            ok = ai_gate.admit(s, client, "VIET_BAI", 1000 + i)
            s.commit()
            results.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, False, True, True]
    b = _budget(db, td.id)
    assert b.reserved_calls == 2 and b.used_calls == 0
    assert len(db.scalars(select(BudgetReservation).where(BudgetReservation.status == "HELD")).all()) == 2
    [ev] = db.scalars(select(OutboxEvent)).all()  # ba phiên bị chặn: một tin báo trong ngày
    assert ev.topic == "AI_CHO" and ev.payload["loai"] == "HET_NGAN_SACH"


def test_giu_cho_doi_soat_va_cho_khi_het(db, owner, td, api):
    ai_gate.set_budget(db, td.id, ai_gate.DEFAULT_PERIOD, 1, None)
    a = _camp(db, owner, td, "A1")
    b = _camp(db, owner, td, "B2")
    [job] = _take(api)  # chỉ đủ một lượt: việc thứ hai nằm chờ
    assert job["id"] == a.id and _take(api) == []
    bud = _budget(db, td.id)
    assert (bud.limit_calls, bud.reserved_calls) == (1, 1)  # tháng này tự tạo theo mức "mọi tháng"
    r = api.post(f"/ai/chien-dich/viec/{a.id}/tra-loi", headers={**KEY, "X-Claim": job["claim"]}, json={"tra_loi": ANSWER})
    assert r.json()["ok"] is True
    bud = _budget(db, td.id)
    assert (bud.used_calls, bud.reserved_calls) == (1, 0)
    res = db.scalar(select(BudgetReservation))
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    assert res.status == "SETTLED" and res.ai_run_id == run.id and res.actual_vnd == 0 and len(run.cache_key) == 64
    assert db.get(Campaign, b.id).ai["status"] == "CHO"
    ai_gate.set_budget(db, td.id, ai_gate.DEFAULT_PERIOD, 3, None)  # nâng trần: việc chờ được giao
    [job2] = _take(api)
    assert job2["id"] == b.id
    # Ngưỡng báo 80%: 2/3 chưa tới; đã có tin hết ngân sách lúc nãy.
    assert [e.payload["loai"] for e in db.scalars(select(OutboxEvent))] == ["HET_NGAN_SACH"]


def test_may_chet_thi_tra_giu_cho(db, owner, td, api):
    ai_gate.set_budget(db, td.id, ai_gate.period_of(), 1, None)
    _camp(db, owner, td, "A1")
    [job] = _take(api)
    run = db.scalar(select(AiRun).where(AiRun.claim_token == job["claim"]))
    run.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    ai_runs.expire(db)
    db.commit()
    bud = _budget(db, td.id)
    assert (bud.used_calls, bud.reserved_calls) == (0, 0)
    assert db.scalar(select(BudgetReservation)).status == "RELEASED"


def test_khach_ngoai_khong_dung_goi_cli(db, owner, td, api):
    ngoai = _client(db, owner, "Tiệm Ngoài", package="SEO_DIA_PHUONG")
    x = _camp(db, owner, ngoai, "X1")
    a = _camp(db, owner, td, "A1")
    jobs = _take(api)
    assert [j["id"] for j in jobs] == [a.id]  # việc khách ngoài không chặn việc khách nội bộ phía sau
    assert db.get(Campaign, x.id).ai["status"] == "CHO"
    assert ai_gate.cli_block_reason(ngoai) and ngoai.id in ai_gate.blocked_client_ids(db)
    ngoai.ai_policy = {"mode": "NOI_BO_CLI"}  # đặt tay cũng không qua được: khách ngoài không bao giờ dùng gói CLI
    db.commit()
    assert ai_gate.cli_block_reason(ngoai)
    with new_session() as s:
        assert ai_gate.admit(s, s.get(Client, ngoai.id), "KE_HOACH_CD", x.id) is False
        s.commit()
    assert any(e.payload["loai"] == "CHO_KEY" for e in db.scalars(select(OutboxEvent)))
    td.ai_policy = {"mode": "BYOK"}  # nội bộ chọn khóa riêng: chưa có máy gọi API thì cũng chờ, không tự về CLI
    db.commit()
    assert "chưa có máy gọi API" in ai_gate.cli_block_reason(td)


def test_phi_goi_phan_bo_theo_luot(db, owner, td):
    other = _client(db, owner, "Tiệm B")
    now = datetime.now(timezone.utc)
    for cid, n in ((td.id, 3), (other.id, 1)):
        for i in range(n):
            db.add(AiRun(client_id=cid, kind="VIET_BAI", ref_id=i, writer="codex", status="DONE", created_at=now))
    db.add(AiRun(client_id=td.id, kind="VIET_BAI", ref_id=9, writer="codex", status="FAILED", error_class="NHAN_LAI",
                 created_at=now))
    db.add(AiRun(client_id=td.id, kind="VIET_BAI", ref_id=8, writer="claude", status="DONE", created_at=now))
    db.commit()
    month = ai_gate.period_of()
    ai_gate.set_fee(db, month, "codex", 400000)
    rep = ai_gate.allocation(db, month)
    by = {r["client_id"]: r for r in rep["rows"]}
    assert by[td.id]["calls"] == {"codex": 3, "claude": 1} and by[td.id]["allocated_vnd"] == 300000
    assert by[other.id]["allocated_vnd"] == 100000
    assert rep["missing_fee"] == ["claude"]  # có lượt claude mà chưa nhập phí: báo thiếu, không coi là 0đ


def test_trang_chi_phi_ai(browser, db, owner, td, make_user):
    ngoai = _client(db, owner, "Tiệm Ngoài", package="SEO_DIA_PHUONG")
    browser.login("tuan")
    page = browser.get("/chi-phi-ai")
    assert page.status_code == 200 and "Chi phí AI" in page.text and "Việc AI đang nằm chờ" in page.text
    r = browser.submit("/chi-phi-ai/ngan-sach", {"client_id": str(td.id), "period": "MAC_DINH", "limit_calls": "200",
                                                 "limit_vnd": "", "alert_pct": "80"}, page="/chi-phi-ai")
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    db.expire_all()
    d = db.scalar(select(Budget).where(Budget.client_id == td.id, Budget.period == "MAC_DINH"))
    assert (d.limit_calls, d.limit_vnd) == (200, None)
    r = browser.submit("/chi-phi-ai/chinh-sach", {"client_id": str(ngoai.id), "mode": "NOI_BO_CLI"}, page="/chi-phi-ai")
    assert "loi=" in r.headers["location"]
    db.expire_all()
    assert db.get(Client, ngoai.id).ai_policy == {}
    r = browser.submit("/chi-phi-ai/phi-goi", {"thang": "2027-01", "codex": "500.000", "claude": ""}, page="/chi-phi-ai")
    assert "thang=2027-01" in r.headers["location"]
    assert "value=\"500000\"" in browser.get("/chi-phi-ai?thang=2027-01").text
    make_user("nhanvien", "editor")
    browser.cookies.clear()
    browser.login("nhanvien")
    assert browser.get("/chi-phi-ai").status_code == 403
