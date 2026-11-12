"""Đợt 1 kế hoạch nội dung: điểm SEO từng bài trên web, bài tranh từ khóa, điểm dự kiến của bài nháp."""
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import content, opportunities, seo_score, web_index
from app.clients import ClientInput, create_client
from app.models import WebItem

NOW = datetime(2026, 11, 12, tzinfo=timezone.utc)

GOOD_HTML = (
    "<p>Nạp mực máy in Bình Tân tại nhà, thợ có mặt trong ngày. " + "chữ " * 1100 + "</p>"
    "<h2>Nạp mực máy in Bình Tân gồm những gì</h2><ul><li>Kiểm tra</li></ul>"
    "<h2>Quy trình</h2><h2>Bảng hãng</h2><table><tr><td>HP</td></tr></table>"
    "<h2>Câu hỏi thường gặp</h2><h3>Bao lâu thì xong?</h3>"
    '<img src="https://tiema.vn/a.jpg" alt="Nạp mực tại Bình Tân">'
    '<a href="https://tiema.vn/sua-may-in/">sửa máy in</a> <a href="/hop-muc-hp/">hộp mực</a>')


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", website="https://tiema.vn"))
    c.auto_write = False
    db.commit()
    return c


def test_bai_day_du_diem_cao_bai_so_sai_diem_thap():
    good = seo_score.criteria("post", "Nạp mực máy in Bình Tân tại nhà, có mặt trong ngày", seo_score.analyze(GOOD_HTML),
                              meta="m" * 140, keyword="nạp mực máy in bình tân", slug="nap-muc-may-in-binh-tan",
                              featured=True, out_links=2, inbound=3, gsc={"impr": 300, "clicks": 12, "pos": 6.2},
                              conflicts=[], age_days=20)
    assert seo_score.total(good) == 100 and seo_score.issues(good) == []

    thin = seo_score.criteria("post", "Mực", seo_score.analyze("<p>Ngắn.</p><img src=x.jpg>"), meta="",
                              keyword="nạp mực bình tân", slug="123", featured=False, out_links=0, inbound=0,
                              gsc={"impr": 0}, conflicts=["“Bài khác” cùng từ khóa “x”"], age_days=900)
    score = seo_score.total(thin)
    assert score < 20 and seo_score.level(score) == "kem"
    names = [c["name"] for c in seo_score.issues(thin)]
    assert names[0] == "Độ dài"  # mất nhiều điểm nhất lên đầu
    notes = " ".join(c["note"] for c in thin)
    assert "Mồ côi" in notes and "1 ảnh thiếu alt" in notes and "Chưa có mô tả Google" in notes


def test_thieu_du_lieu_thi_khong_tru_diem():
    facts = seo_score.analyze(GOOD_HTML)
    detail = seo_score.criteria("post", "Nạp mực máy in Bình Tân tại nhà, có mặt trong ngày", facts)
    names = {c["name"] for c in detail}
    assert "Mô tả Google" not in names and "Hiệu quả 28 ngày" not in names and "Từ khóa ở tiêu đề" not in names
    assert seo_score.total(detail) == 100


def test_tu_khoa_khong_can_dung_thu_tu():
    assert seo_score.has_keyword("sửa máy in bình tân", "Sửa máy in tại quận Bình Tân uy tín")
    assert not seo_score.has_keyword("sửa máy in bình tân", "Sửa máy in Tân Phú")


def _wp():
    def handler(req: httpx.Request):
        path, page = req.url.path, int(dict(req.url.params).get("page", 1))
        if page > 1:
            return httpx.Response(400, json={"code": "rest_post_invalid_page_number", "message": "x"})
        if path.endswith("/wp/v2/posts"):
            return httpx.Response(200, json=[
                {"id": 5, "slug": "nap-muc-may-in-binh-tan", "link": "https://tiema.vn/nap-muc-may-in-binh-tan/",
                 "title": {"rendered": "Nạp mực máy in Bình Tân tại nhà, có mặt trong ngày"},
                 "excerpt": {"rendered": ""}, "content": {"rendered": GOOD_HTML},
                 "modified_gmt": "2026-11-01T03:00:00",
                 "yoast_head_json": {"title": "Nạp mực máy in Bình Tân &#8211; Tiệm A", "description": "d" * 140},
                 "_embedded": {"wp:featuredmedia": [{"source_url": "https://tiema.vn/dd.jpg"}]}},
                {"id": 6, "slug": "sua-may-in", "link": "https://tiema.vn/sua-may-in/",
                 "title": {"rendered": "Sửa máy in"}, "excerpt": {"rendered": ""},
                 "content": {"rendered": "<p>Bài ngắn về sửa máy in.</p>"}, "modified_gmt": "2023-01-01T00:00:00",
                 "yoast_head_json": {"title": "Sửa máy in"}},
            ])
        return httpx.Response(200, json=[])
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lay_bai_tu_web_thi_cham_luon(db, owner, tiem):
    web_index.sync_client(db, owner, tiem.id, http=_wp())
    good = db.query(WebItem).filter_by(wp_id=5).one()
    weak = db.query(WebItem).filter_by(wp_id=6).one()
    assert good.seo == {"title": "Nạp mực máy in Bình Tân – Tiệm A", "description": "d" * 140}
    assert "<h2>" in good.content
    assert weak.score < 50 <= good.score
    detail = {c["name"]: c for c in weak.score_detail}
    assert detail["Mô tả Google"]["got"] == 0
    assert detail["Bài khác trỏ tới"]["got"] > 0  # bài tốt có link trỏ tới bài sửa máy in
    assert "Hiệu quả 28 ngày" not in detail  # chưa nối Search Console


