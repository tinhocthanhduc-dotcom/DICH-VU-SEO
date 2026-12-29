"""Màn Việc ONE giao: công tắc nhận, trần riêng, so hai nguồn, lịch gửi ONE (app/one_giao.py, 29/12/2026)."""
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import content, one_giao, one_work, short_video
from app.errors import BusinessError
from app.models import AuditLog, Campaign, Client, ContentItem, Publication, ShortVideo, SyncState, TeamTask, WebItem
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_bai_ke_hoach_one import FB, GG, TODAY, WEB, FakeOne, _app_post, _calls, _http, td  # noqa: F401

VID = WEB | {"id": "11111111-aaaa-4bbb-8ccc-0000000000v1", "topic": "Thay mực đúng cách", "channel": "video"}
BRIEF = {"id": "11111111-2222-4333-8444-555555555555", "title": "Đẩy mực HP", "products": "", "note": "", "budget_minor": 0,
         "start_on": "2027-01-15", "due_on": "2027-01-31", "status": "sent", "app_ref": None}


class One(FakeOne):
    """ONE có đường lịch bài và nhận lý do bỏ (hoặc bản cũ: 422 khi có reason)."""
    def __init__(self, plan=(), old=False, briefs=()):
        super().__init__(plan)
        self.old, self.briefs = old, list(briefs)

    def __call__(self, request):
        r = super().__call__(request)
        body, path = self.calls[-1][3], request.url.path
        if path == "/ext/v1/briefs":
            return httpx.Response(200, json={"briefs": self.briefs})
        if path.endswith("/skip"):
            return httpx.Response(422 if self.old and "reason" in body else 200, json={})
        if path == "/ext/v1/schedule":
            return httpx.Response(404 if self.old else 200, json={})
        return r


def _items(db):
    db.expire_all()
    return db.query(ContentItem).filter(ContentItem.one_plan_id.is_not(None)).order_by(ContentItem.id).all()


def test_tat_nhan_thi_muc_moi_nam_cho_ben_one(db, owner, td, monkeypatch):  # noqa: F811
    from app import campaign_ai
    monkeypatch.setattr(campaign_ai, "request", lambda *a, **k: None)
    for n, kind in enumerate(("GOOGLE", "VIDEO", "CHIEN_DICH")):
        one_giao.set_take(db, owner, td.id, kind, False, n, TODAY)
    fake = One([WEB, GG, VID], briefs=[BRIEF])
    one_work.run(db, owner, _http(fake), TODAY)
    assert [i.channel for i in _items(db)] == ["WEB"]
    assert db.query(ShortVideo).count() == 0 and db.query(Campaign).count() == 0
    assert len(_calls(fake, "/accept")) == 1 and not _calls(fake, "/skip")
    assert _calls(fake, "/schedule")[0][3]["off"] == ["campaign", "google_business", "video"]
    # Bật lại ngày 20/01: mục ngày 20 nhận, mục ngày 19 (lúc đang tắt) thì không.
    late = GG | {"id": GG["id"][:-1] + "9", "planned_on": "2027-01-19"}
    for n, kind in enumerate(("GOOGLE", "VIDEO", "CHIEN_DICH")):
        one_giao.set_take(db, owner, td.id, kind, True, 3 + n, date(2027, 1, 20))
    fake.plan = [GG, late, VID]
    one_work.run(db, owner, _http(fake), TODAY)
    assert [i.one_plan_id for i in _items(db)] == [WEB["id"], GG["id"]]
    assert db.query(ShortVideo).count() == 1 and db.query(Campaign).count() == 1


def test_tran_rieng_moi_tuan(db, owner, td):  # noqa: F811
    """Trần 1: bài thứ hai cùng kênh, cùng tuần bị bỏ kèm lý do; kênh khác, tuần khác và bài app không tính."""
    one_giao.set_caps(db, owner, td.id, {"WEB": "1", "FACEBOOK": "3", "ZALO": "7", "GOOGLE": "7", "VIDEO": "1"}, 0)
    _app_post(db, td, "WEB", date(2027, 1, 19))
    web2 = WEB | {"id": WEB["id"][:-1] + "7", "planned_on": "2027-01-24"}
    web3 = WEB | {"id": WEB["id"][:-1] + "8", "planned_on": "2027-01-25"}
    vid2 = VID | {"id": VID["id"][:-1] + "2", "planned_on": "2027-01-18"}
    fake = One([WEB, web2, web3, GG, VID, vid2])
    one_work.run(db, owner, _http(fake), TODAY)
    assert {i.one_plan_id: (i.status == "DROPPED", i.one_reason) for i in _items(db)} == {
        WEB["id"]: (False, ""), web2["id"]: (True, "over_cap"), web3["id"]: (False, ""), GG["id"]: (False, "")}
    dropped = db.query(ContentItem).filter_by(one_plan_id=web2["id"]).one()
    assert "đã đủ 1 bài web ONE giao" in dropped.events[0].note
    v1, v2 = db.query(ShortVideo).order_by(ShortVideo.id).all()
    assert (v1.status, v2.status, v2.one_reason) == ("CHO_KB", "BO", "over_cap") and "đã đủ 1 video" in v2.note
    assert {(c[1].split("/")[4], c[3]["reason"]) for c in _calls(fake, "/skip")} == {(web2["id"], "over_cap"), (vid2["id"], "over_cap")}
    # Lấy lại: hết lý do, không bị bỏ lại ở lượt sau.
    content.restore(db, owner, dropped.id)
    short_video.restore(db, owner, v2.id)
    fake.plan = [web2 | {"app_ref": f"BAI-{dropped.id}"}, vid2 | {"app_ref": f"VID-{v2.id}"}]
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    assert (db.get(ContentItem, dropped.id).status, db.get(ContentItem, dropped.id).one_reason) == ("IDEA", "")
    assert (db.get(ShortVideo, v2.id).status, db.get(ShortVideo, v2.id).one_reason) == ("CHO_KB", "")


