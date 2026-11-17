"""Tự trả lời bình luận Facebook: câu thường tự gửi (có giới hạn), hỏi giá / khiếu nại không trả lời mà báo anh."""
import json

import httpx
import pytest

from app import facebook, facebook_comments as fc
from app.errors import BusinessError
from app.models import FacebookComment, OutboxEvent
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import connected  # noqa: F401


def _graph(comments, sent):
    def handler(req: httpx.Request):
        path = req.url.path.split("/", 2)[2]
        if path == "111/posts":
            return httpx.Response(200, json={"data": [{"id": "111_1", "message": "Nạp mực tận nơi Bình Tân",
                                                       "comments": {"data": comments}}]})
        if path.endswith("/comments") and req.method == "POST":
            sent.append((path, req.content.decode()))
            return httpx.Response(200, json={"id": "rep_" + str(len(sent))})
        return httpx.Response(404, json={"error": {"message": "x", "code": 803}})
    return httpx.Client(transport=httpx.MockTransport(handler))


COMMENTS = [
    {"id": "c1", "from": {"id": "u1", "name": "Lan"}, "message": "Bên mình có nạp mực tận nơi ở Tân Phú không?",
     "created_time": "2026-11-17T10:00:00+0000"},
    {"id": "c2", "from": {"id": "u2", "name": "Nam"}, "message": "Nạp mực 12A bao nhiêu tiền shop?",
     "created_time": "2026-11-17T10:01:00+0000"},
    {"id": "c3", "from": {"id": "111", "name": "Mực in Thành Đức"}, "message": "Dạ bên em có ạ",
     "created_time": "2026-11-17T10:02:00+0000"},
]


@pytest.fixture
def g(monkeypatch):
    sent = []
    real = facebook.Graph
    monkeypatch.setattr(fc, "Graph", lambda http=None: real(_graph(COMMENTS, sent)))
    return sent


def test_doc_binh_luan_loc_trang_va_giu_cau_hoi_gia(db, owner, noi_bo, connected, g):  # noqa: F811
    assert fc.fetch_due(db) == 2  # bình luận của chính Page bỏ qua
    assert fc.fetch_due(db) == 0  # chưa đủ 5 phút
    rows = {r.comment_id: r for r in db.query(FacebookComment)}
    assert rows["c1"].status == "CHO_MAY"
    assert rows["c2"].status == "CHO_ANH" and rows["c2"].kind == "HOI_GIA"
    ev = db.query(OutboxEvent).filter_by(topic="FB_BINH_LUAN").one()
    assert "Nam" not in json.dumps(ev.payload, ensure_ascii=False)  # không ghi tên khách vào tin Zalo


def test_may_soan_xong_tu_tra_loi(db, owner, noi_bo, connected, g):  # noqa: F811
    jobs = fc.take(db, "codex")
    assert len(jobs) == 1 and "Tân Phú" in jobs[0]["lenh"]
    res = fc.submit(db, jobs[0]["id"], json.dumps({"loai": "THUONG", "ly_do": "hỏi dịch vụ",
                                                    "tra_loi": "Dạ có ạ, bên em có mặt trong ngày ở Tân Phú. Anh/chị nhắn Page giúp em nhé."}))
    assert res == {"ok": True, "gui": True}
    assert g and g[0][0] == "c1/comments"
    r = db.query(FacebookComment).filter_by(comment_id="c1").one()
    assert r.status == "DA_TRA_LOI" and r.replied_by == "Máy tự trả lời"


def test_ai_bao_khieu_nai_hoac_cau_co_gia_thi_khong_gui(db, owner, noi_bo, connected, g):  # noqa: F811
    jobs = fc.take(db, "codex")
    fc.submit(db, jobs[0]["id"], json.dumps({"loai": "KHIEU_NAI", "ly_do": "chê", "tra_loi": ""}))
    assert db.query(FacebookComment).filter_by(comment_id="c1").one().status == "CHO_ANH"
    r = db.query(FacebookComment).filter_by(comment_id="c1").one()
    r.status = "DANG_SOAN"
    db.commit()
    fc.submit(db, r.id, json.dumps({"loai": "THUONG", "tra_loi": "Dạ nạp mực chỉ 120k thôi anh nhé, nhắn Page ạ."}))
    assert db.query(FacebookComment).filter_by(comment_id="c1").one().status == "CHO_ANH"
    assert not g


def test_tat_tu_tra_loi_va_gioi_han_moi_gio(db, owner, noi_bo, connected, g):  # noqa: F811
    fc.set_auto(db, owner, noi_bo.id, False)
    jobs = fc.take(db, "codex")
    ok = json.dumps({"loai": "THUONG", "tra_loi": "Dạ có ạ, anh/chị nhắn Page giúp bên em nhé."})
    fc.submit(db, jobs[0]["id"], ok)
    r = db.query(FacebookComment).filter_by(comment_id="c1").one()
    assert r.status == "CHO_DUYET" and not g
    fc.act(db, owner, r.id, "gui", "")  # anh bấm Gửi
    assert db.get(FacebookComment, r.id).status == "DA_TRA_LOI" and g[0][0] == "c1/comments"
    with pytest.raises(BusinessError):
        fc.act(db, owner, r.id, "gui", "")
    # Giới hạn mỗi giờ
    fc.set_auto(db, owner, noi_bo.id, True)
    from datetime import datetime, timezone
    for i in range(fc.MAX_PER_HOUR):
        db.add(FacebookComment(client_id=noi_bo.id, comment_id=f"x{i}", status="DA_TRA_LOI",
                               replied_by="Máy tự trả lời", replied_at=datetime.now(timezone.utc)))
    extra = FacebookComment(client_id=noi_bo.id, comment_id="y", message="Shop ở đâu vậy?", status="DANG_SOAN")
    db.add(extra)
    db.commit()
    fc.submit(db, extra.id, ok)
    assert db.get(FacebookComment, extra.id).status == "CHO_DUYET"


def test_trang_facebook_hien_binh_luan(db, owner, noi_bo, connected, g, browser):  # noqa: F811
    fc.fetch_due(db)
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    assert "Bình luận trên Page" in page and "bao nhiêu tiền" in page and "Gửi trả lời" in page
