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
    tasks = _fix(db, owner, td, n=5)
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: None)
    team.autopublish(db, owner, NOW)
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert len(r.published) == team.DAILY_CAP["BAI_SUA"] == 4 and [x.id for x in r.capped] == [tasks[4].id]
    r = team.autopublish(db, owner, NOW + timedelta(hours=24))       # sáng hôm sau: đăng nốt
    assert [x.id for x in r.published] == [tasks[4].id]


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


# ---------- Đợt 2: Facebook tự lên Page, rào chắn bài mới, nút Gỡ ----------

def _fb(db, td):  # noqa: F811
    from app import facebook
    from app.models import FacebookConnection
    db.add(FacebookConnection(client_id=td.id, app_id="1", page_id="555", page_name="Mực in Thành Đức",
                              page_token_enc=facebook.encrypt("tok")))
    db.commit()


def _post(db, owner, td, kind, channel="WEB", **kw):  # noqa: F811
    item = content.create_item(db, owner, td.id, f"Bài {kind}", channel, "")
    content.set_body(db, owner, item.id, pasted=AI)
    item.ai_status = None
    for k, v in kw.items():
        setattr(item, k, v)
    db.commit()
    return item, _ready(db, td, kind, f"content:{item.id}", 30, NOW)


def test_bai_facebook_chi_tu_len_page_khi_bat(db, owner, td, monkeypatch):  # noqa: F811
    autopublish_policy.save(db, None, td, True, 24, 24, 75)
    db.commit()
    item, t = _post(db, owner, td, "BAI_MXH", "FACEBOOK")
    assert team.wait_hours(db, t, td) is None                     # chưa bật ô Facebook
    autopublish_policy.save(db, None, td, True, 24, 24, 75, social=True)
    db.commit()
    assert team.block_reason(db, t, item, td) == "chưa nối Facebook Page"
    _fb(db, td)
    assert team.block_reason(db, t, item, td) == "chưa có ảnh"     # bài Facebook phải có ảnh (22/11/2026)
    monkeypatch.setattr("app.facebook.has_photo", lambda s, i: True)
    assert team.wait_hours(db, t, td) == 24
    calls = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: calls.append((i, kw)))
    team.autopublish(db, owner, NOW)
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert [x.id for x in r.published] == [t.id] and calls == [(item.id, {"post_social": True})]


def test_facebook_du_tran_tuan_app_truoc_one_sau(db, owner, td, monkeypatch):  # noqa: F811
    """Trần 3 bài Facebook mỗi tuần; 29/12/2026: bài app xếp trước, bài ONE giao chỉ tự lên khi còn dư suất."""
    autopublish_policy.save(db, None, td, True, 24, 24, 75, social=True)
    db.commit()
    _fb(db, td)
    monkeypatch.setattr("app.facebook.has_photo", lambda s, i: True)
    week = team._monday(team.today_vn())
    item, t = _post(db, owner, td, "BAI_MXH", "FACEBOOK", planned_date=week)
    giao = [_post(db, owner, td, "BAI_MXH", "FACEBOOK", one_plan_id=f"one-{k}", planned_date=week + timedelta(days=k + 1))
            for k in range(2)]
    assert team.block_reason(db, t, item, td) == ""                      # bài ONE đang chờ không giữ suất của app
    one, t1 = giao[0]
    assert team.block_reason(db, t1, one, td) == ""                      # 1 bài app + 2 bài ONE vẫn trong trần
    for k in range(2):
        _post(db, owner, td, "BAI_MXH", "FACEBOOK", planned_date=week + timedelta(days=k + 3))
    assert team.block_reason(db, t1, one, td) == "tuần này đã đủ 3 bài Facebook"   # app dùng hết suất
    assert team.block_reason(db, t, item, td) == ""
    for x, _ in giao:                                                    # anh duyệt tay bài ONE thì đã chiếm suất
        x.status = "APPROVED"
    td.team_quota = {**(td.team_quota or {}), "fb_tuan": 2}
    db.commit()
    assert team.block_reason(db, t, item, td) == "tuần này đã đủ 2 bài Facebook" and team.wait_hours(db, t, td) is None


