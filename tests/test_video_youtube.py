"""Tự đăng video ngắn đã duyệt lên kênh YouTube (Shorts) + kết nối OAuth + lượt xem bằng kết nối (14/12/2026)."""
import json
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import facebook, field_media, google_business as gbp, video_views, video_youtube as vyt
from app.errors import BusinessError
from app.models import Action, ShortVideo
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_video_facebook import _video

CID = "123-abc.apps.googleusercontent.com"
SECRET = "GOCSPX-abcdefghijklmnopqrstuvwxyz"
REAL_API = vyt.Api
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


class FakeYT:
    """Google + YouTube giả. status: uploadStatus trả về khi kiểm; fail: lỗi khi tải lên; channels: có kênh không."""

    def __init__(self, status="uploaded", privacy="public", fail=None, channels=True):
        self.status, self.privacy, self.fail, self.channels, self.calls = status, privacy, fail, channels, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url, req.content, dict(req.headers)))
        if url.startswith(vyt.TOKEN_URL):
            body = parse_qs(req.content.decode())
            if body["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": "a1", "refresh_token": "r1", "scope":
                                                 "openid https://www.googleapis.com/auth/youtube.upload email"})
            return httpx.Response(200, json={"access_token": "a2"})
        if url.startswith(vyt.USERINFO_URL):
            return httpx.Response(200, json={"email": "chu@example.com"})
        if url.startswith(f"{vyt.API}/channels"):
            return httpx.Response(200, json={"items": [{"id": "UC123", "snippet": {"title": "Tin học Thành Đức"}}]
                                             if self.channels else []})
        if url.startswith(vyt.UPLOAD_URL) and req.method == "POST":
            if self.fail:
                return httpx.Response(403, json={"error": {"code": 403, "message": "quota", "errors": [
                    {"reason": self.fail}]}})
            return httpx.Response(200, headers={"Location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=X"})
        if req.method == "PUT":
            return httpx.Response(200, json={"id": "abcDEF12345", "status": {"uploadStatus": "uploaded"}})
        if url.startswith(f"{vyt.API}/videos"):
            if "part=statistics" in url:
                return httpx.Response(200, json={"items": [{"statistics": {"viewCount": "321"}}]})
            return httpx.Response(200, json={"items": [{"status": {"uploadStatus": self.status,
                                                                   "privacyStatus": self.privacy,
                                                                   "rejectionReason": "copyright"}}]})
        return httpx.Response(404, json={"error": {"code": 404, "message": "unknown"}})


def _use(monkeypatch, fake):
    monkeypatch.setattr(vyt, "Api", lambda http=None: REAL_API(httpx.Client(transport=httpx.MockTransport(fake))))
    return fake


@pytest.fixture
def yt(db, owner, noi_bo, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeYT())
    vyt.save_app(db, owner, noi_bo.id, CID, SECRET)
    state = parse_qs(urlparse(vyt.login_url(db, owner, noi_bo.id)).query)["state"][0]
    conn = vyt.finish_login(db, owner, state, "CODE")
    assert conn.status == "SAN_SANG" and conn.channel_title == "Tin học Thành Đức"
    fake.calls.clear()
    return conn


def test_dang_shorts_tai_len_hai_buoc(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeYT())
    v = _video(db, noi_bo, channels=("SHORTS",))
    msg = vyt.publish_now(db, owner, v.id)
    assert "YouTube Shorts" in msg
    start = [c for c in fake.calls if c[0] == "POST" and c[1].startswith(vyt.UPLOAD_URL)][0]
    meta = json.loads(start[2])
    assert meta["snippet"]["title"].endswith("#Shorts") and "Nạp mực tận nơi" in meta["snippet"]["description"]
    assert meta["status"]["privacyStatus"] == "public" and meta["snippet"]["tags"] == ["napmuc"]
    put = [c for c in fake.calls if c[0] == "PUT"][0]
    assert put[3]["authorization"] == "Bearer a2" and len(put[2]) == v.nbytes
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    p = v.posts[0]
    assert v.status == "DA_DANG" and p["url"] == "https://www.youtube.com/shorts/abcDEF12345" and p["yt_xu_ly"]
    with pytest.raises(BusinessError) as e:
        vyt.publish_now(db, owner, v.id)
    assert e.value.code == "ALREADY_DONE"


def test_hen_ngay_du_kien_roi_luot_gio_dang_va_kiem_xu_ly(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeYT())
    today = datetime.now(facebook.VN).date()
    v = _video(db, noi_bo, channels=("SHORTS",), planned_on=today + timedelta(days=1))
    assert "19:30" in vyt.after_approve(db, owner, v.id)
    assert vyt.run_due(db)["dang"] == 0 and not [c for c in fake.calls if c[0] == "PUT"]
    later = datetime(today.year, today.month, today.day, 20, 0, tzinfo=facebook.VN) + timedelta(days=1)
    assert vyt.run_due(db, now=later)["dang"] == 1
    _use(monkeypatch, FakeYT(status="processed"))
    assert vyt.run_due(db, now=later)["xong_xu_ly"] == 1
    db.expire_all()
    p = db.get(ShortVideo, v.id).posts[0]
    assert not p["yt_xu_ly"] and not p["yt_rieng_tu"]


def test_youtube_tu_choi_thi_go_link_khong_tu_thu_lai(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeYT(status="rejected"))
    v = _video(db, noi_bo, channels=("SHORTS",))
    vyt.run_due(db)
    vyt.run_due(db)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DUYET" and not v.posts and "từ chối" in vyt.state(db, v)["loi"]
    assert not vyt.due(db, v)


