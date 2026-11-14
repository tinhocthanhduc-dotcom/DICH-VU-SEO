import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import content, web_index
from app.clients import ClientInput, create_client
from app.models import Client, ContentItem, WebItem

AI = "TIÊU ĐỀ: Bài\nMÔ TẢ: Mô tả\nNỘI DUNG:\n## Mục\nNội dung."


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    return create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))


def _web(db, client, *titles, kind="post"):
    for i, t in enumerate(titles, start=len(db.query(WebItem).all()) + 1):
        db.add(WebItem(client_id=client.id, kind=kind, wp_id=i, title=t, link=f"https://tiema.vn/{i}"))
    client.web_synced_at = datetime.now(timezone.utc)  # coi như vừa lấy, không gọi mạng
    db.commit()


def test_cham_diem_giong_nhau(db, owner, tiem):
    _web(db, tiem, "Nạp mực máy in Brother tại Bình Tân", "Nạp mực máy in Canon tại Bình Tân",
         "Nạp mực máy in HP tại Tân Phú", "Sửa máy in tại Quận 6", "Bơm mực máy in Brother quận Tân Phú")
    top = web_index.similar(db, tiem.id, "Nạp mực máy in Brother Bình Tân giá rẻ")
    assert top[0].title == "Nạp mực máy in Brother tại Bình Tân" and top[0].is_dup
    # Khác hãng hoặc khác quận thì không coi là trùng (chữ chung "nạp mực máy in" nhẹ ký).
    assert not any(m.is_dup for m in web_index.similar(db, tiem.id, "Nạp mực máy in Epson tại Bình Tân"))
    assert not any(m.is_dup for m in web_index.similar(db, tiem.id, "Nạp mực máy in Brother tại Quận 8"))
    assert web_index.words("Nạp mực BÌNH TÂN, uy tín!") == {"nap", "muc", "binh", "tan"}


def test_trung_thi_khong_tu_viet(db, owner, tiem, browser):
    _web(db, tiem, "Nạp mực máy in Brother tại Bình Tân")
    it = content.create_item(db, owner, tiem.id, "Nạp mực máy in Brother Bình Tân")
    assert it.ai_status is None and "Nạp mực máy in Brother tại Bình Tân" in it.dup_note
    ok = content.create_item(db, owner, tiem.id, "Sửa máy in Canon LBP 2900 kẹt giấy")
    assert ok.ai_status == "QUEUED" and ok.dup_note == ""

    browser.login("tuan")
    html = browser.get(f"/bai/{it.id}").text
    assert "Có thể trùng bài đã có" in html and "https://tiema.vn/1" in html
    # Người xem rồi vẫn cho viết (góc khác).
    browser.submit(f"/bai/{it.id}/nho-may", {"writer": ""}, page=f"/bai/{it.id}")
    db.expire_all()
    it = db.get(ContentItem, it.id)
    assert it.ai_status == "QUEUED" and it.dup_note == ""
    assert "Có thể trùng bài đã có" not in browser.get(f"/bai/{it.id}").text


def test_trung_voi_bai_trong_app_cung_dot(db, owner, tiem):
    first = content.create_item(db, owner, tiem.id, "Nạp mực Brother Bình Tân")
    second = content.create_item(db, owner, tiem.id, "Nạp mực Brother tại Bình Tân")
    assert first.ai_status == "QUEUED" and second.ai_status is None and "Trong app" in second.dup_note


def test_doi_chu_de_het_trung_thi_tu_viet(db, owner, tiem):
    _web(db, tiem, "Nạp mực máy in Brother tại Bình Tân", "Sửa máy in HP Quận 6")
    it = content.create_item(db, owner, tiem.id, "Nạp mực Brother Bình Tân")
    assert it.ai_status is None
    content.update_plan(db, owner, it.id, "Nạp mực Brother Bình Tân", "WEB", "", "")  # chưa đổi: vẫn chờ
    assert db.get(ContentItem, it.id).ai_status is None
    content.update_plan(db, owner, it.id, "Cách chọn mực Brother chính hãng cho văn phòng", "WEB", "", "")
    db.expire_all()
    it = db.get(ContentItem, it.id)
    assert it.ai_status == "QUEUED" and it.dup_note == ""


def test_may_viet_nhan_kem_bai_lien_quan(db, owner, tiem):
    tiem.auto_write = False
    _web(db, tiem, "Nạp mực máy in Brother tại Bình Tân", "Chính sách bảo hành")
    it = content.create_item(db, owner, tiem.id, "Bảng giá nạp mực máy in Brother")
    prompt = content.build_prompt(it)
    assert "BÀI ĐÃ CÓ TRÊN WEB" in prompt and "https://tiema.vn/1" in prompt and "Chính sách" not in prompt


