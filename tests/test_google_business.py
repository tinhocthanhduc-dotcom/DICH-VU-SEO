"""Kết nối Google Business Profile: OAuth, kiểm tra quyền (chờ duyệt / chưa bật API / sẵn sàng), chọn địa điểm."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import google_business as gbp
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import OutboxEvent

CID = "123-abc.apps.googleusercontent.com"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


class FakeGoogle:
    """mode: quota (chưa duyệt), disabled (chưa bật API), ok (1 địa điểm), two (2 địa điểm)."""

    def __init__(self, mode="quota"):
        self.mode, self.calls = mode, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append(url)
        if url.startswith(gbp.TOKEN_URL):
            body = parse_qs(req.content.decode())
            if body["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": "a1", "refresh_token": "r1",
                                                 "scope": "openid https://www.googleapis.com/auth/business.manage email"})
            return httpx.Response(200, json={"access_token": "a2"})
        if url.startswith(gbp.USERINFO_URL):
            return httpx.Response(200, json={"email": "chu@example.com"})
        if self.mode == "quota":
            return httpx.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                                       "message": "Quota exceeded for quota metric 'Requests'"}})
        if self.mode == "disabled":
            return httpx.Response(403, json={"error": {"code": 403, "status": "PERMISSION_DENIED", "message":
                                                       "My Business Account Management API has not been used in project 1"}})
        if url.startswith(gbp.ACCOUNTS_URL):
            return httpx.Response(200, json={"accounts": [{"name": "accounts/1"}]})
        locs = [{"name": "locations/9", "title": "Mực in Thành Đức",
                 "storefrontAddress": {"addressLines": ["58 Mã Lò"], "locality": "Bình Tân"}}]
        if self.mode == "two":
            locs.append({"name": "locations/10", "title": "Kho 145"})
        return httpx.Response(200, json={"locations": locs})


def _http(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


def _login(db, owner, td, fake):
    gbp.save_app(db, owner, td.id, CID, "GOCSPX-abcdefghijklmnopqrstu")
    url = gbp.login_url(db, owner, td.id)
    q = parse_qs(urlparse(url).query)
    assert q["access_type"] == ["offline"] and "business.manage" in q["scope"][0]
    assert q["redirect_uri"] == [gbp.redirect_uri()]
    return gbp.finish_login(db, owner, q["state"][0], "code1", http=_http(fake))


def test_cho_duyet_roi_tu_kiem_lai_bao_zalo(db, owner, td):
    fake = FakeGoogle("quota")
    conn = _login(db, owner, td, fake)
    assert conn.status == "CHO_DUYET" and "CHƯA DUYỆT" in conn.error and conn.google_email == "chu@example.com"
    # mã hóa: bản mã Fernet ngẫu nhiên đôi khi tình cờ chứa chuỗi "r1", nên so cả bản mã lẫn giải mã
    from app.web_publish import decrypt
    assert conn.refresh_token_enc and conn.refresh_token_enc != "r1" and decrypt(conn.refresh_token_enc) == "r1"
    # Chưa đủ 12 giờ thì không gọi lại
    n = len(fake.calls)
    assert gbp.recheck_due(db, http=_http(fake), now=datetime.now(timezone.utc) + timedelta(hours=1)) == 0
    assert len(fake.calls) == n
    fake.mode = "ok"
    assert gbp.recheck_due(db, http=_http(fake), now=datetime.now(timezone.utc) + timedelta(hours=13)) == 1
    db.refresh(conn)
    assert conn.status == "SAN_SANG" and conn.location_name == "locations/9" and conn.account_name == "accounts/1"
    ev = db.query(OutboxEvent).filter_by(client_id=td.id).all()
    assert len(ev) == 1 and "đã duyệt" in ev[0].payload["loi"]


def test_chua_bat_api_va_chon_dia_diem(db, owner, td):
    conn = _login(db, owner, td, FakeGoogle("disabled"))
    assert conn.status == "CHUA_BAT_API" and "Enable" in conn.error
    fake = FakeGoogle("two")
    found = gbp.check_now(db, owner, td.id, http=_http(fake))
    assert len(found) == 2 and gbp.connection(db, td.id).status == "CHON_DIA_DIEM"
    conn = gbp.choose_location(db, owner, td.id, "locations/10", http=_http(fake))
    assert conn.status == "SAN_SANG" and conn.location_title == "Kho 145"
    with pytest.raises(BusinessError):
        gbp.choose_location(db, owner, td.id, "locations/999", http=_http(fake))
    gbp.disconnect(db, owner, td.id)
    conn = gbp.connection(db, td.id)
    assert conn.status == "CHUA_NOI" and not conn.refresh_token_enc and not conn.location_name


def test_kiem_tra_dau_vao_va_quyen(db, owner, td, make_user):
    with pytest.raises(BusinessError):
        gbp.save_app(db, owner, td.id, "abc", "GOCSPX-abcdefghijklmnopqrstu")
    with pytest.raises(BusinessError):
        gbp.save_app(db, owner, td.id, CID, "")  # lần đầu phải có secret
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        gbp.save_app(db, staff, td.id, CID, "GOCSPX-abcdefghijklmnopqrstu")
    gbp.save_app(db, owner, td.id, CID, "GOCSPX-abcdefghijklmnopqrstu")
    gbp.login_url(db, owner, td.id)
    with pytest.raises(BusinessError):  # state lạ
        gbp.finish_login(db, owner, f"{td.id}.sai", "code", http=_http(FakeGoogle()))


def test_trang_ket_noi(db, owner, td, browser):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/google-business")
    assert r.status_code == 200 and "Tạo mã OAuth" in r.text and gbp.redirect_uri() in r.text
    page = f"/khach-hang/{td.id}/google-business"
    r = browser.submit(f"{page}/app", {"oauth_client_id": CID, "oauth_secret": "GOCSPX-abcdefghijklmnopqrstu"}, page=page)
    assert r.status_code == 303
    r = browser.submit(f"{page}/dang-nhap", {}, page=page)
    assert r.status_code == 303 and r.headers["location"].startswith(gbp.AUTH_URL)
