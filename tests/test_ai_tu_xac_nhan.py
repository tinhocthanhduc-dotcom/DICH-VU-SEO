"""AI trên Z2 tự đối chiếu thông số và tự tick "Đã xác nhận" (anh Tuấn 07/12/2026: bỏ hoàn toàn bước tick tay).

Bộ ảnh sản phẩm: AI trả lời từng dòng, app soát lại bằng luật (chỉ tick giá trị có trên trang web, giá / bảo hành luôn
bỏ), ghi lý do, báo Zalo dòng bị sửa / bỏ. AI lỗi hoặc máy Z2 không nhận việc thì máy đối chiếu thẳng với web.
Hồ sơ marketing sản phẩm: dòng Chưa kiểm khớp web → Đã kiểm, còn lại → Giả định, rồi tự xác nhận.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import product_sets, spec_confirm
from app import products as psvc
from app.main import app
from app.models import MediaProject, OutboxEvent, ProductBrief, ProductSheet, WebItem
from tests.test_thong_so import _shop, noi_bo, owner  # noqa: F401  (fixture dùng chung)

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
WEB_SPECS = [["20 trang/phút", "Tốc độ in"], ["64 MB", "Bộ nhớ"], ["USB, Wi-Fi", "Kết nối"], ["150 tờ", "Khay giấy"]]
PRODUCT = {"id": "21", "name": "Máy in HP Laser 108w", "image": "https://thanhduc.vn/wp-content/uploads/hp108w.jpg",
           "url": "https://thanhduc.vn/sp/hp-108w", "text": "Máy in HP Laser 108w nhỏ gọn, in 20 trang/phút.",
           "specs": "\n".join(f"{v} | {lab}" for v, lab in WEB_SPECS)}


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def web(db, noi_bo):  # noqa: F811
    w = WebItem(client_id=noi_bo.id, kind="product", wp_id=21, title="Máy in HP Laser 108w",
                link="https://thanhduc.vn/sp/hp-108w", specs=WEB_SPECS,
                content="Máy in HP Laser 108w nhỏ gọn, in 20 trang/phút, khay 150 tờ.")
    db.add(w)
    db.commit()
    return w


def _sheet(db, owner, noi_bo, extra=()):  # noqa: F811
    sheet = product_sets.create_set(db, owner, noi_bo.id, PRODUCT, http=_shop())
    if extra:
        rows = sheet.rows
        form = {"label": [r["label"] for r in rows] + [e[0] for e in extra],
                "value": [r["value"] for r in rows] + [e[1] for e in extra],
                "source": [r["source"] for r in rows] + ["Nhập tay"] * len(extra), "ok": []}
        sheet = product_sets.save_sheet(db, owner, sheet.id, form)
    return sheet


def _row(sheet, label):
    return next(r for r in sheet.rows if r["label"] == label)


def test_ai_doi_chieu_roi_tu_tick(api, db, owner, noi_bo, web):  # noqa: F811
    sheet = _sheet(db, owner, noi_bo, extra=[("Khay phụ", "500 tờ"), ("Giá bán", "2.990.000đ")])
    assert not any(r["ok"] for r in sheet.rows)
    p03 = product_sets.set_projects(db, sheet)["03"]
    assert p03.ai_task == "KIEM_TS" and p03.ai_status == "QUEUED"

    jobs = api.get("/ai/anh/chu?may=codex", headers=KEY).json()
    job = next(j for j in jobs if j["id"] == p03.id)
    assert job["loai"] == "KIEM_TS" and "Khay phụ | 500 tờ" in job["lenh"] and "64 MB | Bộ nhớ" in job["lenh"]

    rows = db.get(ProductSheet, sheet.id).rows
    no = {r["label"]: i + 1 for i, r in enumerate(rows)}
    answer = {"dong": [{"so": no["Tốc độ in"], "ket_qua": "dat", "ly_do": "Trang ghi 20 trang/phút"},
                       {"so": no["Bộ nhớ"], "ket_qua": "sua", "gia_tri": "128 MB", "ly_do": "bịa"},
                       {"so": no["Kết nối"], "ket_qua": "dat"},
                       {"so": no["Sức chứa giấy"], "ket_qua": "dat"},
                       {"so": no["Khay phụ"], "ket_qua": "dat", "ly_do": "AI đoán"},
                       {"so": no["Giá bán"], "ket_qua": "dat"}]}
    r = api.post(f"/ai/anh/chu/{p03.id}/tra-loi", headers=KEY, json={"tra_loi": json.dumps(answer)})
    assert r.status_code == 200, r.text
    db.expire_all()
    sheet = db.get(ProductSheet, sheet.id)
    assert _row(sheet, "Tốc độ in")["ok"] and _row(sheet, "Tốc độ in")["ai"]["kq"] == "DAT"
    assert _row(sheet, "Tốc độ in")["ai"]["ly_do"] == "Trang ghi 20 trang/phút"
    assert _row(sheet, "Kết nối")["ok"] and _row(sheet, "Sức chứa giấy")["ok"]
    # AI đề nghị sửa sang giá trị không có trên web: bỏ, giữ nguyên giá trị cũ
    assert not _row(sheet, "Bộ nhớ")["ok"] and _row(sheet, "Bộ nhớ")["value"] == "64 MB"
    assert _row(sheet, "Bộ nhớ")["ai"]["kq"] == "BO"
    # AI cho đạt nhưng web không có: không tick; giá tiền thì luôn bỏ
    assert not _row(sheet, "Khay phụ")["ok"] and "không thấy" in _row(sheet, "Khay phụ")["ai"]["ly_do"]
    assert not _row(sheet, "Giá bán")["ok"] and "giá" in _row(sheet, "Giá bán")["ai"]["ly_do"].lower()
    assert spec_confirm.pending(sheet) == []
    p03 = db.get(MediaProject, p03.id)
    assert p03.ai_task == "" and ["20 trang/phút", "Tốc độ in"] in p03.specs
    assert product_sets.latest_image(p03) is not None                  # đã tự ghép ảnh 03
    assert product_sets.set_projects(db, sheet)["04"].ai_task == "CHON_MUA"   # tự giao Codex soạn chữ ảnh 04
    assert any("Tự đối chiếu thông số: 3 đạt, 0 sửa theo web, 3 bỏ" in h["action"] for h in sheet.history)
    ev = db.scalars(select(OutboxEvent).where(OutboxEvent.topic == "SP_THONG_SO")).all()
    assert len(ev) == 1 and "Khay phụ" in ev[0].payload["dong"]

    # Người bỏ tick một dòng AI đã tick: AI không tick lại
    rows = sheet.rows
    form = {"label": [r["label"] for r in rows], "value": [r["value"] for r in rows],
            "source": [r["source"] for r in rows], "ok": [str(i) for i, r in enumerate(rows)
                                                          if r["ok"] and r["label"] != "Kết nối"]}
    sheet = product_sets.save_sheet(db, owner, sheet.id, form)
    assert not _row(sheet, "Kết nối")["ok"] and _row(sheet, "Kết nối")["ai"]["kq"] == "DAT"
    assert spec_confirm.pending(sheet) == []


def test_ai_sai_nhan_trung_thi_sua_theo_web(db, owner, noi_bo, web):  # noqa: F811
    sheet = _sheet(db, owner, noi_bo)
    rows = [dict(r) for r in sheet.rows]
    for r in rows:
        if r["label"] == "Bộ nhớ":
            r["value"] = "32 MB"
    sheet.rows = rows
    db.commit()
    p03 = product_sets.set_projects(db, sheet)["03"]
    p03.ai_status = "RUNNING"
    db.commit()
    no = next(i for i, r in enumerate(sheet.rows) if r["label"] == "Bộ nhớ") + 1
    spec_confirm.apply_answer(db, p03, {"dong": [{"so": no, "ket_qua": "dat"}]}, "Codex (Z2)")
    db.commit()
    sheet = db.get(ProductSheet, sheet.id)
    assert _row(sheet, "Bộ nhớ")["value"] == "64 MB" and _row(sheet, "Bộ nhớ")["ok"]
    assert _row(sheet, "Bộ nhớ")["ai"]["kq"] == "SUA"
    # dòng AI không trả lời: bỏ, có lý do
    assert _row(sheet, "Tốc độ in")["ai"]["kq"] == "BO" and "không trả lời" in _row(sheet, "Tốc độ in")["ai"]["ly_do"]


def test_ai_loi_thi_may_tu_doi_chieu_voi_web(api, db, owner, noi_bo, web):  # noqa: F811
    sheet = _sheet(db, owner, noi_bo)
    p03 = product_sets.set_projects(db, sheet)["03"]
    api.get("/ai/anh/chu?may=codex", headers=KEY)
    r = api.post(f"/ai/anh/chu/{p03.id}/tra-loi", headers=KEY, json={"tra_loi": "không có json"})
    assert r.status_code == 422
    db.expire_all()
    sheet = db.get(ProductSheet, sheet.id)
    assert all(r["ok"] for r in sheet.rows)   # mọi dòng lấy từ web đều khớp web
    assert all(r["ai"]["boi"].startswith(spec_confirm.RULES) for r in sheet.rows)
    assert db.get(MediaProject, p03.id).ai_task == ""


def test_quet_moi_gio_khi_z2_khong_nhan_viec(db, owner, noi_bo, web):  # noqa: F811
    sheet = _sheet(db, owner, noi_bo)
    p03 = product_sets.set_projects(db, sheet)["03"]
    p03.ai_changed_at = datetime.now(timezone.utc) - timedelta(hours=7)
    db.commit()
    spec_confirm.sweep(db)
    db.expire_all()
    sheet = db.get(ProductSheet, sheet.id)
    assert all(r["ok"] for r in sheet.rows) and "chưa nhận việc" in sheet.rows[0]["ai"]["boi"]


def test_trang_bo_anh_hien_ket_qua_ai(browser, db, owner, noi_bo, web):  # noqa: F811
    sheet = _sheet(db, owner, noi_bo)
    browser.login("tuan")
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "AI trên Z2 tự đối chiếu" in page and "Đang chờ AI trên Z2 nhận việc đối chiếu" in page
    spec_confirm.by_rules(db, db.get(ProductSheet, sheet.id))
    db.commit()
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "AI: Đạt" in page


def test_ho_so_san_pham_tu_xac_nhan(db, owner, noi_bo, web):  # noqa: F811
    p = psvc.save_manual(db, owner, noi_bo.id, {"ext_code": "TD-0108", "name": "Máy in HP Laser 108w", "brand": "HP",
                                                "model": "108w", "unit": "cái"})
    psvc.link_web(db, owner, p.id, web.id)
    psvc.save_brief(db, owner, p.id, {"fact_text_0": "Dùng cho văn phòng nhỏ", "fact_kind_0": "CHUA_KIEM"})
    b = psvc.draft_from_web(db, owner, p.id)
    assert b.status == "NHAP"
    spec_confirm.sweep(db)
    db.expire_all()
    b = db.get(ProductBrief, b.id)
    assert b.status == "DA_KIEM" and b.checked_by == spec_confirm.RULES
    kinds = {f["text"]: f["kind"] for f in b.facts}
    assert kinds["Tốc độ in: 20 trang/phút"] == "DA_KIEM" and kinds["Dùng cho văn phòng nhỏ"] == "GIA_DINH"
    assert "Dùng cho văn phòng nhỏ" not in [f["text"] for f in psvc.verified_facts(b)]


def test_phieu_bo_anh_doi_ai_tu_duyet_va_len_web(db, make_user):
    """Phiếu Bộ ảnh Đội AI: thông số đã đối chiếu xong → AI tự duyệt ảnh và đưa lên trang sản phẩm, chữ phiếu cũ đổi."""
    from datetime import date
    from app import content, studio
    from app.clients import ClientInput, create_client
    from app.models import TeamTask
    from tests.test_bo_anh import _woo
    boss = make_user("chu", "owner")
    c = create_client(db, boss, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    content.save_connection(db, boss, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    state = {"images": [11], "uploads": []}
    http = _woo(state)
    pr = studio.products(db, boss, c.id, "108w", http=http)[0]
    sheet = product_sets.create_set(db, boss, c.id, pr, http=http)
    t = TeamTask(client_id=c.id, week_start=date(2026, 12, 7), role="THIET_KE", kind="BO_ANH", ref=f"sheet:{sheet.id}",
                 title=sheet.title, reason="Đã điền 8 dòng thông số từ web, " + spec_confirm.OLD_REASON, status="GIAO")
    db.add(t)
    db.commit()
    assert spec_confirm.auto_sets(db, boss, http) == 0          # còn dòng chờ đối chiếu: chưa duyệt
    assert spec_confirm.NEW_REASON in db.get(TeamTask, t.id).reason
    spec_confirm.by_rules(db, db.get(ProductSheet, sheet.id))
    db.commit()
    p04 = product_sets.set_projects(db, db.get(ProductSheet, sheet.id))["04"]
    product_sets.apply_choose(db, p04, {"phu_hop": ["Văn phòng nhỏ"]}, "Codex")  # Codex soạn xong chữ ảnh 04
    db.commit()
    assert spec_confirm.auto_sets(db, boss, http) == 1
    db.expire_all()
    sheet = db.get(ProductSheet, sheet.id)
    assert all(p.status == "DONE" for p in product_sets.set_projects(db, sheet).values())
    assert len(state["uploads"]) >= 3 and any("tự duyệt bộ ảnh" in h["actor"] for h in sheet.history)
