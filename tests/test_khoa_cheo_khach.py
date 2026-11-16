"""Growth OS Đợt 4 (D4-5): khóa chéo khách ở database + bộ test rò dữ liệu mở rộng cho các đường mới của Đợt 4.

Quét tự động: MỌI khóa ngoại từ bảng có client_id sang bảng khác cũng có client_id phải có khóa ghép
(client_id, cột) → (client_id, id). Bảng / quan hệ mới thêm sau cũng bị kiểm."""
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app import ai_gate, autopublish_policy, campaigns, ops_center
from app import products as psvc
from app.clients import ClientInput, assign_member, create_client
from app.models import AiRun, Budget, BudgetReservation, CampaignPlan, ContentItem, Publication, TeamTask


def test_moi_quan_he_giua_hai_bang_cua_khach_deu_co_khoa_ghep(engine):
    insp = sa.inspect(engine)
    tables = {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names()}
    missing = []
    for t, cols in tables.items():
        if "client_id" not in cols:
            continue
        fks = insp.get_foreign_keys(t)
        for fk in fks:
            ref = fk["referred_table"]
            if ref == "clients" or "client_id" not in tables.get(ref, set()) or "client_id" in fk["constrained_columns"]:
                continue
            col = fk["constrained_columns"][0]
            if not any(f["referred_table"] == ref and set(f["constrained_columns"]) == {"client_id", col} for f in fks):
                missing.append(f"{t}.{col} -> {ref}")
    assert not missing, "Thiếu khóa ghép cùng khách:\n" + "\n".join(sorted(missing))


def test_khoa_ghep_da_kiem_ca_du_lieu_cu(engine):
    with engine.connect() as conn:
        bad = conn.execute(sa.text("select conname from pg_constraint where conname like '%_cung_khach' "
                                   "and not convalidated")).scalars().all()
        n = conn.execute(sa.text("select count(*) from pg_constraint where conname like '%_cung_khach'")).scalar()
    assert n >= 11 and bad == []


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def two(db, owner):
    a = create_client(db, owner, ClientInput(name="Khách A", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    b = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    return a, b


def test_database_chan_tro_sang_khach_khac(db, owner, two):
    a, b = two
    item_b = ContentItem(client_id=b.id, title="Bài B")
    db.add(item_b)
    db.commit()
    db.add(Publication(client_id=a.id, content_id=item_b.id, channel="WEB"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    run_b = AiRun(client_id=b.id, kind="VIET_BAI", ref_id=item_b.id)
    bud_a = Budget(client_id=a.id, period="2026-11")
    db.add_all([run_b, bud_a])
    db.commit()
    db.add(BudgetReservation(client_id=a.id, budget_id=bud_a.id, kind="VIET_BAI", ref_id=1, ai_run_id=run_b.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


class FakeList:
    def __init__(self, data):
        self.data = data

    def __call__(self, key):
        return self.data.get(key, [])


@pytest.fixture
def b_objects(db, owner, two):
    a, b = two
    p = psvc.save_manual(db, owner, b.id, {"ext_code": "TD-0099", "name": "Hộp mực B", "model": "B1"})
    camp = campaigns.create(db, owner, b.id, {"name": "B tháng 1", "goal": "DOANH_SO", "start_date": "2027-01-11",
                                              "end_date": "2027-02-07", "ref_code": "TDB1X"},
                            FakeList({"product_ids": [str(p.id)], "channels": ["WEB"]}))
    campaigns.save_plan(db, owner, camp.id, {"message": "Bản B", "schedule": "Tuần 1 | Web | Bài B"})
    item = ContentItem(client_id=b.id, title="Bài B", body="Nội dung", status="DRAFT")
    db.add(item)
    db.flush()
    t = TeamTask(client_id=b.id, week_start=date(2026, 11, 16), role="SEO", kind="BAI_SUA", ref=f"content:{item.id}",
                 title="Phiếu B", status="CHO_DUYET", ready_at=datetime.now(timezone.utc) - timedelta(hours=1))
    db.add(t)
    autopublish_policy.save(db, owner, b, True, 24, 48, 70)
    ai_gate.set_budget(db, b.id, ai_gate.period_of(), 1, None)
    bud = db.scalar(sa.select(Budget).where(Budget.client_id == b.id))
    bud.used_calls = 1
    db.commit()
    return {"camp": camp, "item": item, "task": t}


def test_nhan_vien_khach_a_khong_dung_duoc_nut_dieu_hanh_cua_khach_b(browser, db, owner, two, b_objects, make_user):
    a, b = two
    nv = make_user("nhanvien", "editor")
    assign_member(db, owner, a.id, nv.id, True)
    o = ops_center.build(db, nv)
    assert o.queue == [] and o.campaigns == [] and not any("Khách B" in x.text or b.code in x.text for x in o.alerts)
    browser.login("nhanvien")
    page = browser.get("/dieu-hanh").text
    assert "Phiếu B" not in page and "B tháng 1" not in page and b.code not in page
    t, camp, item = b_objects["task"], b_objects["camp"], b_objects["item"]
    for url in (f"/dieu-hanh/phieu/{t.id}/hoan", f"/dieu-hanh/phieu/{t.id}/tu-choi", f"/dieu-hanh/ke-hoach/{camp.id}/duyet",
                f"/dieu-hanh/bai/{item.id}/duyet"):
        r = browser.submit(url, {}, page="/dieu-hanh")
        assert r.status_code >= 400 or "loi=" in r.headers.get("location", ""), url
    for url, data in (("/chi-phi-ai/ngan-sach", {"client_id": str(b.id), "limit_calls": "999"}),
                      ("/chi-phi-ai/chinh-sach", {"client_id": str(b.id), "mode": "BYOK"}),
                      ("/chi-phi-ai/phi-goi", {"codex": "1"})):
        assert browser.submit(url, data, page="/dieu-hanh").status_code == 403, url
    assert browser.get("/chi-phi-ai").status_code == 403
    db.expire_all()
    assert db.get(TeamTask, t.id).hold is False and db.get(TeamTask, t.id).status == "CHO_DUYET"
    assert db.get(ContentItem, item.id).status == "DRAFT"
    assert db.scalar(sa.select(CampaignPlan).where(CampaignPlan.campaign_id == camp.id)).status == "NHAP"
    assert db.scalar(sa.select(Budget).where(Budget.client_id == b.id)).limit_calls == 1
    assert db.get(type(b), b.id).ai_policy == {}
