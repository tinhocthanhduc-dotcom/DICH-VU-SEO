"""Đọc khách hỏi từ ONE (cổng chỉ đọc /feeds/inquiries), gắn chiến dịch theo mã khách đọc và gắn đơn đầu (11/12/2026)."""
from datetime import datetime, timezone

import httpx
import pytest

from app import campaigns, erp_sync, leads, one_sync
from app import products as psvc
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import ErpOrder, Lead, SyncState
from tests.test_dong_bo_erp import FakeErp, FakeList, order

KEY = "k" * 40


def item(iid="11111111-1111-4111-8111-111111111111", **kw):
    base = {"id": iid, "received_at": "2027-01-12T09:00:00+07:00", "changed_at": "2027-01-12T09:00:00+07:00",
            "source": "zalo", "campaign_code": None, "stage": "new", "first_order": None}
    return {**base, **kw}


class FakeOne:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/feeds/inquiries"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        self.calls.append(dict(request.url.params))
        if not self.pages:
            return httpx.Response(200, json={"inquiries": [], "next": None, "more": False})
        rows, more = self.pages.pop(0)
        nxt = {"since": rows[-1]["changed_at"], "after": rows[-1]["id"]} if rows else None
        return httpx.Response(200, json={"inquiries": rows, "next": nxt, "more": more})


def _http(fake, base="http://one-api:8000", key=KEY):
    return httpx.Client(base_url=base, transport=httpx.MockTransport(fake), headers={"Authorization": f"Bearer {key}"})


def _erp_http(fake):
    return httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": "Bearer tdai_test"})


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_api_key", "tdai_test")
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    db.query(SyncState).filter(SyncState.key.in_(["one:inquiries", f"erp:orders:{c.id}"])).delete()
    db.commit()
    return c


@pytest.fixture
def camp(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X", "model": "136X",
                                            "sale_price": "1250000"})
    c = campaigns.create(db, owner, td.id, {"name": "136X", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                            "end_date": "2027-02-07", "ref_code": "TD136X"},
                         FakeList({"product_ids": [str(p.id)]}))
    campaigns.save_plan(db, owner, c.id, {"message": "x", "schedule": "Tuần 1 | Web | Bài"})
    campaigns.approve_plan(db, owner, c.id)
    return c


