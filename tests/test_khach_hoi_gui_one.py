"""Gửi khách hỏi mới ở kênh app nối sang ONE (12/12/2026): bình luận Facebook hỏi giá thành khách hỏi bên ONE."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import one_inquiries, one_tasks, ops_center
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import FacebookComment

KEY = "one_app_" + "k" * 43
NOW = datetime(2027, 1, 12, 2, 0, tzinfo=timezone.utc)  # 09:00 giờ VN


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture(autouse=True)
def no_state(db):
    from app.models import SyncState
    db.query(SyncState).filter(SyncState.key == one_inquiries.STATE).delete()
    db.commit()


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    return c


def comment(db, client, n, kind="HOI_GIA", hours_ago=1, status="CHO_ANH", replied_hours_ago=None,
            message="Chị Lan 0912345678 hỏi giá máy in 2900"):
    r = FacebookComment(client_id=client.id, comment_id=f"c{n}", post_id="111_1", author="Lan", message=message,
                        commented_at=NOW - timedelta(hours=hours_ago), status=status, kind=kind,
                        replied_at=NOW - timedelta(hours=replied_hours_ago) if replied_hours_ago is not None else None)
    db.add(r)
    db.flush()
    return r


class FakeOne:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.sent = status, body, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/ext/v1/inquiries"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        self.sent.append(json.loads(request.content))
        n = len(self.sent[-1]["items"])
        return httpx.Response(self.status, json=self.body if self.body is not None else
                              {"created": n, "replied": 0, "known": 0, "skipped": {}})


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {KEY}"})


def test_chi_gui_binh_luan_hoi_gia_7_ngay(db, td, owner):
    other = create_client(db, owner, ClientInput(name="Khách khác", status="ACTIVE", weekly_posts="1"))
    a = comment(db, td, 1)
    b = comment(db, td, 2, status="DA_TRA_LOI", replied_hours_ago=0.5, hours_ago=3)
    comment(db, td, 3, kind="THUONG")
    comment(db, td, 4, kind="KHIEU_NAI")
    comment(db, td, 5, hours_ago=8 * 24)  # quá 7 ngày
    comment(db, other, 6)  # khách khác của app
    got = one_inquiries.items(db, td, NOW)
    assert [i["id"] for i in got] == [f"FB_BL:{a.id}", f"FB_BL:{b.id}"]
    assert got[0] == {"id": f"FB_BL:{a.id}", "source": "facebook", "detail": "Bình luận Facebook",
                      "received_at": "2027-01-12T01:00:00+00:00", "need": "Chị Lan 0912345678 hỏi giá máy in 2900",
                      "replied_at": None}
    assert got[1]["replied_at"] == "2027-01-12T01:30:00+00:00"
    assert all("author" not in i and "Lan" != i.get("detail") for i in got)  # không gửi tên người bình luận


def test_gui_ghi_so_dem_va_viec_cho_khong_trung(db, td, monkeypatch):
    a = comment(db, td, 1)
    fake = FakeOne()
    assert one_inquiries.run(db, _http(fake), NOW) == {"created": 1, "replied": 0, "known": 0, "skipped": {}}
    assert [i["id"] for i in fake.sent[0]["items"]] == [f"FB_BL:{a.id}"]
    assert one_inquiries.sent_ids(db) == {f"FB_BL:{a.id}"}
    # Bình luận ONE đã nhận thành khách hỏi không gửi thêm thành việc chờ (một người hỏi, một Việc).
    card = ops_center.QueueCard("BINH_LUAN", a.id, td, "Bình luận Facebook · Hỏi giá", "", "/x", NOW)
    other = ops_center.QueueCard("BINH_LUAN", a.id + 100, td, "Bình luận Facebook · Khiếu nại", "", "/y", NOW)
    monkeypatch.setattr(ops_center, "queue", lambda *a, **k: [card, other])
    listed, complete = one_tasks.items(db, td, NOW)
    assert [i["id"] for i in listed] == [f"BINH_LUAN:{a.id + 100}"] and complete is True
    assert one_inquiries.summary({"created": 1, "replied": 0, "known": 0, "skipped": {}}).startswith(
        "Khách hỏi gửi ONE: mới 1")


def test_bi_bo_qua_vi_gioi_han_thi_chua_ghi_nho(db, td):
    comment(db, td, 1)
    fake = FakeOne(body={"created": 0, "replied": 0, "known": 0, "skipped": {"hourly_cap": 1}})
    res = one_inquiries.run(db, _http(fake), NOW)
    assert res["skipped"] == {"hourly_cap": 1} and "lượt sau" in one_inquiries.summary(res)
    assert one_inquiries.sent_ids(db) == set()  # còn là việc chờ cho tới khi ONE nhận


def test_qua_48_gio_khong_ghi_nho(db, td):
    old = comment(db, td, 1, hours_ago=60)
    new = comment(db, td, 2, hours_ago=1)
    fake = FakeOne(body={"created": 1, "replied": 0, "known": 0, "skipped": {"old": 1}})
    one_inquiries.run(db, _http(fake), NOW)
    assert one_inquiries.sent_ids(db) == {f"FB_BL:{new.id}"} and f"FB_BL:{old.id}" not in one_inquiries.sent_ids(db)


def test_khong_co_binh_luan_khong_goi_one(db, td):
    def boom(request):
        raise AssertionError("không gọi ONE")
    assert one_inquiries.run(db, _http(boom), NOW) == {"created": 0, "replied": 0, "known": 0, "skipped": {}}


@pytest.mark.parametrize("status,body", [(401, {}), (422, {}), (429, {}), (500, {}), (200, {"created": "x"}),
                                         (200, {"x": 1}), (200, {"created": 1, "replied": 0, "known": 0,
                                                                 "skipped": "x"})])
def test_loi_one_bao_gon(db, td, status, body):
    comment(db, td, 1)
    with pytest.raises(BusinessError) as e:
        one_inquiries.run(db, _http(FakeOne(status, body)), NOW)
    assert e.value.code in ("ONE_REFUSED", "ONE_ERROR")
    assert one_inquiries.sent_ids(db) == set()


def test_khong_goi_duoc_one(db, td):
    comment(db, td, 1)

    def down(request):
        raise httpx.ConnectError("x")
    with pytest.raises(BusinessError) as e:
        one_inquiries.run(db, _http(down), NOW)
    assert e.value.code == "ONE_UNREACHABLE"


def test_tat_khi_chua_noi_hoac_ban_thu(db, td, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", "")
    assert one_inquiries.run(db) == {}
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    monkeypatch.setattr(get_settings(), "env", "staging")
    assert one_inquiries.run(db) == {}


def test_hop_thu_10_phut_khong_hong_khi_one_loi(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    calls = []

    def broken(session):
        calls.append(1)
        raise BusinessError("ONE_ERROR", "x")
    monkeypatch.setattr(one_inquiries, "run", broken)
    monkeypatch.setattr(one_tasks, "run", lambda session: {})
    monkeypatch.setenv("SEO_N8N_KEY", "khoa-n8n-test")
    get_settings.cache_clear()
    try:
        with TestClient(app) as api:
            r = api.get("/n8n/hop-thu", headers={"Authorization": "Bearer khoa-n8n-test"})
    finally:
        monkeypatch.delenv("SEO_N8N_KEY")
        get_settings.cache_clear()
    assert r.status_code == 200 and calls == [1]
