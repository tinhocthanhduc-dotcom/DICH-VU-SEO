"""Sản phẩm từ ảnh (25/11/2026, Đợt 1): đợt ảnh có tick "Tạo trang sản phẩm trên web" → phiếu, khớp mã TD, chia nhánh."""
import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import lan_upload as lan
from app import outbox
from app import product_intake as intake
from app import products as psvc
from app.models import OutboxEvent, ProductIntake, WebItem
from app.upload_gate import app as gate_app
from tests.test_anh_trong_bai import khach, owner  # noqa: F401

LAN = ("192.168.1.20", 50000)


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _reset():
    lan.reset_fails()
    yield
    lan.reset_fails()


@pytest.fixture
def hang(db, owner, khach):  # noqa: F811
    for code, name, model in [("TD-0248", "Hộp mực in 12A/303/FX9 - TOPZON", ""),
                              ("TD-0100", "Hộp mực HP 12A chính hãng", "12A"),
                              ("TD-0300", "Máy in HP LaserJet Pro 107a", "107a"),
                              ("TD-0301", "Máy in HP LaserJet Pro 107w", "107w")]:
        psvc.save_manual(db, owner, khach.id, {"ext_code": code, "name": name, "model": model})
    db.commit()
    return khach


@pytest.fixture
def gate(engine):
    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=LAN) as c:
        yield c


def _enter(gate, db, owner, client):  # noqa: F811
    import re
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, client.id)
    r = gate.post("/vao", data={"code": code}, follow_redirects=False)
    assert r.status_code == 303
    return re.search(r'name="csrf" value="([0-9a-f]+)"', gate.get("/").text).group(1)


def _upload(gate, csrf, batch, product, n=2):
    for i in range(n):
        data = _jpeg()
        r = gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1,
                                     "size": len(data), "name": f"IMG_{i}.JPG", "mime": "image/jpeg",
                                     "title": "", "tags": f"Sản phẩm, {product}", "intake": batch, "product": product},
                      files={"chunk": ("phan", data)})
        assert r.status_code == 200, r.text
    return gate.post("/dot-xong", data={"csrf": csrf, "intake": batch, "product": product})


def test_khop_model_ro_rang_ra_mot_ma(db, hang):
    p, _, why = intake.match(db, hang.id, "Hộp mực 12A/303/FX9 TOPZON")
    assert p.ext_code == "TD-0248" and not why
    p, _, _ = intake.match(db, hang.id, "HP LaserJet 107a")
    assert p.ext_code == "TD-0300"          # 107w là máy khác, không gộp
    p, _, _ = intake.match(db, hang.id, "td 0100")
    assert p.ext_code == "TD-0100"


def test_khong_chac_thi_khong_doan(db, hang):
    p, cands, why = intake.match(db, hang.id, "hộp mực 12A")
    assert p is None and {c.ext_code for c in cands} == {"TD-0248", "TD-0100"} and "không đoán" in why
    p, cands, why = intake.match(db, hang.id, "máy in hp")
    assert p is None and not cands and "số model" in why
    p, _, why = intake.match(db, hang.id, "Canon LBP 2900")
    assert p is None and "2900" in why


def test_cong_tai_tao_phieu_web_chua_co_thi_cho_tao_trang(gate, db, owner, hang):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    batch = uuid.uuid4().hex
    r = _upload(gate, csrf, batch, "12A/303/FX9 TOPZON")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["trang_thai"] == "MOI" and "TD-0248" in j["tin"]
    row = db.query(ProductIntake).one()
    assert row.product.ext_code == "TD-0248" and len(row.asset_ids) == 2 and row.web_item_id is None
    assert not db.query(OutboxEvent).count()


def test_web_da_co_ma_thi_chi_bo_sung_anh(gate, db, owner, hang):  # noqa: F811
    db.add(WebItem(client_id=hang.id, kind="product", wp_id=77, title="Hộp mực in TOPZON 12A/303/FX9",
                   link="https://tiema.vn/sp/12a", sku="td-0248"))
    db.commit()
    csrf = _enter(gate, db, owner, hang)
    j = _upload(gate, csrf, uuid.uuid4().hex, "TOPZON 12A/303/FX9").json()
    assert j["trang_thai"] == "BO_SUNG" and "không tạo trùng" in j["tin"]
    row = db.query(ProductIntake).one()
    assert row.web_item.wp_id == 77


def test_khong_tick_thi_khong_co_phieu(gate, db, owner, hang):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    data = _jpeg()
    r = gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1,
                                 "size": len(data), "name": "a.jpg", "mime": "image/jpeg", "tags": "Sản phẩm"},
                  files={"chunk": ("phan", data)})
    assert r.status_code == 200
    assert not db.query(ProductIntake).count()


def test_khong_chac_nhan_zalo_roi_anh_chon_ma(gate, browser, db, owner, hang):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    j = _upload(gate, csrf, uuid.uuid4().hex, "hộp mực 12A").json()
    assert j["trang_thai"] == "CAN_CHON" and "Zalo" in j["tin"]
    row = db.query(ProductIntake).one()
    tin = outbox.take(db, "https://app.test")
    assert tin["co_tin"] and "chọn mã hàng" in tin["tin"]
    assert f"https://app.test/khach-hang/{hang.id}/san-pham-tu-anh#p{row.id}" in tin["tin"]

    browser.login("tuan")
    page = f"/khach-hang/{hang.id}/san-pham-tu-anh"
    html = browser.get(page).text
    assert "Cần anh chọn mã" in html and "TD-0100" in html
    r = browser.submit(f"/san-pham-tu-anh/{row.id}/chon", {"code": "TD-0100"}, page=page)
    assert r.status_code == 303
    db.refresh(row)
    assert row.status == "MOI" and row.product.ext_code == "TD-0100" and row.decided_by


