"""Tự đăng video ngắn đã duyệt lên Facebook Page: Reels hoặc video thường trên Trang (14/12/2026)."""
import subprocess
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import facebook, field_media, video_facebook as vfb
from app.errors import BusinessError
from app.images import path_of
from app.models import Action, ShortVideo
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import connected  # noqa: F401

REAL_GRAPH = facebook.Graph
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


def _fake(log, status=None, fail=None):
    """Facebook giả: video_reels start/finish, rupload, graph-video, đọc trạng thái video."""
    def handler(req: httpx.Request):
        host, path = req.url.host, req.url.path
        log.append((req.method, host, path, dict(req.url.params), req.content if req.method == "POST" else b"",
                    dict(req.headers)))
        if fail and fail(host, path):
            return httpx.Response(400, json={"error": {"message": "Video quá ngắn", "code": 100}})
        if host == "rupload.facebook.com":
            return httpx.Response(200, json={"success": True})
        if host == "graph-video.facebook.com" and path.endswith("/111/videos"):
            return httpx.Response(200, json={"id": "1234567888"})
        if path.endswith("/111/video_reels"):
            body = req.content.decode()
            if "upload_phase=start" in body:
                return httpx.Response(200, json={"video_id": "1234567777", "upload_url": "https://rupload.facebook.com/x"})
            return httpx.Response(200, json={"success": True})
        if req.method == "GET" and path.rsplit("/", 1)[-1] in ("1234567777", "1234567888"):
            return httpx.Response(200, json=status or {"status": {"video_status": "processing"}})
        return httpx.Response(404, json={"error": {"message": "unknown", "code": 803}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _video(db, client, size="360x640", seconds=4, channels=("REELS",), planned_on=None, approved_ago=0):
    rel = f"kh{client.id}/video-ngan/v{size}.mp4"
    out = path_of(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=15",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
    v = ShortVideo(client_id=client.id, title="Nạp mực", kind="THANH", status="DA_DUYET", file=rel, dirty=False,
                   render="", duration=seconds, nbytes=out.stat().st_size, caption="Nạp mực tận nơi Bình Tân",
                   hashtags="#napmuc", channels=list(channels), planned_on=planned_on,
                   plan={"khung": "9:16" if size == "360x640" else "16:9"},
                   approved_by="Tuấn", approved_at=datetime.now(timezone.utc) - timedelta(days=approved_ago))
    db.add(v)
    db.commit()
    return v


def _use(monkeypatch, log, **kw):
    monkeypatch.setattr(facebook, "Graph", lambda http=None: REAL_GRAPH(_fake(log, **kw)))


def test_dang_reels_ba_buoc(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log)
    v = _video(db, noi_bo)
    msg = vfb.publish_now(db, owner, v.id)
    assert "Facebook Reels" in msg
    reels = [x for x in log if x[2].endswith("/111/video_reels")]
    assert len(reels) == 2 and b"upload_phase=start" in reels[0][4] and b"upload_phase=finish" in reels[1][4]
    assert b"video_state=PUBLISHED" in reels[1][4] and "N%E1%BA%A1p" in reels[1][4].decode()  # caption đi kèm
    up = [x for x in log if x[1] == "rupload.facebook.com"][0]
    assert up[2].endswith("/1234567777") and up[5]["authorization"] == "OAuth PAGE_TOKEN"
    assert int(up[5]["file_size"]) == len(up[4]) == path_of(v.file).stat().st_size
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    p = v.posts[0]
    assert v.status == "DA_DANG" and p["kenh"] == "REELS" and p["url"] == "https://www.facebook.com/reel/1234567777"
    assert p["fb_xu_ly"] and p["tu_dang"]
    # Bấm lại: không đăng lần hai
    with pytest.raises(BusinessError) as e:
        vfb.publish_now(db, owner, v.id)
    assert e.value.code == "ALREADY_DONE"


def test_video_ngang_thanh_video_trang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log)
    v = _video(db, noi_bo, size="640x360")
    assert vfb.target(v) == "FB"
    vfb.publish_now(db, owner, v.id)
    assert [x for x in log if x[1] == "graph-video.facebook.com"]
    assert not [x for x in log if "video_reels" in x[2]]
    db.expire_all()
    assert db.get(ShortVideo, v.id).posts[0]["url"] == "https://www.facebook.com/111/videos/1234567888"


def test_hen_theo_ngay_du_kien_roi_luot_gio_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log)
    today = datetime.now(facebook.VN).date()
    v = _video(db, noi_bo, planned_on=today + timedelta(days=1))
    msg = vfb.after_approve(db, owner, v.id)
    assert "19:30" in msg and not log
    assert vfb.run_due(db)["dang"] == 0
    later = datetime(today.year, today.month, today.day, 20, 0, tzinfo=facebook.VN) + timedelta(days=1)
    assert vfb.run_due(db, now=later)["dang"] == 1
    db.expire_all()
    assert db.get(ShortVideo, v.id).posts[0]["kenh"] == "REELS"
    # Facebook xử lý xong: lượt giờ sau bỏ cờ đang xử lý, lấy link thật
    log2 = []
    _use(monkeypatch, log2, status={"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}},
                                    "permalink_url": "/reel/1234567777/"})
    assert vfb.run_due(db, now=later)["xong_xu_ly"] == 1
    db.expire_all()
    p = db.get(ShortVideo, v.id).posts[0]
    assert not p["fb_xu_ly"] and p["url"] == "https://www.facebook.com/reel/1234567777/"


def test_khong_tick_facebook_hoac_qua_han_thi_khong_tu_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log)
    _video(db, noi_bo, channels=("TIKTOK",))
    old = _video(db, noi_bo, size="360x640", planned_on=date.today() - timedelta(days=5))
    assert vfb.run_due(db)["dang"] == 0 and not log
    assert vfb.state(db, old)["qua_han"]