@pytest.mark.parametrize("old", [False, True])
def test_bao_one_ly_do_bo_va_one_ban_cu(db, owner, td, old, monkeypatch):  # noqa: F811
    for d in range(18, 25):
        _app_post(db, td, "GOOGLE", date(2027, 1, d))
    fake = One([GG, WEB], old=old)
    one_work.run(db, owner, _http(fake), TODAY)
    ref = _items(db)[-1]
    sent = [c[3] for c in _calls(fake, "/skip")]
    want = {"app_ref": f"BAI-{ref.id}"}
    assert ref.one_reason == "app_taken" and sent == [want | {"reason": "app_taken"}] + ([want] if old else [])
    web = _items(db)[0]
    fake.calls.clear()
    assert one_work.tell_skip(content.drop(db, owner, web.id, "đổi ý"), True, _http(fake)) is True   # người bỏ tay
    assert _calls(fake, "/skip")[0][3]["reason"] == "app_user"


def test_lich_14_ngay_chi_bai_cua_app(db, owner, td):  # noqa: F811
    _app_post(db, td, "FACEBOOK", TODAY)
    _app_post(db, td, "WEB", TODAY + timedelta(days=13))
    _app_post(db, td, "WEB", TODAY + timedelta(days=14))
    _app_post(db, td, "WEB", TODAY - timedelta(days=1))
    _app_post(db, td, "ZALO", TODAY, "DROPPED")
    db.add(ContentItem(client_id=td.id, title="Bài ONE", channel="WEB", planned_date=TODAY, one_plan_id="x1"))
    db.add(ShortVideo(client_id=td.id, title="Video app", planned_on=TODAY + timedelta(days=2), clips=[]))
    db.commit()
    assert one_giao.schedule(db, td, TODAY) == {"from": "2027-01-12", "days": 14, "off": [], "items": [
        {"day": "2027-01-12", "channel": "facebook_page", "topic": "Bài app FACEBOOK 2027-01-12"},
        {"day": "2027-01-14", "channel": "video", "topic": "Video app"},
        {"day": "2027-01-25", "channel": "wordpress", "topic": "Bài app WEB 2027-01-25"}]}
    assert one_giao.send_schedule(db, td, _http(One()), TODAY) == 3
    assert one_giao.send_schedule(db, td, _http(One(old=True)), TODAY) == 0


def test_chi_chu_sua_co_phien_ban_va_nhat_ky(db, owner, td, make_user):  # noqa: F811
    staff = make_user("nhanvien", "approver")
    with pytest.raises(BusinessError) as e:
        one_giao.set_take(db, staff, td.id, "WEB", False, 0, TODAY)
    assert e.value.status in (403, 404)
    td.team_quota = {"fb_tuan": 2}
    db.commit()
    one_giao.set_take(db, owner, td.id, "WEB", False, 0, TODAY)
    for call in (lambda: one_giao.set_take(db, owner, td.id, "WEB", True, 0, TODAY),
                 lambda: one_giao.set_caps(db, owner, td.id, {k: "5" for k in one_giao.CAPS}, None)):
        with pytest.raises(BusinessError) as e:
            call()
        assert e.value.code == "VERSION_CONFLICT"
        db.rollback()
    for bad in ("", "-1", "31", "x"):
        with pytest.raises(BusinessError) as e:
            one_giao.set_caps(db, owner, td.id, {k: bad for k in one_giao.CAPS}, 1)
        assert e.value.code == "BAD_QUOTA"
    one_giao.set_caps(db, owner, td.id, {k: "5" for k in one_giao.CAPS}, 1)
    from app import team
    team.save_settings(db, owner, td.id, {"weekly_posts": "3"})     # lưu hạn mức Đội AI không làm mất cài đặt làn ONE
    db.expire_all()
    c = db.get(Client, td.id)
    assert not one_giao.takes(c, "WEB") and one_giao.cap(c, "ZALO") == 5 and one_giao.version(c) == 2 and c.team_quota["fb_tuan"] == 2
    assert db.query(AuditLog).filter(AuditLog.action == "one_lane.settings").count() == 2


