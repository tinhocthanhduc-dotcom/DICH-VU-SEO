import json
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import update
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import content, dashboard, google_api, reports
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import AppSecret, ContentEvent, Keyword

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
KEY = {"type": "service_account", "client_email": "bao-cao@dich-vu-seo.iam.gserviceaccount.com", "private_key": PEM}


def _row(keys, clicks, impr, pos):
    return {"keys": keys, "clicks": clicks, "impressions": impr, "ctr": clicks / impr if impr else 0, "position": pos}


class FakeGoogle:
    """Giả Search Console + GA4: tháng 11 tốt hơn tháng 10."""

    def __init__(self, forbid_ga4=False):
        self.calls = []
        self.forbid_ga4 = forbid_ga4

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(url)
        if url.startswith(google_api.TOKEN_URL):
            return httpx.Response(200, json={"access_token": "tok"})
        assert request.headers["Authorization"] == "Bearer tok"
        if url.endswith("/sites"):
            return httpx.Response(200, json={"siteEntry": [{"siteUrl": "sc-domain:tiema.vn", "permissionLevel": "siteRestrictedUser"}]})
        body = json.loads(request.content)
        if "searchAnalytics" in url:
            assert "sc-domain%3Atiema.vn" in url
            nov = body["startDate"].startswith("2026-11")
            dims = body["dimensions"]
            if not dims:
                return httpx.Response(200, json={"rows": [_row([], 120 if nov else 100, 4000 if nov else 3000, 14.2 if nov else 16.0)]})
            if dims == ["query"]:
                rows = [_row(["nạp mực bình tân"], 40, 300, 2.6 if nov else 8.0),
                        _row(["sửa máy in quận 6"], 20, 200, 7.0 if nov else 15.0),
                        _row(["máy in cũ"], 1, 3, 2.0)]  # ít lượt hiện: không tính lên top
                return httpx.Response(200, json={"rows": rows})
            return httpx.Response(200, json={"rows": [_row(["https://tiema.vn/nap-muc/"], 40, 300, 3.1)]})
        if "analyticsdata" in url:
            if self.forbid_ga4:
                return httpx.Response(403, json={"error": {"message": "denied"}})
            assert url.endswith("/properties/412345678:runReport")
            nov = body["dateRanges"][0]["startDate"].startswith("2026-11")
            dim = body["dimensions"][0]["name"]
            if dim == "sessionDefaultChannelGroup":
                rows = [{"dimensionValues": [{"value": "Organic Search"}], "metricValues": [{"value": "300" if nov else "200"}, {"value": "12"}]},
                        {"dimensionValues": [{"value": "Direct"}], "metricValues": [{"value": "100"}, {"value": "3"}]}]
            elif "dimensionFilter" in body and body["dimensionFilter"]["filter"]["fieldName"] == "eventName":
                assert "bam_goi" in body["dimensionFilter"]["filter"]["inListFilter"]["values"]
                if dim == "pagePath":
                    rows = [{"dimensionValues": [{"value": "/nap-muc/"}, {"value": "bam_goi"}], "metricValues": [{"value": "6"}]},
                            {"dimensionValues": [{"value": "/nap-muc/"}, {"value": "gui_bao_gia"}], "metricValues": [{"value": "1"}]},
                            {"dimensionValues": [{"value": "/"}, {"value": "bam_zalo"}], "metricValues": [{"value": "4"}]}]
                elif nov:
                    rows = [{"dimensionValues": [{"value": "bam_goi"}], "metricValues": [{"value": "6"}]},
                            {"dimensionValues": [{"value": "bam_zalo"}], "metricValues": [{"value": "4"}]},
                            {"dimensionValues": [{"value": "gui_bao_gia"}], "metricValues": [{"value": "2"}]}]
                else:
                    rows = [{"dimensionValues": [{"value": "bam_goi"}], "metricValues": [{"value": "8"}]}]
            elif dim == "eventName":
                rows = [{"dimensionValues": [{"value": "goi_dien"}], "metricValues": [{"value": "15"}]},
                        {"dimensionValues": [{"value": "page_view"}], "metricValues": [{"value": "0"}]}]
            else:
                rows = [{"dimensionValues": [{"value": "/nap-muc/"}], "metricValues": [{"value": "80"}, {"value": "5"}]}]
            return httpx.Response(200, json={"rows": rows})
        return httpx.Response(500)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", contact_name="Nam"))
    c.auto_write = False
    db.commit()
    return c


