"""Chèn ảnh vào giữa bài web (Thư viện, tải lên), gợi ý vị trí, chọn ảnh đại diện, đăng lên WordPress kèm ảnh."""
import json
import re

import httpx
import pytest

from app import content, images, inline_images, markdown, studio
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem, MediaAsset
from tests.test_anh import _jpeg

AI_RESULT = """TIÊU ĐỀ: Nạp mực máy in tại Bình Tân
MÔ TẢ: Nạp mực máy in tại nhà khu Bình Tân, thợ có mặt trong ngày.
NỘI DUNG:
Bản in mờ là dấu hiệu cần nạp mực.

## Khi nào cần nạp mực

Bản in mờ, có vệt trắng.

[ẢNH: thợ đang nạp mực hộp mực Brother]

## Thay trục từ máy in Brother

Trục từ mòn làm bản in có vệt đen.
"""


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    content.save_connection(db, owner, c.id, "https://tiema.vn", "admin", "abcd efgh ijkl")
    return c


def _draft(db, owner, client, channel="WEB"):
    item = content.create_item(db, owner, client.id, "Nạp mực Bình Tân", channel)
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    return item


def _asset(db, client, desc="Máy in Brother thay trục từ", kind="GOC", status="READY"):
    a = studio.save_raw(db, client.id, "Tuấn", _jpeg(), "ảnh", desc)
    a.kind, a.status, a.description = kind, status, desc
    db.commit()
    return a


def test_markdown_anh_va_cho_goi_y():
    body = "Mở đầu\n\n[ẢNH: máy in]\n\n![Thợ <sửa>](thu-vien:7)\n\n![x](javascript:alert(1))"
    out = markdown.to_html(body, img_src=lambda i: f"/media/{i}", slots=True)
    assert '<img src="/media/7" alt="Thợ &lt;sửa&gt;"' in out and "Chỗ gợi ý chèn ảnh: máy in" in out
    assert "javascript" not in out.split("</figure>")[0] and "<img" not in out.split("</figure>")[1]
    plain = markdown.to_html(body)  # lúc đăng: chỗ gợi ý bỏ, ảnh không có link thì bỏ
    assert "<img" not in plain and "Chỗ gợi ý" not in plain
    assert "ẢNH" not in markdown.to_text(body) and "thu-vien" not in markdown.to_text(body)


def test_goi_y_vi_tri():
    body = content.parse_ai_result(AI_RESULT)[2]
    assert inline_images.suggest(body, "bất kỳ") == "o0"  # có chỗ máy viết đánh dấu thì dùng trước
    no_slot = body.replace("[ẢNH: thợ đang nạp mực hộp mực Brother]", "")
    assert inline_images.suggest(no_slot, "Trục từ Brother bị mòn") == "h1"
    assert inline_images.suggest(no_slot, "khách hàng") == "h1"  # không khớp: trước mục thứ hai
    assert inline_images.suggest("Chỉ một đoạn.", "x") == "mo-dau"
    keys = [k for k, _ in inline_images.positions(body)]
    assert keys == ["goi-y", "o0", "dau", "mo-dau", "h0", "h1", "cuoi"]


def test_chen_anh_tu_thu_vien_thay_cho_goi_y_va_ve_nhap(db, owner, khach):
    item = _draft(db, owner, khach)
    content.team_approve(db, owner, item.id)
    a = _asset(db, khach)
    item = inline_images.insert(db, owner, item.id, a.id, alt="Thợ nạp mực [Brother]")
    assert "[ẢNH:" not in item.body and f"![Thợ nạp mực Brother](thu-vien:{a.id})" in item.body
    assert item.status == "DRAFT"  # nhóm đã duyệt bản cũ, chèn ảnh thì phải duyệt lại
    assert any(c[1] == "Có 1 ảnh trong bài" for c in content.checks(item))
    # Chèn đầu bài, không ghi alt: lấy mô tả trong Thư viện.
    item = inline_images.insert(db, owner, item.id, a.id, position="dau")
    assert item.body.startswith(f"![Máy in Brother thay trục từ](thu-vien:{a.id})")
    item = inline_images.remove(db, owner, item.id, a.id)
    assert "thu-vien:" not in item.body


