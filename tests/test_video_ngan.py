"""Video ngắn Reels/TikTok/Shorts dựng từ clip quay thật (11/12/2026)."""
import json
import subprocess

import pytest
from PIL import Image

from app import field_media, short_video as sv
from app.clients import assign_member
from app.errors import BusinessError
from app.images import path_of
from app.models import MediaAsset, ShortVideo
from app.web.nav import section
from tests.test_anh_trong_bai import khach, owner  # noqa: F401

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


def _answer(n=2, **over):
    data = {"tieu_de": "Máy in kẹt giấy hoài?", "chu": [f"Cảnh {i + 1}: thợ kiểm tra máy" for i in range(n)],
            "ket": "Nhắn Zalo để được tư vấn", "caption": "Máy in kẹt giấy mỗi ngày? Thợ Thành Đức tới tận nơi.",
            "hashtag": ["#mayin", "suamayin", "#BinhTan"]}
    data.update(over)
    return json.dumps(data, ensure_ascii=False)


@pytest.fixture(autouse=True)
def noi_bo(request, monkeypatch):
    monkeypatch.setenv("SEO_VIDEO_INLINE", "1")
    if "khach" in request.fixturenames:
        c, db = request.getfixturevalue("khach"), request.getfixturevalue("db")
        c.package, c.phone, c.website = "NOI_BO", "0900 000 000", "https://tiema.vn"
        db.commit()


def _clip(db, client, tmp_path, name, size="640x360", seconds=4, audio=True):
    """Một video chụp thật đã nén xong trong Thư viện."""
    rel = f"kh{client.id}/video/{name}.mp4"
    out = path_of(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=15"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=duration={seconds}", "-shortest", "-c:a", "aac"]
    subprocess.run([*cmd, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(out), "-frames:v", "1", str(path_of(field_media.poster_of(rel)))],
                   check=True)
    a = MediaAsset(client_id=client.id, kind="VID", file=rel, headline=f"Thợ sửa máy in {name}",
                   description="Thợ đang tháo hộp mực máy in HP", tags=["Thợ đang làm"], status="READY",
                   duration=seconds, nbytes=out.stat().st_size, proc="")
    db.add(a)
    db.commit()
    return a


def _probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                       capture_output=True, text=True, check=True)
    info = json.loads(r.stdout)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    return v["width"], v["height"], float(info["format"]["duration"]), any(
        s["codec_type"] == "audio" for s in info["streams"])


def _make(browser, db, khach, tmp_path, brief=""):  # noqa: F811
    a1 = _clip(db, khach, tmp_path, "ngang")
    a2 = _clip(db, khach, tmp_path, "doc", size="360x640", audio=False)
    browser.login("tuan")
    page = browser.get(f"/video-ngan?khach={khach.id}")
    assert page.status_code == 200 and f'value="{a1.id}"' in page.text and "Cách quay clip" in page.text
    r = browser.submit("/video-ngan/tao", {"client_id": khach.id, "ids": [str(a1.id), str(a2.id)],
                                           "order": f"{a2.id},{a1.id}", "title": "Sửa máy in", "brief": brief},
                       page=f"/video-ngan?khach={khach.id}")
    assert r.status_code == 303, r.text
    v = db.query(ShortVideo).one()
    assert [c["asset"] for c in v.clips] == [a2.id, a1.id]  # đúng thứ tự bấm chọn
    assert v.ai == "CHO" and v.cta == "Gọi / Zalo để được tư vấn"
    return v


def _ai(browser, v, answer):
    jobs = browser.get("/ai/video-ngan/viec?may=codex", headers=KEY).json()
    assert [j["id"] for j in jobs] == [v.id] and jobs[0]["loai"] == "VIDEO_NGAN" and jobs[0]["anh_base64"]
    r = browser.post(f"/ai/video-ngan/viec/{v.id}/tra-loi", json={"tra_loi": answer},
                     headers={**KEY, "X-Claim": jobs[0]["claim"]})
    assert r.status_code == 200, r.text
    return jobs[0], r.json()


