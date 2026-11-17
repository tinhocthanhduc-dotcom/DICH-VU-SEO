"""Tự đăng hoàn toàn, Đợt 1: chỉ tính "đã báo" khi Zalo gửi được, công tắc Dừng, trần mỗi ngày, tự dừng khi lỗi
2 lần liên tiếp, link Hoãn / Dừng ký sẵn trong tin Zalo."""
import json
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import autopublish_policy, autopublish_switch as sw, content, n8n_api, team, zalo
from app.errors import BusinessError
from app.models import TeamTask
from tests.test_doi_ai_dot_2 import AI, _ready, no_network, owner, td  # noqa: F401

NOW = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)  # 8:00 sáng giờ VN


def _zalo(sent, ok=True):
    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200 if ok else 500, json={"ok": ok})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _fix(db, owner, td, n=1, kind="BAI_SUA", hours_ago=30):  # noqa: F811
    out = []
    for k in range(n):
        item = content.create_item(db, owner, td.id, f"Sửa bài {k}", update_ref=f"post:{k + 1}")
        content.set_body(db, owner, item.id, pasted=AI)
        item.ai_status = None
        db.commit()
        out.append(_ready(db, td, kind, f"content:{item.id}", hours_ago, NOW))
    return out


@pytest.fixture
def on(db, td):  # noqa: F811
    autopublish_policy.save(db, None, td, True, 24, 48, 70)
    db.commit()


def _cai_zalo(db, owner):  # noqa: F811
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    zalo.set_chat_id(db, owner, owner.id, "chu111")


def test_chua_cai_zalo_thi_khong_bao_khong_dang(db, owner, td, on):  # noqa: F811
    [t] = _fix(db, owner, td)
    res = n8n_api.notify(db, "https://app", now=NOW, http=_zalo([]))
    assert "Tự đăng đang chờ" in res["tin"] and "_moi_bao" not in res
    assert db.get(TeamTask, t.id).notified_at is None


def test_zalo_gui_loi_thi_xoa_moc_da_bao(db, owner, td, on):  # noqa: F811
    [t] = _fix(db, owner, td)
    _cai_zalo(db, owner)
    res = n8n_api.notify(db, "https://app", now=NOW, http=_zalo([], ok=False))
    assert res["co_tin"] is True                       # trả cho n8n nhắn, nhưng không tính là đã báo
    assert db.get(TeamTask, t.id).notified_at is None


def test_zalo_gui_duoc_thi_moi_tinh_da_bao_va_co_link_hoan(db, owner, td, on, monkeypatch):  # noqa: F811
    [t] = _fix(db, owner, td)
    _cai_zalo(db, owner)
    sent = []
    res = n8n_api.notify(db, "https://app", now=NOW, http=_zalo(sent))
    assert res["app_da_nhan"] is True and db.get(TeamTask, t.id).notified_at == NOW
    text = sent[-1]["text"]
    assert sw.hold_link("https://app", t.id) in text and sw.stop_link("https://app") in text
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))
    assert team.autopublish(db, owner, NOW + timedelta(hours=3)).published == []   # báo chưa đủ 4 giờ
    assert [x.id for x in team.autopublish(db, owner, NOW + timedelta(hours=8)).published] == [t.id]


def test_tran_moi_ngay(db, owner, td, on, monkeypatch):  # noqa: F811
    tasks = _fix(db, owner, td, n=4)
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: None)
    team.autopublish(db, owner, NOW)
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert len(r.published) == team.DAILY_CAP["BAI_SUA"] == 3 and [x.id for x in r.capped] == [tasks[3].id]
    r = team.autopublish(db, owner, NOW + timedelta(hours=24))       # sáng hôm sau: đăng nốt
    assert [x.id for x in r.published] == [tasks[3].id]


def test_loi_hai_lan_lien_tiep_thi_tu_dung(db, owner, td, on, monkeypatch):  # noqa: F811
    tasks = _fix(db, owner, td, n=3)

    def boom(*a, **k):
        raise BusinessError("WP", "Web không nhận bài.")
    monkeypatch.setattr("app.content.approve_and_publish", boom)
    team.autopublish(db, owner, NOW)
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert len(r.failed) == 2 and "lỗi 2 lần liên tiếp" in r.stopped
    assert db.get(TeamTask, tasks[2].id).status == "CHO_DUYET"          # việc thứ ba không bị đụng tới
    r = team.autopublish(db, owner, NOW + timedelta(hours=16))
    assert r.published == r.failed == [] and r.upcoming == [] and r.stopped
    assert "Tự đăng đang DỪNG" in "\n".join(n8n_api._auto_lines("https://app", r))
    sw.resume(db, owner)
    assert sw.stopped(db) == "" and sw.state(db)["loi_lien_tiep"] == 0


def test_link_hoan_tu_zalo(db, owner, td, on, browser):  # noqa: F811
    [t] = _fix(db, owner, td)
    path = sw.hold_link("", t.id)
    assert browser.get(f"/hoan/{t.id}?k=sai").status_code == 403
    page = browser.get(path)
    assert page.status_code == 200 and "Hoãn, không tự đăng" in page.text
    assert db.get(TeamTask, t.id).hold is False                       # mở link (Zalo xem trước) chưa hoãn
    assert browser.post(path).status_code == 200
    db.expire_all()
    assert db.get(TeamTask, t.id).hold is True
    assert team.autopublish(db, owner, NOW).upcoming == []


def test_link_dung_va_nut_bat_lai(db, owner, td, on, browser, make_user):  # noqa: F811
    path = sw.stop_link("")
    assert browser.post("/dung-tu-dang?k=sai").status_code == 403 and not sw.stopped(db)
    assert "Dừng hết tự đăng" in browser.get(path).text
    browser.post(path)
    db.expire_all()
    assert "tin Zalo" in sw.stopped(db)
    _fix(db, owner, td)
    assert team.autopublish(db, owner, NOW).upcoming == []
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Tự đăng đang DỪNG" in page
    csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
    r = browser.post("/dieu-hanh/tu-dang/bat", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    assert sw.stopped(db) == ""
    assert "Dừng tự đăng" in browser.get("/dieu-hanh").text
