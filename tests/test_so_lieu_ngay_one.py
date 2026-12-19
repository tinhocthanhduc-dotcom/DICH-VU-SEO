"""ONE-191 (L4 M2): app gửi ONE số cộng dồn mỗi ngày của mục ONE đã đăng; video theo kế hoạch ONE báo đã đăng."""
from datetime import datetime, timezone

import pytest

from app import one_work, publications
from app.models import ContentItem, ShortVideo, ZaloOaArticle
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_bai_ke_hoach_one import FB, TODAY, WEB, FakeOne, _calls, _http, td  # noqa: F401

ZALO = WEB | {"id": "11111111-aaaa-4bbb-8ccc-000000000003", "topic": "Bài Zalo OA", "channel": "zalo_oa"}
VID_PLAN = "11111111-aaaa-4bbb-8ccc-000000000009"


def _posted_items(db, owner, td, fake):  # noqa: F811
    one_work.run(db, owner, _http(fake), TODAY)
    out = {}
    for plan in (WEB, FB, ZALO):
        item = db.query(ContentItem).filter_by(one_plan_id=plan["id"]).one()
        item.status = "PUBLISHED"
        out[plan["channel"]] = item
    fake.plan = [p | {"app_ref": f"BAI-{out[p['channel']].id}"} for p in (WEB, FB, ZALO)]
    fb = out["facebook_page"]
    pub = publications.for_content(db, fb, "DA_DANG", "app", "https://www.facebook.com/1_2", level=1)
    pub.metrics, pub.metrics_at = {"reactions": 4, "comments": 2, "shares": 1, "reach": 300, "clicks": True,
                                   "other": 9}, datetime.now(timezone.utc)
    db.add(ZaloOaArticle(client_id=td.id, zl_id="zl1", title="Bài Zalo OA", views=50, shares=3,
                         content_id=out["zalo_oa"].id))
    db.commit()
    return out


def test_gui_so_moi_ngay_cua_bai_da_dang(db, owner, td):  # noqa: F811
    fake = FakeOne([WEB, FB, ZALO], stats=200)
    out = _posted_items(db, owner, td, fake)
    fake.calls.clear()
    counts = one_work.run(db, owner, _http(fake), TODAY)
    [call] = _calls(fake, "/stats")
    assert call[3]["day"] == TODAY.isoformat()
    sent = {i["app_ref"]: i["metrics"] for i in call[3]["items"]}
    assert sent == {f"BAI-{out['facebook_page'].id}": {"reactions": 4, "comments": 2, "shares": 1, "views": 300},
                    f"BAI-{out['zalo_oa'].id}": {"views": 50, "shares": 3}}  # web: không gửi; số lạ / bool bỏ
    assert counts["so_ngay"] == 2 and "Số mỗi ngày gửi ONE: 2 mục." in one_work.summary(counts)


@pytest.mark.parametrize("status", [404, 401, 405])
def test_one_cu_chua_nhan_so_ngay_thi_bo_qua_em(db, owner, td, status):  # noqa: F811
    fake = FakeOne([WEB, FB, ZALO], stats=status)
    _posted_items(db, owner, td, fake)
    assert one_work.run(db, owner, _http(fake), TODAY)["so_ngay"] == 0


def test_video_ke_hoach_one_bao_da_dang_va_so_xem(db, owner, td):  # noqa: F811
    v = ShortVideo(client_id=td.id, title="Video ONE", kind="THANH", status="DA_DANG", clips=[], one_plan_id=VID_PLAN,
                   posts=[{"kenh": "TIKTOK", "url": "https://www.tiktok.com/@a/video/1", "views": 120},
                          {"kenh": "SHORTS", "url": "http://bad", "views": 30}, {"kenh": "FB", "views": "x"}])
    db.add(v)
    db.commit()
    fake = FakeOne(stats=200)
    one_work.run(db, owner, _http(fake), TODAY)
    assert [c[3] for c in _calls(fake, "/posted")] == [{"app_ref": f"VID-{v.id}",
                                                       "url": "https://www.tiktok.com/@a/video/1"}]
    [call] = _calls(fake, "/stats")
    assert call[3]["items"] == [{"id": VID_PLAN, "app_ref": f"VID-{v.id}", "metrics": {"views": 150}}]
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    assert not _calls(fake, "/posted")  # báo một lần
    # Video chưa đăng nơi nào: không báo, không gửi số.
    v2 = ShortVideo(client_id=td.id, title="Chưa đăng", kind="THANH", status="CHO_KB", clips=[],
                    one_plan_id="11111111-aaaa-4bbb-8ccc-000000000010", posts=[])
    db.add(v2)
    db.commit()
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    assert not _calls(fake, "/posted") and all(i["app_ref"] != f"VID-{v2.id}" for i in _calls(fake, "/stats")[0][3]["items"])


def test_so_chi_lay_luot_da_dang_dung_kenh_va_bai_da_dang(db, owner, td):  # noqa: F811
    # Review #223 L1: số Facebook chỉ lấy từ lượt DA_DANG đúng kênh Facebook; bài chưa PUBLISHED thì không gửi.
    fake = FakeOne([WEB, FB, ZALO], stats=200)
    out = _posted_items(db, owner, td, fake)
    fb = out["facebook_page"]
    now = datetime.now(timezone.utc)
    wrong_channel = publications.for_content(db, fb, "DA_DANG", "app", "https://tiema.vn/x", level=1)
    wrong_channel.channel, wrong_channel.metrics, wrong_channel.metrics_at = "WEB", {"reach": 999}, now
    not_posted = publications.for_content(db, fb, "DA_GO", "app", "", level=1)
    not_posted.metrics, not_posted.metrics_at = {"reach": 888}, now
    out["zalo_oa"].status = "TEAM_OK"  # đưa về chưa đăng
    db.commit()
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    [call] = _calls(fake, "/stats")
    assert {i["app_ref"]: i["metrics"]["views"] for i in call[3]["items"]} == {f"BAI-{fb.id}": 300}
