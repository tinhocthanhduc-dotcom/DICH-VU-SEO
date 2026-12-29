"""Bài Zalo OA và Google hằng ngày app tự soạn, không cần ONE (29/12/2026)."""
from datetime import datetime, timedelta, timezone

import pytest

from app import daily_posts, team
from app.errors import BusinessError
from app.models import ContentItem, TeamTask, WebItem
from tests.test_doi_ai import MON, SAT, no_network, owner, td  # noqa: F401

WEEK = [MON + timedelta(days=d) for d in range(7)]


@pytest.fixture(autouse=True)
def noi_kenh(monkeypatch):
    monkeypatch.setattr("app.zalo_article.ready", lambda s, cid: True)
    monkeypatch.setattr("app.google_business.ready", lambda s, cid: True)


@pytest.fixture
def web(db, td):  # noqa: F811
    td.weekly_posts, td.team_quota = 0, {"mxh": 0}
    for n in range(1, 21):
        db.add(WebItem(client_id=td.id, kind="post" if n % 2 else "product", wp_id=n, title=f"Trang số {n}",
                       link=f"https://thanhduc.vn/trang-{n}/", gsc={"impr": n}))
    db.commit()
    return td


def _items(db, c, channel):
    return db.query(ContentItem).filter_by(client_id=c.id, channel=channel).order_by(ContentItem.planned_date).all()


def test_moi_ngay_mot_bai_moi_kenh(db, owner, web):  # noqa: F811
    team.run_client(db, owner, web.id, SAT)
    oa, gg = _items(db, web, "ZALO"), _items(db, web, "GOOGLE")
    assert [i.planned_date for i in oa] == WEEK and [i.planned_date for i in gg] == WEEK
    links = [i.target_url for i in oa + gg]
    assert len(set(links)) == 14                                   # không trang nào lên hai kênh cùng lượt
    assert all(i.ai_status == "QUEUED" and "Không ghi giá" in i.request_note for i in oa + gg)
    assert "Không tự nêu thông số" in next(i for i in oa if not i.title.startswith("Chia sẻ")).request_note
    n = db.query(TeamTask).count()
    team.run_client(db, owner, web.id, SAT)                        # bấm lại không thêm
    assert db.query(TeamTask).count() == n


def test_tuan_dang_chay_cung_duoc_lap(db, owner, web):  # noqa: F811
    team.run_client(db, owner, web.id, MON)                        # sáng Thứ 2: tuần này còn từ Thứ 4, và cả tuần sau
    days = [i.planned_date for i in _items(db, web, "ZALO")]
    assert days == WEEK[2:] + [d + timedelta(days=7) for d in WEEK]
    first = db.query(TeamTask).filter_by(ref=f"content:{_items(db, web, 'ZALO')[0].id}").one()
    assert first.week_start == MON


def test_ngay_da_co_bai_thi_thoi(db, owner, web):  # noqa: F811
    db.add(ContentItem(client_id=web.id, title="Bài ONE giao", channel="ZALO", planned_date=WEEK[2],
                       one_plan_id="11111111-aaaa-4bbb-8ccc-000000000001", status="IDEA"))
    db.add(ContentItem(client_id=web.id, title="Bài đã bỏ", channel="ZALO", planned_date=WEEK[4], status="DROPPED"))
    db.commit()
    team.run_client(db, owner, web.id, SAT)
    live = [i for i in _items(db, web, "ZALO") if i.status != "DROPPED"]
    assert [i.planned_date for i in live] == WEEK
    assert [i.planned_date for i in live if i.one_plan_id] == [WEEK[2]]   # bài ONE giữ nguyên chỗ


def test_so_bai_moi_tuan_va_kenh_chua_noi(db, owner, web, monkeypatch):  # noqa: F811
    web.team_quota = {"mxh": 0, "oa_tuan": 3, "google_tuan": 7}
    db.commit()
    monkeypatch.setattr("app.google_business.ready", lambda s, cid: None)
    team.run_client(db, owner, web.id, SAT)
    assert [i.planned_date for i in _items(db, web, "ZALO")] == [WEEK[0], WEEK[2], WEEK[4]]
    assert _items(db, web, "GOOGLE") == []


