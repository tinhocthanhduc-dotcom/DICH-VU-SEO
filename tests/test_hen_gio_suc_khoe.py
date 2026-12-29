"""Marketing 2.0 Đợt 4 (Bền): hẹn giờ trong app chạy bù khi n8n lỡ nhịp (app/scheduler.py) và trang Sức khỏe kết nối."""
from datetime import datetime, timedelta, timezone

import pytest

from app import health, ops_center, scheduler
from app.errors import BusinessError
from app.models import SyncState
from tests.test_doi_ai import no_network, owner, td  # noqa: F401

VN = scheduler.VN


def _vn(*a):
    return datetime(*a, tzinfo=VN).astimezone(timezone.utc)


@pytest.fixture
def jobs(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "_impl", {j.code: (lambda s, c=j.code: calls.append(c) or {"ok": True, "co_tin": False})
                                             for j in scheduler.JOBS})
    monkeypatch.setattr(scheduler, "can_run", lambda s: "")
    return calls


def test_moc_lich_gan_nhat():
    now = datetime(2026, 12, 29, 16, 5, tzinfo=VN)                       # Thứ 3
    by = {j.code: j.last_due(now) for j in scheduler.JOBS}
    assert by["hop_thu"] == datetime(2026, 12, 29, 16, 0, tzinfo=VN)
    assert by["dong_bo_erp"] == datetime(2026, 12, 29, 15, 7, tzinfo=VN)
    assert by["viec_cho"] == datetime(2026, 12, 29, 16, 0, tzinfo=VN)
    assert by["lap_lich"] == datetime(2026, 12, 28, 6, 0, tzinfo=VN)
    assert scheduler.BY_CODE["viec_cho"].last_due(datetime(2026, 12, 29, 7, 0, tzinfo=VN)) == datetime(2026, 12, 28, 16, 0, tzinfo=VN)


def test_n8n_con_song_thi_app_khong_chay(db, jobs):
    t = _vn(2026, 12, 29, 16, 0)
    for code in ("hop_thu", "viec_cho"):
        assert scheduler.run(code, db, "n8n", t)["ok"]
    scheduler.run("dong_bo_erp", db, "n8n", _vn(2026, 12, 29, 15, 7))
    scheduler.run("lap_lich", db, "n8n", _vn(2026, 12, 28, 6, 0))
    jobs.clear()
    assert scheduler.tick(db, t + timedelta(minutes=5)) == [] and jobs == []
    assert scheduler.state(db, "viec_cho")["by"] == "n8n"


def test_n8n_lo_nhip_thi_app_chay_bu_mot_lan_va_n8n_den_sau_khong_chay_lai(db, jobs):
    scheduler.run("dong_bo_erp", db, "n8n", _vn(2026, 12, 29, 15, 7))
    scheduler.run("lap_lich", db, "n8n", _vn(2026, 12, 28, 6, 0))
    scheduler.run("hop_thu", db, "n8n", _vn(2026, 12, 29, 16, 0))
    scheduler.run("viec_cho", db, "n8n", _vn(2026, 12, 29, 8, 0))
    jobs.clear()
    t = _vn(2026, 12, 29, 16, 0)
    assert scheduler.tick(db, t + timedelta(minutes=2)) == []            # chưa quá 3 phút: còn chờ n8n
    assert scheduler.tick(db, t + timedelta(minutes=4)) == ["viec_cho"] and jobs == ["viec_cho"]
    assert scheduler.tick(db, t + timedelta(minutes=5)) == []            # đã chạy bù: không chạy lại
    v = scheduler.state(db, "viec_cho")
    assert v["by"] == "app" and v["ok"] and v["app_bu"] == 1
    assert scheduler.run("viec_cho", db, "n8n", t + timedelta(minutes=10)) == scheduler.SKIP and jobs == ["viec_cho"]
    assert scheduler.run("viec_cho", db, "n8n", t + timedelta(hours=8))["ok"] and jobs == ["viec_cho", "viec_cho"]


def test_khong_tu_chay_khi_tat_hoac_chua_cai_zalo(db, owner, td, jobs, monkeypatch):  # noqa: F811
    monkeypatch.undo()
    monkeypatch.setattr(scheduler, "_impl", {})
    assert "Zalo" in scheduler.can_run(db)                                # test chưa cài Zalo trong app
    assert scheduler.tick(db, _vn(2026, 12, 29, 16, 10)) == []
    scheduler.set_enabled(db, owner, False)
    assert not scheduler.enabled(db) and "tắt" in scheduler.can_run(db)
    scheduler.set_enabled(db, owner, True)
    assert scheduler.enabled(db)
    with pytest.raises(BusinessError):
        scheduler.set_enabled(db, type("U", (), {"is_owner": False, "id": 0})(), False)


