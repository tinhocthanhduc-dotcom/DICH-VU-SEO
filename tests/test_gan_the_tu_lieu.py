"""Thư viện ảnh/video chụp thật Đợt 2: máy AI gắn thẻ, Đội AI ưu tiên ảnh thật, gợi ý nên chụp gì (18/11/2026)."""
import base64
import io
import json
import uuid

import pytest
from PIL import Image

from app import content, field_media, inline_images, media_tagging
from app.models import MediaAsset
from tests.test_anh_trong_bai import _asset, khach, owner  # noqa: F401

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ANSWER = json.dumps({"mo_ta": "Thợ đang thay trục từ máy in HP LaserJet 107a trên bàn sửa",
                     "the": ["HP", "LaserJet 107a", "trục từ", "Thợ đang làm"], "canh": "Thợ đang làm",
                     "dich_vu": ["Sửa máy in", "Bay lung tung"], "khu_vuc": "Bình Tân", "khong_dang": ""},
                    ensure_ascii=False)


@pytest.fixture(autouse=True)
def noi_bo(request):
    """Thành Đức là khách nội bộ: được dùng máy gói đăng nhập trên Z2."""
    if "khach" in request.fixturenames:
        c, db = request.getfixturevalue("khach"), request.getfixturevalue("db")
        c.package = "NOI_BO"
        db.commit()


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 700), (30, 140, 60)).save(buf, "JPEG")
    return buf.getvalue()


def _upload(browser, client_id, **extra):
    data = _jpeg()
    csrf = browser.csrf(f"/thu-vien/tai-nhanh?khach={client_id}")
    r = browser.post("/thu-vien/tai-nhanh/phan", data={
        "csrf": csrf, "client_id": client_id, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1,
        "size": len(data), "name": "IMG_1.JPG", "mime": "image/jpeg", **extra}, files={"chunk": ("phan", data)})
    assert r.status_code == 200, r.text
    return r.json()["asset_id"]


def test_may_gan_the_anh_moi_tai_len(browser, db, owner, khach):  # noqa: F811
    browser.login("tuan")
    aid = _upload(browser, khach.id, title="Sửa máy cho khách", tags="Bình Tân")
    assert db.get(MediaAsset, aid).ai_tag == "CHO"

    jobs = browser.get("/ai/tu-lieu/viec?may=codex", headers=KEY).json()
    assert [j["id"] for j in jobs] == [aid] and jobs[0]["loai"] == "GAN_THE" and jobs[0]["claim"]
    assert Image.open(io.BytesIO(base64.b64decode(jobs[0]["anh_base64"]))).size[0] <= media_tagging.AI_SIDE
    assert "Người chụp ghi: Sửa máy cho khách" in jobs[0]["lenh"] and "Bình Tân" in jobs[0]["lenh"]
    assert browser.get("/ai/tu-lieu/viec?may=codex", headers=KEY).json() == []  # đang làm thì không giao lại

    r = browser.post(f"/ai/tu-lieu/viec/{aid}/tra-loi", json={"tra_loi": ANSWER},
                     headers={**KEY, "X-Claim": jobs[0]["claim"]})
    assert r.status_code == 200, r.text
    db.expire_all()
    a = db.get(MediaAsset, aid)
    assert a.ai_tag == "XONG"
    assert a.description == "Thợ đang thay trục từ máy in HP LaserJet 107a trên bàn sửa"  # mô tả chung -> AI viết
    assert a.tags[0] == "Bình Tân"  # thẻ người chọn giữ, đứng đầu
    assert {"Thợ đang làm", "Sửa máy in", "HP", "LaserJet 107a"} <= set(a.tags)
    assert "Bay lung tung" not in a.tags and a.tags.count("Bình Tân") == 1
    page = browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").text
    assert "AI đã gắn thẻ" in page


def test_giu_mo_ta_nguoi_chup_va_the_khong_dang(db, owner, khach):  # noqa: F811
    a = _asset(db, khach, "Hộp mực 85A mới về kho")
    a.ai_tag, a.headline = "CHO", "Nhập hàng"  # mô tả riêng từng file khác mô tả chung
    db.commit()
    jobs = media_tagging.take(db, "codex")
    assert [j["id"] for j in jobs] == [a.id]
    bad = json.dumps({"mo_ta": "Hóa đơn bán hàng có tên và số điện thoại khách", "the": ["hóa đơn"], "canh": "",
                      "dich_vu": [], "khu_vuc": "Quận 1", "khong_dang": "lộ thông tin khách"}, ensure_ascii=False)
    media_tagging.submit(db, a.id, bad)
    db.expire_all()
    a = db.get(MediaAsset, a.id)
    assert a.description == "Hộp mực 85A mới về kho"  # người chụp đã ghi riêng: giữ
    assert "Không đăng: lộ thông tin khách" in a.tags and "Quận 1" in a.tags
    assert not media_tagging.postable(a)
    assert inline_images.match_slot("Hộp mực 85A mới về kho hàng", [a]) is None  # không tự chèn ảnh "Không đăng"


