"""Đợt 1 Growth OS (D1-3, D1-7): bản thử không bao giờ ghi ra ngoài; /health báo commit đang chạy."""
import httpx
import pytest

from app.config import get_settings
from app.errors import BusinessError
from app.web_publish import WordPress


@pytest.fixture
def staging(monkeypatch):
    monkeypatch.setenv("SEO_ENV", "staging")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("SEO_ENV")
    get_settings.cache_clear()


def _wp(calls):
    def handler(request: httpx.Request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"name": "Thử"})
        return httpx.Response(201, json={"id": 9, "link": "https://web.vn/?p=9"})
    return WordPress("https://web.vn", "u", "p", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_ban_that_van_dang_duoc():
    calls = []
    _wp(calls).publish_post(None, "Bài", "<p>x</p>", "")
    assert "POST" in calls


@pytest.mark.parametrize("act", [
    lambda wp: wp.publish_post(None, "Bài", "<p>x</p>", ""),
    lambda wp: wp.update_body("post", 5, "<p>y</p>"),
    lambda wp: wp.upload_media(b"abc", "a.jpg"),
    lambda wp: wp._call("PUT", "wc/v3/products/1", json={}),
    lambda wp: wp._call("DELETE", "wp/v2/posts/1"),
])
def test_ban_thu_khong_ghi_gi_len_web(staging, act):
    calls = []
    with pytest.raises(BusinessError) as e:
        act(_wp(calls))
    assert e.value.code == "STAGING_LOCKED"
    assert calls == []  # không có yêu cầu nào đi ra ngoài


def test_ban_thu_van_doc_duoc_web(staging):
    calls = []
    assert _wp(calls)._call("GET", "wp/v2/users/me")["name"] == "Thử"
    assert calls == ["GET"]


def test_ban_thu_tat_cong_n8n(staging, browser, monkeypatch):
    monkeypatch.setenv("SEO_N8N_KEY", "khoa-n8n")
    get_settings.cache_clear()
    r = browser.get("/n8n/viec-cho", headers={"Authorization": "Bearer khoa-n8n"})
    assert r.status_code == 404
    assert r.json()["code"] == "STAGING_LOCKED"


def test_health_bao_commit_va_moi_truong(browser, monkeypatch):
    monkeypatch.setenv("SEO_GIT_COMMIT", "abc1234")
    get_settings.cache_clear()
    try:
        body = browser.get("/health").json()
    finally:
        get_settings.cache_clear()
    assert body == {"ok": True, "commit": "abc1234", "env": "production"}


def test_ban_thu_hien_thanh_do(staging, browser):
    assert "BẢN THỬ" in browser.get("/dang-nhap").text


def test_ban_that_khong_hien_thanh_do(browser):
    assert "BẢN THỬ" not in browser.get("/dang-nhap").text
