"""Xử lý bài trùng chủ đề: AI chọn Gộp / Tách hướng / Bỏ qua; gộp xong mới có phiếu 301 chờ Chủ duyệt tay."""
import json
from datetime import date

import httpx
import pytest

from app import content, dup_fix, team
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem, DupFix, TeamTask, WebItem  # noqa: F401

BODY = "<p>Cho thuê máy in văn phòng giá tốt tại TP.HCM, giao máy trong ngày.</p>"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO",
                                             website="https://thanhduc.vn"))
    c.auto_write, c.ai_writer = False, "CLAUDE"
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    db.commit()
    return c


def _post(db, c, wp_id, title, slug, clicks=0, impr=0, conflicts=None):
    w = WebItem(client_id=c.id, kind="post", wp_id=wp_id, title=title, slug=slug,
                link=f"https://thanhduc.vn/{slug}/", content=BODY + f"<p>{title}</p>", score=60,
                gsc={"clicks": clicks, "impr": impr, "pos": 12, "queries": [["thuê máy in", impr, 12]]},
                conflicts=conflicts or [])
    db.add(w)
    db.commit()
    return w


@pytest.fixture
def pair(db, td):
    strong = _post(db, td, 11, "Thuê máy in", "thue-may-in", clicks=9, impr=400,
                   conflicts=[{"query": "thuê máy in", "other": "https://thanhduc.vn/cho-thue-may-in/",
                               "other_title": "Cho thuê máy in", "impr": 400, "pos": 12, "other_pos": 30}])
    weak = _post(db, td, 22, "Cho thuê máy in", "cho-thue-may-in", clicks=1, impr=50)
    _post(db, td, 33, "Nạp mực máy in Brother tại nhà", "nap-muc-brother")
    return strong, weak


def _wp(log, fail_draft=False, no_plugin=False):
    def handler(req: httpx.Request):
        body = json.loads(req.content) if req.content else None
        log.append((req.method, req.url.path, body, dict(req.url.params)))
        if "chuyen-huong" in req.url.path and no_plugin:
            return httpx.Response(404, json={"code": "rest_no_route", "message": "No route"})
        if req.url.path.endswith("/posts/22") and fail_draft:
            return httpx.Response(500, json={"code": "x", "message": "lỗi"})
        return httpx.Response(200, json={"ok": True, "status": (body or {}).get("status", "publish")})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _take(db, may="claude"):
    jobs = dup_fix.take(db, may)
    assert len(jobs) == 1
    return jobs[0]


def test_tim_cap_trung_va_giao_ai(db, owner, td, pair):
    strong, weak = pair
    made = dup_fix.queue(db, td, 5, date(2026, 11, 23))
    db.commit()
    assert len(made) == 1  # bài Brother khác chủ đề
    r = made[0]
    assert r.query == "thuê máy in" and r.strong_ref == "post:11" and r.weak_ref == "post:22"
    assert dup_fix.queue(db, td, 5) == []  # chạy lại không tạo thêm
    assert dup_fix.take(db, "codex") == []  # khách dùng máy Claude
    job = _take(db)
    assert "BÀI A" in job["lenh"] and "CACH:" in job["lenh"] and "bài mạnh hơn là bài" in job["lenh"]
    assert db.get(DupFix, r.id).status == "DANG_AI"


def test_tra_loi_sai_mau_thi_loi_tach_khong_huong_cung_loi():
    with pytest.raises(BusinessError):
        dup_fix.parse("Tôi nghĩ nên gộp")
    with pytest.raises(BusinessError):
        dup_fix.parse("CACH: TACH\nLY_DO: khác ý\nHUONG_MOI:")
    assert dup_fix.parse("**CACH:** GOP\nLY_DO: cùng ý\nHUONG_MOI:") == ("GOP", "cùng ý", "")


def test_bo_qua_an_khoi_diem_seo(db, owner, td, pair):
    r = dup_fix.queue(db, td, 5)[0]
    db.commit()
    _take(db)
    assert dup_fix.submit(db, r.id, "CACH: BO_QUA\nLY_DO: khác dịch vụ\nHUONG_MOI:")["ok"]
    assert db.get(DupFix, r.id).status == "BO_QUA"
    assert r.pair_key in dup_fix.hidden_keys(db, td.id)
    assert dup_fix.queue(db, td, 5) == []