def test_bi_khoa_rieng_tu_thi_bao(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeYT(status="processed", privacy="private"))
    v = _video(db, noi_bo, channels=("SHORTS",))
    vyt.run_due(db)
    vyt.run_due(db)
    db.expire_all()
    assert vyt.state(db, db.get(ShortVideo, v.id))["rieng_tu"]


def test_het_luot_thu_lai_toi_da_3_lan(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeYT(fail="uploadLimitExceeded"))
    v = _video(db, noi_bo, channels=("SHORTS",))
    for _ in range(5):
        vyt.run_due(db)
    a = db.query(Action).filter_by(business_key=f"video:{v.id}:YOUTUBE").one()
    assert a.status == "LOI" and a.tries == 3 and "hết lượt" in a.error
    assert vyt.connection(db, noi_bo.id).status == "SAN_SANG"  # hết lượt không làm hỏng kết nối


def test_khong_tick_hoac_qua_han_hoac_video_ngang(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeYT())
    _video(db, noi_bo, channels=("REELS",))
    old = _video(db, noi_bo, channels=("SHORTS",), planned_on=date.today() - timedelta(days=5))
    assert vyt.run_due(db)["dang"] == 0 and not fake.calls
    assert vyt.state(db, old)["qua_han"]
    ngang = _video(db, noi_bo, size="640x360", channels=())
    assert not vyt.shorts_ok(ngang) and "#Shorts" not in vyt.title_of(ngang)
    assert vyt.link_of(ngang, "x" * 11).endswith("watch?v=" + "x" * 11)


def test_ban_thu_khong_dang(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    from app.config import get_settings
    fake = _use(monkeypatch, FakeYT())
    v = _video(db, noi_bo, channels=("SHORTS",))
    monkeypatch.setattr(type(get_settings()), "is_staging", property(lambda self: True))
    with pytest.raises(BusinessError) as e:
        vyt.publish_now(db, owner, v.id)
    assert e.value.code == "YT_STAGING" and not [c for c in fake.calls if c[1].startswith(vyt.UPLOAD_URL)]


def test_tai_khoan_chua_co_kenh(db, owner, noi_bo, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeYT(channels=False))
    vyt.save_app(db, owner, noi_bo.id, CID, SECRET)
    state = parse_qs(urlparse(vyt.login_url(db, owner, noi_bo.id)).query)["state"][0]
    conn = vyt.finish_login(db, owner, state, "CODE")
    assert conn.status == "LOI" and "chưa có kênh" in conn.error and not vyt.ready(conn)


def test_dung_chung_client_id_google_business(db, owner, noi_bo):  # noqa: F811
    with pytest.raises(BusinessError):
        vyt.save_app(db, owner, noi_bo.id, "", "", from_gbp=True)
    gbp.save_app(db, owner, noi_bo.id, CID, SECRET)
    conn = vyt.save_app(db, owner, noi_bo.id, "", "", from_gbp=True)
    assert conn.oauth_client_id == CID and conn.oauth_secret_enc
    assert "youtube.upload" in vyt.login_url(db, owner, noi_bo.id)


def test_luot_xem_doc_bang_ket_noi_khi_khong_co_khoa(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    from app.config import get_settings
    fake = _use(monkeypatch, FakeYT())
    monkeypatch.setattr(get_settings(), "youtube_api_key", "")
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    v = _video(db, noi_bo, channels=("SHORTS",))
    vyt.publish_now(db, owner, v.id)
    http = httpx.Client(transport=httpx.MockTransport(fake))
    out = video_views.refresh(db, http=http, video_id=v.id, force=True)
    assert out["doc"] == 1, out
    db.expire_all()
    assert db.get(ShortVideo, v.id).posts[0]["views"] == 321
    stats = [c for c in fake.calls if "part=statistics" in c[1]][0]
    assert stats[3]["authorization"] == "Bearer a2" and "key=" not in stats[1]


def test_trang_ket_noi_va_nut_dang(db, owner, noi_bo, yt, browser, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeYT())
    v = _video(db, noi_bo, channels=())
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/youtube").text
    assert "Tin học Thành Đức" in page and "/ket-noi/youtube/callback" in page
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Đăng lên YouTube ngay" in page
    r = browser.submit(f"/video-ngan/{v.id}/dang-youtube", {}, page=f"/video-ngan/{v.id}")
    assert r.status_code == 303, r.text
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "YouTube đang xử lý" in page and "Đăng lên YouTube ngay" not in page


def test_video_ke_hoach_one_khong_bi_tran_moi_luot(db, owner, noi_bo, yt, monkeypatch):  # noqa: F811
    """Video từ kế hoạch ONE không bị trần PER_RUN và không tính vào trần của video thường (19/12/2026)."""
    for k in range(9):
        db.add(ShortVideo(client_id=noi_bo.id, title=f"V{k}", kind="THANH", status="DA_DUYET", file="", dirty=False,
                          render="", channels=["YOUTUBE"], one_plan_id=f"p{k}" if k < 5 else None))
    db.commit()
    monkeypatch.setattr(vyt, "due", lambda s, v, now=None: True)
    monkeypatch.setattr(vyt, "publish", lambda s, u, vid, http=None, actor="": None)
    assert vyt.run_due(db)["dang"] == 5 + vyt.PER_RUN
