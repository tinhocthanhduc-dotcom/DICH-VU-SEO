"""ONE-190 (L4 M1): mục bài web / Facebook / Zalo OA trong kế hoạch ONE thành bài trong Lịch nội dung; đăng xong app
báo ONE "đã đăng" kèm link. Không đụng chiến dịch."""
import json
from datetime import date

import httpx
import pytest

from app import content, one_lane, one_work, publications, team_base
from app.config import get_settings
from app.models import Campaign, ContentItem
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_viec_one_giao import one_result_error

ONE_KEY = "one_app_" + "k" * 43
TODAY = date(2027, 1, 12)
WEB = {"id": "11111111-aaaa-4bbb-8ccc-000000000001", "planned_on": "2027-01-20", "topic": "Nạp mực Bình Tân giá tốt",
       "keyword": "nạp mực bình tân", "campaign": "ONE-12345678", "status": "planned", "app_ref": None,
       "taken_by_other_app": False, "channel": "wordpress"}
FB = WEB | {"id": "11111111-aaaa-4bbb-8ccc-000000000002", "topic": "Mực HP 12A có sẵn", "keyword": None,
            "channel": "facebook_page"}


class FakeOne:
    def __init__(self, plan=(), posted=200, stats=None, accept=200):
        self.plan, self.posted, self.stats, self.accept, self.calls = list(plan), posted, stats, accept, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {ONE_KEY}"
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, dict(request.url.params), body))
        path = request.url.path
        if path == "/ext/v1/briefs":
            return httpx.Response(200, json={"briefs": []})
        if path == "/ext/v1/content-plan":
            month, ch = request.url.params["month"], request.url.params["channel"]
            return httpx.Response(200, json={"items": [{k: v for k, v in x.items() if k != "channel"} for x in self.plan
                                                       if x["channel"] == ch and x["planned_on"].startswith(month)]})
        if path.endswith("/accept"):
            return httpx.Response(self.accept, json={"status": "accepted"} if self.accept == 200 else
                                  {"detail": "conflict"})
        if path.endswith("/posted"):
            assert set(body) <= {"app_ref", "url"} and body["app_ref"].startswith(("BAI-", "VID-"))
            return httpx.Response(self.posted, json={"posted_at": "2027-01-20T03:00:00+00:00"})
        if path == "/ext/v1/content-plan/stats" and self.stats is not None:
            assert set(body) == {"day", "items"} and len(body["items"]) <= 500
            for it in body["items"]:
                assert set(it) == {"id", "app_ref", "metrics"}
                assert set(it["metrics"]) <= {"views", "reactions", "comments", "shares", "clicks"}
            return httpx.Response(self.stats, json={"day": body["day"], "saved": len(body["items"]), "ignored": 0})
        if path == "/ext/v1/results":
            bad = one_result_error(body)
            return httpx.Response(422 if bad else 200, json={"items": len(body["items"])})
        return httpx.Response(404)


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {ONE_KEY}"})


@pytest.fixture
def td(db, khach, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "one_feed_key", ONE_KEY)
    monkeypatch.setattr(get_settings(), "erp_client_code", khach.code)
    return khach


def _calls(fake, suffix):
    return [c for c in fake.calls if c[1].endswith(suffix)]


def test_muc_ke_hoach_thanh_bai_dung_kenh_va_bao_nhan(db, owner, td):  # noqa: F811
    fake = FakeOne([WEB, FB])
    out = one_work.run(db, owner, _http(fake), TODAY)
    assert out["bai_moi"] == 2 and db.query(Campaign).count() == 0  # không đụng chiến dịch
    web = db.query(ContentItem).filter_by(one_plan_id=WEB["id"]).one()
    fb = db.query(ContentItem).filter_by(one_plan_id=FB["id"]).one()
    assert (web.channel, web.status, web.planned_date, web.title) == ("WEB", "IDEA", date(2027, 1, 20), WEB["topic"])
    assert fb.channel == "FACEBOOK" and "ONE-12345678" in web.request_note and "nạp mực bình tân" in web.request_note
    assert web.ai_status == "QUEUED"  # khách bật tự viết: máy Z2 viết như bài thường
    assert {c[3]["app_ref"] for c in _calls(fake, "/accept")} == {f"BAI-{web.id}", f"BAI-{fb.id}"}
    channels = {c[2]["channel"] for c in fake.calls if c[1] == "/ext/v1/content-plan"}
    assert channels == {"video", "wordpress", "facebook_page", "zalo_oa", "google_business"}
    # Lượt sau: không tạo trùng; ONE đã ghi app_ref thì không báo nhận lại.
    fake.plan = [WEB | {"app_ref": f"BAI-{web.id}"}, FB | {"app_ref": f"BAI-{fb.id}"}]
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_moi"] == 0
    assert db.query(ContentItem).count() == 2 and not _calls(fake, "/accept")


