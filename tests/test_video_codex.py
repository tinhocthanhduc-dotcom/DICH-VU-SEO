"""Xưởng dựng video bằng Codex trên Z2 theo bộ kịch bản (19/12/2026, Đợt 1)."""
import json
import os
import stat
import sys

import pytest

from app import field_media
from app import video_codex as vcx
from app import video_thanh_pham as vtp
from app.models import AiRun, ShortVideo
from scripts import dung_video_z2
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_video_thanh_pham import _mp4, _new

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")
SCRIPT = {"title": "Máy in Epson L6390", "scenes": [{"id": 1, "clip": "canh1.mp4", "text": "In màu tiết kiệm"}],
          "zalo": "0888 799 559"}


@pytest.fixture(autouse=True)
def noi_bo(request, monkeypatch):
    monkeypatch.setenv("SEO_VIDEO_INLINE", "1")
    if "khach" in request.fixturenames:
        c, db = request.getfixturevalue("khach"), request.getfixturevalue("db")
        c.package = "NOI_BO"
        c.phone = "0888 304 668"
        db.commit()
    monkeypatch.setattr(vtp, "CHUNK", 8 * 1024)


def _send(browser, v_id, name, data):
    chunk = vtp.CHUNK
    total = max(1, -(-len(data) // chunk))
    csrf = browser.csrf(f"/video-ngan/{v_id}")
    out = None
    for i in range(total):
        out = browser.post(f"/video-ngan/{v_id}/kich-ban/tai-len",
                           data={"csrf": csrf, "upload_id": "b" * 32, "index": str(i), "total": str(total),
                                 "size": str(len(data)), "name": name},
                           files={"chunk": ("phan", data[i * chunk:(i + 1) * chunk], "application/octet-stream")})
    return out


def _video(browser, db, khach):  # noqa: F811
    browser.login("tuan")
    _new(browser, khach, need_script="")
    v = db.query(ShortVideo).one()
    assert v.status == "CHO_LAM"
    return v


def test_bo_kich_ban_codex_dung_vao_cho_duyet(browser, db, owner, khach, tmp_path):  # noqa: F811
    v = _video(browser, db, khach)
    page = f"/video-ngan/{v.id}"
    assert "Nhờ Codex trên Z2 dựng theo kịch bản" in browser.get(page).text
    # Chưa có kịch bản thì không gửi được
    r = browser.submit(f"{page}/kich-ban/gui", {}, page=page)
    assert r.status_code == 400 and "file kịch bản" in r.text
    # Tải bộ kịch bản: tên có dấu được làm sạch, file lạ bị từ chối
    clip = _mp4(tmp_path, name="c.mp4").read_bytes()
    assert _send(browser, v.id, "Cảnh 1.mp4", clip).json()["name"] == "Canh_1.mp4"
    assert _send(browser, v.id, "kich-ban.json", json.dumps(SCRIPT).encode()).json()["done"]
    bad = _send(browser, v.id, "virus.exe", b"x" * 100)
    assert bad.status_code == 400 and "Chỉ nhận" in bad.json()["loi"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert [f["name"] for f in vcx.files(v)] == ["Canh_1.mp4", "kich-ban.json"]
    html = browser.get(page).text
    assert "Canh_1.mp4" in html and "Gửi Codex dựng" in html

    r = browser.submit(f"{page}/kich-ban/gui", {"note": "Thay logo trên áo"}, page=page)
    assert r.status_code == 303, r.text
    db.expire_all()
    assert vcx.state(db.get(ShortVideo, v.id)) == "CHO"
    assert "Đang chờ máy Codex" in browser.get(page).text

    # Chỉ máy codex nhận việc
    assert browser.get("/ai/video-dung/viec?may=claude", headers=KEY).json() == []
    jobs = browser.get("/ai/video-dung/viec?may=codex", headers=KEY).json()
    assert [j["id"] for j in jobs] == [v.id] and jobs[0]["claim"]
    job = jobs[0]
    assert job["files"] == ["Canh_1.mp4", "kich-ban.json"]
    assert "0888 304 668" in job["lenh"] and "Thay logo trên áo" in job["lenh"] and "ra/video.mp4" in job["lenh"]
    assert "KHÔNG đưa giá" in job["lenh"]
    assert browser.get("/ai/video-dung/viec?may=codex", headers=KEY).json() == []  # đang dựng: không giao lại
    got = browser.get(f"/ai/video-dung/viec/{v.id}/file/kich-ban.json", headers=KEY)
    assert got.status_code == 200 and json.loads(got.content)["zalo"] == "0888 799 559"
    assert browser.get(f"/ai/video-dung/viec/{v.id}/file/..%2F..%2Fetc", headers=KEY).status_code == 404
    assert browser.get(f"/ai/video-dung/viec/{v.id}/file/kich-ban.json").status_code == 401

    # Codex gửi MP4 → app kiểm + nén như video thành phẩm → Chờ duyệt, máy AI soạn caption
    r = browser.post(f"/ai/video-dung/viec/{v.id}/video?ghi_chu=Đã ghép 1 cảnh", content=clip,
                     headers={**KEY, "X-Claim": job["claim"], "Content-Type": "video/mp4"})
    assert r.status_code == 200 and r.json()["ok"], r.text
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.render == "" and v.status == "CHO_DUYET" and v.file.endswith(".mp4"), v.render_note
    assert vcx.state(v) == "XONG" and vcx.kb(v)["ghi_chu"] == "Đã ghép 1 cảnh" and v.ai == "CHO"
    run = db.query(AiRun).filter(AiRun.kind == "DUNG_VIDEO").one()
    assert run.status == "DONE" and run.client_id == khach.id
    assert "Codex đã dựng xong" in browser.get(page).text


def test_loi_thu_lai_roi_dung_va_khach_ngoai(browser, db, owner, khach, tmp_path):  # noqa: F811
    v = _video(browser, db, khach)
    page = f"/video-ngan/{v.id}"
    _send(browser, v.id, "kb.txt", "Cảnh 1: máy in".encode())
    browser.submit(f"{page}/kich-ban/gui", {}, page=page)
    for i in range(2):
        job = browser.get("/ai/video-dung/viec?may=codex", headers=KEY).json()[0]
        r = browser.post(f"/ai/video-dung/viec/{v.id}/loi", headers={**KEY, "X-Claim": job["claim"]},
                         json={"ly_do": "thiếu clip cảnh 2"})
        assert r.status_code == 200
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert vcx.state(v) == "LOI" and vcx.kb(v)["loi"] == "thiếu clip cảnh 2"
    assert browser.get("/ai/video-dung/viec?may=codex", headers=KEY).json() == []
    assert "Codex không dựng được: thiếu clip cảnh 2" in browser.get(page).text
    # Bỏ file khỏi bộ kịch bản
    assert browser.submit(f"{page}/kich-ban/xoa", {"name": "kb.txt"}, page=page).status_code == 303
    db.expire_all()
    assert vcx.files(db.get(ShortVideo, v.id)) == []
    # Khách ngoài: không dùng gói đăng nhập trên Z2
    _send(browser, v.id, "kb.txt", b"canh 1")
    khach.package = "SEO_DIA_PHUONG"
    db.commit()
    r = browser.submit(f"{page}/kich-ban/gui", {}, page=page)
    assert r.status_code == 400 and "khách nội bộ" in r.text


def test_may_z2_dung_bang_codex_gia(tmp_path, monkeypatch):
    """scripts/dung_video_z2.py: tải bộ kịch bản, chạy codex (giả) trong thư mục riêng, gửi MP4 về."""
    clip = _mp4(tmp_path, name="canh1.mp4")
    fake = tmp_path / "codex"
    fake.write_text(f"#!{sys.executable}\nimport shutil, sys\nsys.stdin.read()\n"
                    "assert open('vao/kb.json').read().startswith('{')\n"
                    "shutil.copy('vao/canh1.mp4', 'ra/video.mp4')\nopen('ra/ghi-chu.txt', 'w').write('Ghép 1 cảnh')\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(dung_video_z2, "HOME", tmp_path)
    sent, calls = [], []

    def call(method, path, body=None, claim=""):
        calls.append((method, path))
        return [{"id": 7, "ten": "KH001 · dựng video #7", "lenh": "dựng đi", "files": ["kb.json", "canh1.mp4"],
                 "claim": "c1"}] if method == "GET" else {"ok": True}

    def tai(path, dest):
        dest.write_bytes(b'{"a": 1}' if path.endswith("kb.json") else clip.read_bytes())

    def gui(path, file, claim=""):
        sent.append((path, os.path.getsize(file), claim))

    assert dung_video_z2.mot_luot(call, tai, gui, str(fake), lambda m: None) == 1
    assert sent and sent[0][0].startswith("/ai/video-dung/viec/7/video?ghi_chu=Gh") and sent[0][2] == "c1"
    assert not any(p.endswith("/loi") for _, p in calls)
    assert not list((tmp_path / ".dichvuseo-dung-video").iterdir())  # dọn thư mục việc

    # Codex không ra video: báo lỗi kèm lý do trong loi.txt
    fake.write_text(f"#!{sys.executable}\nimport sys\nsys.stdin.read()\nopen('loi.txt','w').write('thiếu clip')\n")
    calls.clear()
    assert dung_video_z2.mot_luot(call, tai, gui, str(fake), lambda m: None) == 0
    assert ("POST", "/ai/video-dung/viec/7/loi") in calls
