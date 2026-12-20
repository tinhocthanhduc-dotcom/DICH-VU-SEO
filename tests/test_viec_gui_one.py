"""Gửi hàng việc chờ của app sang ONE thành Việc (11/12/2026): danh sách đầy đủ, không gửi nội dung khách."""
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import one_tasks, ops_center
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError

KEY = "one_app_" + "k" * 43
NOW = datetime(2027, 1, 12, 2, 0, tzinfo=timezone.utc)  # 09:00 giờ VN


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    return c


def card(client, kind, i, **kw):
    base = dict(kind=kind, id=i, client=client, title=f"{kind} {i}", preview="Chị Lan 0912345678 hỏi giá mực",
                url=f"/bai/{i}", since=NOW - timedelta(days=2))
    return ops_center.QueueCard(**(base | kw))


class FakeOne:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.sent = status, body, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ext/v1/task-decisions/take":  # ONE cũ chưa có duyệt trên ONE (ADR-0009 chỗ 7)
            return httpx.Response(404)
        assert request.method == "POST" and request.url.path == "/ext/v1/tasks/sync"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        import json
        self.sent.append(json.loads(request.content))
        return httpx.Response(self.status, json=self.body if self.body is not None else
                              {"opened": 1, "kept": 0, "closed": 0, "open": 1})


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {KEY}"})


def test_danh_sach_gui_one(db, td, monkeypatch):
    auto = NOW + timedelta(hours=5)
    cards = [card(td, "BAI", 1, planned=date(2027, 1, 13)), card(td, "PHIEU", 2, auto_due=auto, url="/xuong-anh/2"),
             card(td, "KE_HOACH", 3, url="/chien-dich/3"), card(td, "PHIEU", 4, need_owner="chuyển hướng 301"),
             card(td, "KHACH_HOI", 5), card(td, "BINH_LUAN", 6, url="/khach-hang/1/facebook#bl-6"),
             card(td, "DANH_GIA", 7, url="//evil.example/x"), card(td, "BAI", 8, planned=date(2027, 1, 1))]
    seen = {}

    def fake_queue(session, clients, now, user=None, limit=60):
        seen.update(clients=[c.id for c in clients], user=user, limit=limit)
        return cards
    monkeypatch.setattr(ops_center, "queue", fake_queue)
    listed, complete = one_tasks.items(db, td, NOW)
    assert complete is True
    got = {i["id"]: i for i in listed}
    assert seen == {"clients": [td.id], "user": None, "limit": one_tasks.MAX_ITEMS + 1}
    assert "KHACH_HOI:5" not in got  # khách hỏi ghi ở ONE rồi
    assert got["BAI:1"]["due_at"] == "2027-01-13T10:00:00+00:00"  # 17:00 giờ VN ngày đăng
    assert got["PHIEU:2"]["due_at"] == auto.isoformat() and got["PHIEU:2"]["path"] == "/xuong-anh/2"
    assert got["BAI:8"]["due_at"] is None  # quá ngày đăng: ONE tự đặt hạn 24 giờ
    assert [k for k, v in got.items() if v["owner_needed"]] == ["KE_HOACH:3", "PHIEU:4"]
    assert got["BINH_LUAN:6"]["path"] == "/khach-hang/1/facebook#bl-6"
    assert got["DANH_GIA:7"]["path"] == "/"  # đường dẫn lạ không gửi đi
    for i in got.values():  # không gửi nội dung khách
        assert set(i) == {"id", "kind", "title", "path", "due_at", "owner_needed"}
        assert "0912345678" not in str(i)


def test_gui_va_ghi_so_dem(db, td, monkeypatch):
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [card(td, "BAI", 1)])
    fake = FakeOne()
    assert one_tasks.run(db, _http(fake), NOW) == {"opened": 1, "kept": 0, "closed": 0, "open": 1}
    assert [i["id"] for i in fake.sent[0]["items"]] == ["BAI:1"] and fake.sent[0]["complete"] is True
    assert one_tasks.summary({"opened": 1, "kept": 0, "closed": 0, "open": 1}).startswith("Việc gửi ONE: đang mở 1")


def test_danh_sach_rong_van_gui_de_one_dong_viec(db, td, monkeypatch):
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [])
    fake = FakeOne(body={"opened": 0, "kept": 0, "closed": 3, "open": 0})
    assert one_tasks.run(db, _http(fake), NOW)["closed"] == 3
    assert fake.sent == [{"items": [], "complete": True}]


@pytest.mark.parametrize("status,body", [(401, {}), (422, {}), (429, {}), (500, {}), (200, {"opened": "x"}),
                                         (200, {"x": 1})])
