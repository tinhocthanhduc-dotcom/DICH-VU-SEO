"""Đọc khách hỏi từ ONE (cổng chỉ đọc /feeds/inquiries), gắn chiến dịch theo mã khách đọc và gắn đơn đầu (11/12/2026)."""
from datetime import datetime, timedelta, timezone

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
    assert not one_sync.enabled() and not one_sync.linked(td)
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


def test_noi_one_van_ghi_tay_trong_app(db, owner, td):
    """29/12/2026: app chạy độc lập, nối ONE hay ONE tắt đều ghi khách hỏi và cuộc gọi trong app được."""
    assert one_sync.linked(td)
    assert leads.record(db, owner, td.id, {"channel": "ZALO"}).client_id == td.id
    assert leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC"}).channel == "MAPS"


def _by_hand(db, owner, td, minute=0, **form):
    at = datetime(2027, 1, 12, 2, minute, tzinfo=timezone.utc)   # 09:00 giờ VN + minute
    return leads.record(db, owner, td.id, {"channel": "ZALO", "need": "hỏi mực 136X", **form}, now=at)


def test_ghi_ca_hai_noi_cung_ma_thi_gop_mot_dong(db, owner, td, camp):
    lead = _by_hand(db, owner, td, 10, code_heard="TD136X")
    leads.set_status(db, owner, lead.id, "DA_BAO_GIA", "BG-1", "")
    res = one_sync.run(db, http=_http(FakeOne([([item(campaign_code="TD136X")], False)])))
    assert (res.new, res.updated) == (0, 1)
    db.expire_all()
    row = db.query(Lead).filter_by(client_id=td.id).one()
    assert (row.id, row.source_system, row.ext_id) == (lead.id, "ONE", item()["id"])
    # Giữ điều người đã ghi trong app, không kéo trạng thái lùi về "Mới".
    assert (row.need, row.status, row.erp_quote_id, row.campaign_id) == ("hỏi mực 136X", "DA_BAO_GIA", "BG-1", camp.id)
    one_sync.run(db, http=_http(FakeOne([([item(stage="won")], False)])))
    db.expire_all()
    assert db.query(Lead).filter_by(client_id=td.id).one().status == "DA_MUA"


@pytest.mark.parametrize("minute,channel", [(16, "ZALO"), (5, "DIEN_THOAI")])
def test_khac_gio_hoac_khac_kenh_la_hai_khach(db, owner, td, camp, minute, channel):
    _by_hand(db, owner, td, minute, channel=channel, code_heard="TD136X")
    assert one_sync.run(db, http=_http(FakeOne([([item(campaign_code="TD136X")], False)]))).new == 1
    assert db.query(Lead).filter_by(client_id=td.id).count() == 2


def test_hai_khach_one_khong_gop_chung_mot_dong_app(db, owner, td, camp):
    _by_hand(db, owner, td, 1, code_heard="TD136X")
    two = [item(campaign_code="TD136X"), item(iid="22222222-2222-4222-8222-222222222222", campaign_code="TD136X",
                                              changed_at="2027-01-12T09:02:00+07:00")]
    assert one_sync.run(db, http=_http(FakeOne([(two, False)]))).new == 1
    assert db.query(Lead).filter_by(client_id=td.id).count() == 2


