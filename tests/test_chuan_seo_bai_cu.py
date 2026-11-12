"""Đợt 3 kế hoạch nội dung: nút Chuẩn SEO bài cũ, điểm trước/sau, lưu bản cũ để Hoàn tác, ghi mô tả vào Yoast."""
import json

import httpx
import pytest

from app import content, content_plan
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem, Keyword, WebItem

OLD_HTML = "<p>Bài cũ ngắn về sửa máy in.</p>"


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
    c.auto_write = False
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    db.commit()
    return c


def _web(db, c, wp_id=11, score=35):
    w = WebItem(client_id=c.id, kind="post", wp_id=wp_id, title=f"Sửa máy in {wp_id}", slug=f"sua-may-in-{wp_id}",
                link=f"https://thanhduc.vn/sua-may-in-{wp_id}/", content=OLD_HTML, score=score,
                score_detail=[{"group": "Nội dung", "name": "Độ dài", "got": 0, "max": 15, "note": "6 chữ, nên từ 1000 chữ"}])
    db.add(w)
    db.commit()
    return w


def _wp(log, yoast=True):
    def handler(req: httpx.Request):
        body = json.loads(req.content) if req.content else None
        log.append((req.method, req.url.path, body))
        if req.method == "GET":
            return httpx.Response(200, json={"id": 11, "title": {"raw": "Sửa máy in 11"}, "content": {"raw": OLD_HTML},
                                             "excerpt": {"raw": "Tóm tắt cũ"}, "featured_media": 7, "status": "publish"})
        meta = (body or {}).get("meta") or {}
        return httpx.Response(200, json={"id": 11, "status": "publish", "link": "https://thanhduc.vn/sua-may-in-11/",
                                         "meta": meta if yoast else {}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ready(db, owner, td, w):
    kw = Keyword(client_id=td.id, keyword="sửa máy in bình tân", keyword_plain="sua may in binh tan", status="CHOSEN")
    db.add(kw)
    db.commit()
    item = content_plan.create_update_from_web(db, owner, td, w, kw.id, "Điểm SEO 35/100")
    item.body = "## Sửa máy in Bình Tân\n\nBài mới đầy đủ hơn."
    item.meta_description = "m" * 140
    item.status = "DRAFT"
    db.commit()
    return item


def test_duyet_thay_bai_cu_luu_ban_cu_va_ghi_yoast(db, owner, td):
    w = _web(db, td)
    item = _ready(db, owner, td, w)
    log = []
    item = content.approve_and_publish(db, owner, item.id, http=_wp(log))
    assert item.status == "PUBLISHED"
    assert item.update_backup["content"] == OLD_HTML and item.update_backup["excerpt"] == "Tóm tắt cũ"
    assert item.update_backup["featured_media"] == 7
    post = [b for m, p, b in log if m == "POST" and p == "/wp-json/wp/v2/posts/11"][0]
    assert post["meta"] == {"_yoast_wpseo_metadesc": "m" * 140, "_yoast_wpseo_focuskw": "sửa máy in bình tân"}
    assert "Web chưa cho ghi mô tả Google vào Yoast" not in [e.action for e in item.events]

    # Hoàn tác: gửi lại đúng bản cũ, chỉ một lần.
    log.clear()
    item = content.undo_update(db, owner, item.id, http=_wp(log))
    back = [b for m, p, b in log if m == "POST"][0]
    assert back["content"] == OLD_HTML and back["title"] == "Sửa máy in 11" and back["excerpt"] == "Tóm tắt cũ"
    assert back["featured_media"] == 7 and item.update_backup["restored_at"]
    with pytest.raises(BusinessError):
        content.undo_update(db, owner, item.id, http=_wp([]))


def test_web_chua_mo_o_yoast_thi_bao_trong_lich_su(db, owner, td):
    item = _ready(db, owner, td, _web(db, td))
    item = content.approve_and_publish(db, owner, item.id, http=_wp([], yoast=False))
    assert item.status == "PUBLISHED"
    assert "Web chưa cho ghi mô tả Google vào Yoast" in [e.action for e in item.events]


def test_nut_chuan_seo_tren_trang_diem(browser, db, owner, td):
    a, b, c = _web(db, td, 11, 20), _web(db, td, 12, 30), _web(db, td, 13, 40)
    content_plan.create_update_from_web(db, owner, td, c)  # bài 13 đang sửa thì không tạo thêm
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/diem-seo").text
    assert "Chuẩn SEO các bài đã tick" in page and "Đang sửa" in page
    r = browser.post(f"/khach-hang/{td.id}/diem-seo/chuan-seo",
                     data={"ids": [str(a.id), str(b.id), str(c.id)], "csrf": browser.csrf(f"/khach-hang/{td.id}/diem-seo")},
                     follow_redirects=False)
    assert r.status_code == 303
    refs = sorted(i.update_ref for i in db.query(ContentItem).all())
    assert refs == ["post:11", "post:12", "post:13"]
    one = db.query(ContentItem).filter_by(update_ref="post:11").one()
    assert "Chuẩn SEO bài cũ (điểm hiện tại 20/100)" in one.request_note and "nên từ 1000 chữ" in one.request_note
    one.body = "## Mục\n\nBài mới."
    db.commit()
    assert "Bài cũ 20" in browser.get(f"/bai/{one.id}").text
