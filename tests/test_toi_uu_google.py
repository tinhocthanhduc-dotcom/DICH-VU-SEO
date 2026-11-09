"""Đợt 3 dễ dùng: số liệu Search Console thành việc tối ưu, bài cập nhật thay nội dung bài cũ trên web."""
import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app import content, dashboard, n8n_api, opportunities
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentEvent, SeoOpportunity, WebItem

TODAY = date(2026, 11, 30)


def _row(keys, clicks, impr, pos):
    return {"keys": keys, "clicks": clicks, "impressions": impr, "ctr": clicks / impr if impr else 0, "position": pos}


class FakeGoogle:
    def __init__(self, rows=None, pages=None, fail=False):
        self.rows = rows if rows is not None else [
            _row(["sửa máy in bình tân", "https://tiema.vn/sua-may-in/"], 3, 180, 11.4),     # sát trang 1
            _row(["sửa máy in tân phú", "https://tiema.vn/sua-may-in/"], 1, 40, 14.0),       # cùng trang, ít hiện hơn
            _row(["nạp mực quận 6", "https://tiema.vn/nap-muc/"], 1, 400, 3.0),              # top mà ít bấm
            _row(["máy in cũ", "https://tiema.vn/may-in-cu/"], 0, 5, 12.0),                  # quá ít hiện: bỏ
            _row(["mực in", "https://tiema.vn/muc/"], 30, 300, 4.0),                          # ổn: bỏ
        ]
        self.pages = pages or [_row(["https://tiema.vn/sua-may-in/"], 4, 220, 11.0)]
        self.fail = fail
        self.calls = []

    def gsc_query(self, site, start, end, dims, limit=1000):
        self.calls.append((start, end, dims))
        if self.fail:
            raise BusinessError("GOOGLE_FORBIDDEN", "Search Console: chưa cấp quyền")
        return self.rows if dims == ["query", "page"] else self.pages


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="NOI_BO"))
    c.auto_write, c.gsc_site = False, "sc-domain:tiema.vn"
    db.add(WebItem(client_id=c.id, kind="post", wp_id=11, title="Sửa máy in tại nhà", link="https://tiema.vn/sua-may-in/"))
    db.commit()
    return c


def test_tim_co_hoi(db, tiem):
    g = FakeGoogle()
    assert opportunities.scan(db, tiem, g, today=TODAY) == 2
    assert g.calls[0][:2] == ("2026-11-01", "2026-11-28")  # 28 ngày, trừ 2 ngày Search Console chậm
    rows = {o.kind: o for o in opportunities.listing(db, tiem.id)}
    near = rows["SAT_TOP"]
    assert near.query == "sửa máy in bình tân" and near.wp_ref == "post:11" and near.title == "Sửa máy in tại nhà"
    assert "vị trí 11.4" in opportunities.advice(near)
    assert rows["IT_BAM"].query == "nạp mực quận 6" and rows["IT_BAM"].wp_ref == ""  # không khớp bài trên web


def test_bai_app_dang_lau_khong_hien(db, owner, tiem):
    item = content.create_item(db, owner, tiem.id, "Nạp mực Bình Tân")
    item.status = "PUBLISHED"
    item.events.append(ContentEvent(actor="Tuan", action="Đăng lên web", note="https://tiema.vn/nap-muc-binh-tan/",
                                    at=datetime(2026, 10, 1, tzinfo=timezone.utc)))
    db.commit()
    opportunities.scan(db, tiem, FakeGoogle(rows=[]), today=TODAY)
    [o] = opportunities.listing(db, tiem.id)
    assert o.kind == "KHONG_HIEN" and o.page == "https://tiema.vn/nap-muc-binh-tan/"


def test_bo_qua_khong_nhac_lai_va_goi_y_cu_tu_xoa(db, owner, tiem):
    opportunities.scan(db, tiem, FakeGoogle(), today=TODAY)
    near = next(o for o in opportunities.listing(db, tiem.id) if o.kind == "SAT_TOP")
    opportunities.skip(db, owner, near.id)
    opportunities.scan(db, tiem, FakeGoogle(rows=[]), today=TODAY)
    assert opportunities.listing(db, tiem.id) == []                  # gợi ý không còn thấy thì tự bỏ
    assert db.get(SeoOpportunity, near.id).status == "SKIPPED"       # đã bỏ qua thì giữ, không nhắc lại