def test_chen_anh_tai_len_vao_thu_vien(db, owner, khach):
    item = _draft(db, owner, khach)
    item = inline_images.insert(db, owner, item.id, upload=_jpeg(), alt="Cửa hàng Tiệm A", position="cuoi")
    a = db.query(MediaAsset).one()
    assert a.kind == "GOC" and a.status == "READY" and a.description == "Cửa hàng Tiệm A"
    assert item.body.rstrip().endswith(f"![Cửa hàng Tiệm A](thu-vien:{a.id})")


def test_chan_chen_sai(db, owner, khach, make_user):
    item = _draft(db, owner, khach)
    other = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE"))
    with pytest.raises(BusinessError, match="Thư viện"):
        inline_images.insert(db, owner, item.id, _asset(db, other).id, alt="x")
    with pytest.raises(BusinessError, match="Thư viện"):
        inline_images.insert(db, owner, item.id, _asset(db, khach, status="DRAFT").id, alt="x")
    with pytest.raises(BusinessError, match="alt"):
        inline_images.insert(db, owner, item.id, _asset(db, khach, desc="").id)
    with pytest.raises(BusinessError, match="Chọn một ảnh"):
        inline_images.insert(db, owner, item.id, alt="x")
    fb = _draft(db, owner, khach, "FACEBOOK")
    with pytest.raises(BusinessError, match="bài web"):
        inline_images.insert(db, owner, fb.id, _asset(db, khach).id, alt="x")
    content.team_approve(db, owner, item.id)
    content.send_to_client(db, owner, item.id)
    with pytest.raises(BusinessError, match="Đưa về nháp"):
        inline_images.insert(db, owner, item.id, _asset(db, khach).id, alt="x")
    with pytest.raises(BusinessError, match="Đưa về nháp"):
        inline_images.set_featured(db, owner, item.id, ref="")


def test_chon_anh_dai_dien(db, owner, khach):
    item = _draft(db, owner, khach)
    assert inline_images.featured(db, item) is None
    made = images.create_images(db, owner, item.id, "MEO", ["VUONG", "NGANG"], "Nạp mực")
    assert inline_images.featured(db, item) == ("anh", made[1].id, False)  # tự chọn cỡ ngang
    inline_images.set_featured(db, owner, item.id, ref=f"anh:{made[0].id}")
    assert inline_images.featured(db, item) == ("anh", made[0].id, True)
    a = _asset(db, khach)
    inline_images.set_featured(db, owner, item.id, asset_id=a.id)
    assert item.featured_ref == f"thu-vien:{a.id}" and inline_images.featured(db, item) == ("thu-vien", a.id, True)
    inline_images.set_featured(db, owner, item.id, ref="")
    assert inline_images.featured(db, item)[2] is False


