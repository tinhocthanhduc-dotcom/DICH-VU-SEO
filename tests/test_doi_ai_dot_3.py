"""Đội AI đợt 3: vai Mạng xã hội. Bài chia sẻ bài web mới, bài giới thiệu sản phẩm, phiếu trả lời đánh giá.
Không bao giờ tự đăng bài mạng xã hội."""
from datetime import datetime, timedelta, timezone

from app import team, team_base
from app import autopublish_policy
from app.models import ContentItem, ProductSheet, ReviewReply, TeamTask, WebItem
from tests.test_doi_ai import MON, SAT, no_network, owner, td  # noqa: F401  (fixture dùng chung)


def _mxh(db, c):
    return list(db.query(TeamTask).filter_by(client_id=c.id, role="MXH").order_by(TeamTask.id))


def _web(db, td):
    now = datetime(2026, 11, 13, tzinfo=timezone.utc)
    db.add(WebItem(client_id=td.id, kind="post", wp_id=1, title="Nạp mực Canon 2900 tại Bình Tân",
                   link="https://thanhduc.vn/nap-muc-2900/", excerpt="Hướng dẫn nạp mực.", modified_at=now))
    db.add(WebItem(client_id=td.id, kind="post", wp_id=2, title="Sửa máy in kẹt giấy",
                   link="https://thanhduc.vn/ket-giay/", modified_at=now - timedelta(days=2), gsc={"impr": 120}))
    db.add(WebItem(client_id=td.id, kind="post", wp_id=3, title="Bài cũ", link="https://thanhduc.vn/cu/",
                   modified_at=now - timedelta(days=90)))
    db.add(WebItem(client_id=td.id, kind="product", wp_id=50, title="Máy in HP Laser 108w",
                   link="https://thanhduc.vn/hp-108w/", specs=[["A4", "Khổ giấy"]], gsc={"impr": 10}))
    db.add(WebItem(client_id=td.id, kind="product", wp_id=51, title="Máy in Canon LBP 2900",
                   link="https://thanhduc.vn/lbp-2900/", specs=[["A4", "Khổ giấy"]]))
    db.add(ProductSheet(client_id=td.id, product_ref="51", title="Máy in Canon LBP 2900", extra={"web": {"at": "x"}}))
    db.commit()


def test_tat_bai_google_thi_giu_cho(db, owner, td, monkeypatch):
    """09/12/2026 anh tắt bài Google: suất Google giữ chỗ nên số bài Facebook không đổi (11/12 bật lại, GOOGLE_POSTS)."""
    monkeypatch.setattr(team_base, "GOOGLE_POSTS", False)
    td.weekly_posts = 0
    db.commit()
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in _mxh(db, td)]
    assert [i.channel for i in items] == ["FACEBOOK", "FACEBOOK"]


def test_bat_lai_bai_google_thu_7(db, owner, td):
    """11/12/2026 anh bật lại: 1 bài Google Business thứ 7, lời dặn không SĐT / link / giá."""
    from app.content import build_prompt
    td.weekly_posts = 0
    db.commit()
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in _mxh(db, td)]
    assert [i.channel for i in items] == ["FACEBOOK", "FACEBOOK", "GOOGLE"]
    assert items[2].planned_date == MON + timedelta(days=5)
    prompt = build_prompt(items[2])
    assert "không ghi số điện thoại" in prompt and "Gọi ngay" in prompt and "[điền giá]" not in prompt and "báo giá" in prompt  # 27/12/2026 thôi để chỗ trống giá


def _one_google(db, td, days, status="IDEA"):
    item = ContentItem(client_id=td.id, title="Bài ONE giao", channel="GOOGLE", planned_date=MON + timedelta(days=days),
                       one_plan_id=f"11111111-aaaa-4bbb-8ccc-00000000000{days}", status=status)
    db.add(item)
    db.commit()
    return item


def test_bai_google_one_da_duyet_thi_khong_soan_them(db, owner, td):
    """Mỗi ngày một bài Google (24/12/2026): anh đã duyệt bài ONE giao cho thứ Bảy thì app không soạn bài thứ hai."""
    td.weekly_posts = 0
    one = _one_google(db, td, 5, "APPROVED")
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in _mxh(db, td)]
    assert [i.channel for i in items] == ["FACEBOOK", "FACEBOOK"]
    db.refresh(one)
    assert (one.status, one.planned_date) == ("APPROVED", MON + timedelta(days=5))


def test_bai_google_one_chua_duyet_nhuong_ngay_cho_app(db, owner, td):
    """29/12/2026: app soạn bài thứ Bảy của mình, bài ONE cùng ngày dời sang ngày trống gần nhất."""
    td.weekly_posts = 0
    one = _one_google(db, td, 5)
    _one_google(db, td, 4)
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in _mxh(db, td)]
    assert [i.channel for i in items] == ["FACEBOOK", "FACEBOOK", "GOOGLE"]
    db.refresh(one)
    assert (one.status, one.planned_date) == ("IDEA", MON + timedelta(days=6))   # thứ Sáu đã có bài, còn Chủ nhật