def test_gop_viet_lai_bai_manh_roi_chuyen_huong_301(db, owner, td, pair):
    r = dup_fix.queue(db, td, 5, date(2026, 11, 23))[0]
    db.commit()
    _take(db)
    out = dup_fix.submit(db, r.id, "CACH: GOP\nLY_DO: cùng là thuê máy in\nHUONG_MOI:")
    assert out["ok"], out
    r = db.get(DupFix, r.id)
    assert r.status == "DANG_SUA" and r.action == "GOP" and r.decided_by == "Đội AI"
    item = db.get(ContentItem, r.content_id)
    assert item.update_ref == "post:11" and item.ai_status == "QUEUED"
    assert "BÀI TRÙNG SẼ GỘP VÀO BÀI NÀY" in item.update_source and "Gộp bài trùng" in item.request_note
    sua = db.query(TeamTask).filter_by(kind="BAI_SUA", ref=f"content:{item.id}").one()
    assert sua.data.get("dup") == r.id

    # Chưa đăng bài mạnh: không có phiếu 301, không duyệt được.
    team.refresh(db, [td.id])
    assert db.query(TeamTask).filter_by(kind="CHUYEN_301").count() == 0
    with pytest.raises(BusinessError):
        dup_fix.approve_redirect(db, owner, r.id, http=_wp([]))

    item.status = "PUBLISHED"
    db.commit()
    team.refresh(db, [td.id])
    t = db.query(TeamTask).filter_by(kind="CHUYEN_301", ref=f"dup:{r.id}").one()
    assert t.status == "CHO_DUYET" and db.get(DupFix, r.id).status == "CHO_301"
    # 10/12/2026: 301 tự chạy sau giờ chờ bài sửa (bài yếu ít lượt bấm hơn, không phải trang chủ / sản phẩm).
    assert team.wait_hours(db, t, td) == team.auto(td)["cho_sua"] and "Tự chuyển hướng" in t.note

    log = []
    dup_fix.approve_redirect(db, owner, r.id, http=_wp(log))
    calls = [(m, p) for m, p, _, _ in log]
    assert calls == [("POST", "/wp-json/thanhduc-tools/v1/chuyen-huong"), ("POST", "/wp-json/wp/v2/posts/22")]
    assert log[0][2]["tu"] == "https://thanhduc.vn/cho-thue-may-in/" and log[0][2]["den"] == "https://thanhduc.vn/thue-may-in/"
    assert log[1][2] == {"status": "draft"}
    r = db.get(DupFix, r.id)
    assert r.status == "XONG" and r.redirect["boi"]
    team.refresh(db, [td.id])
    assert db.get(TeamTask, t.id).status == "XONG"

    log.clear()
    dup_fix.undo_redirect(db, owner, r.id, http=_wp(log))
    assert [(m, p) for m, p, _, _ in log] == [("DELETE", "/wp-json/thanhduc-tools/v1/chuyen-huong"),
                                             ("POST", "/wp-json/wp/v2/posts/22")]
    assert log[0][3] == {"tu": "https://thanhduc.vn/cho-thue-may-in/"} and log[1][2] == {"status": "publish"}
    assert db.get(DupFix, r.id).status == "DA_GO"


def test_dua_ve_nhap_loi_thi_go_chuyen_huong_vua_ghi(db, owner, td, pair):
    r = dup_fix.queue(db, td, 5)[0]
    r.action, r.status = "GOP", "CHO_301"
    db.commit()
    log = []
    with pytest.raises(BusinessError):
        dup_fix.approve_redirect(db, owner, r.id, http=_wp(log, fail_draft=True))
    assert log[-1][0] == "DELETE" and db.get(DupFix, r.id).status == "CHO_301"
    with pytest.raises(BusinessError) as e:
        dup_fix.approve_redirect(db, owner, r.id, http=_wp([], no_plugin=True))
    assert "1.8.6.1" in e.value.message


def test_chi_chu_duyet_301(db, owner, td, pair, make_user):
    r = dup_fix.queue(db, td, 5)[0]
    r.action, r.status = "GOP", "CHO_301"
    db.commit()
    nv = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        dup_fix.approve_redirect(db, nv, r.id, http=_wp([]))


def test_tach_huong_viet_lai_bai_yeu_xong_khong_can_301(db, owner, td, pair):
    r = dup_fix.queue(db, td, 5)[0]
    db.commit()
    _take(db)
    assert dup_fix.submit(db, r.id, "CACH: TACH\nLY_DO: khác ý\nHUONG_MOI: Bảng giá cho thuê máy in theo tháng")["ok"]
    r = db.get(DupFix, r.id)
    item = db.get(ContentItem, r.content_id)
    assert item.update_ref == "post:22" and "Bảng giá cho thuê máy in theo tháng" in item.request_note
    item.status = "PUBLISHED"
    db.commit()
    team.refresh(db, [td.id])
    assert db.get(DupFix, r.id).status == "XONG"
    assert db.query(TeamTask).filter_by(kind="CHUYEN_301").count() == 0