@pytest.mark.parametrize("extra", [{"status": "skipped"}, {"taken_by_other_app": True}])
def test_muc_bo_qua_hoac_one_tu_lam_thi_khong_tao_bai(db, owner, td, extra):  # noqa: F811
    fake = FakeOne([WEB | extra])
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_moi"] == 0
    assert db.query(ContentItem).count() == 0 and not _calls(fake, "/accept")


def test_one_bo_muc_thi_bai_chua_len_web_thanh_da_bo(db, owner, td):  # noqa: F811
    fake = FakeOne([WEB])
    one_work.run(db, owner, _http(fake), TODAY)
    item = db.query(ContentItem).one()
    fake.plan = [WEB | {"status": "skipped", "app_ref": f"BAI-{item.id}"}]
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    assert db.get(ContentItem, item.id).status == "DROPPED"


def test_dang_xong_bao_one_kem_link_mot_lan(db, owner, td):  # noqa: F811
    fake = FakeOne([WEB, FB])
    one_work.run(db, owner, _http(fake), TODAY)
    web = db.query(ContentItem).filter_by(one_plan_id=WEB["id"]).one()
    fb = db.query(ContentItem).filter_by(one_plan_id=FB["id"]).one()
    fake.plan = [WEB | {"app_ref": f"BAI-{web.id}"}, FB | {"app_ref": f"BAI-{fb.id}"}]
    # Bài web đăng có link; bài Facebook đăng tay không link (vẫn báo, không kèm url).
    web.status, fb.status = "PUBLISHED", "PUBLISHED"
    publications.for_content(db, web, "DA_DANG", "app", "https://tiema.vn/nap-muc-binh-tan", level=1)
    publications.for_content(db, fb, "DA_DANG", "tuan", "")
    db.commit()
    fake.calls.clear()
    out = one_work.run(db, owner, _http(fake), TODAY)
    assert out["bai_da_bao"] == 2
    told = {c[1]: c[3] for c in _calls(fake, "/posted")}
    assert told == {f"/ext/v1/content-plan/{WEB['id']}/posted": {"app_ref": f"BAI-{web.id}",
                                                                 "url": "https://tiema.vn/nap-muc-binh-tan"},
                    f"/ext/v1/content-plan/{FB['id']}/posted": {"app_ref": f"BAI-{fb.id}"}}
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_da_bao"] == 0 and not _calls(fake, "/posted")
    # Sau đó mới có link cho bài Facebook: báo thêm một lần.
    publications.for_content(db, fb, "DA_DANG", "tuan", "https://www.facebook.com/1_2")
    db.commit()
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_da_bao"] == 1
    assert [c[3] for c in _calls(fake, "/posted")] == [{"app_ref": f"BAI-{fb.id}", "url": "https://www.facebook.com/1_2"}]
    assert "Bài theo kế hoạch ONE: mới 0, báo đã đăng 1." in one_work.summary({"bai_da_bao": 1})


@pytest.mark.parametrize("status,again", [(401, True), (500, True), (404, False), (409, False)])
def test_one_tu_choi_bao_da_dang(db, owner, td, status, again):  # noqa: F811
    fake = FakeOne([WEB])
    one_work.run(db, owner, _http(fake), TODAY)
    item = db.query(ContentItem).one()
    item.status = "PUBLISHED"
    db.commit()
    fake.posted = status
    one_work.run(db, owner, _http(fake), TODAY)
    fake.calls.clear()
    fake.posted = 200
    one_work.run(db, owner, _http(fake), TODAY)
    assert bool(_calls(fake, "/posted")) == again  # lỗi tạm thì lượt sau báo lại; mục không còn của app thì thôi


