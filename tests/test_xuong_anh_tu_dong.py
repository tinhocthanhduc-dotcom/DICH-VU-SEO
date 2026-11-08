"""Đợt A Xưởng ảnh: máy tự làm (chọn mẫu, cỡ, ảnh, AI soạn chữ, AI soát ảnh, tự vẽ lại), cỡ theo chỗ đăng và cỡ tùy
chỉnh, khách nội bộ một nút Duyệt và đưa lên web, tin Zalo có ảnh chờ duyệt."""
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import content, image_jobs, images, n8n_api, studio, studio_auto
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.image_render import Design, render
from app.main import app
from app.models import MediaProject
from tests.test_anh import _jpeg
from tests.test_xuong_anh import FakeWeb

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def noi_bo(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", phone="0888.304.668", status="ACTIVE",
                                             package="NOI_BO", ai_writer="CLAUDE"))
    save_brand(db, owner, c.id, {"colors": "#0B5CAD\n#F5A524", "forbidden": "Không ghi giá\nKhông hứa số phút",
                                 "areas": "Bình Tân\nTân Phú", "selling_points": "Thợ có mặt trong ngày"})
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


@pytest.fixture
def api(engine):
    with TestClient(app) as c:
        yield c


def _b64(size=(1200, 800)) -> str:
    return base64.b64encode(_jpeg(size=size)).decode()


def test_co_theo_cho_dang_va_co_tuy_chinh(db, owner, noi_bo):
    assert images.size_dims("BANNER") == (1920, 600) and images.size_dims("1600x900") == (1600, 900)
    assert images.size_dims("5000x900") is None and images.size_dims("3000x300") is None  # quá lớn / quá dẹt
    assert images.size_name("1600x900") == "Tùy chỉnh 1600×900"
    with pytest.raises(BusinessError):
        images.custom_size("abc", "900")
    # Mọi mẫu ghép được ở mọi cỡ có sẵn và cỡ rất dẹt / rất cao mà không lỗi.
    photo = images._open_upload(_jpeg(size=(1000, 800)))
    for key in list(images.SIZES) + ["3000x600", "600x2400"]:
        w, h = images.size_dims(key)
        for t in images.TEMPLATES:
            out = render(Design(template=t, width=w, height=h, headline="Nạp mực máy in tại nhà Bình Tân",
                                subline="Thợ có mặt trong ngày", tag="Mẹo hay", phone="0888.304.668",
                                brand_name="Thành Đức", photo1=photo, photo2=photo))
            assert out.size == (w, h)

    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Khai trương chi nhánh Tân Phú", purpose="BANNER")
    assert (p.template, p.sizes) == ("UU_DAI", ["BANNER"])
    studio.update_project(db, owner, p.id, {"sizes": ["BANNER"], "custom_w": "1600", "custom_h": "900",
                                            "headline": "Khai trương chi nhánh Tân Phú"})
    studio.preview(db, owner, p.id)
    assert sorted(a.size for a in studio.previews(p)) == ["1600x900", "BANNER"]
    with pytest.raises(BusinessError) as e:
        studio.update_project(db, owner, p.id, {"sizes": ["VUONG"], "custom_w": "100", "custom_h": "900"})
    assert e.value.code == "BAD_SIZE"
    db.rollback()
    # Đổi chỗ đăng: cỡ và mẫu theo gợi ý, ghép lại ngay.
    studio.set_purpose(db, owner, p.id, "STORY")
    assert p.sizes == ["STORY"] and [a.size for a in studio.previews(p)] == ["STORY"]


