"""Trợ lý phân tích (PR 3): máy Z2 viết nhận xét tuần / cuối kỳ từ số tổng; lỗi thì phiếu vẫn đủ số."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import analyst, analyst_ai, campaign_review
from app.main import app
from app.models import AiRun, Campaign, SyncState
from tests.test_cham_chien_dich import TODAY, make, order  # noqa: F401
from tests.test_cham_chien_dich import fixed_day, owner, td  # noqa: F401
from tests.test_tro_ly_phan_tich import NOW

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
GOOD = ("Anh nên dồn sức cho Google Maps vì tuần qua kênh này ra nhiều khách hỏi nhất. Facebook đăng đều mà chưa ra "
        "khách, nên giảm bớt và đổi thông điệp. Trước hết anh duyệt bớt hàng chờ để bài lên đúng lịch.")


@pytest.fixture
def api():
    with TestClient(app) as c:
        yield c


def test_nhan_xet_tuan(db, td, api):  # noqa: F811
    analyst.run(db, td, TODAY, NOW)          # có đề xuất "ghi số đánh giá" → xếp việc nhận xét
    st = db.get(SyncState, f"analyst:{td.id}")
    assert st.value["ai"]["status"] == "CHO" and st.value["ai"]["by"] == "claude"
    assert api.get("/ai/nhan-xet/tuan/viec?may=codex", headers=KEY).json() == []
    jobs = api.get("/ai/nhan-xet/tuan/viec?may=claude", headers=KEY).json()
    assert len(jobs) == 1 and jobs[0]["id"] == td.id and "Ghi số đánh giá" not in jobs[0]["lenh"]
    assert "Đánh giá Google" in jobs[0]["lenh"] and "doanh thu" not in jobs[0]["lenh"].lower()
    h = {**KEY, "X-Claim": jobs[0]["claim"]}
    bad = api.post(f"/ai/nhan-xet/tuan/viec/{td.id}/tra-loi", headers=h, json={"tra_loi": "Giảm giá còn 250.000đ " * 5})
    assert bad.json()["ok"] is False
    db.expire_all()
    assert db.get(SyncState, f"analyst:{td.id}").value["ai"]["status"] == "LOI"
    db.expire_all()
    analyst.run(db, td, TODAY, NOW)          # chạy lại: xếp lại việc
    jobs = api.get("/ai/nhan-xet/tuan/viec?may=claude", headers=KEY).json()
    h = {**KEY, "X-Claim": jobs[0]["claim"]}
    assert api.post(f"/ai/nhan-xet/tuan/viec/{td.id}/tra-loi", headers=h, json={"tra_loi": GOOD}).json()["ok"]
    db.expire_all()
    ai = db.get(SyncState, f"analyst:{td.id}").value["ai"]
    assert ai["status"] == "XONG" and ai["text"].startswith("Anh nên dồn sức")
    assert db.query(AiRun).filter_by(kind="NHAN_XET_TUAN").count() == 2


def test_nhan_xet_cuoi_ky_va_trang(db, owner, td, api, browser):  # noqa: F811
    c = make(db, owner, td, TODAY - timedelta(days=30), TODAY - timedelta(days=1), kpi={"don": 2})
    order(db, td, c, 1, TODAY - timedelta(days=5))
    db.commit()
    campaign_review.run_all(db, TODAY)
    c = db.get(Campaign, c.id)
    assert c.review["ai"]["status"] == "CHO" and c.review["ai"]["for"] == "TAM"
    jobs = api.get("/ai/nhan-xet/chien-dich/viec?may=claude", headers=KEY).json()
    assert len(jobs) == 1 and "chỉ tiêu 2" in jobs[0]["lenh"] and "500" not in jobs[0]["lenh"]
    h = {**KEY, "X-Claim": jobs[0]["claim"]}
    assert api.post(f"/ai/nhan-xet/chien-dich/viec/{c.id}/tra-loi", headers=h, json={"tra_loi": GOOD}).json()["ok"]
    browser.login("tuan")
    assert "Nhận xét của trợ lý:" in browser.get(f"/chien-dich/{c.id}").text
    db.expire_all()
    campaign_review.run_all(db, TODAY)       # vẫn tạm: không xếp lại
    db.expire_all()
    assert db.get(Campaign, c.id).review["ai"]["status"] == "XONG"
    campaign_review.run_all(db, TODAY + timedelta(days=14))   # chốt: xếp nhận xét mới
    db.expire_all()
    ai = db.get(Campaign, c.id).review["ai"]
    assert ai["status"] == "CHO" and ai["for"] == "CHOT"
    jobs = api.get("/ai/nhan-xet/chien-dich/viec?may=claude", headers=KEY).json()
    h = {**KEY, "X-Claim": jobs[0]["claim"]}
    api.post(f"/ai/nhan-xet/chien-dich/viec/{c.id}/loi", headers=h, json={"ly_do": "hết lượt"})
    db.expire_all()
    c = db.get(Campaign, c.id)
    assert c.review["ai"]["status"] == "LOI" and c.review["state"] == "CHOT" and c.review["goi_y"]
    assert "Chấm chốt" in browser.get(f"/chien-dich/{c.id}").text


def test_loai_khong_co(api):
    assert api.get("/ai/nhan-xet/khac/viec?may=claude", headers=KEY).status_code == 404


def test_api_worker_co_loai_moi():
    from app import ai_keys, api_worker
    h = api_worker.handlers()
    assert {"NHAN_XET_TUAN", "NHAN_XET_CD"} <= set(h) <= set(ai_keys.KIND_TIER)
    assert analyst_ai.WEEK in ai_keys.MAX_OUT and analyst_ai.CD in ai_keys.EST_IN
