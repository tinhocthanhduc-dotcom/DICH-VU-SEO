"""Phân quyền theo mức rủi ro: Người duyệt duyệt được việc rủi ro thấp của khách mình được giao, việc có giá / bảo hành /
thông số vẫn chờ Chủ; Nhân viên không duyệt."""
import pytest

from app import clients, content, permissions, users
from app.errors import BusinessError
from tests.test_duyet_va_dang import AI_RESULT, _draft, _wp_publish, noi_bo, owner  # noqa: F401

CO_GIA = AI_RESULT.replace("Bản in mờ, có vệt trắng.", "Nạp mực giá 120.000đ một hộp, bảo hành 12 tháng.")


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


def test_trang_bai_va_dieu_hanh_theo_vai(db, owner, noi_bo, duyet, nhan_vien, browser):  # noqa: F811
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
