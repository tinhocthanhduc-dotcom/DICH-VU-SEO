"""Bài cập nhật không bao giờ ghi đè trang chủ / trang hệ thống / trang kéo thả (anh Tuấn 14/11/2026: bài 7)."""
import httpx
import pytest

from app import content, content_plan, opportunities, web_index
from app.errors import BusinessError
from app.models import ContentItem, SeoOpportunity, WebItem
from app.update_guard import problem
from tests.test_chuan_seo_bai_cu import _web, _wp, no_network, owner, td  # noqa: F401  (fixture dùng chung)

HOME = "https://thanhduc.vn/"


def test_luat_chan():
    assert problem("page", HOME) and problem("post", "https://thanhduc.vn") and problem("page", "")
    assert "trang hệ thống" in problem("page", "https://thanhduc.vn/gio-hang/")
    assert "kéo thả" in problem("page", "https://thanhduc.vn/nap-muc/", '[section][row][col]Chữ[/col][/row][/section]')
    assert "kéo thả" in problem("page", "https://thanhduc.vn/x/", '<div class="elementor-widget">')
    assert problem("product", "https://thanhduc.vn/hp-108w/")
    assert problem("post", "https://thanhduc.vn/sua-may-in-11/", "<p>Bài.</p>") == ""
    assert problem("page", "https://thanhduc.vn/gioi-thieu/", "<p>Trang chữ thường.</p>") == ""


def _home(db, td):
    w = WebItem(client_id=td.id, kind="page", wp_id=2, title="Máy in cũ có bảo hành tại Bình Tân – Tin Học Thành Đức",
                slug="trang-chu", link=HOME, content="[section][row]...[/row][/section]")
    db.add(w)
    db.commit()
    return w


def test_khong_tao_bai_cap_nhat_cho_trang_chu(db, owner, td):
    w = _home(db, td)
    with pytest.raises(BusinessError) as e:
        content_plan.create_update_from_web(db, owner, td, w)
    assert "trang chủ" in e.value.message
    o = SeoOpportunity(client_id=td.id, kind="SAT_TOP", page=HOME, query="máy in cũ bình tân", wp_ref="page:2",
                       clicks=1, impressions=300, position=9.0, title=w.title)
    db.add(o)
    db.commit()
    with pytest.raises(BusinessError):
        opportunities.create_update(db, owner, o.id)
    assert db.query(ContentItem).count() == 0


def _bai_7(db, td):
    """Bài cập nhật cũ đã lỡ trỏ về trang chủ (tạo trước khi có luật chặn)."""
    item = ContentItem(client_id=td.id, title="Máy in cũ có bảo hành tại Bình Tân – Tin Học Thành Đức", channel="WEB",
                       status="DRAFT", update_ref="page:2", request_note=f"Chuẩn SEO. Bài cũ: {HOME}",
                       update_source="cũ", body="## Máy in cũ\n\nBài.", meta_description="m" * 140)
    db.add(item)
    db.commit()
    return item


def test_duyet_va_tu_dang_deu_bi_chan_va_chuyen_thanh_bai_moi(db, owner, td):
    _home(db, td)
    item = _bai_7(db, td)
    assert any("trang chủ" in t for t, _u in content.publish_blockers(db, item))
    log = []
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, owner, item.id, http=_wp(log))
    assert e.value.code == "PROTECTED_PAGE" and log == []
    db.refresh(item)
    assert item.status == "DRAFT"
    item.status = "APPROVED"
    db.commit()
    with pytest.raises(BusinessError):
        content.push_to_web(db, owner, item.id, http=_wp(log))
    assert not [x for x in log if x[0] == "POST"]

    item.status = "DRAFT"
    db.commit()
    item = content.to_new_post(db, owner, item.id)
    assert item.update_ref == "" and item.title == "Máy in cũ có bảo hành tại Bình Tân"
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert not any("trang chủ" in t for t, _u in content.publish_blockers(db, item))


