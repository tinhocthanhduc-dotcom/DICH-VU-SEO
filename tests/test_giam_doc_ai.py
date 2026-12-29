"""Growth OS Đợt 3 (D3-2): Giám đốc AI soạn kế hoạch nháp + Trưởng nhóm giao việc theo kế hoạch đã duyệt."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import campaign_ai, campaigns, team, team_base
from app import products as psvc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.main import app
from app.models import Campaign, TeamTask

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ANSWER = json.dumps({"thong_diep": "Hộp mực 136X in rõ, dễ thay.", "ghi_chu_kpi": "Đếm khách đọc mã TD136X.",
                     "lich": [{"tuan": 1, "kenh": "Web", "viec": "Bài giới thiệu 136X"},
                              {"tuan": 1, "kenh": "Facebook", "viec": "Bài quảng bá + link ngắn"},
                              {"tuan": 2, "kenh": "Shopee", "viec": "Đăng tin sàn"}]}, ensure_ascii=False)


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
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    c.auto_write, c.team_on = False, True
    db.commit()
    return c


@pytest.fixture
def camp(db, owner, td):
    p = psvc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực HP 136X", "model": "136X",
                                            "sale_price": "1250000"})
    psvc.save_brief(db, owner, p.id, {"fact_text_0": "Số trang in khoảng 2.600 trang", "fact_kind_0": "DA_KIEM",
                                      "fact_source_0": "hộp sản phẩm", "messages": "Mực chính hãng, in rõ nét."})
    psvc.confirm_brief(db, owner, p.id)
    return campaigns.create(db, owner, td.id, {"name": "136X tháng 1", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                               "end_date": "2027-02-07", "ref_code": "TD136X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB", "FACEBOOK", "SHOPEE"]}))


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def test_giam_doc_ai_soan_ban_nhap_qua_may(db, owner, camp, api):
    campaign_ai.request(db, owner, camp.id, "claude")
    with pytest.raises(BusinessError, match="đang soạn"):
        campaign_ai.request(db, owner, camp.id, "claude")
    assert api.get("/ai/chien-dich/viec?may=codex", headers=KEY).json() == []  # giao cho Claude
    [job] = api.get("/ai/chien-dich/viec?may=claude", headers=KEY).json()
    assert "Hộp mực HP 136X" in job["lenh"] and "2.600 trang" in job["lenh"] and "TD136X" in job["lenh"]
    assert "giá bán 1.250.000 đ (đã gồm VAT)" in job["lenh"]  # 11/12/2026: gửi giá bán thật, máy không tự đoán
    r = api.post(f"/ai/chien-dich/viec/{camp.id}/tra-loi", headers=KEY, json={"tra_loi": "Đây:\n" + ANSWER})
    assert r.json()["ok"] is True
    db.expire_all()
    p = campaigns.latest_plan(db, db.get(Campaign, camp.id))
    assert p.status == "NHAP" and p.made_by == "Giám đốc AI (claude)" and len(p.plan["weeks"]) == 3
    assert p.plan["weeks"][2] == {"when": "Tuần 2", "channel": "SHOPEE", "title": "Đăng tin sàn"}
    assert db.get(Campaign, camp.id).ai["status"] == "XONG"


def test_tra_loi_sai_thi_bao_loi(db, owner, camp):
    campaign_ai.request(db, owner, camp.id, "codex")
    campaign_ai.take(db, "codex")
    bad = json.dumps({"thong_diep": "x", "lich": [{"tuan": 1, "kenh": "Myspace", "viec": "y"}]})
    assert campaign_ai.submit(db, camp.id, bad)["ok"] is False
    db.expire_all()
    c = db.get(Campaign, camp.id)
    assert c.ai["status"] == "LOI" and "Myspace" in c.ai["error"] and campaigns.latest_plan(db, c) is None


def test_truong_nhom_giao_viec_theo_ke_hoach_da_duyet(db, owner, td, camp, monkeypatch):
    monkeypatch.setattr(team_base, "CAMPAIGN_JOBS", True)  # 11/12/2026 tắt mặc định; bật lại thì chạy như cũ
    campaign_ai.request(db, owner, camp.id, "codex")
    campaign_ai.take(db, "codex")
    campaign_ai.submit(db, camp.id, ANSWER)
    sun = date(2027, 1, 10)  # tuần kế hoạch: Thứ 2 11/01 = tuần 1 của chiến dịch
    assert [t for t in team.run_client(db, owner, td.id, sun).made if t.kind == "VIEC_CD"] == []  # chưa duyệt
    campaigns.approve_plan(db, owner, camp.id)
    made = [t for t in team.run_client(db, owner, td.id, sun).made if t.kind == "VIEC_CD"]
    assert [t.title for t in made] == ["C-2701-136X: Bài giới thiệu 136X (Web)",
                                       "C-2701-136X: Bài quảng bá + link ngắn (Facebook)"]
    assert made[0].role == "GIAM_DOC" and team.link(made[0]) == f"/chien-dich/{camp.id}"
    assert not [t for t in team.run_client(db, owner, td.id, sun).made if t.kind == "VIEC_CD"]  # không giao trùng
    campaigns.set_paused(db, owner, camp.id, True)
    r = team.run_client(db, owner, td.id, date(2027, 1, 17))
    assert not [t for t in r.made if t.kind == "VIEC_CD"] and any("tạm dừng" in n for n in r.notes)
    campaigns.set_paused(db, owner, camp.id, False)
    [t2] = [t for t in team.run_client(db, owner, td.id, date(2027, 1, 17)).made if t.kind == "VIEC_CD"]
    assert "Đăng tin sàn" in t2.title
    team.finish(db, owner, t2.id)
    assert db.get(TeamTask, t2.id).status == "XONG"


def test_nut_nho_giam_doc_ai(db, owner, camp, browser):
    browser.login("tuan")
    page = f"/chien-dich/{camp.id}"
    assert "Nhờ Giám đốc AI soạn" in browser.get(page).text
    assert browser.submit(f"{page}/nho-ai", {"may": "codex"}, page=page).status_code == 303
    assert "Giám đốc AI (codex) sẽ soạn" in browser.get(page).text


def test_mac_dinh_khong_giao_viec_chien_dich_va_tu_dong_phieu_qua_han(db, owner, td, camp):
    """11/12/2026 anh chốt: thôi giao việc người làm theo kế hoạch chiến dịch; phiếu cũ quá hạn 7 ngày tự đóng."""
    campaign_ai.request(db, owner, camp.id, "codex")
    campaign_ai.take(db, "codex")
    campaign_ai.submit(db, camp.id, ANSWER)
    campaigns.approve_plan(db, owner, camp.id)
    sun = date(2027, 1, 10)
    assert not [t for t in team.run_client(db, owner, td.id, sun).made if t.kind == "VIEC_CD"]
    old = TeamTask(client_id=td.id, week_start=date(2026, 11, 23), role="GIAM_DOC", kind="VIEC_CD", ref=f"cd:{camp.id}:0",
                   title="Quay video", status="GIAO", due=date(2026, 11, 29))
    fresh = TeamTask(client_id=td.id, week_start=date(2026, 12, 7), role="GIAM_DOC", kind="VIEC_CD",
                     ref=f"cd:{camp.id}:1", title="Gửi email", status="GIAO", due=date(2026, 12, 13))
    db.add_all([old, fresh])
    db.commit()
    assert team._close_stale_jobs(db, [td.id], today=date(2026, 12, 11))
    db.commit()
    assert old.status == "BO" and "tự đóng" in old.note and fresh.status == "GIAO"