def test_one_cu_chua_nhan_kenh_bai_thi_bo_qua_em(db, owner, td):  # noqa: F811
    def old_one(request):
        if request.url.path == "/ext/v1/content-plan" and request.url.params["channel"] != "video":
            return httpx.Response(422, json={"detail": "channel"})
        return FakeOne()(request)
    out = one_work.run(db, owner, _http(old_one), TODAY)
    assert out.get("bai_moi") == 0 and db.query(ContentItem).count() == 0


def test_bai_tay_khong_tu_one_khong_bao(db, owner, td):  # noqa: F811
    item = content.create_item(db, owner, td.id, "Bài tự viết", "WEB")
    item.status = "PUBLISHED"
    db.commit()
    fake = FakeOne()
    one_work.run(db, owner, _http(fake), TODAY)
    assert not _calls(fake, "/posted")


def test_one_khong_giao_muc_409_thi_bo_bai_va_thoi_hoi(db, owner, td):  # noqa: F811
    # Review #222 L1: ONE đã soạn bài cho mục / app khác nhận trước → bài "Đã bỏ", máy không tự viết, không hỏi lại.
    fake = FakeOne([WEB], accept=409)
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    item = db.query(ContentItem).one()
    assert item.status == "DROPPED" and item.ai_status is None
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_moi"] == 0
    assert db.query(ContentItem).count() == 1 and not _calls(fake, "/accept")


def test_link_bao_da_dang_chi_lay_dung_kenh_cua_bai(db, owner, td):  # noqa: F811
    # Review #222 L2: bài web có lượt đăng Facebook mới hơn → vẫn báo link web, không lấy link Facebook.
    fake = FakeOne([WEB])
    one_work.run(db, owner, _http(fake), TODAY)
    web = db.query(ContentItem).one()
    fake.plan = [WEB | {"app_ref": f"BAI-{web.id}"}]
    web.status = "PUBLISHED"
    publications.for_content(db, web, "DA_DANG", "app", "https://tiema.vn/nap-muc-binh-tan", level=1)
    pub = publications.for_content(db, web, "DA_DANG", "tuan", "https://www.facebook.com/1_9")
    pub.channel = "FACEBOOK"
    db.commit()
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    assert [c[3] for c in _calls(fake, "/posted")] == [{"app_ref": f"BAI-{web.id}",
                                                       "url": "https://tiema.vn/nap-muc-binh-tan"}]


# ---------- 27/12/2026: Bỏ bài / Lấy lại báo ONE; bài bỏ ở chỗ khác thì lượt đồng bộ báo bù ----------

class FakeOneSkip(FakeOne):
    def __init__(self, plan=(), skip_status=200):
        super().__init__(plan)
        self.skip_status = skip_status

    def __call__(self, request):
        if request.url.path.endswith(("/skip", "/unskip")):
            body = json.loads(request.content)
            assert set(body) == ({"app_ref", "reason"} if request.url.path.endswith("/skip") else {"app_ref"})  # ONE: extra=forbid
            self.calls.append((request.method, request.url.path, {}, body))
            return httpx.Response(self.skip_status, json={"status": "ok"})
        return super().__call__(request)


