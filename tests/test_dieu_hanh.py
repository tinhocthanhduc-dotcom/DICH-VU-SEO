"""Growth OS Đợt 4 (D4-4): Trung tâm điều hành (thẻ chiến dịch, hàng chờ duyệt chung, cảnh báo, chi phí AI)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import autopublish_policy, campaigns, content, ops_center
from app import products as psvc
from app.clients import ClientInput, assign_member, create_client
from app.models import CampaignPlan, ContentItem, TeamTask
from tests.test_doi_ai_dot_2 import AI, MON


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    c.team_on, c.auto_write = True, False
    db.commit()
    return c


@pytest.fixture
def ngoai(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm Ngoài", status="ACTIVE", package="SEO_DIA_PHUONG"))
    c.auto_write = False
    db.commit()
    return c


def _draft(db, owner, client, title, body=AI):
    i = content.create_item(db, owner, client.id, title)
    content.set_body(db, owner, i.id, pasted=body)
    i = db.get(ContentItem, i.id)
    i.ai_status = None
    db.commit()
    return i


@pytest.fixture
def setup(db, owner, td, ngoai):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "model": "136X"})
    camp = campaigns.create(db, owner, td.id, {"name": "136X tháng 1", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                               "end_date": "2027-02-07", "ref_code": "TD136X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB"]}))
    campaigns.save_plan(db, owner, camp.id, {"message": "Hộp mực 136X in rõ, dễ thay.",
                                             "schedule": "Tuần 1 | Web | Bài giới thiệu"})
    fix = _draft(db, owner, td, "Sửa bài nạp mực")
    autopublish_policy.save(db, owner, td, True, 24, 48, 70)
    t = TeamTask(client_id=td.id, week_start=MON, role="SEO", kind="BAI_SUA", ref=f"content:{fix.id}", title="Sửa bài",
                 status="CHO_DUYET", ready_at=datetime.now(timezone.utc) - timedelta(hours=2))
    db.add(t)
    other = _draft(db, owner, ngoai, "Bài tiệm ngoài")
    db.commit()
    return {"camp": camp, "fix": fix, "task": t, "other": other}


def test_hang_cho_gom_moi_thu_va_canh_bao(db, owner, setup):
    o = ops_center.build(db, owner)
    kinds = {(q.kind, q.id) for q in o.queue}
    assert ("BAI", setup["fix"].id) in kinds and ("BAI", setup["other"].id) in kinds
    assert ("KE_HOACH", setup["camp"].id) in kinds
    card = next(q for q in o.queue if q.id == setup["fix"].id)
    assert card.task.id == setup["task"].id and card.auto_due is not None  # bài + phiếu gộp một thẻ, có giờ tự đăng
    assert o.queue[0].id == setup["fix"].id  # việc sắp tự đăng lên đầu
    assert [k.c.id for k in o.campaigns] == [setup["camp"].id] and o.campaigns[0].plan_status == "NHAP"
    assert any("Tiệm Ngoài" in a.text or "việc AI đang nằm chờ" in a.text for a in o.alerts)
    assert "allocated" in o.cost


def test_trang_va_nut_tren_the(browser, db, owner, setup, monkeypatch):
    browser.login("tuan")
    page = browser.get("/dieu-hanh")
    assert page.status_code == 200 and "Hàng chờ duyệt" in page.text and "136X tháng 1" in page.text
    assert "Sẽ tự đăng lúc" in page.text
    r = browser.submit(f"/dieu-hanh/phieu/{setup['task'].id}/hoan", {}, page="/dieu-hanh")
    assert "ok=" in r.headers["location"]
    db.expire_all()
    assert db.get(TeamTask, setup["task"].id).hold is True
    r = browser.submit(f"/dieu-hanh/ke-hoach/{setup['camp'].id}/duyet", {}, page="/dieu-hanh")
    assert "ok=" in r.headers["location"]
    assert db.scalar(select(CampaignPlan).where(CampaignPlan.campaign_id == setup["camp"].id)).status == "DA_DUYET"
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))
    browser.submit(f"/dieu-hanh/bai/{setup['fix'].id}/duyet", {}, page="/dieu-hanh")
    assert done == [setup["fix"].id]  # khách nội bộ: duyệt & đăng
    browser.submit(f"/dieu-hanh/bai/{setup['other'].id}/duyet", {}, page="/dieu-hanh")
    db.expire_all()
    assert db.get(ContentItem, setup["other"].id).status == "TEAM_OK"  # khách ngoài: nhóm duyệt, chờ gửi khách


def test_bien_tap_chi_thay_khach_duoc_giao_khong_thay_doanh_thu(browser, db, owner, td, ngoai, setup, make_user):
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, ngoai.id, nv.id, True)
    o = ops_center.build(db, nv)
    assert {q.client.id for q in o.queue} == {ngoai.id} and o.campaigns == [] and "allocated" not in o.cost
    browser.login("nhanvien")
    page = browser.get("/dieu-hanh")
    assert page.status_code == 200 and "Sửa bài nạp mực" not in page.text and "Nhóm duyệt" not in page.text
    r = browser.submit(f"/dieu-hanh/bai/{setup['fix'].id}/duyet", {}, page="/dieu-hanh")
    assert r.status_code == 404  # bài của khách không được giao: không thấy