def test_luot_loi_duoc_ghi_va_bao_o_dieu_hanh(db, owner, td, monkeypatch):  # noqa: F811
    def hong(session):
        raise RuntimeError("chi tiết không lưu")
    monkeypatch.setattr(scheduler, "_impl", {"dong_bo_erp": hong})
    now = datetime.now(timezone.utc)
    with pytest.raises(RuntimeError):
        scheduler.run("dong_bo_erp", db, "n8n", now)
    v = db.get(SyncState, "sched:dong_bo_erp").value
    assert v["ok"] is False and v["loi"] == "RuntimeError" and "chi tiết" not in str(v)
    [a] = [a for a in ops_center.build(db, owner).alerts if "Lượt định kỳ" in a.text]
    assert "lỗi RuntimeError" in a.text and a.url == "/suc-khoe"


def test_luot_tre_thi_bao(db, jobs):
    scheduler.run("hop_thu", db, "n8n", _vn(2026, 12, 29, 10, 0))
    now = _vn(2026, 12, 29, 16, 45)
    rows = {r.job.code: r for r in scheduler.status(db, now)}
    assert rows["hop_thu"].late and not rows["viec_cho"].late            # lượt chưa từng ghi nhận: chờ lượt đầu, không báo
    assert [r.job.code for r in scheduler.late(db, now)] == ["hop_thu"]


def test_cong_n8n_chay_qua_bo_hen_gio(db, owner, td, monkeypatch):  # noqa: F811
    import inspect

    from app import n8n_api
    assert set(scheduler._impl) == {"viec_cho", "lap_lich", "dong_bo_erp", "hop_thu"}
    assert 'scheduler.run("dong_bo_erp", session, "n8n")' in inspect.getsource(n8n_api.erp_sync_route)


def test_trang_suc_khoe(db, owner, td, browser):  # noqa: F811
    h = health.build(db, owner)
    assert [c.client.id for c in h.clients] == [td.id]
    names = {x.name: x.state for x in h.clients[0].checks}
    assert names["Facebook Page"] == "off" and set(names) >= {"Web (WordPress)", "Search Console", "GA4", "Zalo OA", "YouTube", "TikTok", "Google Business"}
    assert {x.name: x.state for x in h.system}["Zalo nhắc việc"] == "bad" and h.bad >= 1
    browser.login("tuan")
    page = browser.get("/suc-khoe").text
    assert "Sức khỏe kết nối" in page and "Lượt định kỳ" in page and "8:00 và 16:00 mỗi ngày" in page
    assert "Lượt đăng theo kênh" in page and "Tắt hẹn giờ trong app" in page and "Cần sửa" in page
    assert 'href="/suc-khoe"' in browser.get("/tu-dong").text


def test_lan_dau_len_ban_chi_ghi_moc_khong_chay_don(db, jobs):
    t = _vn(2026, 12, 29, 17, 46)
    assert scheduler.tick(db, t) == [] and jobs == []
    assert {scheduler.state(db, j.code)["by"] for j in scheduler.JOBS} == {"moc"}
    assert scheduler.late(db, t + timedelta(minutes=5)) == []
    assert scheduler.tick(db, t + timedelta(minutes=12)) == []                    # hộp thư: mới 12 phút, còn chờ n8n
    assert scheduler.tick(db, t + timedelta(minutes=14)) == ["hop_thu"]            # quá 10 + 3 phút không ai gọi
    assert scheduler.tick(db, t + timedelta(minutes=25)) == ["dong_bo_erp"]        # 18:07 + 3 phút, hộp thư mới chạy 11 phút


def test_hop_thu_tinh_theo_khoang_cach_khong_theo_phut_chan(db, jobs):
    for code in ("dong_bo_erp", "viec_cho", "lap_lich"):
        scheduler.run(code, db, "n8n", _vn(2026, 12, 29, 16, 7))
    scheduler.run("hop_thu", db, "n8n", _vn(2026, 12, 29, 16, 5))                  # n8n chạy lệch phút chẵn
    jobs.clear()
    assert scheduler.tick(db, _vn(2026, 12, 29, 16, 14)) == [] and jobs == []      # qua mốc 16:10 nhưng n8n vẫn đúng nhịp
    assert scheduler.run("hop_thu", db, "n8n", _vn(2026, 12, 29, 16, 15))["ok"]
    assert scheduler.tick(db, _vn(2026, 12, 29, 16, 29)) == ["hop_thu"]