def _wp(log):
    def handler(req: httpx.Request):
        path = req.url.path
        if path.endswith("/wp/v2/media") and req.method == "POST":
            n = sum(1 for x in log if x[0] == "upload") + 1
            log.append(("upload", req.headers["content-type"], req.headers["content-disposition"]))
            return httpx.Response(201, json={"id": 100 + n, "source_url": f"https://tiema.vn/up/{n}.jpg"})
        if re.search(r"/wp/v2/media/\d+$", path):
            if req.method == "GET":
                return httpx.Response(200, json={"source_url": f"https://tiema.vn/cu/{path.rsplit('/', 1)[1]}.jpg"})
            log.append(("alt", json.loads(req.content)["alt_text"]))
            return httpx.Response(200, json={})
        sent = json.loads(req.content or b"{}")
        log.append(("post", sent))
        return httpx.Response(201, json={"id": 5, "status": sent.get("status"), "link": "https://tiema.vn/nap-muc"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_dang_web_tai_anh_trong_bai_va_anh_dai_dien(db, owner, khach):
    item = _draft(db, owner, khach)
    a = _asset(db, khach)
    b = _asset(db, khach, "Cửa hàng")
    inline_images.insert(db, owner, item.id, a.id, alt="Thợ thay trục từ")
    inline_images.insert(db, owner, item.id, a.id, alt="Lặp lại", position="cuoi")
    inline_images.set_featured(db, owner, item.id, asset_id=b.id)
    item = db.get(ContentItem, item.id)
    item.status = "APPROVED"
    db.commit()
    log = []
    content.push_to_web(db, owner, item.id, http=_wp(log))
    uploads = [x for x in log if x[0] == "upload"]
    assert len(uploads) == 2  # ảnh đại diện + ảnh trong bài; ảnh lặp lại chỉ tải một lần
    post = next(x[1] for x in log if x[0] == "post")
    assert post["featured_media"] == 101
    assert post["content"].count('src="https://tiema.vn/up/2.jpg"') == 2 and 'alt="Thợ thay trục từ"' in post["content"]
    assert "Chỗ gợi ý" not in post["content"] and "thu-vien" not in post["content"]
    db.refresh(a)
    assert a.wp_media_id == 102 and a.used_count == 1


def test_trang_bai_va_trang_khach_duyet(browser, db, owner, khach):
    item = _draft(db, owner, khach)
    a = _asset(db, khach, "Máy in Brother")
    browser.login("tuan")
    page = f"/bai/{item.id}"
    html = browser.get(page).text
    assert "Ảnh trong bài và ảnh đại diện" in html and "Chèn vào bài" in html and f'value="{a.id}"' in html
    assert "Chỗ gợi ý chèn ảnh" in html and "Tạo phiếu Xưởng ảnh từ bài này" in html
    r = browser.post(f"/bai/{item.id}/chen-anh", follow_redirects=False,
                     data={"csrf": browser.csrf(page), "asset_id": str(a.id), "alt": "Thợ nạp mực",
                           "position": "goi-y", "action": "chen"})
    assert r.status_code == 303, r.text
    html = browser.get(page).text
    assert f'<img src="/media/{a.id}" alt="Thợ nạp mực"' in html and "Bỏ khỏi bài" in html
    # Làm ảnh đại diện bằng ảnh tải lên.
    r = browser.post(f"/bai/{item.id}/chen-anh", follow_redirects=False,
                     data={"csrf": browser.csrf(page), "alt": "Cửa hàng", "action": "dai-dien"},
                     files={"photo": ("a.jpg", _jpeg(), "image/jpeg")})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(ContentItem, item.id).featured_ref.startswith("thu-vien:")
    assert "Anh/chị đã chọn ảnh này." in browser.get(page).text
    # Lỗi hiện ngay trên trang bài.
    r = browser.post(f"/bai/{item.id}/chen-anh", data={"csrf": browser.csrf(page), "alt": "x", "action": "chen"})
    assert r.status_code == 400 and "Chọn một ảnh" in r.text
    # Khách xem bài qua link: thấy ảnh trong bài, không xem được ảnh khác của Thư viện.
    content.team_approve(db, owner, item.id)
    item = content.send_to_client(db, owner, item.id)
    browser.cookies.clear()
    html = browser.get(f"/duyet/{item.review_token}").text
    assert f"/duyet/{item.review_token}/thu-vien/{a.id}" in html and "Chỗ gợi ý" not in html
    assert browser.get(f"/duyet/{item.review_token}/thu-vien/{a.id}").headers["content-type"] == "image/jpeg"
    other = _asset(db, khach, "Ảnh khác")
    assert browser.get(f"/duyet/{item.review_token}/thu-vien/{other.id}").status_code == 404
