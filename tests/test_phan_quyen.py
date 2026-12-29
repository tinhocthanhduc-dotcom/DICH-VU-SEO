"""Phân quyền theo mức rủi ro: Người duyệt duyệt được việc rủi ro thấp của khách mình được giao, việc có giá / bảo hành /
thông số vẫn chờ Chủ; Nhân viên không duyệt."""
import pytest

from app import clients, content, permissions, users
from app.errors import BusinessError
from tests.test_duyet_va_dang import AI_RESULT, _draft, _wp_publish, noi_bo, owner  # noqa: F401

CO_GIA = AI_RESULT.replace("Bản in mờ, có vệt trắng.", "Nạp mực giá 120.000đ một hộp, bảo hành 12 tháng.")


@pytest.fixture(autouse=True)
def _bo_qua_quy_tac_anh(monkeypatch):
    """Test này xét luồng duyệt / đăng, không xét ảnh: bỏ qua quy tắc "bài đăng phải có ảnh sát nội dung" (15/12/2026,
    có test riêng ở test_anh_sat_noi_dung.py)."""
    monkeypatch.setattr("app.post_image.require", lambda *a, **k: None)


@pytest.fixture
def duyet(db, make_user, owner, noi_bo):  # noqa: F811
    u = make_user("lan", "approver")
    clients.assign_member(db, owner, noi_bo.id, u.id, True)
    return u


@pytest.fixture
def nhan_vien(db, make_user, owner, noi_bo):  # noqa: F811
    u = make_user("minh", "editor")
    clients.assign_member(db, owner, noi_bo.id, u.id, True)
    return u


def test_nguoi_duyet_duyet_va_dang_bai_thuong(db, owner, noi_bo, duyet):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    log = []
    item = content.approve_and_publish(db, duyet, item.id, http=_wp_publish(log))
    assert item.status == "PUBLISHED"
    assert any(e.actor == duyet.full_name for e in item.events)  # ghi tên người bấm


def test_bai_co_gia_phai_cho_chu(db, owner, noi_bo, duyet):  # noqa: F811
    item = content.create_item(db, owner, noi_bo.id, "Nạp mực Bình Tân", "WEB", "")
    content.set_body(db, owner, item.id, pasted=CO_GIA)
    assert permissions.owner_reason(db, f"content:{item.id}")
    assert not permissions.can_approve(db, duyet, f"content:{item.id}")
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, duyet, item.id, http=_wp_publish([]))
    assert e.value.code == permissions.NEED_OWNER and e.value.status == 403
    assert content.get_item(db, owner, item.id).status == "DRAFT"


def test_nhan_vien_khong_duyet(db, owner, noi_bo, nhan_vien):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, nhan_vien, item.id, http=_wp_publish([]))
    assert e.value.status == 403 and e.value.code == "FORBIDDEN"


def test_nguoi_duyet_chi_thay_khach_duoc_giao(db, owner, noi_bo, make_user):  # noqa: F811
    la = make_user("hoa", "approver")  # chưa được giao khách nào
    item = _draft(db, owner, noi_bo)
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, la, item.id, http=_wp_publish([]))
    assert e.value.status in (403, 404)