def test_web_that_tra_ve_trang_chu_thi_van_chan(db, owner, td):
    """Bài trên web lấy về bị lệch: kiểm tra lần cuối theo link web thật trả về trước khi thay."""
    w = _web(db, td)
    item = ContentItem(client_id=td.id, title="Sửa máy in", channel="WEB", status="APPROVED", update_ref=f"post:{w.wp_id}",
                       request_note=f"Bài cũ: {w.link}", body="Bài.", meta_description="m" * 140)
    db.add(item)
    db.commit()
    posts = []

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"id": 11, "link": HOME, "content": {"raw": "x"}, "title": {"raw": "t"}})
        posts.append(req)
        return httpx.Response(200, json={"id": 11, "status": "publish"})
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert e.value.code == "PROTECTED_PAGE" and posts == []


def test_trang_bai_hien_nut_chuyen_thanh_bai_moi(db, owner, td, browser):
    _home(db, td)
    item = _bai_7(db, td)
    browser.login("tuan")
    page = browser.get(f"/bai/{item.id}").text
    assert "Chuyển thành bài mới" in page and "/duyet-dang" not in page
    r = browser.submit(f"/bai/{item.id}/thanh-bai-moi", {}, page=f"/bai/{item.id}")
    assert r.status_code == 303
    db.expire_all()
    assert db.get(ContentItem, item.id).update_ref == ""


def test_lay_bai_tren_web_loi_giua_chung_thi_khong_xoa_bai(db, owner, td, monkeypatch):
    """Web lỗi 500 (mất kết nối database) ở trang 2: báo lỗi, không coi bài ở trang 2 trở đi là đã bị xóa."""
    monkeypatch.setattr(web_index, "PAGE_PAUSE", 0)
    _web(db, td)
    calls = []

    def handler(req):
        page = int(req.url.params.get("page", "1"))
        calls.append(page)
        if req.url.path.endswith("/posts") and page == 1:
            return httpx.Response(200, json=[{"id": 100 + i, "title": {"rendered": f"B{i}"}, "link": f"https://thanhduc.vn/b{i}/",
                                              "content": {"rendered": ""}} for i in range(web_index.PER_PAGE)])
        return httpx.Response(500, text="<html><title>Database Error</title></html>")
    with pytest.raises(BusinessError):
        web_index.sync_client(db, owner, td.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert db.query(WebItem).filter_by(client_id=td.id, wp_id=11).count() == 1


def _shop(log, desc="<p>Mô tả cũ danh mục.</p>"):
    import json

    def handler(req):
        log.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path == "/wp-json/wp/v2/product_cat" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 258, "slug": "may-in-cu", "name": "Máy in cũ",
                                              "link": "https://thanhduc.vn/may-in-cu/", "description": desc}])
        if req.url.path == "/wp-json/wp/v2/product_cat/258" and req.method == "GET":
            return httpx.Response(200, json={"id": 258, "name": "Máy in cũ", "link": "https://thanhduc.vn/may-in-cu/",
                                             "description": desc})
        if req.url.path == "/wp-json/wp/v2/product_cat/258":
            return httpx.Response(200, json={"id": 258, "link": "https://thanhduc.vn/may-in-cu/"})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_doi_bai_cu_sang_danh_muc_san_pham_va_dang(db, owner, td):
    _home(db, td)
    item = _bai_7(db, td)
    log = []
    with pytest.raises(BusinessError):
        content.retarget(db, owner, item.id, "khong-phai-link")
    item = content.retarget(db, owner, item.id, "https://thanhduc.vn/may-in-cu/", http=_shop(log))
    assert item.update_ref == "product_cat:258" and item.request_note.endswith("Bài cũ: https://thanhduc.vn/may-in-cu/")
    assert item.update_source == "Mô tả cũ danh mục."
    assert not any("trang chủ" in t for t, _u in content.publish_blockers(db, item))
    log.clear()
    item = content.approve_and_publish(db, owner, item.id, http=_shop(log))
    assert item.status == "PUBLISHED" and item.update_backup["content"] == "<p>Mô tả cũ danh mục.</p>"
    sent = [b for m, p, b in log if m == "POST" and p == "/wp-json/wp/v2/product_cat/258"]
    assert len(sent) == 1 and set(sent[0]) == {"description"}       # chỉ thay mô tả, giữ tên danh mục
    assert "term.php?taxonomy=product_cat&tag_ID=258" in item.wp_edit_link
    log.clear()
    content.undo_update(db, owner, item.id, http=_shop(log))
    back = [b for m, p, b in log if m == "POST"][0]
    assert back == {"description": "<p>Mô tả cũ danh mục.</p>"}