def _google(fake):
    return google_api.Google(KEY, httpx.Client(transport=httpx.MockTransport(fake)))


def test_luu_khoa_kiem_tra_va_ma_hoa(db, owner, make_user):
    with pytest.raises(BusinessError):
        google_api.save_key(db, owner, "{}")
    with pytest.raises(BusinessError):
        google_api.save_key(db, make_user("lan"), json.dumps(KEY))
    assert google_api.save_key(db, owner, json.dumps(KEY)) == KEY["client_email"]
    assert "PRIVATE KEY" not in db.get(AppSecret, google_api.SECRET_NAME).value_enc
    assert google_api.service_email(db) == KEY["client_email"]


def test_nguon_so_lieu_chuan_hoa(db, owner, tiem):
    c = reports.save_sources(db, owner, tiem.id, "https://tiema.vn", "properties/412345678")
    assert (c.gsc_site, c.ga4_property) == ("https://tiema.vn/", "412345678")
    with pytest.raises(BusinessError):
        reports.save_sources(db, owner, tiem.id, "tiema.vn", "")
    with pytest.raises(BusinessError):
        reports.save_sources(db, owner, tiem.id, "", "G-ABC123")


def test_khoang_ngay_thang_dang_chay_so_cung_so_ngay():
    cur, prev = reports.ranges(date(2026, 11, 1), date(2026, 11, 12))
    assert cur == (date(2026, 11, 1), date(2026, 11, 10)) and prev == (date(2026, 10, 1), date(2026, 10, 10))
    cur, prev = reports.ranges(date(2026, 3, 1), date(2026, 5, 1))
    assert cur == (date(2026, 3, 1), date(2026, 3, 31)) and prev == (date(2026, 2, 1), date(2026, 2, 28))
    with pytest.raises(BusinessError):
        reports.ranges(date(2026, 11, 1), date(2026, 11, 2))
    assert reports.parse_month("", date(2026, 11, 3)) == date(2026, 10, 1)
    assert reports.parse_month("", date(2026, 11, 20)) == date(2026, 11, 1)


def test_lay_so_lieu_gsc_ga4_va_viec_da_lam(db, owner, tiem):
    reports.save_sources(db, owner, tiem.id, "sc-domain:tiema.vn", "412345678")
    db.add(Keyword(client_id=tiem.id, keyword="Nạp mực Bình Tân", keyword_plain="nap muc binh tan", status="CHOSEN"))
    db.add(Keyword(client_id=tiem.id, keyword="mực in giá sỉ", keyword_plain="muc in gia si", status="CHOSEN"))
    i = content.create_item(db, owner, tiem.id, "Nạp mực Bình Tân")
    i.status, i.body = "TEAM_OK", "x"
    db.commit()
    content.approve_on_behalf(db, owner, i.id, "Anh Nam duyệt qua Zalo")
    content.mark_published(db, owner, i.id)
    db.execute(update(ContentEvent).where(ContentEvent.content_id == i.id).values(at=datetime(2026, 11, 10, 3, tzinfo=timezone.utc)))
    db.commit()

    month = date(2026, 11, 1)
    r = reports.fetch(db, owner, tiem.id, month, google=_google(FakeGoogle()), today=date(2026, 11, 30))
    g, a, w = r.data["gsc"], r.data["ga4"], r.data["work"]
    assert g["cur"]["clicks"] == 120 and g["prev"]["clicks"] == 100
    assert (g["top3"], g["top10"], g["top10_prev"]) == (1, 2, 1)
    assert [q["query"] for q in g["new_top10"]] == ["sửa máy in quận 6"]
    assert g["tracked"][0] == {"keyword": "Nạp mực Bình Tân", "position": 2.6, "prev_position": 8.0, "clicks": 40, "impressions": 300}
    assert g["tracked"][1]["position"] is None
    assert a["cur"] == {"sessions": 400, "organic": 300, "key_events": 15} and a["prev"]["organic"] == 200
    assert a["events"] == [{"name": "goi_dien", "count": 15}]
    ct = a["contacts"]
    assert (ct["total"], ct["prev_total"]) == (12, 8)
    assert [(e["name"], e["count"], e["prev"]) for e in ct["events"]] == [("bam_goi", 6, 8), ("bam_zalo", 4, 0), ("gui_bao_gia", 2, 0)]
    assert ct["pages"][0] == {"page": "/nap-muc/", "total": 7, "bam_goi": 6, "bam_zalo": 0, "khac": 1}
    assert [x["title"] for x in w["published"]] == ["Nạp mực Bình Tân"] == [x["title"] for x in w["approved"]]
    text = " ".join(r.data["highlights"])
    assert "Khách liên hệ từ web 12 lần (+50% so với tháng trước): 6 bấm gọi, 4 bấm zalo, 2 gửi báo giá." in text
    assert "120 lần, tăng 20%" in text and "2 từ khóa đang ở trang 1" in text and "+50%" in text

    # Lấy lại: ghi đè số liệu, giữ nhận xét.
    reports.save_note(db, owner, r.id, "Tháng sau viết thêm Quận 6")
    r2 = reports.fetch(db, owner, tiem.id, month, google=_google(FakeGoogle(forbid_ga4=True)), today=date(2026, 11, 30))
    assert r2.id == r.id and r2.note == "Tháng sau viết thêm Quận 6"
    assert "chưa được cấp quyền" in r2.data["ga4"]["error"] and "cur" in r2.data["gsc"]