def test_loi_one_bao_gon(db, td, monkeypatch, status, body):
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [])
    with pytest.raises(BusinessError) as e:
        one_tasks.run(db, _http(FakeOne(status, body)), NOW)
    assert e.value.code in ("ONE_REFUSED", "ONE_ERROR")


def test_khong_goi_duoc_one(db, td, monkeypatch):
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [])

    def down(request):
        raise httpx.ConnectError("x")
    with pytest.raises(BusinessError) as e:
        one_tasks.run(db, _http(down), NOW)
    assert e.value.code == "ONE_UNREACHABLE"


def test_tat_khi_chua_noi_hoac_ban_thu(db, td, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", "")
    assert one_tasks.run(db) == {}
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    monkeypatch.setattr(get_settings(), "env", "staging")
    assert one_tasks.run(db) == {}


def test_hop_thu_10_phut_khong_hong_khi_one_loi(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    calls = []

    def broken(session):
        calls.append(1)
        raise BusinessError("ONE_ERROR", "x")
    monkeypatch.setattr(one_tasks, "run", broken)
    monkeypatch.setenv("SEO_N8N_KEY", "khoa-n8n-test")
    get_settings.cache_clear()
    try:
        with TestClient(app) as api:
            r = api.get("/n8n/hop-thu", headers={"Authorization": "Bearer khoa-n8n-test"})
    finally:
        monkeypatch.delenv("SEO_N8N_KEY")
        get_settings.cache_clear()
    assert r.status_code == 200 and calls == [1]


def test_qua_300_viec_bao_one_chua_du(db, td, monkeypatch):
    """Review #184 L2: phần dư không gửi, ONE được báo danh sách chưa đủ nên không đóng Việc nào."""
    monkeypatch.setattr(ops_center, "queue",
                        lambda *a, **k: [card(td, "BAI", n) for n in range(k["limit"])])
    fake = FakeOne()
    one_tasks.run(db, _http(fake), NOW)
    assert len(fake.sent[0]["items"]) == one_tasks.MAX_ITEMS and fake.sent[0]["complete"] is False


def test_khach_hoi_bi_bo_van_tinh_vao_co_danh_sach_du(db, td, monkeypatch):
    """Review #184 lần 2: 5 khách hỏi + 300 bài → hàng chờ chạm 301, gửi 296 bài nhưng báo chưa đủ."""
    def fake_queue(*a, **k):
        return ([card(td, "KHACH_HOI", n) for n in range(5)] + [card(td, "BAI", n) for n in range(300)])[:k["limit"]]
    monkeypatch.setattr(ops_center, "queue", fake_queue)
    fake = FakeOne()
    one_tasks.run(db, _http(fake), NOW)
    assert len(fake.sent[0]["items"]) == 296 and fake.sent[0]["complete"] is False
    # Đúng 300 việc (kể cả khách hỏi) thì đủ.
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [card(td, "KHACH_HOI", 1)] +
                        [card(td, "BAI", n) for n in range(299)])
    one_tasks.run(db, _http(fake), NOW)
    assert len(fake.sent[1]["items"]) == 299 and fake.sent[1]["complete"] is True


def test_google_theo_cung_muc_lay(db, td, monkeypatch):
    seen = []
    monkeypatch.setattr(ops_center, "google_cards", lambda *a: seen.append(a[-1]) or [])
    ops_center.queue(db, [td], NOW, None, limit=301)
    assert seen == [301]


def test_app_loi_khi_lap_danh_sach(db, td, monkeypatch):
    """Review #184 L1: lỗi bất ngờ của app thành BusinessError gọn, phiên DB vẫn dùng tiếp được."""
    def broken(*a, **k):
        raise ZeroDivisionError
    monkeypatch.setattr(ops_center, "queue", broken)
    fake = FakeOne()
    with pytest.raises(BusinessError) as e:
        one_tasks.run(db, _http(fake), NOW)
    assert e.value.code == "ONE_TASKS_ERROR" and fake.sent == []
    from sqlalchemy import text
    assert db.scalar(text("SELECT 1")) == 1


def test_hop_thu_van_tra_tin_khi_app_loi(db, td, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise ZeroDivisionError
    monkeypatch.setattr(ops_center, "queue", broken)
    env = {"SEO_N8N_KEY": "khoa-n8n-test", "SEO_ONE_FEED_KEY": KEY, "SEO_ERP_CLIENT_CODE": td.code}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    try:
        with TestClient(app) as api:
            r = api.get("/n8n/hop-thu", headers={"Authorization": "Bearer khoa-n8n-test"})
    finally:
        for k in env:
            monkeypatch.delenv(k)
        get_settings.cache_clear()
    assert r.status_code == 200 and calls == [1]
