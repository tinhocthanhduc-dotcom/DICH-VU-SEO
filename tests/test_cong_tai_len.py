"""Cổng tải lên trong mạng cửa hàng (cổng 8025): mã riêng, chỉ mạng nội bộ, chỉ trang tải ảnh/video (18/11/2026)."""
import io
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import lan_upload as lan
from app.models import AuditLog, MediaAsset
from app.upload_gate import app as gate_app
from tests.test_anh_trong_bai import khach, owner  # noqa: F401

LAN = ("192.168.1.20", 50000)


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (20, 120, 200)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _reset():
    lan.reset_fails()
    yield
    lan.reset_fails()


@pytest.fixture
def gate(engine):
    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=LAN) as c:
        yield c


def _enter(gate, code):
    r = gate.post("/vao", data={"code": code}, follow_redirects=False)
    assert r.status_code == 303, r.text
    page = gate.get("/").text
    return re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)


def test_chu_tao_ma_tren_trang_cai_dat_ma_chi_hien_mot_lan(browser, db, owner, khach):  # noqa: F811
    browser.login("tuan")
    page = "/cai-dat/cong-tai-len"
    r = browser.submit(page + "/tao", {"label": "Điện thoại thợ Hùng", "user_id": owner.id, "client_id": khach.id},
                       page=page)
    assert r.status_code == 200
    code = re.search(r"letter-spacing:\.1em\"><b>(\d{4} \d{4})</b>", r.text).group(1)
    row = db.query(lan.LanUploadCode).one()
    assert row.label == "Điện thoại thợ Hùng" and row.code_hash != code.replace(" ", "")
    assert code not in browser.get(page).text  # mở lại trang không thấy mã


def test_nhan_vien_khong_vao_duoc_trang_ma(browser, db, owner, make_user):  # noqa: F811
    make_user("hung", "editor")
    browser.login("hung")
    assert browser.get("/cai-dat/cong-tai-len").status_code == 403


def test_tai_anh_qua_cong_noi_bo(gate, db, owner, khach, monkeypatch):  # noqa: F811
    from app import field_media
    monkeypatch.setattr(field_media, "CHUNK", 4000)
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, khach.id)
    assert "Nhập mã tải lên" in gate.get("/").text
    csrf = _enter(gate, lan.pretty(code))
    data, uid = _jpeg(), uuid.uuid4().hex
    total = -(-len(data) // 4000)
    assert total > 1
    for i in range(total):
        r = gate.post("/phan", data={"csrf": csrf, "upload_id": uid, "index": i, "total": total, "size": len(data),
                                     "name": "IMG_1.JPG", "mime": "image/jpeg", "title": "Cửa hàng",
                                     "tags": "Cửa hàng, Bình Tân"},
                      files={"chunk": ("phan", data[i * 4000:(i + 1) * 4000])})
        assert r.status_code == 200, r.text
    j = r.json()
    assert j["done"] and j["kind"] == "GOC"
    a = db.get(MediaAsset, j["asset_id"])
    assert a.client_id == khach.id and a.created_by == owner.full_name and a.tags == ["Cửa hàng", "Bình Tân"]


def test_cong_chi_co_trang_tai_len(gate, db, owner, khach):  # noqa: F811
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, khach.id)
    _enter(gate, code)
    for path in ("/dieu-hanh", "/thu-vien", "/khach-hang", "/tai-khoan", "/dang-nhap", "/media/1", "/docs"):
        assert gate.get(path).status_code == 404, path
    # Cookie của cổng không phải phiên đăng nhập app.
    assert "seo_session" not in gate.cookies


def test_chan_may_ngoai_mang_noi_bo_va_qua_cloudflare(engine):
    with TestClient(gate_app, client=("113.161.5.9", 4000)) as outside:
        assert outside.get("/").status_code == 403
        assert outside.post("/vao", data={"code": "12345678"}).status_code == 403
    with TestClient(gate_app, client=LAN) as c:
        assert c.get("/", headers={"CF-Connecting-IP": "113.161.5.9"}).status_code == 403
        assert c.get("/", headers={"X-Forwarded-For": "192.168.1.5"}).status_code == 403
        assert c.get("/health").status_code == 200


def test_sai_ma_nhieu_lan_bi_khoa(gate, db, owner, khach):  # noqa: F811
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, khach.id)
    for _ in range(lan.FAIL_PER_IP):
        assert gate.post("/vao", data={"code": "00000000" if code != "00000000" else "11111111"}).status_code == 400
    r = gate.post("/vao", data={"code": code})
    assert r.status_code == 429 and "15 phút" in r.text


def test_thu_hoi_ma_day_dien_thoai_ra_ngay(gate, db, owner, khach):  # noqa: F811
    row, code = lan.create_code(db, owner, "Máy thợ", owner.id, khach.id)
    csrf = _enter(gate, code)
    lan.revoke_code(db, owner, row.id)
    assert "Nhập mã tải lên" in gate.get("/").text
    r = gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1, "size": 3,
                                 "name": "a.jpg"}, files={"chunk": ("phan", b"abc")})
    assert r.status_code == 401
    assert gate.post("/vao", data={"code": code}).status_code == 400
    assert db.query(AuditLog).filter(AuditLog.action == "lan_upload.code_revoke").count() == 1


def test_phan_can_ma_chong_gia_mao(gate, db, owner, khach):  # noqa: F811
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, khach.id)
    _enter(gate, code)
    r = gate.post("/phan", data={"csrf": "sai", "upload_id": uuid.uuid4().hex, "index": 0, "total": 1, "size": 3,
                                 "name": "a.jpg"}, files={"chunk": ("phan", b"abc")})
    assert r.status_code == 403


def test_nguoi_dung_ten_phai_duoc_giao_khach(db, owner, khach, make_user):  # noqa: F811
    hung = make_user("hung", "editor")
    from app.errors import BusinessError
    with pytest.raises(BusinessError):
        lan.create_code(db, owner, "Máy Hùng", hung.id, khach.id)


def test_ip_noi_bo():
    assert lan.ip_allowed("192.168.0.5") and lan.ip_allowed("10.1.2.3") and lan.ip_allowed("172.20.0.1")
    assert lan.ip_allowed("::ffff:192.168.1.9")
    assert not lan.ip_allowed("8.8.8.8") and not lan.ip_allowed("172.32.0.1") and not lan.ip_allowed("testclient")
