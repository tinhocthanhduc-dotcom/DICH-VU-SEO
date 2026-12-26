"""Gửi video ngắn đã duyệt vào hộp thư TikTok + kết nối OAuth TikTok (14/12/2026)."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import facebook, field_media, video_tiktok as vtt
from app.errors import BusinessError
from app.models import Action, ShortVideo
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_video_facebook import _video

KEY = "sbawtestkey1234"
SECRET = "secret-abcdefghijklmnop"
REAL_API = vtt.Api
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


class FakeTT:
    """TikTok giả. status: tình trạng khi hỏi; ids: post id công khai; fail: mã lỗi khi init; scope: quyền cấp."""

    def __init__(self, status="SEND_TO_USER_INBOX", ids=(), fail="", scope="user.info.basic,video.upload"):
        self.status, self.ids, self.fail, self.scope, self.calls, self.n = status, list(ids), fail, scope, [], 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url, req.content, dict(req.headers)))
        if url.startswith(vtt.TOKEN_URL):
            self.n += 1
            return httpx.Response(200, json={"access_token": f"act{self.n}", "expires_in": 86400, "open_id": "OPEN1",
                                             "refresh_token": f"ref{self.n}", "refresh_expires_in": 31536000,
                                             "scope": self.scope, "token_type": "Bearer"})
        if url.startswith(vtt.USER_URL):
            return httpx.Response(200, json={"data": {"user": {"open_id": "OPEN1", "display_name": "Mực in Thành Đức"}},
                                             "error": {"code": "ok", "message": ""}})
        if url.startswith(vtt.INIT_URL):
            if self.fail:
                return httpx.Response(403, json={"error": {"code": self.fail, "message": "x", "log_id": "L"}})
            return httpx.Response(200, json={"data": {"publish_id": "v_inbox_file~1", "upload_url":
                                                      "https://open-upload.tiktokapis.com/video/?upload_id=1"},
                                             "error": {"code": "ok", "message": ""}})
        if req.method == "PUT":
            return httpx.Response(201)
        if url.startswith(vtt.STATUS_URL):
            return httpx.Response(200, json={"data": {"status": self.status, "fail_reason": "",
                                                      "publicaly_available_post_id": self.ids},
                                             "error": {"code": "ok", "message": ""}})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "unknown"}})


def _use(monkeypatch, fake):
    monkeypatch.setattr(vtt, "Api", lambda http=None: REAL_API(httpx.Client(transport=httpx.MockTransport(fake))))
    monkeypatch.setattr(vtt, "_remind", lambda s, v: None)
    return fake


def _connect(db, owner, client_id):  # noqa: F811
    vtt.save_app(db, owner, client_id, KEY, SECRET)
    url = vtt.login_url(db, owner, client_id)
    q = parse_qs(urlparse(url).query)
    assert q["scope"] == ["user.info.basic,video.upload,video.list"] and q["redirect_uri"][0].endswith("/ket-noi/tiktok/callback")
    return vtt.finish_login(db, owner, q["state"][0], "CODE")


@pytest.fixture
def tt(db, owner, noi_bo, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeTT())
    conn = _connect(db, owner, noi_bo.id)
    assert conn.status == "SAN_SANG" and conn.display_name == "Mực in Thành Đức" and conn.open_id == "OPEN1"
    fake.calls.clear()
    return conn


def test_gui_vao_hop_thu(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeTT())
    v = _video(db, noi_bo, channels=("TIKTOK",))
    assert "hộp thư TikTok" in vtt.publish_now(db, owner, v.id)
    init = [c for c in fake.calls if c[1].startswith(vtt.INIT_URL)][0]
    body = json.loads(init[2])["source_info"]
    assert body == {"source": "FILE_UPLOAD", "video_size": v.nbytes, "chunk_size": v.nbytes, "total_chunk_count": 1}
    assert init[3]["authorization"] == "Bearer act1"  # mã còn hạn, không làm mới
    put = [c for c in fake.calls if c[0] == "PUT"][0]
    assert put[3]["content-range"] == f"bytes 0-{v.nbytes - 1}/{v.nbytes}" and len(put[2]) == v.nbytes
    db.expire_all()
    st = vtt.state(db, db.get(ShortVideo, v.id))
    assert st["gui"] and not st["nut"] and st["post"] is None
    with pytest.raises(BusinessError) as e:
        vtt.publish_now(db, owner, v.id)
    assert e.value.code == "ALREADY_DONE"


def test_chia_phan_theo_luat_tiktok():
    mb = 1024 * 1024
    assert vtt.plan_chunks(3 * mb) == (3 * mb, 1)
    assert vtt.plan_chunks(64 * mb) == (64 * mb, 1)
    assert vtt.plan_chunks(95 * mb) == (10 * mb, 9)  # phần cuối 15 MB gánh phần dư


def test_luot_gio_ghi_link_khi_da_dang(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT())
    vtt.set_username(db, owner, noi_bo.id, "https://www.tiktok.com/@mucinthanhduc")
    v = _video(db, noi_bo, channels=("TIKTOK",))
    assert vtt.run_due(db)["gui"] == 1
    assert vtt.run_due(db)["cap_nhat"] == 1  # PROCESSING_UPLOAD → SEND_TO_USER_INBOX
    db.expire_all()
    assert vtt.state(db, db.get(ShortVideo, v.id))["buoc"].startswith("Đã vào hộp thư")
    _use(monkeypatch, FakeTT(status="PUBLISH_COMPLETE", ids=[7300000000000000001]))
    vtt.run_due(db)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DANG" and v.posts[0]["url"] == "https://www.tiktok.com/@mucinthanhduc/video/7300000000000000001"


def test_da_dang_nhung_chua_co_ten_thi_nhac_dan_link(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT(status="PUBLISH_COMPLETE", ids=[123]))
    v = _video(db, noi_bo, channels=("TIKTOK",))
    vtt.run_due(db)
    vtt.run_due(db)
    db.expire_all()
    st = vtt.state(db, db.get(ShortVideo, v.id))
    assert st["can_link"] and st["post"] is None


def test_hop_thu_day_thi_thu_toi_da_3_lan(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT(fail="spam_risk_too_many_pending_share"))
    v = _video(db, noi_bo, channels=("TIKTOK",))
    for _ in range(5):
        vtt.run_due(db)
    a = db.query(Action).filter_by(business_key=f"video:{v.id}:TIKTOK").one()
    assert a.status == "LOI" and a.tries == 3 and "5 video chờ" in a.error
    assert vtt.connection(db, noi_bo.id).status == "SAN_SANG"


def test_moi_ngay_toi_da_3_video(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT())
    vids = [_video(db, noi_bo, channels=("TIKTOK",)) for _ in range(4)]
    assert vtt.run_due(db)["gui"] == 3
    assert vtt.run_due(db)["gui"] == 0
    db.expire_all()
    assert not vtt.state(db, db.get(ShortVideo, vids[-1].id))["gui"]


def test_token_het_han_thi_lam_moi_va_giu_ma_moi(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeTT())
    tt.access_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    v = _video(db, noi_bo, channels=("TIKTOK",))
    vtt.publish_now(db, owner, v.id)
    ref = [c for c in fake.calls if c[1].startswith(vtt.TOKEN_URL)][0]
    assert parse_qs(ref[2].decode())["grant_type"] == ["refresh_token"]
    db.expire_all()
    from app.web_publish import decrypt
    assert decrypt(vtt.connection(db, noi_bo.id).refresh_token_enc) == "ref1"


def test_ma_het_hieu_luc_thi_bao_ket_noi_lai(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT(fail="access_token_invalid"))
    v = _video(db, noi_bo, channels=("TIKTOK",))
    with pytest.raises(BusinessError):
        vtt.publish_now(db, owner, v.id)
    conn = vtt.connection(db, noi_bo.id)
    assert conn.status == "LOI" and not vtt.ready(conn)


def test_thieu_quyen_video_upload(db, owner, noi_bo, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT(scope="user.info.basic"))
    with pytest.raises(BusinessError) as e:
        _connect(db, owner, noi_bo.id)
    assert e.value.code == "TT_SCOPE"


def test_khong_tick_qua_han_ban_thu(db, owner, noi_bo, tt, monkeypatch):  # noqa: F811
    from app.config import get_settings
    fake = _use(monkeypatch, FakeTT())
    _video(db, noi_bo, channels=("REELS",))
    old = _video(db, noi_bo, channels=("TIKTOK",), planned_on=datetime.now(facebook.VN).date() - timedelta(days=5))
    assert vtt.run_due(db)["gui"] == 0 and not fake.calls
    assert vtt.state(db, old)["qua_han"]
    v = _video(db, noi_bo, channels=("TIKTOK",))
    monkeypatch.setattr(type(get_settings()), "is_staging", property(lambda self: True))
    with pytest.raises(BusinessError) as e:
        vtt.publish_now(db, owner, v.id)
    assert e.value.code == "TT_STAGING" and not [c for c in fake.calls if c[1].startswith(vtt.INIT_URL)]


def test_trang_ket_noi_callback_chung_va_nut_gui(db, owner, noi_bo, browser, monkeypatch):  # noqa: F811
    _use(monkeypatch, FakeTT())
    browser.login("tuan")
    vtt.save_app(db, owner, noi_bo.id, KEY, SECRET)
    state = parse_qs(urlparse(vtt.login_url(db, owner, noi_bo.id)).query)["state"][0]
    r = browser.get(f"/ket-noi/tiktok/callback?state={state}&code=CODE", follow_redirects=False)
    assert r.status_code == 303 and f"/khach-hang/{noi_bo.id}/tiktok?ok=" in r.headers["location"]
    page = browser.get(f"/khach-hang/{noi_bo.id}/tiktok").text
    assert "Mực in Thành Đức" in page and "/ket-noi/tiktok/callback" in page
    v = _video(db, noi_bo, channels=())
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Gửi vào TikTok ngay" in page
    r = browser.submit(f"/video-ngan/{v.id}/gui-tiktok", {}, page=f"/video-ngan/{v.id}")
    assert r.status_code == 303, r.text
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Gửi vào TikTok ngay" not in page and "Hộp thư" in page


# ---------- Gửi caption TikTok qua bot Zalo (26/12/2026) ----------

def _zalo_log(monkeypatch):
    sent = []
    monkeypatch.setattr(vtt.zalo, "try_send", lambda s, chat, text, http=None: sent.append((chat, text)) or "")
    return sent


def test_nhac_hop_thu_kem_tin_rieng_chu_mo_ta_tiktok(db, owner, noi_bo, monkeypatch):  # noqa: F811
    sent = _zalo_log(monkeypatch)
    monkeypatch.setattr(vtt.zalo, "owner_chat", lambda s: "CHU1")
    v = _video(db, noi_bo, channels=("TIKTOK",))
    v.plan = {**(v.plan or {}), "kenh_caption": {"TIKTOK": "Nạp mực 12A tận nơi Bình Tân\n\n#napmuc #mựcin"}}
    db.commit()
    vtt._remind(db, v)
    assert [c for c, _ in sent] == ["CHU1", "CHU1"]
    assert "hộp thư TikTok" in sent[0][1] and "nhấn giữ" in sent[0][1]
    assert sent[1][1] == "Nạp mực 12A tận nơi Bình Tân\n\n#napmuc #mựcin"  # chỉ chữ đăng, chép dán được ngay


def test_chua_co_ban_tiktok_thi_dung_caption_chinh(db, owner, noi_bo, monkeypatch):  # noqa: F811
    v = _video(db, noi_bo, channels=("TIKTOK",))
    assert vtt.caption(v) == "Nạp mực tận nơi Bình Tân\n\n#napmuc"


def test_chu_dai_chia_vai_tin_ngat_cuoi_dong():
    text = "\n".join(f"Dòng {i} " + "x" * 90 for i in range(60))
    parts = vtt._pieces(text)
    assert len(parts) > 1 and all(len(p) <= vtt.zalo.MAX_TEXT for p in parts)
    assert "\n".join(parts) == text


def test_nut_gui_caption_qua_zalo(db, owner, noi_bo, browser, monkeypatch):  # noqa: F811
    sent = _zalo_log(monkeypatch)
    browser.login("tuan")
    v = _video(db, noi_bo, channels=("TIKTOK",))
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Gửi caption TikTok qua Zalo" in page
    with pytest.raises(BusinessError) as e:  # chưa có mã chat
        vtt.caption_to_zalo(db, owner, v.id)
    assert e.value.code == "NO_ZALO_CHAT" and not sent
    owner.zalo_chat_id = "CHU1"
    db.commit()
    r = browser.submit(f"/video-ngan/{v.id}/caption-tiktok-zalo", {}, page=f"/video-ngan/{v.id}")
    assert r.status_code == 303, r.text
    assert sent == [("CHU1", "Nạp mực tận nơi Bình Tân\n\n#napmuc")]
    monkeypatch.setattr(vtt.zalo, "try_send", lambda s, chat, text, http=None: "Chưa lưu token bot.")
    with pytest.raises(BusinessError) as e:
        vtt.caption_to_zalo(db, owner, v.id)
    assert e.value.code == "ZALO_FAIL" and "token" in e.value.message
