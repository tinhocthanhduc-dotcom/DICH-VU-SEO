"""Đội AI đợt 1: Trưởng nhóm theo luật giao phiếu cho vai Nghiên cứu, SEO, Thiết kế; theo dõi; không duyệt, không đăng."""
from datetime import date, datetime, timezone

import pytest

from app import content, n8n_api, team
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import ContentItem, Keyword, ProductSheet, SeoOpportunity, TeamTask, WebItem

SAT = date(2026, 11, 14)          # Thứ 7: tuần kế hoạch là tuần bắt đầu Thứ 2 16/11
MON = date(2026, 11, 16)
AI = "TIÊU ĐỀ: Nạp mực Bình Tân\nMÔ TẢ: x\nNỘI DUNG:\nBài."


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="4",
                                             website="https://thanhduc.vn"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân\nQuận 6"})
    c.auto_write, c.team_on = False, True
    db.commit()
    return c


def _kw(db, c, text, area="Bình Tân"):
    db.add(Keyword(client_id=c.id, keyword=text, keyword_plain=text.lower(), area=area, status="CHOSEN"))
    db.commit()


def _tasks(db, c):
    return list(db.query(TeamTask).filter_by(client_id=c.id).order_by(TeamTask.id))


def test_tat_doi_ai_thi_khong_giao_gi(db, owner, td):
    td.team_on = False
    db.commit()
    _kw(db, td, "nạp mực bình tân")
    assert team.run_all(db, owner, SAT) == []
    assert team.run_client(db, owner, td.id, SAT).made == []
    assert db.query(ContentItem).count() == 0


def test_giao_bai_moi_co_ly_do_va_chay_lai_khong_trung(db, owner, td):
    for k in ("nạp mực bình tân", "sửa máy in bình tân", "mực in quận 6", "máy in quận 6"):
        _kw(db, td, k, "Quận 6" if "6" in k else "Bình Tân")
    r = team.run_client(db, owner, td.id, SAT)
    assert r.week == MON
    seo = [t for t in r.made if t.role == "SEO"]
    assert len(seo) == 4 and all(t.kind == "BAI_MOI" and t.status == "GIAO" for t in seo)
    assert 'Từ khóa Đã chọn "nạp mực bình tân" (Bình Tân)' in seo[0].reason
    assert all(MON <= t.due <= date(2026, 11, 21) for t in seo)
    item = db.get(ContentItem, int(seo[0].ref.split(":")[1]))
    assert any(e.actor == team.ACTOR and e.action == "Giao việc" for e in item.events)
    assert item.status == "IDEA"  # Trưởng nhóm không duyệt, không đăng
    assert "Chưa nối Search Console" in " ".join(r.notes)
    # Bấm lại cùng tuần: không thêm bài, không thêm phiếu.
    again = team.run_client(db, owner, td.id, SAT)
    assert again.made == [] and db.query(ContentItem).count() == 4 and len(_tasks(db, td)) == 4


def test_goi_y_search_console_chiem_suat_sua_bai(db, owner, td):
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    td.gsc_site, td.gsc_scanned_at = "sc-domain:thanhduc.vn", datetime.now(timezone.utc)
    db.add(WebItem(client_id=td.id, kind="post", wp_id=11, title="Nạp mực Canon 2900", link="https://thanhduc.vn/a/",
                   content="<p>Bài cũ.</p>", score=80))
    db.add(SeoOpportunity(client_id=td.id, kind="SAT_TOP", page="https://thanhduc.vn/a/", query="nạp mực canon 2900",
                          wp_ref="post:11", clicks=3, impressions=420, position=11.4, title="Nạp mực Canon 2900"))
    db.commit()
    for k in ("nạp mực bình tân", "sửa máy in bình tân", "mực in bình tân", "máy in bình tân"):
        _kw(db, td, k)
    r = team.run_client(db, owner, td.id, SAT)
    research = [t for t in r.made if t.role == "NGHIEN_CUU"]
    assert len(research) == 1 and research[0].status == "XONG" and "1 gợi ý" in research[0].note
    fix = [t for t in r.made if t.kind == "BAI_SUA"]
    assert len(fix) == 1 and "vị trí 11, 420 lượt hiện" in fix[0].reason and "nạp mực canon 2900" in fix[0].expected
    assert len([t for t in r.made if t.kind == "BAI_MOI"]) == 3  # 4 bài/tuần = 3 mới + 1 sửa
    item = db.get(ContentItem, int(fix[0].ref.split(":")[1]))
    assert item.update_ref == "post:11" and MON <= item.planned_date <= date(2026, 11, 21)
    assert db.query(SeoOpportunity).one().status == "DONE"


