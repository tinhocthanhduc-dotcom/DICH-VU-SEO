from datetime import datetime, timezone

import pytest

from app import content, internal_links, web_index
from app.clients import ClientInput, create_client
from app.models import WebItem


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", website="https://www.tiema.vn"))
    c.auto_write = False
    db.commit()
    return c


def _web(db, client, rows):
    for i, (kind, slug, title, links) in enumerate(rows, start=1):
        db.add(WebItem(client_id=client.id, kind=kind, wp_id=i, title=title, slug=slug,
                       link=f"https://tiema.vn/{slug}/", out_links=links))
    client.web_synced_at = datetime.now(timezone.utc)
    db.commit()


SITE = [
    ("post", "nap-muc-brother", "Nạp mực máy in Brother tại Bình Tân",
     ["https://www.tiema.vn/hop-muc-brother-tn2385?x=1", "/sua-may-in-brother", "https://facebook.com/tiema"]),
    ("post", "sua-may-in-brother", "Sửa máy in Brother báo lỗi thay mực", []),
    ("post", "meo-giu-may-in", "Mẹo giữ máy in bền", ["https://tiema.vn/meo-giu-may-in/"]),  # tự trỏ về mình: không tính
    ("product", "hop-muc-brother-tn2385", "Hộp mực Brother TN-2385", []),
]


def test_chuan_hoa_link():
    assert internal_links.norm("https://WWW.tiema.vn/abc/?a=1#x", "tiema.vn") == "tiema.vn/abc"
    assert internal_links.norm("/abc/", "tiema.vn") == "tiema.vn/abc"
    assert internal_links.is_internal("/abc", "tiema.vn") and internal_links.is_internal("http://www.tiema.vn/x", "tiema.vn")
    assert not internal_links.is_internal("https://facebook.com/x", "tiema.vn")
    assert web_index._hrefs('<a href="/a">1</a> <a class="x" href="https://b.vn/c">2</a> <a href="#top">3</a>') == ["/a", "https://b.vn/c"]


def test_tong_quan_link_ra_vao_va_mo_coi(db, owner, tiem):
    _web(db, tiem, SITE)
    client, host, rows = internal_links.overview(db, owner, tiem.id)
    assert host == "tiema.vn"
    r = {x.item.slug: x for x in rows}
    assert r["nap-muc-brother"].out == 2 and r["nap-muc-brother"].orphan
    assert [w.slug for w in r["sua-may-in-brother"].inbound] == ["nap-muc-brother"] and r["sua-may-in-brother"].out == 0
    assert r["meo-giu-may-in"].out == 0 and r["meo-giu-may-in"].orphan
    assert not r["hop-muc-brother-tn2385"].orphan
    assert any("Brother" in m.title for m in r["sua-may-in-brother"].suggest)
    # Bài vừa không link ra vừa mồ côi lên đầu.
    assert rows[0].item.slug == "meo-giu-may-in"


def test_may_viet_nhan_danh_sach_link(db, owner, tiem):
    _web(db, tiem, SITE)
    it = content.create_item(db, owner, tiem.id, "Máy in Brother báo thay mực phải làm sao")
    prompt = content.build_prompt(it)
    assert "LIÊN KẾT NỘI BỘ" in prompt and "https://tiema.vn/sua-may-in-brother/" in prompt
    assert "CHỈ dùng đúng các link trong danh sách" in prompt
    fb = content.create_item(db, owner, tiem.id, "Máy in Brother báo thay mực", channel="FACEBOOK")
    assert "LIÊN KẾT NỘI BỘ" not in content.build_prompt(fb)


def test_kiem_tra_link_trong_bai_nhap(db, owner, tiem):
    _web(db, tiem, SITE)
    it = content.create_item(db, owner, tiem.id, "Máy in Brother báo thay mực")
    it.body = "Đọc [sửa máy in Brother](https://tiema.vn/sua-may-in-brother/) nhé."
    db.commit()
    msgs = dict((m, lvl) for lvl, m in content.checks(it))
    assert msgs["1 liên kết nội bộ, nên có 2–4 link sang bài/sản phẩm liên quan"] == "warn"
    it.body = ("[sửa máy](https://tiema.vn/sua-may-in-brother) và [hộp mực](https://www.tiema.vn/hop-muc-brother-tn2385/)"
               " và [bịa](https://tiema.vn/khong-co-bai-nay)")
    db.commit()
    out = content.checks(it)
    assert ("ok", "3 liên kết nội bộ") in out
    assert any("khong-co-bai-nay" in m and lvl == "warn" for lvl, m in out)


def test_trang_lien_ket(browser, db, owner, tiem):
    _web(db, tiem, SITE)
    browser.login("tuan")
    html = browser.get(f"/khach-hang/{tiem.id}/lien-ket").text
    assert "Liên kết nội bộ" in html and "Mồ côi (2)" in html and "Bài chưa dẫn link nào (2)" in html
    html = browser.get(f"/khach-hang/{tiem.id}/lien-ket?loc=mo-coi").text
    body = html.split("<tbody>")[1]
    assert "Mẹo giữ máy in bền" in body and "Sửa máy in Brother báo lỗi thay mực</a></td>" not in body


def test_trang_lien_ket_nhieu_bai_doc_db_mot_lan(db, owner, tiem, monkeypatch):
    """Web nhiều sản phẩm mồ côi: gợi ý bài liên quan đọc bộ chữ một lần cho cả trang (trước đây mỗi dòng đọc lại
    toàn bộ bài trên web, trang chạy quá 100 giây, Cloudflare báo 524)."""
    rows = [("product", f"may-in-{i}", f"Máy in Canon LBP {2900 + i} chính hãng", []) for i in range(300)]
    _web(db, tiem, SITE + rows)
    built = []
    real = web_index.Corpus.__init__
    monkeypatch.setattr(web_index.Corpus, "__init__", lambda self, *a, **k: (built.append(1), real(self, *a, **k))[1])
    _client, _host, out = internal_links.overview(db, owner, tiem.id)
    assert len(built) == 1
    monkeypatch.setattr(web_index.Corpus, "__init__", real)
    assert any(x.suggest for x in out)
    for r in out[:20]:  # cùng kết quả với cách so từng tiêu đề như cũ
        if r.out == 0 or r.orphan:
            assert [m.title for m in r.suggest] == [m.title for m in web_index.similar(
                db, tiem.id, r.item.title, min_score=0.1, limit=4, web_only=True) if m.link != r.item.link][:3]
