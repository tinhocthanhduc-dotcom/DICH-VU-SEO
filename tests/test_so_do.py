"""Ảnh sơ đồ giữa bài (23/11/2026): image_gen từ chối vẽ "Sơ đồ nhà phố đánh dấu góc camera...", tốn 13.555 token.
Giờ chỗ [ẢNH] dạng sơ đồ / biểu đồ thì Codex viết SVG, app tự vẽ PNG; ảnh chụp bị từ chối thì tự chuyển sang vẽ sơ đồ."""
import io
from pathlib import Path

import pytest
from PIL import Image

from app import content, diagram, image_jobs, markdown
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem, ImageJob, MediaAsset
from scripts import ve_anh_z2
from tests.test_ve_anh_z2 import _fake_codex

SVG = (Path(__file__).parent / "so_do_mau.svg").read_text()
CHO = "Sơ đồ nhà phố đánh dấu góc camera ở cửa chính, sân sau và cầu thang"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def bai(db, owner):
    khach = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="NOI_BO"))
    item = content.create_item(db, owner, khach.id, "Lắp camera cho gia đình")
    item.channel = "WEB"
    item.body = f"## Chọn vị trí\n\nĐoạn mở bài đủ dài để làm phần tóm tắt nội dung cho máy vẽ ảnh.\n\n[ẢNH: {CHO}]\n\nHết."
    db.commit()
    return item


def test_nhan_ra_anh_so_do():
    assert diagram.is_diagram(CHO) and diagram.is_diagram("Biểu đồ so sánh giá mực")
    assert not diagram.is_diagram("Thợ đang nạp mực hộp mực Brother")


def test_ve_svg_ra_png_dung_co():
    png = diagram.render(SVG, 1200, 630)
    im = Image.open(io.BytesIO(png))
    assert im.size == (1200, 630) and im.format == "PNG"
    assert len(im.convert("RGB").getcolors(1_000_000)) > 20  # có hình, có chữ, không phải ảnh trơn


@pytest.mark.parametrize("bad", ["", "<svg", "<html/>", '<!DOCTYPE x [<!ENTITY a "b">]><svg/>', "<svg></svg>"])
def test_svg_hong_thi_bao_loi(bad):
    with pytest.raises(BusinessError):
        diagram.render(bad, 1200, 630)


def test_cho_so_do_khong_goi_image_gen_va_gui_ve_svg(db, bai):
    [job] = image_jobs.auto_slots(bai)
    db.commit()
    [task] = image_jobs.take_jobs(db)
    assert task["kieu"] == "svg" and "KHÔNG dùng công cụ tạo ảnh image_gen" in task["lenh"]
    assert diagram.FILE_NAME in task["lenh"] and CHO in task["lenh"]
    image_jobs.submit(db, job.id, "", SVG)
    db.expire_all()
    it = db.get(ContentItem, bai.id)
    [(aid, alt)] = markdown.image_refs(it.body)
    assert alt == CHO and db.get(MediaAsset, aid).client_id == it.client_id
    assert db.get(ImageJob, job.id) is None


def test_anh_chup_bi_tu_choi_thi_tu_chuyen_ve_so_do(db, bai):
    bai.body = bai.body.replace(CHO, "Camera gắn ở cửa chính nhà phố")
    db.commit()
    [job] = image_jobs.auto_slots(bai)
    db.commit()
    [task] = image_jobs.take_jobs(db)
    assert "kieu" not in task and image_jobs.STOP_ON_REFUSAL in task["lenh"]
    image_jobs.fail(db, job.id, "image_gen từ chối: không vẽ sơ đồ an ninh")
    db.expire_all()
    job = db.get(ImageJob, job.id)
    assert job.status == "QUEUED" and image_jobs.wants_svg(job)
    [task] = image_jobs.take_jobs(db)
    assert task["kieu"] == "svg"
    image_jobs.fail(db, job.id, "codex không viết ra sơ đồ (mã 1): x | tokens used | 13,555")
    db.expire_all()
    job = db.get(ImageJob, job.id)
    assert job.status == "FAILED" and "tokens" not in job.error and "13,555" not in job.error


def test_ve_lai_viec_loi(db, owner, bai):
    [job] = image_jobs.auto_slots(bai)
    job.status, job.error = "FAILED", "x"
    db.commit()
    image_jobs.retry(db, owner, job.id)
    db.expire_all()
    assert db.get(ImageJob, job.id).status == "QUEUED"
    with pytest.raises(BusinessError):
        image_jobs.retry(db, owner, job.id)


def test_loi_tu_choi_de_hieu():
    msg = image_jobs.friendly_error("codex không tạo ra ảnh (mã 0): `image_gen` refused the request | tokens used | 13,555")
    assert "từ chối" in msg and "13,555" not in msg


def test_may_z2_gui_svg(tmp_path, monkeypatch):
    monkeypatch.setattr(ve_anh_z2, "HOME", tmp_path)
    exe = _fake_codex(tmp_path, "cat > /dev/null; printf '%s' '<svg viewBox=\"0 0 10 10\"><rect width=\"10\" height=\"10\" fill=\"red\"/></svg>' > so-do.svg")
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 9, "lenh": "vẽ", "kieu": "svg"}] if method == "GET" else {"ok": True}

    assert ve_anh_z2.mot_luot(call, exe, lambda m: None) == 1
    assert calls[1][1] == "/ai/anh/viec/9/anh" and calls[1][2]["svg"].startswith("<svg")


def test_may_z2_doc_loi_txt_khong_thu_lai(tmp_path, monkeypatch):
    monkeypatch.setattr(ve_anh_z2, "HOME", tmp_path)
    exe = _fake_codex(tmp_path, "cat > /dev/null; echo 'image_gen từ chối: chính sách' > loi.txt; echo 'tokens used' >&2; echo '13,555' >&2")
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 4, "lenh": "vẽ"}] if method == "GET" else {"ok": True}

    assert ve_anh_z2.mot_luot(call, exe, lambda m: None) == 0
    assert calls[1][2]["ly_do"] == "image_gen từ chối: chính sách"