def test_so_hai_nguon(db, owner, td):  # noqa: F811
    now = datetime(2027, 1, 10, 3, tzinfo=timezone.utc)
    db.add(WebItem(client_id=td.id, wp_id=1, kind="post", title="Bài", link="https://a.vn/bai-one/"))
    db.add(SyncState(key=f"post_results:{td.id}", value={"at": now.isoformat(), "range": ["2026-12-15", "2027-01-11"],
                                                         "pages": {"/bai-one/": {"vao": 9, "goi": 2, "zalo": 1, "khac": 0}}}))

    def post(channel, one, at, metrics=None, url=""):
        i = ContentItem(client_id=td.id, title="Bài", channel=channel, planned_date=at.date(), status="PUBLISHED", one_plan_id=one)
        db.add(i)
        db.flush()
        for _ in range(2):          # hai lượt ghi cùng một bài: đếm một
            db.add(Publication(client_id=td.id, content_id=i.id, channel=channel, status="DA_DANG", at=at, url=url,
                               metrics=metrics or {}, metrics_at=at if metrics else None))
    post("FACEBOOK", None, now, {"reach": 100, "reactions": 3, "comments": 1})
    post("FACEBOOK", None, now, {"reach": 50})
    post("FACEBOOK", None, now)
    post("FACEBOOK", None, now - timedelta(days=40), {"reach": 9999})
    post("WEB", "w1", now, url="https://a.vn/bai-one")
    db.add(ShortVideo(client_id=td.id, title="V", clips=[], one_plan_id="v1", posts=[{"kenh": "TIKTOK", "at": now.isoformat(), "views": 80}]))
    db.commit()
    mine, one = one_giao.compare(db, td, TODAY)
    assert (mine.posts, mine.per, mine.avg, mine.viewed, mine.acts, mine.contacts) == (3, {"Facebook": 3}, 75, 2, 4, 0)
    assert (one.posts, one.avg, one.contacts) == (2, 80, 3) and one.per["Video"] == 1


def test_trang_va_bo_loc_nguon(db, owner, td, browser):  # noqa: F811
    for d in range(18, 25):
        _app_post(db, td, "GOOGLE", date(2027, 1, d))
    one_work.run(db, owner, _http(One([WEB, GG, VID])), TODAY)
    browser.login("tuan")
    url = f"/khach-hang/{td.id}/viec-one-giao"
    html = browser.get(url).text
    assert "Đã nối ONE" in html and "Tất cả 3" in html and "Chờ làm 2" in html and "Đã bỏ 1" in html and "App tự làm" in html
    bo = browser.get(url + "?tt=bo").text
    assert "không còn ngày trống" in bo and "Thay mực đúng cách" not in bo
    assert f'href="{url}"' in browser.get(f"/khach-hang/{td.id}/lich").text
    lich = f"/khach-hang/{td.id}/lich?thang=2027-01"
    assert browser.get(lich + "&nguon=one").text.count('class="cal-title"') == 1
    assert browser.get(lich + "&nguon=app").text.count('class="cal-title"') == 7
    db.add_all([TeamTask(client_id=td.id, week_start=date(2027, 1, 18), role="MXH", kind="BAI_MXH", ref=f"content:{n}", title=t,
                         status="GIAO", data=d) for n, t, d in ((991, "Phiếu app", {}), (992, "Phiếu của ONE", {"one": "x"}))])
    db.commit()
    team = browser.get(f"/doi-ai?khach={td.id}&tuan=2027-01-18&nguon=one").text
    assert "Phiếu của ONE" in team and "Phiếu app" not in team and "App tự làm 1" in team
    assert browser.get("/dieu-hanh?nguon=one").status_code == 200
    csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    r = browser.post(url + "/nhan", data={"csrf": csrf, "ver": "0", "kind": "WEB", "on": "0"}, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    r = browser.post(url + "/tran", data={"csrf": csrf, "ver": "0"} | {k: "2" for k in one_giao.CAPS}, follow_redirects=False)
    assert "loi=" in r.headers["location"]                                      # bản cũ: không ghi đè


def test_khach_chua_noi_one_khong_co_the(db, owner, khach, browser):  # noqa: F811
    browser.login("tuan")
    assert "/viec-one-giao" not in browser.get(f"/khach-hang/{khach.id}/lich").text
    assert "Chưa nối ONE" in browser.get(f"/khach-hang/{khach.id}/viec-one-giao").text
