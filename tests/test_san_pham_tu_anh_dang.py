"""Sản phẩm từ ảnh Đợt 2 (25/11/2026, phương án A): phiếu MOI gửi ảnh + mã TD sang Đăng web của app quản lý, nhắn Zalo
rồi mới báo "đã báo" để bên đó hẹn 4 giờ tự đăng; theo dõi tới khi lên web."""
import json
import uuid

import httpx
import pytest

from app import intake_publish as pub
from app import outbox, zalo
from app.config import get_settings
from app.models import OutboxEvent, Product, ProductIntake
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_san_pham_tu_anh import _enter, _upload, gate, hang  # noqa: F401


class _ERP:
    """App quản lý giả: nhận việc, trả trạng thái do test đặt."""

    def __init__(self):
        self.sent, self.bao, self.state = [], [], {}

    def handler(self, req: httpx.Request):
        assert req.headers["authorization"] == "Bearer tdai_dang"
        path = req.url.path
        if path.endswith("/san-pham"):
            body = req.content
            self.sent.append(body)
            self.state["J1"] = {"viec_id": "J1", "trang_thai": "cho_soan", "ma": "TD-0248", "tu_dang": True}
            return httpx.Response(200, json=self.state["J1"])
        job = path.split("/viec/")[1].split("/")[0]
        if job not in self.state:
            return httpx.Response(404, json={"message": "Không thấy"})
        if path.endswith("/da-bao"):
            self.bao.append(job)
            self.state[job]["tu_dang_luc"] = "2026-11-25T18:00"
            return httpx.Response(200, json=self.state[job])
        return httpx.Response(200, json=self.state[job])

    def client(self):
        return httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(self.handler),
                            headers={"Authorization": "Bearer tdai_dang"})


def _zalo(sent, ok=True):
    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200 if ok else 500, json={"ok": ok})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def ready(gate, db, owner, hang, monkeypatch):  # noqa: F811
    for p in db.query(Product).all():
        p.source = "ERP"
    db.commit()
    csrf = _enter(gate, db, owner, hang)
    assert _upload(gate, csrf, uuid.uuid4().hex, "12A/303/FX9 TOPZON").json()["trang_thai"] == "MOI"  # chưa có khóa
    monkeypatch.setattr(get_settings(), "erp_publish_api_key", "tdai_dang")
    return db.query(ProductIntake).one()


def _zalo_on(db, owner):  # noqa: F811
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    zalo.set_chat_id(db, owner, owner.id, "chu111")


def test_gui_roi_nhan_zalo_roi_moi_hen_tu_dang(db, owner, ready):  # noqa: F811
    erp, sent = _ERP(), []
    _zalo_on(db, owner)
    assert pub.run(db, erp.client(), _zalo(sent)) == {"gui": 1, "theo_doi": 1}
    db.refresh(ready)
    assert ready.status == "GUI" and ready.ext_job == "J1" and len(erp.sent) == 1
    body = erp.sent[0]
    assert b'name="ma"' in body and b"TD-0248" in body and body.count(b'name="anh"') == 2
    assert not sent and not erp.bao   # còn đang soạn: chưa nhắn, chưa hẹn

    erp.state["J1"].update(trang_thai="xem_truoc", ten="Hộp mực TOPZON 12A")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "CHO_DANG" and ready.notified_at and erp.bao == ["J1"]
    assert len(sent) == 1 and "không giá" in sent[0]["text"] and "/dang-web/viec/J1" in sent[0]["text"]
    assert "18:00 25/11" in ready.note

    pub.run(db, erp.client(), _zalo(sent))   # chạy lại: không nhắn, không báo lần nữa
    assert len(sent) == 1 and erp.bao == ["J1"]

    erp.state["J1"].update(trang_thai="da_dang", trang_thai_web="publish", link_xem="https://thanhduc.vn/sp/12a")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "DA_DANG" and ready.ext_link == "https://thanhduc.vn/sp/12a"
    erp.state["J1"].update(da_go=True, trang_thai_web="draft")   # anh gỡ về nháp trong 7 ngày
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "DA_GO" and len(sent) == 1


def test_khong_nhan_duoc_zalo_thi_khong_hen(db, owner, ready):  # noqa: F811
    erp = _ERP()
    pub.run(db, erp.client())
    erp.state["J1"]["trang_thai"] = "xem_truoc"
    pub.run(db, erp.client())          # chưa cài Zalo
    db.refresh(ready)
    assert ready.status == "GUI" and not erp.bao and "chưa nhắn Zalo" in ready.note
    _zalo_on(db, owner)
    pub.run(db, erp.client(), _zalo([], ok=False))   # Zalo lỗi
    db.refresh(ready)
    assert ready.status == "GUI" and not erp.bao and ready.notified_at is None


