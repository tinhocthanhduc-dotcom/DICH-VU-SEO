"""Nhận việc ONE giao thành chiến dịch nháp, gửi kết quả tháng về ONE (12/12/2026)."""
import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app import campaign_ai, one_work
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import Attribution, Campaign, ErpOrder, Lead, Publication

KEY = "one_app_" + "k" * 43
TODAY = date(2027, 1, 12)
BRIEF = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    return c


def brief(**kw):
    return {"id": BRIEF, "kind": "campaign", "title": "Đẩy bán mực HP 12A", "products": "Mực HP 12A",
            "note": "Khách quanh Bình Tân", "goal_inquiries": 20, "goal_orders": 5, "budget_minor": 500000,
            "start_on": "2027-01-10", "due_on": "2027-01-31", "status": "sent", "app_ref": None} | kw


# ONE (connected_apps_api.ResultItem, extra="forbid") chỉ nhận đúng các trường này; thừa trường → 422 cả lượt (16/12/2026).
RESULT_KEYS = {"id", "kind", "title", "month", "brief_id", "metrics"}


def one_result_error(body):
    """Lỗi 422 kiểu ONE nếu thân gửi /ext/v1/results có trường lạ hoặc quá 20 số một dòng, không thì None."""
    if set(body) - {"months", "items"}:
        return [{"loc": ["body", sorted(set(body) - {"months", "items"})[0]], "type": "extra_forbidden"}]
    for i, item in enumerate(body["items"]):
        extra = set(item) - RESULT_KEYS
        if extra:
            return [{"loc": ["body", "items", i, sorted(extra)[0]], "type": "extra_forbidden"}]
        if len(item.get("metrics") or {}) > 20:
            return [{"loc": ["body", "items", i, "metrics"], "type": "too_long"}]
    return None


class FakeOne:
    def __init__(self, briefs=None, accept=200, results=200, state=200):
        self.briefs, self.accept, self.results, self.state = briefs or [], accept, results, state
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        if request.url.path == "/ext/v1/briefs":
            return httpx.Response(200, json={"briefs": self.briefs})
        if request.url.path.endswith("/accept"):
            return httpx.Response(self.accept, json={"status": "accepted"})
        if request.url.path.endswith("/state"):
            if set(body) != {"state"} or body["state"] not in ("planning", "running", "paused", "ended", "reviewed"):
                return httpx.Response(422, json={"detail": "state"})
            return httpx.Response(self.state, json={"state": body["state"]})
        if request.url.path == "/ext/v1/results":
            bad = one_result_error(body)
            if bad:
                return httpx.Response(422, json={"detail": bad})
            return httpx.Response(self.results, json={"months": body["months"], "items": len(body["items"])})
        return httpx.Response(404)


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {KEY}"})


@pytest.fixture
def no_ai(monkeypatch):
    asked = []
    monkeypatch.setattr(campaign_ai, "request", lambda session, user, cid, **k: asked.append(cid))
    return asked


def test_viec_giao_thanh_chien_dich_nhap(db, td, owner, no_ai):
    fake = FakeOne([brief(), brief(id="22222222-2222-4333-8444-555555555555", status="accepted", app_ref="C-1")])
    out = one_work.run(db, owner, _http(fake), TODAY)
    assert out["moi"] == 1 and out["da_nhan"] == 2
    c = db.query(Campaign).one()
    assert c.status == "NHAP" and c.auto["one_brief"] == BRIEF and c.kpi == {"khach_hoi": 20, "don": 5}
    assert c.start_date == TODAY and c.end_date == date(2027, 1, 31)  # không bắt đầu trong quá khứ
    assert "Mực HP 12A" in c.note and "500.000đ" in c.note and no_ai == [c.id]
    accepts = [x for x in fake.calls if x[1].endswith("/accept")]
    assert accepts == [("POST", f"/ext/v1/briefs/{BRIEF}/accept", {"app_ref": c.code})]
    # Lượt sau ONE vẫn ghi "sent" (vd. báo nhận lỗi): không tạo chiến dịch thứ hai, chỉ báo lại mã.
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["moi"] == 0
    assert db.query(Campaign).count() == 1
    assert [x[2] for x in fake.calls if x[1].endswith("/accept")] == [{"app_ref": c.code}]


def test_chien_dich_nhap_khong_tu_chay(db, td, owner, no_ai):
    from app import auto_campaigns
    one_work.run(db, owner, _http(FakeOne([brief()])), TODAY)
    c = db.query(Campaign).one()
    assert not auto_campaigns.is_auto(c)  # không vào lượt tự chạy 24 giờ: anh duyệt kế hoạch trong app


