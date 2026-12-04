"""Cập nhật ảnh mô tả cho bài viết từ cổng tải (04/12/2026): đợt ảnh → bài trên web khớp → bài cập nhật có ảnh thật."""
import uuid

from app import content
from app import post_photos as pp
from app.models import ContentItem, MediaAsset, TeamTask, WebItem
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_san_pham_tu_anh import _enter, _jpeg, _reset, gate  # noqa: F401

AI = """TIÊU ĐỀ: Sửa máy in HP 107a kẹt giấy tại Bình Tân
MÔ TẢ: Thợ Thành Đức sửa máy in HP 107a kẹt giấy tận nơi ở Bình Tân, có mặt trong ngày.
NỘI DUNG:
Máy in HP 107a kẹt giấy là lỗi hay gặp.

## Nguyên nhân

Trục kéo giấy mòn.

![Thợ thay trục kéo giấy máy in HP 107a](thu-vien:{a})

## Cách xử lý

Thay trục kéo giấy mới.
"""


def _posts(db, client):
    for wp_id, title, link, html in [
        (11, "Sửa máy in HP 107a kẹt giấy tại Bình Tân", "https://tiema.vn/sua-107a/",
         "<p>Máy in HP 107a kẹt giấy.</p><h2>Nguyên nhân</h2><p>Trục mòn.</p>"),
        (12, "Nạp mực máy in Brother tại Tân Phú", "https://tiema.vn/nap-muc-brother/", "<p>Nạp mực Brother.</p>"),
        (13, "Sửa máy in tận nơi Bình Tân", "https://tiema.vn/sua-may-in-binh-tan/", "<p>Thợ có mặt trong ngày.</p>"),
        (14, "Trang chủ", "https://tiema.vn/", "<p>x</p>"),
    ]:
        db.add(WebItem(client_id=client.id, kind="post", wp_id=wp_id, title=title, link=link, content=html))
    db.commit()


def _upload(gate, csrf, tags, title="", n=2):  # noqa: F811
    ids = []
    for i in range(n):
        data = _jpeg()
        r = gate.post("/phan", data={"csrf": csrf, "upload_id": uuid.uuid4().hex, "index": 0, "total": 1,
                                     "size": len(data), "name": f"IMG_{i}.JPG", "mime": "image/jpeg",
                                     "title": title, "tags": tags}, files={"chunk": ("phan", data)})
        assert r.status_code == 200, r.text
        ids.append(r.json()["asset_id"])
    return ids


