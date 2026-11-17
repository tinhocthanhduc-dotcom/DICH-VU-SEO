"""Mẫu chiến dịch: tạo nhanh 4 tuần + kế hoạch nháp + landing nháp; chữ trong mẫu theo luật cứng."""
from datetime import date

import pytest

from app import campaign_landing as lp
from app import campaign_templates as tpl
from app import campaigns
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from _texts(v)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _texts(v)


@pytest.mark.parametrize("key", list(tpl.TEMPLATES))
def test_chu_trong_mau_dung_luat(key):
    t = tpl.TEMPLATES[key]
    for text in _texts({k: t[k] for k in ("name", "message", "kpi_note", "schedule", "landing")}):
        assert lp.blocked(text.replace("{sp}", "Hộp mực HP 136X").replace("{kv}", "Bình Tân")) == "", text
    assert len(t["landing"]["loi_ich"]) >= 2 and set(t["channels"]) <= set(campaigns.PLAN_CHANNELS)


@pytest.mark.parametrize("key", list(tpl.TEMPLATES))
def test_tao_tu_mau(db, owner, td, key):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực HP 136X", "model": "136X"})
    c = tpl.create_from(db, owner, td.id, {"mau": key, "khu_vuc": "Tân Phú", "start_date": "2027-01-11",
                                           "ref_code": "TDMAU"}, FakeList({"product_ids": [str(p.id)]}))
    assert (c.start_date, c.end_date) == (date(2027, 1, 11), date(2027, 2, 7)) and c.status == "NHAP"
    assert c.channels == tpl.TEMPLATES[key]["channels"] and [x.ext_code for x in campaigns.products_of(db, c)] == ["TD-0045"]
    plan = campaigns.latest_plan(db, c)
    assert plan.status == "NHAP" and plan.made_by.startswith("Mẫu: ") and len(plan.plan["weeks"]) >= 5
    assert all("{" not in r["title"] for r in plan.plan["weeks"])
    assert c.landing["status"] == "NHAP" and lp.data_of(c)["tieu_de"] and "{" not in lp.data_of(c)["tieu_de"]
    assert campaigns.plan_problems(db, c, plan) == []
    campaigns.approve_plan(db, owner, c.id)  # Chủ duyệt được ngay nếu không sửa


def test_mau_hop_muc_can_san_pham(db, owner, td):
    with pytest.raises(BusinessError, match="cần chọn sản phẩm"):
        tpl.create_from(db, owner, td.id, {"mau": "DAY_MA_HOP_MUC"}, FakeList({}))
    with pytest.raises(BusinessError, match="Chọn một mẫu"):
        tpl.create_from(db, owner, td.id, {"mau": "KHONG_CO"}, FakeList({}))
    c = tpl.create_from(db, owner, td.id, {"mau": "SUA_MAY_THEO_QUAN"}, FakeList({}))
    assert c.name == f"Sửa máy in tận nơi {tpl.DEFAULT_AREA}" and c.start_date.weekday() == 0


def test_man_hinh_tao_tu_mau(db, owner, td, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/chien-dich"
    assert "2. Từ mẫu" in browser.get(page).text and "1. Từ đề xuất" in browser.get(page).text and "Nạp mực định kỳ cho văn phòng" in browser.get(page).text
    r = browser.submit(f"{page}/tu-mau", {"mau": "NAP_MUC_DINH_KY", "khu_vuc": "Bình Tân"}, page=page)
    assert r.status_code == 303
    html = browser.get(r.headers["location"]).text
    assert "Nạp mực định kỳ cho văn phòng tại Bình Tân" in html and "Mẫu: Nạp mực định kỳ cho văn phòng" in html