def test_bai_moi_can_75_diem_co_anh_khong_trung(db, owner, td):  # noqa: F811
    from app.models import Keyword
    autopublish_policy.save(db, None, td, True, 24, 24, 70, new_posts=True)  # chính sách cũ ghi 70 điểm
    kw = Keyword(client_id=td.id, keyword="nạp mực bình tân", keyword_plain="nap muc binh tan")
    db.add(kw)
    db.commit()
    item, t = _post(db, owner, td, "BAI_MOI", qc={"status": "DAT", "score": 72}, keyword_id=kw.id)
    assert "75 điểm" in team.block_reason(db, t, item, td)
    item.qc = {"status": "DAT", "score": 80}
    db.commit()
    assert team.block_reason(db, t, item, td) == "chưa có ảnh"
    item.featured_ref = "anh:1"
    db.commit()
    assert team.block_reason(db, t, item, td) == "" and team.wait_hours(db, t, td) == 24
    old = content.create_item(db, owner, td.id, "Bài cũ cùng từ khóa", "WEB", "")
    old.keyword_id, old.status = kw.id, "PUBLISHED"
    db.commit()
    assert team.block_reason(db, t, item, td) == "trùng từ khóa với bài đã đăng" and team.wait_hours(db, t, td) is None


def _done_auto(db, t, days_ago=1):
    t.status, t.done_at = "XONG", datetime.now(timezone.utc) - timedelta(days=days_ago)
    t.data = {"auto": True}
    db.commit()


def test_go_bai_web_moi_ve_nhap(db, owner, td, make_user):  # noqa: F811
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    item, t = _post(db, owner, td, "BAI_MOI", status="PUBLISHED", wp_post_id=77)
    _done_auto(db, t)
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, json.loads(req.content or b"{}")))
        return httpx.Response(200, json={"id": 77, "status": "draft"})
    with pytest.raises(BusinessError):
        team.undo_auto(db, make_user("lan", "approver"), t.id)
    team.undo_auto(db, owner, t.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen == [("POST", "/wp-json/wp/v2/posts/77", {"status": "draft"})]
    db.expire_all()
    t, item = db.get(TeamTask, t.id), db.get(type(item), item.id)
    assert item.status == "DRAFT" and t.data["go_luc"] and "về nháp" in t.note and not team.can_undo(t)


def test_go_bai_facebook_va_qua_7_ngay(db, owner, td):  # noqa: F811
    from app import publications
    _fb(db, td)
    item, t = _post(db, owner, td, "BAI_MXH", "FACEBOOK", status="PUBLISHED")
    publications.for_content(db, item, "DA_DANG", "Tuấn", "https://fb/1", level=1, ext_id="555_1")
    _done_auto(db, t)
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path))
        return httpx.Response(200, json={"success": True})
    team.undo_auto(db, owner, t.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen and seen[0][0] == "DELETE" and seen[0][1].endswith("/555_1")
    item2, t2 = _post(db, owner, td, "BAI_MOI", status="PUBLISHED")
    _done_auto(db, t2, days_ago=8)
    with pytest.raises(BusinessError) as e:
        team.undo_auto(db, owner, t2.id)
    assert "7 ngày" in e.value.message


def test_viec_one_giao_khong_bi_tran(db, owner, td, on, monkeypatch):  # noqa: F811
    """19/12/2026 anh chốt: việc do ONE giao không bị trần mỗi ngày, cũng không ăn lượt của việc thường."""
    tasks = _fix(db, owner, td, n=9)
    for t in tasks[:5]:
        t.data = {**(t.data or {}), team.ONE_FLAG: f"one-{t.id}"}
    db.commit()
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: None)
    team.autopublish(db, owner, NOW)
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert {x.id for x in r.published} == {t.id for t in tasks[:5]} | {t.id for t in tasks[5:5 + team.DAILY_CAP["BAI_SUA"]]}
    assert r.capped == []
    assert team._done_today(db, td.id, NOW + timedelta(hours=8)) == {"BAI_SUA": 4}