def test_loi_google_ghi_lai(db, owner, tiem):
    assert opportunities.scan(db, tiem, FakeGoogle(fail=True), today=TODAY) == 0
    assert "chưa cấp quyền" in tiem.gsc_scan_error
    with pytest.raises(BusinessError):
        opportunities.scan_now(db, owner, tiem.id, google=FakeGoogle(fail=True))


def _wp(log):
    def handler(req: httpx.Request):
        log.append((req.method, req.url.path, json.loads(req.content or b"{}")))
        if req.method == "GET" and req.url.path == "/wp-json/wp/v2/posts/11":
            return httpx.Response(200, json={"id": 11, "content": {"raw": "<h2>Sửa tại nhà</h2><p>Thợ tới trong ngày.</p>"}})
        if req.method == "POST" and req.url.path == "/wp-json/wp/v2/posts/11":
            return httpx.Response(200, json={"id": 11, "status": "publish", "link": "https://tiema.vn/sua-may-in/"})
        return httpx.Response(200, json=[])
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tao_bai_cap_nhat_roi_duyet_thay_bai_cu(db, owner, tiem):
    content.save_connection(db, owner, tiem.id, "https://tiema.vn", "admin", "abcd")
    opportunities.scan(db, tiem, FakeGoogle(), today=TODAY)
    near = next(o for o in opportunities.listing(db, tiem.id) if o.kind == "SAT_TOP")
    log = []
    item = opportunities.create_update(db, owner, near.id, http=_wp(log))
    assert item.update_ref == "post:11" and "Thợ tới trong ngày." in item.update_source
    assert "Sửa tại nhà" in item.update_source and "<" not in item.update_source
    assert item.keyword.keyword == "sửa máy in bình tân" and item.keyword.status == "CHOSEN"
    assert not item.dup_note  # cố ý trùng bài cũ: không chặn viết
    assert db.get(SeoOpportunity, near.id).status == "DONE"
    prompt = content.build_prompt(item)
    assert "ĐÂY LÀ BÀI CẬP NHẬT" in prompt and "Thợ tới trong ngày." in prompt and "vị trí 11.4" in prompt
    assert "thay ngay nội dung bài cũ" in content.publish_when(item, True)

    content.set_body(db, owner, item.id, pasted="TIÊU ĐỀ: Sửa máy in tại nhà Bình Tân\nMÔ TẢ: Mô tả\nNỘI DUNG:\n## A\n\nBài mới.")
    log.clear()
    item = content.approve_and_publish(db, owner, item.id, http=_wp(log))
    assert item.status == "PUBLISHED" and item.wp_post_id == 11
    posts = [l for l in log if l[0] == "POST" and l[1] == "/wp-json/wp/v2/posts/11"]
    assert posts and posts[0][2]["title"] == "Sửa máy in tại nhà Bình Tân" and "status" not in posts[0][2]
    assert not any(l[0] == "POST" and l[1] == "/wp-json/wp/v2/posts" for l in log)  # không tạo bài mới
    assert "Cập nhật bài cũ trên web" in [e.action for e in item.events]


def test_khong_khop_bai_tren_web_thi_bao_ro(db, owner, tiem):
    content.save_connection(db, owner, tiem.id, "https://tiema.vn", "admin", "abcd")
    opportunities.scan(db, tiem, FakeGoogle(), today=TODAY)
    low = next(o for o in opportunities.listing(db, tiem.id) if o.kind == "IT_BAM")
    with pytest.raises(BusinessError) as e:
        opportunities.create_update(db, owner, low.id, http=_wp([]))
    assert "wp-admin" in e.value.message


def test_viec_hom_nay_va_trang_tong_quan(browser, db, owner, tiem):
    opportunities.scan(db, tiem, FakeGoogle(), today=TODAY)
    t = dashboard.build(db, owner, "https://x", today=TODAY)
    assert t.optimize and t.optimize[0][1] == 2
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{tiem.id}")
    assert "Nên tối ưu (2)" in r.text and "Tạo bài cập nhật" in r.text and "Sát trang 1" in r.text


def test_n8n_quet_cung_lap_lich(db, owner, tiem, monkeypatch):
    monkeypatch.setattr(opportunities, "Google", type("G", (), {"from_db": staticmethod(lambda s: FakeGoogle())}))
    r = n8n_api.plan(db, "https://x")
    assert "2 gợi ý tối ưu mới" in r["tin"]