def test_doi_ai_giao_phieu_bai_trung_trong_tuan(db, owner, td, pair):
    td.team_on = True
    db.commit()
    run = team.run_client(db, owner, td.id, today=date(2026, 11, 16))
    ts = [t for t in run.made if t.kind == "BAI_TRUNG"]
    assert len(ts) == 1 and ts[0].ref.startswith("dup:") and team.link(ts[0]).endswith("/bai-trung")
    team.refresh(db, [td.id])
    assert db.get(TeamTask, ts[0].id).status == "GIAO"


def test_trang_bai_trung_va_diem_seo_an_cap_da_xu_ly(db, owner, td, pair, browser):
    r = dup_fix.queue(db, td, 5)[0]
    db.commit()
    dup_fix.decide(db, owner, r.id, "BO_QUA")
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/bai-trung")
    assert page.status_code == 200 and "Không phải trùng" in page.text
    seo = browser.get(f"/khach-hang/{td.id}/diem-seo").text
    assert "Google đang cho hiện cả 2 bài" not in seo and "Bài viết trùng chủ đề" not in seo


def test_cong_may_ai(db, owner, td, pair, browser):
    dup_fix.queue(db, td, 5)
    db.commit()
    h = {"Authorization": "Bearer khoa-may-viet-bai-test"}
    jobs = browser.get("/ai/bai-trung/viec?may=claude", headers=h).json()
    assert len(jobs) == 1 and jobs[0]["claim"]
    r = browser.post(f"/ai/bai-trung/viec/{jobs[0]['id']}/tra-loi", json={"tra_loi": "CACH: BO_QUA\nLY_DO: khác\nHUONG_MOI:"},
                    headers={**h, "X-Claim": jobs[0]["claim"]})
    assert r.status_code == 200, r.text
    assert db.get(DupFix, jobs[0]["id"]).status == "BO_QUA"


def test_the_dieu_hanh_co_nut_duyet_gop_301(db, owner, td, pair, browser, make_user, monkeypatch):
    """Phiếu Gộp trên trang Điều hành: Chủ bấm duyệt ngay trên thẻ; Người duyệt chỉ thấy "Chờ Chủ duyệt"."""
    r = dup_fix.queue(db, td, 5)[0]
    r.action, r.status = "GOP", "CHO_301"
    t = TeamTask(client_id=td.id, kind="CHUYEN_301", ref=f"dup:{r.id}", title="Gộp: Cho thuê máy in → Thuê máy in",
                 status="CHO_DUYET", week_start=date(2026, 11, 16), role="SEO")
    db.add(t)
    db.commit()
    log = []
    real = content.wordpress_for
    monkeypatch.setattr(content, "wordpress_for", lambda s, cid, http=None: real(s, cid, _wp(log)))
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)

    from app.clients import assign_member
    assign_member(db, owner, td.id, make_user("duyet", "approver").id, True)
    browser.login("duyet")
    page = browser.get("/dieu-hanh").text
    assert "Gộp: Cho thuê máy in" in page and f"/dieu-hanh/phieu/{t.id}/duyet-301" not in page
    assert "Chờ Chủ duyệt (chuyển hướng 301)" in page

    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert f"/dieu-hanh/phieu/{t.id}/duyet-301" in page and "Duyệt gộp (301)" in page
    res = browser.submit(f"/dieu-hanh/phieu/{t.id}/duyet-301", {}, page="/dieu-hanh")
    assert res.status_code == 303 and "ok=" in res.headers["location"], res.headers["location"]
    assert [m for m, *_ in log] == ["POST", "POST"]
    db.expire_all()
    assert db.get(DupFix, r.id).status == "XONG" and db.get(TeamTask, t.id).status == "XONG"


# ---------- 10/12/2026: 301 tự chạy sau giờ chờ, có rào an toàn; cặp bài viết ↔ danh mục chỉ Tách hướng ----------

def _cho_301(db, td, pair):
    r = dup_fix.queue(db, td, 5)[0]
    r.action, r.status = "GOP", "CHO_301"
    t = TeamTask(client_id=td.id, kind="CHUYEN_301", ref=f"dup:{r.id}", title="Gộp: Cho thuê máy in → Thuê máy in",
                 status="CHO_DUYET", week_start=date(2026, 11, 16), role="SEO")
    db.add(t)
    db.commit()
    return r, t