def test_tra_loi_hong_thu_lai_roi_thoi(db, owner, khach):  # noqa: F811
    a = _asset(db, khach, "Máy in")
    a.ai_tag = "CHO"
    db.commit()
    for i in range(media_tagging.MAX_TRIES):
        assert media_tagging.take(db, "codex"), i
        out = media_tagging.submit(db, a.id, "không biết")
        assert out["ok"] is False
    db.expire_all()
    a = db.get(MediaAsset, a.id)
    assert a.ai_tag == "LOI" and a.ai_tag_tries == media_tagging.MAX_TRIES
    assert media_tagging.take(db, "codex") == []
    assert media_tagging.take(db, "claude") == []  # khách dùng máy Codex: máy Claude không nhận
    with pytest.raises(Exception):
        media_tagging.take(db, "abc")


def test_doi_ai_uu_tien_anh_that(db, owner, khach):  # noqa: F811
    made = _asset(db, khach, "Thợ thay trục từ máy in Brother tại văn phòng", kind="ANH")
    real = _asset(db, khach, "Thợ thay trục từ máy in Brother tại văn phòng")
    assert inline_images.is_real_photo(real) and not inline_images.is_real_photo(made)
    assert inline_images.match_slot("thợ thay trục từ máy in Brother", [made, real]).id == real.id
    assert inline_images.match_slot("thợ thay trục từ máy in Brother", [real, made]).id == real.id


def test_goi_y_nen_chup(browser, db, owner, khach):  # noqa: F811
    item = content.create_item(db, owner, khach.id, "Sửa máy in Bình Tân", "WEB")
    item.body = "Mở đầu\n\n[ẢNH: thợ sửa máy in tại văn phòng khách Bình Tân]\n\nĐoạn hai\n\n[ẢNH: hộp mực 12A]\n"
    db.commit()
    shots = field_media.shot_list(db, khach.id)
    assert [s["about"] for s in shots] == ["thợ sửa máy in tại văn phòng khách Bình Tân", "hộp mực 12A"]
    browser.login("tuan")
    page = browser.get(f"/thu-vien/tai-nhanh?khach={khach.id}").text
    assert "Gợi ý nên chụp" in page and "hộp mực 12A" in page


@pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")
def test_video_gui_may_3_khung_hinh(db, owner, khach, tmp_path):  # noqa: F811
    import subprocess
    from app.images import path_of
    rel = f"kh{khach.id}/video/thu.mp4"
    p = path_of(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=10",
                    "-c:v", "libx264", str(p)], check=True)
    a = MediaAsset(client_id=khach.id, kind="VID", file=rel, status="READY", ai_tag="CHO", description="Video chụp thật")
    db.add(a)
    db.commit()
    jobs = media_tagging.take(db, "codex")
    im = Image.open(io.BytesIO(base64.b64decode(jobs[0]["anh_base64"])))
    assert im.width > im.height * 3  # 3 khung hình ghép ngang
    assert "3 khung hình" in jobs[0]["lenh"]


def test_script_z2_viec_gan_the(monkeypatch, tmp_path):
    from scripts import may_ai as w
    calls = []

    def fake_call(method, path, body=None):
        calls.append((method, path))
        if method == "GET" and path.startswith("/ai/tu-lieu"):
            return [{"id": 5, "loai": "GAN_THE", "ten": "a", "lenh": "xem", "ten_file": "tu-lieu-5.jpg",
                     "anh_base64": base64.b64encode(_jpeg()).decode()}]
        return {}
    monkeypatch.setattr(w, "call", fake_call)
    monkeypatch.setattr(w, "hoi_claude", lambda lenh, thu_muc, anh=None: ANSWER)
    monkeypatch.setattr(w, "HOME", tmp_path)
    assert w.viec_gan_the("claude") == 1
    assert ("POST", "/ai/tu-lieu/viec/5/tra-loi") in [(m, p) for m, p in calls]


def test_dung_luong_z2_va_sao_luu_bo_tu_lieu(browser, db, owner, khach):  # noqa: F811
    from pathlib import Path
    browser.login("tuan")
    _upload(browser, khach.id)
    page = browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").text
    assert "Ổ Z2 còn trống" in page and "không sao lưu lên Drive" in page
    d = field_media.disk(db, khach.id)
    assert d["photo"] > 0 and d["video"] == 0 and d["total"] >= d["free"] > 0
    assert "Ổ Z2" not in browser.get(f"/thu-vien?khach={khach.id}&loai=ANH").text
    script = (Path(__file__).parent.parent / "scripts" / "sao-luu.sh").read_text()
    assert "--exclude='media/kh*/goc'" in script and "--exclude='media/kh*/video'" in script