def test_tron_luong_ai_dung_duyet_tai_dang(browser, db, owner, khach, tmp_path):  # noqa: F811
    v = _make(browser, db, khach, tmp_path)
    job, res = _ai(browser, v, _answer())
    assert "KHÔNG ghi giá" in job["lenh"] and "Clip 2" in job["lenh"] and res["ok"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.ai == "XONG" and v.hook == "Máy in kẹt giấy hoài?" and v.clips[0]["text"].startswith("Cảnh 1")
    assert v.hashtags == "#mayin #suamayin #BinhTan" and v.cta == "Nhắn Zalo để được tư vấn"
    # máy soạn xong tự dựng: video dọc 1080×1920, đủ thời lượng + khung cuối, có tiếng
    assert v.render == "" and v.file and not v.dirty and v.status == "CHO_DUYET", v.render_note
    w, h, dur, audio = _probe(path_of(v.file))
    assert (w, h) == (1080, 1920) and abs(dur - sv.total_seconds(v)) < 0.6 and audio
    assert browser.get(f"/video-ngan/{v.id}/xem").headers["content-type"] == "video/mp4"
    assert browser.get(f"/video-ngan/{v.id}/bia").status_code == 200
    assert browser.get(f"/video-ngan/{v.id}/tai").status_code == 403  # chưa duyệt chưa tải

    page = f"/video-ngan/{v.id}"
    assert "Duyệt video + caption" in browser.get(page).text
    assert browser.submit(f"{page}/duyet", {}, page=page).status_code == 303
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "DA_DUYET"
    d = browser.get(f"{page}/tai")
    assert d.status_code == 200 and "video-ngan" in d.headers["content-disposition"]
    assert "Chép caption + hashtag" in browser.get(page).text

    r = browser.submit(f"{page}/da-dang", {"kenh": "TIKTOK", "url": "https://www.tiktok.com/@td/video/1",
                                           "views": "1.250"}, page=page)
    assert r.status_code == 303
    browser.submit(f"{page}/luot-xem", {"i": "0", "views": "3400"}, page=page)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DANG" and sv.views_total(v) == 3400
    assert "3.400" in browser.get(f"/video-ngan?khach={khach.id}").text
    assert browser.submit(f"{page}/luu", {"hook": "Khác"}, page=page).status_code == 400  # đã đăng thì khóa


def test_sua_sau_duyet_phai_dung_lai_va_duyet_lai(browser, db, owner, khach, tmp_path):  # noqa: F811
    v = _make(browser, db, khach, tmp_path)
    _ai(browser, v, _answer())
    page = f"/video-ngan/{v.id}"
    browser.submit(f"{page}/duyet", {}, page=page)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    old_file = v.file
    # chỉ sửa caption: không cần dựng lại, nhưng phải duyệt lại
    r = browser.submit(f"{page}/luu", {"version": v.version, "caption": "Caption mới", "has_sound": "1",
                                       "keep_sound": "1", "music": ""}, page=page)
    assert r.status_code == 303
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "CHO_DUYET" and not v.dirty and v.approved_by == ""
    # sửa chữ trên hình + đoạn cắt + thứ tự: dựng lại
    r = browser.submit(f"{page}/luu", {"version": v.version, "text_0": "Chữ mới", "len_0": "2", "thu_tu_0": "5",
                                       "has_sound": "1", "dung": "1"}, page=page)
    assert r.status_code == 303
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.clips[-1]["text"] == "Chữ mới" and v.clips[-1]["len"] == 2 and v.file != old_file
    assert v.status == "CHO_DUYET" and not v.dirty and not v.keep_sound
    assert not path_of(old_file).exists()
    # trang cũ (version cũ) lưu đè: báo xung đột
    r = browser.submit(f"{page}/luu", {"version": "1", "hook": "x"}, page=page)
    assert r.status_code == 400 and "vừa được người khác" in r.text


def test_khong_tu_doan_gia(browser, db, owner, khach, make_user, tmp_path):  # noqa: F811
    v = _make(browser, db, khach, tmp_path)
    _, res = _ai(browser, v, _answer(caption="Nạp mực chỉ 120k, gọi ngay!"))
    assert not res["ok"] and "giá" in res["ly_do"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.ai == "CHO" and v.ai_tries == 1 and not v.caption

    # Ý chính có giá thì máy được ghi đúng giá đó, nhưng chỉ Chủ duyệt
    v.brief = "Nạp mực 2900 giá 120k"
    db.commit()
    _, res = _ai(browser, v, _answer(caption="Nạp mực 2900 chỉ 120k, thợ tới trong ngày."))
    assert res["ok"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert sv.has_price(v) and v.status == "CHO_DUYET"
    approver = make_user("duyet", "approver")
    assign_member(db, owner, khach.id, approver.id, True)
    with pytest.raises(BusinessError) as e:
        sv.approve(db, approver, v.id)
    assert e.value.status == 403 and "Chủ duyệt" in e.value.message
    assert sv.approve(db, owner, v.id).status == "DA_DUYET"


def test_nhan_vien_khong_duyet_duoc(browser, db, owner, khach, make_user, tmp_path):  # noqa: F811
    v = _make(browser, db, khach, tmp_path)
    _ai(browser, v, _answer())
    db.expire_all()
    editor = make_user("nhanvien", "editor")
    assign_member(db, owner, khach.id, editor.id, True)
    with pytest.raises(BusinessError) as e:
        sv.approve(db, editor, v.id)
    assert e.value.status == 403 and "Nhân viên" in e.value.message
    approver = make_user("duyet", "approver")
    assign_member(db, owner, khach.id, approver.id, True)
    assert sv.approve(db, approver, v.id).status == "DA_DUYET"  # không có giá: Người duyệt duyệt được
    v = sv.mark_posted(db, editor, v.id, "REELS", "https://www.facebook.com/reel/123")  # Nhân viên ghi đã đăng
    assert v.status == "DA_DANG"


def test_chu_tren_hinh_va_khung_cuoi(db, owner, khach, tmp_path):  # noqa: F811
    png = sv.overlay_png(khach, "Thợ thay trục từ máy in Brother tại văn phòng khách ở Bình Tân, xong trong ngày",
                         "Máy in kẹt giấy hoài?", tmp_path / "a.png")
    im = Image.open(png)
    assert im.size == (1080, 1920) and im.mode == "RGBA"
    assert im.getpixel((540, 1900))[3] == 0  # vùng nút TikTok ở đáy để trống
    assert im.getpixel((540, 1400))[3] > 0   # có chữ ở phần dưới
    end = Image.open(sv.end_card_png(khach, "Nhắn Zalo 0900 000 000", tmp_path / "b.png"))
    assert end.size == (1080, 1920)
    got = sv.parse(_answer(n=3, chu=["a", "b"]), 3)
    assert got["lines"] == ["a", "b", ""]
    with pytest.raises(Exception):
        sv.parse('{"tieu_de": ""}', 1)
    assert sv.PRICE.search("giá 1.200.000đ") and sv.PRICE.search("120k") and not sv.PRICE.search("HP 107a")
    assert section("/video-ngan") == "anh" and section("/video-ngan/3") == "anh"


def test_nhac_nen(browser, db, owner, khach, tmp_path):  # noqa: F811
    mp3 = tmp_path / "Nhạc Vui.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(mp3)],
                   check=True)
    v = _make(browser, db, khach, tmp_path)
    r = browser.post("/video-ngan/nhac", data={"csrf": browser.csrf(f"/video-ngan?khach={khach.id}"),
                                               "client_id": khach.id},
                     files={"file": ("Nhạc Vui.mp3", mp3.read_bytes(), "audio/mpeg")}, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert sv.music_files() == ["nhac-vui.mp3"]
    bad = browser.post("/video-ngan/nhac", data={"csrf": browser.csrf(f"/video-ngan?khach={khach.id}"),
                                                 "client_id": khach.id},
                       files={"file": ("x.mp3", b"khong phai nhac", "audio/mpeg")}, follow_redirects=False)
    assert "loi=" in bad.headers["location"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    page = f"/video-ngan/{v.id}"
    r = browser.submit(f"{page}/luu", {"version": v.version, "music": "nhac-vui.mp3", "has_sound": "1",
                                       "keep_sound": "1", "hook": "Nhạc", "caption": "Có nhạc", "dung": "1"},
                       page=page)
    assert r.status_code == 303
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.file and v.render == "", v.render_note
    w, h, dur, audio = _probe(path_of(v.file))
    assert audio and abs(dur - sv.total_seconds(v)) < 0.6


def test_chon_clip_sai(browser, db, owner, khach, tmp_path):  # noqa: F811
    browser.login("tuan")
    r = browser.submit("/video-ngan/tao", {"client_id": khach.id}, page=f"/video-ngan?khach={khach.id}")
    assert r.status_code == 400 and "Chọn ít nhất 1 clip" in r.text
    a = _clip(db, khach, tmp_path, "dai", seconds=4)
    ids = [str(a.id)] * 1
    long = [_clip(db, khach, tmp_path, f"c{i}", seconds=4) for i in range(6)]
    r = browser.submit("/video-ngan/tao", {"client_id": khach.id, "ids": ids + [str(x.id) for x in long]},
                       page=f"/video-ngan?khach={khach.id}")
    assert r.status_code == 400 and "Tối đa 6 clip" in r.text
