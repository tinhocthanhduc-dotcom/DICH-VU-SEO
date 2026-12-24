"""Anh Tuấn 24/12/2026: Zalo OA và Google mỗi ngày phải có bài. ONE giao bài Google theo ngày, anh duyệt trước nhiều bài,
tới ngày giờ app tự đăng; chưa có người duyệt thì không bao giờ tự đăng."""
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import bundles, content, facebook, google_posts, one_tasks, one_work, ops_center
from app.config import get_settings
from app.errors import BusinessError
from app.models import Action, ContentItem, GoogleBusinessConnection
from app.web_publish import today_vn
from tests.test_bai_google_api import FakeGoogle, connect, google_item, owner, td  # noqa: F401
from tests.test_bai_ke_hoach_one import ONE_KEY, WEB, FakeOne
from tests.test_bai_ke_hoach_one import _http as one_http

PLAN = WEB | {"channel": "google_business", "keyword": None}


def _http(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


def ahead(db, owner, td, days=3, **kw):  # noqa: F811
    i = google_item(db, owner, td, **kw)
    i.planned_date = today_vn() + timedelta(days=days)
    db.commit()
    return i


def at(day, hour=20):
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=facebook.VN)


def test_duyet_truoc_toi_ngay_moi_dang_mot_lan(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    fake = FakeGoogle()
    assert "tự lên Google lúc 19:30" in google_posts.approve(db, owner, i.id)
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "APPROVED" and google_posts.waiting(db, i)
    for now in (None, at(i.planned_date, 19)):  # chưa tới ngày, tới ngày nhưng chưa tới giờ
        assert google_posts.run_due(db, _http(fake), now) == {"dang": 0, "loi": 0}
    assert fake.posts == []
    assert google_posts.run_due(db, _http(fake), at(i.planned_date)) == {"dang": 1, "loi": 0}
    assert google_posts.run_due(db, _http(fake), at(i.planned_date, 21)) == {"dang": 0, "loi": 0}
    assert len(fake.posts) == 1 and fake.posts[0]["summary"] == i.body.strip()
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "PUBLISHED"


def test_khong_co_nguoi_duyet_hen_thi_khong_tu_dang(db, owner, td):  # noqa: F811
    connect(db, td)
    draft = ahead(db, owner, td)
    old = ahead(db, owner, td)  # duyệt theo cách cũ, không bấm hẹn
    content.approve_and_publish(db, owner, old.id, post_social=False, manual=True)
    fake = FakeGoogle()
    assert google_posts.run_due(db, _http(fake), at(draft.planned_date)) == {"dang": 0, "loi": 0}
    assert fake.posts == []


def test_tre_qua_hai_ngay_hoac_mat_ket_noi_thi_cho_nguoi(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    fake = FakeGoogle()
    assert google_posts.run_due(db, _http(fake), at(i.planned_date + timedelta(days=3)))["dang"] == 0
    db.query(GoogleBusinessConnection).update({"status": "LOI"})
    db.commit()
    assert not google_posts.waiting(db, i)
    assert google_posts.run_due(db, _http(fake), at(i.planned_date)) == {"dang": 0, "loi": 0}
    assert fake.posts == []


def test_sua_bai_sau_khi_duyet_thi_khong_tu_dang(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    i = db.get(ContentItem, i.id)
    i.body = "Nội dung khác bản đã duyệt."
    db.commit()
    fake = FakeGoogle()
    assert google_posts.run_due(db, _http(fake), at(i.planned_date))["dang"] == 0
    assert fake.posts == [] and not google_posts.waiting(db, i)


def test_google_loi_thu_toi_da_ba_lan_roi_hien_lai(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    fake = FakeGoogle(400)
    for _ in range(5):
        google_posts.run_due(db, _http(fake), at(i.planned_date))
    assert len(fake.posts) == google_posts.AUTO_TRIES
    assert not google_posts.waiting(db, i)
    [card] = ops_center.google_cards(db, [td.id], {td.id: td}, i.planned_date, 60)
    assert "Tự đăng chưa được" in card.why


def test_loi_truoc_khi_gui_cung_dem_so_lan(db, owner, td, monkeypatch):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    calls = []

    def no_image(*a, **k):
        calls.append(1)
        raise BusinessError("NO_IMAGE", "Bài chưa có ảnh.")
    monkeypatch.setattr(google_posts, "_ready_item", no_image)
    for _ in range(5):
        google_posts.run_due(db, _http(FakeGoogle()), at(i.planned_date))
    assert len(calls) == google_posts.AUTO_TRIES
    assert db.query(Action).filter_by(kind="GBP_POST").one().error == "Bài chưa có ảnh."


def test_khong_ro_google_da_nhan_thi_khong_tu_dang_lai(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    bad = FakeGoogle(502)
    assert google_posts.run_due(db, _http(bad), at(i.planned_date)) == {"dang": 0, "loi": 1}
    assert google_posts.run_due(db, _http(bad), at(i.planned_date, 21)) == {"dang": 0, "loi": 0}
    assert len(bad.posts) == 1 and not google_posts.waiting(db, i)


def test_duyet_hen_kiem_nhu_dang_ngay(db, owner, td, make_user):  # noqa: F811
    connect(db, td)
    for kw, code in (({"photo": False}, "NO_IMAGE"), ({"body": "Giá: [điền giá] đ."}, "GBP_PRICE")):
        i = ahead(db, owner, td, **kw)
        with pytest.raises(BusinessError) as e:
            google_posts.approve(db, owner, i.id)
        assert e.value.code == code
        db.expire_all()
        assert db.get(ContentItem, i.id).status == "DRAFT"


def test_the_va_nut_tren_web(db, owner, td, browser):  # noqa: F811
    connect(db, td)
    i, far = ahead(db, owner, td), ahead(db, owner, td, days=20)
    far.one_plan_id = PLAN["id"]  # ONE giao cả tháng: bài còn xa chưa hiện
    db.commit()
    day = f"{i.planned_date:%d/%m}"
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert f"Duyệt, tự đăng 19:30 ngày {day}</button>" in page and f"/dieu-hanh/google/{far.id}/" not in page
    assert f"Duyệt, tự đăng 19:30 ngày {day}</button>" in browser.get(f"/bai/{i.id}").text
    r = browser.post(f"/bai/{i.id}/duyet-google", data={"csrf": browser.csrf(f"/bai/{i.id}")}, follow_redirects=False)
    assert r.status_code == 303, r.text
    page = browser.get(f"/bai/{i.id}").text
    assert f"Bài sẽ tự lên Google lúc 19:30 ngày {day}" in page and "Đăng lên Google ngay</button>" in page
    assert f"/dieu-hanh/google/{i.id}/" not in browser.get("/dieu-hanh").text


def test_nut_tren_the_dieu_hanh(db, owner, td, browser):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    browser.login("tuan")
    r = browser.post(f"/dieu-hanh/google/{i.id}/duyet", data={"csrf": browser.csrf("/dieu-hanh")}, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    assert google_posts.waiting(db, db.get(ContentItem, i.id))


def test_duyet_ngay_tren_one(db, owner, td):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    ahead(db, owner, td, body="Giá: [điền giá] đ. Bấm Gọi ngay.")
    rows, _ = one_tasks.items(db, td, datetime.now(facebook.VN), actions=True)
    assert [r["id"] for r in rows if r.get("actions")] == [f"GOOGLE:{i.id}"]
    ok, _ = one_tasks._apply(db, owner, {"action": "approve", "item_id": f"GOOGLE:{i.id}"})
    assert ok and google_posts.waiting(db, db.get(ContentItem, i.id))


def test_one_giao_bai_google_ai_viet_du_trung_chu_de_web(db, owner, td, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "one_feed_key", ONE_KEY)
    monkeypatch.setattr(get_settings(), "erp_client_code", td.code)
    td.auto_write = True
    db.commit()
    content.create_item(db, owner, td.id, PLAN["topic"], channel="WEB")
    out = one_work.run(db, owner, one_http(FakeOne([PLAN])), date(2027, 1, 12))
    assert out["bai_moi"] == 1
    item = db.query(ContentItem).filter_by(one_plan_id=PLAN["id"]).one()
    assert (item.channel, item.planned_date, item.ai_status) == ("GOOGLE", date(2027, 1, 20), "QUEUED")
    prompt = content.build_prompt(item)
    assert "KHÔNG ghi giá" in prompt and "[điền giá]" not in prompt  # không để chỗ trống bắt anh điền tay mỗi ngày


@pytest.mark.parametrize("state", ["DANG_LAM", "XONG"])
def test_dang_do_dang_hoac_da_xong_thi_khong_gui_lai(db, owner, td, state):  # noqa: F811
    """Review #228 L1: máy chết giữa lúc gửi (dấu cũ quá hạn), chưa rõ Google đã nhận: lượt sau không tự gửi lại."""
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    key = google_posts.post_key(bundles.current(db, db.get(ContentItem, i.id)))
    db.add(Action(client_id=td.id, business_key=key, kind="GBP_POST", status=state,
                  updated_at=at(today_vn()) - timedelta(days=2)))
    db.commit()
    fake = FakeGoogle()
    assert google_posts.run_due(db, _http(fake), at(i.planned_date)) == {"dang": 0, "loi": 0}
    assert fake.posts == []


def _plan_one(db, monkeypatch, td, i, channel):  # noqa: F811
    monkeypatch.setattr(get_settings(), "one_feed_key", ONE_KEY)
    monkeypatch.setattr(get_settings(), "erp_client_code", td.code)
    i = db.get(ContentItem, i.id)
    i.one_plan_id = PLAN["id"]
    db.commit()
    return FakeOne([PLAN | {"channel": channel, "planned_on": i.planned_date.isoformat(), "status": "skipped",
                            "app_ref": f"BAI-{i.id}"}])


@pytest.mark.parametrize("failed_once", [False, True])
def test_one_bo_muc_da_duyet_hen_thi_khong_tu_dang(db, owner, td, monkeypatch, failed_once):  # noqa: F811
    """Review #228 M1: anh bấm Bỏ qua trên ONE sau khi đã duyệt hẹn."""
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    if failed_once:  # Google từ chối một lần, app còn định thử lại: bỏ mục vẫn phải dừng
        google_posts.run_due(db, _http(FakeGoogle(400)), at(i.planned_date))
    one_work.run(db, owner, one_http(_plan_one(db, monkeypatch, td, i, "google_business")), today_vn())
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "DROPPED"
    fake = FakeGoogle()
    assert google_posts.run_due(db, _http(fake), at(i.planned_date, 21)) == {"dang": 0, "loi": 0}
    assert fake.posts == []
    content.restore(db, owner, i.id)  # lấy lại bài: về nháp, phải duyệt lại mới đăng
    assert google_posts.run_due(db, _http(fake), at(i.planned_date, 22)) == {"dang": 0, "loi": 0} and fake.posts == []


def test_one_bo_muc_khi_chua_ro_google_da_nhan_thi_de_nguoi_xem(db, owner, td, monkeypatch):  # noqa: F811
    connect(db, td)
    i = ahead(db, owner, td)
    google_posts.approve(db, owner, i.id)
    google_posts.run_due(db, _http(FakeGoogle(502)), at(i.planned_date))
    one_work.run(db, owner, one_http(_plan_one(db, monkeypatch, td, i, "google_business")), today_vn())
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "APPROVED"