def _wp(log, posts_page2=False):
    def handler(req: httpx.Request):
        path, q = req.url.path, dict(req.url.params)
        log.append((path, q.get("page")))
        page = int(q.get("page", 1))
        if path.endswith("/wp/v2/posts"):
            if page > 1:
                return httpx.Response(400, json={"code": "rest_post_invalid_page_number", "message": "x"})
            return httpx.Response(200, json=[{
                "id": 5, "slug": "nap-muc-brother", "link": "https://tiema.vn/nap-muc-brother",
                "title": {"rendered": "Nạp mực Brother &amp; Canon"}, "excerpt": {"rendered": "<p>Tóm tắt</p>"},
                "content": {"rendered": '<p><img src="https://tiema.vn/a.jpg"><img src=\'https://tiema.vn/b.jpg\'></p>'},
                "modified_gmt": "2026-10-01T03:00:00",
                "_embedded": {"wp:featuredmedia": [{"source_url": "https://tiema.vn/dai-dien.jpg"}]}}])
        if path.endswith("/wp/v2/pages"):
            return httpx.Response(200, json=[{"id": 9, "title": {"rendered": "Liên hệ"}, "link": "https://tiema.vn/lh",
                                              "content": {"rendered": ""}}])
        if path.endswith("/wc/store/v1/products"):
            return httpx.Response(200, json=[{"id": 77, "name": "Hộp mực Brother TN-2385", "permalink": "https://tiema.vn/p/77",
                                              "description": '<img src="https://tiema.vn/mo-ta.jpg">',
                                              "images": [{"src": "https://tiema.vn/p1.jpg"}, {"src": "https://tiema.vn/p2.jpg"},
                                                         {"src": "https://tiema.vn/p3.jpg"}]}])
        if path.endswith("/wp/v2/product_cat"):
            return httpx.Response(200, json=[
                {"id": 260, "name": "Máy in A3 cũ", "slug": "may-a3-cu", "link": "https://tiema.vn/may-a3-cu/",
                 "description": "<h2>Máy in A3 cũ</h2><p>Mô tả.</p>"},
                {"id": 1, "name": "Chưa phân loại", "slug": "uncategorized", "link": "https://tiema.vn/c/", "description": ""}])
        return httpx.Response(404, json={"message": "không có"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lay_bai_tu_web_kem_anh(db, owner, tiem):
    tiem.website = "https://tiema.vn"
    db.commit()
    log = []
    counts = web_index.sync_client(db, owner, tiem.id, http=_wp(log))
    assert counts == {"post": 1, "page": 1, "product": 1, "product_cat": 1}
    post = db.query(WebItem).filter_by(kind="post").one()
    assert post.title == "Nạp mực Brother & Canon" and post.featured_image == "https://tiema.vn/dai-dien.jpg"
    assert post.body_images == ["https://tiema.vn/a.jpg", "https://tiema.vn/b.jpg"] and post.excerpt == "Tóm tắt"
    prod = db.query(WebItem).filter_by(kind="product").one()
    assert prod.featured_image.endswith("p1.jpg") and len(prod.gallery) == 2 and prod.body_images[0].endswith("mo-ta.jpg")
    assert db.get(Client, tiem.id).web_synced_at is not None

    # Bài đã gỡ khỏi web thì lần lấy sau xóa khỏi danh sách.
    db.add(WebItem(client_id=tiem.id, kind="post", wp_id=999, title="Bài cũ đã gỡ"))
    db.commit()
    web_index.sync_client(db, owner, tiem.id, http=_wp([]))
    assert {w.wp_id for w in db.query(WebItem).filter_by(kind="post")} == {5}


def test_bai_moi_trung_mo_ta_danh_muc(db, owner, tiem):
    tiem.website = "https://tiema.vn"
    db.commit()
    web_index.sync_client(db, owner, tiem.id, http=_wp([]))
    cat = db.query(WebItem).filter_by(kind="product_cat").one()
    assert cat.link == "https://tiema.vn/may-a3-cu/" and "<h2>" in cat.content
    for i, t in enumerate(["Sửa máy in tại Bình Tân", "Nạp mực Canon Bình Tân", "Thay trống Brother Bình Tân"]):
        db.add(WebItem(client_id=tiem.id, kind="post", wp_id=100 + i, title=t, link=f"https://tiema.vn/b{i}"))
    db.commit()
    it = content.create_item(db, owner, tiem.id, "Máy in A3 cũ tại Bình Tân")
    assert it.ai_status is None and "Máy in A3 cũ" in it.dup_note and "Danh mục SP" in it.dup_note
    # Dán link danh mục để viết bài thay mô tả danh mục: dùng dữ liệu đã lấy, không cần hỏi lại web.
    it = content.retarget(db, owner, it.id, "https://tiema.vn/may-a3-cu/")
    assert it.update_ref == "product_cat:260" and "Máy in A3 cũ" in it.update_source


def test_trang_bai_tren_web(db, owner, tiem, browser):
    _web(db, tiem, "Nạp mực máy in Brother tại Bình Tân")
    db.add(WebItem(client_id=tiem.id, kind="product", wp_id=50, title="Hộp mực TN-2385", featured_image="https://tiema.vn/p.jpg",
                   gallery=["https://tiema.vn/g.jpg"]))
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{tiem.id}/tren-web"
    html = browser.get(page).text
    assert "Hộp mực TN-2385" in html and "https://tiema.vn/p.jpg" in html and "1 album" in html
    html = browser.get(page + "?q=Nạp mực máy in Brother Bình Tân").text
    assert "Có thể trùng" in html
    # Không có website lẫn kết nối thì báo rõ.
    r = browser.submit(page + "/lay-ve", {}, page=page)
    assert r.status_code == 400 and "chưa có kết nối web hoặc địa chỉ website" in r.text


def test_du_lieu_cu_thi_tu_lay_lai(db, owner, tiem, monkeypatch):
    calls = []
    monkeypatch.setattr(web_index, "sync_client", lambda *a, **k: calls.append(1))
    web_index.sync_if_stale(db, tiem)
    assert calls == []  # chưa có website: bỏ qua
    tiem.website = "https://tiema.vn"
    tiem.web_synced_at = datetime.now(timezone.utc) - timedelta(hours=2)
    web_index.sync_if_stale(db, tiem)
    assert calls == []  # mới lấy 2 giờ trước
    tiem.web_synced_at = datetime.now(timezone.utc) - timedelta(days=2)
    web_index.sync_if_stale(db, tiem)
    assert calls == [1]
