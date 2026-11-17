"""Trợ lý phân tích (B23): đề xuất tuần bằng luật, Làm (nhờ soạn kế hoạch nháp) / Bỏ qua / Đã làm, Zalo Thứ 2."""
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import text

from app import analyst, campaigns
from app.clients import ClientInput, assign_member, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import Campaign, CampaignPlan, Lead, Publication, Recommendation, ReviewSnapshot

TODAY = date(2027, 3, 8)              # Thứ 2
WEEK = date(2027, 3, 1)               # tuần vừa qua
NOW = datetime(2027, 3, 8, 0, 0, tzinfo=timezone.utc)
VN = timezone(timedelta(hours=7))


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def clean_state(engine, monkeypatch):
    monkeypatch.setattr(analyst, "today_vn", lambda: TODAY)
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)
    with engine.begin() as conn:
        conn.execute(text("truncate sync_state"))


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def at(d: date, h: int = 10) -> datetime:
    return datetime.combine(d, time(h), VN)


_n = [0]


def lead(db, td, ch, day, status="MOI", campaign=None):
    _n[0] += 1
    db.add(Lead(client_id=td.id, code=f"KH-{_n[0]:04d}", at=at(day), channel=ch, status=status,
                campaign_id=campaign.id if campaign else None))
    db.flush()


def post(db, td, ch, day):
    db.add(Publication(client_id=td.id, channel=ch, status="DA_DANG", at=at(day)))
    db.flush()


def snap(db, td, day, count, rating=4.7):
    db.add(ReviewSnapshot(client_id=td.id, taken_on=day, rating=rating, count=count))
    db.flush()


def campaign(db, owner, td, start, end, kpi=None, channels=("FACEBOOK",)):
    form = {"name": "Đẩy 136X", "goal": "DOANH_SO", "start_date": start.isoformat(), "end_date": end.isoformat()}
    for k, v in (kpi or {}).items():
        form[f"kpi_{k}"] = str(v)
    from app import products as psvc
    p = psvc.save_manual(db, owner, td.id, {"ext_code": f"TD-{start:%m%d}", "name": "Hộp mực 136X", "model": "136X"})
    c = campaigns.create(db, owner, td.id, form, FakeList({"channels": list(channels), "product_ids": [str(p.id)]}))
    c = db.get(Campaign, c.id)
    c.status = "DANG_CHAY"
    db.commit()
    return c


def _new(db, td):
    return {(r.kind, r.key): r for r in db.query(Recommendation).filter_by(client_id=td.id, status="MOI")}


def test_kenh_im_va_kenh_tot(db, owner, td):
    snap(db, td, TODAY - timedelta(days=3), 15)
    for i in range(6):                              # Facebook: 6 bài trong 4 tuần, 0 khách hỏi
        post(db, td, "FACEBOOK", WEEK - timedelta(days=4 * i))
    for i in range(4):                              # Maps: tuần qua 4 khách hỏi, trước đó 1 khách / 4 tuần
        lead(db, td, "MAPS", WEEK + timedelta(days=i))
    lead(db, td, "MAPS", WEEK - timedelta(days=10), status="DA_MUA")
    for i in range(3):
        lead(db, td, "MAPS", WEEK, status="DA_BAO_GIA")
    db.commit()
    res = analyst.run(db, td, TODAY, NOW)
    got = _new(db, td)
    assert ("KENH_IM", "FACEBOOK") in got and ("KENH_TOT", "MAPS") in got
    im = got[("KENH_IM", "FACEBOOK")]
    assert "đăng 6 bài Facebook" in im.reason and "Google Maps ra 8 khách hỏi" in im.reason
    assert im.action == "MO" and im.link == f"/doi-ai?khach={td.id}" and im.week == WEEK
    tot = got[("KENH_TOT", "MAPS")]
    assert "ra 7 khách hỏi" in tot.reason and "trung bình 4 tuần trước 0,2" in tot.reason
    assert ("KHACH_HOI_TREO", "MOI") not in got   # khách hỏi Mới chưa quá 7 ngày
    assert res.found == len(got)
    last = analyst.last_run(db, td.id)
    rows = {r["kenh"]: r for r in analyst.table(last)}
    assert rows["Google Maps"]["khach_hoi"] == 7 and rows["Facebook"]["bai_tb"] == "1,2"


def test_kenh_im_gan_chien_dich_thi_nho_soan_lai(db, owner, td, monkeypatch):
    c = campaign(db, owner, td, WEEK - timedelta(days=21), TODAY + timedelta(days=30))
    for i in range(5):
        post(db, td, "FACEBOOK", WEEK - timedelta(days=5 * i))
    for i in range(3):
        lead(db, td, "ZALO", WEEK, status="DA_MUA")
    db.commit()
    analyst.run(db, td, TODAY, NOW)
    r = _new(db, td)[("KENH_IM", "FACEBOOK")]
    assert r.action == "KE_HOACH" and r.campaign_id == c.id and c.code in r.reason
    r = analyst.ask_plan(db, owner, td.id, r.id, "claude")
    assert r.status == "DA_GIAO" and r.snooze_until == TODAY + timedelta(days=28)
    c = db.get(Campaign, c.id)
    assert c.ai["status"] == "CHO" and c.ai["by"] == "claude" and "Facebook" in c.ai["goi_y"]
    from app import campaign_ai
    assert "Trợ lý phân tích gợi ý" in campaign_ai.prompt(db, c)
    # Không đổi kế hoạch nào: chưa có bản mới cho tới khi máy trả bài, bản cũ (nếu có) giữ nguyên.
    assert db.query(CampaignPlan).filter_by(campaign_id=c.id).count() == 0
    with pytest.raises(BusinessError):
        analyst.ask_plan(db, owner, td.id, r.id)
    analyst.run(db, td, TODAY, NOW)                 # chạy lại trong 4 tuần: không đề xuất lại
    assert ("KENH_IM", "FACEBOOK") not in _new(db, td)


