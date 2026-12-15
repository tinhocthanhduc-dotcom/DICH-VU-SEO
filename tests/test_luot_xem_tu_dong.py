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
    assert "Lấy lượt xem ngay" in html and "dán tay" in html
    r = browser.submit(f"{page}/lay-luot-xem", {}, page=page)
    assert r.status_code == 303 and "3%20link" in r.headers["location"]
    assert "tự động" in browser.get(page).text


def test_doc_id_tu_link():
    assert video_views.fb_id("https://m.facebook.com/watch/?v=123456789") == "123456789"
    assert video_views.fb_id("https://www.facebook.com/reel/1234567890?mibextid=x") == "1234567890"
    assert video_views.yt_id("https://youtu.be/abcdefghijk?si=1") == "abcdefghijk"
    assert video_views.source({"url": TT}) == ""


def test_tiktok_va_zalo_oa_doc_bang_ket_noi(db, khach):  # noqa: F811
    """TikTok (video.list) và Zalo OA (article/getdetail total_view) đọc bằng kết nối đã nối, 14/12/2026."""
    from app import video_tiktok as vtt, video_zalo as vzl
    from app.models import TikTokConnection, ZaloOaConnection
    soon = NOW + timedelta(hours=20)
    db.add(TikTokConnection(client_id=khach.id, client_key="k", client_secret_enc=vtt.encrypt("s"),
                            access_token_enc=vtt.encrypt("tt-tok"), access_expires_at=soon,
                            refresh_token_enc=vtt.encrypt("r"), open_id="O1", status="SAN_SANG"))
    db.add(ZaloOaConnection(client_id=khach.id, app_id="123456", secret_enc=vzl.encrypt("s"),
                            access_token_enc=vzl.encrypt("zl-tok"), access_expires_at=soon,
                            refresh_token_enc=vzl.encrypt("r"), status="SAN_SANG"))
    at = (NOW - timedelta(days=1)).isoformat()
    v = ShortVideo(client_id=khach.id, title="B", status="DA_DANG", clips=[], posts=[
        {"kenh": "TIKTOK", "url": "https://www.tiktok.com/@mucinthanhduc/video/7300000000000000001", "at": at, "views": 0},
        {"kenh": "ZALO", "url": "https://zalo.me/oa/bai", "zl_id": "ART1", "at": at, "views": 0},
        {"kenh": "ZALO", "url": "https://zalo.me/dan-tay", "at": at, "views": 9}])
    db.add(v)
    db.commit()
    seen = []

    def fake(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        if r.url.host == "open.tiktokapis.com":
            assert r.headers["authorization"] == "Bearer tt-tok" and r.url.params["fields"] == "id,view_count"
            return httpx.Response(200, json={"data": {"videos": [{"id": "7300000000000000001", "view_count": 4321}]},
                                             "error": {"code": "ok", "message": ""}})
        if r.url.host == "openapi.zalo.me":
            assert r.headers["access_token"] == "zl-tok" and r.url.params["id"] == "ART1"
            return httpx.Response(200, json={"error": 0, "data": {"id": "ART1", "total_view": 88, "link_view": "x"}})
        return httpx.Response(404)

    out = video_views.refresh(db, _http(fake), NOW)
    assert out == {"doc": 2, "loi": [], "tay": 1}
    db.expire_all()
    assert [p["views"] for p in db.get(ShortVideo, v.id).posts] == [4321, 88, 9]


def test_tiktok_chua_co_quyen_doc_luot_xem(db, khach):  # noqa: F811
    from app import video_tiktok as vtt
    from app.models import TikTokConnection
    db.add(TikTokConnection(client_id=khach.id, client_key="k", client_secret_enc=vtt.encrypt("s"),
                            access_token_enc=vtt.encrypt("t"), access_expires_at=NOW + timedelta(hours=20),
                            refresh_token_enc=vtt.encrypt("r"), open_id="O1", status="SAN_SANG"))
    db.add(ShortVideo(client_id=khach.id, title="C", status="DA_DANG", clips=[], posts=[
        {"kenh": "TIKTOK", "url": "https://www.tiktok.com/@a/video/7300000000000000002", "at": NOW.isoformat()}]))
    db.commit()
    out = video_views.refresh(db, _http(lambda r: httpx.Response(401, json={"error": {"code": "scope_not_authorized",
                                                                                    "message": "x"}})), NOW)
    assert out["doc"] == 0 and "video.list" in out["loi"][0]
    assert vtt.connection(db, khach.id).status == "SAN_SANG"  # thiếu quyền đọc không làm hỏng kết nối gửi video


def test_tiktok_link_rut_gon(db, khach):  # noqa: F811
    """Link chia sẻ từ app TikTok (vt.tiktok.com) đọc chuyển hướng lấy mã video (15/12/2026)."""
    from app import video_tiktok as vtt
    from app.models import TikTokConnection
    db.add(TikTokConnection(client_id=khach.id, client_key="k", client_secret_enc=vtt.encrypt("s"),
                            access_token_enc=vtt.encrypt("t"), access_expires_at=NOW + timedelta(hours=20),
                            refresh_token_enc=vtt.encrypt("r"), open_id="O1", status="SAN_SANG"))
    v = ShortVideo(client_id=khach.id, title="D", status="DA_DANG", clips=[], posts=[
        {"kenh": "TIKTOK", "url": "https://vt.tiktok.com/ZSabc123/", "at": NOW.isoformat()}])
    db.add(v)
    db.commit()
    assert video_views.source(v.posts[0]) == "TT"

    def fake(r: httpx.Request) -> httpx.Response:
        if r.url.host == "vt.tiktok.com":
            return httpx.Response(301, headers={"location": "https://www.tiktok.com/@mucinthanhduc/video/7300000000000000009?_r=1"})
        if r.url.host == "open.tiktokapis.com":
            return httpx.Response(200, json={"data": {"videos": [{"id": "7300000000000000009", "view_count": 12}]},
                                             "error": {"code": "ok", "message": ""}})
        return httpx.Response(404)

    assert video_views.refresh(db, _http(fake), NOW)["doc"] == 1
    db.expire_all()
    p = db.get(ShortVideo, v.id).posts[0]
    assert p["views"] == 12 and p["tt_id"] == "7300000000000000009"