def test_tat_khi_chua_co_khoa(db, owner, td, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", "")
    assert not one_sync.enabled() and not one_sync.manual_off(td)
    with pytest.raises(BusinessError):
        one_sync.run(db)
    # Chưa nối ONE thì vẫn ghi tay như cũ.
    assert leads.record(db, owner, td.id, {"channel": "ZALO"}).code.startswith("L-")


def test_ban_thu_khong_doc_one(db, td, monkeypatch):
    monkeypatch.setattr(get_settings(), "env", "staging")
    assert not one_sync.enabled()
    with pytest.raises(BusinessError):
        one_sync.run(db)


def test_doc_khach_hoi_gan_chien_dich_theo_ma(db, owner, td, camp):
    fake = FakeOne([([item(campaign_code="TD136X", source="google_maps"),
                      item(iid="22222222-2222-4222-8222-222222222222", source="referral", stage="lost",
                           changed_at="2027-01-12T10:00:00+07:00")], False)])
    res = one_sync.run(db, http=_http(fake))
    assert (res.new, res.updated, res.linked) == (2, 0, 0)
    rows = {x.ext_id: x for x in db.query(Lead).filter_by(client_id=td.id, source_system="ONE")}
    a = rows["11111111-1111-4111-8111-111111111111"]
    assert (a.channel, a.campaign_id, a.code_heard, a.status, a.need, a.taken_by) == \
        ("MAPS", camp.id, "TD136X", "MOI", "", "ONE")
    assert a.evidence in ("MA_CD", "MA_GIOI_THIEU")
    b = rows["22222222-2222-4222-8222-222222222222"]
    assert (b.channel, b.campaign_id, b.status) == ("GIOI_THIEU", None, "KHONG_MUA")
    st = db.get(SyncState, "one:inquiries").value
    assert st["since"] == "2027-01-12T10:00:00+07:00" and st["after"] == "22222222-2222-4222-8222-222222222222"
    # Lượt sau gửi đúng con trỏ, không tạo dòng mới.
    fake2 = FakeOne([])
    one_sync.run(db, http=_http(fake2))
    assert fake2.calls[0]["since"] == "2027-01-12T10:00:00+07:00"
    assert db.query(Lead).filter_by(client_id=td.id).count() == 2


def test_nhieu_trang(db, td):
    rows = [item(iid=f"{i:08d}-0000-4000-8000-000000000000", changed_at=f"2027-01-12T09:{i:02d}:00+07:00")
            for i in range(3)]
    fake = FakeOne([(rows[:2], True), (rows[2:], False)])
    assert one_sync.run(db, http=_http(fake)).new == 3
    assert fake.calls[1]["after"] == rows[1]["id"]


def test_don_dau_quy_ve_chien_dich(db, owner, td, camp):
    erp_sync.run(db, owner, http=_erp_http(FakeErp([order(id=21, number="DB-0021", lead_source=None)])))
    o = db.query(ErpOrder).filter_by(client_id=td.id, ext_id="DB-0021").one()
    assert o.attribution.level == "D_CHUA_RO"
    first = {"external_id": "21", "ordered_at": "2027-01-13T10:00:00+07:00", "source_kind": "postgres_ro",
             "customer_was_new": True}
    fake = FakeOne([([item(campaign_code="td136x", stage="won", first_order=first)], False)])
    res = one_sync.run(db, http=_http(fake))
    assert res.linked == 1
    lead = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    assert (lead.erp_order_id, lead.status) == ("DB-0021", "DA_MUA")
    db.refresh(o)
    assert o.attribution.level == "A_TRUC_TIEP" and o.attribution.campaign_id == camp.id


def test_don_chua_dong_bo_thi_gan_sau(db, owner, td, camp):
    first = {"external_id": "31", "ordered_at": "2027-01-13T10:00:00+07:00", "source_kind": "postgres_ro",
             "customer_was_new": True}
    one_sync.run(db, http=_http(FakeOne([([item(campaign_code="TD136X", stage="won", first_order=first)], False)])))
    lead = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    assert lead.erp_order_id == "DON:31"
    erp_sync.run(db, owner, http=_erp_http(FakeErp([order(id=31, number="DB-0031", lead_source=None)])))
    res = one_sync.run(db, http=_http(FakeOne([])))
    db.refresh(lead)
    assert res.linked == 1 and lead.erp_order_id == "DB-0031"
    o = db.query(ErpOrder).filter_by(client_id=td.id, ext_id="DB-0031").one()
    assert o.attribution.campaign_id == camp.id


def test_don_tu_nguon_khac_khong_gan(db, td):
    first = {"external_id": "9", "ordered_at": "2027-01-13T10:00:00+07:00", "source_kind": "kiotviet",
             "customer_was_new": True}
    one_sync.run(db, http=_http(FakeOne([([item(stage="won", first_order=first)], False)])))
    assert db.query(Lead).filter_by(client_id=td.id).one().erp_order_id == ""


def test_loi_one_khong_ghi_gi(db, td):
    def refuse(request):
        return httpx.Response(401)
    with pytest.raises(BusinessError) as e:
        one_sync.run(db, http=_http(refuse))
    assert "ONE_FEED_KEY" in e.value.message
    assert db.query(Lead).count() == 0 and db.get(SyncState, "one:inquiries") is None


def test_da_noi_one_thi_tat_ghi_tay(db, owner, td):
    assert one_sync.manual_off(td)
    with pytest.raises(BusinessError) as e:
        leads.record(db, owner, td.id, {"channel": "ZALO"})
    assert "ONE" in e.value.message
    with pytest.raises(BusinessError):
        leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC"})
    # Khách ngoài (không nhận dữ liệu ERP/ONE) vẫn ghi tay được.
    other = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="SEO_DIA_PHUONG", weekly_posts="1"))
    assert leads.record(db, owner, other.id, {"channel": "ZALO"}).client_id == other.id


