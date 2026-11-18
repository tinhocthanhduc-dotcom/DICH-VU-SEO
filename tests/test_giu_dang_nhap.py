"""Phiên đăng nhập tự gia hạn khi còn dùng app (TUẤN 18/11/2026)."""
from datetime import UTC, datetime, timedelta

import jwt

from app.config import get_settings
from app.security import csrf_token
from app.web import COOKIE


def _payload(browser):
    return jwt.decode(browser.cookies.get(COOKIE), get_settings().secret_key, algorithms=["HS256"])


def _set_token(browser, payload):
    browser.cookies.clear()
    browser.cookies.set(COOKIE, jwt.encode(payload, get_settings().secret_key, algorithm="HS256"), domain="testserver.local")


def test_dang_nhap_cap_phien_7_ngay(browser, make_user):
    make_user("tuan", "owner")
    r = browser.login("tuan")
    assert "Max-Age=604800" in r.headers["set-cookie"]
    p = _payload(browser)
    assert p["exp"] - p["iat"] == 7 * 86400 and p["cs"] and p["lat"]


def test_phien_cu_hon_30_phut_tu_gia_han_va_giu_ma_form(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    p = _payload(browser)
    old = int((datetime.now(UTC) - timedelta(days=6)).timestamp())
    _set_token(browser, {**p, "iat": old, "exp": old + 7 * 86400})
    csrf_before = csrf_token(browser.cookies.get(COOKIE))
    r = browser.get("/tai-khoan")
    assert r.status_code == 200 and COOKIE + "=" in r.headers.get("set-cookie", "")
    p2 = _payload(browser)
    assert p2["iat"] > old and p2["lat"] == p["lat"] and p2["cs"] == p["cs"]
    # Trang mở từ trước (mã form cũ) vẫn gửi được sau khi phiên gia hạn.
    r = browser.post("/tai-khoan/doi-mat-khau", data={"csrf": csrf_before, "old": "sai-mat-khau-1", "new": "x"},
                     follow_redirects=False)
    assert r.status_code == 400


def test_phien_moi_khong_ky_lai(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    r = browser.get("/tai-khoan")
    assert COOKIE + "=" not in r.headers.get("set-cookie", "")


def test_qua_30_ngay_tu_lan_nhap_mat_khau_phai_dang_nhap_lai(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    p = _payload(browser)
    now = int(datetime.now(UTC).timestamp())
    _set_token(browser, {**p, "lat": now - 31 * 86400, "iat": now - 3600, "exp": now + 86400})
    r = browser.get("/tai-khoan", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/dang-nhap")


def test_phieu_cu_truoc_nang_cap_van_dung_duoc_va_giu_ma_form(browser, make_user, db):
    user = make_user("tuan", "owner")
    now = int(datetime.now(UTC).timestamp())
    _set_token(browser, {"sub": str(user.id), "tv": user.token_version, "iat": now - 3600, "exp": now + 3600})
    old_token = browser.cookies.get(COOKIE)
    r = browser.get("/tai-khoan")
    assert r.status_code == 200
    p = _payload(browser)
    assert p["lat"] == now - 3600 and p["cs"] == csrf_token(old_token)


def test_dang_xuat_khong_bi_gia_han_lai(browser, make_user):
    make_user("tuan", "owner")
    browser.login("tuan")
    p = _payload(browser)
    old = int((datetime.now(UTC) - timedelta(hours=2)).timestamp())
    _set_token(browser, {**p, "iat": old, "exp": old + 7 * 86400})
    csrf = browser.csrf()
    r = browser.post("/dang-xuat", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    assert browser.get("/tai-khoan", follow_redirects=False).status_code == 303