def test_giao_bai_mxh_theo_han_muc_va_khong_trung(db, owner, td, monkeypatch):
    td.weekly_posts = 0
    db.commit()
    _web(db, td)
    run = team.run_client(db, owner, td.id, SAT)
    tasks = _mxh(db, td)
    assert len(tasks) == 3 and all(t.kind == "BAI_MXH" for t in tasks)
    items = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in tasks]
    # Suất 1: chia sẻ bài web mới nhất lên Facebook; 2: sản phẩm vừa có bộ ảnh trên web; 3: bài web kế tiếp lên Google
    assert (items[0].channel, items[0].target_url) == ("FACEBOOK", "https://thanhduc.vn/nap-muc-2900/")
    assert items[1].channel == "FACEBOOK" and items[1].product_ref == "product:51"
    assert (items[2].channel, items[2].target_url) == ("GOOGLE", "https://thanhduc.vn/ket-giay/")
    assert "https://thanhduc.vn/nap-muc-2900/" in items[0].request_note
    assert all(i.ai_status == "QUEUED" for i in items)            # máy trên Z2 viết, người duyệt
    assert [i.planned_date for i in items] == [MON + timedelta(days=d) for d in (1, 3, 5)]
    assert "120 lượt hiện" in tasks[2].reason
    assert all(t in run.made for t in tasks)
    # Chạy lại cùng tuần không thêm; tuần sau không chia sẻ lại bài đã chia sẻ
    team.run_client(db, owner, td.id, SAT)
    assert len(_mxh(db, td)) == 3
    team.run_client(db, owner, td.id, SAT + timedelta(days=7))
    nxt = [db.get(ContentItem, int(t.ref.split(":")[1])) for t in _mxh(db, td)[3:]]
    assert [i.product_ref for i in nxt] == ["product:50"]          # chỉ còn sản phẩm chưa quảng bá


def test_han_muc_0_thi_khong_giao_mxh(db, owner, td):
    td.weekly_posts, td.team_quota = 0, {"mxh": 0}
    db.commit()
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    assert [t for t in _mxh(db, td) if t.kind == "BAI_MXH"] == []


def test_bai_mxh_khong_bao_gio_tu_dang(db, owner, td):
    from app import content
    td.weekly_posts, td.team_quota = 0, {"mxh": 1}
    autopublish_policy.save(db, None, td, True, 24, 48, 70)
    db.commit()
    _web(db, td)
    team.run_client(db, owner, td.id, SAT)
    t = _mxh(db, td)[0]
    content.set_body(db, owner, int(t.ref.split(":")[1]), pasted="TIÊU ĐỀ: Nạp mực\nNỘI DUNG:\nBài. https://thanhduc.vn/nap-muc-2900/")
    team.refresh(db, [td.id])
    db.refresh(t)
    assert t.status == "CHO_DUYET"
    t.ready_at = datetime.now(timezone.utc) - timedelta(days=30)
    db.commit()
    assert team.wait_hours(db, t, td) is None
    out = team.autopublish(db, owner, datetime.now(timezone.utc))
    assert not out.published and not out.upcoming


def test_phieu_tra_loi_danh_gia_theo_trang_thai(db, owner, td):
    td.weekly_posts = 0
    db.commit()
    r1 = ReviewReply(client_id=td.id, author="Anh Nam", stars=2, review_text="Chờ lâu", status="CHO_MAY", created_by="x")
    r2 = ReviewReply(client_id=td.id, author="", stars=5, review_text="Tốt", status="DA_DANG", created_by="x")
    db.add_all([r1, r2])
    db.commit()
    team.run_client(db, owner, td.id, SAT)
    rv = [t for t in _mxh(db, td) if t.kind == "DANH_GIA"]
    assert len(rv) == 1 and rv[0].ref == f"review:{r1.id}" and "Đánh giá thấp" in rv[0].reason
    assert team.link(rv[0]) == f"/khach-hang/{td.id}/danh-gia"
    team.refresh(db, [td.id])
    assert rv[0].status == "GIAO"
    r1.status, r1.reply = "CHO_DUYET", "Cảm ơn anh"
    db.commit()
    team.refresh(db, [td.id])
    assert rv[0].status == "CHO_DUYET"
    r1.status = "DA_DANG"
    db.commit()
    team.refresh(db, [td.id])
    assert rv[0].status == "XONG"
    team.run_client(db, owner, td.id, SAT + timedelta(days=7))   # tuần sau không giao lại đánh giá đã có phiếu
    assert len([t for t in _mxh(db, td) if t.kind == "DANH_GIA"]) == 1


def test_trang_doi_ai_co_cot_mxh_va_o_han_muc(db, owner, td, browser):
    browser.login("tuan")
    page = browser.get(f"/doi-ai?khach={td.id}").text
    assert "Bài mạng xã hội (Facebook/Zalo, Google Business)" in page and 'name="mxh"' in page
