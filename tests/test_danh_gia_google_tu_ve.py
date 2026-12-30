"""App tự đọc đánh giá Google, đăng câu trả lời anh duyệt; ONE tắt/treo không ảnh hưởng (anh Tuấn 30/12/2026)."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app import google_reviews as gr
from app import n8n_api, one_http, one_notice, one_sync, outbox, review_replies, team_track
from app.config import get_settings
from app.errors import BusinessError
from app.models import AuditLog, OutboxEvent, ReviewReply
from tests.test_danh_gia_ve_one import (  # noqa: F401
    PATH, REVIEWER, FakeGoogle, _google, connected, owner, review, td)

NOW = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)


def rows(db):
    db.expire_all()
    return db.scalars(select(ReviewReply).order_by(ReviewReply.id)).all()


@pytest.fixture
def no_one(monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", "")


def pull(db, td, fake, now=NOW):  # noqa: F811
    return gr.pull(db, td, http=_google(fake), now=now)


def drafted(db, td, fake):  # noqa: F811
    pull(db, td, fake)
    r = rows(db)[0]
    r.status = "DANG_SOAN"
    db.commit()
    review_replies.submit(db, r.id, '{"tra_loi": "Bên em cảm ơn anh chị đã góp ý, bên em sẽ xem lại."}')
    return r


def test_danh_gia_chua_tra_loi_tu_ve_mot_lan(db, td, connected, no_one):  # noqa: F811
    old = {**review(3), "createTime": "2026-10-01T03:00:00Z"}
    fake = FakeGoogle([review(1, "TWO", "Chậm, gọi 0900 000 001 hoặc a@b.vn"), review(2, reply="Cảm ơn"), old])
    assert pull(db, td, fake) == 1 and pull(db, td, fake) == 0
    r, = rows(db)
    assert (r.google_review_id, r.stars, r.status, r.google_location, r.author) == ("rev1", 2, "CHO_MAY", PATH, "")
    assert r.review_text == "Chậm, gọi [số điện thoại] hoặc [email]" and REVIEWER not in str(vars(r))
    assert review_replies.take(db, "codex") and rows(db)[0].status == "DANG_SOAN"
    assert gr.state(db, td.id) == {"luc": NOW.isoformat()}


def test_bo_phan_google_dich():
    assert gr.clean("(Translated by Google) Good (Original) Tốt lắm") == "Tốt lắm"
    assert gr.clean("Tốt lắm\n\n(Translated by Google)\nGood") == "Tốt lắm" and gr.clean(None) == ""


def test_nhan_mot_lan_roi_duyet_thi_app_dang(db, td, connected, owner, no_one):  # noqa: F811
    fake = FakeGoogle([review(1, "TWO", "Chậm")])
    r = drafted(db, td, fake)
    assert rows(db)[0].status == "CHO_DUYET" and fake.puts == []          # soạn xong không tự đăng
    e, = db.scalars(select(OutboxEvent)).all()
    assert e.topic == "DANH_GIA" and "2 sao" in outbox._line(e, "", "https://x") and "/danh-gia" in outbox._line(e, "", "https://x")
    msg = gr.approve(db, owner, r.id, " Câu anh sửa ", http=_google(fake))
    r, = rows(db)
    assert msg.startswith("Đã đăng") and r.status == "DA_DANG" and r.reply == "Câu anh sửa" and r.done_at
    (url, body), = fake.puts
    assert url.endswith(f"{PATH}/reviews/rev1/reply") and body == {"comment": "Câu anh sửa"}
    assert db.scalar(select(AuditLog).where(AuditLog.action == "review.google_post")).user_id == owner.id
    with pytest.raises(BusinessError):
        gr.approve(db, owner, r.id, "lần hai", http=_google(fake))
    with pytest.raises(BusinessError):
        review_replies.act(db, owner, r.id, "luu", "sửa")
    assert len(fake.puts) == 1


def test_da_co_cau_khac_tren_google_thi_khong_ghi_de(db, td, connected, owner, no_one):  # noqa: F811
    fake = FakeGoogle([review(1)])
    r = drafted(db, td, fake)
    fake.reviews = [review(1, reply="Trả lời tay")]
    assert "không ghi đè" in gr.approve(db, owner, r.id, "Câu app", http=_google(fake)) and fake.puts == []
    assert rows(db)[0].reply == "Trả lời tay" and rows(db)[0].status == "DA_DANG"


def test_tra_loi_o_noi_khac_thi_tu_dong_viec(db, td, connected, owner, no_one):  # noqa: F811
    r = drafted(db, td, FakeGoogle([review(1)]))
    pull(db, td, FakeGoogle([review(1, reply="ONE đã đăng")]))
    assert rows(db)[0].status == "DA_DANG" and rows(db)[0].reply == "ONE đã đăng" and r.done_at


def test_khach_sua_danh_gia_thi_soan_lai(db, td, connected, owner, no_one):  # noqa: F811
    drafted(db, td, FakeGoogle([review(1, "FIVE", "Tốt")]))
    pull(db, td, FakeGoogle([review(1, "ONE", "Quay lại hỏng tiếp")]))
    r, = rows(db)
    assert (r.status, r.stars, r.review_text) == ("CHO_MAY", 1, "Quay lại hỏng tiếp")
    with pytest.raises(BusinessError):        # câu cũ soạn cho chữ cũ: không đăng được nữa
        gr.approve(db, owner, r.id, "Cảm ơn 5 sao", http=_google(FakeGoogle([review(1)])))


def test_khach_vua_sua_danh_gia_thi_khong_dang_cau_cu(db, td, connected, owner, no_one):  # noqa: F811
    r = drafted(db, td, FakeGoogle([review(1, "FIVE", "Tốt")]))
    fake = FakeGoogle([review(1, "ONE", "Quay lại hỏng tiếp")])    # sửa sau lượt đọc gần nhất, người duyệt chưa thấy
    with pytest.raises(BusinessError) as exc:
        gr.approve(db, owner, r.id, "Cảm ơn 5 sao", http=_google(fake))
    db.rollback()
    row, = rows(db)
    assert exc.value.code == "REVIEW_CHANGED" and "1 sao" in exc.value.message and fake.puts == []
    assert (row.status, row.stars, row.review_text, row.reply) == ("CHO_MAY", 1, "Quay lại hỏng tiếp", "")


def test_google_tra_thieu_thi_khong_dang(db, td, connected, owner, no_one):  # noqa: F811
    r = drafted(db, td, FakeGoogle([review(1)]))
    fake = FakeGoogle([])
    with pytest.raises(BusinessError) as exc:
        gr.approve(db, owner, r.id, "x", http=_google(fake))
    db.rollback()
    assert exc.value.code == "GBP_REVIEW" and fake.puts == [] and rows(db)[0].status == "CHO_DUYET"


def test_nhan_vien_khong_tu_danh_dau_da_dang(db, td, connected, owner, no_one, make_user):  # noqa: F811
    from app.models import ClientMember
    r = drafted(db, td, FakeGoogle([review(1)]))
    staff = make_user("nhanvien", "editor")
    db.add(ClientMember(client_id=td.id, user_id=staff.id))
    db.commit()
    with pytest.raises(BusinessError) as exc:
        review_replies.act(db, staff, r.id, "da-dang", "x")
    db.rollback()
    assert exc.value.status == 403 and rows(db)[0].status == "CHO_DUYET"
    review_replies.act(db, owner, r.id, "da-dang", "x")
    assert rows(db)[0].status == "DA_DANG"


def test_da_dan_tay_thi_khong_tao_dong_hai(db, td, connected, owner, no_one):  # noqa: F811
    review_replies.add(db, owner, td.id, "Bình", "2", "Chậm  quá")
    assert pull(db, td, FakeGoogle([review(1, "TWO", "Chậm quá")])) == 0
    r, = rows(db)
    assert r.google_review_id == "rev1" and r.created_by == owner.full_name


def test_bo_qua_khong_quay_lai(db, td, connected, owner, no_one):  # noqa: F811
    fake = FakeGoogle([review(1)])
    r = drafted(db, td, fake)
    review_replies.act(db, owner, r.id, "xoa")
    pull(db, td, fake)
    assert [x.status for x in rows(db)] == ["BO_QUA"]
    assert "BO_QUA" in __import__("inspect").getsource(team_track)


@pytest.mark.parametrize("status", [429, 404, 401, 500])
def test_google_loi_khi_dang_thi_giu_cau_va_bam_lai_duoc(db, td, connected, owner, no_one, status):  # noqa: F811
    r = drafted(db, td, FakeGoogle([review(1)]))
    with pytest.raises(BusinessError) as exc:
        gr.approve(db, owner, r.id, "Câu của anh", http=_google(FakeGoogle([review(1)], put_status=status)))
    db.rollback()
    row, = rows(db)
    assert exc.value.status == 400 and row.status == "CHO_DUYET" and row.reply == "Câu của anh" and row.post_error
    assert gr.approve(db, owner, r.id, "Câu của anh", http=_google(FakeGoogle([review(1)]))).startswith("Đã đăng")


def test_quyen_ban_thu_va_dia_diem(db, td, connected, owner, no_one, make_user, monkeypatch):  # noqa: F811
    from app.models import ClientMember
    fake = FakeGoogle([review(1)])
    r = drafted(db, td, fake)
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):                 # chưa được giao khách
        gr.approve(db, staff, r.id, "x", http=_google(fake))
    db.rollback()
    db.add(ClientMember(client_id=td.id, user_id=staff.id))
    db.commit()
    with pytest.raises(BusinessError) as exc:
        gr.approve(db, staff, r.id, "x", http=_google(fake))
    assert exc.value.status == 403
    db.rollback()
    connected.location_name = "locations/10"
    db.commit()
    with pytest.raises(BusinessError) as exc:
        gr.approve(db, owner, r.id, "x", http=_google(fake))
    assert exc.value.code == "LOCATION" and fake.puts == []


def test_google_hong_nhan_moi_ngay_mot_lan(db, td, connected, no_one):  # noqa: F811
    def hong(req):
        raise httpx.ConnectError("x")
    for hours in (0, 1, 23, 25, 26, 49):
        with pytest.raises(BusinessError):
            gr.pull(db, td, http=httpx.Client(transport=httpx.MockTransport(hong)), now=NOW + timedelta(hours=hours))
    assert [e.topic for e in db.scalars(select(OutboxEvent))] == ["GOOGLE_LOI"] * 2
    pull(db, td, FakeGoogle([]), NOW + timedelta(hours=50))
    assert "loi" not in gr.state(db, td.id)


def test_luot_gio_chay_khong_can_one_va_app_quan_ly(db, td, connected, no_one, monkeypatch):  # noqa: F811
    called = []
    monkeypatch.setattr(gr, "run", lambda session: called.append(1))
    monkeypatch.setattr(get_settings(), "erp_api_key", "")
    n8n_api.erp_sync(db)
    assert called == [1]


def test_run_mot_khach_loi_khong_chan(db, td, connected, no_one, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gr, "pull", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    assert gr.run(db) == 0


def test_man_hinh(browser, db, td, connected, owner, no_one, monkeypatch):  # noqa: F811
    fake = FakeGoogle([review(1, "TWO", "Chậm")])
    r = drafted(db, td, fake)
    real = gr.gbp.Api
    monkeypatch.setattr(gr.gbp, "Api", lambda http=None: real(http or _google(fake)))
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/danh-gia"
    text = browser.get(page).text
    assert "Duyệt và đăng lên Google" in text and "Bỏ qua, không trả lời" in text and "Lấy đánh giá mới ngay" in text
    assert browser.submit(page + "/lay-moi", {}, page=page).status_code == 303
    res = browser.submit(page + "/tra-loi", {"id": r.id, "do": "duyet-dang", "reply": "Câu duyệt"}, page=page)
    assert res.status_code == 303 and len(fake.puts) == 1 and rows(db)[0].status == "DA_DANG"
    text = browser.get(page).text
    assert "Duyệt và đăng lên Google</button>" not in text and "Máy soạn lại" not in text


# ---------- ONE tắt / treo ----------

def test_one_hong_nhan_toi_da_mot_lan_mot_ngay(db):
    t = datetime(2026, 12, 30, 0, 0, tzinfo=timezone.utc)   # 7:00 giờ Việt Nam
    said = [one_notice.daily(db, ["Không gọi được ONE.", "Không gọi được ONE."], t + timedelta(hours=h)) for h in range(48)]
    assert [h for h, s in enumerate(said) if s] == [2, 25] and said[2].count("Không gọi được ONE.") == 1   # 9:00 hôm nay, 8:00 hôm sau
    assert one_notice.daily(db, [], t) == ""
    assert one_notice.daily(db, ["x"], t + timedelta(hours=49)) == "" and one_notice.daily(db, ["x"], t + timedelta(hours=51))


def test_one_treo_chi_cho_mot_lan(monkeypatch):
    monkeypatch.setitem(one_http._rest, "until", 0.0)
    calls, clock = [], [1000.0]
    monkeypatch.setattr(one_http.clock, "monotonic", lambda: clock[0])

    def treo(req):
        calls.append(1)
        raise httpx.ReadTimeout("x")
    http = one_http.OneClient(base_url="http://one", transport=httpx.MockTransport(treo))
    for _ in range(6):
        with pytest.raises(httpx.HTTPError):
            http.get("/a")
    assert len(calls) == 1
    clock[0] += one_http.REST + 1
    with pytest.raises(httpx.HTTPError):
        http.get("/a")
    assert len(calls) == 2
    monkeypatch.setitem(one_http._rest, "until", 0.0)

    def tat(req):
        calls.append(1)
        raise httpx.ConnectError("x")
    http = one_http.OneClient(base_url="http://one", transport=httpx.MockTransport(tat))
    for _ in range(3):                                      # tắt hẳn: từ chối ngay, không cần nghỉ
        with pytest.raises(httpx.HTTPError):
            http.get("/a")
    assert len(calls) == 5


def test_moi_cong_goi_one_dung_chung_cau_chi(td):  # noqa: F811
    from app import one_inquiries, one_reviews, one_tasks, one_work
    for make in (one_sync._client, one_inquiries._client, one_reviews._one,
                 one_tasks._client, one_work._client):
        with make() as c:
            assert isinstance(c, one_http.OneClient) and c.headers["Authorization"].startswith("Bearer one_app_")
