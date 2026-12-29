"""Dọn 15 phút (11/12/2026): một màn gom mọi việc chờ anh, mỗi việc 1–2 chạm, sáng Thứ 2 Zalo nhắc."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import content, don_dep, n8n_api
from app.clients import ClientInput, create_client
from app.models import AuditLog, ContentItem, LinkSuggestion, Recommendation, TeamTask
from tests.test_doi_ai_dot_2 import AI, MON

NOW = datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc)   # Thứ 2 14/12/2026, 8:00 giờ VN
OLD = datetime.now(timezone.utc) - timedelta(days=40)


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
    c.team_on, c.auto_write = True, False
    db.commit()
    return c


def _item(db, owner, client, title, channel="WEB", status="DRAFT", **kw):
    i = content.create_item(db, owner, client.id, title, channel=channel)
    content.set_body(db, owner, i.id, pasted=AI)
    i = db.get(ContentItem, i.id)
    i.ai_status, i.status = None, status
    for k, v in kw.items():
        setattr(i, k, v)
    db.commit()
    return i


@pytest.fixture
def ton(db, owner, td):
    """Mỗi nhóm hàng tồn một việc."""
    approved = _item(db, owner, td, "Bài nạp mực đã duyệt", channel="FACEBOOK", status="APPROVED", updated_at=OLD)
    google = _item(db, owner, td, "Bài Google cũ", channel="GOOGLE", status="DRAFT",
                   planned_date=date.today() - timedelta(days=30))
    dup = content.create_item(db, owner, td.id, "Nạp mực Bình Tân giá rẻ")
    dup = db.get(ContentItem, dup.id)
    dup.status, dup.ai_status, dup.dup_note = "IDEA", None, "Nạp mực Bình Tân (Trên web)"
    task = TeamTask(client_id=td.id, week_start=MON, role="THIET_KE", kind="BO_ANH", ref="", title="Bộ ảnh HP 108w",
                    status="GIAO", created_at=OLD)
    rec = Recommendation(client_id=td.id, kind="CHO_DUYET", key="k1", week=MON, title="Có việc chờ duyệt lâu",
                         reason="3 bài chờ quá 7 ngày", action="MO", link="/dieu-hanh")
    link = LinkSuggestion(client_id=td.id, anchor="nạp mực", target_link="https://thanhduc.vn/nap-muc", created_at=OLD)
    db.add_all([task, rec, link])
    db.commit()
    return {"approved": approved, "google": google, "dup": dup, "task": task, "rec": rec, "link": link}


def test_gom_du_cac_nhom_hang_ton(db, owner, ton):
    d = don_dep.build(db, owner)
    keys = {g.key: g for g in d.groups}
    assert set(keys) == {"da-duyet", "google-cu", "nghi-trung", "phieu-ket", "tro-ly", "link"}
    assert keys["da-duyet"].items[0].id == ton["approved"].id
    # Bài Facebook đã duyệt: nút Đã đăng tay, Bỏ; không có "Đưa lên web"
    assert [b.label for b in keys["da-duyet"].items[0].buttons] == ["Đã đăng tay", "Mở bài", "Bỏ"]
    assert keys["link"].bulk_n == 1 and keys["google-cu"].bulk_n == 1
    assert d.total == d.stale + len(d.queue) + len(d.soon) and d.minutes >= 1


def test_mot_cham_bo_y_tuong_trung_va_dem_da_don(db, owner, ton):
    msg = don_dep.act(db, owner, "bai", ton["dup"].id, "bo")
    assert "Đã bỏ" in msg
    assert db.get(ContentItem, ton["dup"].id).status == "DROPPED"
    don_dep.act(db, owner, "bai", ton["approved"].id, "bo")  # đã duyệt: về nháp rồi Bỏ
    assert db.get(ContentItem, ton["approved"].id).status == "DROPPED"
    don_dep.act(db, owner, "phieu", ton["task"].id, "bo")
    assert db.get(TeamTask, ton["task"].id).status == "BO"
    don_dep.act(db, owner, "tro-ly", ton["rec"].id, "da-lam")
    assert db.get(Recommendation, ton["rec"].id).status == "DA_LAM"
    don_dep.act(db, owner, "bai", ton["google"].id, "da-dang-google")
    assert db.get(ContentItem, ton["google"].id).status == "PUBLISHED"
    d = don_dep.build(db, owner)
    assert d.done_week == 5
    assert {g.key for g in d.groups} == {"link"}


def test_bo_ca_nhom_chi_chu(db, owner, make_user, td, ton):
    lan = make_user("lan", "approver")
    from app.clients import assign_member
    assign_member(db, owner, td.id, lan.id, True)
    from app.errors import BusinessError
    with pytest.raises(BusinessError):
        don_dep.bulk(db, lan, "google-cu")
    assert "Đã bỏ 1 bài Google cũ" in don_dep.bulk(db, owner, "google-cu")
    assert "Đã bỏ qua 1 đề xuất link" in don_dep.bulk(db, owner, "link")
    assert db.get(LinkSuggestion, ton["link"].id).status == "SKIPPED"
    assert db.get(ContentItem, ton["google"].id).status == "DROPPED"


def test_nhan_vien_khong_don_duoc(db, owner, make_user, td, ton):
    minh = make_user("minh", "editor")
    from app.clients import assign_member
    from app.errors import BusinessError
    assign_member(db, owner, td.id, minh.id, True)
    with pytest.raises(BusinessError):
        don_dep.act(db, minh, "bai", ton["dup"].id, "bo")


def test_zalo_sang_thu_hai(db, owner, ton):
    line = don_dep.monday_line(db, owner, "https://app", NOW)
    assert line.startswith("Thứ 2 dọn 15 phút:") and line.endswith("https://app/dieu-hanh/don-15-phut")
    assert don_dep.monday_line(db, owner, "https://app", NOW + timedelta(hours=8)) == ""   # 16:00 không nhắc lại
    assert don_dep.monday_line(db, owner, "https://app", NOW + timedelta(days=1)) == ""    # Thứ 3
    out = n8n_api.summary(db, "https://app", now=NOW, allow_auto=False)
    assert out["co_tin"] and out["tin"].startswith("Thứ 2 dọn 15 phút:")


def test_zalo_thu_hai_van_gui_khi_chi_con_hang_ton(db, owner, td):
    t = TeamTask(client_id=td.id, week_start=MON, role="THIET_KE", kind="BO_ANH", ref="", title="Bộ ảnh",
                 status="GIAO", created_at=OLD)
    db.add(t)
    db.commit()
    assert n8n_api.summary(db, "https://app", now=NOW + timedelta(days=1), allow_auto=False)["co_tin"] is False
    out = n8n_api.summary(db, "https://app", now=NOW, allow_auto=False)
    assert out["co_tin"] and "don-15-phut" in out["tin"]


def test_viec_ton_nam_chung_trang_dieu_hanh(db, owner, ton, browser):
    """Marketing 2.0 Đợt 1 (29/12/2026): một hàng chờ duy nhất. Màn Dọn 15 phút nằm trong trang Điều hành, link cũ chuyển về."""
    browser.login("tuan")
    r = browser.get("/dieu-hanh/don-15-phut?ok=xong", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dieu-hanh?ok=xong#viec-ton"
    r = browser.get("/dieu-hanh")
    assert r.status_code == 200
    for text in ("Việc chờ anh", "Đã dọn tuần này", "Đã duyệt nhưng chưa lên web", "Ý tưởng nghi trùng",
                 "Phiếu Đội AI kẹt lâu", "Bỏ hết bài Google cũ", "Bộ ảnh HP 108w"):
        assert text in r.text
    r = browser.submit(f"/dieu-hanh/don/bai/{ton['dup'].id}/bo", {}, page="/dieu-hanh")
    assert r.status_code == 303 and r.headers["location"].startswith("/dieu-hanh?ok=")
    assert r.headers["location"].endswith("#viec-ton")
    assert db.scalar(select(AuditLog).where(AuditLog.action == "don.bai.bo")) is not None
    r = browser.submit("/dieu-hanh/don/nhom/nghi-trung/bo", {}, page="/dieu-hanh")
    assert r.status_code == 303 and r.headers["location"].startswith("/dieu-hanh?")


def test_ba_lan_theo_rui_ro_va_duyet_ca_nhom(db, owner, make_user, td, browser, monkeypatch):
    from app import ops_center
    from app.ops_center import QueueCard
    a = _item(db, owner, td, "Mẹo giữ máy in bền")
    b = _item(db, owner, td, "Cách chọn giấy in văn phòng")
    cards = [QueueCard("BAI", 1, td, "Bài thường", "", "/bai/1", None, seo=80),
             QueueCard("BAI", 2, td, "Bài có giá", "", "/bai/2", None, seo=80, need_owner="có giá"),
             QueueCard("BAI", 3, td, "Bài điểm thấp", "", "/bai/3", None, seo=20),
             QueueCard("KHACH_HOI", 4, td, "Khách hỏi", "", "/x", None),
             QueueCard("KE_HOACH", 5, td, "Kế hoạch", "", "/y", None, need_owner="kế hoạch và ngân sách chiến dịch")]
    got = {ln.key: [q.id for q in ln.cards] for ln in ops_center.lanes(cards)}
    assert got == {"nhanh": [1], "chu": [2, 5], "xem": [3, 4]}
    assert [ln.key for ln in ops_center.lanes(cards[:1])] == ["nhanh"]   # làn trống thì bỏ

    # Cho hai bài nháp thật vào làn nhanh rồi bấm Duyệt cả nhóm: gọi đúng hàm duyệt của từng thẻ.
    monkeypatch.setattr(ops_center, "lane_of", lambda q: "nhanh" if q.kind == "BAI" else "xem")
    seen = []

    def fake(session, user, item_id):
        if item_id == b.id:
            from app.errors import BusinessError
            raise BusinessError("LOW_SEO", "điểm thấp")
        seen.append(item_id)
        return "ok"
    monkeypatch.setattr(ops_center, "quick_approve_post", fake)
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Duyệt cả nhóm (2)" in page and 'id="lan-nhanh"' in page
    r = browser.submit("/dieu-hanh/duyet-nhanh", {}, page="/dieu-hanh")
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert seen == [a.id]
    log = db.scalars(select(AuditLog).where(AuditLog.action == "ops.bulk_approve")).one()
    assert log.detail == {"da_duyet": [a.id], "loi": [b.id]}
    # Nhân viên không duyệt được cả nhóm.
    make_user("nhanvien")
    browser.login("nhanvien")
    r = browser.submit("/dieu-hanh/duyet-nhanh", {}, page="/tai-khoan")
    assert r.status_code == 403


def test_duyet_ca_nhom_chay_nen_khong_bam_trung_va_hien_ket_qua(db, owner, browser, monkeypatch):
    """29/12/2026: duyệt cả nhóm từng làm cả app đứng 7 phút (Cloudflare 524). Giờ chạy ở luồng nền, có trạng thái."""
    from datetime import datetime, timedelta, timezone

    from app import ops_center
    from app.errors import BusinessError
    from app.web import ops_views
    now = datetime.now(timezone.utc)
    assert ops_center.bulk_state(db, owner) == {}
    ops_center.bulk_start(db, owner, now)
    assert ops_center.bulk_state(db, owner, now + timedelta(minutes=3))["chay"] is True
    with pytest.raises(BusinessError) as e:                       # bấm lần hai khi lượt trước chưa xong
        ops_center.bulk_start(db, owner, now + timedelta(minutes=3))
    assert e.value.code == "BUSY"
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Đang duyệt cả nhóm ở nền" in page and "Duyệt cả nhóm (" not in page
    late = ops_center.bulk_state(db, owner, now + timedelta(minutes=25))    # app khởi động lại giữa chừng
    assert late["chay"] is False and "đứt giữa chừng" in late["tin"]
    ops_center.bulk_start(db, owner, now + timedelta(minutes=25))            # bấm lại được
    ops_center.bulk_run(owner.id)                                            # không có bài nào: vẫn ghi kết quả, hết "đang chạy"
    db.expire_all()
    st = ops_center.bulk_state(db, owner)
    assert st["chay"] is False and "Không có bài nào" in st["tin"]
    assert "Lượt duyệt cả nhóm lúc" in browser.get("/dieu-hanh").text
    # App thật: route trả ngay, việc chạy ở luồng khác.
    started = []
    monkeypatch.setattr(ops_views, "BULK_INLINE", False)
    monkeypatch.setattr(ops_views.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: started.append(kw)})())
    r = browser.submit("/dieu-hanh/duyet-nhanh", {}, page="/dieu-hanh")
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert started and started[0]["target"] is ops_center.bulk_run and started[0]["args"] == (owner.id,)
    assert ops_center.bulk_state(db, owner)["chay"] is True


def test_duyet_tung_bai_chay_nen(db, owner, td, browser, monkeypatch):
    """29/12/2026 anh Tuấn: nút Duyệt trên thẻ cũng chạy nền (đăng một bài mất 30–50 giây)."""
    from datetime import datetime, timedelta, timezone

    from app import content, ops_center
    from app.errors import BusinessError
    from app.web import ops_views
    item = content.create_item(db, owner, td.id, "Bài thử chạy nền", channel="FACEBOOK")
    now = datetime.now(timezone.utc)
    assert ops_center.approve_states(db, owner) == []
    started, calls = [], []
    monkeypatch.setattr(ops_views, "BULK_INLINE", False)
    monkeypatch.setattr(ops_views.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: started.append(kw)})())
    monkeypatch.setattr(ops_center, "quick_approve_post", lambda s, u, i: calls.append(i) or "Đã duyệt và đăng thử.")
    browser.login("tuan")
    r = browser.submit(f"/dieu-hanh/bai/{item.id}/duyet", {}, page="/dieu-hanh")
    assert r.status_code == 303 and "ok=" in r.headers["location"] and calls == []      # trả ngay, chưa đăng gì
    assert started[0]["target"] is ops_center.approve_run and started[0]["args"] == (owner.id, item.id)
    [st] = ops_center.approve_states(db, owner)
    assert st["chay"] and st["ten"] == "Bài thử chạy nền"
    assert "Đang duyệt và đăng: Bài thử chạy nền" in browser.get("/dieu-hanh").text
    r = browser.submit(f"/dieu-hanh/bai/{item.id}/duyet", {}, page="/dieu-hanh")           # bấm lần hai: từ chối, không tạo luồng nữa
    assert "loi=" in r.headers["location"] and len(started) == 1
    ops_center.approve_run(owner.id, item.id)                                                 # luồng nền chạy xong
    db.expire_all()
    [st] = ops_center.approve_states(db, owner)
    assert calls == [item.id] and not st["chay"] and st["ok"] and st["tin"] == "Đã duyệt và đăng thử."
    assert "Đã duyệt và đăng thử." in browser.get("/dieu-hanh").text
    # Lỗi nghiệp vụ ở luồng nền được ghi lại để hiện trên trang; lượt đứt quá 10 phút cho bấm lại.
    def hong(s, u, i):
        raise BusinessError("CONFLICT", "bài đã đổi trạng thái")
    monkeypatch.setattr(ops_center, "quick_approve_post", hong)
    ops_center.approve_start(db, owner, item.id)
    ops_center.approve_run(owner.id, item.id)
    db.expire_all()
    [st] = ops_center.approve_states(db, owner)
    assert not st["ok"] and "đã đổi trạng thái" in st["tin"]
    ops_center.approve_start(db, owner, item.id, now)
    [st] = ops_center.approve_states(db, owner, now + timedelta(minutes=11))
    assert not st["chay"] and "đứt giữa chừng" in st["tin"]
    assert ops_center.approve_states(db, owner, now + timedelta(minutes=45)) == []
