"""Thư viện ảnh, video chụp thật: tải từng phần từ điện thoại, gắn thẻ, video nén trên Z2 (18/11/2026)."""
import io
import os
import shutil
import subprocess
import uuid

import pytest
from PIL import Image

from app import field_media
from app.images import path_of
from app.models import MediaAsset
from tests.test_anh_trong_bai import khach, owner  # noqa: F401

PAGE = "/thu-vien/tai-nhanh"


def _jpeg(w=800, h=600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


def _send(browser, client_id, data: bytes, name: str, mime: str, chunk: int, csrf: str, **extra):
    """Gửi cả file theo từng phần như trang tải nhanh; trả JSON của phần cuối."""
    uid = uuid.uuid4().hex
    total = max(1, -(-len(data) // chunk))
    out = None
    for i in range(total):
        r = browser.post("/thu-vien/tai-nhanh/phan", data={
            "csrf": csrf, "client_id": client_id, "upload_id": uid, "index": i, "total": total, "size": len(data),
            "name": name, "mime": mime, **extra}, files={"chunk": ("phan", data[i * chunk:(i + 1) * chunk])})
        out = r
        assert r.status_code == 200, r.text
    return out.json()


def test_trang_tai_nhanh_co_the_va_nut(browser, db, owner, khach):  # noqa: F811
    browser.login("tuan")
    text = browser.get(f"{PAGE}?khach={khach.id}").text
    assert 'id="up-files"' in text and 'data-endpoint="/thu-vien/tai-nhanh/phan"' in text and 'accept="image/*,video/*' in text
    assert "Bình Tân" in text and "Thợ đang làm" in text and "Nạp mực" in text
    lib = browser.get(f"/thu-vien?khach={khach.id}&loai=GOC").text
    assert f"/thu-vien/tai-nhanh?khach={khach.id}" in lib


def test_anh_tai_tung_phan_vao_tu_lieu_goc_co_the(browser, db, owner, khach, monkeypatch):  # noqa: F811
    monkeypatch.setattr(field_media, "CHUNK", 4000)
    browser.login("tuan")
    csrf = browser.csrf(f"{PAGE}?khach={khach.id}")
    data = _jpeg()
    assert len(data) > 4000  # nhiều phần
    j = _send(browser, khach.id, data, "IMG_0001.JPG", "image/jpeg", 4000, csrf, title="Thợ sửa máy",
              description="Thợ thay trục từ HP 107a", tags="Thợ đang làm, Bình Tân, HP 107a")
    assert j["done"] and j["kind"] == "GOC"
    a = db.get(MediaAsset, j["asset_id"])
    assert a.status == "READY" and a.headline == "Thợ sửa máy" and a.description == "Thợ thay trục từ HP 107a"
    assert a.tags == ["Thợ đang làm", "Bình Tân", "HP 107a"] and a.nbytes > 0
    assert path_of(a.file).exists()
    assert not any((path_of("_tam")).iterdir())  # dọn file tạm


def test_gui_lai_phan_da_nhan_va_loi_ro_rang(browser, db, owner, khach, monkeypatch):  # noqa: F811
    monkeypatch.setattr(field_media, "CHUNK", 4000)
    browser.login("tuan")
    csrf = browser.csrf(f"{PAGE}?khach={khach.id}")
    data, uid = _jpeg(), uuid.uuid4().hex
    total = -(-len(data) // 4000)

    def post(i, **kw):
        return browser.post("/thu-vien/tai-nhanh/phan", data={
            "csrf": csrf, "client_id": khach.id, "upload_id": uid, "index": i, "total": total, "size": len(data),
            "name": "a.jpg", "mime": "image/jpeg", **kw}, files={"chunk": ("phan", data[i * 4000:(i + 1) * 4000])})

    assert post(0).json() == {"done": False, "next": 1}
    assert post(0).json() == {"done": False, "next": 1}  # 4G chập chờn gửi lại: bỏ qua
    r = post(2) if total > 2 else None
    if r is not None:
        assert r.status_code == 400 and "Thiếu một phần" in r.json()["loi"]
    for i in range(1, total):
        j = post(i).json()
    assert j["done"]

    bad = browser.post("/thu-vien/tai-nhanh/phan", data={
        "csrf": csrf, "client_id": khach.id, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1, "size": 10,
        "name": "ghi-chu.txt", "mime": "text/plain"}, files={"chunk": ("phan", b"0123456789")})
    assert bad.status_code == 400 and "không phải ảnh hay video" in bad.json()["loi"]
    big = browser.post("/thu-vien/tai-nhanh/phan", data={
        "csrf": csrf, "client_id": khach.id, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1,
        "size": field_media.VIDEO_MAX + 1, "name": "dai.mov", "mime": "video/quicktime"},
        files={"chunk": ("phan", b"x")})
    assert big.status_code == 400 and "quá lớn" in big.json()["loi"]
    nocsrf = browser.post("/thu-vien/tai-nhanh/phan", data={"client_id": khach.id},
                          files={"chunk": ("phan", b"x")})
    assert nocsrf.status_code == 403


def test_anh_heic_iphone(browser, db, owner, khach):  # noqa: F811
    pillow_heif = pytest.importorskip("pillow_heif")
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (10, 120, 200)).save(buf, "HEIF")
    assert pillow_heif
    browser.login("tuan")
    csrf = browser.csrf(f"{PAGE}?khach={khach.id}")
    j = _send(browser, khach.id, buf.getvalue(), "IMG_0002.HEIC", "", field_media.CHUNK, csrf)
    a = db.get(MediaAsset, j["asset_id"])
    assert a.kind == "GOC" and a.file.endswith(".jpg") and Image.open(path_of(a.file)).size == (640, 480)


def _clip(path, seconds=2, size="640x360"):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=15",
                    "-f", "lavfi", "-i", f"sine=duration={seconds}", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(path)], check=True)


@pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")
def test_video_nen_tren_z2_co_anh_bia(browser, db, owner, khach, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("SEO_VIDEO_INLINE", "1")
    src = tmp_path / "quay.mov"
    _clip(src, size="360x640")  # quay dọc
    browser.login("tuan")
    csrf = browser.csrf(f"{PAGE}?khach={khach.id}")
    j = _send(browser, khach.id, src.read_bytes(), "quay.MOV", "video/quicktime", field_media.CHUNK, csrf,
              title="Giao máy in Tân Phú", tags="Giao hàng, lắp đặt, Tân Phú")
    assert j["done"] and j["kind"] == "VID"
    db.expire_all()
    a = db.get(MediaAsset, j["asset_id"])
    assert a.status == "READY" and a.proc == "" and a.duration == 2 and a.file.endswith(".mp4")
    assert path_of(a.file).exists() and path_of(field_media.poster_of(a.file)).exists()
    assert not list(path_of(a.file).parent.glob("*.goc.*"))  # bỏ file gốc sau khi nén

    page = browser.get(f"/thu-vien?khach={khach.id}&loai=VID").text
    assert f'href="/media/{a.id}"' in page and "lib-play" in page and "0:02" in page
    assert f"/sua-anh/{a.id}" not in page
    v = browser.get(f"/media/{a.id}")
    assert v.status_code == 200 and v.headers["content-type"] == "video/mp4"
    part = browser.get(f"/media/{a.id}", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100  # tua video trên điện thoại
    assert browser.get(f"/media/{a.id}/nho").headers["content-type"] == "image/jpeg"
    d = browser.get(f"/media/{a.id}/tai")
    assert d.status_code == 200 and ".mp4" in d.headers["content-disposition"]
    assert browser.get(f"/sua-anh/{a.id}").status_code == 400

    # Xóa hẳn: xóa cả video, ảnh bìa
    f, aid = a.file, a.id
    r = browser.submit("/thu-vien/hang-loat", {"client_id": khach.id, "loai": "VID", "action": "XOA",
                                               "ids": [str(aid)]}, page=f"/thu-vien?khach={khach.id}&loai=VID")
    assert r.status_code == 303
    db.expire_all()
    assert db.get(MediaAsset, aid) is None and not path_of(f).exists()
    assert not path_of(field_media.poster_of(f)).exists()


@pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")
def test_video_hong_bao_loi_va_xoa_duoc(browser, db, owner, khach, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SEO_VIDEO_INLINE", "1")
    browser.login("tuan")
    csrf = browser.csrf(f"{PAGE}?khach={khach.id}")
    # Byte cố định, không dùng os.urandom: khoảng 0,3% chuỗi ngẫu nhiên bị ffprobe nhận nhầm là phụ đề -> báo "không có hình".
    j = _send(browser, khach.id, b"\x00" * 5000, "hong.mp4", "video/mp4", field_media.CHUNK, csrf)
    db.expire_all()
    a = db.get(MediaAsset, j["asset_id"])
    aid = a.id
    assert a.proc == "LOI" and a.status == "DRAFT" and "video" in a.proc_note
    page = browser.get(f"/thu-vien?khach={khach.id}&loai=VID").text
    assert "Nén lỗi" in page
    r = browser.submit("/thu-vien/hang-loat", {"client_id": khach.id, "loai": "VID", "action": "NGUNG",
                                               "ids": [str(aid)]}, page=f"/thu-vien?khach={khach.id}&loai=VID")
    db.expire_all()
    assert db.get(MediaAsset, aid).status == "DRAFT"  # không thành Sẵn dùng/Ngừng dùng
    browser.submit("/thu-vien/hang-loat", {"client_id": khach.id, "loai": "VID", "action": "XOA",
                                           "ids": [str(aid)]}, page=f"/thu-vien?khach={khach.id}&loai=VID")
    db.expire_all()
    assert db.get(MediaAsset, aid) is None
    assert r.status_code == 303


def test_nen_lai_video_bi_bo_do(db, owner, khach, monkeypatch):  # noqa: F811
    """Máy khởi động lại giữa lúc nén: video "đang nén" quá 40 phút được nén lại, video chờ được nén theo thứ tự."""
    from datetime import datetime, timedelta, timezone
    calls = []
    monkeypatch.setattr(field_media, "process", lambda s, aid: calls.append(aid))
    old = MediaAsset(client_id=khach.id, kind="VID", file="kh/video/a.mp4", status="DRAFT", proc="NEN",
                     proc_at=datetime.now(timezone.utc) - timedelta(hours=1))
    fresh = MediaAsset(client_id=khach.id, kind="VID", file="kh/video/b.mp4", status="DRAFT", proc="NEN",
                       proc_at=datetime.now(timezone.utc))
    wait = MediaAsset(client_id=khach.id, kind="VID", file="kh/video/c.mp4", status="DRAFT", proc="CHO")
    db.add_all([old, fresh, wait])
    db.commit()
    assert field_media.has_pending(db)
    field_media.run_pending()
    assert calls == [old.id, wait.id]


def test_kind_of():
    assert field_media.kind_of("IMG_1.HEIC") == "ANH" and field_media.kind_of("a.mov") == "VID"
    assert field_media.kind_of("blob", "video/mp4") == "VID"
    with pytest.raises(Exception):
        field_media.kind_of("a.pdf", "application/pdf")
    assert shutil.which("ffmpeg") is None or field_media.ffmpeg_ok()