@pytest.mark.parametrize("status,ok", [(200, True), (404, False)])
def test_bo_bai_va_lay_lai_bao_one(db, owner, td, monkeypatch, status, ok):  # noqa: F811
    from app.errors import BusinessError
    from app.web import content_views
    fake = FakeOneSkip([FB], skip_status=status)
    one_work.run(db, owner, _http(fake), TODAY)
    item = db.query(ContentItem).one()
    monkeypatch.setattr(one_work, "_client", lambda: _http(fake))
    fake.calls.clear()
    content_views._drop(db, owner, item.id, {"reason": "trùng"})
    assert fake.calls == [("POST", f"/ext/v1/content-plan/{FB['id']}/skip", {},
                           {"app_ref": f"BAI-{item.id}", "reason": "app_user"})]
    db.expire_all()
    assert db.get(ContentItem, item.id).status == "DROPPED"
    fake.calls.clear()
    if ok:
        content_views._restore(db, owner, item.id, {})
    else:
        with pytest.raises(BusinessError, match="ONE chưa nhận được"):
            content_views._restore(db, owner, item.id, {})
    assert fake.calls[0][1].endswith("/unskip") and fake.calls[0][3] == {"app_ref": f"BAI-{item.id}"}
    db.expire_all()
    assert db.get(ContentItem, item.id).status in ("IDEA", "DRAFT")  # bài vẫn lấy lại dù ONE chưa nhận


def test_bai_bo_o_cho_khac_luot_dong_bo_bao_one_bo_qua(db, owner, td):  # noqa: F811
    fake = FakeOneSkip([WEB, FB])
    one_work.run(db, owner, _http(fake), TODAY)
    web = db.query(ContentItem).filter_by(one_plan_id=WEB["id"]).one()
    fb = db.query(ContentItem).filter_by(one_plan_id=FB["id"]).one()
    content.drop(db, owner, fb.id, "Dọn 15 phút: bỏ")  # bỏ không qua nút trang bài: chưa báo ONE
    fake.plan = [WEB | {"app_ref": f"BAI-{web.id}"}, FB | {"app_ref": f"BAI-{fb.id}"}]
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    assert _calls(fake, "/skip") == [("POST", f"/ext/v1/content-plan/{FB['id']}/skip", {},
                                      {"app_ref": f"BAI-{fb.id}", "reason": "app_user"})]
    # ONE đã ghi bỏ qua, hoặc mục ONE ghi của app khác / bài khác: không báo nữa.
    for extra in ({"status": "skipped"}, {"app_ref": None}, {"app_ref": "BAI-999999"}):
        fake.plan = [WEB | {"app_ref": f"BAI-{web.id}"}, FB | {"app_ref": f"BAI-{fb.id}"} | extra]
        fake.calls.clear()
        one_work.run(db, owner, _http(fake), TODAY)
        assert not _calls(fake, "/skip")


# ---------- 29/12/2026: làn ONE giao xếp sau bài app (one_lane.py) ----------

GG = WEB | {"id": "11111111-aaaa-4bbb-8ccc-000000000003", "topic": "Nạp mực tận nơi", "keyword": None,
            "channel": "google_business"}      # 20/01/2027 là thứ Tư


def _app_post(db, td, channel, day, status="DRAFT"):
    item = ContentItem(client_id=td.id, title=f"Bài app {channel} {day}", channel=channel, planned_date=day, status=status)
    db.add(item)
    db.commit()
    return item


def test_trung_ngay_voi_bai_app_thi_bai_one_doi_ngay(db, owner, td):  # noqa: F811
    mine = _app_post(db, td, "GOOGLE", date(2027, 1, 20))
    _app_post(db, td, "GOOGLE", date(2027, 1, 19), "DROPPED")   # bài đã bỏ không chiếm ngày
    fake = FakeOne([GG])
    assert one_work.run(db, owner, _http(fake), TODAY)["bai_moi"] == 1
    db.expire_all()
    one = db.query(ContentItem).filter_by(one_plan_id=GG["id"]).one()
    assert (one.status, one.planned_date) == ("IDEA", date(2027, 1, 19)) and not _calls(fake, "/skip")
    assert db.get(ContentItem, mine.id).planned_date == date(2027, 1, 20)


def test_het_ngay_trong_thi_bo_kem_ly_do_va_bao_one(db, owner, td):  # noqa: F811
    for d in range(18, 25):
        _app_post(db, td, "GOOGLE", date(2027, 1, d))
    fake = FakeOne([GG])
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    one = db.query(ContentItem).filter_by(one_plan_id=GG["id"]).one()
    assert one.status == "DROPPED" and one.ai_status is None
    assert any("không còn ngày trống" in (e.note or "") for e in one.events)
    assert [c[1] for c in _calls(fake, "/skip")] == [f"/ext/v1/content-plan/{GG['id']}/skip"]


