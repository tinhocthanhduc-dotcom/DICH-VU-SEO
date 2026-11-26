"""Sản phẩm từ ảnh Đợt 3 (25/11/2026): phiếu "Web đã có" / "Đã lên web" → máy tự làm Bộ 5 ảnh từ ảnh vừa chụp,
tự duyệt và đưa lên album trang sản phẩm, hộp thư ra báo anh."""
import uuid
from datetime import datetime, timedelta, timezone

from app import intake_photos, outbox, product_sets
from app.models import OutboxEvent, Product, ProductIntake, ProductSheet, WebItem
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_bo_anh import _woo
from tests.test_san_pham_tu_anh import _enter, _upload, gate, hang  # noqa: F401


def _web_21(db, hang):  # noqa: F811
    w = WebItem(client_id=hang.id, kind="product", wp_id=21, title="Máy in HP Laser 108w", sku="TD-0300",
                link="https://thanhduc.vn/sp/hp-108w", specs=[["20 trang/phút", "Tốc độ in"], ["64 MB", "Bộ nhớ"]])
    db.add(w)
    db.commit()
    return w


def _bo_sung(gate, db, owner, hang):  # noqa: F811
    _web_21(db, hang)
    csrf = _enter(gate, db, owner, hang)
    assert _upload(gate, csrf, uuid.uuid4().hex, "HP 107a").json()["trang_thai"] == "BO_SUNG"
    return db.query(ProductIntake).one()


def test_web_da_co_thi_lam_bo_anh_tu_anh_chup_roi_dua_len_album(gate, db, owner, hang):  # noqa: F811
    row = _bo_sung(gate, db, owner, hang)
    state = {"images": [11], "uploads": []}
    http = _woo(state)
    assert intake_photos.run(db, http)["mo"] == 1
    db.refresh(row)
    assert row.status == "LAM_ANH" and row.photos_at
    sheet = intake_photos.sheet_of(db, row)
    files = intake_photos._photos(db, row)
    assert sheet.photo == files[0] and sheet.extra["photos"]["02"] == files[1]
    ps = product_sets.set_projects(db, sheet)
    assert {"01", "02", "03"} <= set(ps) and ps["01"].photo1 == files[0]
    assert product_sets.confirmed(sheet)   # thông số lấy từ web đã tự xác nhận để ghép ảnh 03

    # ảnh 04 còn chờ Codex: chưa đưa lên web
    intake_photos.run(db, http)
    db.refresh(row)
    assert row.status == "LAM_ANH" and state["uploads"] == []
    p04 = product_sets.set_projects(db, intake_photos.sheet_of(db, row))["04"]
    product_sets.apply_choose(db, p04, {"phu_hop": ["Văn phòng nhỏ"]}, "Codex")
    db.commit()
    intake_photos.run(db, http)
    db.refresh(row)
    assert row.status == "CO_ANH", row.note
    assert len(state["uploads"]) >= 3 and state["images"][-1] == 11   # ảnh cũ giữ lại sau album
    tin = outbox.take(db, "https://app.test")["tin"]
    assert "bộ ảnh sản phẩm đã lên web" in tin and "TD-0300" in tin and "/xuong-anh/bo/" in tin


def test_qua_24_gio_dua_phan_da_xong(gate, db, owner, hang):  # noqa: F811
    row = _bo_sung(gate, db, owner, hang)
    state = {"images": [11], "uploads": []}
    http = _woo(state)
    intake_photos.run(db, http)
    db.refresh(row)
    row.photos_at = datetime.now(timezone.utc) - timedelta(hours=25)
    db.commit()
    intake_photos.run(db, http)      # ảnh 04 Codex chưa soạn: vẫn đưa các ảnh đã xong
    db.refresh(row)
    assert row.status == "CO_ANH" and state["uploads"], row.note


def test_chua_co_trang_tren_web_thi_cho(db, owner, hang):  # noqa: F811
    p = db.query(Product).filter_by(ext_code="TD-0300").one()
    row = ProductIntake(client_id=hang.id, batch=uuid.uuid4().hex, asset_ids=[], status="DA_DANG", product_id=p.id)
    db.add(row)
    db.commit()
    assert intake_photos.run(db, _woo({"images": [], "uploads": []}))["mo"] == 0
    db.refresh(row)
    assert row.status == "DA_DANG" and "đồng bộ web" in row.note
    assert not db.query(ProductSheet).count() and not db.query(OutboxEvent).count()


def test_trang_phieu_co_link_bo_anh(gate, browser, db, owner, hang):  # noqa: F811
    row = _bo_sung(gate, db, owner, hang)
    intake_photos.run(db, _woo({"images": [11], "uploads": []}))
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{row.client_id}/san-pham-tu-anh").text
    assert "Đang làm bộ ảnh" in html and "/xuong-anh/bo/" in html


def test_vua_dang_xong_thi_tu_lay_lai_danh_sach_web(db, owner, hang):  # noqa: F811
    import httpx

    from app.models import Client
    p = db.query(Product).filter_by(ext_code="TD-0300").one()
    row = ProductIntake(client_id=hang.id, batch=uuid.uuid4().hex, asset_ids=[], status="DA_DANG", product_id=p.id)
    db.add(row)
    db.commit()
    calls = []

    def handler(req: httpx.Request):
        calls.append(req.url.path)
        if req.url.path == "/wp-json/wc/store/v1/products":
            return httpx.Response(200, json=[{"id": 21, "name": "Máy in HP Laser 108w", "sku": "TD-0300",
                                              "permalink": "https://thanhduc.vn/sp/hp-108w", "images": []}])
        if req.url.path.startswith("/wp-json/wp/v2/"):
            return httpx.Response(200, json=[])
        return httpx.Response(404)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    intake_photos.run(db, http)
    db.refresh(row)
    assert db.query(WebItem).filter_by(sku="TD-0300").count() == 1    # đã lấy trang vừa đăng về
    assert row.web_item_id or "đồng bộ web" not in (row.note or "")
    # vừa lấy xong: lượt sau trong vòng 50 phút không lấy lại cả web
    n = len(calls)
    db.query(WebItem).delete()
    row.status, row.web_item_id = "DA_DANG", None
    db.commit()
    intake_photos.run(db, http)
    assert len(calls) == n and db.get(Client, hang.id).web_synced_at
