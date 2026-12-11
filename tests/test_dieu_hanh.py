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
    assert ("BAI", setup["other"].id) in kinds and ("KE_HOACH", setup["camp"].id) in kinds
    # Việc sẽ tự đăng trong 24 giờ tới: khối riêng "Máy tự làm" để anh Hoãn kịp, không nằm lẫn trong hàng chờ.
    assert ("BAI", setup["fix"].id) not in kinds
    card = next(q for q in o.auto_soon if q.id == setup["fix"].id)
    assert card.task.id == setup["task"].id and card.auto_due is not None  # bài + phiếu gộp một thẻ, có giờ tự đăng
    assert o.stats.queue == len(o.queue) + len(o.auto_soon)
    assert [k.c.id for k in o.campaigns] == [setup["camp"].id] and o.campaigns[0].plan_status == "NHAP"
    assert any("Tiệm Ngoài" in a.text or "việc AI đang nằm chờ" in a.text for a in o.alerts)
    assert "allocated" in o.cost


def test_trang_va_nut_tren_the(browser, db, owner, setup, monkeypatch):
    monkeypatch.setattr("app.seo_score.score_draft", lambda item: (80, []))  # bài đủ điểm: có nút duyệt nhanh
    browser.login("tuan")
    page = browser.get("/dieu-hanh")
    assert page.status_code == 200 and "Cần anh quyết" in page.text and "136X tháng 1" in page.text
    assert "Sẽ tự đăng trong 24 giờ tới (1)" in page.text and "Sẽ tự đăng lúc" in page.text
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


# ---------- Điều hành là trang chủ duy nhất (rà soát màn hình 17/11/2026) ----------

def test_bai_diem_seo_thap_khong_duyet_nhanh(browser, db, owner, td, monkeypatch):
    item = _draft(db, owner, td, "Bài ngắn quá")
    monkeypatch.setattr("app.seo_score.score_draft", lambda i: (18, []))
    o = ops_center.build(db, owner)
    card = next(q for q in o.queue if q.kind == "BAI" and q.id == item.id)
    assert card.seo == 18 and not card.quick_ok
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Điểm SEO dự kiến 18/100" in page and "Mở bài sửa" in page and f"/dieu-hanh/bai/{item.id}/duyet" not in page
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))
    r = browser.submit(f"/dieu-hanh/bai/{item.id}/duyet", {}, page="/dieu-hanh")
    assert "loi=" in r.headers["location"] and done == []  # gõ thẳng đường dẫn cũng bị chặn


def test_gom_binh_luan_khach_hoi_co_hoi_vao_hang_cho(browser, db, owner, td, make_user):
    from app.models import FacebookComment, Lead, SalesOpportunity
    now = datetime.now(timezone.utc)
    db.add_all([
        FacebookComment(client_id=td.id, comment_id="c1", message="Giá bao nhiêu shop?", status="CHO_ANH", kind="HOI_GIA"),
        FacebookComment(client_id=td.id, comment_id="c2", message="Cảm ơn shop", status="DA_TRA_LOI", kind="THUONG",
                        replied_by="Máy tự trả lời", replied_at=now - timedelta(hours=1)),
        Lead(client_id=td.id, code="L1", at=now - timedelta(hours=30), channel="ZALO", need="Nạp mực 3 máy"),
        Lead(client_id=td.id, code="L2", at=now - timedelta(hours=30), channel="ZALO", need="Đã báo", status="DA_BAO_GIA"),
        SalesOpportunity(client_id=td.id, kind="TON_CHAM", key="A", title="Đẩy hộp mực tồn chậm", score=3),
        SalesOpportunity(client_id=td.id, kind="BIEN_TOT", key="B", title="Mã biên tốt", score=9),
    ])
    db.commit()
    o = ops_center.build(db, owner)
    by_kind = {}
    for q in o.queue:
        by_kind.setdefault(q.kind, []).append(q)
    assert [q.title for q in by_kind["BINH_LUAN"]] == ["Bình luận Facebook · Hỏi giá"]
    assert [q.title for q in by_kind["KHACH_HOI"]] == ["Khách hỏi L1"] and by_kind["KHACH_HOI"][0].late
    assert {q.title for q in by_kind["CO_HOI"]} == {"Đẩy hộp mực tồn chậm", "Mã biên tốt"}
    assert o.queue[0].late  # việc quá hạn lên đầu
    assert any("Tự trả lời 1 bình luận" in d.text for d in o.auto_done)
    assert o.stats.leads_7d == 2
    # Người duyệt được giao khách: không thấy đề xuất Biên tốt (chỉ Chủ).
    nv = make_user("duyet", "approver")
    assign_member(db, owner, td.id, nv.id, True)
    titles = {q.title for q in ops_center.build(db, nv).queue if q.kind == "CO_HOI"}
    assert titles == {"Đẩy hộp mực tồn chậm"}
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Chưa báo giá, quá 24 giờ" in page and "Hỏi giá: máy không tự trả lời" in page and "Xem đề xuất" in page


