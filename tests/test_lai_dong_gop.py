"""Lãi đóng góp theo chiến dịch: app quản lý tính lãi từng đơn, app này cộng theo chiến dịch, trừ chi phí, chỉ Chủ xem."""
from datetime import date, datetime, timezone

import httpx
import pytest

from app import campaigns, erp_sync, orders, profit
from app import products as psvc
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import AiRun, ErpOrder, ProfitSnapshot


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


# Lãi từng đơn bên app quản lý (giả): id → (doanh thu thuần, lãi trước marketing, thiếu)
ERP_ROWS = {11: (400000, 120000, ["PHI_SAN", "PHI_THANH_TOAN"]),
            12: (300000, 90000, ["PHI_SAN", "PHI_THANH_TOAN"]),
            13: (500000, 150000, ["PHI_SAN", "PHI_THANH_TOAN", "GIA_VON"])}


class FakeLai:
    def __init__(self, status=200):
        self.status = status
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json
        assert request.method == "POST" and request.url.path == "/marketing/v1/contribution"
        assert request.headers["Authorization"] == "Bearer tdai_lai"
        body = json.loads(request.content)
        self.calls.append(body)
        if self.status != 200:
            return httpx.Response(self.status)
        items = [{"order_id": i, "number": f"DB-{i}", "status": "DA_GIAO", "net_revenue": ERP_ROWS[i][0],
                  "cogs_at_sale": 999, "fees": 0, "contribution_before_marketing": ERP_ROWS[i][1],
                  "missing": ERP_ROWS[i][2]} for i in body["order_ids"] if i in ERP_ROWS]
        return httpx.Response(200, json={"as_of": "x", "calc_version": "td-2026-11-17.1", "items": items,
                                         "totals": {}, "not_found": [i for i in body["order_ids"] if i not in ERP_ROWS],
                                         "missing": ["PHI_SAN"]})


def _http(fake):
    return httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": "Bearer tdai_lai"})


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_cost_api_key", "tdai_lai")
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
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


def _order(db, td, camp, erp_id, day, net, source="ERP", status="XAC_NHAN", share=1.0):
    o = ErpOrder(client_id=td.id, ext_id=f"DB-{erp_id}", kind="DON", status=status, order_date=day, net_revenue=net,
                 campaign_code=camp.code, source_system=source, erp_key=f"DON:{erp_id}" if source == "ERP" else "")
    db.add(o)
    db.flush()
    a = orders.attribute(db, o)
    a.share = share
    db.flush()
    return o


def test_tinh_lai_theo_cua_so_tru_chi_phi(db, owner, td, camp):
    _order(db, td, camp, 11, date(2027, 1, 12), 400000)                 # trong 7 ngày
    _order(db, td, camp, 12, date(2027, 1, 25), 300000, share=0.5)      # chỉ trong 30 ngày, tính nửa
    _order(db, td, camp, 13, date(2027, 1, 13), 500000, status="HUY")   # hủy: không tính
    _order(db, td, camp, 14, date(2027, 1, 14), 200000, source="TAY")   # nhập tay: không có lãi
    profit.add_cost(db, owner, camp, {"label": "Quảng cáo FB tuần 1", "amount": "50.000", "spent_on": "2027-01-11"})
    profit.add_cost(db, owner, camp, {"label": "In thẻ QR", "amount": "30000", "spent_on": "2027-01-20"})
    db.add(AiRun(client_id=td.id, kind="KE_HOACH_CD", ref_id=camp.id, cost_vnd=5000, status="DONE",
                 created_at=datetime(2027, 1, 10, tzinfo=timezone.utc)))
    db.commit()
    fake = FakeLai()
    s7, s30 = profit.refresh(db, owner, camp, http=_http(fake))
    assert fake.calls == [{"order_ids": [11, 12], "marketing_cost": 0}]   # một lần gọi, không gửi đơn hủy/nhập tay
    assert (s7.orders, s7.net_revenue, s7.contribution_before_marketing, s7.marketing_cost, s7.ai_cost, s7.contribution) \
        == (1, 400000, 120000, 50000, 5000, 65000)
    assert (s30.orders, s30.net_revenue, s30.contribution_before_marketing, s30.marketing_cost, s30.contribution) \
        == (2, 550000, 165000, 80000, 80000)
    assert s7.is_estimate and set(s7.missing) == {"PHI_SAN", "PHI_THANH_TOAN", "DON_NHAP_TAY"}
    # Không lưu giá vốn ở đâu: bảng chỉ có tổng.
    assert not any("cogs" in c.name or "von" in c.name for c in ProfitSnapshot.__table__.columns)
    out = profit.summary(db, camp)
    assert out["cua_so"]["30"]["lai_dong_gop"] == 80000 and out["cua_so"]["7"]["uoc_tinh"] is True
    assert "phí sàn" in out["cua_so"]["7"]["thieu_chu"]
    [r] = profit.ranking(db, td.id)
    assert r["ma"] == camp.code and r["lai_dong_gop"] == 80000
    # Tính lại thì ghi đè, không thêm dòng.
    profit.refresh(db, owner, camp, http=_http(fake))
    assert db.query(ProfitSnapshot).filter_by(campaign_id=camp.id).count() == 2


