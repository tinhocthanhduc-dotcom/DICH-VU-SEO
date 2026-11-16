from datetime import datetime, timedelta, timezone

import pytest

from app import review_replies as rr
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ReviewReply

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", phone="0888304668", package="NOI_BO"))
    c.auto_write, c.ai_writer = False, "CLAUDE"
    db.commit()
    return c


def test_dan_danh_gia_kiem_tra_dau_vao(db, owner, tiem):
    with pytest.raises(BusinessError):
        rr.add(db, owner, tiem.id, "An", "0", "tệ")
    with pytest.raises(BusinessError):
        rr.add(db, owner, tiem.id, "An", "6", "")
    r = rr.add(db, owner, tiem.id, " An ", "5", "Thợ đến nhanh, sửa máy Canon 3500 tốt")
    assert (r.author, r.status) == ("An", "CHO_MAY")


def test_may_nhan_viec_dung_may_uu_tien_sao_thap(db, owner, tiem):
    good = rr.add(db, owner, tiem.id, "An", "5", "Nhanh gọn")
    bad = rr.add(db, owner, tiem.id, "Bình", "2", "Hẹn sáng mà chiều mới tới")
    assert rr.take(db, "codex") == []  # khách dùng máy Claude
    jobs = rr.take(db, "claude")
    assert [j["id"] for j in jobs] == [bad.id, good.id]
    low = jobs[0]["lenh"]
    assert "xin lỗi" in low and "0888304668" in low and "Hẹn sáng mà chiều mới tới" in low and '"tra_loi"' in low
    assert "Không nêu giá" in jobs[1]["lenh"] and "xin lỗi" not in jobs[1]["lenh"]
    assert rr.take(db, "claude") == []  # đang soạn thì không giao lại
    db.refresh(bad)
    assert bad.status == "DANG_SOAN"


def test_nop_tra_loi_loi_hai_lan_thi_dung_va_ket_viec_thi_giao_lai(db, owner, tiem):
    a = rr.add(db, owner, tiem.id, "An", "5", "Tốt")
    rr.take(db, "claude")
    assert rr.submit(db, a.id, '{"tra_loi": "Dạ Tiệm A cảm ơn anh An đã tin tưởng, hẹn gặp lại anh lần sau ạ!"}')["ok"]
    db.refresh(a)
    assert a.status == "CHO_DUYET" and a.reply.startswith("Dạ Tiệm A")
    with pytest.raises(BusinessError):
        rr.submit(db, a.id, "x")  # không còn chờ máy

    b = rr.add(db, owner, tiem.id, "Bình", "4", "")
    rr.take(db, "claude")
    assert not rr.submit(db, b.id, '{"tra_loi": "ngắn"}')["ok"]
    db.refresh(b)
    assert b.status == "CHO_MAY"
    rr.take(db, "claude")
    rr.fail(db, b.id, "hết lượt")
    db.refresh(b)
    assert b.status == "LOI" and b.ai_error == "hết lượt"

    c = rr.add(db, owner, tiem.id, "Chi", "5", "")
    rr.take(db, "claude")
    db.query(ReviewReply).filter_by(id=c.id).update({"ai_changed_at": datetime.now(timezone.utc) - timedelta(hours=1)})
    db.commit()
    assert [j["id"] for j in rr.take(db, "claude")] == [c.id]


def test_cong_may_z2_va_trang_duyet(browser, db, owner, tiem, make_user):
    r = rr.add(db, owner, tiem.id, "An", "5", "Nạp mực nhanh")
    assert browser.get("/ai/danh-gia/viec?may=claude").status_code == 401
    jobs = browser.get("/ai/danh-gia/viec?may=claude", headers=KEY).json()
    assert jobs[0]["id"] == r.id
    reply = "Dạ Tiệm A cảm ơn anh An đã ủng hộ dịch vụ nạp mực, hẹn gặp lại anh nhé!"
    assert browser.post(f"/ai/danh-gia/viec/{r.id}/tra-loi", json={"tra_loi": reply}, headers=KEY).json()["ok"]

    browser.login("tuan")
    page = browser.get(f"/khach-hang/{tiem.id}/danh-gia").text
    assert "Chờ duyệt" in page and reply in page
    url = f"/khach-hang/{tiem.id}/danh-gia"
    res = browser.submit(f"{url}/tra-loi", {"id": r.id, "do": "da-dang", "reply": reply + " 😊"}, page=url)
    assert res.status_code == 303
    db.refresh(r)
    assert r.status == "DA_DANG" and r.reply.endswith("😊") and r.done_at
    res = browser.submit(f"{url}/dan", {"author": "", "stars": "3", "review_text": ""}, page=url)
    assert res.status_code == 303 and db.query(ReviewReply).count() == 2

    make_user("lan")
    browser.cookies.clear()
    browser.login("lan")
    res = browser.submit(f"{url}/tra-loi", {"id": r.id, "do": "xoa"}, page="/tai-khoan")
    assert res.status_code == 404 and db.query(ReviewReply).count() == 2


def test_script_z2_viec_danh_gia(monkeypatch, tmp_path):
    from scripts import may_ai as w
    calls = []

    def fake_call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 3, "loai": "TRA_LOI_DANH_GIA", "ten": "x", "lenh": "soạn"}] if method == "GET" else {}
    monkeypatch.setattr(w, "call", fake_call)
    monkeypatch.setattr(w, "hoi_codex", lambda lenh, thu_muc, anh=None: '{"tra_loi": "cảm ơn"}')
    monkeypatch.setattr(w, "HOME", tmp_path)
    assert w.viec_danh_gia("codex") == 1
    assert calls[0] == ("GET", "/ai/danh-gia/viec?may=codex", None)
    assert ("POST", "/ai/danh-gia/viec/3/tra-loi", {"tra_loi": '{"tra_loi": "cảm ơn"}'}) in calls