def test_doi_bai_cu_sang_bai_viet_tren_web(db, owner, td):
    _home(db, td)
    w = _web(db, td)
    item = _bai_7(db, td)
    item = content.retarget(db, owner, item.id, w.link.rstrip("/"))
    assert item.update_ref == f"post:{w.wp_id}" and item.request_note.endswith(w.link)
    with pytest.raises(BusinessError) as e:  # dán link trang chủ: vẫn bị chặn
        content.retarget(db, owner, item.id, HOME)
    assert "trang chủ" in e.value.message


def test_danh_muc_bi_loc_html_thi_bao_va_thay_lai_duoc(db, owner, td):
    import json
    _home(db, td)
    item = _bai_7(db, td)
    item.body = "## Máy in cũ là gì\n\n- Ý một\n- Ý hai\n\nĐoạn."
    db.commit()
    item = content.retarget(db, owner, item.id, "https://thanhduc.vn/may-in-cu/", http=_shop([]))
    saved = {"desc": "<p>Mô tả cũ danh mục.</p>"}

    def handler(req, strip):
        if req.method == "GET":
            return httpx.Response(200, json={"id": 258, "name": "Máy in cũ", "link": "https://thanhduc.vn/may-in-cu/",
                                             "description": saved["desc"]})
        sent = json.loads(req.content)["description"]
        saved["desc"] = __import__("re").sub(r"</?(h2|h3|ul|li|img)[^>]*>", "", sent) if strip else sent
        return httpx.Response(200, json={"id": 258, "link": "https://thanhduc.vn/may-in-cu/", "description": saved["desc"]})
    web = lambda strip: httpx.Client(transport=httpx.MockTransport(lambda r: handler(r, strip)))  # noqa: E731
    item = content.approve_and_publish(db, owner, item.id, http=web(True))
    actions = [e.action for e in item.events]
    assert any("lọc mất định dạng" in a and "tiêu đề phụ" in a and "danh sách" in a for a in actions)
    # Anh bấm Hoàn tác trước, rồi đưa về nháp: vẫn sửa được, duyệt lại thì thay tiếp
    item = content.undo_update(db, owner, item.id, http=web(False))
    assert saved["desc"] == "<p>Mô tả cũ danh mục.</p>" and item.update_backup["restored_at"]
    item = content.back_to_draft(db, owner, item.id)
    assert item.status == "DRAFT" and item.status in content.EDITABLE
    item = content.approve_and_publish(db, owner, item.id, http=web(False))
    assert "<h2" in saved["desc"] and item.update_backup["content"] == "<p>Mô tả cũ danh mục.</p>"
    assert "restored_at" not in item.update_backup
    db.expire_all()
    assert not any("lọc mất" in e.action for e in db.get(ContentItem, item.id).events[:2])


def test_bai_moi_co_o_thay_vao_trang_co_san(browser, db, owner, td):
    item = ContentItem(client_id=td.id, title="Máy in A3 cũ tại Bình Tân", channel="WEB", status="DRAFT",
                       body="## Máy in A3 cũ\n\nBài.")
    db.add(item)
    db.commit()
    browser.login("tuan")
    page = browser.get(f"/bai/{item.id}").text
    assert "Viết bài này để thay vào một trang có sẵn trên web" in page and f"/bai/{item.id}/doi-bai-cu" in page
    item.status = "PUBLISHED"
    db.commit()
    assert "thay-trang-co-san" not in browser.get(f"/bai/{item.id}").text