def test_nhan_vien_khong_chon_ma_duoc(db, owner, hang, make_user):  # noqa: F811
    row = ProductIntake(client_id=hang.id, batch=uuid.uuid4().hex, asset_ids=[1], status="CAN_CHON")
    db.add(row)
    db.commit()
    from app.errors import BusinessError
    with pytest.raises(BusinessError):
        intake.choose(db, make_user("hung", "editor"), row.id, code="TD-0100")


def test_dot_bo_do_qua_30_phut_tu_chot(gate, db, owner, hang):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    batch = uuid.uuid4().hex
    data = _jpeg()
    gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1, "size": len(data),
                             "name": "a.jpg", "mime": "image/jpeg", "intake": batch, "product": "HP 107a"},
              files={"chunk": ("phan", data)})
    row = db.query(ProductIntake).one()
    assert row.status == "TAI"
    assert intake.sweep(db) == 0
    row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=45)
    db.commit()
    assert intake.sweep(db) == 1
    db.refresh(row)
    assert row.status == "MOI" and row.product.ext_code == "TD-0300"


def test_bao_xong_sai_ma_dot(gate, db, owner, hang):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    r = gate.post("/dot-xong", data={"csrf": csrf, "intake": "../x", "product": "a"})
    assert r.status_code == 400
    r = gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1, "size": 3,
                                 "name": "a.jpg", "mime": "image/jpeg", "intake": "xyz"},
                  files={"chunk": ("phan", b"abc")})
    assert r.status_code == 400 and not db.query(ProductIntake).count()


def test_trang_tai_co_o_tao_trang_san_pham(gate, browser, db, owner, hang):  # noqa: F811
    _enter(gate, db, owner, hang)
    assert "Tạo trang sản phẩm trên web" in gate.get("/").text
    browser.login("tuan")
    assert "Tạo trang sản phẩm trên web" in browser.get(f"/thu-vien/tai-nhanh?khach={hang.id}").text


def test_goi_y_ma_hang_ngay_duoi_o_khong_dung_datalist(gate, db, owner, hang):  # noqa: F811
    """25/11/2026: gợi ý datalist hiện trên bàn phím iPhone bị cắt chữ. Trang có danh sách mã TD + tên để tự lọc."""
    import json
    import re
    _enter(gate, db, owner, hang)
    html = gate.get("/").text
    assert "<datalist" not in html and 'id="up-suggest"' in html and 'class="up-make-text"' in html
    data = json.loads(re.search(r'id="up-products-data">(.*?)</script>', html, re.S).group(1))
    assert {"c": "TD-0300", "n": "Máy in HP LaserJet Pro 107a", "m": "107a"} in data


class _ErpMoi:
    """App quản lý giả: có mã TD-0500 vừa tạo, DVSEO chưa đồng bộ."""

    def __init__(self):
        self.calls = 0

    def client(self):
        import httpx

        def handler(req):
            self.calls += 1
            assert req.url.path == "/marketing/v1/products"
            return httpx.Response(200, json={"items": [{"code": "TD-0500", "name": "Hộp mực mới 85A", "active": True,
                                                        "updated_at": "2026-11-25T15:00:00+07:00"}],
                                             "next_cursor": None})
        return httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(handler))


@pytest.fixture
def erp_moi(db, hang, monkeypatch):
    from app import erp_sync
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "erp_api_key", "tdai_test")
    monkeypatch.setattr(get_settings(), "erp_client_code", hang.code)
    fake = _ErpMoi()
    monkeypatch.setattr(erp_sync, "_client", fake.client)
    yield fake
    # bảng sync_states không bị dọn giữa các test: xóa mốc đồng bộ test này ghi, kẻo test khác đọc nhầm
    from app.models import SyncState
    db.rollback()
    db.query(SyncState).filter(SyncState.key.like("erp:%")).delete(synchronize_session=False)
    db.commit()


def test_ma_td_moi_chua_dong_bo_thi_hoi_ngay_app_quan_ly(gate, db, owner, hang, erp_moi):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    j = _upload(gate, csrf, uuid.uuid4().hex, "TD-0500").json()
    assert j["trang_thai"] == "MOI" and "TD-0500" in j["tin"] and erp_moi.calls == 1
    assert not db.query(OutboxEvent).count()


def test_ma_td_khong_co_ca_ben_app_quan_ly_thi_van_hoi_anh(gate, db, owner, hang, erp_moi):  # noqa: F811
    csrf = _enter(gate, db, owner, hang)
    assert _upload(gate, csrf, uuid.uuid4().hex, "TD-0999").json()["trang_thai"] == "CAN_CHON"


def test_phieu_cho_chon_tu_khop_lai_sau_dong_bo(db, owner, hang, monkeypatch):  # noqa: F811
    from app import erp_sync
    row = ProductIntake(client_id=hang.id, batch=uuid.uuid4().hex, asset_ids=[1], model_text="TD-0500",
                        status="TAI")
    db.add(row)
    db.flush()
    intake.settle(db, row)       # chưa nối app quản lý: không có mã → hỏi anh
    db.commit()
    assert row.status == "CAN_CHON" and db.query(OutboxEvent).filter_by(status="CHO").count() == 1
    psvc.save_manual(db, owner, hang.id, {"ext_code": "TD-0500", "name": "Hộp mực mới 85A"})
    db.commit()
    assert intake.rematch(db, hang.id) == 1
    db.refresh(row)
    assert row.status == "MOI" and row.product.ext_code == "TD-0500"
    assert db.query(OutboxEvent).filter_by(status="CHO").count() == 0   # thôi nhắn hỏi chọn mã
    # lượt đồng bộ đầy đủ cũng gọi khớp lại
    assert "rematch" in open(erp_sync.__file__).read()
