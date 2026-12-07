import json

import httpx
import pytest
from sqlalchemy import select

from app import content, keywords, markdown
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import ContentItem, Keyword, WebConnection

AI_RESULT = """TIÊU ĐỀ: Nạp mực máy in tại Bình Tân, thợ có mặt trong ngày
MÔ TẢ: Thành Đức nạp mực máy in tận nơi ở Bình Tân, thợ có mặt trong ngày, mực chất lượng, bảo hành rõ ràng cho văn phòng.
NỘI DUNG:
Máy in hết mực giữa giờ làm là chuyện **rất phiền**.

## Khi nào cần nạp mực
- Bản in mờ
- Máy báo Toner Low
"""


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def client_tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân\nQuận 6", "forbidden": "Không ghi giá\nKhông hứa số phút"})
    return c


def test_markdown_thoat_ky_tu_va_dinh_dang():
    html = markdown.to_html("# Tiêu đề\nĐoạn <script>alert(1)</script> **đậm**\n\n- một\n- hai\n\n1. a\n[web](https://a.vn)")
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<h2>Tiêu đề</h2>" in html and "<strong>đậm</strong>" in html
    assert "<ul>\n<li>một</li>\n<li>hai</li>\n</ul>" in html and "<ol>" in html
    assert '<a href="https://a.vn">web</a>' in html
    assert markdown.to_html("[x](javascript:alert(1))").count("<a ") == 0


def test_tach_ket_qua_ai():
    t, d, b = content.parse_ai_result(AI_RESULT)
    assert t.startswith("Nạp mực máy in tại Bình Tân") and d.startswith("Thành Đức nạp mực")
    assert b.startswith("Máy in hết mực") and "## Khi nào" in b
    assert content.parse_ai_result("Chỉ có nội dung") == ("", "", "Chỉ có nội dung")


def test_goi_y_tu_khoa_ghep_khu_vuc_va_chong_trung(db, owner, client_tiem):
    asked = []

    def fake(q):
        asked.append(q)
        return [q, q + " giá rẻ", "Nạp mực máy in bình tân"]
    n = keywords.suggest(db, owner, client_tiem.id, "nạp mực máy in", True, fetch=fake)
    assert asked == ["nạp mực máy in", "nạp mực máy in Bình Tân", "nạp mực máy in Quận 6"]
    rows = db.scalars(select(Keyword).order_by(Keyword.keyword)).all()
    assert n == len(rows) == 6  # "nạp mực máy in bình tân" không bị thêm 2 lần dù khác hoa thường
    assert {k.area for k in rows if "6" in k.keyword} == {"Quận 6"}
    with pytest.raises(BusinessError):
        keywords.suggest(db, owner, client_tiem.id, "\n".join(str(i) for i in range(11)), fetch=fake)


def test_google_suggest_doc_ket_qua_va_loi_mang():
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=["q", ["a", "b"]])))
    assert keywords.google_suggest("q", ok) == ["a", "b"]
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    assert keywords.google_suggest("q", bad) == []


def test_dua_tu_khoa_vao_lich_qua_web(browser, owner, client_tiem, db):
    keywords.add_manual(db, owner, client_tiem.id, "sửa máy in bình tân\nnạp mực quận 6")
    browser.login("tuan")
    ids = [str(k.id) for k in db.scalars(select(Keyword))]
    r = browser.post(f"/khach-hang/{client_tiem.id}/tu-khoa/xu-ly", follow_redirects=False,
                     data={"ids": ids, "action": "len-lich", "channel": "WEB",
                           "csrf": browser.csrf(f"/khach-hang/{client_tiem.id}/tu-khoa")})
    assert r.status_code == 303
    db.expire_all()
    items = db.scalars(select(ContentItem)).all()
    assert sorted(i.title for i in items) == ["Nạp mực quận 6", "Sửa máy in bình tân"]
    assert all(k.status == "CHOSEN" for k in db.scalars(select(Keyword)))
    page = browser.get(f"/khach-hang/{client_tiem.id}/lich").text
    assert "Chưa xếp ngày" in page and "Sửa máy in bình tân" in page


