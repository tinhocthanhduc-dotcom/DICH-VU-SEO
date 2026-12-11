"""Báo cáo hợp nhất + lịch đa kênh + mức tự động từng kênh (lộ trình kênh 2027 T7–T9, làm sớm 11/12/2026)."""
from datetime import date, datetime, timezone

import pytest

from app import content, kenh, leads, orders, reports
from app.clients import ClientInput, create_client
from app.models import (Campaign, EmailCampaign, FacebookConnection, MonthlyReport, Publication, ShortVideo)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    c.auto_write = False
    db.commit()
    return c


def _at(d: int) -> datetime:
    return datetime(2026, 11, d, 10, tzinfo=timezone.utc)


def _orders(db, owner, td):
    # 4 đơn tháng 11: 1 có nguồn trên đơn, 1 nhờ khách hỏi (gọi hotline từ Maps), 2 chưa rõ; 1 đơn hủy không tính
    orders.save(db, owner, td.id, {"ma": "D1", "ngay": "2026-11-03", "doanh_thu": "500000", "nguon": "WEB"})
    lead = leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC"}, now=_at(4))
    leads.set_status(db, owner, lead.id, "DA_MUA", order="D2")
    orders.save(db, owner, td.id, {"ma": "D2", "ngay": "2026-11-05", "doanh_thu": "300000"})
    orders.save(db, owner, td.id, {"ma": "D3", "ngay": "2026-11-06", "doanh_thu": "200000"})
    orders.save(db, owner, td.id, {"ma": "D4", "ngay": "2026-11-07", "doanh_thu": "100000"})
    orders.save(db, owner, td.id, {"ma": "D5", "ngay": "2026-11-08", "doanh_thu": "900000", "trang_thai": "HUY"})
    orders.save(db, owner, td.id, {"ma": "D0", "ngay": "2026-10-20", "doanh_thu": "100000", "nguon": "ADS"})


def test_ty_le_don_biet_nguon(db, owner, td):
    _orders(db, owner, td)
    r = kenh.order_source(db, td.id, date(2026, 11, 1), date(2026, 11, 30))
    assert (r["tong"], r["co_nguon"], r["ty_le"]) == (4, 2, 50)
    by = {x["key"]: x for x in r["theo_nguon"]}
    assert by["WEB"]["don"] == 1 and by["MAPS"]["don"] == 1 and by["CHUA_RO"]["don"] == 2
    assert r["theo_nguon"][-1]["key"] == "CHUA_RO"      # chưa rõ luôn đứng cuối
    assert by["CHUA_RO"]["doanh_thu"] == 300000
    oct_ = kenh.order_source(db, td.id, date(2026, 10, 1), date(2026, 10, 31))
    assert oct_["theo_nguon"][0]["kenh"] == "Google Ads"


def test_bao_cao_thang_co_theo_kenh_va_kenh_chua_noi(db, owner, td):
    _orders(db, owner, td)
    db.add(FacebookConnection(client_id=td.id, app_id="1", page_id="p1", page_token_enc="x", auto_reply=True))
    db.add(Publication(client_id=td.id, channel="FACEBOOK", status="DA_DANG", at=_at(10),
                       metrics={"reach": 120, "clicks": 7}))
    db.add(ShortVideo(client_id=td.id, title="Nạp mực 2900", status="DA_DANG",
                      posts=[{"kenh": "TIKTOK", "url": "https://tiktok.com/x", "at": _at(12).isoformat(), "views": 800}]))
    db.commit()
    rep = reports.fetch(db, owner, td.id, date(2026, 11, 1), today=date(2026, 12, 11))
    k = rep.data["kenh"]
    assert k["don"]["ty_le"] == 50 and k["don"]["muc_tieu"] == 80 and k["don"]["prev_tong"] == 1
    assert k["lien_he"]["goi"] == 1
    rows = {c["key"]: c for c in k["kenh"]}
    assert set(rows) == {"WEB", "FACEBOOK", "GOOGLE", "VIDEO", "EMAIL", "ZALO_OA", "SAN", "ADS"}
    assert rows["FACEBOOK"]["trang_thai"] == "NOI" and ["tiếp cận", 120] in [list(x) for x in rows["FACEBOOK"]["so"]]
    assert rows["VIDEO"]["trang_thai"] == "TAY" and ["lượt xem đã ghi", 800] in [list(x) for x in rows["VIDEO"]["so"]]
    for key in ("EMAIL", "ZALO_OA", "SAN", "ADS"):     # chưa nối vẫn có dòng, không ẩn
        assert rows[key]["trang_thai"] == "CHUA" and rows[key]["ghi_chu"]
    assert rep.data["highlights"][0].startswith("2/4 đơn trong tháng biết khách đến từ đâu (50%, mục tiêu 80%)")