def test_viec_cua_chu_van_cua_chu(db, owner, noi_bo, duyet):  # noqa: F811
    with pytest.raises(BusinessError):
        content.save_connection(db, duyet, noi_bo.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    with pytest.raises(BusinessError):
        users.create_user(db, duyet, "moi", "Người Mới", "matkhau-test-123")


def test_chu_doi_vai_tro(db, owner, nhan_vien, duyet):  # noqa: F811
    assert users.set_role(db, owner, nhan_vien.id, "approver").role == "approver"
    assert users.set_role(db, owner, nhan_vien.id, "editor").role == "editor"
    with pytest.raises(BusinessError):
        users.set_role(db, owner, nhan_vien.id, "owner")     # không tạo thêm Chủ ở đây
    with pytest.raises(BusinessError):
        users.set_role(db, owner, owner.id, "editor")        # không tự đổi vai
    with pytest.raises(BusinessError):
        users.set_role(db, duyet, nhan_vien.id, "approver")  # chỉ Chủ đổi vai


def test_trang_bai_va_dieu_hanh_theo_vai(db, owner, noi_bo, duyet, nhan_vien, browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.seo_score.score_draft", lambda item: (80, []))  # bài đủ điểm: Điều hành có nút duyệt nhanh
    thuong = _draft(db, owner, noi_bo)
    co_gia = content.create_item(db, owner, noi_bo.id, "Bảng giá nạp mực", "WEB", "")
    content.set_body(db, owner, co_gia.id, pasted=CO_GIA)
    browser.login("lan")
    assert "Duyệt và đăng</button>" in browser.get(f"/bai/{thuong.id}").text
    page = browser.get(f"/bai/{co_gia.id}").text
    assert "Duyệt và đăng</button>" not in page and "chờ Chủ duyệt" in page
    ops = browser.get("/dieu-hanh").text
    assert f"/dieu-hanh/bai/{thuong.id}/duyet" in ops and f"/dieu-hanh/bai/{co_gia.id}/duyet" not in ops
    assert "Chờ Chủ duyệt" in ops
    r = browser.submit(f"/tai-khoan/{nhan_vien.id}/vai-tro", {"role": "approver"})
    assert r.status_code == 403


# ---------- Zalo nhắc việc theo từng người (PR 2) ----------

def _zalo(sent, ok=True):
    import httpx

    def handler(req):
        import json
        sent.append(json.loads(req.content))
        return httpx.Response(200 if ok else 500, json={"ok": ok})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_chua_cai_zalo_thi_n8n_nhan_nhu_cu(db, owner, noi_bo, duyet):  # noqa: F811
    from app import n8n_api
    _draft(db, owner, noi_bo)
    sent = []
    res = n8n_api.notify(db, "https://app", http=_zalo(sent))
    assert res["co_tin"] is True and "Chờ anh duyệt" in res["tin"] and sent == []


def test_da_cai_zalo_nhan_dung_nguoi(db, owner, noi_bo, duyet):  # noqa: F811
    from app import n8n_api, zalo
    thuong = _draft(db, owner, noi_bo)
    co_gia = content.create_item(db, owner, noi_bo.id, "Bảng giá nạp mực", "WEB", "")
    content.set_body(db, owner, co_gia.id, pasted=CO_GIA)
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    assert zalo.last4(db) == "wxyz"
    zalo.set_chat_id(db, owner, owner.id, "chu111")
    zalo.set_chat_id(db, owner, duyet.id, "lan222")
    sent = []
    res = n8n_api.notify(db, "https://app", http=_zalo(sent))
    assert res["co_tin"] is False and res["app_da_nhan"] is True  # n8n cũ không nhắn trùng
    by = {m["chat_id"]: m["text"] for m in sent}
    assert f"/bai/{thuong.id}" in by["lan222"] and f"/bai/{co_gia.id}" not in by["lan222"]   # việc có giá không giao
    assert f"/bai/{co_gia.id}" in by["chu111"] and f"/bai/{thuong.id}" not in by["chu111"]
    assert "đã nhắn Người duyệt lo (Lan)" in by["chu111"]


def test_zalo_loi_thi_tra_tin_cho_n8n(db, owner, noi_bo):  # noqa: F811
    from app import n8n_api, zalo
    _draft(db, owner, noi_bo)
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    zalo.set_chat_id(db, owner, owner.id, "chu111")
    res = n8n_api.notify(db, "https://app", http=_zalo([], ok=False))
    assert res["co_tin"] is True   # app nhắn không được: n8n nhắn như cũ, không mất tin


def test_chi_chu_cai_zalo(db, owner, duyet, browser):  # noqa: F811
    from app import zalo
    with pytest.raises(BusinessError):
        zalo.save_token(db, duyet, "1234567890:abcdefghijklmnopqrstuvwxyz")
    with pytest.raises(BusinessError):
        zalo.set_chat_id(db, duyet, duyet.id, "abc123")
    with pytest.raises(BusinessError):
        zalo.save_token(db, owner, "ngắn")
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    browser.login("tuan")
    page = browser.get("/tai-khoan").text
    assert "…wxyz" in page and "1234567890" not in page
    zalo.save_token(db, owner, "")
    assert zalo.last4(db) == ""


# ---------- Màn hình và hướng dẫn theo vai (PR 3) ----------

def test_the_va_huong_dan_theo_vai(db, owner, noi_bo, duyet, nhan_vien, browser):  # noqa: F811
    browser.login("minh")
    page = browser.get(f"/khach-hang/{noi_bo.id}").text                             # thẻ gom nhóm (Đợt 3)
    assert all(f">{g}</a>" in page for g in ("Tổng quan", "Nội dung", "Bán hàng", "Uy tín", "Số liệu", "Cài đặt"))
    assert 'class="subtabs"' not in page                                            # Tổng quan không có thẻ con
    page = browser.get(f"/khach-hang/{noi_bo.id}/khach-hoi").text
    assert "Chiến dịch</a>" in page and "Đơn hàng</a>" in page and "Lịch nội dung</a>" not in page
    g = browser.get("/huong-dan").text
    assert "Hướng dẫn cho Nhân viên" in g and "Không ghi số điện thoại" in g
    assert "Hướng dẫn cho Nhân viên" in browser.get("/huong-dan?vai=owner").text   # không phải Chủ thì không đổi vai xem
    browser.login("lan")
    assert "Hướng dẫn cho Người duyệt" in browser.get("/huong-dan").text
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/danh-gia").text
    assert "Kênh</a>" in page and "Chiến dịch</a>" not in page                       # nhóm Uy tín (các kênh gộp thành thẻ Kênh)
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    assert "Facebook</a>" in page and "YouTube</a>" in page                          # hàng phần của thẻ Kênh
    assert "Hướng dẫn cho Người duyệt" in browser.get("/huong-dan?vai=approver").text


def test_app_tu_gui_hop_thu_khi_da_cai_zalo(db, owner):  # noqa: F811
    from app import outbox, zalo
    outbox.add(db, "HE_THONG", {"loi": "Z2 đã tự lên bản abc1234"}, dedupe_key="t1")
    db.commit()
    assert zalo.flush_outbox(db, "https://app", http=_zalo([])) == 0          # chưa cài: để n8n lo như cũ
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    zalo.set_chat_id(db, owner, owner.id, "chu111")
    sent = []
    assert zalo.flush_outbox(db, "https://app", http=_zalo(sent)) == 1
    assert sent[0]["chat_id"] == "chu111" and "abc1234" in sent[0]["text"]
    assert outbox.take(db, "https://app")["co_tin"] is False                  # đã ghi đã gửi


def test_nhan_thu_bao_ro_ly_do(db, owner):  # noqa: F811
    import httpx
    from app import zalo
    assert "token" in zalo.try_send(db, "chu111", "x")
    zalo.save_token(db, owner, "1234567890:abcdefghijklmnopqrstuvwxyz")
    assert "mã chat" in zalo.try_send(db, "", "x")
    bad = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(400, json={"ok": False, "error_code": 400, "description": "chat not found"})))
    why = zalo.try_send(db, "sai", "x", http=bad)
    assert "chat not found" in why and "abcdefghij" not in why
    assert zalo.try_send(db, "chu111", "x", http=_zalo([])) == ""
