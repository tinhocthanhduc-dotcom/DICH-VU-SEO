"""Marketing 2.0 Đợt 3 (Đo): trang "Bài nào ra khách" (app/post_results.py) và báo cáo tháng 5 con số (reports.five)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app import post_results, publish_flow, reports
from app.errors import BusinessError
from app.models import COUNTED_STATUSES, ErpOrder, SyncState, WebItem
from app.web import nav
from tests.test_doi_ai import no_network, owner, td  # noqa: F401

TODAY = date(2026, 12, 29)
NOW = datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc)


class FakeGoogle:
    def __init__(self):
        self.calls = []

    def ga4_report(self, prop, body):
        self.calls.append(body)
        dims = [d["name"] for d in body["dimensions"]]
        if dims == ["landingPage"]:
            return [{"dims": ["/nap-muc-12a?utm_source=zalo"], "mets": [40.0]}, {"dims": ["/nap-muc-12a/"], "mets": [15.0]},
                    {"dims": ["/sua-may-in/"], "mets": [30.0]}, {"dims": ["(not set)"], "mets": [9.0]}]
        return [{"dims": ["/nap-muc-12a/", "bam_goi"], "mets": [3.0]}, {"dims": ["/nap-muc-12a/", "bam_zalo"], "mets": [2.0]},
                {"dims": ["/nap-muc-12a/", "gui_bao_gia"], "mets": [1.0]}, {"dims": ["/khong-co-trong-app/", "bam_goi"], "mets": [1.0]}]


def _web(db, td):
    rows = [
        WebItem(client_id=td.id, kind="post", wp_id=1, title="Nạp mực 12A tận nơi", link="https://thanhduc.vn/nap-muc-12a/",
                gsc={"impr": 900, "clicks": 60, "pos": 4.23}),
        WebItem(client_id=td.id, kind="post", wp_id=2, title="Sửa máy in kẹt giấy", link="https://thanhduc.vn/Sua-May-In",
                gsc={"impr": 500, "clicks": 25, "pos": 8.0}),
        WebItem(client_id=td.id, kind="post", wp_id=3, title="Máy in báo lỗi E5", link="https://thanhduc.vn/loi-e5/",
                gsc={"impr": 300, "clicks": 4, "pos": 15.0}),
        WebItem(client_id=td.id, kind="post", wp_id=4, title="Bài mới chưa ai thấy", link="https://thanhduc.vn/bai-moi/"),
        WebItem(client_id=td.id, kind="product", wp_id=50, title="Máy in mẫu A", link="https://thanhduc.vn/may-in-mau-a/",
                sku="TD-0001", gsc={"impr": 40, "clicks": 2}),
        WebItem(client_id=td.id, kind="product", wp_id=51, title="Sản phẩm không mã", link="https://thanhduc.vn/sp-khong-ma/"),
    ]
    db.add_all(rows)
    db.commit()
    return rows


def _order(db, td, ext, day, lines, status=None, kind="DON"):
    db.add(ErpOrder(client_id=td.id, ext_id=ext, kind=kind, status=status or COUNTED_STATUSES[0], order_date=day,
                    net_revenue=sum(ln.get("tien") or 0 for ln in lines), lines=lines, is_test=True)
           if hasattr(ErpOrder, "is_test") else
           ErpOrder(client_id=td.id, ext_id=ext, kind=kind, status=status or COUNTED_STATUSES[0], order_date=day,
                    net_revenue=sum(ln.get("tien") or 0 for ln in lines), lines=lines))
    db.commit()


def test_duong_dan_chuan():
    assert post_results.path_of("https://thanhduc.vn/Nap-Muc?x=1#a") == "/nap-muc/"
    assert post_results.path_of("/nap-muc/") == "/nap-muc/" and post_results.path_of("") == "/"


def test_ghep_google_ga4_va_don(db, owner, td):  # noqa: F811
    _web(db, td)
    td.ga4_property = "123456"
    db.commit()
    g = FakeGoogle()
    v = post_results.fetch(db, owner, td.id, google=g, today=TODAY, now=NOW)
    assert v["range"] == ["2026-12-01", "2026-12-28"] and len(g.calls) == 2
    assert v["pages"]["/nap-muc-12a/"] == {"vao": 55, "goi": 3, "zalo": 2, "khac": 1}       # gộp cả link có tham số
    assert "(not set)/" not in v["pages"]
    _order(db, td, "D1", date(2026, 12, 10), [{"ma": "td-0001", "sl": 1, "tien": 2500000}, {"ma": "TD-0001", "sl": 1, "tien": 500000}])
    _order(db, td, "D2", date(2026, 12, 20), [{"ma": "TD-0001", "sl": 1, "tien": 2500000}, {"ma": "KHAC", "sl": 2, "tien": 100000}])
    _order(db, td, "D3", date(2026, 11, 20), [{"ma": "TD-0001", "sl": 1, "tien": 9}])          # ngoài 28 ngày
    _order(db, td, "D4", date(2026, 12, 21), [{"ma": "TD-0001", "sl": 1, "tien": 9}], kind="BAO_GIA")  # báo giá không tính
    r = post_results.build(db, td, TODAY)
    by = {x.item.wp_id: x for x in r.rows}
    assert (by[1].impr, by[1].clicks, by[1].pos, by[1].visits, by[1].calls, by[1].zalo, by[1].other) == (900, 60, 4.2, 55, 3, 2, 1)
    assert by[1].verdict == "RA_KHACH" and by[1].orders is None                               # bài viết: chưa gắn được đơn
    assert by[2].visits == 30 and by[2].verdict == "CO_DOC"                                  # có người đọc, chưa ai liên hệ
    assert by[3].verdict == "IT_BAM" and by[4].verdict == "CHUA_THAY"
    assert (by[50].orders, by[50].revenue, by[50].verdict) == (2, 5500000, "RA_KHACH")        # đơn có mã sản phẩm của trang
    assert by[51].orders is None and by[51].verdict == "CHUA_THAY"
    assert [x.item.wp_id for x in r.rows][:2] == [1, 50] and r.rows[-1].verdict == "CHUA_THAY"
    assert r.counts == {"RA_KHACH": 2, "CO_DOC": 1, "IT_BAM": 1, "CHUA_THAY": 2}
    assert r.total == {"clicks": 91, "visits": 85, "contacts": 6, "orders": 2} and r.at == NOW


def test_chua_co_ga4_thi_bao_ro_va_van_co_so_google(db, owner, td):  # noqa: F811
    _web(db, td)
    with pytest.raises(BusinessError) as e:
        post_results.fetch(db, owner, td.id, google=FakeGoogle(), today=TODAY)
    assert e.value.code == "NO_GA4"
    r = post_results.build(db, td, TODAY)
    assert not r.has_ga4 and r.at is None and r.total["clicks"] == 91 and r.total["visits"] == 0


def test_luot_moi_gio_tu_lay_moi_ngay_mot_lan(db, owner, td):  # noqa: F811
    td.ga4_property = "123456"
    db.commit()
    g = FakeGoogle()
    assert post_results.refresh_due(db, google=g, now=NOW) == 1
    assert post_results.refresh_due(db, google=g, now=NOW + timedelta(hours=5)) == 0          # số còn mới: không gọi Google
    assert post_results.refresh_due(db, google=g, now=NOW + timedelta(hours=21)) == 1
    assert db.get(SyncState, f"post_results:{td.id}") is not None
    assert "BAI_RA_KHACH" in [s.code for s in publish_flow.STEPS]


def test_trang_bai_ra_khach_va_the_gop_vao_bao_cao(db, owner, td, browser):  # noqa: F811
    _web(db, td)
    td.ga4_property = "123456"
    db.commit()
    post_results.fetch(db, owner, td.id, google=FakeGoogle(), today=TODAY, now=NOW)
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/bai-ra-khach").text
    assert "Bài nào ra khách" in page and "Nạp mực 12A tận nơi" in page and "Có người đọc, chưa ra khách (1)" in page
    assert "chưa gắn được" in page and "Báo cáo tháng" in page                                # hàng "phần" của thẻ Báo cáo
    only = browser.get(f"/khach-hang/{td.id}/bai-ra-khach?loc=CO_DOC").text
    assert "Sửa máy in kẹt giấy" in only and "Nạp mực 12A tận nơi" not in only and "Thêm nút gọi" in only
    _, subs = nav.client_tabs(td.id, "ra_khach")
    assert "ra_khach" not in [t["key"] for t in subs] and next(t for t in subs if t["key"] == "report")["on"]
    assert [p["key"] for p in nav.client_parts(td.id, "ra_khach")] == ["report", "ra_khach"]
    assert nav.view_key(f"/khach-hang/{td.id}/bai-ra-khach") == "ra_khach"


def test_bao_cao_thang_5_con_so():
    data = {"gsc": {"cur": {"clicks": 1483}, "prev": {"clicks": 893}},
            "ga4": {"cur": {}, "contacts": {"total": 60, "prev_total": 80}},
            "kenh": {"don": {"tong": 257, "prev_tong": 234, "ty_le": 2, "prev_ty_le": 1, "muc_tieu": 80},
                     "lien_he": {"tong": 12, "prev_tong": 0}}}
    f = {x["key"]: x for x in reports.five(data)}
    assert list(f) == ["bam", "lien_he", "khach_hoi", "don", "nguon"]
    assert (f["bam"]["value"], f["bam"]["pct"]) == (1483, 66) and f["lien_he"]["pct"] == -25
    assert f["khach_hoi"]["value"] == 12 and f["khach_hoi"]["pct"] is None                    # tháng trước 0: không chia
    assert (f["nguon"]["value"], f["nguon"]["unit"], f["nguon"]["diem"], f["nguon"]["muc_tieu"]) == (2, "%", 1, 80)
    trong = {x["key"]: x["value"] for x in reports.five({})}
    assert trong == {"bam": None, "lien_he": None, "khach_hoi": None, "don": None, "nguon": None}