def test_trang_khach_hoi_an_form(browser, owner, db, td):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/khach-hoi")
    assert r.status_code == 200 and "Khách hỏi ghi ở ONE" in r.text and "Ghi khách hỏi mới" not in r.text
    r = browser.get(f"/khach-hang/{td.id}/ghi-goi", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/khach-hoi")


def test_thoi_gian(db, td):
    one_sync.run(db, http=_http(FakeOne([([item(received_at="2027-01-12T09:30:00+07:00")], False)])))
    lead = db.query(Lead).one()
    assert lead.at == datetime(2027, 1, 12, 2, 30, tzinfo=timezone.utc)


def test_cong_n8n_doc_ca_one(db, owner, td, camp, browser, monkeypatch):
    monkeypatch.setattr(erp_sync, "_client", lambda: _erp_http(FakeErp([order(id=41, number="DB-0041", lead_source=None)])))
    first = {"external_id": "41", "ordered_at": "2027-01-13T10:00:00+07:00", "source_kind": "postgres_ro",
             "customer_was_new": True}
    monkeypatch.setattr(one_sync, "_client",
                        lambda: _http(FakeOne([([item(campaign_code="TD136X", stage="won", first_order=first)], False)])))
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    from app import one_tasks
    sent = []
    monkeypatch.setattr(one_tasks, "run", lambda session: sent.append(1) or {})  # gửi việc chờ: tests/test_viec_gui_one.py
    from app import one_work
    monkeypatch.setattr(one_work, "run", lambda session, owner: {})  # việc ONE giao + kết quả: tests/test_viec_one_giao.py
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is False and sent == [1]
    db.expire_all()
    o = db.query(ErpOrder).filter_by(client_id=td.id, ext_id="DB-0041").one()
    assert o.attribution.campaign_id == camp.id
    # ONE lỗi: lượt ERP vẫn xong, n8n nhắn một dòng.
    monkeypatch.setattr(one_sync, "_client", lambda: _http(lambda request: httpx.Response(404)))
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is True and "ONE" in out["tin"]


def test_nut_dong_bo_doc_ca_one(db, owner, td, browser, monkeypatch):
    monkeypatch.setattr(erp_sync, "_client", lambda: _erp_http(FakeErp([])))
    monkeypatch.setattr(one_sync, "_client", lambda: _http(FakeOne([([item()], False)])))
    from app import one_tasks
    tasks = lambda request: httpx.Response(200, json={"opened": 2, "kept": 0, "closed": 0, "open": 2})  # noqa: E731
    monkeypatch.setattr(one_tasks, "_client", lambda: _http(tasks))
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/don-hang"
    r = browser.submit(f"{page}/dong-bo", {}, page=page)
    text = browser.get(r.headers["location"]).text
    assert r.status_code == 303 and "Khách hỏi từ ONE: mới 1" in text and "Việc gửi ONE: đang mở 2" in text


def test_hai_luot_cung_luc_khong_ghi_trung(db, engine, td):
    """Review #183 L1: lượt n8n và nút bấm tay chạy cùng lúc: lượt sau dừng, không ghi trùng."""
    from sqlalchemy import text
    with engine.connect() as other:
        with other.begin():
            assert other.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": one_sync.LOCK})
            with pytest.raises(BusinessError) as e:
                one_sync.run(db, http=_http(FakeOne([([item()], False)])))
            assert e.value.code == "BUSY"
    assert db.query(Lead).count() == 0
    assert one_sync.run(db, http=_http(FakeOne([([item()], False)]))).new == 1
    assert one_sync.run(db, http=_http(FakeOne([([item()], False)]))).new == 0  # đọc lại: cập nhật, không thêm


@pytest.mark.parametrize("reply", [
    httpx.Response(200, text="<html>"),
    httpx.Response(200, json=[]),
    httpx.Response(200, json={"inquiries": "x"}),
    httpx.Response(200, json={"inquiries": [], "next": "x", "more": False}),
    httpx.Response(200, json={"inquiries": [1], "next": None, "more": False}),
    httpx.Response(200, json={"inquiries": [{"source": "zalo"}], "next": None, "more": False}),
    httpx.Response(200, json={"inquiries": [item(received_at="hôm qua")], "next": None, "more": False}),
    httpx.Response(200, json={"inquiries": [item(received_at="2027-01-12T09:00:00")], "next": None, "more": False}),
])
def test_du_lieu_hong_bao_loi_gon(db, td, reply):
    """Review #183 L2: ONE trả dữ liệu hỏng thì báo lỗi gọn (không 500), không ghi gì."""
    with pytest.raises(BusinessError) as e:
        one_sync.run(db, http=_http(lambda request: reply))
    assert e.value.code == "ONE_ERROR"
    assert db.query(Lead).count() == 0 and db.get(SyncState, "one:inquiries") is None


def test_don_dau_sai_kieu_bo_qua(db, td):
    one_sync.run(db, http=_http(FakeOne([([item(stage="won", first_order="41")], False)])))
    assert db.query(Lead).one().erp_order_id == ""


def test_n8n_van_nhan_tin_khi_one_tra_du_lieu_hong(db, owner, td, browser, monkeypatch):
    monkeypatch.setattr(erp_sync, "_client", lambda: _erp_http(FakeErp([])))
    monkeypatch.setattr(one_sync, "_client", lambda: _http(lambda request: httpx.Response(200, text="<html>")))
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    r = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"})
    assert r.status_code == 200
    out = r.json()
    assert out["ok"] is True and out["co_tin"] is True and "không đọc được" in out["tin"]


def test_nguon_kenh_noi_dung_moi_cua_one(db, td):
    """ONE-162: ONE thêm nguồn zalo_oa, tiktok, youtube; app ghi đúng kênh, không rơi vào Khác."""
    rows = [item(iid=f"{i:08d}-0000-4000-8000-00000000000{i}", changed_at=f"2027-01-12T09:{i:02d}:00+07:00", source=s)
            for i, s in enumerate(("zalo_oa", "tiktok", "youtube"))]
    assert one_sync.run(db, http=_http(FakeOne([(rows, False)]))).new == 3
    got = {lead.ext_id: lead.channel for lead in db.query(Lead).filter_by(source_system="ONE")}
    assert [got[r["id"]] for r in rows] == ["ZALO", "TIKTOK", "YOUTUBE"]


def test_da_noi_one_thi_tat_dan_danh_gia(db, owner, td):
    """ADR-0009 ONE chỗ chồng 4: trả lời đánh giá duyệt ở ONE, app không nhận dán tay nữa (khách ngoài vẫn dán được)."""
    from app import review_replies
    with pytest.raises(BusinessError) as e:
        review_replies.add(db, owner, td.id, "An", "5", "Tốt")
    assert e.value.code == "ONE_REVIEWS" and "ONE" in e.value.message
    other = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="SEO_DIA_PHUONG", weekly_posts="1"))
    assert review_replies.add(db, owner, other.id, "An", "5", "Tốt").client_id == other.id


def test_trang_danh_gia_an_form_dan(browser, owner, db, td):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/danh-gia")
    assert r.status_code == 200 and "Trả lời đánh giá duyệt ở ONE" in r.text and "Nhờ máy soạn trả lời" not in r.text
