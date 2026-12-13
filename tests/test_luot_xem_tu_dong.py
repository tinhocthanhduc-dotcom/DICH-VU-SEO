"""Tự lấy lượt xem video ngắn đã đăng Facebook / YouTube (13/12/2026)."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import facebook, video_views
from app.config import get_settings
from app.models import FacebookConnection, ShortVideo
from tests.test_anh_trong_bai import khach, owner  # noqa: F401

NOW = datetime(2027, 1, 10, 3, tzinfo=timezone.utc)
FB_REEL = "https://www.facebook.com/reel/1234567890"
FB_VIDEO = "https://www.facebook.com/thanhduc/videos/9876543210/"
YT = "https://youtube.com/shorts/abcdefghijk"
TT = "https://www.tiktok.com/@td/video/1"


class Fake:
    def __init__(self, fb_status=200, insights=None, yt_status=200):
        self.fb_status, self.yt_status, self.calls = fb_status, yt_status, []
        self.insights = insights if insights is not None else [
            {"name": "post_video_avg_time_watched", "values": [{"value": 4000}]},
            {"name": "blue_reels_play_count", "values": [{"value": 321}]}]

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(str(r.url))
        if r.url.host == "graph.facebook.com":
            if self.fb_status != 200:
                return httpx.Response(self.fb_status, json={"error": {"code": 190, "message": "token"}})
            if r.url.path.endswith("/video_insights"):
                vid = r.url.path.split("/")[-2]
                return httpx.Response(200, json={"data": self.insights if vid == "1234567890" else []})
            return httpx.Response(200, json={"views": 55, "id": "9876543210"})
        if r.url.host == "www.googleapis.com":
            if self.yt_status != 200:
                return httpx.Response(self.yt_status, json={"error": {}})
            assert r.url.params["id"] == "abcdefghijk" and r.url.params["key"] == "khoa-yt"
            return httpx.Response(200, json={"items": [{"statistics": {"viewCount": "7777"}}]})
        return httpx.Response(404)


def _http(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


@pytest.fixture
def video(db, khach, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "youtube_api_key", "khoa-yt")
    db.add(FacebookConnection(client_id=khach.id, app_id="1", page_id="p1", page_token_enc=facebook.encrypt("tok")))
    at = (NOW - timedelta(days=3)).isoformat()
    v = ShortVideo(client_id=khach.id, title="A", status="DA_DANG", clips=[], posts=[
        {"kenh": "REELS", "url": FB_REEL, "at": at, "views": 10},
        {"kenh": "FB", "url": FB_VIDEO, "at": at, "views": 0},
        {"kenh": "SHORTS", "url": YT, "at": at, "views": 0},
        {"kenh": "TIKTOK", "url": TT, "at": at, "views": 500}])
    db.add(v)
    db.commit()
    return v


def test_lay_luot_xem_facebook_youtube(db, video):
    fake = Fake()
    out = video_views.refresh(db, _http(fake), NOW)
    assert out == {"doc": 3, "loi": [], "tay": 1}
    db.expire_all()
    posts = db.get(ShortVideo, video.id).posts
    assert [p["views"] for p in posts] == [321, 55, 7777, 500]  # TikTok giữ số dán tay
    assert posts[0]["tu_dong"] and "tu_dong" not in posts[3]
    # lượt sau trong ngày: không đọc lại
    fake.calls.clear()
    assert video_views.refresh(db, _http(fake), NOW + timedelta(hours=2))["doc"] == 0 and not fake.calls
    assert video_views.refresh(db, _http(fake), NOW + timedelta(hours=21))["doc"] == 3


def test_loi_ghi_ly_do_khong_chan(db, video):
    out = video_views.refresh(db, _http(Fake(fb_status=400, yt_status=403)), NOW)
    assert out["doc"] == 0 and any("YouTube Data API" in x for x in out["loi"])
    db.expire_all()
    posts = db.get(ShortVideo, video.id).posts
    assert posts[0]["views"] == 10 and posts[0]["views_loi"] and "YouTube Data API" in posts[2]["views_loi"]
    assert db.get(FacebookConnection, video.client_id).error  # token hỏng: báo ở trang Kết nối Facebook


def test_link_cu_qua_60_ngay_khong_doc(db, video):
    assert video_views.refresh(db, _http(Fake()), NOW + timedelta(days=70))["doc"] == 0
    assert video_views.refresh(db, _http(Fake()), NOW + timedelta(days=70), video_id=video.id, force=True)["doc"] == 3


def test_nut_lay_ngay(browser, db, video, monkeypatch):
    fake = Fake()
    orig = httpx.Client
    monkeypatch.setattr(video_views.httpx, "Client", lambda **kw: orig(transport=httpx.MockTransport(fake)))
    browser.login("tuan")
    page = f"/video-ngan/{video.id}"
    html = browser.get(page).text
    assert "Lấy lượt xem Facebook / YouTube ngay" in html and "dán tay" in html
    r = browser.submit(f"{page}/lay-luot-xem", {}, page=page)
    assert r.status_code == 303 and "3%20link" in r.headers["location"]
    assert "tự động" in browser.get(page).text


def test_doc_id_tu_link():
    assert video_views.fb_id("https://m.facebook.com/watch/?v=123456789") == "123456789"
    assert video_views.fb_id("https://www.facebook.com/reel/1234567890?mibextid=x") == "1234567890"
    assert video_views.yt_id("https://youtu.be/abcdefghijk?si=1") == "abcdefghijk"
    assert video_views.source({"url": TT}) == ""