def test_chien_dich_cham_chi_tieu(db, owner, td):
    c = campaign(db, owner, td, TODAY - timedelta(days=20), TODAY + timedelta(days=9), kpi={"khach_hoi": 20, "don": 5})
    lead(db, td, "FACEBOOK", TODAY - timedelta(days=5), status="DA_BAO_GIA", campaign=c)
    db.commit()
    analyst.run(db, td, TODAY, NOW)
    r = _new(db, td)[("CD_CHAM", c.code)]
    assert "khách hỏi 1/20 (5%)" in r.reason and "đơn 0/5" in r.reason and r.action == "KE_HOACH"
    assert r.numbers["khach_hoi"] == 1 and r.numbers["da_qua"] > 0.6
    # Tạm dừng thì không xét
    c.paused = True
    db.commit()
    analyst.run(db, td, TODAY, NOW)
    assert ("CD_CHAM", c.code) not in _new(db, td)
    assert db.query(Recommendation).filter_by(kind="CD_CHAM").one().status == "HET"


def test_chien_dich_khong_chi_tieu_khong_khach(db, owner, td):
    c = campaign(db, owner, td, TODAY - timedelta(days=15), TODAY + timedelta(days=15))
    db.commit()
    analyst.run(db, td, TODAY, NOW)
    r = _new(db, td)[("CD_CHAM", c.code)]
    assert "chưa có khách hỏi hay đơn nào" in r.reason


def test_viec_le_danh_gia_va_khach_hoi_treo(db, owner, td):
    snap(db, td, TODAY - timedelta(days=40), 15)
    snap(db, td, TODAY - timedelta(days=5), 15)
    for i in range(3):
        lead(db, td, "DIEN_THOAI", TODAY - timedelta(days=12 + i))
    db.commit()
    analyst.run(db, td, TODAY, NOW)
    got = _new(db, td)
    assert ("DANH_GIA", "DUNG") in got and "vẫn 15" in got[("DANH_GIA", "DUNG")].reason
    assert ("KHACH_HOI_TREO", "MOI") in got and got[("KHACH_HOI_TREO", "MOI")].link == f"/khach-hang/{td.id}/khach-hoi"


def test_chua_ghi_danh_gia_va_toi_da_5(db, owner, td):
    analyst.run(db, td, TODAY, NOW)
    got = _new(db, td)
    assert set(got) == {("DANH_GIA", "GHI")} and "Chưa ghi" in got[("DANH_GIA", "GHI")].reason
    cands = [analyst.Cand("KENH_TOT", f"K{i}", "x", "y", {}, float(i)) for i in range(4)] + \
            [analyst.Cand("CD_CHAM", f"C{i}", "x", "y", {}, float(i)) for i in range(4)]
    picked = analyst._pick(cands, {("CD_CHAM", "C3")})
    assert [c.key for c in picked] == ["C2", "C1", "K3", "K2"]


def test_trang_va_quyen(db, owner, td, make_user, browser):
    staff = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, staff.id, True)
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/tro-ly"
    assert "Chưa chạy lần nào" in browser.get(page).text
    r = browser.submit(f"{page}/chay", {}, page=page)
    assert r.status_code == 303
    html = browser.get(r.headers["location"]).text
    assert "Đã phân tích: 1 đề xuất" in html and "Ghi số đánh giá Google" in html
    rec = _new(db, td)[("DANH_GIA", "GHI")]
    assert "Ghi số đánh giá Google" in browser.get("/dieu-hanh").text
    r = browser.submit(f"{page}/da-lam", {"ma": str(rec.id), "ve": "dieu-hanh"}, page=page)
    assert r.status_code == 303 and r.headers["location"].startswith("/dieu-hanh?ok=")
    assert "Đã xử lý 8 tuần" in browser.get(page).text
    browser.post("/dang-xuat")
    browser.cookies.clear()
    browser.login("nhanvien")
    assert "Chạy ngay" not in browser.get(page).text
    assert browser.submit(f"{page}/chay", {}, page=page).status_code == 403


def test_n8n_thu_hai_bao_tro_ly(db, td, browser, monkeypatch, owner):
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    out = browser.post("/n8n/lap-lich", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert out["co_tin"] and f"/khach-hang/{td.id}/tro-ly" in out["tin"] and "Trợ lý phân tích" in out["tin"]