def test_han_dai_cat_con_4_thang_va_du_lieu_hong_bo_qua(db, td, owner, no_ai):
    briefs = [brief(due_on="2027-12-31"), brief(id="33333333-2222-4333-8444-555555555555", start_on="hôm nay"),
              {"id": "../x", "status": "sent"}, "x"]
    out = one_work.run(db, owner, _http(FakeOne(briefs)), TODAY)
    assert out["moi"] == 1
    c = db.query(Campaign).one()
    assert (c.end_date - c.start_date).days == one_work.MAX_CAMPAIGN_DAYS


def test_ket_qua_theo_thang(db, td, owner, no_ai):
    c = Campaign(client_id=td.id, code="C-2701-MUC", name="Mực HP 12A", start_date=date(2026, 12, 20),
                 end_date=date(2027, 1, 31), auto={"one_brief": BRIEF})
    db.add(c)
    db.flush()
    db.add_all([
        Lead(client_id=td.id, code="L1", at=datetime(2027, 1, 5, 3, tzinfo=timezone.utc), channel="ZALO",
             campaign_id=c.id),
        Lead(client_id=td.id, code="L2", at=datetime(2026, 12, 25, 3, tzinfo=timezone.utc), channel="WEB",
             campaign_id=c.id),
        Publication(client_id=td.id, channel="WEB", status="DA_DANG", at=datetime(2027, 1, 3, tzinfo=timezone.utc)),
        Publication(client_id=td.id, channel="FACEBOOK", status="DA_DANG", at=datetime(2027, 1, 4, tzinfo=timezone.utc)),
        Publication(client_id=td.id, channel="FACEBOOK", status="LOI_DANG", at=datetime(2027, 1, 4, tzinfo=timezone.utc)),
    ])
    for n, (level, status, day) in enumerate([("A_TRUC_TIEP", "XAC_NHAN", 6), ("B_QUY_TAC", "XAC_NHAN", 7),
                                              ("C_KENH", "XAC_NHAN", 8), ("A_TRUC_TIEP", "HUY", 9)]):
        o = ErpOrder(client_id=td.id, ext_id=f"DB-{n}", kind="DON", status=status, order_date=date(2027, 1, day),
                     net_revenue=1_000_000)
        db.add(o)
        db.flush()
        db.add(Attribution(order_id=o.id, campaign_id=None if level == "C_KENH" else c.id, level=level))
    db.commit()
    fake = FakeOne()
    assert one_work.run(db, owner, _http(fake), TODAY)["ket_qua"] == 4
    sent = [x[2] for x in fake.calls if x[1] == "/ext/v1/results"][0]
    assert sent["months"] == ["2026-12", "2027-01"]
    rows = {(r["id"], r["month"]): r for r in sent["items"]}
    assert rows[("BAI-DANG", "2027-01")]["metrics"] == {"posts": 2, "posts_web": 1, "posts_facebook": 1}
    jan = rows[("C-2701-MUC", "2027-01")]
    assert jan["metrics"] == {"inquiries": 1, "orders": 2, "revenue_minor": 2_000_000} and jan["brief_id"] == BRIEF
    assert rows[("C-2701-MUC", "2026-12")]["metrics"]["inquiries"] == 1
    assert "0912" not in json.dumps(sent)  # chỉ số, không có dữ liệu khách


def test_loi_mot_chieu_khong_chan_chieu_kia(db, td, owner, no_ai):
    fake = FakeOne(results=401)
    with pytest.raises(BusinessError) as e:
        one_work.run(db, owner, _http(fake), TODAY)
    assert e.value.code == "ONE_WORK" and "Đổi quyền" in e.value.message
    assert [x[1] for x in fake.calls][0] == "/ext/v1/briefs" and fake.calls[-1][1] == "/ext/v1/results"

    def no_briefs(request):
        if request.url.path == "/ext/v1/briefs":
            return httpx.Response(401)
        return FakeOne()(request)
    with pytest.raises(BusinessError) as e:
        one_work.run(db, owner, _http(no_briefs), TODAY)
    assert "(việc giao:" in e.value.message and "; kết quả:" not in e.value.message


def test_khong_goi_duoc_one_va_tat(db, td, owner, monkeypatch):
    def down(request):
        raise httpx.ConnectError("x")
    with pytest.raises(BusinessError) as e:
        one_work.run(db, owner, _http(down), TODAY)
    assert "Không gọi được ONE" in e.value.message
    assert one_work.run(db, None, _http(down), TODAY) == {}
    monkeypatch.setattr(get_settings(), "one_feed_key", "")
    assert one_work.run(db, owner, _http(down), TODAY) == {}


def test_tom_tat():
    assert one_work.summary({"moi": 1, "da_nhan": 2, "ket_qua": 5}) == \
        "Việc ONE giao: mới 1, đang làm 2. Kết quả gửi ONE: 5 dòng."
    assert one_work.summary({"moi": 0, "da_nhan": 1, "huy": 2, "ket_qua": 5}) == \
        "Việc ONE giao: mới 0, đang làm 1, ONE hủy 2 (đã dừng). Kết quả gửi ONE: 5 dòng."
    assert one_work.summary({}) == ""


