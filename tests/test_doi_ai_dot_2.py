"""Đội AI đợt 2: soát chéo (máy kia soát, chưa đạt thì viết lại 1 lần), tự đăng có hẹn giờ có báo trước + Hoãn,
phiếu link nội bộ, giao ban tuần."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app import content, cross_check, n8n_api, team
from app import autopublish_policy
from app.clients import ClientInput, create_client, save_brand
from app.models import ContentItem, Keyword, TeamTask

SAT = date(2026, 11, 14)
MON = date(2026, 11, 16)
AI = "TIÊU ĐỀ: Nạp mực Bình Tân\nMÔ TẢ: x\nNỘI DUNG:\nBài ngắn."


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1",
                                             website="https://thanhduc.vn"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân", "forbidden": "Không ghi giá"})
    c.team_on, c.auto_write = True, True
    db.add(Keyword(client_id=c.id, keyword="nạp mực bình tân", keyword_plain="nạp mực bình tân", area="Bình Tân",
                   status="CHOSEN"))
    db.commit()
    return c


def _write(db, may="codex", text=AI):
    jobs = content.ai_take_jobs(db, may)
    assert jobs, "không có bài cho máy viết"
    return content.ai_submit(db, jobs[0]["id"], text)


def test_soat_cheo_may_kia_soat_chua_dat_thi_viet_lai_mot_lan(db, owner, td):
    t = team.run_client(db, owner, td.id, SAT).made[0]
    item = _write(db)
    assert item.qc["status"] == "CHO" and item.qc["by"] == "claude"
    assert cross_check.take(db, "codex") == []                      # máy viết không tự soát bài mình
    jobs = cross_check.take(db, "claude")
    assert len(jobs) == 1 and "Không ghi giá" in jobs[0]["lenh"] and "Bài ngắn." in jobs[0]["lenh"]
    team.refresh(db, [td.id])
    assert db.get(TeamTask, t.id).status == "GIAO"                   # đang soát: chưa tính giờ chờ duyệt
    # Máy soát đồng ý nhưng bài quá ngắn (điểm SEO thấp) → tự viết lại một lần kèm góp ý.
    out = cross_check.submit(db, item.id, json.dumps({"dat": True, "loi": []}))
    db.refresh(item)
    assert out["status"] == "VIET_LAI" and item.ai_status == "QUEUED" and item.qc["tries"] == 1
    assert any("Điểm SEO" in n for n in item.qc["notes"])
    assert "BẢN SỬA THEO GÓP Ý" in content.build_prompt(item)
    item = _write(db, text=AI.replace("Bài ngắn.", "Bài vẫn ngắn có ghi giá 100.000đ."))
    assert item.qc["status"] == "CHO" and item.qc["tries"] == 1
    cross_check.take(db, "claude")
    cross_check.submit(db, item.id, json.dumps({"dat": False, "loi": ["Có ghi giá 100.000đ, thương hiệu cấm"]}))
    db.refresh(item)
    assert item.qc["status"] == "KHONG_DAT" and item.ai_status is None  # không viết lại lần 2
    assert item.status == "DRAFT" and not cross_check.passed(item)
    team.refresh(db, [td.id])
    t = db.get(TeamTask, t.id)
    assert t.status == "CHO_DUYET" and "Chưa đạt soát chéo" in t.note and t.ready_at is not None


def test_dat_soat_cheo_khi_may_dong_y_va_du_diem(db, owner, td, monkeypatch):
    team.run_client(db, owner, td.id, SAT)
    item = _write(db)
    cross_check.take(db, "claude")
    monkeypatch.setattr("app.seo_score.score_draft", lambda i: (82, []))
    cross_check.submit(db, item.id, "Kết quả: " + json.dumps({"dat": True, "loi": []}))
    db.refresh(item)
    assert item.qc["status"] == "DAT" and item.qc["score"] == 82 and cross_check.passed(item)
    assert any(e.action == "Đạt soát chéo" for e in item.events)


def _ready(db, td, kind, ref, hours_ago, now):
    t = TeamTask(client_id=td.id, week_start=MON, role="SEO" if kind != "ANH_DD" else "THIET_KE", kind=kind, ref=ref,
                 title=f"Việc {ref}", status="CHO_DUYET", ready_at=now - timedelta(hours=hours_ago))
    db.add(t)
    db.commit()
    return t


def test_tu_dang_co_bao_truoc_va_hoan(db, owner, td, monkeypatch):
    now = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)   # 8:00 sáng giờ VN
    autopublish_policy.save(db, None, td, True, 24, 48, 70)  # bật tự đăng (chính sách có phiên bản)
    fix = content.create_item(db, owner, td.id, "Sửa bài cũ", update_ref="post:11")
    new = content.create_item(db, owner, td.id, "Bài mới")
    for i in (fix, new):
        content.set_body(db, owner, i.id, pasted=AI)
        i.ai_status = None
    db.commit()
    t_fix = _ready(db, td, "BAI_SUA", f"content:{fix.id}", 30, now)
    t_new = _ready(db, td, "BAI_MOI", f"content:{new.id}", 50, now)
    t_held = _ready(db, td, "BAI_SUA", f"content:{fix.id}x", 30, now)
    t_held.hold = True
    db.commit()
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))

    r = team.autopublish(db, owner, now)                     # lần 1: chỉ báo trước, chưa đăng
    assert r.published == [] and [t.id for t, _ in r.upcoming] == [t_fix.id]   # bài mới chưa đạt soát: không tự đăng
    assert db.get(TeamTask, t_fix.id).notified_at == now
    r = team.autopublish(db, owner, now + timedelta(minutes=30))   # báo chưa đủ 1 giờ
    assert r.published == []
    r = team.autopublish(db, owner, now + timedelta(hours=8))      # lần nhắn 16:00: đăng
    assert [t.id for t in r.published] == [t_fix.id] and done == [fix.id]
    t = db.get(TeamTask, t_fix.id)
    assert t.status == "XONG" and t.data["auto"] is True and "tự đăng sau 24 giờ" in t.note

    # Bài mới đạt soát chéo + đủ điểm: tự đăng sau 48 giờ; anh bấm Hoãn thì không.
    new = db.get(ContentItem, new.id)
    new.qc = {"status": "DAT", "score": 80}
    new.featured_ref = "anh:1"  # Đợt 2 tự đăng hoàn toàn: bài mới phải có ảnh
    db.commit()
    later = now + timedelta(hours=9)
    assert [t.id for t, _ in team.autopublish(db, owner, later).upcoming] == [t_new.id]
    team.set_hold(db, owner, t_new.id, True)
    r = team.autopublish(db, owner, later + timedelta(hours=8))
    assert r.published == [] and r.upcoming == [] and done == [fix.id]
    team.set_hold(db, owner, t_new.id, False)
    assert db.get(TeamTask, t_new.id).notified_at is None           # bỏ hoãn thì phải báo lại


def test_tat_tu_dang_hoac_khach_ngoai_thi_khong_tu_dang(db, owner, td, make_user):
    now = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
    item = content.create_item(db, owner, td.id, "Sửa bài", update_ref="post:1")
    content.set_body(db, owner, item.id, pasted=AI)
    item.ai_status = None
    db.commit()
    _ready(db, td, "BAI_SUA", f"content:{item.id}", 99, now)
    assert team.autopublish(db, owner, now).upcoming == []          # chưa bật tự đăng
    autopublish_policy.save(db, None, td, True, 24, 48, 70)
    td.package = "CO_BAN"
    db.commit()
    assert team.autopublish(db, owner, now).upcoming == []          # khách ngoài: luôn duyệt tay


def test_tin_zalo_bao_truoc_kem_link_hoan(db, owner, td):
    now = datetime.now(timezone.utc)
    autopublish_policy.save(db, None, td, True, 24, 48, 70)  # bật tự đăng (chính sách có phiên bản)
    item = content.create_item(db, owner, td.id, "Sửa bài cũ", update_ref="post:11")
    content.set_body(db, owner, item.id, pasted=AI)
    item.ai_status = None
    db.commit()
    t = _ready(db, td, "BAI_SUA", f"content:{item.id}", 30, now)
    msg = n8n_api.summary(db, "https://app")["tin"]
    assert "Đội AI sẽ tự đăng nếu anh không bấm Hoãn (1):" in msg
    assert f"Bài sửa: Việc content:{item.id}" in msg and f"https://app/doi-ai?khach={td.id}#phieu-{t.id}" in msg


def test_phieu_link_noi_bo_va_giao_ban(db, owner, td, monkeypatch):
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    td.weekly_posts, td.team_quota = 0, {"anh_dd": 0, "bo_anh": 0, "link": 2}
    db.commit()

    class S:
        def __init__(self, i):
            self.id = i
    monkeypatch.setattr("app.link_suggest.refresh", lambda s, c: 3)
    monkeypatch.setattr("app.link_suggest.pending", lambda s, cid: [S(1), S(2), S(3)])
    t = team.run_client(db, owner, td.id, SAT).made[-1]
    assert t.kind == "LINK" and t.status == "CHO_DUYET" and t.data == {"ids": [1, 2]} and t.ready_at
    assert team.link(t) == f"/khach-hang/{td.id}/lien-ket"
    lines = team.brief(db, td, MON)
    assert any("giao" in ln and "SEO" in ln for ln in lines) and lines[-1].startswith("Tự đăng: tắt")


def test_trang_doi_ai_hoan(db, owner, td, browser):
    autopublish_policy.save(db, None, td, True, 24, 48, 70)  # bật tự đăng (chính sách có phiên bản)
    db.commit()
    now = datetime.now(timezone.utc)
    item = content.create_item(db, owner, td.id, "Sửa bài cũ", update_ref="post:11")
    content.set_body(db, owner, item.id, pasted=AI)
    item.ai_status = None
    db.commit()
    t = _ready(db, td, "BAI_SUA", f"content:{item.id}", 2, now)
    browser.login("tuan")
    page = browser.get(f"/doi-ai?khach={td.id}&tuan={MON.isoformat()}")
    assert "Tự đăng:" in page.text and "Hoãn, không tự đăng" in page.text and "Giao ban" in page.text
    r = browser.submit(f"/doi-ai/{td.id}/hoan", {"id": str(t.id), "tuan": MON.isoformat()}, page=f"/doi-ai?khach={td.id}")
    assert r.status_code == 303 and "Đã hoãn" in browser.get(r.headers["location"]).text
    db.expire_all()
    assert db.get(TeamTask, t.id).hold is True


def test_bat_24h_nhung_bai_moi_van_duyet_tay(db, owner, td):
    """Anh Tuấn 17/11: bỏ chạy thử, bật tự đăng 24h, bài mới vẫn chờ duyệt (bỏ tick "Bài web mới cũng tự đăng")."""
    now = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
    team.save_settings(db, owner, td.id, {"weekly_posts": "3", "anh_dd": "1", "bo_anh": "0", "link": "5",
                                          "tu_dang": "1", "cho_sua": "24", "cho_moi": "48", "diem_moi": "70"})
    assert team.auto(td)["tu_dang"] == 1 and team.auto(td)["tu_dang_moi"] == 0
    fix = content.create_item(db, owner, td.id, "Sửa bài cũ", update_ref="post:11")
    new = content.create_item(db, owner, td.id, "Bài mới")
    for i in (fix, new):
        content.set_body(db, owner, i.id, pasted=AI)
        i.ai_status = None
    new.qc = {"status": "DAT", "score": 90}
    new.featured_ref = "anh:1"
    db.commit()
    t_fix = _ready(db, td, "BAI_SUA", f"content:{fix.id}", 30, now)
    t_new = _ready(db, td, "BAI_MOI", f"content:{new.id}", 99, now)
    assert team.wait_hours(db, t_fix, td) == 24 and team.wait_hours(db, t_new, td) is None
    assert [t.id for t, _ in team.autopublish(db, owner, now).upcoming] == [t_fix.id]
    team.save_settings(db, owner, td.id, {"weekly_posts": "3", "anh_dd": "1", "bo_anh": "0", "link": "5",
                                          "tu_dang": "1", "tu_dang_moi": "1", "cho_sua": "24", "cho_moi": "48",
                                          "diem_moi": "70"})
    assert team.wait_hours(db, t_new, td) == 48 and team.auto(td)["version"] == 2