def test_khop_model_dich_vu_khu_vuc_ra_dung_bai(gate, db, owner, khach):  # noqa: F811
    _posts(db, khach)
    csrf = _enter(gate, db, owner, khach)
    ids = _upload(gate, csrf, "Thợ đang làm, Sửa máy in, Bình Tân, HP 107a", "Thay trục kéo giấy HP 107a")
    r = gate.post("/dot-xong", data={"csrf": csrf, "posts": "1", "asset_ids": ",".join(map(str, ids)),
                                     "product": "HP 107a", "title": "Thay trục kéo giấy HP 107a"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert [b["link"] for b in j["bai"]] == ["https://tiema.vn/sua-107a/"]   # bài máy khác / Brother không lấy
    assert "Đã giao 1 bài" in j["tin_bai"] and "trang_thai" not in j
    item = db.get(ContentItem, j["bai"][0]["id"])
    assert item.update_ref == "post:11" and item.ai_status == "QUEUED"
    assert pp.listed(item) == ids and "GIỮ NGUYÊN nội dung" in item.request_note
    assert item.request_note.rstrip().endswith("Bài cũ: https://tiema.vn/sua-107a/")
    t = db.query(TeamTask).filter_by(kind="BAI_SUA", ref=f"content:{item.id}").one()
    assert t.data["nguon"] == "anh_cong_tai" and t.data["anh"] == ids
    prompt = content.build_prompt(item)
    assert "thu-vien:%d" % ids[0] in prompt and "Không thêm dòng [ẢNH" in prompt


def test_khong_co_bai_khop_thi_bao_khong_tao_bai(gate, db, owner, khach):  # noqa: F811
    _posts(db, khach)
    csrf = _enter(gate, db, owner, khach)
    ids = _upload(gate, csrf, "Thợ đang làm, Máy photocopy, Quận 7", "Bảo trì Ricoh MP 2014")
    j = gate.post("/dot-xong", data={"csrf": csrf, "posts": "1", "asset_ids": ",".join(map(str, ids)),
                                     "title": "Bảo trì Ricoh MP 2014"}).json()
    assert j["bai"] == [] and "App không tự tạo bài mới" in j["tin_bai"]
    assert not db.query(ContentItem).count()


def test_chi_khu_vuc_va_dich_vu_khong_model(db, owner, khach):  # noqa: F811
    _posts(db, khach)
    a = MediaAsset(client_id=khach.id, kind="GOC", file="x.jpg", description="Thợ sửa máy in tại công ty khách",
                   tags=["Thợ đang làm", "Sửa máy in", "Bình Tân"], status="READY", created_by=owner.full_name)
    db.add(a)
    db.commit()
    out = pp.finish(db, owner, khach.id, [a.id])
    links = [b["link"] for b in out["bai"]]
    assert "https://tiema.vn/sua-may-in-binh-tan/" in links and "https://tiema.vn/" not in links
    assert "https://tiema.vn/nap-muc-brother/" not in links


def test_anh_cua_nguoi_khac_hoac_video_khong_nhan(db, owner, khach, make_user):  # noqa: F811
    _posts(db, khach)
    a = MediaAsset(client_id=khach.id, kind="GOC", file="x.jpg", tags=["Sửa máy in", "Bình Tân"], status="READY",
                   created_by="Người khác")
    v = MediaAsset(client_id=khach.id, kind="VID", file="v.mp4", tags=["Sửa máy in", "Bình Tân"], status="READY",
                   created_by=owner.full_name)
    db.add_all([a, v])
    db.commit()
    out = pp.finish(db, owner, khach.id, [a.id, v.id])
    assert out["bai"] == [] and "chưa cập nhật bài nào" in out["tin"]


def test_bai_dang_co_ban_sua_thi_them_anh_vao_do(db, owner, khach):  # noqa: F811
    _posts(db, khach)
    a = MediaAsset(client_id=khach.id, kind="GOC", file="x.jpg", description="Thay trục HP 107a",
                   tags=["Sửa máy in", "Bình Tân", "HP 107a"], status="READY", created_by=owner.full_name)
    db.add(a)
    db.commit()
    first = pp.finish(db, owner, khach.id, [a.id], "HP 107a")["bai"][0]["id"]
    b = MediaAsset(client_id=khach.id, kind="GOC", file="y.jpg", description="Máy HP 107a sau khi sửa",
                   tags=["Sau khi sửa", "Sửa máy in", "Bình Tân", "HP 107a"], status="READY", created_by=owner.full_name)
    db.add(b)
    db.commit()
    out = pp.finish(db, owner, khach.id, [b.id], "HP 107a")
    assert out["bai"][0]["id"] == first and db.query(ContentItem).count() == 1
    assert pp.listed(db.get(ContentItem, first)) == [a.id, b.id]


def test_may_viet_quen_anh_thi_app_tu_dat_va_bo_anh_khong_dang(db, owner, khach):  # noqa: F811
    _posts(db, khach)
    a = MediaAsset(client_id=khach.id, kind="GOC", file="x.jpg", description="Thay trục kéo giấy HP 107a",
                   tags=["Sửa máy in", "Bình Tân", "HP 107a"], status="READY", created_by=owner.full_name)
    b = MediaAsset(client_id=khach.id, kind="GOC", file="y.jpg", description="Máy in HP 107a sau khi sửa",
                   tags=["Sửa máy in", "HP 107a"], status="READY", created_by=owner.full_name)
    c = MediaAsset(client_id=khach.id, kind="GOC", file="z.jpg", description="Phiếu giao hàng có địa chỉ khách",
                   tags=["Sửa máy in", "HP 107a"], status="READY", created_by=owner.full_name)
    db.add_all([a, b, c])
    db.commit()
    item_id = pp.finish(db, owner, khach.id, [a.id, b.id, c.id], "HP 107a")["bai"][0]["id"]
    db.get(MediaAsset, c.id).tags = ["Không đăng: có địa chỉ khách"]   # AI gắn thẻ sau khi giao bài
    item = db.get(ContentItem, item_id)
    item.ai_status = "RUNNING"
    db.commit()
    text = AI.replace("{a}", str(a.id)) + f"\n![Phiếu giao hàng](thu-vien:{c.id})\n"
    item = content.ai_submit(db, item_id, text)
    refs = [r[0] for r in __import__("app.markdown", fromlist=["image_refs"]).image_refs(item.body)]
    assert a.id in refs and b.id in refs and c.id not in refs
    assert refs.count(a.id) == 1
    assert any("tự đặt" in e.action for e in item.events)


def test_khong_tick_thi_dot_xong_khong_dung_bai(gate, db, owner, khach):  # noqa: F811
    _posts(db, khach)
    csrf = _enter(gate, db, owner, khach)
    ids = _upload(gate, csrf, "Sửa máy in, Bình Tân, HP 107a")
    j = gate.post("/dot-xong", data={"csrf": csrf, "asset_ids": ",".join(map(str, ids))}).json()
    assert "tin_bai" not in j and not db.query(ContentItem).count()


def test_trang_tai_co_o_tick(gate, db, owner, khach):  # noqa: F811
    _enter(gate, db, owner, khach)
    html = gate.get("/").text
    assert 'name="update_posts"' in html and "Cập nhật ảnh mô tả cho bài viết" in html