def test_one_huy_thi_app_dung_chien_dich(db, td, owner, no_ai):
    """ONE hủy yêu cầu đã gửi: nháp không duyệt được, rời hàng Cần anh quyết; đang chạy thì tạm dừng. Không xóa gì."""
    from app import campaigns, ops_center
    second = "22222222-2222-4333-8444-555555555555"
    one_work.run(db, owner, _http(FakeOne([brief(), brief(id=second, title="Mực Brother")])), TODAY)
    draft, running = sorted(db.query(Campaign).all(), key=lambda c: c.id)
    for c in (draft, running):
        campaigns.add_plan(db, c, {"message": "Kế hoạch", "schedule": ""}, "AI")
    running.status = "DANG_CHAY"
    db.commit()
    kinds = {q.id for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind == "KE_HOACH"}
    assert kinds == {draft.id, running.id}
    fake = FakeOne([brief(status="cancelled"), brief(id=second, status="cancelled", app_ref=running.code)])
    out = one_work.run(db, owner, _http(fake), TODAY)
    assert out["huy"] == 2 and out["moi"] == 0 and out["da_nhan"] == 0
    assert not [x for x in fake.calls if x[1].endswith("/accept")]
    db.refresh(draft)
    db.refresh(running)
    assert draft.status == "NHAP" and draft.auto["one_cancelled"] == TODAY.isoformat() and not draft.paused
    assert running.status == "DANG_CHAY" and running.paused and not campaigns.runnable(running)
    assert not [q for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind in ("KE_HOACH", "NHAP_CD")]
    with pytest.raises(BusinessError) as e:
        campaigns.approve_plan(db, owner, draft.id)
    assert "ONE đã hủy" in e.value.message
    # Lượt sau: không làm lại; anh chạy tiếp bằng tay thì máy không tự dừng lại lần nữa.
    campaigns.set_paused(db, owner, running.id, False)
    assert one_work.run(db, owner, _http(fake), TODAY)["huy"] == 0
    db.refresh(running)
    assert not running.paused and db.query(Campaign).count() == 2


def test_trang_chien_dich_bao_one_da_huy(db, td, owner, no_ai, browser):
    one_work.run(db, owner, _http(FakeOne([brief()])), TODAY)
    one_work.run(db, owner, _http(FakeOne([brief(status="cancelled")])), TODAY)
    c = db.query(Campaign).one()
    browser.login("tuan")
    html = browser.get(f"/chien-dich/{c.id}").text
    assert "ONE đã hủy yêu cầu giao chiến dịch này ngày 2027-01-12" in html


def _states(fake):
    return [(x[1].split("/")[4], x[2]["state"]) for x in fake.calls if x[1].endswith("/state")]


def test_bao_one_trang_thai_chien_dich_khi_doi(db, td, owner, no_ai):
    """ONE-181: app báo ONE chiến dịch của yêu cầu đã nhận đang ở đâu, chỉ khi đổi; ONE chấm khi app báo kết thúc."""
    fake = FakeOne([brief()])
    out = one_work.run(db, owner, _http(fake), TODAY)
    c = db.query(Campaign).one()
    assert out["trang_thai"] == 1 and _states(fake) == [(BRIEF, "planning")]
    assert c.auto["one_state"] == "planning"
    fake.briefs = [brief(status="accepted", app_ref=c.code)]
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["trang_thai"] == 0 and _states(fake) == []  # không đổi
    for status, paused, want in (("DANG_CHAY", False, "running"), ("DANG_CHAY", True, "paused"),
                                 ("KET_THUC", False, "ended"), ("DA_DANH_GIA", False, "reviewed")):
        c.status, c.paused = status, paused
        db.commit()
        fake.calls.clear()
        one_work.run(db, owner, _http(fake), TODAY)
        assert _states(fake) == [(BRIEF, want)]
        db.refresh(c)
        assert c.auto["one_state"] == want


def test_trang_thai_one_cu_hoac_ma_khac_bo_qua_em(db, td, owner, no_ai):
    fake = FakeOne([brief()], state=404)  # ONE chưa có đường /state
    out = one_work.run(db, owner, _http(fake), TODAY)
    c = db.query(Campaign).one()
    assert out["moi"] == 1 and out["trang_thai"] == 0 and "one_state" not in c.auto
    fake.state = 200
    fake.briefs = [brief(status="accepted", app_ref="C-KHAC")]  # ONE ghi mã khác: không phải chiến dịch này
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), TODAY)
    assert _states(fake) == []
    fake.briefs = [brief(status="accepted", app_ref=c.code)]  # lượt sau ONE đã có đường: báo bù
    one_work.run(db, owner, _http(fake), TODAY)
    assert _states(fake) == [(BRIEF, "planning")]
