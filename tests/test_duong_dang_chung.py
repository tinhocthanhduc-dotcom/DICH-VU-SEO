"""Một đường đăng chung cho mọi kênh, bước 1 (Marketing 2.0 Đợt 2, 29/12/2026): app/publish_flow.py."""
from datetime import datetime, timedelta, timezone

from app import ops_center, publish_flow
from app.models import SyncState
from tests.test_doi_ai import no_network, owner, td  # noqa: F401

NOW = datetime(2026, 12, 29, 7, 0, tzinfo=timezone.utc)


def _steps(monkeypatch, fns):
    monkeypatch.setattr(publish_flow, "STEPS", tuple(publish_flow.Step(c, f"Kênh {c}", f) for c, f in fns.items()))


def test_mot_kenh_loi_khong_chan_kenh_khac_va_dem_loi_lien_tiep(db, monkeypatch):
    called = []

    def hong(session):
        called.append("A")
        raise RuntimeError("chi tiết lỗi không được lưu")

    def tot(session):
        called.append("B")
        return {"dang": 2, "loi": 0, "ghi_chu": "chữ không lưu"}

    _steps(monkeypatch, {"A": hong, "B": tot})
    for k in range(3):
        out = publish_flow.run(db, NOW + timedelta(hours=k))
    assert called == ["A", "B"] * 3
    assert out["A"] == {"at": (NOW + timedelta(hours=2)).isoformat(), "ok": False, "ket_qua": {}, "loi": "RuntimeError",
                        "loi_lien_tiep": 3}
    assert out["B"]["ok"] and out["B"]["ket_qua"] == {"dang": 2, "loi": 0} and out["B"]["loi_lien_tiep"] == 0
    assert "chi tiết" not in str(db.get(SyncState, publish_flow.KEY).value)
    [bad] = publish_flow.failing(db)
    assert bad.code == "A" and bad.fails == 3
    rows = {r.code: r for r in publish_flow.status(db)}
    assert rows["B"].result == "dang 2" and rows["B"].at == NOW + timedelta(hours=2)
    _steps(monkeypatch, {"A": lambda s: 4, "B": tot})       # kênh chạy lại được: hết đếm lỗi
    assert publish_flow.run(db, NOW + timedelta(hours=3))["A"] == {
        "at": (NOW + timedelta(hours=3)).isoformat(), "ok": True, "ket_qua": {"so": 4}, "loi": "", "loi_lien_tiep": 0}
    assert publish_flow.failing(db) == []


def test_du_cac_kenh_va_luot_moi_gio_di_qua_duong_chung(db, monkeypatch):
    assert [s.code for s in publish_flow.STEPS] == ["FACEBOOK", "VIDEO_FACEBOOK", "VIDEO_YOUTUBE", "VIDEO_TIKTOK",
                                                    "VIDEO_ZALO", "ZALO", "GOOGLE", "LUOT_XEM", "BAI_RA_KHACH"]
    import inspect

    from app import n8n_api
    src = inspect.getsource(n8n_api.erp_sync)
    assert "publish_flow.run(session)" in src and "google_posts.run_due" not in src and "facebook.run_due" not in src
    out = publish_flow.run(db, NOW)        # database trống, chưa nối kênh nào: mọi kênh chạy qua, không lỗi
    assert all(v["ok"] for v in out.values()) and len(out) == 9


def test_dieu_hanh_bao_va_trang_tu_dong_co_bang(db, owner, td, monkeypatch, browser):  # noqa: F811
    def hong(session):
        raise ValueError("x")
    _steps(monkeypatch, {"GOOGLE": hong})
    for k in range(publish_flow.ALERT_AFTER - 1):
        publish_flow.run(db, NOW + timedelta(hours=k))
    assert not [a for a in ops_center.build(db, owner).alerts if "Lượt đăng" in a.text]    # chưa đủ 3 lượt: chưa báo
    publish_flow.run(db, NOW + timedelta(hours=5))
    [a] = [a for a in ops_center.build(db, owner).alerts if "Lượt đăng" in a.text]
    assert a.level == "error" and "lỗi 3 lượt liên tiếp (ValueError)" in a.text and a.url == "/tu-dong#luot-dang"
    browser.login("tuan")
    page = browser.get("/tu-dong").text
    assert "Lượt đăng theo kênh" in page and "Lỗi 3 lượt liên tiếp" in page and "Kênh GOOGLE" in page