def test_facebook_het_suat_tuan_thi_bo_bai_one(db, owner, td):  # noqa: F811
    for d in (18, 19, 22):
        _app_post(db, td, "FACEBOOK", date(2027, 1, d))
    fake = FakeOne([FB])
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    one = db.query(ContentItem).filter_by(one_plan_id=FB["id"]).one()
    assert one.status == "DROPPED" and any("đã đủ 3 bài Facebook" in (e.note or "") for e in one.events)
    assert len(_calls(fake, "/skip")) == 1


def _one_post(db, td, day, status="IDEA", channel="GOOGLE"):
    item = ContentItem(client_id=td.id, title="Bài ONE", channel=channel, planned_date=day, status=status, one_plan_id=GG["id"])
    db.add(item)
    db.commit()
    return item


@pytest.mark.parametrize("today,day,status,want", [
    (date(2027, 1, 20), date(2027, 1, 20), "IDEA", date(2027, 1, 21)),      # thứ Ba đã qua, dù gần bằng, không dời về
    (date(2027, 1, 21), date(2027, 1, 20), "IDEA", date(2027, 1, 20)),      # bài đã qua ngày: để yên
    (TODAY, date(2027, 1, 20), "APPROVED", date(2027, 1, 20)),              # anh đã duyệt: để yên
])
def test_xep_cho_khong_dung_bai_qua_ngay_hay_da_duyet(db, owner, td, today, day, status, want):  # noqa: F811
    _app_post(db, td, "GOOGLE", date(2027, 1, 20))
    one = _one_post(db, td, day, status)
    assert one_lane.settle(db, owner, one, today) == ""
    one_lane.give_way(db, owner, td.id, "GOOGLE", day, today)
    db.expire_all()
    assert (db.get(ContentItem, one.id).status, db.get(ContentItem, one.id).planned_date) == (status, want)


def test_tuan_sau_chua_soan_thi_giu_suat_facebook_cho_doi_ai(db, owner, td, monkeypatch):  # noqa: F811
    """Đội AI bật, tuần tới chưa soạn: trừ sẵn số bài Facebook app sẽ soạn rồi mới cho bài ONE."""
    monkeypatch.setattr(team_base, "today_vn", lambda: TODAY)
    monday = date(2027, 1, 18)
    td.team_on, td.team_quota = False, {"mxh": 3, "fb_tuan": 2, "fb_days": [1, 3]}
    db.commit()
    assert team_base.fb_one_room(db, td, monday) == 2
    td.team_on = True
    db.commit()
    assert team_base.fb_one_room(db, td, monday) == 0


def test_bai_web_va_bai_one_da_nhan_truoc_khong_xet_lai(db, owner, td):  # noqa: F811
    _app_post(db, td, "WEB", date(2027, 1, 20))
    fake = FakeOne([WEB, GG])
    one_work.run(db, owner, _http(fake), TODAY)
    one = db.query(ContentItem).filter_by(one_plan_id=GG["id"]).one()
    _app_post(db, td, "GOOGLE", date(2027, 1, 20))
    fake.plan = [WEB | {"app_ref": "BAI-1"}, GG | {"app_ref": f"BAI-{one.id}"}]
    one_work.run(db, owner, _http(fake), TODAY)
    db.expire_all()
    assert {i.planned_date for i in db.query(ContentItem).filter(ContentItem.one_plan_id.is_not(None))} == {date(2027, 1, 20)}


def test_nhan_one_giao_tren_man_hinh(db, owner, td, browser):  # noqa: F811
    one_work.run(db, owner, _http(FakeOne([WEB])), TODAY)
    _app_post(db, td, "WEB", date(2027, 1, 21))
    browser.login("tuan")
    lich = browser.get(f"/khach-hang/{td.id}/lich?thang=2027-01").text
    assert lich.count("tag-one") == 1
    item = db.query(ContentItem).filter_by(one_plan_id=WEB["id"]).one()
    assert "ONE giao</span>" in browser.get(f"/bai/{item.id}").text
