"""ADR-0009 chỗ 7 (20/12/2026): anh bấm "Duyệt ngay trên ONE", app nhận quyết định, duyệt như nút trên thẻ, báo ONE."""
import json

import httpx
import pytest

from app import one_tasks, ops_center
from app.errors import BusinessError
from tests.test_viec_gui_one import KEY, NOW, card, owner, td  # noqa: F401


class DecideOne:
    def __init__(self, take=None, take_status=200):
        self.take, self.take_status, self.calls = list(take or []), take_status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.url.path, body))
        if request.url.path == "/ext/v1/task-decisions/take":
            return httpx.Response(self.take_status, json={"items": self.take})
        if request.url.path.endswith("/result"):
            return httpx.Response(200, json={"status": "done" if body["ok"] else "failed"})
        assert request.url.path == "/ext/v1/tasks/sync"
        return httpx.Response(200, json={"opened": 0, "kept": len(body["items"]), "closed": 0, "open": len(body["items"])})


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {KEY}"})


def _queue(monkeypatch, td, cards=None):  # noqa: F811
    cards = cards if cards is not None else [card(td, "BAI", 1), card(td, "BAI", 2, seo=10), card(td, "KE_HOACH", 3)]
    monkeypatch.setattr(ops_center, "queue", lambda session, clients, now, user=None, limit=60: cards)


def test_gui_actions_khi_one_moi(db, td, monkeypatch):  # noqa: F811
    _queue(monkeypatch, td)
    fake = DecideOne()
    one_tasks.run(db, _http(fake), NOW)
    sent = {i["id"]: i for i in [b for p, b in fake.calls if p == "/ext/v1/tasks/sync"][0]["items"]}
    assert sent["BAI:1"]["actions"] == ["approve"]
    assert "actions" not in sent["BAI:2"]  # điểm SEO thấp: phải mở bài sửa
    assert "actions" not in sent["KE_HOACH:3"]  # chỉ bài nháp


def test_one_cu_khong_gui_actions(db, td, monkeypatch):  # noqa: F811
    _queue(monkeypatch, td)
    fake = DecideOne(take_status=404)
    one_tasks.run(db, _http(fake), NOW)
    [body] = [b for p, b in fake.calls if p == "/ext/v1/tasks/sync"]
    assert all("actions" not in i for i in body["items"])


def test_lam_quyet_dinh_va_bao_one(db, owner, td, monkeypatch):  # noqa: F811
    _queue(monkeypatch, td, [])
    done = []

    def approve(session, user, item_id):
        if item_id == 2:
            raise BusinessError("LOW_SEO", "điểm thấp")
        done.append((user.id, item_id))
        return "Đã duyệt và đăng."
    monkeypatch.setattr(ops_center, "quick_approve_post", approve)
    fake = DecideOne(take=[{"id": "d1", "action": "approve", "item_id": "BAI:1", "kind": "BAI"},
                           {"id": "d2", "action": "approve", "item_id": "BAI:2", "kind": "BAI"},
                           {"id": "d3", "action": "approve", "item_id": "KE_HOACH:3", "kind": "KE_HOACH"}])
    counts = one_tasks.run(db, _http(fake), NOW)
    assert done == [(owner.id, 1)]
    results = {p.split("/")[-2]: b for p, b in fake.calls if p.endswith("/result")}
    assert results == {"d1": {"ok": True}, "d2": {"ok": False, "error": "low_seo"},
                       "d3": {"ok": False, "error": "not_allowed"}}
    assert counts["duyet"] == 1 and "Đã làm 1 việc anh duyệt trên ONE." in one_tasks.summary(counts)
    paths = [p for p, _ in fake.calls]
    assert paths.index("/ext/v1/task-decisions/take") < paths.index("/ext/v1/tasks/sync")


@pytest.mark.parametrize("status", [401, 500])
def test_one_loi_khi_nhan_quyet_dinh_van_gui_viec(db, td, monkeypatch, status):  # noqa: F811
    _queue(monkeypatch, td)
    fake = DecideOne(take_status=status)
    assert one_tasks.run(db, _http(fake), NOW)["open"] == 3
    [body] = [b for p, b in fake.calls if p == "/ext/v1/tasks/sync"]
    assert all("actions" not in i for i in body["items"])  # chưa chắc ONE nhận actions: không gửi
