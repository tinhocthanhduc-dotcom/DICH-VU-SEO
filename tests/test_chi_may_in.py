"""Bộ ảnh sản phẩm chỉ làm cho máy in (anh Tuấn 29/12/2026): Đội AI chỉ xếp máy in, phiếu cũ của mực/linh kiện bị bỏ."""
from datetime import date

import pytest

from app import content, printer_only, spec_confirm, team, web_index
from app.clients import ClientInput, create_client
from app.models import MediaProject, ProductSheet, TeamTask, WebItem

SAT = date(2026, 11, 14)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="0",
                                             website="https://thanhduc.vn"))
    c.auto_write, c.team_on, c.team_quota = False, True, {"bo_anh": 5, "anh_dd": 0}
    db.commit()
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _w(**kw):
    return WebItem(kind="product", **kw)


def test_nhan_biet_may_in_theo_danh_muc_roi_theo_ten():
    assert printer_only.is_printer(_w(title="Epson l6370 in-scan-copy", categories=["Máy in mới", "Máy in epson"]))
    assert printer_only.is_printer(_w(title="Canon 3300", categories=["Máy đa năng cũ"]))
    assert printer_only.is_printer(_w(title="Máy in HP 108w", categories=["Mực in"])) is False  # danh mục quyết
    assert printer_only.is_printer(_w(title="Hộp mực HP 230A", categories=["Mực in", "Mực in rẻ"])) is False
    assert printer_only.is_printer(_w(title="Trống Drum 12A", categories=["Linh kiện hộp mực"])) is False
    assert printer_only.is_printer(_w(title="Máy Scan Canon", categories=["Máy Scan"])) is False
    # chưa có danh mục (chưa đồng bộ lại web): đoán theo tên, không chắc thì chưa biết
    assert printer_only.is_printer(_w(title="Máy in Canon LBP 2900", categories=[])) is True
    assert printer_only.is_printer(_w(title="Mực in phun Epson 100 ml", categories=[])) is False
    assert printer_only.is_printer(_w(title="Epson l6370 in-scan-copy", categories=[])) is None


def test_dong_bo_web_luu_danh_muc():
    row = web_index._from_store({"id": 5, "name": "Epson L6370", "categories": [{"id": 250, "name": "Máy in mới"},
                                                                             {"id": 252, "name": "Máy in epson"}]})
    assert row["categories"] == ["Máy in mới", "Máy in epson"]


def test_doi_ai_chi_xep_bo_anh_cho_may_in(db, owner, td, monkeypatch):
    items = [("1", "Epson l6370 in-scan-copy", ["Máy in mới"], 50), ("2", "Hộp mực HP 230A", ["Mực in"], 900),
             ("3", "Trống Drum 12A", ["Linh kiện hộp mực"], 800), ("4", "Không rõ loại", [], 700),
             ("5", "Máy in Canon 2900", [], 10)]
    for wid, title, cats, impr in items:
        db.add(WebItem(client_id=td.id, kind="product", wp_id=int(wid), title=title, categories=cats,
                       featured_image=f"https://thanhduc.vn/{wid}.jpg", gsc={"impr": impr}))
    db.commit()
    got = []

    def fake_create(session, user, client_id, product, http=None):
        got.append(product["id"])
        s = ProductSheet(client_id=client_id, product_ref=product["id"], title=product["name"])
        session.add(s)
        session.commit()
        return s
    monkeypatch.setattr("app.product_sets.create_set", fake_create)
    team.run_client(db, owner, td.id, SAT)
    assert got == ["1", "5"]


def test_phieu_bo_anh_cu_cua_muc_bi_bo_va_dung_viec_ai(db, owner, td):
    db.add(WebItem(client_id=td.id, kind="product", wp_id=2, title="Hộp mực HP 230A", categories=["Mực in"]))
    db.add(WebItem(client_id=td.id, kind="product", wp_id=1, title="Epson L6370", categories=["Máy in mới"]))
    muc = ProductSheet(client_id=td.id, product_ref="2", title="Hộp mực HP 230A", batch="BO-1",
                       rows=[{"label": "Màu", "value": "Cyan", "source": "Web"}])
    may = ProductSheet(client_id=td.id, product_ref="1", title="Epson L6370", batch="BO-2")
    db.add_all([muc, may])
    db.flush()
    p = MediaProject(client_id=td.id, source_type="SAN_PHAM", source_ref="2", source_title="Hộp mực HP 230A",
                     template="THONG_SO", batch="BO-1", set_slot="03", ai_task=spec_confirm.TASK, ai_status="QUEUED")
    db.add(p)
    week = date(2026, 12, 28)
    t1 = TeamTask(client_id=td.id, week_start=week, role="THIET_KE", kind="BO_ANH", ref=f"sheet:{muc.id}", title="mực")
    t2 = TeamTask(client_id=td.id, week_start=week, role="THIET_KE", kind="BO_ANH", ref=f"sheet:{may.id}", title="máy")
    db.add_all([t1, t2])
    db.commit()
    assert printer_only.stop_others(db) == 1
    db.expire_all()
    assert db.get(TeamTask, t1.id).status == "BO" and "chỉ làm bộ ảnh cho máy in" in db.get(TeamTask, t1.id).note
    assert db.get(TeamTask, t2.id).status != "BO"
    assert db.get(MediaProject, p.id).ai_status == ""
    assert db.get(ProductSheet, muc.id).extra.get("paused")
    spec_confirm.sweep(db)  # bộ đã dừng: không giao AI đối chiếu lại
    assert db.get(MediaProject, p.id).ai_status == ""
    assert printer_only.stop_others(db) == 0  # chạy lại không làm gì thêm