def test_khong_ma_thi_khong_doan_ma_cho_nguoi_gop(browser, db, owner, td, camp):
    """Khách A gọi 9:12 ghi ở app, khách B 9:00 ghi ở ONE: không được mất ai. Người xem thấy trùng thật thì bấm gộp."""
    now = datetime.now(timezone.utc)
    mine = leads.record(db, owner, td.id, {"channel": "ZALO", "need": "hỏi mực"}, now=now)
    leads.set_status(db, owner, mine.id, "DA_BAO_GIA", "BG-9", "")
    one_sync.run(db, http=_http(FakeOne([([item(received_at=now.isoformat(), campaign_code="TD136X", stage="won")], False)])))
    one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    assert db.query(Lead).filter_by(client_id=td.id).count() == 2 and one_sync.maybe_same(db, td)[one.id].id == mine.id
    one.campaign_id, one.evidence = camp.id, "MA_CD"
    db.commit()
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/khach-hoi").text
    assert f"Có thể trùng {mine.code}" in page
    import re
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    r = browser.post(f"/khach-hoi/{one.id}/gop", data={"csrf": csrf, "vao": str(mine.id)}, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    row = db.query(Lead).filter_by(client_id=td.id).one()
    assert (row.id, row.source_system, row.ext_id, row.need, row.status, row.erp_quote_id) == \
        (mine.id, "ONE", item()["id"], "hỏi mực", "DA_MUA", "BG-9")
    assert row.campaign_id == camp.id                       # ONE bổ sung chiến dịch còn thiếu
    one_sync.run(db, http=_http(FakeOne([([item(received_at=now.isoformat())], False)])))
    assert db.query(Lead).filter_by(client_id=td.id).count() == 1   # lượt đọc sau không tạo lại dòng đã gộp


def test_one_ve_truoc_nguoi_ghi_sau_cung_ma(db, owner, td, camp):
    one_sync.run(db, http=_http(FakeOne([([item(campaign_code="TD136X", stage="quoted")], False)])))
    lead = _by_hand(db, owner, td, 8, code_heard="TD136X")
    row = db.query(Lead).filter_by(client_id=td.id).one()
    assert (row.id, row.ext_id, row.need, row.status) == (lead.id, item()["id"], "hỏi mực 136X", "DA_BAO_GIA")


@pytest.mark.parametrize("stage", ["quoted", "lost", "new"])
def test_one_khong_keo_lui_da_mua(db, owner, td, camp, stage):
    lead = _by_hand(db, owner, td, 1, code_heard="TD136X")
    leads.set_status(db, owner, lead.id, "DA_MUA", "", "DB-1")
    one_sync.run(db, http=_http(FakeOne([([item(campaign_code="TD136X", stage=stage)], False)])))
    db.expire_all()
    row = db.query(Lead).filter_by(client_id=td.id).one()
    assert (row.status, row.erp_order_id, row.source_system) == ("DA_MUA", "DB-1", "ONE")


def _messenger(db, td, conv, minute, mid):
    from app import facebook_messages
    from app.models import FacebookMessage
    at = datetime(2027, 1, 12, 2, minute, tzinfo=timezone.utc)
    row = FacebookMessage(client_id=td.id, conv_id=conv, psid=f"u-{conv}", last_mid=mid, message="hỏi mực", received_at=at)
    db.add(row)
    db.flush()
    facebook_messages._lead(db, td.id, row, at)
    db.commit()
    return row


@pytest.mark.parametrize("one_first", [True, False])
def test_khach_messenger_khong_dem_hai_lan(db, owner, td, one_first):
    """ONE bật nguồn Messenger cũng gửi cuộc đó về (source facebook): bên nào về trước cũng chỉ một dòng."""
    feed = lambda: one_sync.run(db, http=_http(FakeOne([([item(source="facebook", received_at="2027-01-12T09:01:00+07:00")], False)])))  # noqa: E731
    if one_first:
        feed()
    first = _messenger(db, td, "t_1", 1, "m1")
    if not one_first:
        feed()
    assert db.query(Lead).filter_by(client_id=td.id).count() == 1
    assert _messenger(db, td, "t_1", 30, "m2").lead_id == first.lead_id      # khách nhắn tiếp: vẫn khách hỏi cũ
    _messenger(db, td, "t_2", 2, "m3")                                       # khách khác nhắn gần giờ: dòng riêng
    assert db.query(Lead).filter_by(client_id=td.id).count() == 2


ONE_ID = "33333333-3333-4333-8333-333333333333"


def _feed(db, *rows):
    return one_sync.run(db, http=_http(FakeOne([(list(rows), False)])))


def _codes(db, td):
    db.expire_all()
    return sorted(x.code for x in db.query(Lead).filter_by(client_id=td.id))


@pytest.mark.parametrize("by_hand", [False, True])
def test_gop_xong_van_ghi_tiep_duoc_ca_bon_duong(db, owner, td, camp, by_hand):
    """Gộp làm mất một dòng: số kế tiếp không được trùng số đã có, cũng không dùng lại số của dòng đã gộp."""
    _feed(db, item(campaign_code=None if by_hand else "TD136X"))                  # 0001 của ONE
    mine = _by_hand(db, owner, td, 5, code_heard="" if by_hand else "TD136X")     # 0002, tự gộp khi cùng mã
    if by_hand:
        one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
        one_sync.merge_by_hand(db, owner, one.id, mine.id)
    assert _codes(db, td) == ["L-2701-0002"]
    at = datetime(2027, 1, 13, 2, 0, tzinfo=timezone.utc)
    leads.record(db, owner, td.id, {"channel": "ZALO", "need": "a"}, now=at)
    leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC"}, now=at)
    assert _feed(db, item(iid=ONE_ID, received_at="2027-01-14T09:00:00+07:00")).new == 1
    _messenger(db, td, "t_9", 50, "m9")
    assert _codes(db, td) == [f"L-2701-000{n}" for n in (2, 3, 4, 5, 6)]


def test_gop_dong_cuoi_khong_dung_lai_so(db, owner, td):
    mine = _by_hand(db, owner, td, 1)
    _feed(db, item())                                                             # 0002 của ONE, dòng cuối
    one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    one_sync.merge_by_hand(db, owner, one.id, mine.id)
    assert _by_hand(db, owner, td, 40).code == "L-2701-0003"


def test_trung_so_voi_nguoi_ghi_cung_luc_thi_lay_so_sau(db, owner, td, monkeypatch):
    _by_hand(db, owner, td, 1)
    real, tries = leads._next_code, []

    def stale(session, client_id, at):
        tries.append(1)
        return "L-2701-0001" if len(tries) == 1 else real(session, client_id, at)
    monkeypatch.setattr(leads, "_next_code", stale)
    assert _feed(db, item()).new == 1
    assert _codes(db, td) == ["L-2701-0001", "L-2701-0002"] and len(tries) == 2


def test_gop_tay_dong_dang_gan_cuoc_messenger(db, owner, td):
    """Cuộc Messenger đang dùng dòng ONE: gộp xong khách nhắn tiếp vẫn là khách hỏi cũ."""
    _feed(db, item(source="facebook"))
    row = _messenger(db, td, "t_1", 1, "m1")
    mine = _by_hand(db, owner, td, 6, channel="FACEBOOK")
    one_sync.merge_by_hand(db, owner, row.lead_id, mine.id)
    db.expire_all()
    assert row.lead_id == mine.id and _messenger(db, td, "t_1", 30, "m2").lead_id == mine.id


def test_messenger_cach_qua_5_phut_thi_nhac_co_the_trung(db, owner, td):
    now = datetime(2027, 1, 12, 4, 0, tzinfo=timezone.utc)
    row = _messenger(db, td, "t_1", 7, "m1")
    assert _feed(db, item(source="facebook")).new == 1                            # quá 5 phút: không tự gộp
    one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    assert one_sync.maybe_same(db, td, now)[one.id].id == row.lead_id
    one_sync.merge_by_hand(db, owner, one.id, row.lead_id)
    db.expire_all()
    left = db.query(Lead).filter_by(client_id=td.id).one()
    assert (left.id, left.channel) == (row.lead_id, "MESSENGER")
    _feed(db, item(source="facebook", stage="quoted"))
    db.expire_all()
    assert (left.channel, left.status) == ("MESSENGER", "DA_BAO_GIA")              # giữ kênh app đã ghi


@pytest.mark.parametrize("form", [{"code_heard": ""}, {"code_heard": "TD136X", "channel": "DIEN_THOAI"}])
def test_one_ve_truoc_khac_ma_hoac_khac_kenh_thi_khong_tu_gop(db, owner, td, camp, form):
    _feed(db, item(campaign_code="TD136X"))
    _by_hand(db, owner, td, 5, **form)
    assert len(_codes(db, td)) == 2


def test_gop_tay_giu_don_va_trang_thai_nguoi_da_ghi(db, owner, td):
    mine = _by_hand(db, owner, td, 1)
    leads.set_status(db, owner, mine.id, "DA_MUA", "", "DB-1")
    first = {"external_id": "77", "ordered_at": "2027-01-13T10:00:00+07:00", "source_kind": "postgres_ro", "customer_was_new": True}
    _feed(db, item(stage="quoted", first_order=first))
    one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    one_sync.merge_by_hand(db, owner, one.id, mine.id)
    db.expire_all()
    assert (mine.status, mine.erp_order_id) == ("DA_MUA", "DB-1")


def test_one_thay_da_mua_thi_thang_khong_mua(db, owner, td, camp):
    lead = _by_hand(db, owner, td, 1, code_heard="TD136X")
    leads.set_status(db, owner, lead.id, "KHONG_MUA", "", "")
    _feed(db, item(campaign_code="TD136X", stage="won"))
    db.expire_all()
    assert lead.status == "DA_MUA"


def test_gop_tay_chan_hai_dong_khong_the_la_mot_khach(db, owner, td):
    other = create_client(db, owner, ClientInput(name="Khách khác", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    _feed(db, item())
    one = db.query(Lead).filter_by(client_id=td.id, source_system="ONE").one()
    at = datetime(2027, 1, 12, 2, 1, tzinfo=timezone.utc)
    wrong = [_by_hand(db, owner, td, 1, channel="DIEN_THOAI"), _by_hand(db, owner, td, 16),
             leads.record(db, owner, other.id, {"channel": "ZALO", "need": "x"}, now=at)]
    for mine in wrong:
        with pytest.raises(BusinessError) as e:
            one_sync.merge_by_hand(db, owner, one.id, mine.id)
        assert e.value.code == "BAD_MERGE"
    assert len(_codes(db, td)) == 3


def test_trang_khach_hoi_luon_co_form(browser, owner, db, td):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/khach-hoi")
    assert r.status_code == 200 and "data-one-khach-hoi" in r.text and "Ghi khách hỏi mới" in r.text
    assert browser.get(f"/khach-hang/{td.id}/ghi-goi", follow_redirects=False).status_code == 200
    assert "Ghi cuộc gọi" in browser.get("/dieu-hanh").text


def test_thoi_gian(db, td):
    one_sync.run(db, http=_http(FakeOne([([item(received_at="2027-01-12T09:30:00+07:00")], False)])))
    lead = db.query(Lead).one()
    assert lead.at == datetime(2027, 1, 12, 2, 30, tzinfo=timezone.utc)


def _hong_du_lau(monkeypatch):
    """Coi như ONE đã hỏng đủ lâu và đang trong giờ thức (one_notice chờ 2 giờ, chỉ nhắn 8:00–20:59)."""
    from app import one_notice
    monkeypatch.setattr(one_notice, "FAIL_AFTER", timedelta(0))
    monkeypatch.setattr(one_notice, "HOURS", range(24))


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
    # ONE lỗi: lượt ERP vẫn xong, chưa nhắn ngay; hỏng đủ lâu thì nhắn một dòng, lượt sau trong ngày im (30/12/2026).
    monkeypatch.setattr(one_sync, "_client", lambda: _http(lambda request: httpx.Response(404)))
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is False
    _hong_du_lau(monkeypatch)
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is True and "ONE" in out["tin"]
    out = browser.post("/n8n/dong-bo-erp", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["ok"] is True and out["co_tin"] is False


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
    _hong_du_lau(monkeypatch)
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

