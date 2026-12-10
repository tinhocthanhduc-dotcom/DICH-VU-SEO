"""Tăng tốc sửa bài điểm SEO thấp (22/11/2026): hạn mức "sua" riêng mỗi tuần, ưu tiên bài dưới 50 có lượt hiện Google,
không chiếm suất bài mới; số liệu Search Console tự quét lại mỗi ngày."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app import content, n8n_api, planner, team
from app.clients import ClientInput, create_client, save_brand
from app.models import ContentItem, Keyword, WebItem

SAT = date(2026, 11, 21)
MON = date(2026, 11, 23)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="0",
                                             website="https://thanhduc.vn"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân"})
    c.auto_write, c.team_on = False, True
    db.commit()
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _post(db, c, wp_id, score, impr=0):
    db.add(WebItem(client_id=c.id, kind="post", wp_id=wp_id, title=f"Bài máy in {wp_id}", link=f"https://thanhduc.vn/b{wp_id}/",
                   content="<p>Bài cũ về máy in.</p>", score=score, gsc={"at": "2026-11-20", "impr": impr}))


def test_uu_tien_duoi_50_co_luot_hien_va_rai_deu_tuan(db, owner, td):
    _post(db, td, 1, 30, 0)
    _post(db, td, 2, 45, 120)
    _post(db, td, 3, 70, 900)
    _post(db, td, 4, 20, 5)
    _post(db, td, 5, 85, 2000)    # đã tốt: không sửa
    _post(db, td, 6, 60, 0)
    db.commit()
    td.team_quota = {"sua": 4}
    db.commit()
    r = team.run_client(db, owner, td.id, SAT)
    fix = [t for t in r.made if t.kind == "BAI_SUA"]
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in fix]
    assert [i.update_ref for i in items] == ["post:2", "post:4", "post:1", "post:3"]
    assert all(i.purpose == planner.FIX_PURPOSE for i in items)
    assert all(t.data == {"nguon": "diem_thap"} for t in fix)
    assert "Điểm SEO 45/100, Google cho hiện 120 lần/28 ngày" in fix[0].reason
    days = [i.planned_date for i in items]
    assert days == sorted(days) and days[0] == MON and days[-1] <= MON + timedelta(days=5)
    # Chạy lại cùng tuần: không thêm bài.
    assert [t for t in team.run_client(db, owner, td.id, SAT).made if t.kind == "BAI_SUA"] == []
    assert db.query(ContentItem).count() == 4


def test_khong_chiem_suat_bai_moi_va_tat_duoc(db, owner, td):
    for i in range(1, 4):
        _post(db, td, i, 40, 10)
    for k in ("nạp mực bình tân", "sửa máy in bình tân"):
        db.add(Keyword(client_id=td.id, keyword=k, keyword_plain=k, area="Bình Tân", status="CHOSEN"))
    td.team_quota = {"sua": 2}
    td.weekly_posts = 2
    db.commit()
    # Bài sửa thêm đã nằm trong tuần thì bộ lập lịch vẫn xếp đủ 2 bài mỗi tuần.
    team.run_client(db, owner, td.id, SAT)
    week = [i for i in db.query(ContentItem).all() if i.planned_date and MON <= i.planned_date <= MON + timedelta(days=6)]
    assert len([i for i in week if i.purpose == planner.FIX_PURPOSE]) == 2
    assert len([i for i in week if i.purpose != planner.FIX_PURPOSE]) == 2
    assert planner.plan_week(db, owner, td.id, MON).items == []  # đã đủ, chạy lại không thêm
    # Hạn mức 0: không sửa thêm.
    td.team_quota = {"sua": 0}
    db.commit()
    assert [t for t in team.run_client(db, owner, td.id, date(2026, 11, 28)).made
            if (t.data or {}).get("nguon") == "diem_thap"] == []


def test_bai_vua_sua_khong_lay_lai(db, owner, td):
    _post(db, td, 1, 30, 50)
    _post(db, td, 2, 35, 10)
    db.commit()
    content.create_item(db, owner, td.id, "Bài 1", "WEB", update_ref="post:1", update_source="x")
    assert [w.wp_id for w in team.weak_posts(db, td, SAT)] == [2]


def test_quet_search_console_moi_ngay(db, owner, td, monkeypatch):
    calls = []
    monkeypatch.setattr("app.opportunities.scan", lambda s, c, *a, **k: calls.append(c.code) or 0)
    now = datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc)
    td.gsc_site = "https://thanhduc.vn/"
    td.gsc_scanned_at = now - timedelta(hours=3)
    db.commit()
    assert n8n_api.refresh_gsc(db, now) == [] and calls == []
    td.gsc_scanned_at = now - timedelta(days=4)
    db.commit()
    assert n8n_api.refresh_gsc(db, now) == [td.code] and calls == [td.code]


def test_quet_loi_khong_lam_hong_tin(db, owner, td, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("mạng")
    monkeypatch.setattr("app.opportunities.scan", boom)
    td.gsc_site = "https://thanhduc.vn/"
    db.commit()
    assert n8n_api.refresh_gsc(db) == []


def test_bai_trong_cap_trung_khong_sua_rieng(db, owner, td):
    from app.models import DupFix
    _post(db, td, 1, 30, 50)
    _post(db, td, 2, 35, 10)
    db.add(DupFix(client_id=td.id, pair_key="post:1|post:9", a_ref="post:1", b_ref="post:9", status="CHO_AI"))
    db.commit()
    assert [w.wp_id for w in team.weak_posts(db, td, SAT)] == [2]


def test_bo_qua_bai_lac_nganh_va_chinh_sach(db, owner, td):
    db.add(WebItem(client_id=td.id, kind="post", wp_id=1, title="Năm 2026 là năm con gì?", link="https://thanhduc.vn/a/",
                   content="<p>x</p>", score=30, gsc={"impr": 500}))
    db.add(WebItem(client_id=td.id, kind="post", wp_id=2, title="Chính sách bảo hành", link="https://thanhduc.vn/b/",
                   content="<p>x</p>", score=20, gsc={"impr": 50}))
    _post(db, td, 3, 40, 10)
    db.commit()
    assert [w.wp_id for w in team.weak_posts(db, td, SAT)] == [3]
