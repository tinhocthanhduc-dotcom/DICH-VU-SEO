"""Tự trả lời tin nhắn Messenger (12/12/2026): câu thường tự gửi trong 24 giờ, hỏi giá / đặt hàng báo anh kèm câu gợi ý,
mỗi cuộc trò chuyện mới ghi một khách hỏi nguồn Facebook Messenger."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import facebook, facebook_messages as fm, outbox
from app.errors import BusinessError
from app.models import FacebookMessage, Lead, OutboxEvent
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import connected  # noqa: F401


def _t(minutes_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _convs(hours_ago: int = 0):
    m = 60 * hours_ago
    return [
        {"id": "t_1", "updated_time": _t(m + 1), "messages": {"data": [  # mới nhất trước
            {"id": "m3", "from": {"id": "u1", "name": "Lan"}, "message": "ở Tân Phú có tới không ạ", "created_time": _t(m + 1)},
            {"id": "m2", "from": {"id": "u1", "name": "Lan"}, "message": "Bên mình có nạp mực tận nơi không?", "created_time": _t(m + 2)},
            {"id": "m1", "from": {"id": "111", "name": "Thành Đức"}, "message": "Dạ em chào chị", "created_time": _t(m + 60)},
        ]}},
        {"id": "t_2", "updated_time": _t(m + 3), "messages": {"data": [
            {"id": "m9", "from": {"id": "u2", "name": "Nam"}, "message": "Hộp mực 12A bao nhiêu tiền shop? sđt 0909 123 456",
             "created_time": _t(m + 3)}]}},
        {"id": "t_3", "updated_time": _t(m + 5), "messages": {"data": [  # Page đã trả lời sau cùng: không có gì chờ
            {"id": "m20", "from": {"id": "111"}, "message": "Dạ vâng ạ", "created_time": _t(m + 5)},
            {"id": "m19", "from": {"id": "u3"}, "message": "cảm ơn shop", "created_time": _t(m + 6)}]}},
    ]


def _graph(state, sent):
    def handler(req: httpx.Request):
        path = req.url.path.split("/", 2)[2]
        if path == "111/conversations":
            assert req.url.params["platform"] == "messenger"
            return httpx.Response(200, json={"data": state["convs"]})
        if path == "111/messages" and req.method == "POST":
            sent.append(req.content.decode())
            return httpx.Response(200, json={"recipient_id": "u1", "message_id": f"mid.{len(sent)}"})
        return httpx.Response(404, json={"error": {"message": "x", "code": 803}})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def g(monkeypatch):
    sent, state = [], {"convs": _convs()}
    real = facebook.Graph
    monkeypatch.setattr(fm, "Graph", lambda http=None: real(_graph(state, sent)))
    return sent, state


def _answer(kind, text="Dạ có ạ, bên em có mặt trong ngày ở Tân Phú. Chị cho em xin địa chỉ nhé."):
    return json.dumps({"loai": kind, "ly_do": "x", "tra_loi": text}, ensure_ascii=False)


def test_doc_tin_gop_luot_va_ghi_khach_hoi(db, owner, noi_bo, connected, g):  # noqa: F811
    assert fm.fetch_due(db) == 2
    assert fm.fetch_due(db) == 0  # chưa đủ 5 phút
    rows = {r.conv_id: r for r in db.query(FacebookMessage)}
    lan = rows["t_1"]
    assert lan.last_mid == "m3" and lan.psid == "u1" and "nạp mực tận nơi" in lan.message and "Tân Phú" in lan.message
    assert lan.status == "CHO_MAY" and "Page: Dạ em chào chị" in lan.history
    nam = rows["t_2"]
    assert nam.status == "CHO_MAY"  # hỏi giá: vẫn để máy soạn câu gợi ý, rồi giữ lại cho anh duyệt
    nam.status = "DANG_SOAN"
    db.commit()
    fm.submit(db, nam.id, _answer("THUONG", "Dạ anh cho em xin model máy để báo đúng ạ."))  # máy nhầm THUONG
    assert db.get(FacebookMessage, nam.id).status == "CHO_ANH" and db.get(FacebookMessage, nam.id).kind == "HOI_GIA"
    ev = db.query(OutboxEvent).filter_by(topic="FB_TIN_NHAN").one()
    assert "Nam" not in json.dumps(ev.payload, ensure_ascii=False)
    leads = db.query(Lead).filter_by(channel="MESSENGER").all()
    assert len(leads) == 2 and all("0909" not in x.need for x in leads)
    assert "Messenger" in outbox.take(db)["tin"]


def test_may_soan_xong_tu_gui_tin(db, owner, noi_bo, connected, g):  # noqa: F811
    sent, _ = g
    jobs = fm.take(db, "codex")
    assert len(jobs) == 2 and jobs[0]["loai"] == "TRA_LOI_TIN" and "Tân Phú" in jobs[0]["lenh"]
    assert fm.submit(db, jobs[0]["id"], _answer("THUONG")) == {"ok": True, "gui": True}
    body = sent[0]
    assert "RESPONSE" in body and "u1" in body
    r = db.query(FacebookMessage).filter_by(conv_id="t_1").one()
    assert r.status == "DA_TRA_LOI" and r.reply_mid == "mid.1"


def test_hoi_gia_dat_hang_khong_tu_gui_ma_goi_y(db, owner, noi_bo, connected, g):  # noqa: F811
    sent, _ = g
    jobs = fm.take(db, "codex")
    fm.submit(db, jobs[0]["id"], _answer("DAT_HANG", "Dạ chị gửi em địa chỉ, bên em cho thợ qua trong ngày ạ."))
    r = db.query(FacebookMessage).filter_by(conv_id="t_1").one()
    assert r.status == "CHO_ANH" and r.reply and not sent
    fm.act(db, owner, r.id, "gui", "Dạ chị gửi em địa chỉ giúp em nhé.")
    assert db.get(FacebookMessage, r.id).status == "DA_TRA_LOI" and len(sent) == 1


def test_qua_24_gio_khong_gui(db, owner, noi_bo, connected, g):  # noqa: F811
    sent, state = g
    state["convs"] = _convs(hours_ago=25)
    state["convs"][0]["updated_time"] = _t(10)  # cuộc trò chuyện vẫn trong 2 ngày
    fm.fetch_due(db)
    r = db.query(FacebookMessage).filter_by(conv_id="t_1").one()
    r.status = "DANG_SOAN"
    db.commit()
    fm.submit(db, r.id, _answer("THUONG"))
    assert db.get(FacebookMessage, r.id).status == "QUA_24H" and not sent
    with pytest.raises(BusinessError) as e:
        fm.act(db, owner, r.id, "gui", "Dạ em chào chị")
    assert e.value.code == "OUT_OF_WINDOW"


def test_khach_nhan_them_gop_vao_luot_dang_cho(db, owner, noi_bo, connected, g):  # noqa: F811
    _, state = g
    fm.fetch_due(db)
    state["convs"][0]["messages"]["data"].insert(0, {"id": "m4", "from": {"id": "u1", "name": "Lan"},
                                                     "message": "máy HP 107a nha", "created_time": _t(0)})
    conn = facebook.connection(db, noi_bo.id)
    conn.messages_checked_at = None
    db.commit()
    assert fm.fetch_due(db) == 0
    rows = db.query(FacebookMessage).filter_by(conv_id="t_1").all()
    assert len(rows) == 1 and rows[0].last_mid == "m4" and "HP 107a" in rows[0].message
    assert db.query(Lead).filter_by(channel="MESSENGER").count() == 2  # không ghi khách hỏi lần hai


def test_tat_tu_tra_loi_va_trang_facebook(browser, db, owner, noi_bo, connected, g):  # noqa: F811
    sent, _ = g
    fm.set_auto(db, owner, noi_bo.id, False)
    jobs = fm.take(db, "codex")
    fm.submit(db, jobs[0]["id"], _answer("THUONG"))
    assert db.query(FacebookMessage).filter_by(conv_id="t_1").one().status == "CHO_DUYET" and not sent
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    assert "Tin nhắn Messenger" in page and "pages_messaging" in page and "Bật tự trả lời tin nhắn" in page


def test_chua_co_quyen_thi_bao_ro(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    def handler(req):
        return httpx.Response(403, json={"error": {"message": "(#10) Requires pages_messaging permission", "code": 10}})
    real = facebook.Graph
    monkeypatch.setattr(fm, "Graph", lambda http=None: real(httpx.Client(transport=httpx.MockTransport(handler))))
    assert fm.fetch_due(db) == 0
    assert "pages_messaging" in facebook.connection(db, noi_bo.id).messages_error