def _wp_transport(log, live=False):
    def handler(req: httpx.Request):
        log.append((req.method, req.url.path, json.loads(req.content or b"{}")))
        assert req.headers["Authorization"].startswith("Basic ")
        if req.method == "GET":
            return httpx.Response(200, json={"id": 77, "status": "publish" if live else "draft"})
        sent = json.loads(req.content or b"{}")
        return httpx.Response(201, json={"id": 77, "status": sent.get("status", "draft"), "link": "https://tiema.vn/bai-77"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_vong_duyet_hai_lop_va_len_web(browser, owner, client_tiem, db):
    item = content.create_item(db, owner, client_tiem.id, "Nạp mực Bình Tân", "WEB", "2027-12-05")
    assert "Không ghi giá" in content.build_prompt(item)
    browser.login("tuan")
    page = f"/bai/{item.id}"
    content.set_body(db, owner, item.id, pasted=AI_RESULT)  # như máy viết xong (sửa tay thì bỏ việc trong hàng chờ)
    # Chưa nhóm duyệt thì không gửi khách được.
    r = browser.submit(f"/bai/{item.id}/gui-khach", {}, page=page)
    assert r.status_code == 400 and "không làm được" in r.text
    browser.submit(f"/bai/{item.id}/nhom-duyet", {}, page=page)
    browser.submit(f"/bai/{item.id}/gui-khach", {}, page=page)
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.status == "CLIENT_REVIEW" and item.review_token
    # Đang chờ khách thì khóa sửa.
    assert browser.submit(f"/bai/{item.id}/noi-dung", {"title": "x", "body": "y"}, page=page).status_code == 400

    with type(browser)(browser.app) as guest:  # khách không đăng nhập
        link = f"/duyet/{item.review_token}"
        assert "Nạp mực máy in tại Bình Tân" in guest.get(link).text
        assert guest.post(link, data={"decision": "changes", "name": "Anh Nam"}).status_code == 400
        assert "Đã nhận yêu cầu sửa" in guest.post(link, data={"decision": "changes", "name": "Anh Nam",
                                                                "feedback": "Thêm số hotline"}).text
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.status == "CHANGES" and item.client_feedback == "Thêm số hotline"

    browser.submit(f"/bai/{item.id}/noi-dung", {"title": item.title, "meta_description": item.meta_description,
                                                "body": item.body + "\nGọi 0888.304.668"}, page=page)
    browser.submit(f"/bai/{item.id}/nhom-duyet", {}, page=page)
    browser.submit(f"/bai/{item.id}/gui-khach", {}, page=page)
    db.expire_all()
    token = db.get(ContentItem, item.id).review_token
    with type(browser)(browser.app) as guest:
        assert "đã được duyệt" in guest.post(f"/duyet/{token}", data={"decision": "approve", "name": "Anh Nam"}).text
        # Quyết định xong thì link không cho bấm lại.
        assert "Duyệt bài này" not in guest.get(f"/duyet/{token}").text

    db.expire_all()
    content.save_connection(db, owner, client_tiem.id, "https://tiema.vn", "admin", "abcd efgh ijkl")
    conn = db.get(WebConnection, client_tiem.id)
    assert "abcd" not in conn.wp_password_enc
    log = []
    item = content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    # Ngày đăng 05/12/2027 còn ở phía trước: hẹn ngày, WordPress tự đăng lúc 8:00.
    assert item.status == "ON_WEB_DRAFT" and item.wp_post_id == 77
    from app import publications
    [pub] = publications.of_content(db, item)  # lượt đăng: app đăng (mức 1), hẹn ngày
    assert (pub.status, pub.level, pub.ext_id, pub.channel) == ("LEN_LICH", 1, "77", "WEB")
    assert content.mark_live_from_web(db, client_tiem.id, {999}) == 0
    method, path, body = log[0]
    assert (method, path, body["status"], body["date"]) == ("POST", "/wp-json/wp/v2/posts", "future", "2027-12-05T08:00:00")
    assert "<h2>Khi nào cần nạp mực</h2>" in body["content"]
    # Bấm đăng lần nữa với cùng bản đã duyệt: không gọi web lần hai (khóa nghiệp vụ đã XONG).
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    assert e.value.code == "ALREADY_DONE" and len(log) == 1
    # Lần trước lỗi thì cho đăng lại, ghi đè đúng bài đang hẹn (theo wp_post_id).
    from app import bundles
    _gia_lap_loi(db, f"publish:bundle:{bundles.current(db, item).id}:WEB")
    content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    assert log[-1][1] == "/wp-json/wp/v2/posts/77" and log[-1][2]["status"] == "future"
    _gia_lap_loi(db, f"publish:bundle:{bundles.current(db, item).id}:WEB")
    # Bài trên web đã đăng công khai thì không ghi đè.
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=_wp_transport([], live=True))
    assert e.value.code == "WEB_ALREADY_LIVE"
    names = [ev.action for ev in db.get(ContentItem, item.id).events]
    assert "Khách duyệt qua link" in names and "Khách yêu cầu sửa" in names


def _gia_lap_loi(db, key):
    from sqlalchemy import update
    from app.models import Action
    db.execute(update(Action).where(Action.business_key == key).values(status="LOI"))
    db.commit()


def test_chua_duyet_khong_len_web_duoc(db, owner, client_tiem):
    item = content.create_item(db, owner, client_tiem.id, "Bài A")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id)
    assert e.value.code == "BAD_STEP"