def test_chua_cai_khoa_van_co_bao_cao_viec_da_lam(db, owner, tiem):
    reports.save_sources(db, owner, tiem.id, "sc-domain:tiema.vn", "")
    r = reports.fetch(db, owner, tiem.id, date(2026, 10, 1), today=date(2026, 11, 8))
    assert "Chưa cài kết nối Google" in r.data["google_error"] and "gsc" not in r.data and "work" in r.data


def test_gui_link_khach_va_thu_hoi(browser, db, owner, tiem, make_user):
    r = reports.fetch(db, owner, tiem.id, date(2026, 10, 1), today=date(2026, 11, 8))
    with pytest.raises(BusinessError):
        reports.share(db, make_user("lan"), r.id)
    reports.share(db, owner, r.id)
    page = browser.get(f"/xem-bao-cao/{r.share_token}")
    assert page.status_code == 200 and "Báo cáo marketing tháng 10/2026" in page.text and "Tiệm A" in page.text
    token = r.share_token
    reports.unshare(db, owner, r.id)
    assert browser.get(f"/xem-bao-cao/{token}").status_code == 404


def test_trang_bao_cao_va_cai_dat(browser, db, owner, tiem):
    browser.login("tuan")
    assert "Tải khóa lên" in browser.get("/cai-dat/google").text
    r = browser.submit("/cai-dat/google", {"key_text": json.dumps(KEY)}, page="/cai-dat/google")
    assert r.status_code == 303 and KEY["client_email"] in browser.get(r.headers["location"]).text
    r = browser.submit(f"/khach-hang/{tiem.id}/bao-cao/nguon", {"gsc_site": "sc-domain:tiema.vn", "ga4_property": "",
                                                               "thang": "2026-10"}, page=f"/khach-hang/{tiem.id}/bao-cao")
    assert r.status_code == 303
    page = browser.get(f"/khach-hang/{tiem.id}/bao-cao?thang=2026-10").text
    assert "Báo cáo tháng 10/2026" in page and "sc-domain:tiema.vn" in page and "Lấy số liệu tháng này" in page


def test_viec_hom_nay_nhac_bao_cao_chua_gui(db, owner, tiem):
    reports.save_sources(db, owner, tiem.id, "sc-domain:tiema.vn", "")
    t = dashboard.build(db, owner, "https://x", today=date(2026, 11, 5))
    assert [c.id for c in t.reports_due] == [tiem.id]
    r = reports.fetch(db, owner, tiem.id, date(2026, 10, 1), today=date(2026, 11, 5))
    reports.share(db, owner, r.id)
    assert dashboard.build(db, owner, "https://x", today=date(2026, 11, 5)).reports_due == []
    assert dashboard.build(db, owner, "https://x", today=date(2026, 11, 2)).reports_due == []


def test_bao_cao_hien_khach_lien_he_tu_web(browser, db, owner, tiem):
    reports.save_sources(db, owner, tiem.id, "sc-domain:tiema.vn", "412345678")
    r = reports.fetch(db, owner, tiem.id, date(2026, 11, 1), google=_google(FakeGoogle()), today=date(2026, 11, 30))
    reports.share(db, owner, r.id)
    page = browser.get(f"/xem-bao-cao/{r.share_token}").text
    assert "Khách liên hệ từ web" in page and "Bấm Zalo" in page and "Trang khách bấm liên hệ" in page