def test_301_tu_chay_sau_gio_cho_va_tran_moi_ngay(db, owner, td, pair, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app import autopublish_policy
    r, t = _cho_301(db, td, pair)
    td.team_on = True
    autopublish_policy.save(db, None, td, True, 24, 48, 70)
    now = datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)
    t.ready_at = now - timedelta(hours=30)
    db.commit()
    log = []
    real = content.wordpress_for
    monkeypatch.setattr(content, "wordpress_for", lambda s, cid, http=None: real(s, cid, _wp(log)))
    assert team.why_not_auto(db, t, td) == ""
    first = team.autopublish(db, owner, now)
    assert first.published == [] and [x.id for x, _ in first.upcoming] == [t.id]   # báo trước, chưa chạy
    res = team.autopublish(db, owner, now + timedelta(hours=8))
    assert [x.id for x in res.published] == [t.id]
    assert [(m, p) for m, p, *_ in log] == [("POST", "/wp-json/thanhduc-tools/v1/chuyen-huong"),
                                            ("POST", "/wp-json/wp/v2/posts/22")]
    db.expire_all()
    assert db.get(DupFix, r.id).status == "XONG" and db.get(TeamTask, t.id).data["auto"] is True
    assert team.DAILY_CAP["CHUYEN_301"] == 2


def test_301_khong_tu_chay_khi_bai_yeu_nhieu_luot_bam_hon(db, owner, td, pair):
    strong, weak = pair
    r, t = _cho_301(db, td, pair)
    weak.gsc = {**weak.gsc, "clicks": 50}
    db.commit()
    assert "nhiều lượt bấm" in dup_fix.redirect_block(db, r)
    assert team.wait_hours(db, t, td) is None
    team.refresh(db, [td.id])
    assert "Chờ Chủ duyệt tay" in db.get(TeamTask, t.id).note


def test_301_khong_dung_trang_chu_hay_san_pham(db, owner, td, pair):
    strong, weak = pair
    r, _t = _cho_301(db, td, pair)
    db.add(WebItem(client_id=td.id, kind="product", wp_id=99, title="Máy in", slug="cho-thue-may-in",
                   link="https://thanhduc.vn/cho-thue-may-in/", content="<p>x</p>"))
    db.commit()
    assert "sản phẩm" in dup_fix.redirect_block(db, r)
    db.query(WebItem).filter_by(kind="product").delete()
    strong.link = "https://thanhduc.vn/"
    db.commit()
    assert dup_fix.redirect_block(db, r)  # bài giữ lại là trang chủ: không tự chạy


def test_cap_bai_viet_voi_danh_muc_chi_tach_huong(db, owner, td):
    cat = WebItem(client_id=td.id, kind="product_cat", wp_id=7, title="Máy in cũ", slug="may-in-cu",
                  link="https://thanhduc.vn/danh-muc/may-in-cu/", content="<p>Máy in cũ giá tốt.</p>", score=70,
                  gsc={"clicks": 1, "impr": 100})
    db.add(cat)
    db.commit()
    post = _post(db, td, 44, "Mua bán máy in cũ giá rẻ tại TP.HCM", "mua-ban-may-in-cu", clicks=5, impr=900,
                 conflicts=[{"query": "máy in cũ giá rẻ", "other": "https://thanhduc.vn/danh-muc/may-in-cu/",
                             "other_title": "Máy in cũ", "impr": 900, "pos": 21, "other_pos": 23}])
    [r] = dup_fix.queue(db, td, 5)
    db.commit()
    assert dup_fix.mixed(r) and r.weak_ref == "post:44" and r.strong_ref == "product_cat:7"
    assert "KHÔNG chọn GOP" in dup_fix.prompt(db, r)
    with pytest.raises(BusinessError):
        dup_fix.apply(db, owner, r, "GOP")
    db.rollback()
    r = db.get(DupFix, r.id)
    dup_fix.apply(db, owner, r, "TACH", "khác nhu cầu", "Kinh nghiệm chọn máy in cũ, dẫn link sang danh mục")
    item = db.get(ContentItem, db.get(DupFix, r.id).content_id)
    assert item.update_ref == "post:44" and post.id


def test_uu_tien_cap_nhieu_luot_hien(db, owner, td):
    _post(db, td, 1, "Thuê máy in", "thue-may-in", impr=10,
          conflicts=[{"query": "thuê máy in", "other": "https://thanhduc.vn/cho-thue-may-in/"}])
    _post(db, td, 2, "Cho thuê máy in", "cho-thue-may-in", impr=10)
    _post(db, td, 3, "Thu mua máy in cũ", "thu-mua-may-in-cu", impr=800,
          conflicts=[{"query": "thu mua máy in cũ", "other": "https://thanhduc.vn/thu-mua-may-in/"}])
    _post(db, td, 4, "Thu mua máy in", "thu-mua-may-in", impr=500)
    first = dup_fix.candidates(db, td)[0]
    assert {first[1].wp_id, first[2].wp_id} == {3, 4}