def test_khong_lay_suat_va_nguon_cua_facebook(db, owner, web):  # noqa: F811
    web.team_quota = {"mxh": 0}
    db.commit()
    team.run_client(db, owner, web.id, SAT)
    web.team_quota = {"mxh": 2}                                    # sau đó anh nâng hạn mức: Facebook vẫn đủ suất
    db.commit()
    team.run_client(db, owner, web.id, SAT)
    assert len(_items(db, web, "FACEBOOK")) == 2


def test_het_nguon_thi_bao_chu_khong_lap_lai(db, owner, web):  # noqa: F811
    db.query(WebItem).filter(WebItem.wp_id > 4).delete()
    db.commit()
    run = team.run_client(db, owner, web.id, SAT)
    assert len(_items(db, web, "ZALO")) == 4 and _items(db, web, "GOOGLE") == []
    assert any("Zalo" in n and "thiếu 3 bài" in n for n in run.notes)


def test_luu_so_bai(db, owner, td):  # noqa: F811
    form = {"weekly_posts": "4", "oa_tuan": "5", "google_tuan": "0"}
    team.save_settings(db, owner, td.id, form)
    assert (daily_posts.per_week(td, "ZALO"), daily_posts.per_week(td, "GOOGLE")) == (5, 0)
    team.save_settings(db, owner, td.id, {"weekly_posts": "4"})     # form không có ô thì giữ số cũ
    assert daily_posts.per_week(td, "ZALO") == 5
    with pytest.raises(BusinessError):
        team.save_settings(db, owner, td.id, {**form, "oa_tuan": "8"})


def test_loi_dan_may_viet_khong_cho_ghi_gia(db, owner, web):  # noqa: F811
    from app.content import build_prompt
    for w in db.query(WebItem):
        w.excerpt = "Nạp mực tận nơi từ 120.000đ"
    db.commit()
    team.run_client(db, owner, web.id, SAT)
    for i in _items(db, web, "GOOGLE") + _items(db, web, "ZALO"):
        prompt = build_prompt(i)
        assert "Không tự nêu thông số" in prompt and "GIÁ: chỉ ghi con số" not in prompt, i.title
    assert "KHÔNG ghi giá" in build_prompt(_items(db, web, "GOOGLE")[0])


def test_hang_cho_chi_hien_bai_trong_7_ngay(db, owner, web, monkeypatch):  # noqa: F811
    from app import ops_center
    monkeypatch.setattr(ops_center, "today_vn", lambda: MON)
    team.run_client(db, owner, web.id, MON)                        # soạn từ thứ Tư tuần này tới hết tuần sau
    for i in _items(db, web, "ZALO") + _items(db, web, "GOOGLE"):
        i.body, i.ai_status, i.status = "Bài đã viết.", None, "DRAFT"
    db.commit()
    team.refresh(db, [web.id])
    cards = ops_center.queue(db, [web], datetime(MON.year, MON.month, MON.day, 3, tzinfo=timezone.utc))
    assert not [q for q in cards if q.kind == "PHIEU"]             # bài còn xa không lọt vào dưới dạng phiếu
    shown = [db.get(ContentItem, q.id) for q in cards if q.kind in ("BAI", "GOOGLE")]
    assert {i.channel for i in shown} == {"ZALO", "GOOGLE"} and max(i.planned_date for i in shown) == MON + timedelta(days=7)


def test_khong_lap_lai_trang_trong_60_ngay(db, owner, web):  # noqa: F811
    team.run_client(db, owner, web.id, SAT)
    used = {i.target_url for i in _items(db, web, "ZALO")}
    assert not used & {w.link for w in daily_posts.sources(db, web, "ZALO", SAT)}
    for i in _items(db, web, "ZALO"):
        i.created_at = i.created_at - timedelta(days=400)
    db.commit()
    assert used <= {w.link for w in daily_posts.sources(db, web, "ZALO", SAT)}


def test_bai_hang_ngay_khong_lam_het_nguon_chia_se_cua_facebook(db, owner, web):  # noqa: F811
    from app import team_plan
    team.run_client(db, owner, web.id, SAT)
    assert _items(db, web, "ZALO") and team_plan._social_links(db, web) == set()