def test_duyet_thay_khach_phai_ghi_cach_duyet(db, owner, client_tiem, make_user):
    item = content.create_item(db, owner, client_tiem.id, "Bài A")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    editor = make_user("lan")
    with pytest.raises(BusinessError):
        content.team_approve(db, editor, item.id)  # biên tập không tự duyệt bài, và chưa được giao khách này
    content.team_approve(db, owner, item.id)
    with pytest.raises(BusinessError) as e:
        content.approve_on_behalf(db, owner, item.id, "")
    assert e.value.code == "NOTE_REQUIRED"
    assert content.approve_on_behalf(db, owner, item.id, "Anh Nam duyệt qua Zalo").status == "APPROVED"


def test_dua_ve_nhap_lam_link_cu_het_hieu_luc(db, owner, client_tiem):
    item = content.create_item(db, owner, client_tiem.id, "Bài A")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    content.team_approve(db, owner, item.id)
    token = content.send_to_client(db, owner, item.id).review_token
    content.back_to_draft(db, owner, item.id)
    with pytest.raises(BusinessError):
        content.item_by_token(db, token)


def test_kiem_tra_nhanh_bao_ghi_gia(db, owner, client_tiem):
    keywords.add_manual(db, owner, client_tiem.id, "nạp mực bình tân")
    kw = db.scalar(select(Keyword))
    item = content.create_item(db, owner, client_tiem.id, "Bài A", keyword_id=kw.id)
    content.set_body(db, owner, item.id, title="Nạp mực Bình Tân giá tốt",
                     body="Nạp mực bình tân chỉ 80.000đ, thợ tới trong 30 phút.")
    msgs = dict((t, lvl) for lvl, t in content.checks(db.get(ContentItem, item.id)))
    assert any("ghi giá" in t for t in msgs) and any("phút" in t for t in msgs)
    assert msgs["Từ khóa có trong tiêu đề"] == "ok"


def test_nhan_dien_gia_khong_nham_so_trang_muc():
    from app.content import _PRICE
    for text in ("Mực hộp in W1360X, HP M211d, M211dw, M236dw 2.6k", "in 2600 trang", "HP M211d"):
        assert not _PRICE.search(text), text
    for text in ("chỉ 250k", "giá 99 k", "1.250.000đ", "1,5 triệu", "500 nghìn"):
        assert _PRICE.search(text), text