def test_trang_thai_theo_bai_that(db, owner, td):
    _kw(db, td, "nạp mực bình tân")
    td.weekly_posts = 1
    db.commit()
    t = team.run_client(db, owner, td.id, SAT).made[0]
    item_id = int(t.ref.split(":")[1])
    content.set_body(db, owner, item_id, pasted=AI)
    team.refresh(db, [td.id])
    assert db.get(TeamTask, t.id).status == "CHO_DUYET"
    assert team.counts(db, [td.id], SAT)["CHO_DUYET"] == 1
    item = db.get(ContentItem, item_id)
    item.status = "APPROVED"
    db.commit()
    team.refresh(db, [td.id])
    t = db.get(TeamTask, t.id)
    assert t.status == "XONG" and t.done_at is not None
    assert team.late(t, date(2026, 12, 1)) is False  # xong rồi thì không tính trễ


def test_bo_anh_san_pham_uu_tien_nhieu_luot_hien_va_theo_han_muc(db, owner, td, monkeypatch):
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    td.weekly_posts, td.team_quota = 0, {"bo_anh": 2, "anh_dd": 0}
    for i, impr in enumerate([5, 300, 0, 90], start=1):
        db.add(WebItem(client_id=td.id, kind="product", wp_id=i, title=f"Máy in {i}", link=f"https://thanhduc.vn/p{i}/",
                       featured_image=f"https://thanhduc.vn/p{i}.jpg", specs=[["A4", "Khổ giấy"]], gsc={"impr": impr}))
    db.add(WebItem(client_id=td.id, kind="product", wp_id=9, title="Không ảnh", gsc={"impr": 999}))
    db.add(ProductSheet(client_id=td.id, product_ref="2", title="Máy in 2"))  # đã có bộ thì bỏ qua
    db.commit()
    got = []

    def fake_create(session, user, client_id, product, http=None):
        got.append(product)
        s = ProductSheet(client_id=client_id, product_ref=product["id"], title=product["name"])
        session.add(s)
        session.commit()
        return s
    monkeypatch.setattr("app.product_sets.create_set", fake_create)
    r = team.run_client(db, owner, td.id, SAT)
    assert [p["id"] for p in got] == ["4", "1"]
    assert got[0]["specs"] == "A4 | Khổ giấy" and got[0]["image"] == "https://thanhduc.vn/p4.jpg"
    sets = [t for t in r.made if t.kind == "BO_ANH"]
    assert len(sets) == 2 and "90 lượt hiện" in sets[0].reason and sets[0].role == "THIET_KE"
    assert team.run_client(db, owner, td.id, SAT).made == []  # đủ hạn mức tuần
    team.refresh(db, [td.id])
    assert {t.status for t in _tasks(db, td) if t.kind == "BO_ANH"} == {"LOI"}  # chưa có ảnh nào: báo cần xem


def test_anh_dai_dien_giao_theo_han_muc(db, owner, td, monkeypatch):
    td.weekly_posts, td.team_quota = 0, {"anh_dd": 2, "bo_anh": 0}
    db.commit()
    seen = {}

    class P:
        def __init__(self, i):
            self.id, self.source_title = i, f"Bài {i}"

    monkeypatch.setattr("app.studio.picks_missing_featured", lambda s, u, cid, kind: ([("post", "1"), ("post", "2"),
                                                                                      ("post", "3")], 7))

    def fake_batch(session, user, client_id, picks, source, template):
        seen.update(picks=picks, source=source, template=template)
        return "LO", [P(101), P(102)], []
    monkeypatch.setattr("app.studio.create_batch_from_web", fake_batch)
    r = team.run_client(db, owner, td.id, SAT)
    assert seen == {"picks": [("post", "1"), ("post", "2")], "source": "AI", "template": "MEO"}
    dd = [t for t in r.made if t.kind == "ANH_DD"]
    assert [t.ref for t in dd] == ["media:101", "media:102"] and "còn 7 bài thiếu" in dd[0].reason
    assert team.link(dd[0]) == "/xuong-anh/101"


def test_cai_dat_chi_chu_va_kiem_so(db, owner, td, make_user):
    with pytest.raises(BusinessError):
        team.save_settings(db, owner, td.id, {"weekly_posts": "3", "anh_dd": "50", "bo_anh": "1", "link": "5"})
    with pytest.raises(BusinessError):  # chờ quá ngắn
        team.save_settings(db, owner, td.id, {"weekly_posts": "3", "anh_dd": "1", "bo_anh": "0", "link": "5",
                                              "cho_sua": "1"})
    c = team.save_settings(db, owner, td.id, {"weekly_posts": "3", "anh_dd": "1", "bo_anh": "0", "link": "5",
                                              "tu_dang": "1", "cho_sua": "24", "cho_moi": "48", "diem_moi": "75"})
    assert c.weekly_posts == 3 and team.quota(c) == {"sua": 14, "anh_dd": 1, "bo_anh": 0, "link": 5, "mxh": 3, "trung": 6}
    assert team.auto(c) == {"tu_dang": 1, "tu_dang_moi": 0, "tu_dang_mxh": 0, "tu_dang_oa": 0, "tu_dang_google": 0, "cho_sua": 24, "cho_moi": 48, "diem_moi": 75, "version": 1}
    ed = make_user("bientap")
    with pytest.raises(BusinessError) as e:
        team.set_on(db, ed, td.id, False)
    assert e.value.status == 403


