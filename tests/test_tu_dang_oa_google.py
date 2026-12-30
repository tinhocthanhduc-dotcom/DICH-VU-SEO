"""Anh Tuấn 24/12/2026: Zalo OA và Google tự duyệt, tự đăng giống Facebook. Bài ONE giao vào phiếu Đội AI khi sắp tới
ngày, chờ đủ giờ, Zalo báo trước, Hoãn được; máy duyệt xong thì lượt mỗi giờ của kênh đăng đúng ngày giờ."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import autopublish_policy, autopublish_switch as sw, content, facebook, google_posts, n8n_api, ops_center, team
from app import zalo_article as zart
from app.errors import BusinessError
from app.models import AuditLog, ContentItem, TeamTask
from app.web_publish import today_vn
from tests.test_bai_google_api import FakeGoogle, connect
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_zalo_bai_viet import BAI, CO_GIA, oa  # noqa: F401


def _policy(db, c, wait=24, **kw):
    c.team_on = True
    autopublish_policy.save(db, None, c, True, 24, wait, 75, **kw)
    db.commit()


@pytest.fixture(autouse=True)
def photo(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.facebook.has_photo", lambda s, i: True)
    monkeypatch.setattr("app.post_image.require", lambda *a, **k: None)
    monkeypatch.setattr("app.zalo_article.make_cover", lambda *a, **k: "ảnh thử")


def _item(db, owner, c, channel="ZALO", days=3, body=BAI, plan="p1"):  # noqa: F811
    i = content.create_item(db, owner, c.id, "Nạp mực tận nơi Bình Tân", channel,
                            (today_vn() + timedelta(days=days)).isoformat())
    content.set_body(db, owner, i.id, pasted=body)
    i.one_plan_id = plan
    i.ai_status = None
    db.commit()
    return i


def _task(db, i):
    db.expire_all()
    return db.query(TeamTask).filter_by(ref=f"content:{i.id}").one_or_none()


def _at(day, hour=20):
    return datetime(day.year, day.month, day.day, hour, tzinfo=facebook.VN)


def _auto(db, owner, start=None):  # noqa: F811
    """Đủ hai lượt tin Zalo: báo trước, rồi tới hạn thì tự duyệt."""
    now = start or datetime.now(timezone.utc)
    team.autopublish(db, owner, now + timedelta(hours=10))
    return team.autopublish(db, owner, now + timedelta(hours=25))


def test_zalo_oa_tu_duyet_roi_len_dung_ngay(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    i = _item(db, owner, noi_bo)
    now = datetime.now(timezone.utc)
    first = team.autopublish(db, owner, now + timedelta(hours=10))
    t = _task(db, i)
    assert t.kind == "BAI_MXH" and team.from_one(t) and [x.id for x, _ in first.upcoming] == [t.id]
    text = "\n".join(n8n_api._auto_lines("https://app", first))
    assert "Zalo OA: " in text and "lên Zalo OA 19:30" in text and sw.hold_link("https://app", t.id) in text
    assert db.get(ContentItem, i.id).status == "DRAFT"
    done = team.autopublish(db, owner, now + timedelta(hours=25))
    assert [x.id for x in done.published] == [t.id]
    i = db.get(ContentItem, i.id)
    assert i.status == "APPROVED" and "tự duyệt" in _task(db, i).note and not oa.created
    assert zart.run_due(db, now=_at(i.planned_date, 19))["dang"] == 0      # chưa tới giờ
    assert zart.run_due(db, now=_at(i.planned_date))["dang"] == 1
    assert zart.run_due(db, now=_at(i.planned_date, 21))["dang"] == 0
    assert len(oa.created) == 1


def test_google_tu_duyet_roi_len_dung_ngay(db, owner, noi_bo):  # noqa: F811
    connect(db, noi_bo)
    _policy(db, noi_bo, social_google=True)
    i = _item(db, owner, noi_bo, "GOOGLE")
    [t] = _auto(db, owner).published
    assert t.ref == f"content:{i.id}"
    i = db.get(ContentItem, i.id)
    fake = FakeGoogle()
    http = httpx.Client(transport=httpx.MockTransport(fake))
    assert google_posts.waiting(db, i) and fake.posts == []
    assert google_posts.run_due(db, http, _at(i.planned_date)) == {"dang": 1, "loi": 0}
    assert google_posts.run_due(db, http, _at(i.planned_date, 21)) == {"dang": 0, "loi": 0}
    assert len(fake.posts) == 1


@pytest.mark.parametrize("channel,on", [("ZALO", {"social_google": True}), ("GOOGLE", {"social_oa": True}),
                                        ("ZALO", {"social": True}), ("GOOGLE", {"social": True})])
def test_khong_bat_o_cua_kenh_thi_cho_nguoi(db, owner, noi_bo, oa, channel, on):  # noqa: F811
    connect(db, noi_bo)
    _policy(db, noi_bo, **on)
    i = _item(db, owner, noi_bo, channel)
    assert _auto(db, owner).published == [] and _task(db, i) is None
    assert db.get(ContentItem, i.id).status == "DRAFT"
    assert "chưa bật tự đăng" in team.why_not_auto(db, None, noi_bo, i)


def test_chi_nhan_bai_one_giao_sap_toi_ngay(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    assert team.adopt_ahead(noi_bo) == 3
    soon, far, past = (_item(db, owner, noi_bo, days=d, plan=f"p{d}") for d in (3, 4, -1))
    hand = _item(db, owner, noi_bo, days=1, plan=None)
    team.refresh(db, [noi_bo.id])
    assert _task(db, soon) is not None
    assert all(_task(db, x) is None for x in (far, past, hand))


def test_hoan_thi_khong_tu_dang(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    i = _item(db, owner, noi_bo)
    now = datetime.now(timezone.utc)
    team.autopublish(db, owner, now + timedelta(hours=10))
    team.set_hold(db, owner, _task(db, i).id, True)
    assert team.autopublish(db, owner, now + timedelta(hours=25)).published == []
    assert db.get(ContentItem, i.id).status == "DRAFT"


def test_co_gia_bao_hanh_thi_cho_nguoi(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    price = _item(db, owner, noi_bo, body=CO_GIA, plan="gia")
    warranty = _item(db, owner, noi_bo, body=BAI.replace("miễn phí", "bảo hành 6 tháng"), plan="bh")
    assert _auto(db, owner).published == []
    assert {db.get(ContentItem, x.id).status for x in (price, warranty)} == {"DRAFT"}


def test_dung_tu_dang_giu_ca_bai_may_da_duyet_bai_nguoi_duyet_van_len(db, owner, noi_bo, oa):  # noqa: F811
    connect(db, noi_bo)
    _policy(db, noi_bo, social_oa=True, social_google=True)
    z, g = _item(db, owner, noi_bo), _item(db, owner, noi_bo, "GOOGLE", plan="p2")
    human = _item(db, owner, noi_bo, days=3, plan=None)
    assert len(_auto(db, owner).published) == 2
    content.approve_and_publish(db, owner, human.id, manual=True)
    sw.stop(db, owner, "Thử")
    fake, when = FakeGoogle(), _at(z.planned_date)
    http = httpx.Client(transport=httpx.MockTransport(fake))
    assert google_posts.run_due(db, http, when)["dang"] == 0 and fake.posts == []
    assert zart.run_due(db, now=when)["dang"] == 1 and len(oa.created) == 1
    assert db.get(ContentItem, human.id).status != "APPROVED" and db.get(ContentItem, z.id).status == "APPROVED"
    sw.resume(db, owner)
    assert google_posts.run_due(db, http, when)["dang"] == 1 and db.get(ContentItem, g.id).status == "PUBLISHED"


def test_go_bai_chua_toi_gio_thi_go_hen(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    i = _item(db, owner, noi_bo)
    [t] = _auto(db, owner).published
    t.done_at = datetime.now(timezone.utc)
    db.commit()
    assert "gỡ hẹn" in team.undo_auto(db, owner, t.id).note
    assert db.get(ContentItem, i.id).status == "DRAFT"
    team.refresh(db, [noi_bo.id])
    assert db.query(TeamTask).filter_by(ref=f"content:{i.id}").count() == 1   # không tự nhận lại
    assert zart.run_due(db, now=_at(i.planned_date))["dang"] == 0 and not oa.created


def test_bai_da_len_oa_thi_khong_go_tu_app(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    i = _item(db, owner, noi_bo)
    [t] = _auto(db, owner).published
    zart.run_due(db, now=_at(i.planned_date))
    t = _task(db, i)
    t.done_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(BusinessError, match="Zalo OA"):
        team.undo_auto(db, owner, t.id)


def test_bai_may_duyet_loi_het_luot_thu_moi_tinh_mot_lan_loi(db, owner, noi_bo):  # noqa: F811
    connect(db, noi_bo)
    _policy(db, noi_bo, social_google=True)
    i = _item(db, owner, noi_bo, "GOOGLE")
    _auto(db, owner)
    http = httpx.Client(transport=httpx.MockTransport(FakeGoogle(400)))
    for n in range(1, google_posts.AUTO_TRIES + 2):
        google_posts.run_due(db, http, _at(i.planned_date))
        assert sw.state(db).get("loi_lien_tiep", 0) == (1 if n >= google_posts.AUTO_TRIES else 0)
    assert not sw.stopped(db)


def test_the_google_co_gio_tu_dang_va_nut_hoan(db, owner, noi_bo):  # noqa: F811
    connect(db, noi_bo)
    _policy(db, noi_bo, social_google=True)
    i = _item(db, owner, noi_bo, "GOOGLE")
    team.refresh(db, [noi_bo.id])
    [card] = [q for q in ops_center.queue(db, [noi_bo], datetime.now(timezone.utc)) if q.kind == "GOOGLE"]
    assert card.task.ref == f"content:{i.id}" and card.auto_due is not None


def test_trang_tu_dong_luu_hai_o_moi(db, owner, noi_bo, browser):  # noqa: F811
    browser.login("tuan")
    import re
    page = browser.get("/tu-dong").text
    assert "tu_dang_oa" in page and "tu_dang_google" in page and "bài ONE giao thêm chỉnh ở ONE" in page
    csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
    r = browser.post(f"/tu-dong/{noi_bo.id}/tu-dang", data={
        "csrf": csrf, "tu_dang": "1", "tu_dang_oa": "1", "tu_dang_google": "1", "cho_sua": "24", "cho_moi": "24",
        "diem_moi": "75"}, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    a = team.auto(noi_bo)
    assert a["tu_dang_oa"] == a["tu_dang_google"] == 1 and a["tu_dang_mxh"] == 0
    assert db.query(AuditLog).filter_by(action="autopublish.policy").order_by(AuditLog.id.desc()).first() \
        .detail["social_oa"] is True
    autopublish_policy.save(db, None, noi_bo, True, 24, 24, 75, new_posts=False)   # chỗ gọi cũ không làm mất ô đã bật
    assert team.auto(noi_bo)["tu_dang_oa"] == 1


OFF = {"o_kenh": lambda db, c: autopublish_policy.save(db, None, c, True, 24, 24, 75, social_oa=False, social_google=False),
       "ca_tu_dang": lambda db, c: autopublish_policy.save(db, None, c, False, 24, 24, 75),
       "doi_ai": lambda db, c: setattr(c, "team_on", False)}


@pytest.mark.parametrize("how", sorted(OFF))
def test_tat_sau_khi_may_da_duyet_thi_bai_nam_lai(db, owner, noi_bo, oa, how):  # noqa: F811
    """Review #229 M1: xét công tắc ngay lúc đăng; bài người duyệt giữ lịch; bật lại thì đăng tiếp."""
    connect(db, noi_bo)
    _policy(db, noi_bo, social_oa=True, social_google=True)
    z, g = _item(db, owner, noi_bo), _item(db, owner, noi_bo, "GOOGLE", plan="p2")
    human = _item(db, owner, noi_bo, plan=None)
    assert len(_auto(db, owner).published) == 2
    content.approve_and_publish(db, owner, human.id, manual=True)
    OFF[how](db, noi_bo)
    db.commit()
    fake, when = FakeGoogle(), _at(z.planned_date)
    http = httpx.Client(transport=httpx.MockTransport(fake))
    assert google_posts.run_due(db, http, when)["dang"] == 0 and fake.posts == []
    assert zart.run_due(db, now=when)["dang"] == 1 and db.get(ContentItem, human.id).status != "APPROVED"
    z, g = db.get(ContentItem, z.id), db.get(ContentItem, g.id)
    assert z.status == g.status == "APPROVED" and zart.state(db, z)["giu"]
    assert not google_posts.waiting(db, g)                      # thẻ Google hiện lại cho người
    google_posts.approve(db, owner, g.id)                       # người bấm hẹn lại: thành bài người duyệt
    assert google_posts.run_due(db, http, when)["dang"] == 1
    _policy(db, noi_bo, social_oa=True)
    assert zart.run_due(db, now=when)["dang"] == 1


def test_tat_o_sau_khi_nhan_phieu_thi_may_khong_duyet(db, owner, noi_bo, oa):  # noqa: F811
    _policy(db, noi_bo, social_oa=True)
    i = _item(db, owner, noi_bo)
    team.refresh(db, [noi_bo.id])
    _policy(db, noi_bo, social_oa=False)
    assert _task(db, i) is not None and _auto(db, owner).published == []
    assert team.why_not_auto(db, _task(db, i), noi_bo) == "chưa bật tự đăng Zalo OA"