def test_dan_link_trang_de_viet_lai(browser, db, owner, td):
    _home(db, td)
    w = _web(db, td)
    db.add(WebItem(client_id=td.id, kind="product_cat", wp_id=260, title="Máy in A3 cũ – Tin Học Thành Đức",
                   slug="may-a3-cu", link="https://thanhduc.vn/may-a3-cu/", content="<p>Mô tả A3.</p>"))
    td.web_synced_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    db.commit()
    browser.login("tuan")
    assert "Viết lại trang này" in browser.get(f"/khach-hang/{td.id}/tren-web").text
    assert "Viết lại trang này" in browser.get(f"/khach-hang/{td.id}/lich").text
    csrf = browser.csrf(f"/khach-hang/{td.id}/tren-web")
    r = browser.post(f"/khach-hang/{td.id}/viet-lai-trang", data={"url": "https://thanhduc.vn/may-a3-cu", "csrf": csrf},
                     follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/bai/")
    item = db.query(ContentItem).filter_by(update_ref="product_cat:260").one()
    assert item.title == "Máy in A3 cũ" and "Mô tả A3." in item.update_source and item.channel == "WEB"
    # Dán lại link cũ: mở đúng bài đang làm, không tạo bài thứ hai
    r = browser.post(f"/khach-hang/{td.id}/viet-lai-trang", data={"url": "https://thanhduc.vn/may-a3-cu/", "csrf": csrf},
                     follow_redirects=False)
    assert r.headers["location"] == f"/bai/{item.id}"
    assert db.query(ContentItem).filter_by(update_ref="product_cat:260").count() == 1
    # Bài viết thường cũng được
    r = browser.post(f"/khach-hang/{td.id}/viet-lai-trang", data={"url": w.link, "csrf": csrf}, follow_redirects=False)
    assert db.query(ContentItem).filter_by(update_ref=f"post:{w.wp_id}").count() == 1
    # Trang chủ: bị chặn, báo lỗi ngay trên trang
    r = browser.post(f"/khach-hang/{td.id}/viet-lai-trang",
                     data={"url": HOME, "csrf": csrf, "back": f"/khach-hang/{td.id}/lich"}, follow_redirects=False)
    assert r.status_code == 303 and "/lich?loi=" in r.headers["location"]
    assert "trang chủ" in browser.get(r.headers["location"]).text


def test_bai_cu_da_gop_301_khong_bao_nham_trang_chu(db, owner, td):
    """Anh Tuấn 26/11/2026, bài 66: bài cũ /cho-thue-may/ đã gộp 301 về bài khác (về nháp), WordPress trả link ?p=...
    App phải báo bài cũ đã gộp + chỉ bài đang đăng, không báo "trang chủ"."""
    from app.models import DupFix
    assert "không còn đăng" in problem("post", "https://thanhduc.vn/?p=1500")
    assert "trang chủ" in problem("post", "https://thanhduc.vn/")
    old, to = "https://thanhduc.vn/cho-thue-may/", "https://thanhduc.vn/thue-may-in-gia-re-tai-hcm/"
    db.add(DupFix(client_id=td.id, pair_key="post:1500|post:1935", a_ref="post:1500", b_ref="post:1935",
                  a_link=old, b_link=to, strong_ref="post:1935", status="XONG", redirect={"tu": old, "den": to}))
    item = ContentItem(client_id=td.id, title="Cho thuê máy in", channel="WEB", status="APPROVED", update_ref="post:1500",
                       request_note=f"Bài cũ: {old}", body="Bài.", meta_description="m" * 140)
    db.add(item)
    db.commit()
    texts = [t for t, _u in content.publish_blockers(db, item)]
    assert any(to in t and "trang chủ" not in t for t in texts)
    posts = []

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"id": 1500, "link": "https://thanhduc.vn/?p=1500", "status": "draft",
                                             "content": {"raw": "x"}, "title": {"raw": "t"}})
        posts.append(req)
        return httpx.Response(200, json={"id": 1500, "status": "publish"})
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert e.value.code == "PROTECTED_PAGE" and to in e.value.message and "trang chủ" not in e.value.message
    assert posts == []


def test_bai_cu_ve_nhap_ngoai_app_cung_bao_ro(db, owner, td):
    w = _web(db, td)
    item = ContentItem(client_id=td.id, title="Sửa máy in", channel="WEB", status="APPROVED", update_ref=f"post:{w.wp_id}",
                       request_note=f"Bài cũ: {w.link}", body="Bài.", meta_description="m" * 140)
    db.add(item)
    db.commit()

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"id": 11, "link": "https://thanhduc.vn/?p=11", "status": "draft",
                                             "content": {"raw": "x"}, "title": {"raw": "t"}})
        return httpx.Response(200, json={"id": 11, "status": "publish"})
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "không còn đăng" in e.value.message and "trang chủ" not in e.value.message
