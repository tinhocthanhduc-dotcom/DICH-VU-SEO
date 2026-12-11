"""Lịch đăng Facebook anh chọn ở trang Đội AI (18/11/2026): thứ trong tuần + giờ đăng; Thành Đức cài sẵn mỗi ngày 1 bài."""
import importlib.util
import os
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from app import facebook, team
from app.errors import BusinessError
from app.models import ContentItem, TeamTask
from tests.test_doi_ai import MON, SAT, no_network, owner, td  # noqa: F401
from tests.test_doi_ai_dot_3 import _web


def _form(**kw):
    base = {"weekly_posts": "0", "anh_dd": "3", "bo_anh": "2", "link": "10", "mxh": "3", "trung": "3", "fb_time": "19:30"}
    return {**base, **kw}


def test_mac_dinh_giu_thu_3_thu_5_va_1930(db, td):
    assert team.fb_days(td) == (1, 3) and facebook.post_time(td) == (19, 30)
    assert team.mxh_plan(td, 3) == [("share", "FACEBOOK", 1), ("product", "FACEBOOK", 3), ("share", "GOOGLE", 5)]


def test_moi_ngay_mot_bai_cong_google(db, td):
    td.team_quota = {"fb_days": list(range(7)), "mxh": 8}
    plan = team.mxh_plan(td, 8)
    assert [p[2] for p in plan if p[1] == "FACEBOOK"] == list(range(7))
    assert plan[-1] == ("share", "GOOGLE", 5) and team.fb_per_week(td) == 7
    td.team_quota = {"fb_days": list(range(7)), "mxh": 3}
    assert team.fb_per_week(td) == 3          # hạn mức thấp thì chỉ 3 ngày đầu có bài
    td.team_quota = {"fb_days": [], "mxh": 2}
    assert team.mxh_plan(td, 2) == [("share", "GOOGLE", 5)] * 2   # bỏ hết thứ: không bài Facebook


def test_luu_thu_va_gio_o_trang_doi_ai(db, owner, td):
    team.save_settings(db, owner, td.id, _form(mxh="8", fb_d0="1", fb_d2="on", fb_d6="1", fb_time="20:15"))
    db.refresh(td)
    assert team.fb_days(td) == (0, 2, 6) and facebook.post_time(td) == (20, 15) and team.quota(td)["mxh"] == 8
    # Form cũ không có ô lịch Facebook: giữ nguyên lịch đã chọn
    form = _form(mxh="8")
    form.pop("fb_time")
    team.save_settings(db, owner, td.id, form)
    db.refresh(td)
    assert team.fb_days(td) == (0, 2, 6) and facebook.post_time(td) == (20, 15)
    for bad in ("25:00", "3:00", "abc", "19:3"):
        with pytest.raises(BusinessError):
            team.save_settings(db, owner, td.id, _form(fb_time=bad))


def test_giao_viec_theo_thu_da_chon(db, owner, td):
    td.weekly_posts, td.team_quota = 0, {"fb_days": [0, 4], "mxh": 3}
    db.commit()
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    tasks = db.query(TeamTask).filter_by(client_id=td.id, kind="BAI_MXH").order_by(TeamTask.id).all()
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in tasks]
    assert [(i.channel, i.planned_date) for i in items] == [
        ("FACEBOOK", MON), ("FACEBOOK", MON + timedelta(days=4)),
        ("GOOGLE", MON + timedelta(days=5))]   # bật lại bài Google thứ 7, anh đăng tay (11/12/2026)


def test_hen_dang_theo_gio_da_chon(db, td):
    td.team_quota = {"fb_time": "07:45"}
    item = ContentItem(client_id=td.id, title="x", channel="FACEBOOK", planned_date=date(2030, 1, 2))
    db.add(item)
    db.flush()
    assert facebook.when(item, datetime(2029, 12, 30, tzinfo=facebook.VN)) == datetime(2030, 1, 2, 7, 45, tzinfo=facebook.VN)


def test_trang_doi_ai_co_lich_facebook(db, owner, td, browser):
    browser.login("tuan")
    page = browser.get(f"/doi-ai?khach={td.id}").text
    assert "Lịch đăng Facebook" in page and 'name="fb_d6"' in page and 'value="19:30"' in page


def test_migration_cai_san_moi_ngay_cho_khach_noi_bo(db, td):
    path = os.path.join(os.path.dirname(__file__), "..", "migrations", "versions", "0067_facebook_moi_ngay.py")
    spec = importlib.util.spec_from_file_location("mig0067", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    td.team_quota = {"mxh": 3, "link": 5}
    db.commit()
    db.execute(text(mod.SQL_UP))
    db.commit()
    db.refresh(td)
    assert team.fb_days(td) == tuple(range(7)) and team.quota(td)["mxh"] == 8 and team.quota(td)["link"] == 5
    assert facebook.post_time(td) == (19, 30) and team.fb_per_week(td) == 7