def test_may_tu_lam_roi_ai_soan_chu_va_ve(api, db, owner, noi_bo):
    raw = studio.save_raw(db, noi_bo.id, "x", _jpeg(size=(1200, 900)), "ảnh", "Thợ thay trống máy in Brother tại văn phòng")
    db.commit()
    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Cách thay trống máy in Brother", purpose="WEB")
    # Máy chọn luôn ảnh thật hợp chủ đề trong Thư viện, ghép thử ngay, rồi giao AI soạn chữ.
    assert p.template == "MEO" and p.photo1 == raw.file and [a.size for a in studio.previews(p)] == ["NGANG"]
    assert (p.ai_task, p.ai_status) == ("KE_HOACH", "QUEUED") and studio_auto.busy(p) == "Chờ Claude soạn chữ và chọn ảnh"
    # Máy Codex không nhận việc của khách dùng Claude.
    assert api.get("/ai/anh/chu?may=codex", headers=KEY).json() == []
    jobs = api.get("/ai/anh/chu?may=claude", headers=KEY).json()
    assert [j["loai"] for j in jobs] == ["KE_HOACH"] and "đang có sẵn một ảnh gốc" in jobs[0]["lenh"]
    answer = {"mau": "MEO", "chu_lon": "Thay trống máy in Brother tại chỗ", "chu_nho": "Thợ có mặt trong ngày",
              "nhan": "Mẹo hay", "anh": "ve", "mo_ta_ve": "Văn phòng nhỏ, máy in laser trắng"}
    r = api.post(f"/ai/anh/chu/{p.id}/tra-loi", headers=KEY, json={"tra_loi": "```json\n" + json.dumps(answer) + "\n```"})
    assert r.status_code == 200 and r.json()["nho_ve"]
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.headline == "Thay trống máy in Brother tại chỗ" and not p.ai_status
    assert [(j.status, j.note) for j in p.image_jobs] == [("QUEUED", "Văn phòng nhỏ, máy in laser trắng")]

    # Codex vẽ xong → ghép thử → giao AI soát. Soát không đạt → tự vẽ lại, tối đa 2 lượt.
    for lan in range(3):
        job = image_jobs.take_jobs(db)[0]
        image_jobs.submit(db, job["id"], _b64())
        db.expire_all()
        p = db.get(MediaProject, p.id)
        assert p.ai_task == "SOAT" and studio.previews(p)
        qc = api.get("/ai/anh/chu?may=claude", headers=KEY).json()[0]
        assert qc["loai"] == "SOAT" and qc["anh_base64"] and qc["ten_file"] in qc["lenh"]
        api.post(f"/ai/anh/chu/{p.id}/tra-loi", headers=KEY,
                 json={"tra_loi": '{"dat": false, "loi": "máy in bị méo", "dan_ve_lai": "vẽ máy in nhìn thẳng"}'})
        db.expire_all()
        p = db.get(MediaProject, p.id)
        if lan < 2:
            assert p.ai_tries == lan + 1 and not studio.previews(p) and "máy in bị méo" in p.image_jobs[0].note
    # Hết lượt: giữ ảnh, báo lỗi cho người quyết.
    assert p.ai_tries == 2 and not p.image_jobs and studio.previews(p)
    assert ("warn", "AI soát ảnh thấy lỗi: máy in bị méo") in studio.checks(p)

    # AI trả lời hỏng → báo lỗi trên phiếu, không vỡ.
    studio_auto.ask_again(db, owner, p.id, "nhấn mạnh có mặt trong ngày")
    api.get("/ai/anh/chu?may=claude", headers=KEY)
    assert api.post(f"/ai/anh/chu/{p.id}/tra-loi", headers=KEY, json={"tra_loi": "không có json"}).status_code == 422
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.ai_status == "FAILED" and "Người duyệt dặn: nhấn mạnh" in p.source_text


def test_ai_ghi_gia_thi_giu_chu_cu(api, db, owner, noi_bo):
    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Ưu đãi nạp mực cuối năm", purpose="FACEBOOK")
    old = p.headline
    api.get("/ai/anh/chu?may=claude", headers=KEY)
    api.post(f"/ai/anh/chu/{p.id}/tra-loi", headers=KEY,
             json={"tra_loi": '{"mau": "UU_DAI", "chu_lon": "Nạp mực chỉ 99k", "anh": "giu"}'})
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.headline == old and any("vi phạm" in h["action"] for h in p.history)
    assert sorted(a.size for a in studio.previews(p)) == ["DOC", "VUONG"]


def test_san_pham_khong_lay_anh_mon_khac(db, owner, noi_bo):
    studio.save_raw(db, noi_bo.id, "x", _jpeg(), "ảnh", "Hộp mực Brother TN-2385 chính hãng")
    db.commit()
    made = studio.create_from_products(db, owner, noi_bo.id, [{"id": "12", "name": "Hộp mực Brother TN-1010"}],
                                       "FACEBOOK")
    assert made[0].template == "SAN_PHAM" and not made[0].photo1


def test_noi_bo_mot_nut_duyet_va_dua_len_web(browser, db, owner, noi_bo, monkeypatch):
    web = FakeWeb()
    http = httpx.Client(transport=httpx.MockTransport(web))
    real = studio.wordpress_for
    monkeypatch.setattr(studio, "wordpress_for", lambda s, cid, h=None: real(s, cid, http))
    p = studio.create_from_web(db, owner, noi_bo.id, "PRODUCT", "5", "FEATURED", "https://tiema.vn/u/dai-dien.jpg",
                               http=http)
    # Ảnh sản phẩm trên web: mẫu Chỉ logo, không chữ, ghép thử ngay, không cần AI.
    assert p.template == "CHI_LOGO" and p.purpose == "SAN_PHAM" and studio.previews(p) and not p.ai_status
    assert not any("Hotline" in m or "màu thương hiệu" in m for _, m in studio.checks(p))

    browser.login("tuan")
    page = f"/xuong-anh/{p.id}"
    text = browser.get(page).text
    assert "Duyệt và đưa lên web" in text and "Nhóm duyệt" not in text and "Chữ trên ảnh" not in text
    r = browser.submit(f"/xuong-anh/{p.id}/duyet-dang", {}, page=page)
    assert r.status_code == 303
    db.expire_all()
    p = db.get(MediaProject, p.id)
    assert p.status == "DONE" and p.replaced and web.product["images"][0]["id"] == p.replaced["media_id"]
    assert "Đã lên web" in browser.get(page).text

    # Khách ngoài không dùng được nút một lần.
    ngoai = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE", package="SEO_DIA_PHUONG"))
    q = studio.create_project(db, owner, ngoai.id, "TU_DO", "Thông báo nghỉ lễ")
    with pytest.raises(BusinessError) as e:
        studio_auto.approve_publish(db, owner, q.id)
    assert e.value.code == "NOT_INTERNAL"