def test_co_ly_do_thi_can_xem_va_bao_mot_lan(db, owner, ready):  # noqa: F811
    erp = _ERP()
    pub.run(db, erp.client())
    erp.state["J1"].update(trang_thai="xem_truoc", ly_do_khong_tu_dang="AI còn 1 điểm chưa chắc: số trang in")
    pub.run(db, erp.client())
    pub.run(db, erp.client())
    db.refresh(ready)
    assert ready.status == "CAN_XEM" and "số trang in" in ready.note and not erp.bao
    assert db.query(OutboxEvent).filter_by(topic="SP_CAN_XEM").count() == 1
    tin = outbox.take(db, "https://app.test")["tin"]
    assert "chưa tự đăng" in tin and "/dang-web/viec/J1" in tin
    # anh bấm Duyệt và đăng bên kia: phiếu vẫn theo tới khi lên web
    erp.state["J1"].update(trang_thai="da_dang", trang_thai_web="publish", link_xem="https://thanhduc.vn/x")
    pub.run(db, erp.client())
    db.refresh(ready)
    assert ready.status == "DA_DANG"


@pytest.mark.parametrize("st,want", [({"trang_thai": "co_the_trung", "so_trung": 1}, "có thể đã có"),
                                     ({"trang_thai": "loi", "loi": "web 500"}, "web 500"),
                                     ({"trang_thai": "xem_truoc", "tu_dang": False}, "hoãn"),
                                     ({"trang_thai": "xem_truoc", "dung_tu_dang": True}, "đang dừng")])
def test_cac_nhanh_can_xem(db, owner, ready, st, want):  # noqa: F811
    erp = _ERP()
    pub.run(db, erp.client())
    erp.state["J1"].update(st)
    pub.run(db, erp.client())
    db.refresh(ready)
    assert ready.status == "CAN_XEM" and want in ready.note and not erp.bao


def test_khong_khoa_hoac_ma_nhap_tay_thi_khong_gui(db, owner, ready, monkeypatch):  # noqa: F811
    erp = _ERP()
    monkeypatch.setattr(get_settings(), "erp_publish_api_key", "")
    assert pub.run(db, erp.client()) == {"gui": 0, "theo_doi": 0}
    monkeypatch.setattr(get_settings(), "erp_publish_api_key", "tdai_dang")
    ready.product.source = "TAY"
    db.commit()
    assert pub.run(db, erp.client())["gui"] == 0 and not erp.sent


def test_app_quan_ly_tu_choi_thi_giu_moi_va_ghi_ly_do(db, owner, ready):  # noqa: F811
    def handler(req):
        return httpx.Response(401, json={"message": "sai khóa"})
    pub.run(db, httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(handler)))
    db.refresh(ready)
    assert ready.status == "MOI" and "ERP_PUBLISH_API_KEY" in ready.note


def test_trang_hien_link_dang_web(browser, db, owner, ready):  # noqa: F811
    erp = _ERP()
    pub.run(db, erp.client())
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{ready.client_id}/san-pham-tu-anh").text
    assert "/dang-web/viec/J1" in html and "Đã gửi, app quản lý đang soạn" in html


def test_bo_o_dang_web_roi_lam_lai_gui_viec_moi_va_nhan_zalo_lai(browser, db, owner, ready):  # noqa: F811
    erp, sent = _ERP(), []
    _zalo_on(db, owner)
    pub.run(db, erp.client(), _zalo(sent))
    erp.state["J1"].update(trang_thai="xem_truoc")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.notified_at and len(sent) == 1
    erp.state["J1"].update(trang_thai="bo")          # anh lỡ bấm Bỏ bên Đăng web
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "BO_QUA" and "Làm lại" in ready.note
    browser.login("tuan")
    page = f"/khach-hang/{ready.client_id}/san-pham-tu-anh"
    assert "Làm lại (dùng đúng ảnh đã chụp)" in browser.get(page).text
    erp.state.clear()
    r = browser.submit(f"/san-pham-tu-anh/{ready.id}/chon", {"code": "TD-0248"}, page=page)
    assert r.status_code in (200, 303)
    db.refresh(ready)
    assert ready.status == "MOI" and ready.ext_job == "" and ready.notified_at is None
    pub.run(db, erp.client(), _zalo(sent))            # gửi việc mới với đúng ảnh cũ
    db.refresh(ready)
    assert ready.status == "GUI" and len(erp.sent) == 2 and erp.sent[1].count(b'name="anh"') == 2
    erp.state["J1"].update(trang_thai="xem_truoc")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "CHO_DANG" and len(sent) == 2   # nhắn Zalo lại trước khi hẹn tự đăng


def test_viet_lai_ben_dang_web_thi_nhan_zalo_lai(db, owner, ready):  # noqa: F811
    erp, sent = _ERP(), []
    _zalo_on(db, owner)
    pub.run(db, erp.client(), _zalo(sent))
    erp.state["J1"].update(trang_thai="xem_truoc")
    pub.run(db, erp.client(), _zalo(sent))
    assert len(sent) == 1 and erp.bao == ["J1"]
    erp.state["J1"].update(trang_thai="cho_soan")      # anh bấm Viết lại: bên kia bỏ giờ hẹn cũ
    erp.state["J1"].pop("tu_dang_luc")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "GUI" and ready.notified_at is None
    erp.state["J1"].update(trang_thai="xem_truoc")
    pub.run(db, erp.client(), _zalo(sent))
    db.refresh(ready)
    assert ready.status == "CHO_DANG" and len(sent) == 2 and erp.bao == ["J1", "J1"]
