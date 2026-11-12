"""Đợt 4 kế hoạch nội dung: tự đề xuất link bài ↔ bài từ cụm chữ có sẵn, duyệt rồi chèn lên web, hoàn tác gỡ đúng link."""
import json

import httpx
import pytest

from app import content, link_suggest, web_index
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import LinkSuggestion, WebItem

A = ("<!-- wp:paragraph --><p>Khi máy báo lỗi, nhiều văn phòng chọn nạp mực máy in Brother ngay tại chỗ.</p>"
     "<!-- /wp:paragraph --><h2>Sửa máy in Canon</h2><p>Xem thêm <a href='/khac/'>sửa máy in Canon</a> ở đây.</p>")
B = "<p>Bài về nạp mực máy in Brother.</p>"
C = "<p>Hướng dẫn sửa máy in Canon kẹt giấy tại nhà. Sửa máy in Canon cần thợ có kinh nghiệm.</p>"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", website="https://thanhduc.vn"))
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    for i, (title, slug, body, kw) in enumerate([
            ("Mẹo dùng máy in văn phòng", "meo-may-in", A, ""),
            ("Nạp mực máy in Brother tại nhà", "nap-muc-may-in-brother", B, "nạp mực máy in brother"),
            ("Sửa máy in Canon: lỗi thường gặp", "sua-may-in-canon", C, "")], start=1):
        db.add(WebItem(client_id=c.id, kind="post", wp_id=i, title=title, slug=slug, link=f"https://thanhduc.vn/{slug}/",
                       content=body, out_links=web_index._hrefs(body), main_keyword=kw))
    db.commit()
    return c


def test_tim_cum_chu_bo_qua_link_va_tieu_de():
    assert link_suggest.find_anchor(A, "sửa máy in Canon") is None   # chỉ có trong tiêu đề mục và trong link có sẵn
    new, tag = link_suggest.insert_link(A, "nạp mực máy in brother", "https://thanhduc.vn/nap/")
    assert tag == '<a href="https://thanhduc.vn/nap/">nạp mực máy in Brother</a>' and tag in new
    assert new.replace(tag, "nạp mực máy in Brother") == A
    assert link_suggest.anchors_for(WebItem(title="Sửa máy in Canon: lỗi thường gặp", main_keyword="")) == ["Sửa máy in Canon"]


def test_de_xuat_uu_tien_bai_mo_coi(db, td):
    n = link_suggest.refresh(db, td)
    db.commit()
    got = {(s.source.wp_id, s.target.wp_id, s.anchor) for s in link_suggest.pending(db, td.id)}
    assert (1, 2, "nạp mực máy in brother") in got        # bài 1 nhắc đúng cụm, bài 2 mồ côi
    assert not any(t == 3 and src == 1 for src, t, _ in got)  # cụm chỉ nằm trong tiêu đề mục / link có sẵn: không đề xuất
    assert n == len(got)
    s = next(x for x in link_suggest.pending(db, td.id) if x.target.wp_id == 2)
    assert "nạp mực máy in Brother" in s.context and '<b class="anchor">' in link_suggest.highlight(s)
    # Chạy lại không tạo trùng.
    assert link_suggest.refresh(db, td) == n


def _wp(log, store):
    def handler(req: httpx.Request):
        wp_id = int(req.url.path.rstrip("/").split("/")[-1])
        if req.method == "GET":
            return httpx.Response(200, json={"id": wp_id, "title": {"raw": "t"}, "content": {"raw": store[wp_id]},
                                             "excerpt": {"raw": ""}, "featured_media": 0})
        body = json.loads(req.content)
        log.append((wp_id, body))
        store[wp_id] = body["content"]
        return httpx.Response(200, json={"id": wp_id})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_duyet_chen_roi_hoan_tac(db, owner, td, make_user):
    link_suggest.refresh(db, td)
    db.commit()
    s = next(x for x in link_suggest.pending(db, td.id) if x.target.wp_id == 2 and x.source.wp_id == 1)
    with pytest.raises(BusinessError):
        link_suggest.apply(db, make_user("bt", "editor"), td.id, [s.id])  # chỉ Chủ
    store, log = {1: A + "<p>Người sửa thêm sau.</p>"}, []
    done, missed = link_suggest.apply(db, owner, td.id, [s.id], http=_wp(log, store))
    assert (done, missed) == (1, 0)
    assert list(log[0][1]) == ["content"]  # chỉ thay nội dung
    assert '<a href="https://thanhduc.vn/nap-muc-may-in-brother/">nạp mực máy in Brother</a>' in store[1]
    s = db.get(LinkSuggestion, s.id)
    assert s.status == "APPLIED" and s.batch_id
    src = db.query(WebItem).filter_by(wp_id=1).one()
    assert "https://thanhduc.vn/nap-muc-may-in-brother/" in src.out_links
    # Hoàn tác: gỡ đúng link đã chèn, giữ chỗ người sửa.
    store[1] += "<p>Sửa tiếp sau khi chèn.</p>"
    assert link_suggest.undo(db, owner, s.batch_id, http=_wp(log, store)) == 1
    assert "<a href=\"https://thanhduc.vn/nap" not in store[1] and "Sửa tiếp sau khi chèn." in store[1]
    assert db.get(LinkSuggestion, s.id).status == "UNDONE"


def test_bai_doi_chu_thi_khong_chen(db, owner, td):
    link_suggest.refresh(db, td)
    db.commit()
    s = next(x for x in link_suggest.pending(db, td.id) if x.source.wp_id == 1)
    done, missed = link_suggest.apply(db, owner, td.id, [s.id], http=_wp([], {1: "<p>Đã viết lại hết.</p>"}))
    assert (done, missed) == (0, 1) and db.get(LinkSuggestion, s.id).status == "SKIPPED"


def test_trang_lien_ket(browser, db, owner, td):
    link_suggest.refresh(db, td)
    db.commit()
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/lien-ket").text
    assert "Đề xuất chèn link" in page and "Chèn lên web các dòng đã tick" in page
    ids = [str(s.id) for s in link_suggest.pending(db, td.id)]
    r = browser.post(f"/khach-hang/{td.id}/lien-ket/de-xuat",
                     data={"do": "bo-qua", "ids": ids, "csrf": browser.csrf(f"/khach-hang/{td.id}/lien-ket")},
                     follow_redirects=False)
    assert r.status_code == 303 and link_suggest.pending(db, td.id) == []
