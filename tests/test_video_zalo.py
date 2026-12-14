"""Tự đăng video ngắn đã duyệt lên Zalo OA (bài viết video) + kết nối OAuth v4 PKCE (14/12/2026)."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import facebook, field_media, video_zalo as vzl
from app.errors import BusinessError
from app.models import Action, ShortVideo
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_video_facebook import _video

APP_ID = "595800000000000001"
SECRET = "khoa-bi-mat-abcdefgh"
REAL_API = vzl.Api
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


class FakeZalo:
    """Zalo giả. video: status upload_video/verify; art: id bài khi verify (rỗng = đang xử lý); fail: mã lỗi khi tải lên."""

    def __init__(self, video=1, art="ART1", fail=0):
        self.video, self.art, self.fail, self.calls, self.n = video, art, fail, [], 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url, req.content, dict(req.headers)))
        if url.startswith(vzl.TOKEN_URL):
            self.n += 1
            return httpx.Response(200, json={"access_token": f"act{self.n}", "refresh_token": f"ref{self.n}",
                                             "expires_in": "90000"})
        if url.startswith(vzl.OA_URL):
            return httpx.Response(200, json={"error": 0, "message": "Success",
                                             "data": {"oa_id": "OA1", "name": "Mực in Thành Đức"}})
        if url.startswith(vzl.UPLOAD_CHECK_URL):
            return httpx.Response(200, json={"error": 0, "data": {"status": self.video, "video_id": "VID9",
                                                                  "status_message": "x"}})
        if url.startswith(vzl.UPLOAD_URL):
            if self.fail:
                return httpx.Response(200, json={"error": self.fail, "message": "bad"})
            return httpx.Response(200, json={"error": 0, "data": {"token": "UPTOK"}})
        if url.startswith(vzl.CREATE_URL):
            return httpx.Response(200, json={"error": 0, "data": {"token": "ARTTOK"}})
        if url.startswith(vzl.VERIFY_URL):
            return httpx.Response(200, json={"error": 0, "data": {"id": self.art} if self.art else {}})
        if url.startswith(vzl.DETAIL_URL):
            return httpx.Response(200, json={"error": 0, "data": {"link_view": "https://zalo.me/oa/bai/ART1", "total_view": 0}})
        return httpx.Response(404, json={"error": -1, "message": "unknown"})


def _use(monkeypatch, fake):
    monkeypatch.setattr(vzl, "Api", lambda http=None: REAL_API(httpx.Client(transport=httpx.MockTransport(fake))))
    monkeypatch.setattr(vzl, "_sleep", lambda sec: None)
    return fake


def _connect(db, owner, client_id):  # noqa: F811
    vzl.save_app(db, owner, client_id, APP_ID, SECRET)
    url = vzl.login_url(db, owner, client_id)
    q = parse_qs(urlparse(url).query)
    assert q["app_id"] == [APP_ID] and q["redirect_uri"][0].endswith("/ket-noi/zalo/callback") and q["code_challenge"]
    return vzl.finish_login(db, owner, q["state"][0], "CODE", "OA1")


@pytest.fixture
def zl(db, owner, noi_bo, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeZalo())
    conn = _connect(db, owner, noi_bo.id)
    assert conn.status == "SAN_SANG" and conn.oa_name == "Mực in Thành Đức" and conn.oa_id == "OA1"
    tok = [c for c in fake.calls if c[1].startswith(vzl.TOKEN_URL)][0]
    form = parse_qs(tok[2].decode())
    assert form["grant_type"] == ["authorization_code"] and form["code_verifier"] and tok[3]["secret_key"] == SECRET
    fake.calls.clear()
    return conn


def test_dang_ngay_di_het_cac_buoc(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeZalo())
    v = _video(db, noi_bo, channels=("ZALO",))
    assert vzl.publish_now(db, owner, v.id) == "Đã đăng video lên Zalo OA."
    up = [c for c in fake.calls if c[1].startswith(vzl.UPLOAD_URL) and not c[1].startswith(vzl.UPLOAD_CHECK_URL)][0]
    assert up[3]["access_token"] == "act1" and b'name="file"' in up[2]
    create = json.loads([c for c in fake.calls if c[1].startswith(vzl.CREATE_URL)][0][2])
    assert create["type"] == "video" and create["video_id"] == "VID9" and len(create["title"]) <= 150
    assert len(create["description"]) <= 300 and f"/cong-khai/video-bia/{v.id}/" in create["avatar"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DANG" and v.posts[-1]["kenh"] == "ZALO" and v.posts[-1]["url"] == "https://zalo.me/oa/bai/ART1"
    with pytest.raises(BusinessError) as e:
        vzl.publish_now(db, owner, v.id)
    assert e.value.code == "ALREADY_DONE"


def test_zalo_xu_ly_cham_thi_luot_gio_di_tiep(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeZalo(video=3))
    v = _video(db, noi_bo, channels=("ZALO",))
    assert vzl.run_due(db)["dang"] == 1
    db.expire_all()
    st = vzl.state(db, db.get(ShortVideo, v.id))
    assert st["xu_ly"] and not st["nut"] and st["buoc"] == "Zalo đang xử lý video"
    _use(monkeypatch, FakeZalo(video=1, art=""))
    assert vzl.run_due(db)["buoc"] == 1  # VIDEO → BAI, bài chưa có id
    _use(monkeypatch, FakeZalo())
    vzl.run_due(db)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DANG" and vzl.zl_post(v)["zl_id"] == "ART1"


def test_video_bi_tu_choi_khong_tu_dang_lai(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeZalo(video=4))
    v = _video(db, noi_bo, channels=("ZALO",))
    vzl.run_due(db)
    vzl.run_due(db)
    a = db.query(Action).filter_by(business_key=f"video:{v.id}:ZALO").one()
    assert a.status == "LOI" and a.tries == 3 and "Zalo không nhận video" in a.error
    assert vzl.run_due(db)["dang"] == 0


def test_ma_het_hieu_luc_thi_bao_ket_noi_lai(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeZalo(fail=-216))
    v = _video(db, noi_bo, channels=("ZALO",))
    with pytest.raises(BusinessError):
        vzl.publish_now(db, owner, v.id)
    conn = vzl.connection(db, noi_bo.id)
    assert conn.status == "LOI" and not vzl.ready(conn) and "Kết nối Zalo OA lại" in conn.error


def test_token_het_han_thi_lam_moi_va_giu_ma_moi(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeZalo())
    zl.access_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    v = _video(db, noi_bo, channels=("ZALO",))
    vzl.publish_now(db, owner, v.id)
    ref = [c for c in fake.calls if c[1].startswith(vzl.TOKEN_URL)][0]
    assert parse_qs(ref[2].decode())["grant_type"] == ["refresh_token"]
    db.expire_all()
    from app.web_publish import decrypt
    assert decrypt(vzl.connection(db, noi_bo.id).refresh_token_enc) == "ref1"


def test_khong_tick_qua_han_ban_thu(db, owner, noi_bo, zl, monkeypatch):  # noqa: F811
    from app.config import get_settings
    fake = _use(monkeypatch, FakeZalo())
    _video(db, noi_bo, channels=("REELS",))
    old = _video(db, noi_bo, channels=("ZALO",), planned_on=datetime.now(facebook.VN).date() - timedelta(days=5))
    assert vzl.run_due(db)["dang"] == 0 and not fake.calls
    assert vzl.state(db, old)["qua_han"]
    v = _video(db, noi_bo, channels=("ZALO",))
    monkeypatch.setattr(type(get_settings()), "is_staging", property(lambda self: True))
    with pytest.raises(BusinessError) as e:
        vzl.publish_now(db, owner, v.id)
    assert e.value.code == "ZL_STAGING"


def test_tep_xac_thuc_va_anh_bia(db, owner, noi_bo, zl, browser):  # noqa: F811
    with pytest.raises(BusinessError):
        vzl.save_verify(db, owner, noi_bo.id, "index.html", "<meta>")
    with pytest.raises(BusinessError):
        vzl.save_verify(db, owner, noi_bo.id, "zalo_verifierABC.html", "<script>alert(1)</script>")
    body = '<meta property="zalo-platform-site-verification" content="ABC123" />'
    vzl.save_verify(db, owner, noi_bo.id, "zalo_verifierABC123.html", body)
    r = browser.get("/zalo_verifierABC123.html")
    assert r.status_code == 200 and "ABC123" in r.text
    assert browser.get("/zalo_verifierKHAC.html").status_code == 404
    assert browser.get("/cong-khai/video-bia/1/sai-chu-ky.jpg").status_code == 404


def test_trang_ket_noi_callback_va_nut_dang(db, owner, noi_bo, browser, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeZalo())
    browser.login("tuan")
    vzl.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    state = parse_qs(urlparse(vzl.login_url(db, owner, noi_bo.id)).query)["state"][0]
    r = browser.get(f"/ket-noi/zalo/callback?state={state}&code=CODE&oa_id=OA1", follow_redirects=False)
    assert r.status_code == 303 and f"/khach-hang/{noi_bo.id}/zalo-oa?ok=" in r.headers["location"]
    page = browser.get(f"/khach-hang/{noi_bo.id}/zalo-oa").text
    assert "Mực in Thành Đức" in page and "/ket-noi/zalo/callback" in page
    v = _video(db, noi_bo, channels=())
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Đăng lên Zalo OA ngay" in page
    r = browser.submit(f"/video-ngan/{v.id}/dang-zalo", {}, page=f"/video-ngan/{v.id}")
    assert r.status_code == 303, r.text
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Đăng lên Zalo OA ngay" not in page and "Đã lên Zalo OA" in page