def test_trang_doi_ai_va_nut_bat_tat(db, owner, td, browser):
    _kw(db, td, "nạp mực bình tân")
    browser.login("tuan")
    page = browser.get(f"/doi-ai?khach={td.id}")
    assert page.status_code == 200 and "Đang bật" in page.text and "Nghiên cứu" in page.text
    r = browser.submit(f"/doi-ai/{td.id}/giao-viec", {}, page=f"/doi-ai?khach={td.id}")
    assert r.status_code == 303
    page = browser.get(r.headers["location"])
    assert "Trưởng nhóm đã giao" in page.text and "Nạp mực bình tân" in page.text and "Vì sao" in page.text
    r = browser.submit(f"/doi-ai/{td.id}/tam-dung", {}, page=f"/doi-ai?khach={td.id}")
    assert "Đang tắt" in browser.get(r.headers["location"]).text
    db.expire_all()
    assert db.get(type(td), td.id).team_on is False


def test_n8n_bao_doi_ai(db, owner, td, monkeypatch):
    _kw(db, td, "nạp mực bình tân")
    td.weekly_posts = 1
    db.commit()
    monkeypatch.setattr("app.n8n_api.today_vn", lambda: SAT)
    monkeypatch.setattr("app.opportunities.scan_all", lambda *a, **k: {})
    out = n8n_api.plan(db, "https://app")
    assert f"Đội AI {td.code}: giao 1 việc (1 SEO): https://app/doi-ai?khach={td.id}" in out["tin"]
    item = db.query(ContentItem).one()
    content.set_body(db, owner, item.id, pasted=AI)
    assert "Đội AI: 1 việc chờ duyệt: https://app/doi-ai" in n8n_api.summary(db, "https://app")["tin"]


def _store(products):
    import httpx

    def handler(req):
        if req.url.path == "/wp-json/wc/store/v1/products":
            return httpx.Response(200, json=products)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


CANON = {"id": 7573, "name": "Máy in Canon LBP 8730i", "permalink": "https://thanhduc.vn/may-in-canon-lbp-8730/",
         "attributes": [], "images": [],
         "short_description": "<ul><li>Loại máy in: Laser đen trắng</li><li>Khổ giấy tối đa: A3, A4, A5</li></ul>",
         "description": "<h3>Thông số kỹ thuật</h3><p>Bộ nhớ chuẩn: 768MB.</p><p>Độ phân giải in: 2400 x 600dpi</p>"}


def test_lay_thong_so_tu_web_cho_ho_so_trong(db, owner, td):
    from app import product_sets
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    sheet = ProductSheet(client_id=td.id, product_ref="7573", title="Máy in Canon LBP 8730i", rows=[], history=[])
    db.add(sheet)
    db.commit()
    assert product_sets.refill_from_web(db, owner, sheet.id, http=_store([CANON])) == 4
    db.refresh(sheet)
    assert [r["label"] for r in sheet.rows] == ["Loại máy in", "Khổ giấy tối đa", "Bộ nhớ chuẩn", "Độ phân giải in"]
    assert all(r["source"] == "Web" and r["ok"] is False for r in sheet.rows)  # người vẫn phải tick xác nhận
    assert product_sets.refill_from_web(db, owner, sheet.id, http=_store([CANON])) == 0  # không thêm trùng
    empty = ProductSheet(client_id=td.id, product_ref="1", title="Máy không thông số", rows=[], history=[])
    db.add(empty)
    db.commit()
    with pytest.raises(BusinessError) as e:
        product_sets.refill_from_web(db, owner, empty.id, http=_store([]))
    assert "chưa có thông số" in e.value.message


def test_truong_nhom_dien_thong_so_khi_ban_luu_trong(db, owner, td, monkeypatch):
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    td.weekly_posts, td.team_quota = 0, {"bo_anh": 1, "anh_dd": 0}
    db.add(WebItem(client_id=td.id, kind="product", wp_id=7573, title="Máy in Canon LBP 8730i",
                   featured_image="https://thanhduc.vn/a.jpg", specs=[]))
    db.commit()

    def fake_create(session, user, client_id, product, http=None):
        assert product["specs"] == ""  # bản lưu trong app chưa có thông số
        s = ProductSheet(client_id=client_id, product_ref=product["id"], title=product["name"], rows=[], history=[])
        session.add(s)
        session.commit()
        return s
    monkeypatch.setattr("app.product_sets.create_set", fake_create)
    monkeypatch.setattr("app.product_sets.web_specs", lambda *a, **k: [["768MB", "Bộ nhớ"], ["A3", "Khổ giấy"]])
    t = team.run_client(db, owner, td.id, SAT).made[0]
    assert "Đã điền 2 dòng thông số từ web" in t.reason
    assert len(db.query(ProductSheet).one().rows) == 2