def _row(keys, clicks, impr, pos):
    return {"keys": keys, "clicks": clicks, "impressions": impr, "ctr": clicks / impr if impr else 0, "position": pos}


class FakeGoogle:
    def gsc_query(self, site, start, end, dims, limit=1000):
        if dims == ["query", "page"]:
            return [_row(["nạp mực bình tân", "https://tiema.vn/nap-muc-may-in-binh-tan/"], 5, 200, 7.0),
                    _row(["sửa máy in bình tân", "https://www.tiema.vn/nap-muc-may-in-binh-tan"], 0, 40, 18.0),
                    _row(["sửa máy in bình tân", "https://tiema.vn/sua-may-in/"], 0, 30, 25.0)]
        return [_row(["https://tiema.vn/nap-muc-may-in-binh-tan/"], 5, 240, 9.0)]


def test_search_console_va_an_thit_tu_khoa(db, owner, tiem):
    web_index.sync_client(db, owner, tiem.id, http=_wp())
    tiem.gsc_site = "sc-domain:tiema.vn"
    db.commit()
    opportunities.scan(db, tiem, FakeGoogle(), today=date(2026, 11, 12))
    good = db.query(WebItem).filter_by(wp_id=5).one()
    weak = db.query(WebItem).filter_by(wp_id=6).one()
    assert good.gsc["impr"] == 240 and good.gsc["query"] == "nạp mực bình tân"
    assert weak.gsc["impr"] == 0  # Google không cho hiện trang này
    assert [c["query"] for c in good.conflicts] == ["sửa máy in bình tân"]
    assert weak.conflicts[0]["other"] == good.link
    detail = {c["name"]: c for c in good.score_detail}
    assert good.main_keyword == "nạp mực bình tân"
    assert detail["Hiệu quả 28 ngày"]["got"] == 10 and detail["Không tranh từ khóa"]["got"] == 0


def test_bai_trung_chu_de_theo_tieu_de(db, tiem):
    for i, t in enumerate(["Nạp mực máy in Brother Bình Tân", "Nạp mực Brother tại Bình Tân", "Sửa máy in Canon Tân Phú"]):
        db.add(WebItem(client_id=tiem.id, kind="post", wp_id=i + 1, title=t, link=f"https://tiema.vn/{i}/"))
    db.commit()
    pairs = seo_score.dup_pairs(db.query(WebItem).all())
    assert len(pairs) == 1 and {pairs[0][1].wp_id, pairs[0][2].wp_id} == {1, 2}
    seo_score.rescore(db, tiem, now=NOW)
    w = db.query(WebItem).filter_by(wp_id=1).one()
    assert any(c["name"] == "Không tranh từ khóa" and c["got"] == 0 for c in w.score_detail)


def test_trang_diem_seo(browser, db, owner, tiem):
    web_index.sync_client(db, owner, tiem.id, http=_wp())
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{tiem.id}/diem-seo")
    assert r.status_code == 200
    page = r.text
    assert "Điểm SEO bài trên web" in page and "Sửa máy in" in page
    assert page.index("Sửa máy in") < page.index("Nạp mực máy in Bình Tân tại nhà")  # điểm thấp lên trước
    r = browser.get(f"/khach-hang/{tiem.id}/diem-seo?muc=tot")
    assert "Nạp mực máy in Bình Tân tại nhà" in r.text and ">Sửa máy in<" not in r.text
    r = browser.submit(f"/khach-hang/{tiem.id}/diem-seo/cham-lai", {}, page=f"/khach-hang/{tiem.id}/diem-seo")
    from urllib.parse import unquote
    assert r.status_code == 303 and "Đã chấm lại 2 bài" in unquote(r.headers["location"])


def test_diem_du_kien_bai_nhap(browser, db, owner, tiem):
    item = content.create_item(db, owner, tiem.id, "Nạp mực Bình Tân")
    item.body = "Nạp mực Bình Tân tận nơi.\n\n## Câu hỏi thường gặp\n\n- Một\n- Hai"
    item.meta_description = "x" * 130
    db.commit()
    score, detail = seo_score.score_draft(item)
    assert 0 < score < 100 and any(c["name"] == "Độ dài" for c in detail)
    browser.login("tuan")
    assert "Điểm SEO dự kiến" in browser.get(f"/bai/{item.id}").text