def test_trang_phieu_doi_cho_dang_doi_anh_va_ai_lam_lai(browser, db, owner, noi_bo):
    a = studio.save_raw(db, noi_bo.id, "x", _jpeg(size=(1200, 900)), "ảnh", "Cửa hàng")
    db.commit()
    browser.login("tuan")
    r = browser.submit("/xuong-anh/moi", {"client_id": noi_bo.id, "source_type": "TU_DO",
                                          "title": "Nạp mực tận nơi Bình Tân", "purpose": "FACEBOOK"})
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    page = f"/xuong-anh/{pid}"
    text = browser.get(page).text
    assert "Chờ Codex soạn chữ và chọn ảnh" not in text and "Chờ Claude soạn chữ và chọn ảnh" in text
    assert "Duyệt, đưa vào Thư viện" in text and "Ảnh bìa Facebook / Zalo OA" in text and "Banner web" in text
    assert browser.submit(f"/xuong-anh/{pid}/cho-dang", {"purpose": "BANNER"}, page=page).status_code == 303
    # Chọn ảnh Thư viện ở khung Ảnh: không đụng chữ, mẫu, cỡ; ghép lại ngay.
    assert browser.submit(f"/xuong-anh/{pid}/luu", {"action": "preview", "photo1_asset": a.id}, page=page).status_code == 303
    db.expire_all()
    p = db.get(MediaProject, pid)
    assert p.sizes == ["BANNER"] and p.photo1 == a.file and p.show_phone and [x.size for x in studio.previews(p)] == ["BANNER"]
    # AI vẽ lại ảnh nền với lời dặn.
    r = browser.submit(f"/xuong-anh/{pid}/ai-lam-lai", {"note": "tông xanh", "note_prefix": "vẽ"}, page=page)
    assert r.status_code == 303
    db.expire_all()
    p = db.get(MediaProject, pid)
    assert [(j.status, j.note) for j in p.image_jobs] == [("QUEUED", "tông xanh")] and not studio.previews(p)
    assert browser.submit(f"/xuong-anh/{pid}/huy-ai", {}, page=page).status_code == 303
    assert "Codex" in browser.get(page).text


def test_tin_zalo_co_anh_cho_duyet(db, owner, noi_bo):
    p = studio.create_project(db, owner, noi_bo.id, "TU_DO", "Thông báo nghỉ lễ", purpose="FACEBOOK")
    studio_auto.cancel_ai(db, owner, p.id)
    out = n8n_api.summary(db, "https://app")
    assert out["co_tin"] and "Ảnh chờ anh duyệt (1):" in out["tin"] and f"https://app/xuong-anh/{p.id}" in out["tin"]


def test_script_z2_lam_viec_chu_anh(monkeypatch, tmp_path):
    from scripts import may_ai as w
    calls, seen = [], {}

    def fake_call(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return [{"id": 3, "loai": "KE_HOACH", "ten": "a", "lenh": "soạn"},
                    {"id": 4, "loai": "SOAT", "ten": "b", "lenh": "xem soat-4.jpg", "ten_file": "soat-4.jpg",
                     "anh_base64": _b64((200, 100))}]
        return {}

    def fake_claude(lenh, thu_muc, anh=None):
        if anh is not None:
            seen["anh"] = anh.exists() and anh.name
        return '{"dat": true}' if anh else '{"chu_lon": "x"}'
    monkeypatch.setattr(w, "call", fake_call)
    monkeypatch.setattr(w, "hoi_claude", fake_claude)
    monkeypatch.setattr(w, "HOME", tmp_path)
    assert w.viec_chu_anh("claude") == 2
    assert calls[0] == ("GET", "/ai/anh/chu?may=claude", None) and seen["anh"] == "soat-4.jpg"
    assert ("POST", "/ai/anh/chu/4/tra-loi", {"tra_loi": '{"dat": true}'}) in calls
    assert not (tmp_path / ".dichvuseo-claude" / "soat-4.jpg").exists()  # xem xong thì xóa ảnh tạm