def test_loi_thu_lai_toi_da_3_lan(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log, fail=lambda host, path: host == "rupload.facebook.com")
    v = _video(db, noi_bo)
    for _ in range(5):
        vfb.run_due(db)
    a = db.query(Action).filter_by(business_key=f"video:{v.id}:FACEBOOK").one()
    assert a.status == "LOI" and a.tries == 3 and "Video quá ngắn" in a.error
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "DA_DUYET" and not db.get(ShortVideo, v.id).posts


def test_facebook_bao_loi_xu_ly_thi_go_link(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log, status={"status": {"video_status": "error",
                                              "processing_phase": {"status": "error",
                                                                   "error": {"message": "Sai định dạng"}}}})
    v = _video(db, noi_bo)
    vfb.run_due(db)
    vfb.run_due(db)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DUYET" and not v.posts
    assert "Sai định dạng" in vfb.state(db, v)["loi"]


def test_ban_thu_khong_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    from app.config import get_settings
    log = []
    _use(monkeypatch, log)
    v = _video(db, noi_bo)
    monkeypatch.setattr(type(get_settings()), "is_staging", property(lambda self: True))
    with pytest.raises(BusinessError) as e:
        vfb.publish_now(db, owner, v.id)
    assert e.value.code == "STAGING_LOCKED" and not [x for x in log if x[0] == "POST"]


def test_trang_video_co_o_facebook_va_nut(db, owner, noi_bo, connected, browser, monkeypatch):  # noqa: F811
    log = []
    _use(monkeypatch, log)
    v = _video(db, noi_bo, channels=())
    browser.login("tuan")
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Đăng lên Facebook ngay" in page and "duyệt xong app tự đăng lên Page" in page
    r = browser.submit(f"/video-ngan/{v.id}/dang-facebook", {}, page=f"/video-ngan/{v.id}")
    assert r.status_code == 303, r.text
    page = browser.get(f"/video-ngan/{v.id}").text
    assert "Facebook đang xử lý" in page and "Đăng lên Facebook ngay" not in page


def test_video_ke_hoach_one_khong_bi_tran_moi_luot(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    """Video từ kế hoạch ONE không bị trần PER_RUN và không tính vào trần của video thường (19/12/2026)."""
    made = []
    for k in range(9):
        v = ShortVideo(client_id=noi_bo.id, title=f"V{k}", kind="THANH", status="DA_DUYET", file="", dirty=False,
                       render="", channels=["REELS"], one_plan_id=f"p{k}" if k < 5 else None)
        db.add(v)
        made.append(v)
    db.commit()
    done = []
    monkeypatch.setattr(vfb, "due", lambda s, v, now=None: True)
    monkeypatch.setattr(vfb, "publish", lambda s, u, vid, http=None, actor="": done.append(vid))
    assert vfb.run_due(db)["dang"] == 5 + vfb.PER_RUN
    assert {v.id for v in made[:5]} <= set(done)