def test_chua_nhap_chi_phi_va_loi_khoa(db, owner, td, camp, make_user):
    _order(db, td, camp, 11, date(2027, 1, 12), 400000)
    db.commit()
    s7, _ = profit.refresh(db, owner, camp, http=_http(FakeLai()))
    assert "CHUA_NHAP_CHI_PHI" in s7.missing
    with pytest.raises(BusinessError, match="thu hồi"):
        profit.refresh(db, owner, camp, http=_http(FakeLai(status=401)))
    with pytest.raises(BusinessError, match="Chủ"):
        profit.refresh(db, make_user("nhanvien", "editor"), camp, http=_http(FakeLai()))


def test_tat_khi_khong_co_khoa_hoac_ban_thu(db, owner, td, camp, monkeypatch):
    monkeypatch.setattr(get_settings(), "env", "staging")
    with pytest.raises(BusinessError, match="khóa Lãi"):
        profit.refresh(db, owner, camp, http=_http(FakeLai()))
    monkeypatch.setattr(get_settings(), "env", "production")
    monkeypatch.setattr(get_settings(), "erp_cost_api_key", "")
    assert profit.refresh_due(db, http=_http(FakeLai())) == 0


def test_tu_tinh_sau_dong_bo_chi_khi_so_cu(db, owner, td, camp, monkeypatch):
    _order(db, td, camp, 11, date(2027, 1, 12), 400000)
    db.commit()
    monkeypatch.setattr(profit, "_today", lambda: date(2027, 1, 20))
    import app.profit as mod
    monkeypatch.setattr(mod, "due", lambda s, c, today=None: [camp])
    fake = FakeLai()
    assert profit.refresh_due(db, http=_http(fake)) == 1
    assert profit.refresh_due(db, http=_http(fake)) == 0   # vừa tính, chưa quá 6 giờ
    assert len(fake.calls) == 1


def test_trang_chi_chu_thay_lai(db, owner, td, camp, browser, make_user, monkeypatch):
    _order(db, td, camp, 11, date(2027, 1, 12), 400000)
    db.commit()
    monkeypatch.setattr(profit, "_client", lambda: _http(FakeLai()))
    browser.login("tuan")
    page = f"/chien-dich/{camp.id}"
    assert "Lãi đóng góp" in browser.get(page).text
    r = browser.submit(f"{page}/chi-phi", {"label": "Quảng cáo FB", "amount": "50000", "spent_on": "2027-01-11"},
                       page=page)
    assert r.status_code == 303
    r = browser.submit(f"{page}/tinh-lai", {}, page=page)
    assert r.status_code == 303
    text = browser.get(r.headers["location"]).text
    assert "70.000" in text and "ước tính" in text          # 120.000 − 50.000
    assert "70.000" in browser.get(f"/khach-hang/{td.id}/bao-cao").text
    # Nhân viên được giao khách vẫn không thấy lãi.
    from app.clients import assign_member
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, td.id, nv.id, True)
    browser.login("nhanvien")
    assert "Lãi đóng góp" not in browser.get(page).text
    assert "Chiến dịch theo lãi" not in browser.get(f"/khach-hang/{td.id}/bao-cao").text