def test_trang_bao_cao_hien_nguon_don_va_muc_tu_dong(browser, db, owner, td):
    _orders(db, owner, td)
    reports.fetch(db, owner, td.id, date(2026, 11, 1), today=date(2026, 12, 11))
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{td.id}/bao-cao?thang=2026-11").text
    assert "Đơn biết khách đến từ đâu" in html and "2/4" in html and "Chưa rõ nguồn" in html
    assert "Zalo OA + ZNS" in html and "Chưa nối" in html
    assert "Mức tự động từng kênh" in html and "Ghi cuộc gọi" in html
    # Link khách xem có phần nguồn đơn nhưng không có bảng mức tự động, không có link nội bộ
    rep = db.query(MonthlyReport).one()
    rep.share_token = "tok-hop-nhat"
    db.commit()
    public = browser.get("/xem-bao-cao/tok-hop-nhat").text
    assert "Đơn biết khách đến từ đâu" in public
    assert "Mức tự động từng kênh" not in public and "/ghi-goi" not in public


def test_bao_cao_cu_chua_co_phan_kenh_van_mo_duoc(browser, db, owner, td):
    db.add(MonthlyReport(client_id=td.id, month=date(2026, 10, 1),
                         data={"range": ["2026-10-01", "2026-10-31"], "prev_range": ["2026-09-01", "2026-09-30"]},
                         fetched_by="x"))
    db.commit()
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/bao-cao?thang=2026-10")
    assert r.status_code == 200 and "Lấy lại số liệu" in r.text


def test_muc_tu_dong_theo_cai_dat_that(db, owner, td):
    lv = {x.key: x for x in kenh.levels(db, td)}
    assert lv["WEB"].muc == "M2" and lv["FACEBOOK"].muc == "M0" and lv["EMAIL"].muc == "M0"
    assert lv["GIA"].muc == lv["GIA"].tran == "M2"
    assert lv["ZALO_OA"].tran == "M2" and lv["GOOGLE"].tran == "M2"
    from app import autopublish_policy
    autopublish_policy.save(db, owner, td, True, 24, 24, 75, new_posts=False, social=True)
    db.add(FacebookConnection(client_id=td.id, app_id="1", page_id="p1", page_token_enc="x", auto_reply=True))
    db.commit()
    db.refresh(td)
    lv = {x.key: x for x in kenh.levels(db, td)}
    assert lv["WEB"].muc == "M3" and lv["WEB_MOI"].muc == "M2"
    assert lv["FACEBOOK"].muc == "M3" and lv["FB_BL"].muc == "M4"
    for x in lv.values():
        assert x.muc in kenh.LEVELS and x.tran in kenh.LEVELS


def test_trang_tu_dong_co_bang_muc(browser, db, owner, td):
    browser.login("tuan")
    html = browser.get("/tu-dong").text
    assert "Mức tự động từng kênh" in html and "Zalo cá nhân" in html


def test_lich_da_kenh_gom_moi_kenh(browser, db, owner, td):
    web = content.create_item(db, owner, td.id, "Nạp mực Bình Tân", channel="WEB", planned_date="2026-11-20")
    fb = content.create_item(db, owner, td.id, "Bài FB máy in", channel="FACEBOOK", planned_date="2026-10-30")
    db.add(Publication(client_id=td.id, content_id=fb.id, channel="FACEBOOK", status="DA_DANG", at=_at(2)))
    db.add(ShortVideo(client_id=td.id, title="Video sửa máy", status="DA_DANG",
                      posts=[{"kenh": "REELS", "url": "https://fb.com/r", "at": _at(5).isoformat()}]))
    db.add(EmailCampaign(client_id=td.id, title="Thư tháng 11", status="DA_GUI", sent_at=_at(9)))
    db.add(Campaign(client_id=td.id, code="CD-01", name="Mực tháng 11", start_date=date(2026, 11, 3),
                    end_date=date(2026, 11, 30), status="DANG_CHAY"))
    db.commit()
    days, counts = kenh.calendar(db, td, date(2026, 11, 1))
    got = {(d.day.day, i.kind, i.title) for d in days for i in d.items}
    assert (20, "WEB", web.title) in got
    assert (2, "FACEBOOK", fb.title) in got          # đã đăng: tính ngày đăng, không phải ngày dự kiến 30/10
    assert (5, "VIDEO", "Video sửa máy") in got and (9, "EMAIL", "Thư tháng 11") in got
    assert (3, "CD", "CD-01 · Mực tháng 11") in got and (30, "CD", "CD-01 · Mực tháng 11") in got
    assert counts["CD"] == 2 and [d.day for d in days] == sorted(d.day for d in days)
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{td.id}/lich-da-kenh?thang=2026-11").text
    assert "Lịch đa kênh 11/2026" in html and "Video sửa máy" in html and "Thư tháng 11" in html
    only = browser.get(f"/khach-hang/{td.id}/lich-da-kenh?thang=2026-11&kenh_loc=VIDEO").text
    assert "Video sửa máy" in only and "Thư tháng 11" not in only
    assert "Xem đa kênh" in browser.get(f"/khach-hang/{td.id}/lich?thang=2026-11").text