def test_trang_chu_chuyen_ve_dieu_hanh_menu_bo_viec_hom_nay(browser, owner):
    browser.login("tuan")
    r = browser.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dieu-hanh"
    page = browser.get("/dieu-hanh").text
    assert ">Việc hôm nay<" not in page and "Hệ thống ổn" in page


def test_bai_da_duyet_hen_dang_thi_phieu_roi_khoi_hang_cho(db, owner, td):
    """Bài 19 (22/11/2026): duyệt ở trang bài, Facebook hẹn đăng, mà thẻ phiếu vẫn nằm ở "Cần anh quyết"."""
    item = _draft(db, owner, td, "Máy in Canon LBP 8730i")
    t = TeamTask(client_id=td.id, week_start=MON, role="MXH", kind="BAI_MXH", ref=f"content:{item.id}",
                 title="Máy in Canon LBP 8730i", status="CHO_DUYET", ready_at=datetime.now(timezone.utc))
    db.add(t)
    item.status = "ON_WEB_DRAFT"  # đã duyệt, Facebook hẹn giờ đăng
    db.commit()
    o = ops_center.build(db, owner)
    assert all(q.task is None or q.task.id != t.id for q in o.queue + o.auto_soon)
    db.expire_all()
    assert db.get(TeamTask, t.id).status == "XONG"


def test_the_bai_ghi_vi_sao_chua_tu_dang(browser, db, owner, td):
    """22/11/2026: bài nháp không có hẹn tự đăng thì thẻ ghi lý do (anh không phải đoán)."""
    autopublish_policy.save(db, owner, td, True, 24, 24, 75)
    i = _draft(db, owner, td, "Mẹo giữ máy in bền")
    card = next(q for q in ops_center.queue(db, [db.get(type(td), td.id)], datetime.now(timezone.utc), owner)
                if q.kind == "BAI" and q.id == i.id)
    assert card.auto_due is None and "không do Đội AI giao" in card.not_auto
    browser.login("tuan")
    assert "Chưa tự đăng (" in browser.get("/dieu-hanh").text


def test_bai_google_dang_tay_o_dieu_hanh(db, owner, td, browser):
    """11/12/2026: bài Google Business máy viết xong hiện thẻ riêng ở Điều hành: chép nội dung, bấm Đã đăng lên Google."""
    from app.web_publish import today_vn
    i = content.create_item(db, owner, td.id, "Nạp mực tận nơi", channel="GOOGLE",
                            planned_date=today_vn().isoformat())
    content.set_body(db, owner, i.id, pasted="Máy in báo hết mực? Thợ có mặt trong ngày. Bấm Gọi ngay để hẹn giờ.")
    i = db.get(ContentItem, i.id)
    i.ai_status = None
    old = content.create_item(db, owner, td.id, "Bài Google cũ", channel="GOOGLE",
                              planned_date=(today_vn() - timedelta(days=30)).isoformat())
    content.set_body(db, owner, old.id, pasted="Bài cũ trước khi tắt.")
    db.get(ContentItem, old.id).ai_status = None
    db.commit()
    cards = [q for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind == "GOOGLE"]
    assert [q.id for q in cards] == [i.id] and "Thợ có mặt trong ngày" in cards[0].text
    browser.login("tuan")
    page = browser.get("/dieu-hanh")
    assert "Bài Google Maps (đăng tay)" in page.text and "Chép nội dung" in page.text
    r = browser.submit(f"/dieu-hanh/google/{i.id}/da-dang", {}, page="/dieu-hanh")
    assert r.status_code == 303 and "loi=" not in r.headers["location"], r.headers["location"]
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "PUBLISHED"
    assert not [q for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind == "GOOGLE"]
